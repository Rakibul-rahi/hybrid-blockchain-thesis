# ============================================================
# security/signing.py — ECDSA P-256 signatures
#
# Used for three things:
#   * the owner's signature on a file record
#   * the node's signature on an admission receipt
#   * the fallback (non-BBS) credential scheme
#
# Public keys are compressed points in hex (66 chars) and signatures
# are raw r||s (64 bytes), which keeps a file record near 1.5 KB.
# ============================================================

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature, encode_dss_signature,
)

from core.util import b64d, b64e

_CURVE = ec.SECP256R1()


def generate_private_key():
    return ec.generate_private_key(_CURVE)


def private_to_pem(sk) -> str:
    return sk.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")


def private_from_pem(pem: str):
    return serialization.load_pem_private_key(pem.encode("ascii"), password=None)


def public_hex(sk) -> str:
    return sk.public_key().public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.CompressedPoint,
    ).hex()


def sign(sk, message: bytes) -> str:
    r, s = decode_dss_signature(sk.sign(message, ec.ECDSA(hashes.SHA256())))
    return b64e(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def verify(public_key_hex: str, message: bytes, signature: str) -> bool:
    try:
        pk = ec.EllipticCurvePublicKey.from_encoded_point(_CURVE, bytes.fromhex(public_key_hex))
        raw = b64d(signature)
        if len(raw) != 64:
            return False
        der = encode_dss_signature(int.from_bytes(raw[:32], "big"),
                                   int.from_bytes(raw[32:], "big"))
        pk.verify(der, message, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
