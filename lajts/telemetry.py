# ============================================================
# lajts/telemetry.py — recent measurements of every endpoint
#
# LAJTS needs, per storage endpoint and per authority:
#
#   p        how often it is up            (p_s, p_a in the thesis)
#   RTT      round-trip time of a tiny request
#   BW       how many bytes per second it transfers   (storage only)
#
# These come from periodic probes, never from the upload path:
# "nothing is probed during the upload". q, the chance an authority
# is compromised, is NOT measured — it is a threat-model setting.
#
# p starts from a prior and moves toward what the probes show:
#     p = (prior * W + successes) / (W + probes)
# over a sliding window, so one failed probe does not write an
# endpoint off and a long outage does.
# ============================================================

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from lajts.selector import AuthorityInfo, Profile, StorageInfo
from storage.cid import compute_cid

PRIOR_WEIGHT = 20
WINDOW = 50
ALPHA = 0.5                    # weight of the newest latency sample
DEFAULT_RTT_S = 0.10
DEFAULT_BW_BPS = 1.0e6
DEFAULT_AUTH_S = 0.12
MAX_BW_BPS = 125e6              # cap: a tiny probe cannot resolve more than ~1 Gbit/s


def _blend(old, new):
    return new if old is None else (1 - ALPHA) * old + ALPHA * new


class TelemetryStore:
    def __init__(self, path: str = None):
        self.path = path
        self.lock = threading.Lock()
        self.data = {"storage": {}, "authority": {}, "updated_at": 0}
        if path and os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    self.data = json.load(fh)
            except (OSError, ValueError):
                pass

    def _entry(self, section: str, key: str) -> dict:
        return self.data[section].setdefault(
            key, {"history": [], "rtt_s": None, "bw_bps": None, "time_s": None, "up": True})

    def _push(self, entry: dict, ok: bool):
        entry["history"] = (entry["history"] + [1 if ok else 0])[-WINDOW:]
        entry["up"] = ok
        entry["last_probe"] = time.time()

    def record_storage(self, endpoint_id, ok, rtt_s=None, bw_bps=None):
        with self.lock:
            e = self._entry("storage", endpoint_id)
            self._push(e, ok)
            if ok and rtt_s is not None:
                e["rtt_s"] = _blend(e["rtt_s"], rtt_s)
            if ok and bw_bps is not None:
                e["bw_bps"] = _blend(e["bw_bps"], bw_bps)

    def record_authority(self, authority_id, ok, time_s=None):
        with self.lock:
            e = self._entry("authority", authority_id)
            self._push(e, ok)
            if ok and time_s is not None:
                e["time_s"] = _blend(e["time_s"], time_s)

    def save(self):
        with self.lock:
            self.data["updated_at"] = time.time()
            if not self.path:
                return
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh)
            os.replace(tmp, self.path)

    @staticmethod
    def _p(entry: dict, prior: float) -> float:
        hist = entry.get("history", [])
        return (prior * PRIOR_WEIGHT + sum(hist)) / (PRIOR_WEIGHT + len(hist))

    def storage_infos(self, descriptors, prior: float) -> list:
        out = []
        with self.lock:
            for d in descriptors:
                e = self.data["storage"].get(d["id"], {})
                out.append(StorageInfo(
                    id=d["id"], domain=d.get("domain", d["id"]),
                    p=self._p(e, prior),
                    rtt_s=e.get("rtt_s") or DEFAULT_RTT_S,
                    bw_bps=e.get("bw_bps") or DEFAULT_BW_BPS,
                    up=e.get("up", True), emulated=bool(d.get("emulated")),
                ))
        return out

    def authority_infos(self, authority_ids, prior: float) -> list:
        out = []
        with self.lock:
            for aid in authority_ids:
                e = self.data["authority"].get(aid, {})
                out.append(AuthorityInfo(
                    id=aid, p=self._p(e, prior),
                    time_s=e.get("time_s") or DEFAULT_AUTH_S, up=e.get("up", True)))
        return out


def profiles_from(directory) -> list:
    return [Profile(name=p["name"], t=p["t"], m=p["m"], members=list(p["members"]))
            for p in directory.profiles.values()]


# ── Probing ─────────────────────────────────────────────────
def _probe_blob(nbytes: int) -> bytes:
    # Deterministic, so every party derives the same probe object.
    seed = b"LAJTS telemetry probe object. "
    return (seed * (nbytes // len(seed) + 1))[:nbytes]


def probe_storage(endpoint, store: TelemetryStore, probe_bytes: int):
    """
    One timed fetch of a known probe object.

      RTT       time to first byte: what a shard request costs before
                any data flows (network round trip + provider lookup)
      bandwidth probe size / time spent receiving the body

    Measuring the two parts of the same request keeps them consistent
    with T_e = RTT_e + size / BW_e, the formula LAJTS predicts with.
    """
    blob = _probe_blob(probe_bytes)
    cid = compute_cid(blob)
    try:
        # Liveness check that also opens the connection, so the timed
        # fetch below measures a reused connection, as real reads do.
        endpoint.ping()
        timing = {}
        start = time.perf_counter()
        try:
            data = endpoint.get(cid, timeout=30, timing=timing)
        except Exception:
            # First probe of this endpoint: the probe object is not there yet.
            endpoint.put(cid, blob, timeout=60)
            timing = {}
            start = time.perf_counter()
            data = endpoint.get(cid, timeout=30, timing=timing)
        elapsed = time.perf_counter() - start
        if len(data) != len(blob):
            raise ValueError("probe object has the wrong size")
        ttfb = timing.get("ttfb_s", elapsed)
        body = max(elapsed - ttfb, len(blob) / MAX_BW_BPS)
        store.record_storage(endpoint.id, True, rtt_s=ttfb, bw_bps=len(blob) / body)
    except Exception:
        store.record_storage(endpoint.id, False)


def probe_authority(session, authority_id: str, url: str, store: TelemetryStore):
    try:
        start = time.perf_counter()
        r = session.get(f"{url}/health", timeout=5)
        elapsed = time.perf_counter() - start
        if r.status_code != 200:
            raise ValueError("unhealthy")
        proc_s = float(r.json().get("proc_ms", 0)) / 1000.0
        store.record_authority(authority_id, True, time_s=elapsed + proc_s)
    except Exception:
        store.record_authority(authority_id, False)


class Collector:
    """Probes every storage endpoint and authority, in parallel."""

    def __init__(self, pool, directory, store: TelemetryStore, probe_bytes: int):
        self.pool = pool
        self.directory = directory
        self.store = store
        self.probe_bytes = probe_bytes
        self.session = requests.Session()

    def refresh(self, rounds: int = 1) -> TelemetryStore:
        for _ in range(rounds):
            endpoints = self.pool.all()
            authorities = list(self.directory.authorities.values())
            with ThreadPoolExecutor(max_workers=len(endpoints) + len(authorities) + 1) as ex:
                for ep in endpoints:
                    ex.submit(probe_storage, ep, self.store, self.probe_bytes)
                for a in authorities:
                    ex.submit(probe_authority, self.session, a["id"], a["url"], self.store)
        self.store.save()
        return self.store
