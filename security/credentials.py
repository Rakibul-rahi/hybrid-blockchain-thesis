# ============================================================
# security/credentials.py — access credentials and proofs
#
# One slot, two interchangeable schemes:
#
#   "bbs"    BBS signatures over BLS12-381 (ursa-bbs-signatures).
#            The reader derives a zero-knowledge proof that reveals
#            only the attributes the policy asks for (selective
#            disclosure) and is unlinkable across requests.
#
#   "ecdsa"  The fallback named in the Revision 3 document: an
#            issuer-signed ECDSA credential bound to the holder's
#            key. Same pipeline shape, but the authorities see the
#            holder's public key, so reader privacy is weaker.
#
# In both schemes the proof is bound to a nonce. In this system the
# nonce contains the reader's one-time public key, which is what ties
# an access proof to the key the replies are encrypted to.
#
# A policy is a small public JSON object:
#   {"scheme": "bbs", "issuer_pk": "...", "require": {"role": "member"}}
# and its policy ID is the SHA-256 of its canonical form, so the rule
# cannot be swapped after the record is signed.
# ============================================================

import secrets

from core.util import b64d, b64e, canon, sha256_hex
from security import signing

try:
    import ursa_bbs_signatures as _bbs
    BBS_AVAILABLE = True
except Exception:                                    # library or DLL missing
    _bbs = None
    BBS_AVAILABLE = False

DEFAULT_SCHEME = "bbs" if BBS_AVAILABLE else "ecdsa"


class CredentialError(Exception):
    pass


def policy_id(policy: dict) -> str:
    return sha256_hex(canon(policy))


def make_policy(scheme: str, issuer_pk: str, require: dict, description: str = "") -> dict:
    policy = {
        "scheme": scheme,
        "issuer_pk": issuer_pk,
        "require": {str(k): str(v) for k, v in sorted(require.items())},
    }
    if description:
        policy["description"] = description
    return policy


def _attr_messages(attributes: dict) -> list:
    return [f"{k}={attributes[k]}" for k in sorted(attributes)]


def _check_scheme(scheme: str):
    if scheme == "bbs" and not BBS_AVAILABLE:
        raise CredentialError("BBS library is not installed; use the 'ecdsa' fallback scheme")
    if scheme not in ("bbs", "ecdsa"):
        raise CredentialError(f"unknown credential scheme '{scheme}'")


# ── Issuer ──────────────────────────────────────────────────
def issuer_keygen(scheme: str) -> dict:
    _check_scheme(scheme)
    if scheme == "bbs":
        kp = _bbs.BlsKeyPair.generate_g2()
        return {"scheme": "bbs", "sk": b64e(bytes(kp.secret_key)), "pk": b64e(bytes(kp.public_key))}
    sk = signing.generate_private_key()
    return {"scheme": "ecdsa", "sk": signing.private_to_pem(sk), "pk": signing.public_hex(sk)}


def issue(issuer_key: dict, attributes: dict, holder_pk: str = "") -> dict:
    """Sign a credential over the given attributes."""
    scheme = issuer_key["scheme"]
    _check_scheme(scheme)
    attributes = {str(k): str(v) for k, v in attributes.items()}
    for k, v in attributes.items():
        if "=" in k or not k:
            raise CredentialError("attribute names must be non-empty and contain no '='")

    if scheme == "bbs":
        # A random serial makes every credential distinct. It is never
        # revealed, so it does not make presentations linkable.
        attrs = dict(attributes)
        attrs["_serial"] = secrets.token_hex(16)
        messages = _attr_messages(attrs)
        kp = _bbs.BlsKeyPair.from_secret_key(b64d(issuer_key["sk"]))
        signature = _bbs.sign(_bbs.SignRequest(kp, messages))
        return {"scheme": "bbs", "issuer_pk": issuer_key["pk"],
                "messages": messages, "signature": b64e(bytes(signature))}

    if not holder_pk:
        raise CredentialError("the ecdsa scheme binds the credential to a holder public key")
    body = {"attributes": attributes, "holder_pk": holder_pk}
    sk = signing.private_from_pem(issuer_key["sk"])
    return {"scheme": "ecdsa", "issuer_pk": issuer_key["pk"], **body,
            "signature": signing.sign(sk, canon(body))}


