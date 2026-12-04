# ============================================================
# client/pipeline.py — the CLIENT (the owner's or reader's device)
#
# Revision 3 trust rule: the key K and the plain file exist ONLY
# here. This program is separate from the node on purpose.
#
#   Upload  (9 steps, the user waits until step 7)
#     1 start        random fileID
#     2 encrypt      C = AES-256-GCM(K, N, F)
#     3 LAJTS        read the cached (k,n,t,m) + endpoints for the size class
#     4A split       Reed-Solomon -> n shards, CIDs computed locally   } in
#     4B lock        E(K) = TDH2(K) under label L                      } parallel
#     5 upload       all n shards at once, one per failure domain
#     6 record       build R, sign it with ECDSA
#     7 admit        node checks R and returns a signed receipt
#     8, 9           batching and anchoring happen in the background
#
#   Retrieval
#     1 record       get R + Merkle proof, verify against headers
#     2A storage     ask the k+1 fastest endpoints, hedge late ones  } in
#     2B authority   one-time key, bound proof, ask all m at once    } parallel
#     3  stop at the first k valid shards / first t valid replies
#     4  rebuild K   Lagrange-combine t partial decryptions
#     5  decrypt     F = AES-256-GCM.Dec(K, N, C)
#
#   L_read ~ T_record + max(T_shards, T_auth) + T_decode + T_AES
#
# PipelineOptions switches individual improvements off again. That
# is only for the Part B ablation (B0..B5); the defaults are the
# Revision 3 pipeline.
# ============================================================

import json
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

import requests

import database as db
from authority.checks import reply_aad
from blockchain import merkle
from blockchain.blockchain import header_is_consistent
from config import Config, size_class
from core import record as rec
from core.directory import Directory
from core.util import b64d, b64e, canon, now_ms
from lajts import model, selector
from lajts.telemetry import Collector, TelemetryStore, profiles_from
from security import credentials, encryption, reply_box, signing, tdh2
from storage import reed_solomon as rs
from storage.cid import compute_cid
from storage.endpoints import EndpointError, EndpointPool


class ClientError(Exception):
    pass


@dataclass
class PipelineOptions:
    mode: str = "light"                  # "light" (ask a node) or "full" (local index)
    self_contained_record: bool = True   # B1  off: separate manifest + key object fetches
    fetch_mode: str = "hedged"           # B2  "hedged" = k+1 fastest; "all" = ask all n
    proof_in_request: bool = True        # B3  off: separate verification round first
    reuse_connections: bool = True       # B4  off: new connection per request
    local_cids: bool = True              # B4  off: wait for the provider's CID
    secure_key_path: bool = True         # B5  off: no label check, plain replies (INSECURE)


