import hashlib
import json
import os
import time

from config import Config
from storage.filebase_uploader import FilebaseUploader

CHAIN_DIR = "chain_data"
MEMPOOL_FILE = os.path.join(CHAIN_DIR, "mempool.json")

# Genesis must be byte-identical on every run, or its hash changes and
# block #1's "Previous Hash" no longer matches — the chain then fails
# validation after any restart. A fixed timestamp is what makes the
# genesis hash a constant.
GENESIS_TIMESTAMP = 0.0


class HybridBlockchainEngine:
    def __init__(self, uploader=None):
        self.chain = []
        self.mempool = []

        # Injected so raw blocks travel the same dual-provider path as
        # user assets. Falls back to Filebase-only when nothing is passed
        # (keeps this class usable standalone in tests).
        self.uploader = uploader if uploader is not None else FilebaseUploader()

        os.makedirs(CHAIN_DIR, exist_ok=True)

        self.create_genesis_block()
        self._load_chain_from_disk()
        self._load_mempool()

    # =====================================================
    # Genesis
    # =====================================================
    def create_genesis_block(self):
        genesis_block = {
            "Index": 0,
            "Timestamp": GENESIS_TIMESTAMP,
            "Previous Hash": "0" * 64,
            "Block CID": "GENESIS",
            "Validator": "Network_Genesis_Core",
        }

        genesis_block["Block Hash"] = hashlib.sha256(
            json.dumps(genesis_block, sort_keys=True).encode("utf-8")
        ).hexdigest()

        self.chain.append(genesis_block)

    # =====================================================
    # Persistence
    # =====================================================
    def _load_chain_from_disk(self):
        """
        Rebuild the chain from chain_data/<index>.json.

        Without this the in-memory chain restarts at height 0 on every
        run, so the next mint reuses index 1 and overwrites both the
        local block file and the object already in the ledger bucket.
        """
        try:
            import jsonpickle
        except ImportError:
            print("[CHAIN] jsonpickle not available — chain not restored")
            return

        indices = []
        for name in os.listdir(CHAIN_DIR):
            stem, ext = os.path.splitext(name)
            if ext == ".json" and stem.isdigit():
                indices.append(int(stem))

        loaded = 0
        for idx in sorted(indices):
            path = os.path.join(CHAIN_DIR, f"{idx}.json")
            try:
                with open(path, "r", encoding="utf-8") as fp:
                    block = jsonpickle.decode(fp.read())
                if not isinstance(block, dict) or "Block Hash" not in block:
                    print(f"[CHAIN] Skipping malformed block file: {path}")
                    continue
                self.chain.append(block)
                loaded += 1
            except Exception as exc:
                print(f"[CHAIN] Failed to load {path}: {exc}")

        if loaded:
            print(f"[CHAIN] Restored {loaded} block(s) — height {self.get_latest_block()['Index']}")

        if not self.validate_chain():
            print("[CHAIN] WARNING: restored chain failed hash-link validation")

    def _load_mempool(self):
        """
        Restore transactions that were queued but never minted.

        The mempool is the only place a submitted transaction lives
        between submission and minting. Losing it on restart strands
        those rows in SQLite with an empty block_cid, permanently
        unanchored.
        """
        if not os.path.exists(MEMPOOL_FILE):
            return
        try:
            with open(MEMPOOL_FILE, "r", encoding="utf-8") as fp:
                pending = json.load(fp)
            if isinstance(pending, list):
                self.mempool = pending
                if pending:
                    print(f"[CHAIN] Restored {len(pending)} pending transaction(s) from mempool")
        except Exception as exc:
            print(f"[CHAIN] Failed to restore mempool: {exc}")

    def _save_mempool(self):
        try:
            with open(MEMPOOL_FILE, "w", encoding="utf-8") as fp:
                json.dump(self.mempool, fp, default=str)
        except Exception as exc:
            print(f"[CHAIN] Failed to persist mempool: {exc}")

    def _save_block(self, block):
        try:
            import jsonpickle

            path = os.path.join(CHAIN_DIR, f"{block['Index']}.json")
            with open(path, "w", encoding="utf-8") as fp:
                fp.write(jsonpickle.encode(block))
        except Exception as exc:
            print(f"[CHAIN SAVE WARNING] {exc}")

    # =====================================================
    # Chain accessors
    # =====================================================
    def get_latest_block(self):
        return self.chain[-1]

    def validate_chain(self) -> bool:
        for i in range(1, len(self.chain)):
            if self.chain[i].get("Previous Hash") != self.chain[i - 1].get("Block Hash"):
                return False
        return True

    # =====================================================
    # Mempool
    # =====================================================
    def add_transaction_to_mempool(self, valid_tx_data):
        self.mempool.append(valid_tx_data)
        self._save_mempool()
        return True

    def calculate_current_batch_size(self, potential_batch):
        serialized = json.dumps(potential_batch, default=str, sort_keys=True)
        return len(serialized.encode("utf-8"))

    def get_mempool_size_bytes(self):
        return self.calculate_current_batch_size(self.mempool)

    # =====================================================
    # Block Ready Condition
    # MIN_TRANSACTIONS_PER_BLOCK transactions OR 1 MB
    # =====================================================
    def is_batch_ready(self):
        if not self.mempool:
            return False

        return (
            self.get_mempool_size_bytes() >= Config.MAX_BLOCK_SIZE_BYTES
            or len(self.mempool) >= Config.MIN_TRANSACTIONS_PER_BLOCK
        )

    def assemble_valid_batch(self):
        """
        Select transactions that fit within the block size limit.

        Does NOT remove them from the mempool — removal happens only
        after the raw block is confirmed stored. Draining first means a
        failed upload silently destroys the batch.
        """
        current_batch = []

        for tx in list(self.mempool):
            candidate = current_batch + [tx]
            if self.calculate_current_batch_size(candidate) <= Config.MAX_BLOCK_SIZE_BYTES:
                current_batch.append(tx)
            else:
                break

        return current_batch

    def _drain_batch(self, tx_batch):
        """Remove a successfully minted batch from the mempool."""
        for tx in tx_batch:
            try:
                self.mempool.remove(tx)
            except ValueError:
                pass
        self._save_mempool()

    # =====================================================
    # Minting
    # =====================================================
    def process_and_mint_batch(self, selected_validator):
        if not self.is_batch_ready():
            return None

        tx_batch = self.assemble_valid_batch()
        if not tx_batch:
            return None

        previous_block = self.get_latest_block()
        next_index = previous_block["Index"] + 1

        # ====================================
        # RAW BLOCK HASH
        # ====================================
        raw_block_hash = hashlib.sha256(
            json.dumps(tx_batch, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

        raw_block_payload = {
            "index": next_index,
            "transactions": tx_batch,
            "transaction_count": len(tx_batch),
            "raw_block_hash": raw_block_hash,
            "timestamp": time.time(),
            "previous_hash": previous_block["Block Hash"],
        }

        raw_block_filename = f"raw_block_ledger_height_{next_index}.json"

        # ====================================
        # Upload Raw Block — Bucket B (ledger)
        #
        # The mempool is left intact until this succeeds. On failure the
        # batch stays queued and the next attempt retries it, rather than
        # the transactions vanishing with no block to show for them.
        # ====================================
        try:
            block_cid = self.uploader.upload_data(
                raw_block_payload,
                raw_block_filename,
                bucket_type="block",
            )
        except Exception as exc:
            print(f"[CHAIN] Raw block upload failed — {len(tx_batch)} tx remain queued: {exc}")
            return None

        if not block_cid:
            print(f"[CHAIN] Raw block upload returned no CID — {len(tx_batch)} tx remain queued")
            return None

        # ====================================
        # Lightweight Hash Block
        # ====================================
        new_hash_block = {
            "Index": next_index,
            "Timestamp": time.time(),
            "Previous Hash": previous_block["Block Hash"],
            "CID": block_cid,
            "Block CID": block_cid,
            "Validator": selected_validator,
            "Transaction Count": len(tx_batch),
            "Raw Block Hash": raw_block_hash,
            "Transaction Hashes": [tx.get("tx_hash") for tx in tx_batch],
        }

        # ====================================
        # Thesis Formula
        # Bhash = SHA256(Braw || PrevHash)
        # ====================================
        combined_string = raw_block_hash + previous_block["Block Hash"]
        new_hash_block["Block Hash"] = hashlib.sha256(
            combined_string.encode("utf-8")
        ).hexdigest()

        # Commit: append, persist, then drain the mempool.
        self.chain.append(new_hash_block)
        self._save_block(new_hash_block)
        self._drain_batch(tx_batch)

        return new_hash_block