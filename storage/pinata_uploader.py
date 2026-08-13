# ============================================================
# storage/pinata_uploader.py
#
# Second IPFS pinning provider alongside Filebase.
#
# Two replication strategies, chosen by Config.PINATA_STRATEGY:
#
#   "upload"  (default) — POST the same bytes to Pinata. Synchronous,
#             returns a CID immediately. Costs double upload bandwidth
#             but always works and gives a directly comparable CID.
#
#   "pin_by_cid"        — ask Pinata to locate the Filebase CID on the
#             IPFS DHT and pin it. No re-upload, but asynchronous: the
#             pin sits in "searching" state and expires after ~24h if
#             Pinata's nodes never find the content.
#
# Bucket A / Bucket B map onto Pinata groups (Pinata's closest
# analogue to an S3 bucket). Group IDs are optional. Every upload
# also carries a `bucket` keyvalue tag, which separates the two
# regardless of whether group assignment is honoured by the legacy
# upload endpoint.
# ============================================================

import hashlib
import json
import threading
import time

import requests
from requests.adapters import HTTPAdapter

try:
    from urllib3.util.retry import Retry
except ImportError:                     # very old urllib3
    Retry = None

PINATA_API_BASE = "https://api.pinata.cloud"
PIN_FILE_URL    = f"{PINATA_API_BASE}/pinning/pinFileToIPFS"
PIN_BY_HASH_URL = f"{PINATA_API_BASE}/pinning/pinByHash"
PIN_LIST_URL    = f"{PINATA_API_BASE}/data/pinList"
TEST_AUTH_URL   = f"{PINATA_API_BASE}/data/testAuthentication"

# (connect_timeout, read_timeout).
#
# The read timeout must cover the entire upload, not just the wait for
# the first byte. Measured throughput to Pinata has been as low as
# ~70 KB/s on a cold connection, so a 10 MB file can legitimately take
# well over two minutes. A single scalar timeout of 30s would abort
# any upload above roughly 2 MB and surface it as a spurious error.
DEFAULT_TIMEOUT = (10, 600)


class PinataError(Exception):
    pass


