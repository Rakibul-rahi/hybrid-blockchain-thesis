# ============================================================
# core/record.py — the self-contained file record R
#
# One small signed object holds everything needed to start reading
# a file, so nothing else has to be fetched first:
#
#   R = { fileID, owner public key, (k,n), endpoints, cid[1..n],
#         (t,m), E(K), N, policyID, timestamp }   + owner signature
#
# The manifest (shard CIDs and where they live) and the encrypted
# key E(K) are fields of the record, not separate objects. In
# Revision 3 the whole record is also what a reader sends to the
# authorities, so they can recompute the label themselves.
#
# Everything here is public data. Nothing in a record lets anyone
# derive K or the plain file.
# ============================================================

from core.util import b64d, canon, hash_parts, now_ms, sha256, sha256_hex
from security import signing, tdh2

RECORD_VERSION = 3


class RecordError(Exception):
    pass


def compute_label(file_id: str, policy_id: str, owner_pk: str) -> bytes:
    """L = SHA-256(fileID, policyID, owner public key)."""
    return hash_parts(b"LAJTS/label/v1",
                      bytes.fromhex(file_id), bytes.fromhex(policy_id), bytes.fromhex(owner_pk))


def record_label(record: dict) -> bytes:
    return compute_label(record["file_id"], record["policy_id"], record["owner_pk"])


def unsigned_view(record: dict) -> dict:
    return {k: v for k, v in record.items() if k != "sig"}


def record_hash(record: dict) -> str:
    """Hash of R. This is what the owner signs and what a batch commits to."""
    return sha256_hex(canon(unsigned_view(record)))


def build_record(*, file_id, owner_pk, k, n, shards, t, m, profile, ek, nonce,
                 policy_id, size, ts=None) -> dict:
    return {
        "v": RECORD_VERSION,
        "file_id": file_id,
        "owner_pk": owner_pk,
        "k": k, "n": n,
        "shards": shards,              # index i -> {"e": endpoint id, "cid": CID}
        "t": t, "m": m, "profile": profile,
        "ek": ek,                      # TDH2 ciphertext of K, base64url
        "nonce": nonce,                # AES-GCM nonce, base64url
        "policy_id": policy_id,
        "size": size,                  # ciphertext length in bytes
        "ts": ts if ts is not None else now_ms(),
    }


def sign_record(record: dict, owner_sk) -> dict:
    signed = dict(record)
    signed["sig"] = signing.sign(owner_sk, canon(unsigned_view(record)))
    return signed


def verify_signature(record: dict) -> bool:
    try:
        return signing.verify(record["owner_pk"], canon(unsigned_view(record)), record["sig"])
    except (KeyError, TypeError):
        return False


def _is_hex(value, nbytes=None) -> bool:
    if not isinstance(value, str):
        return False
    try:
        raw = bytes.fromhex(value)
    except ValueError:
        return False
    return nbytes is None or len(raw) == nbytes


def validate_shape(record) -> str:
    """Returns '' when the record is well formed, otherwise the reason."""
    if not isinstance(record, dict):
        return "record is not an object"
    if record.get("v") != RECORD_VERSION:
        return "unsupported record version"
    if not _is_hex(record.get("file_id"), 16):
        return "file_id must be 16 bytes of hex"
    if not _is_hex(record.get("owner_pk"), 33):
        return "owner_pk must be a compressed P-256 point"
    if not _is_hex(record.get("policy_id"), 32):
        return "policy_id must be a SHA-256 hash"
    for name in ("k", "n", "t", "m", "size", "ts"):
        if not isinstance(record.get(name), int) or isinstance(record.get(name), bool):
            return f"{name} must be an integer"
    k, n, t, m = record["k"], record["n"], record["t"], record["m"]
    if not (1 <= k <= n <= 255) or not (1 <= t <= m):
        return "thresholds out of range"
    if record["size"] <= 0:
        return "size must be positive"
    shards = record.get("shards")
    if not isinstance(shards, list) or len(shards) != n:
        return "shards must list exactly n entries"
    seen = set()
    for s in shards:
        if (not isinstance(s, dict) or not isinstance(s.get("e"), str)
                or not isinstance(s.get("cid"), str) or not s["cid"]):
            return "malformed shard entry"
        seen.add(s["e"])
    if len(seen) != n:
        return "every shard must be on a different endpoint"
    try:
        if len(b64d(record.get("ek", ""))) != tdh2.CT_BYTES:
            return "ek has the wrong length"
        if len(b64d(record.get("nonce", ""))) != 12:
            return "nonce must be 96 bits"
    except Exception:
        return "ek/nonce are not valid base64"
    if not isinstance(record.get("profile"), str) or not isinstance(record.get("sig"), str):
        return "profile and sig are required"
    return ""


def verify_ek(record: dict, profile_pk: tdh2.PublicKey) -> bool:
    """Check the TDH2 validity proof of E(K) under the record's own label."""
    if profile_pk.t != record["t"] or profile_pk.m != record["m"]:
        return False
    return tdh2.verify_ciphertext(profile_pk, b64d(record["ek"]), record_label(record))


# ── The nonce a reader's access proof is bound to ───────────
def make_nonce(record_hash_hex: str, epk_b64: str, rand_b64: str, ts=None) -> dict:
    """nonce = (timestamp, hash of R, one-time public key, random value)."""
    return {"ts": ts if ts is not None else now_ms(),
            "record": record_hash_hex, "epk": epk_b64, "rand": rand_b64}


def nonce_bytes(nonce: dict) -> bytes:
    return sha256(b"LAJTS/nonce/v1" + canon(nonce))


# ── Node receipt ────────────────────────────────────────────
def receipt_body(record_hash_hex: str, admitted_at_ms: int, node_pk: str) -> dict:
    return {"record": record_hash_hex, "admitted_at": admitted_at_ms, "node_pk": node_pk}


def sign_receipt(record_hash_hex: str, node_sk, node_pk: str) -> dict:
    body = receipt_body(record_hash_hex, now_ms(), node_pk)
    return {**body, "sig": signing.sign(node_sk, b"LAJTS/receipt/v1" + canon(body))}


def verify_receipt(receipt: dict, record_hash_hex: str, node_pk: str) -> bool:
    try:
        if receipt["record"] != record_hash_hex or receipt["node_pk"] != node_pk:
            return False
        body = receipt_body(receipt["record"], receipt["admitted_at"], receipt["node_pk"])
        return signing.verify(node_pk, b"LAJTS/receipt/v1" + canon(body), receipt["sig"])
    except (KeyError, TypeError):
        return False
