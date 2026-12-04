# ============================================================
# authority/checks.py — what one authority does with a request
#
# A reader sends (R, policy, proof, nonce) to all m authorities of
# the record's profile at once. Each authority runs FIVE checks, all
# of them local computation (nothing is fetched, so the authority
# branch stays one network round):
#
#   1. The owner's ECDSA signature on R is valid.
#        stops forged or altered records
#   2. The label recomputed from R (fileID, policyID, owner key)
#      matches E(K), and the TDH2 validity proof verifies.
#        stops copying an encrypted key into another record (Hole 1)
#   3. The policy sent with the request hashes to the policyID in R.
#        stops swapping in an easier policy
#   4. The timestamp in the nonce is inside the freshness window and
#      the nonce names this record.
#        stops old requests replayed later or against another file
#   5. The access proof satisfies the policy and is bound to the nonce.
#        stops readers without a credential, and proofs moved to
#        another one-time key (Hole 2)
#
# If all five pass, the authority computes its partial decryption
# with a DLEQ proof and encrypts both to the reader's one-time key.
# The authority never sees K: one partial decryption alone is useless.
# ============================================================

import time

from core import record as rec
from core.util import b64d, b64e, canon
from security import credentials, reply_box, tdh2

CHECK_NAMES = {
    1: "owner signature",
    2: "label / validity proof",
    3: "policy hash",
    4: "freshness",
    5: "access proof",
}


class Rejected(Exception):
    def __init__(self, check: int, reason: str):
        super().__init__(reason)
        self.check = check
        self.reason = reason

    def to_json(self) -> dict:
        return {"ok": False, "check": self.check,
                "check_name": CHECK_NAMES.get(self.check, "request"), "error": self.reason}


def reply_aad(authority_id: str, nonce: dict) -> bytes:
    """Binds an encrypted reply to the authority that made it and to this request."""
    return b"LAJTS/reply/v1" + authority_id.encode() + rec.nonce_bytes(nonce)


def process(request: dict, *, authority_id: str, index: int, shares: dict,
            profile_pks: dict, freshness_s: float, allow_ablation: bool = False,
            byzantine: bool = False) -> dict:
    """
    Run the five checks and build the reply.

    shares       profile name -> this authority's key share
    profile_pks  profile name -> tdh2.PublicKey
    """
    record = request.get("record")
    policy = request.get("policy")
    proof = request.get("proof")
    nonce = request.get("nonce")

    problem = rec.validate_shape(record)
    if problem:
        raise Rejected(1, f"malformed record: {problem}")
    if not isinstance(policy, dict) or not isinstance(proof, dict) or not isinstance(nonce, dict):
        raise Rejected(3, "policy, proof and nonce are required")

    ablation = request.get("ablation") or {}
    if ablation and not allow_ablation:
        raise Rejected(2, "this authority does not accept ablation requests")
    skip_label = bool(ablation.get("no_label_check"))
    plain_reply = bool(ablation.get("plain_reply"))

    profile = record["profile"]
    if profile not in shares or profile not in profile_pks:
        raise Rejected(2, f"this authority holds no key share for profile '{profile}'")
    pk = profile_pks[profile]

    # 1 — owner signature
    if not rec.verify_signature(record):
        raise Rejected(1, "owner signature on the record is invalid")

    # 2 — label and validity proof
    ct = b64d(record["ek"])
    label = rec.record_label(record)
    if (pk.t, pk.m) != (record["t"], record["m"]):
        raise Rejected(2, "record thresholds do not match the profile")
    if not skip_label and not tdh2.verify_ciphertext(pk, ct, label):
        raise Rejected(2, "E(K) does not verify under this record's label")

    # 3 — policy hash
    if credentials.policy_id(policy) != record["policy_id"]:
        raise Rejected(3, "policy does not hash to the policyID in the record")

    # 4 — freshness, and the nonce names this record
    try:
        age_s = time.time() - int(nonce["ts"]) / 1000.0
        epk = b64d(nonce["epk"])
    except (KeyError, TypeError, ValueError):
        raise Rejected(4, "malformed nonce")
    if abs(age_s) > freshness_s:
        raise Rejected(4, f"stale request: nonce is {round(age_s, 1)} s old "
                          f"(window {freshness_s} s)")
    if nonce.get("record") != rec.record_hash(record):
        raise Rejected(4, "nonce names a different record")
    if len(epk) != reply_box.EPK_BYTES:
        raise Rejected(4, "nonce carries no valid one-time public key")

    # 5 — access proof, bound to the nonce (and so to the one-time key)
    ok, reason = credentials.verify_proof(policy, proof, rec.nonce_bytes(nonce))
    if not ok:
        raise Rejected(5, reason)

    share = tdh2.share_decrypt(pk, ct, label, index, shares[profile], check=False)
    if byzantine:
        # Fault injection for the Part C test: a wrong partial
        # decryption. Its DLEQ proof cannot verify.
        wrong = bytearray(share)
        wrong[-1] ^= 0x01
        share = bytes(wrong)

    payload = canon({"authority": authority_id, "index": index, "share": b64e(share)})
    if plain_reply:
        return {"ok": True, "authority": authority_id, "index": index,
                "plain": b64e(payload)}
    box = reply_box.seal(epk, payload, reply_aad(authority_id, nonce))
    return {"ok": True, "authority": authority_id, "index": index, "box": b64e(box)}