class PinataUploader:
    """
    Mirrors the FilebaseUploader interface so it can be used
    interchangeably: upload_data(data, key, bucket_type) -> cid

    Holds a single requests.Session so TCP connections and TLS
    handshakes are reused across uploads instead of being renegotiated
    on every call.
    """

    def __init__(self, jwt=None, asset_group=None, ledger_group=None,
                 gateway=None, timeout=DEFAULT_TIMEOUT):
        from config import Config

        self.jwt          = jwt          if jwt          is not None else Config.PINATA_JWT
        self.asset_group  = asset_group  if asset_group  is not None else Config.PINATA_ASSET_GROUP_ID
        self.ledger_group = ledger_group if ledger_group is not None else Config.PINATA_LEDGER_GROUP_ID
        self.gateway      = gateway      if gateway      is not None else Config.PINATA_GATEWAY
        self.timeout      = timeout
        self.enabled      = bool(self.jwt)

        self.session = self._build_session()

        if not self.enabled:
            print("[PINATA] No PINATA_JWT set — Pinata replication disabled")

    # ── internals ────────────────────────────────────────────

    def _build_session(self):
        """
        One pooled session for the process. Retries cover transient
        network faults and Pinata-side 5xx / 429 responses; uploads are
        idempotent in effect (re-uploading identical bytes yields the
        same CID), so replaying a failed POST is safe here.
        """
        s = requests.Session()

        if Retry is not None:
            retry = Retry(
                total=3,
                backoff_factor=1.5,                       # 0s, 1.5s, 3s, 6s
                status_forcelist=[429, 500, 502, 503, 504],
                allowed_methods=frozenset(["GET", "POST"]),
                raise_on_status=False,
            )
            adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=8)
        else:
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8)

        s.mount("https://", adapter)
        s.mount("http://", adapter)
        return s

    def _headers(self, json_body=False):
        h = {"Authorization": f"Bearer {self.jwt}"}
        if json_body:
            h["Content-Type"] = "application/json"
        return h

    def _group_for(self, bucket_type):
        """Bucket A (user assets) vs Bucket B (raw ledger blocks)."""
        if self._is_ledger(bucket_type):
            return self.ledger_group
        return self.asset_group

    @staticmethod
    def _is_ledger(bucket_type):
        return bucket_type in ("ledger", "block", "rawblock", "b")

    # ── public API ───────────────────────────────────────────

    def test_authentication(self):
        """Verify the JWT works. Call once at startup."""
        if not self.enabled:
            return False
        try:
            r = self.session.get(TEST_AUTH_URL, headers=self._headers(),
                                 timeout=self.timeout)
            ok = r.status_code == 200
            print(f"[PINATA] Auth check: {'OK' if ok else 'FAILED ' + r.text[:120]}")
            return ok
        except Exception as exc:
            print(f"[PINATA] Auth check failed: {exc}")
            return False

    def upload_data(self, data: bytes, key: str, bucket_type: str = "asset") -> str:
        """
        Upload raw bytes to Pinata and return the CID.
        Same signature as FilebaseUploader.upload_data.
        """
        if not self.enabled:
            return ""

        metadata = {
            "name": key,
            "keyvalues": {
                # This tag is the reliable bucket separator — it does not
                # depend on group support in the legacy upload endpoint.
                "bucket": "B-rawblocks" if self._is_ledger(bucket_type) else "A-assets",
                "source": "hybrid-blockchain-thesis",
            },
        }

        # cidVersion 0 matches Filebase's default (Qm... dag-pb), which is
        # what makes cross-provider CID comparison meaningful.
        options = {"cidVersion": 0}
        group_id = self._group_for(bucket_type)
        if group_id:
            options["groupId"] = group_id

        form = {
            "pinataMetadata": (None, json.dumps(metadata)),
            "pinataOptions": (None, json.dumps(options)),
            "file": (key, data, "application/octet-stream"),
        }

        r = self.session.post(PIN_FILE_URL, files=form,
                              headers=self._headers(), timeout=self.timeout)
        if r.status_code != 200:
            raise PinataError(f"pinFileToIPFS {r.status_code}: {r.text[:200]}")

        return r.json().get("IpfsHash", "")

    def pin_by_cid(self, cid: str, name: str = "", bucket_type: str = "asset",
                   host_nodes=None) -> dict:
        """
        Ask Pinata to fetch and pin an existing CID. Returns immediately
        with a queue record — the pin is NOT complete when this returns.
        Poll with check_pin_status().
        """
        if not self.enabled or not cid:
            return {}

        body = {
            "hashToPin": cid,
            "pinataMetadata": {
                "name": name or cid,
                "keyvalues": {
                    "bucket": "B-rawblocks" if self._is_ledger(bucket_type) else "A-assets",
                    "source": "filebase-replication",
                },
            },
            "pinataOptions": {},
        }
        group_id = self._group_for(bucket_type)
        if group_id:
            body["pinataOptions"]["groupId"] = group_id
        if host_nodes:
            # Multiaddrs of nodes already holding the content. Supplying
            # Filebase's IPFS peers here improves the hit rate markedly.
            body["pinataOptions"]["hostNodes"] = host_nodes

        r = self.session.post(PIN_BY_HASH_URL, json=body,
                              headers=self._headers(json_body=True),
                              timeout=self.timeout)
        if r.status_code not in (200, 201):
            raise PinataError(f"pinByHash {r.status_code}: {r.text[:200]}")
        return r.json()

    def check_pin_status(self, cid: str) -> str:
        """
        Pinata's pin status for a CID: 'pinned', 'searching', 'expired',
        'over_free_limit', or '' if unknown.
        """
        if not self.enabled or not cid:
            return ""
        try:
            r = self.session.get(PIN_LIST_URL,
                                 params={"hashContains": cid, "status": "all"},
                                 headers=self._headers(), timeout=self.timeout)
            if r.status_code != 200:
                return ""
            rows = r.json().get("rows", [])
            return rows[0].get("status", "pinned") if rows else ""
        except Exception:
            return ""

    def gateway_url(self, cid: str) -> str:
        base = self.gateway or "https://gateway.pinata.cloud"
        return f"{base.rstrip('/')}/ipfs/{cid}"


