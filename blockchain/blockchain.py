# ============================================================
# blockchain/blockchain.py — the node's chain engine (Revision 3)
#
# The node handles PUBLIC records and ciphertext only. It never
# sees the key K or a plain file.
#
#   admit()   upload step 7. Check the owner's signature, the
#             timestamp and the E(K) validity proof, write the record
#             to the durable mempool, return a signed receipt. The
#             user's upload wait ends here.
#
#   close_batch_if_due()   steps 8 and 9, in the background.
#             DUAL TRIGGER: a batch closes when B records are waiting
#             or when the oldest has waited Delta, whichever is first.
#             The node then computes a Merkle root over the record
#             hashes, stores the batch off-chain with full
#             replication, and commits
#
#       blockHash = SHA-256(prevHash, BatchCID, MerkleRoot, timestamp, validator)
#
#             so the chain binds the off-chain batch, and one record
#             can be proven without downloading the batch.
#
# Between the receipt and the anchor (at most Delta) a record is
# protected by the owner's signature and the node's receipt, not yet
# by the chain.
# ============================================================

import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import database as db
from blockchain import merkle
from config import Config
from core import record as rec
from core.util import canon, hash_parts, now_ms
from security import credentials
from storage.cid import compute_cid

GENESIS_TIMESTAMP = 0
GENESIS_VALIDATOR = "Network_Genesis_Core"


class AdmissionError(Exception):
    def __init__(self, reason: str, status: int = 400):
        super().__init__(reason)
        self.reason = reason
        self.status = status


def compute_block_hash(prev_hash: str, batch_cid: str, merkle_root: str,
                       timestamp_ms: int, validator: str) -> str:
    return hash_parts(
        b"LAJTS/block/v1",
        bytes.fromhex(prev_hash), batch_cid.encode(), bytes.fromhex(merkle_root),
        str(int(timestamp_ms)).encode(), validator.encode(),
    ).hex()


def header_is_consistent(block: dict) -> bool:
    try:
        return block["Block Hash"] == compute_block_hash(
            block["Previous Hash"], block["Batch CID"], block["Merkle Root"],
            block["Timestamp"], block["Validator"])
    except (KeyError, TypeError, ValueError):
        return False


def verify_header_chain(headers: list) -> bool:
    """Every header hashes correctly and links to the one before it."""
    for i, block in enumerate(headers):
        if not header_is_consistent(block):
            return False
        if i > 0 and block["Previous Hash"] != headers[i - 1]["Block Hash"]:
            return False
    return True


