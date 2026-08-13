# ============================================================
# blockchain/hash_block_generation.py
#
# Supervisor এর hash_block_generation.py এর MODIFIED VERSION
#
# কী change হলো:
#   PoW mining loop সরিয়ে PoS validator selection যোগ হলো
#   বাকি সব (block structure, previous hash, etc.) same রাখা হলো
# ============================================================

import hashlib
import json
import time
import os
import jsonpickle
from blockchain.pos_consensus import ProofOfStakeEngine

# Global PoS instance
pos = ProofOfStakeEngine()


def hash_block_generation(cid: str, block_index: int, previous_hash: str) -> dict:
    """
    Supervisor এর hash_block_generation() function এর modified version।

    পরিবর্তন:
        আগে → PoW: while hash[:2] != "00" loop চালাতো
        এখন → PoS: validator select করে, সাথে সাথে block তৈরি হয়

    Block structure same রাখা হয়েছে supervisor এর মতো:
        Index, Timestamp, Previous Hash, CID, Block Hash, Validator
    """

    # ── Step 1: PoS দিয়ে Validator select করো ─────────────
    # Supervisor এ এখানে ছিল PoW mining loop
    # আমরা সেটা replace করলাম PoS দিয়ে
    validator_name, validator_info = pos.select_validator_slot()

    # ── Step 2: Block তৈরি করো ────────────────────────────
    # Block structure supervisor এর মতোই রাখা হয়েছে
    # শুধু "Nonce" এর বদলে "Validator" যোগ হয়েছে
    timestamp = time.time()

    block = {
        "Index":         block_index,
        "Timestamp":     timestamp,
        "Previous Hash": previous_hash,
        "CID":           cid,           # Raw block এর IPFS CID
        "Validator":     validator_name, # PoS এ কে block বানালো
        "Validator Address": validator_info['address'],
        "Stake":         validator_info['stake']
    }

    # ── Step 3: Block এর Hash বানাও ───────────────────────
    # এই অংশ supervisor এর মতোই রাখা হয়েছে
    json_format   = json.dumps(block, sort_keys=True).encode()
    block_hash    = hashlib.sha256(json_format).hexdigest()
    block["Block Hash"] = block_hash

    print(f"[BLOCK] Hash Block #{block_index} created")
    print(f"[BLOCK] Hash: {block_hash[:20]}...")
    print(f"[BLOCK] Validator: {validator_name} (PoS)")

    return block


def generate_genesis_block() -> dict:
    """
    Genesis block (প্রথম block) তৈরি করে।
    Supervisor এর system এ manually করতে হতো।
    """
    return hash_block_generation(
        cid="GENESIS",
        block_index=0,
        previous_hash="0" * 64
    )