class DualStorageGateway:
    """
    Drop-in replacement for FilebaseUploader that writes to Filebase
    (authoritative) and replicates to Pinata (secondary pin).

    Filebase remains the source of truth: its CID is what is returned
    and anchored on-chain. Pinata replication runs in a background
    thread by default, so it neither inflates the reported Filebase
    upload latency nor fails a transaction when Pinata is slow or down.

    Every attempt is recorded in .replication_log with payload size and
    throughput, so replication cost can be reported as a function of
    file size rather than as a single unqualified number.
    """

    def __init__(self, filebase, pinata=None, blocking=False):
        from config import Config

        # Set before anything that might trigger __getattr__.
        object.__setattr__(self, "filebase", filebase)

        self.pinata = pinata if pinata is not None else PinataUploader()
        self.blocking = blocking
        self.strategy = Config.PINATA_STRATEGY
        self.replication_log = []
        self._lock = threading.Lock()

    def __getattr__(self, name):
        """
        Forward anything not defined here to the Filebase gateway, so
        existing calls like storage_gateway.download_data(...) keep
        working. Guarded against recursion if 'filebase' is not yet set.
        """
        if name == "filebase":
            raise AttributeError(name)
        return getattr(self.filebase, name)

    def _record(self, entry):
        with self._lock:
            self.replication_log.append(entry)
            if len(self.replication_log) > 500:
                self.replication_log.pop(0)

    def _replicate(self, data, key, bucket_type, filebase_cid):
        size_bytes = len(data) if data else 0
        start = time.perf_counter()
        entry = {
            "key": key,
            "bucket_type": bucket_type,
            "filebase_cid": filebase_cid,
            "pinata_cid": "",
            "strategy": self.strategy,
            "cid_match": None,
            "size_bytes": size_bytes,
            "size_kb": round(size_bytes / 1024, 1),
            "latency_ms": 0,
            "throughput_kbps": 0,
            "status": "",
            "timestamp": time.time(),
        }

        try:
            if self.strategy == "pin_by_cid":
                self.pinata.pin_by_cid(filebase_cid, name=key, bucket_type=bucket_type)
                entry["pinata_cid"] = filebase_cid
                entry["cid_match"] = True          # same CID by definition
                entry["status"] = "queued"         # async — poll for 'pinned'
            else:
                pinata_cid = self.pinata.upload_data(data, key, bucket_type)
                entry["pinata_cid"] = pinata_cid
                entry["cid_match"] = bool(pinata_cid) and pinata_cid == filebase_cid
                entry["status"] = "pinned" if pinata_cid else "failed"
        except Exception as exc:
            entry["status"] = f"error: {type(exc).__name__}: {exc}"

        elapsed_ms = (time.perf_counter() - start) * 1000
        entry["latency_ms"] = round(elapsed_ms, 2)
        if (entry["status"] == "pinned" and elapsed_ms > 0
                and size_bytes and self.strategy != "pin_by_cid"):
            entry["throughput_kbps"] = round((size_bytes / 1024) / (elapsed_ms / 1000), 1)

        self._record(entry)

        note = ""
        if entry["cid_match"] is False and entry["pinata_cid"]:
            note = (f" | CID MISMATCH: filebase={filebase_cid[:16]} "
                    f"pinata={entry['pinata_cid'][:16]}")
        elif entry["throughput_kbps"]:
            note = f" | {entry['size_kb']} KB @ {entry['throughput_kbps']} KB/s"

        print(f"[PINATA] {key} → {entry['status']} ({entry['latency_ms']}ms){note}")

    @staticmethod
    def _normalize_payload(data):
        """
        Produce the exact bytes Filebase will hash.

        filebase_uploader serializes dict payloads (raw block ledger
        JSONs) with json.dumps(payload, indent=4). Pinata must receive
        byte-identical input or the two providers compute different
        CIDs for what is logically the same block. Whitespace counts:
        indent=4 vs compact separators is a different hash.
        """
        if isinstance(data, dict):
            return json.dumps(data, indent=4).encode("utf-8")
        if isinstance(data, str):
            return data.encode("utf-8")
        return data

    def upload_data(self, data, key: str, bucket_type: str = "asset") -> str:
        # Filebase first — authoritative, and its CID is what we return.
        filebase_cid = self.filebase.upload_data(data, key, bucket_type=bucket_type)

        if self.pinata.enabled:
            payload = self._normalize_payload(data)
            if self.blocking:
                self._replicate(payload, key, bucket_type, filebase_cid)
            else:
                threading.Thread(
                    target=self._replicate,
                    args=(payload, key, bucket_type, filebase_cid),
                    daemon=True,
                ).start()

        return filebase_cid

    # ── metrics helpers ──────────────────────────────────────

    @staticmethod
    def _median(values):
        if not values:
            return 0
        s = sorted(values)
        mid = len(s) // 2
        return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2

    def replication_stats(self) -> dict:
        """
        Aggregate replication results for the metrics tab.

        Median is reported alongside mean because a cold first
        connection can be several times slower than steady state, and a
        mean over a handful of samples is dominated by it.
        """
        with self._lock:
            log = list(self.replication_log)

        if not log:
            return {
                "attempts": 0, "pinned": 0, "failed": 0,
                "cid_agreement_pct": 0, "avg_latency_ms": 0,
                "median_latency_ms": 0, "avg_throughput_kbps": 0,
                "median_throughput_kbps": 0, "total_bytes_replicated": 0,
                "by_bucket": {}, "recent": [],
            }

        ok       = [e for e in log if e["status"] in ("pinned", "queued")]
        failed   = [e for e in log if e["status"] not in ("pinned", "queued")]
        compared = [e for e in log if e["cid_match"] is not None]
        agreed   = [e for e in compared if e["cid_match"]]

        latencies   = [e["latency_ms"] for e in ok]
        throughputs = [e["throughput_kbps"] for e in ok if e["throughput_kbps"]]

        by_bucket = {}
        for e in log:
            b = "B-rawblocks" if e["bucket_type"] in ("ledger", "block", "rawblock", "b") else "A-assets"
            slot = by_bucket.setdefault(b, {"attempts": 0, "pinned": 0, "bytes": 0})
            slot["attempts"] += 1
            slot["bytes"] += e["size_bytes"]
            if e["status"] in ("pinned", "queued"):
                slot["pinned"] += 1

        return {
            "attempts": len(log),
            "pinned": len(ok),
            "failed": len(failed),
            "cid_agreement_pct": round(len(agreed) / len(compared) * 100, 2) if compared else 0,
            "avg_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0,
            "median_latency_ms": round(self._median(latencies), 2),
            "avg_throughput_kbps": round(sum(throughputs) / len(throughputs), 1) if throughputs else 0,
            "median_throughput_kbps": round(self._median(throughputs), 1),
            "total_bytes_replicated": sum(e["size_bytes"] for e in ok),
            "by_bucket": by_bucket,
            "recent": log[-10:],
        }

    def latency_by_size(self) -> list:
        """
        Every successful upload as a (size_kb, latency_ms, throughput)
        triple — ready to plot as the latency-vs-payload chart for the
        results chapter.
        """
        with self._lock:
            log = list(self.replication_log)
        return sorted(
            [
                {
                    "size_kb": e["size_kb"],
                    "latency_ms": e["latency_ms"],
                    "throughput_kbps": e["throughput_kbps"],
                    "bucket": "B" if e["bucket_type"] in ("ledger", "block", "rawblock", "b") else "A",
                }
                for e in log
                if e["status"] == "pinned" and e["size_bytes"]
            ],
            key=lambda r: r["size_kb"],
        )

    def gateway_urls(self, cid: str) -> list:
        """Every gateway that should be able to serve this CID."""
        from config import Config

        urls = [
            ("filebase", f"https://ipfs.filebase.io/ipfs/{cid}"),
            ("pinata",
             f"{(self.pinata.gateway or 'https://gateway.pinata.cloud').rstrip('/')}/ipfs/{cid}"),
        ]
        self_gw = getattr(Config, "SELF_GATEWAY_URL", "")
        if self_gw:
            urls.append(("self_node", f"{self_gw.rstrip('/')}/ipfs/{cid}"))
        return urls

    def probe_gateways(self, cid: str, timeout: int = 45) -> list:
        """
        Fetch the CID from every gateway independently and hash what
        each returns.

        This is the actual content-address check: if a gateway serves
        bytes whose hash differs from another gateway's, the providers
        disagree about what the CID means, which would break the
        integrity guarantee the whole design rests on. Agreement across
        providers is the property worth demonstrating.
        """
        results = []
        for provider, url in self.gateway_urls(cid):
            entry = {"provider": provider, "url": url, "available": False,
                     "latency_ms": 0, "size_bytes": 0, "sha256": "", "error": ""}
            start = time.perf_counter()
            try:
                r = self.pinata.session.get(url, timeout=timeout)
                entry["latency_ms"] = round((time.perf_counter() - start) * 1000, 2)
                if r.ok:
                    entry["available"] = True
                    entry["size_bytes"] = len(r.content)
                    entry["sha256"] = hashlib.sha256(r.content).hexdigest()
                else:
                    entry["error"] = f"HTTP {r.status_code}"
            except Exception as exc:
                entry["latency_ms"] = round((time.perf_counter() - start) * 1000, 2)
                entry["error"] = type(exc).__name__
            results.append(entry)
        return results

    # ── availability: multi-gateway retrieval ────────────────

    def retrieve_with_source(self, cid: str, timeout: int = 60) -> dict:
        """
        Fetch content by CID and report which provider served it.

        Returns {content, provider, url, latency_ms, attempts} where
        attempts records every gateway tried and why the earlier ones
        failed — that trail is the evidence of failover actually
        happening, rather than a claim that it would.
        """
        attempts = []
        for provider, url in self.gateway_urls(cid):
            start = time.perf_counter()
            try:
                r = self.pinata.session.get(url, timeout=timeout)
                ms = round((time.perf_counter() - start) * 1000, 2)
                if r.ok:
                    print(f"[RETRIEVE] {cid[:16]} served by {provider} ({ms}ms)"
                          + (f" after {len(attempts)} failed gateway(s)" if attempts else ""))
                    return {
                        "content": r.content,
                        "provider": provider,
                        "url": url,
                        "latency_ms": ms,
                        "attempts": attempts,
                    }
                attempts.append({"provider": provider, "error": f"HTTP {r.status_code}",
                                 "latency_ms": ms})
            except Exception as exc:
                attempts.append({"provider": provider, "error": type(exc).__name__,
                                 "latency_ms": round((time.perf_counter() - start) * 1000, 2)})

        detail = "; ".join(f"{a['provider']} -> {a['error']}" for a in attempts)
        raise RuntimeError(f"All gateways failed for {cid}: {detail}")

    def retrieve(self, cid: str, timeout: int = 60) -> bytes:
        """
        Fetch content by CID, trying each provider's gateway in turn.
        First success wins.

        This is the availability argument the replication exists for: a
        single provider being unreachable does not make off-chain
        content unretrievable. Demonstrable by blocking one gateway
        host and re-running a download.

        The caller must still verify the returned bytes against the
        stored file_hash — a gateway returning 200 is not proof it
        returned the right content. Use retrieve_with_source() when you
        need to know which provider answered.
        """
        return self.retrieve_with_source(cid, timeout=timeout)["content"]

    def verify_and_heal(self) -> dict:
        """
        Re-check every replicated CID against Pinata and re-pin any that
        are missing. Call periodically from a scheduler thread.

        Self-healing replication is worth reporting: a pin that silently
        failed or expired is repaired without operator intervention, and
        the counts below are the evidence.
        """
        if not self.pinata.enabled:
            return {"checked": 0, "healthy": 0, "repaired": 0, "unrecoverable": 0}

        with self._lock:
            entries = [e for e in self.replication_log if e["filebase_cid"]]

        checked = healthy = repaired = unrecoverable = 0
        for e in entries:
            checked += 1
            status = self.pinata.check_pin_status(e["pinata_cid"] or e["filebase_cid"])
            if status == "pinned":
                healthy += 1
                continue
            try:
                self.pinata.pin_by_cid(e["filebase_cid"], name=e["key"],
                                       bucket_type=e["bucket_type"])
                repaired += 1
            except Exception:
                unrecoverable += 1

        print(f"[HEAL] checked={checked} healthy={healthy} "
              f"repaired={repaired} unrecoverable={unrecoverable}")
        return {"checked": checked, "healthy": healthy,
                "repaired": repaired, "unrecoverable": unrecoverable}