class HybridBlockchainEngine:
    def __init__(self, directory, node_sk, node_pk: str, batch_targets: list,
                 consensus=None, data_dir: str = None):
        self.directory = directory
        self.node_sk = node_sk
        self.node_pk = node_pk
        self.batch_targets = batch_targets        # where batch objects are replicated
        self.consensus = consensus
        self.data_dir = data_dir or Config.NODE_DATA_DIR
        self.chain_dir = os.path.join(self.data_dir, "chain")
        self.batch_dir = os.path.join(self.data_dir, "batches")
        os.makedirs(self.chain_dir, exist_ok=True)
        os.makedirs(self.batch_dir, exist_ok=True)

        self.chain = []
        self.lock = threading.RLock()            # guards self.chain
        self._anchor_lock = threading.Lock()     # one batch is anchored at a time
        self.last_batch = {}

        self._create_genesis_block()
        self._load_chain_from_disk()
        self._reconcile_index()

    # =====================================================
    # Genesis and persistence
    # =====================================================
    def _create_genesis_block(self):
        genesis = {
            "Index": 0,
            "Timestamp": GENESIS_TIMESTAMP,
            "Previous Hash": "0" * 64,
            "Batch CID": "GENESIS",
            "Merkle Root": "0" * 64,
            "Validator": GENESIS_VALIDATOR,
            "Record Count": 0,
        }
        genesis["Block Hash"] = compute_block_hash(
            genesis["Previous Hash"], genesis["Batch CID"], genesis["Merkle Root"],
            genesis["Timestamp"], genesis["Validator"])
        self.chain.append(genesis)

    def _load_chain_from_disk(self):
        indices = sorted(int(os.path.splitext(n)[0]) for n in os.listdir(self.chain_dir)
                         if n.endswith(".json") and os.path.splitext(n)[0].isdigit())
        for idx in indices:
            path = os.path.join(self.chain_dir, f"{idx}.json")
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    block = json.load(fh)
            except (OSError, ValueError) as exc:
                print(f"[CHAIN] Failed to load {path}: {exc}")
                break
            if block.get("Index") != len(self.chain):
                print(f"[CHAIN] Gap before block file {path} — stopping restore")
                break
            self.chain.append(block)
        if len(self.chain) > 1:
            print(f"[CHAIN] Restored {len(self.chain) - 1} block(s) — height {self.height()}")
        if not self.validate_chain():
            print("[CHAIN] WARNING: restored chain failed validation")

    def _save_block(self, block: dict):
        path = os.path.join(self.chain_dir, f"{block['Index']}.json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(block, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)

    def _batch_path(self, index: int) -> str:
        return os.path.join(self.batch_dir, f"{index}.json")

    def load_batch(self, index: int):
        path = self._batch_path(index)
        if not os.path.exists(path):
            return None
        with open(path, "rb") as fh:
            return json.loads(fh.read())

    def _reconcile_index(self):
        """
        A crash between 'block written' and 'records marked anchored'
        leaves records in the mempool that are already on-chain. Fix
        them up from the stored batches.
        """
        pending = db.pending_records()
        if not pending or len(self.chain) <= 1:
            return
        waiting = {p["record_hash"] for p in pending}
        for block in self.chain[1:]:
            batch = self.load_batch(block["Index"])
            if not batch:
                continue
            hashes = batch["record_hashes"]
            hit = [(r["file_id"], i, merkle.merkle_proof(hashes, i))
                   for i, (r, h) in enumerate(zip(batch["records"], hashes)) if h in waiting]
            if hit:
                db.mark_anchored(hit, block["Index"])
                print(f"[CHAIN] Reconciled {len(hit)} record(s) into block #{block['Index']}")

    def rebuild_index(self) -> int:
        """The local index is a cache: rebuild it from the chain and its batches."""
        restored = 0
        for block in self.chain[1:]:
            batch = self.load_batch(block["Index"]) or self._fetch_batch(block["Batch CID"])
            if not batch:
                print(f"[CHAIN] Batch for block #{block['Index']} is unavailable")
                continue
            hashes = batch["record_hashes"]
            if merkle.merkle_root(hashes) != block["Merkle Root"]:
                print(f"[CHAIN] Batch for block #{block['Index']} does not match its Merkle root")
                continue
            for i, (r, h) in enumerate(zip(batch["records"], hashes)):
                db.restore_record(r, h, block["Index"], i, merkle.merkle_proof(hashes, i),
                                  block["Timestamp"] / 1000.0)
                restored += 1
        return restored

    def _fetch_batch(self, batch_cid: str):
        for target in self.batch_targets:
            try:
                data = target.get(batch_cid, timeout=20)
                if compute_cid(data) == batch_cid:
                    return json.loads(data)
            except Exception:
                continue
        return None

    # =====================================================
    # Accessors
    # =====================================================
    def height(self) -> int:
        return self.chain[-1]["Index"]

    def get_latest_block(self) -> dict:
        return self.chain[-1]

    def headers(self, start: int = 0) -> list:
        with self.lock:
            return [dict(b) for b in self.chain[max(0, start):]]

    def validate_chain(self) -> bool:
        with self.lock:
            return verify_header_chain(self.chain)

    # =====================================================
    # Step 7 — admit and receipt
    # =====================================================
    def admit(self, record: dict, policy=None) -> dict:
        problem = rec.validate_shape(record)
        if problem:
            raise AdmissionError(f"malformed record: {problem}")

        if not rec.verify_signature(record):
            raise AdmissionError("owner signature is invalid", 403)

        age_s = time.time() - record["ts"] / 1000.0
        if abs(age_s) > Config.REPLAY_WINDOW_SECONDS:
            raise AdmissionError(
                f"record timestamp is {round(age_s)} s old "
                f"(window {Config.REPLAY_WINDOW_SECONDS} s)")

        profile = record["profile"]
        if profile not in self.directory.profiles:
            raise AdmissionError(f"unknown authority profile '{profile}'")
        if not rec.verify_ek(record, self.directory.profile_pk(profile)):
            raise AdmissionError("E(K) validity proof fails for this record's label", 403)

        if policy is not None and credentials.policy_id(policy) != record["policy_id"]:
            raise AdmissionError("policy does not hash to the record's policyID")

        r_hash = rec.record_hash(record)
        receipt = rec.sign_receipt(r_hash, self.node_sk, self.node_pk)

        # Durable BEFORE the receipt leaves the node.
        if not db.admit_record(record, r_hash, policy, receipt):
            existing = db.get_record_by_hash(r_hash)
            if existing:
                return existing["receipt"]              # same record again: idempotent
            raise AdmissionError("a different record already uses this fileID", 409)
        return receipt

    # =====================================================
    # Step 8 — dual-trigger batching
    # =====================================================
    def mempool_status(self) -> dict:
        pending = db.pending_records()
        oldest_wait = time.time() - pending[0]["admitted_at"] if pending else 0.0
        return {
            "pending_count": len(pending),
            "threshold": Config.BATCH_MAX_RECORDS,
            "delta_s": Config.BATCH_MAX_WAIT_S,
            "oldest_wait_s": round(oldest_wait, 2),
            "ready": bool(pending) and (len(pending) >= Config.BATCH_MAX_RECORDS
                                        or oldest_wait >= Config.BATCH_MAX_WAIT_S),
            "pending": pending,
        }

    def close_batch_if_due(self, force: bool = False):
        # Readers of the chain are not blocked while a batch is being
        # replicated off-chain; only the append itself takes self.lock.
        with self._anchor_lock:
            status = self.mempool_status()
            if not status["pending"]:
                return None
            if not (force or status["ready"]):
                return None
            trigger = ("size" if status["pending_count"] >= Config.BATCH_MAX_RECORDS
                       else "forced" if force and not status["ready"] else "time")
            return self._anchor(status["pending"][:Config.BATCH_MAX_RECORDS], trigger)

    # =====================================================
    # Step 9 — anchor
    # =====================================================
    def _anchor(self, entries: list, trigger: str):
        started = time.perf_counter()
        previous = self.get_latest_block()
        index = previous["Index"] + 1

        hashes = [e["record_hash"] for e in entries]
        root = merkle.merkle_root(hashes)

        batch = {
            "index": index,
            "previous_hash": previous["Block Hash"],
            "merkle_root": root,
            "record_hashes": hashes,
            "records": [e["record"] for e in entries],
        }
        batch_bytes = canon(batch)
        batch_cid = compute_cid(batch_bytes)          # named locally, no provider round

        # Off-chain, full replication. The batch is tiny (about 1.5 KB
        # per record), so copies are cheaper than erasure coding.
        replicas = self._replicate(batch_cid, batch_bytes)
        if not replicas:
            print(f"[CHAIN] Batch #{index} could not be stored off-chain — "
                  f"{len(entries)} record(s) stay in the mempool")
            return None
        with open(self._batch_path(index), "wb") as fh:
            fh.write(batch_bytes)
            fh.flush()
            os.fsync(fh.fileno())

        validator = self.consensus.select_validator_slot()[0] if self.consensus else "Node_A"
        timestamp = now_ms()
        block = {
            "Index": index,
            "Timestamp": timestamp,
            "Previous Hash": previous["Block Hash"],
            "Batch CID": batch_cid,
            "Merkle Root": root,
            "Validator": validator,
            "Record Count": len(entries),
            "Block Hash": compute_block_hash(previous["Block Hash"], batch_cid, root,
                                             timestamp, validator),
        }

        # Commit: chain first, then index each record with its proof.
        self._save_block(block)
        with self.lock:
            self.chain.append(block)
        db.mark_anchored(
            [(e["file_id"], i, merkle.merkle_proof(hashes, i)) for i, e in enumerate(entries)],
            index)

        if self.consensus:
            self.consensus.distribute_minting_incentive(validator)
            db.update_validator_reward(validator, Config.BLOCK_REWARD)

        self.last_batch = {
            "index": index, "records": len(entries), "trigger": trigger,
            "replicas": replicas, "batch_bytes": len(batch_bytes),
            "anchor_ms": round((time.perf_counter() - started) * 1000, 2),
            "max_wait_s": round(time.time() - entries[0]["admitted_at"], 2),
        }
        print(f"[CHAIN] Block #{index} | {len(entries)} record(s) | trigger: {trigger} | "
              f"replicas: {', '.join(replicas)} | {self.last_batch['anchor_ms']} ms")
        return block

    def _replicate(self, batch_cid: str, batch_bytes: bytes) -> list:
        if not self.batch_targets:
            return ["local"]

        def put(target):
            try:
                target.put(batch_cid, batch_bytes, timeout=60)
                return target.id
            except Exception as exc:
                print(f"[CHAIN] Batch replica {target.id} failed: {exc}")
                return None

        with ThreadPoolExecutor(max_workers=len(self.batch_targets)) as ex:
            return [r for r in ex.map(put, self.batch_targets) if r]