class Client:
    def __init__(self, home: str = None, directory: Directory = None,
                 options: PipelineOptions = None, node_db: str = None,
                 node_data_dir: str = None):
        self.home = home or os.path.join(Config.CLIENT_DATA_DIR, "default")
        os.makedirs(self.home, exist_ok=True)
        self.directory = directory or Directory.load()
        self.options = options or PipelineOptions()
        self.node_url = self.directory.node["url"].rstrip("/")
        self.node_db = node_db or db.DB_FILE
        self.node_data_dir = node_data_dir or Config.NODE_DATA_DIR

        self.pool = EndpointPool(self.directory.storage_descriptors(),
                                 reuse=self.options.reuse_connections)
        self._session = requests.Session()
        self.telemetry = TelemetryStore(self._path("telemetry.json"))
        self.decisions = selector.DecisionCache(self._path("decisions.json"))
        self.limits = selector.Limits(Config.A_MIN, Config.R_MAX, Config.O_MAX, Config.Q)
        self._owner_sk = None
        self._lock = threading.Lock()

    # ── local state ─────────────────────────────────────────
    def _path(self, name: str) -> str:
        return os.path.join(self.home, name)

    def _load(self, name: str, default):
        path = self._path(name)
        if not os.path.exists(path):
            return default
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _save(self, name: str, value):
        tmp = self._path(name) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(value, fh, indent=1)
        os.replace(tmp, self._path(name))

    def set_options(self, options: PipelineOptions):
        if options.reuse_connections != self.options.reuse_connections:
            self.pool = EndpointPool(self.directory.storage_descriptors(),
                                     reuse=options.reuse_connections)
        self.options = options

    def _http(self) -> requests.Session:
        return self._session if self.options.reuse_connections else requests.Session()

    # ── identity (the owner's ECDSA key pair) ───────────────
    @property
    def owner_sk(self):
        if self._owner_sk is None:
            path = self._path("identity.pem")
            if os.path.exists(path):
                with open(path, "r", encoding="ascii") as fh:
                    self._owner_sk = signing.private_from_pem(fh.read())
            else:
                self._owner_sk = signing.generate_private_key()
                with open(path, "w", encoding="ascii") as fh:
                    fh.write(signing.private_to_pem(self._owner_sk))
        return self._owner_sk

    @property
    def owner_pk(self) -> str:
        return signing.public_hex(self.owner_sk)

    # ── credentials and policies ────────────────────────────
    def credentials(self) -> list:
        return self._load("credentials.json", [])

    def request_credential(self, attributes: dict, enrol_code: str) -> dict:
        try:
            r = self._http().post(f"{self.directory.issuer['url']}/issue", timeout=15, json={
                "attributes": attributes, "enrol_code": enrol_code, "holder_pk": self.owner_pk})
            body = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise ClientError(f"issuer unreachable: {type(exc).__name__}")
        if not body.get("ok"):
            raise ClientError(f"issuer refused: {body.get('error')}")
        creds = self.credentials()
        creds.append(body["credential"])
        self._save("credentials.json", creds)
        return body["credential"]

    def find_credential(self, policy: dict):
        for cred in self.credentials():
            if credentials.satisfies(cred, policy):
                return cred
        return None

    def policies(self) -> dict:
        return self._load("policies.json", {})

    def create_policy(self, require: dict, description: str = "") -> str:
        """The owner's rule for who may read: a credential from the issuer with these attributes."""
        issuer = self.directory.issuer
        policy = credentials.make_policy(issuer["scheme"], issuer["pk"], require, description)
        pid = credentials.policy_id(policy)
        policies = self.policies()
        policies[pid] = policy
        self._save("policies.json", policies)
        return pid

    def catalog(self) -> dict:
        return self._load("catalog.json", {})

    def _catalog_put(self, file_id: str, entry: dict):
        with self._lock:
            catalog = self.catalog()
            catalog[file_id] = entry
            self._save("catalog.json", catalog)

    # ── telemetry and the LAJTS decision cache ──────────────
    def snapshot(self):
        storage = self.telemetry.storage_infos(self.directory.storage_descriptors(),
                                               Config.P_S_PRIOR)
        authorities = self.telemetry.authority_infos(list(self.directory.authorities),
                                                     Config.P_A_PRIOR)
        return storage, authorities, profiles_from(self.directory)

    def refresh_telemetry(self, rounds: int = 1, strategy: str = "S5") -> dict:
        """Probe every endpoint, then recompute one decision per size class."""
        Collector(self.pool, self.directory, self.telemetry,
                  Config.TELEMETRY_PROBE_BYTES).refresh(rounds)
        storage, authorities, profiles = self.snapshot()
        return self.decisions.recompute(storage, authorities, profiles,
                                        Config.SIZE_CLASSES, self.limits, strategy)

    def decide(self, strategy: str, size: int):
        storage, authorities, profiles = self.snapshot()
        return selector.select(strategy, storage, authorities, profiles, size, self.limits)

    def cached_decision(self, class_name: str) -> dict:
        if self.decisions.empty():
            # First run only: there is nothing cached yet.
            self.refresh_telemetry(rounds=2)
        d = self.decisions.get(class_name)
        if d is None:
            raise ClientError("LAJTS found no usable configuration — is the testbed running?")
        return d

    def predict(self, k: int, n: int, profile: str, size: int, endpoints: list = None,
                predictor: str = "kth"):
        """Predicted read latency of one concrete configuration, from current telemetry."""
        storage, authorities, profiles = self.snapshot()
        if endpoints:
            storage = [s for s in storage if s.id in endpoints]
        opt = selector.storage_option(storage, size, k, n, predictor)
        prof = next((p for p in profiles if p.name == profile), None)
        if opt is None or prof is None:
            return None
        t_auth, _a, _r = selector.authority_option(authorities, prof, self.limits.q, predictor)
        return max(opt[1], t_auth) + size / selector.AES_BYTES_PER_S

    # ========================================================
    # UPLOAD
    # ========================================================
    def upload(self, data: bytes, name: str, policy_id: str, decision: dict = None) -> dict:
        opt = self.options
        policy = self.policies().get(policy_id)
        if policy is None:
            raise ClientError("unknown policy — create it on this device first")
        timings = {}
        t_start = time.perf_counter()

        # 1 — start
        file_id = os.urandom(16).hex()

        # 2 — encrypt (K never leaves this function except locked by TDH2)
        t = time.perf_counter()
        key = encryption.new_key()
        nonce = encryption.new_nonce()
        ciphertext = encryption.encrypt(key, nonce, encryption.pack_file(name, data),
                                        aad=bytes.fromhex(file_id))
        timings["encrypt_ms"] = (time.perf_counter() - t) * 1000

        # 3 — read the LAJTS decision (nothing is probed here)
        t = time.perf_counter()
        if decision is None:
            decision = self.cached_decision(size_class(len(ciphertext)))
        k, n = decision["k"], decision["n"]
        profile = decision["profile"]
        pk = self.directory.profile_pk(profile)
        endpoints = list(decision["endpoints"])[:n]
        if len(endpoints) < n:
            raise ClientError("the decision names fewer than n endpoints")
        timings["decision_ms"] = (time.perf_counter() - t) * 1000

        # 4 — split (4A) and lock (4B), side by side
        t = time.perf_counter()

        def split():
            shards = rs.encode(ciphertext, k, n)
            return shards, [compute_cid(s) for s in shards]

        def lock():
            label = rec.compute_label(file_id, policy_id, self.owner_pk)
            return tdh2.encrypt(pk, key, label)

        with ThreadPoolExecutor(max_workers=2) as ex:
            f_split, f_lock = ex.submit(split), ex.submit(lock)
            shards, cids = f_split.result()
            ek = f_lock.result()
        del key                                   # K is no longer needed on the upload path
        timings["split_lock_ms"] = (time.perf_counter() - t) * 1000

        # 5 — upload all n shards at once, one per failure domain
        t = time.perf_counter()
        placed = self._upload_shards(shards, cids, endpoints)
        timings["upload_ms"] = (time.perf_counter() - t) * 1000

        # 6 — build the record and sign it
        t = time.perf_counter()
        record = rec.sign_record(rec.build_record(
            file_id=file_id, owner_pk=self.owner_pk, k=k, n=n,
            shards=[{"e": e, "cid": c} for e, c in placed],
            t=pk.t, m=pk.m, profile=profile, ek=b64e(ek), nonce=b64e(nonce),
            policy_id=policy_id, size=len(ciphertext)), self.owner_sk)
        r_hash = rec.record_hash(record)
        timings["record_ms"] = (time.perf_counter() - t) * 1000

        legacy = None
        if not opt.self_contained_record:
            legacy = self._upload_legacy_objects(record, placed[0][0])

        # 7 — admit and receipt
        t = time.perf_counter()
        try:
            r = self._http().post(f"{self.node_url}/api/records", timeout=30,
                                  json={"record": record, "policy": policy})
            body = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise ClientError(f"node unreachable: {type(exc).__name__}")
        if not body.get("success"):
            raise ClientError(f"node refused the record: {body.get('error')}")
        receipt = body["receipt"]
        if not rec.verify_receipt(receipt, r_hash, self.directory.node["pk"]):
            raise ClientError("the node's receipt does not verify")
        timings["admit_ms"] = (time.perf_counter() - t) * 1000
        timings["total_ms"] = (time.perf_counter() - t_start) * 1000

        result = {
            "file_id": file_id, "name": name, "record_hash": r_hash,
            "plain_bytes": len(data), "cipher_bytes": len(ciphertext),
            "stored_bytes": sum(len(s) for s in shards),
            "record_bytes": len(canon(record)),
            "k": k, "n": n, "t": pk.t, "m": pk.m, "profile": profile,
            "endpoints": [e for e, _ in placed],
            "policy_id": policy_id, "receipt": receipt,
            "predicted_s": decision.get("predicted_s"),
            "strategy": decision.get("strategy", ""),
            "timings": {name_: round(v, 3) for name_, v in timings.items()},
            "uploaded_at": now_ms(),
        }
        if legacy:
            result["legacy"] = legacy
        self._catalog_put(file_id, result)
        return result

    def _upload_shards(self, shards, cids, endpoints) -> list:
        """Returns [(endpoint id, cid)] in shard order. A failed endpoint is replaced by a spare domain."""
        opt = self.options
        used_domains = {self.pool[e].domain for e in endpoints}
        spares = [ep.id for ep in self.pool.all() if ep.domain not in used_domains]
        spare_lock = threading.Lock()

        def put(i: int):
            target = endpoints[i]
            while True:
                try:
                    ep = self.pool[target]
                    ep.put(cids[i], shards[i])
                    cid = cids[i]
                    if not opt.local_cids:
                        # Ablation: the pre-Revision-2 flow waited for the
                        # provider to report the CID.
                        cid = ep.provider_cid(cids[i]) or cids[i]
                    return target, cid
                except EndpointError as exc:
                    with spare_lock:
                        if not spares:
                            raise ClientError(f"shard {i} could not be stored: {exc}")
                        target = spares.pop(0)

        with ThreadPoolExecutor(max_workers=len(shards)) as ex:
            return list(ex.map(put, range(len(shards))))

    def _upload_legacy_objects(self, record: dict, endpoint_id: str) -> dict:
        """Ablation B0: the Original stored a manifest and a key object next to the record."""
        ep = self.pool[endpoint_id]
        manifest = canon({"file_id": record["file_id"], "shards": record["shards"],
                          "k": record["k"], "n": record["n"]})
        keyobj = canon({"file_id": record["file_id"], "ek": record["ek"],
                        "nonce": record["nonce"], "t": record["t"], "m": record["m"]})
        m_cid, k_cid = compute_cid(manifest), compute_cid(keyobj)
        ep.put(m_cid, manifest)
        ep.put(k_cid, keyobj)
        return {"endpoint": endpoint_id, "manifest_cid": m_cid, "key_cid": k_cid}

    # ========================================================
    # RETRIEVAL
    # ========================================================
    def retrieve(self, file_id: str) -> tuple:
        """Returns (file name, plain bytes, stats)."""
        opt = self.options
        t_start = time.perf_counter()
        stats = {"file_id": file_id, "mode": opt.mode, "rounds": 0}

        # 1 — get and verify the record
        t = time.perf_counter()
        record, policy, info = self._get_verified_record(file_id)
        stats["rounds"] += info["rounds"]
        stats["record_source"] = info["source"]
        stats["anchored"] = info["anchored"]
        if not opt.self_contained_record:
            stats["rounds"] += self._legacy_metadata_fetches(file_id, info)
        t_record = time.perf_counter() - t

        credential = self.find_credential(policy)
        if credential is None:
            raise ClientError("no credential on this device satisfies the file's access policy")

        # 2 — both branches at the same time
        t = time.perf_counter()
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_storage = ex.submit(self._storage_branch, record)
            f_auth = ex.submit(self._authority_branch, record, policy, credential)
            errors = []
            try:
                ciphertext, s_stats = f_storage.result()
            except Exception as exc:
                errors.append(exc)
            try:
                key, a_stats = f_auth.result()
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise errors[0] if isinstance(errors[0], ClientError) else ClientError(str(errors[0]))
        t_branches = time.perf_counter() - t
        stats["rounds"] += 1 + (0 if opt.proof_in_request else 1)

        # 5 — decrypt locally
        t = time.perf_counter()
        try:
            payload = encryption.decrypt(key, b64d(record["nonce"]), ciphertext,
                                         aad=bytes.fromhex(record["file_id"]))
        except encryption.DecryptionError as exc:
            raise ClientError(f"file rejected: {exc}")
        name, data = encryption.unpack_file(payload)
        t_aes = time.perf_counter() - t

        stats.update({
            "name": name, "plain_bytes": len(data),
            "k": record["k"], "n": record["n"], "t": record["t"], "m": record["m"],
            "storage": s_stats, "authority": a_stats,
            "bytes_downloaded": s_stats["bytes_downloaded"],
            "timings": {
                "t_record_ms": round(t_record * 1000, 3),
                "t_shards_ms": round(s_stats["t_shards_s"] * 1000, 3),
                "t_auth_ms": round(a_stats["t_auth_s"] * 1000, 3),
                "t_branches_ms": round(t_branches * 1000, 3),
                "t_decode_ms": round(s_stats["t_decode_s"] * 1000, 3),
                "t_aes_ms": round(t_aes * 1000, 3),
                "total_ms": round((time.perf_counter() - t_start) * 1000, 3),
            },
        })
        return name, data, stats

    # ── step 1: record + proof ──────────────────────────────
    def headers(self) -> list:
        return self._load("headers.json", [])

    def sync_headers(self) -> int:
        """Light client: fetch new block headers and check they extend the ones we hold."""
        local = self.headers()
        try:
            r = self._http().get(f"{self.node_url}/api/headers",
                                 params={"from": len(local)}, timeout=15)
            new = r.json()["headers"]
        except (requests.RequestException, ValueError, KeyError) as exc:
            raise ClientError(f"node unreachable: {type(exc).__name__}")
        for block in new:
            if block.get("Index") != len(local) or not header_is_consistent(block):
                raise ClientError("node served an inconsistent block header")
            if local and block["Previous Hash"] != local[-1]["Block Hash"]:
                raise ClientError("node served a header that does not extend our chain")
            local.append(block)
        if new:
            self._save("headers.json", local)
        return len(local)

    def _local_header(self, index: int):
        """Full-node mode: the chain is on this machine."""
        path = os.path.join(self.node_data_dir, "chain", f"{index}.json")
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _get_verified_record(self, file_id: str):
        opt = self.options
        rounds = 0
        if opt.mode == "full":
            # No network request before the two branches start.
            conn = db.get_db_readonly(self.node_db)
            try:
                entry = db.get_record_entry(file_id, conn)
            finally:
                conn.close()
            source = "local index"
        else:
            # One round to a node.
            try:
                r = self._http().get(f"{self.node_url}/api/records/{file_id}", timeout=15)
                entry = r.json() if r.status_code == 200 else None
            except (requests.RequestException, ValueError) as exc:
                raise ClientError(f"node unreachable: {type(exc).__name__}")
            rounds += 1
            source = "node"
        if not entry:
            raise ClientError("the node does not know this fileID")

        record = entry["record"]
        problem = rec.validate_shape(record)
        if problem or record["file_id"] != file_id:
            raise ClientError(f"node served a malformed record: {problem or 'wrong fileID'}")
        if not rec.verify_signature(record):
            raise ClientError("owner signature on the record is invalid")
        r_hash = rec.record_hash(record)

        anchored = entry.get("status") == "anchored"
        if anchored:
            index = entry["block_index"]
            if opt.mode == "full":
                header = self._local_header(index)
            else:
                local = self.headers()
                if index >= len(local):
                    self.sync_headers()               # only when our headers are stale
                    rounds += 1
                    local = self.headers()
                header = local[index] if index < len(local) else None
            if header is None or not header_is_consistent(header):
                raise ClientError("no trustworthy block header for this record")
            if not merkle.verify_proof(r_hash, entry["merkle_proof"], header["Merkle Root"]):
                raise ClientError("Merkle proof fails against the anchored root")
        else:
            # Not yet in a batch: protected by the owner's signature and the node's receipt.
            if not rec.verify_receipt(entry.get("receipt") or {}, r_hash,
                                      self.directory.node["pk"]):
                raise ClientError("record is not anchored and has no valid receipt")

        policy = entry.get("policy") or self.policies().get(record["policy_id"])
        if policy is None or credentials.policy_id(policy) != record["policy_id"]:
            raise ClientError("the access policy for this record is unavailable or was altered")
        return record, policy, {"rounds": rounds, "source": source, "anchored": anchored,
                                "block_index": entry.get("block_index")}

    def _legacy_metadata_fetches(self, file_id: str, info: dict) -> int:
        """
        Ablation B0: in the Original, three fetches had to finish in
        sequence (batch, manifest, key object) before the parallel
        branches could even start.
        """
        legacy = (self.catalog().get(file_id) or {}).get("legacy")
        rounds = 0
        if info.get("block_index"):
            self._http().get(f"{self.node_url}/api/batches/{info['block_index']}", timeout=15)
            rounds += 1
        if legacy:
            ep = self.pool[legacy["endpoint"]]
            ep.get(legacy["manifest_cid"])
            ep.get(legacy["key_cid"])
            rounds += 2
        return rounds

    # ── step 2A / 3A: storage branch ────────────────────────
    def _rank_shards(self, record: dict):
        """Shard indices, fastest endpoint first, with each one's predicted time."""
        tel = {s.id: s for s in self.telemetry.storage_infos(
            self.directory.storage_descriptors(), Config.P_S_PRIOR)}
        ranked = []
        for i, shard in enumerate(record["shards"]):
            info = tel.get(shard["e"])
            if info is None or shard["e"] not in self.pool:
                continue
            predicted = model.shard_time(info.rtt_s, info.bw_bps, record["size"], record["k"])
            ranked.append((0 if info.up else 1, predicted, i))
        ranked.sort()
        return [(i, predicted) for _down, predicted, i in ranked]

    def _storage_branch(self, record: dict):
        opt = self.options
        k, n, size = record["k"], record["n"], record["size"]
        expected_len = rs.shard_size(size, k)
        ranked = self._rank_shards(record)
        if len(ranked) < k:
            raise ClientError("fewer than k shard endpoints are known to this device")

        first = len(ranked) if opt.fetch_mode == "all" else min(k + 1, len(ranked))
        spares = [i for i, _ in ranked[first:]]
        kth_predicted = ranked[min(k, len(ranked)) - 1][1]
        hedge_after = max(Config.HEDGE_MIN_S, Config.HEDGE_FACTOR * kth_predicted)

        results = queue.Queue()
        cancel = threading.Event()
        counters = {"bytes": 0}

        def fetch(i: int):
            shard = record["shards"][i]
            started = time.perf_counter()
            try:
                data = self.pool[shard["e"]].get(shard["cid"], cancel=cancel)
                counters["bytes"] += len(data)
                # Each arriving shard is checked against its CID. A
                # mismatch counts as a missing shard.
                if len(data) != expected_len or compute_cid(data) != shard["cid"]:
                    results.put((i, None, "CID mismatch"))
                else:
                    results.put((i, data, time.perf_counter() - started))
            except Exception as exc:
                results.put((i, None, str(exc)))

        executor = ThreadPoolExecutor(max_workers=max(n, 1))
        start = time.perf_counter()
        pending = 0
        for i, _ in ranked[:first]:
            executor.submit(fetch, i)
            pending += 1

        got, failures, hedges, requested = {}, [], 0, first
        next_hedge = start + hedge_after
        try:
            while len(got) < k:
                if pending == 0 and not spares:
                    raise ClientError(
                        f"only {len(got)} of the {k} shards needed could be fetched "
                        f"({'; '.join(failures) or 'no endpoints left'})")
                wait = Config.REQUEST_TIMEOUT
                if spares:
                    wait = max(0.001, next_hedge - time.perf_counter())
                try:
                    i, data, detail = results.get(timeout=wait)
                except queue.Empty:
                    if not spares:
                        raise ClientError("timed out waiting for shards")
                    # A shard is later than the hedge timeout: ask one more endpoint.
                    executor.submit(fetch, spares.pop(0))
                    pending += 1
                    requested += 1
                    hedges += 1
                    next_hedge = time.perf_counter() + hedge_after
                    continue
                pending -= 1
                if data is not None:
                    got[i] = data
                else:
                    failures.append(f"{record['shards'][i]['e']}: {detail}")
                    if spares:                        # replace a failed shard at once
                        executor.submit(fetch, spares.pop(0))
                        pending += 1
                        requested += 1
        finally:
            cancel.set()                              # stop at the first k, cancel the rest
            executor.shutdown(wait=False)
        t_shards = time.perf_counter() - start

        t = time.perf_counter()
        used = sorted(got)[:k] if rs.is_systematic_set(got, k) else sorted(got)
        systematic = rs.is_systematic_set(got, k)
        ciphertext = rs.decode(got, k, n, size)       # plain joining when systematic
        t_decode = time.perf_counter() - t

        return ciphertext, {
            "t_shards_s": t_shards, "t_decode_s": t_decode,
            "shards_used": used, "systematic": systematic,
            "requested": requested, "hedges": hedges, "failures": failures,
            "bytes_downloaded": counters["bytes"],        # completed transfers
            "bytes_requested": requested * expected_len,  # what was asked of the network
            "hedge_after_s": round(hedge_after, 4),
            "predicted_kth_s": round(kth_predicted, 4),
        }

    # ── step 2B / 3B / 4: authority branch ──────────────────
    def build_access_request(self, record: dict, policy: dict, credential: dict):
        """Returns (request body, one-time private key). Used by the pipeline and the attack tests."""
        esk, epk = reply_box.new_one_time_key()
        nonce = rec.make_nonce(rec.record_hash(record), b64e(epk), b64e(os.urandom(16)))
        proof = credentials.derive_proof(credential, policy, rec.nonce_bytes(nonce),
                                         holder_sk=self.owner_sk)
        request = {"record": record, "policy": policy, "proof": proof, "nonce": nonce}
        if not self.options.secure_key_path:
            request["ablation"] = {"no_label_check": True, "plain_reply": True}
        return request, esk

    def open_reply(self, reply: dict, esk, nonce: dict, pk: tdh2.PublicKey, ct: bytes,
                   expected_id: str, expected_index: int):
        """Decrypt one authority's reply and check its DLEQ proof. Returns the share or raises."""
        if not reply.get("ok"):
            raise ClientError(f"refused at check {reply.get('check')} "
                              f"({reply.get('check_name')}): {reply.get('error')}")
        if "box" in reply:
            payload = reply_box.open_box(esk, b64d(reply["box"]), reply_aad(expected_id, nonce))
        elif "plain" in reply and not self.options.secure_key_path:
            payload = b64d(reply["plain"])
        else:
            raise ClientError("reply is not encrypted to the one-time key")
        body = json.loads(payload)
        if body.get("authority") != expected_id or body.get("index") != expected_index:
            raise ClientError("reply names a different authority")
        share = b64d(body["share"])
        if not tdh2.verify_share(pk, ct, expected_index, share):
            raise ClientError("DLEQ proof failed (fake partial decryption)")
        return share

    def _authority_branch(self, record: dict, policy: dict, credential: dict):
        opt = self.options
        start = time.perf_counter()
        profile = record["profile"]
        pk = self.directory.profile_pk(profile)
        members = self.directory.profile_members(profile)
        ct = b64d(record["ek"])
        label = rec.record_label(record)
        if opt.secure_key_path and not rec.verify_ek(record, pk):
            raise ClientError("E(K) in the record does not verify under its label")

        request, esk = self.build_access_request(record, policy, credential)
        session = self._http()

        if not opt.proof_in_request:
            # Ablation: the Original checked the proof in a separate
            # round before any authority was asked to decrypt.
            self._verification_round(session, members, request, pk.t)

        results = queue.Queue()

        def ask(aid, index, url):
            try:
                r = session.post(f"{url}/decrypt", json=request, timeout=Config.REQUEST_TIMEOUT)
                share = self.open_reply(r.json(), esk, request["nonce"], pk, ct, aid, index)
                results.put((aid, index, share, ""))
            except Exception as exc:
                results.put((aid, index, None, str(exc) or type(exc).__name__))

        executor = ThreadPoolExecutor(max_workers=len(members))
        for aid, index, url in members:
            executor.submit(ask, aid, index, url)

        shares, rejected = {}, []
        try:
            for _ in range(len(members)):
                aid, index, share, error = results.get(timeout=Config.REQUEST_TIMEOUT)
                if share is not None:
                    shares[index] = share
                    if len(shares) >= pk.t:           # first t valid replies: cancel the rest
                        break
                else:
                    rejected.append(f"{aid}: {error}")
        except queue.Empty:
            pass
        finally:
            executor.shutdown(wait=False)
        if len(shares) < pk.t:
            raise ClientError(
                f"only {len(shares)} of the {pk.t} authority replies needed were valid "
                f"({'; '.join(rejected)})")

        key = tdh2.combine(pk, ct, label, shares, check=False)
        return key, {
            "t_auth_s": time.perf_counter() - start,
            "replies_used": sorted(shares), "rejected": rejected,
            "asked": len(members),
        }

    def _verification_round(self, session, members, request, need: int):
        ok = 0

        def verify(url):
            try:
                return session.post(f"{url}/verify", json=request,
                                    timeout=Config.REQUEST_TIMEOUT).status_code == 200
            except requests.RequestException:
                return False

        with ThreadPoolExecutor(max_workers=len(members)) as ex:
            for passed in ex.map(verify, [url for _a, _i, url in members]):
                ok += 1 if passed else 0
        if ok < need:
            raise ClientError("verification round failed")

    # ── convenience ─────────────────────────────────────────
    def node_records(self, owner: str = "") -> list:
        try:
            r = self._http().get(f"{self.node_url}/api/records",
                                 params={"owner": owner, "limit": 200}, timeout=15)
            return r.json()
        except (requests.RequestException, ValueError) as exc:
            raise ClientError(f"node unreachable: {type(exc).__name__}")

    def describe_options(self) -> dict:
        return asdict(self.options)
