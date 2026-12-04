# ============================================================
# blockchain/merkle.py — Merkle tree over the records of a batch
#
# The root is one hash that commits to every record in the batch.
# A Merkle proof is the few sibling hashes that prove one record
# belongs to a batch, without downloading the batch.
#
# Leaves and inner nodes are hashed with different prefixes (0x00 /
# 0x01) so an inner node can never be presented as a leaf. An odd
# node at the end of a level is carried up unchanged.
# ============================================================

import hashlib


def _leaf(record_hash_hex: str) -> bytes:
    return hashlib.sha256(b"\x00" + bytes.fromhex(record_hash_hex)).digest()


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def _levels(record_hashes) -> list:
    level = [_leaf(h) for h in record_hashes]
    levels = [level]
    while len(level) > 1:
        nxt = [_node(level[i], level[i + 1]) if i + 1 < len(level) else level[i]
               for i in range(0, len(level), 2)]
        levels.append(nxt)
        level = nxt
    return levels


def merkle_root(record_hashes) -> str:
    if not record_hashes:
        return "0" * 64
    return _levels(record_hashes)[-1][0].hex()


def merkle_proof(record_hashes, index: int) -> list:
    """Sibling hashes from the leaf up to the root."""
    proof = []
    for level in _levels(record_hashes)[:-1]:
        sibling = index ^ 1
        if sibling < len(level):
            proof.append({"side": "L" if sibling < index else "R",
                          "hash": level[sibling].hex()})
        index //= 2
    return proof


def verify_proof(record_hash_hex: str, proof: list, root_hex: str) -> bool:
    try:
        acc = _leaf(record_hash_hex)
        for step in proof:
            sibling = bytes.fromhex(step["hash"])
            acc = _node(sibling, acc) if step["side"] == "L" else _node(acc, sibling)
        return acc.hex() == root_hex
    except (KeyError, TypeError, ValueError):
        return False