def credential_attributes(credential: dict) -> dict:
    if credential["scheme"] == "bbs":
        return dict(m.split("=", 1) for m in credential["messages"] if not m.startswith("_"))
    return dict(credential["attributes"])


def satisfies(credential: dict, policy: dict) -> bool:
    """Could this credential answer this policy? (client-side pre-check)"""
    if credential.get("scheme") != policy.get("scheme"):
        return False
    if credential.get("issuer_pk") != policy.get("issuer_pk"):
        return False
    attrs = credential_attributes(credential)
    return all(attrs.get(k) == v for k, v in policy.get("require", {}).items())


# ── Holder: derive a proof bound to a nonce ─────────────────
def derive_proof(credential: dict, policy: dict, nonce: bytes, holder_sk=None) -> dict:
    if not satisfies(credential, policy):
        raise CredentialError("this credential does not satisfy the policy")
    scheme = credential["scheme"]
    _check_scheme(scheme)
    required = {f"{k}={v}" for k, v in policy.get("require", {}).items()}

    if scheme == "bbs":
        messages = credential["messages"]
        pt = _bbs.ProofMessageType
        proof_msgs = [
            _bbs.ProofMessage(m, pt.Revealed if m in required else pt.HiddenProofSpecificBlinding)
            for m in messages
        ]
        key = _bbs.BlsKeyPair(b64d(credential["issuer_pk"])).get_bbs_key(len(messages))
        proof = _bbs.create_proof(_bbs.CreateProofRequest(
            key, proof_msgs, b64d(credential["signature"]), nonce))
        return {"scheme": "bbs", "proof": b64e(bytes(proof)),
                "revealed": [m for m in messages if m in required]}

    if holder_sk is None:
        raise CredentialError("the ecdsa scheme needs the holder's private key")
    return {"scheme": "ecdsa", "credential": credential,
            "holder_sig": signing.sign(holder_sk, b"LAJTS/access-proof/v1" + nonce)}


# ── Verifier (each authority) ───────────────────────────────
def verify_proof(policy: dict, proof: dict, nonce: bytes):
    """
    Returns (ok, reason). ok is True only if the proof shows a
    credential from the policy's issuer that satisfies the policy AND
    the proof is bound to exactly this nonce.
    """
    try:
        scheme = policy.get("scheme")
        if proof.get("scheme") != scheme:
            return False, "proof scheme does not match the policy"
        _check_scheme(scheme)
        required = {f"{k}={v}" for k, v in policy.get("require", {}).items()}

        if scheme == "bbs":
            revealed = list(proof.get("revealed", []))
            if not required.issubset(revealed):
                return False, "proof does not reveal the attributes the policy requires"
            raw = b64d(proof["proof"])
            count = _bbs.get_total_message_count(raw)
            key = _bbs.BlsKeyPair(b64d(policy["issuer_pk"])).get_bbs_key(count)
            ok = _bbs.verify_proof(_bbs.VerifyProofRequest(key, raw, revealed, nonce))
            return (True, "") if ok else (False, "BBS proof invalid or bound to a different nonce")

        cred = proof.get("credential") or {}
        if cred.get("issuer_pk") != policy.get("issuer_pk"):
            return False, "credential was not issued by the policy's issuer"
        body = {"attributes": cred.get("attributes", {}), "holder_pk": cred.get("holder_pk", "")}
        if not signing.verify(policy["issuer_pk"], canon(body), cred.get("signature", "")):
            return False, "issuer signature on the credential is invalid"
        attrs = body["attributes"]
        if not all(attrs.get(k) == v for k, v in policy.get("require", {}).items()):
            return False, "credential does not satisfy the policy"
        if not signing.verify(body["holder_pk"], b"LAJTS/access-proof/v1" + nonce,
                              proof.get("holder_sig", "")):
            return False, "holder signature is invalid or bound to a different nonce"
        return True, ""
    except Exception as exc:                          # malformed input is a rejection
        return False, f"malformed proof: {type(exc).__name__}"
