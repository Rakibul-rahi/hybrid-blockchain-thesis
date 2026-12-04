# ============================================================
# security/reply_box.py — replies only the reader can open
#
# Hole 2 in the Revision 3 document: a dishonest authority could
# forward a reader's request to the other authorities, collect their
# partial decryptions and rebuild K by itself.
#
# Fix: the reader makes a ONE-TIME key pair per request and puts the
# public half (epk) inside the nonce the access proof is bound to.
# Every authority encrypts its partial decryption to epk. A replayed
# request still names the reader's epk, so the replies come back as
# ciphertext the replayer cannot open, and the epk cannot be swapped
# because the proof would stop verifying.
#
# Construction: X25519 + HKDF-SHA256 + AES-256-GCM (ECIES).
#   box = sender_ephemeral_pub(32) | nonce(12) | ciphertext+tag
# ============================================================

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey, X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

EPK_BYTES = 32
_RAW = (serialization.Encoding.Raw, serialization.PublicFormat.Raw)


class ReplyBoxError(Exception):
    pass


def new_one_time_key():
    """Returns (private_key_object, public_key_bytes) for one request."""
    sk = X25519PrivateKey.generate()
    return sk, sk.public_key().public_bytes(*_RAW)


def _kdf(shared: bytes, sender_pub: bytes, epk: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b"LAJTS/reply-box/v1" + sender_pub + epk).derive(shared)


def seal(epk: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    if len(epk) != EPK_BYTES:
        raise ReplyBoxError("one-time public key has the wrong length")
    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(*_RAW)
    key = _kdf(eph.exchange(X25519PublicKey.from_public_bytes(epk)), eph_pub, epk)
    nonce = os.urandom(12)
    return eph_pub + nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def open_box(esk, box: bytes, aad: bytes = b"") -> bytes:
    if len(box) < EPK_BYTES + 12 + 16:
        raise ReplyBoxError("reply box is too short")
    sender_pub, nonce, body = box[:32], box[32:44], box[44:]
    epk = esk.public_key().public_bytes(*_RAW)
    try:
        key = _kdf(esk.exchange(X25519PublicKey.from_public_bytes(sender_pub)), sender_pub, epk)
        return AESGCM(key).decrypt(nonce, body, aad)
    except (InvalidTag, ValueError):
        raise ReplyBoxError("reply cannot be opened with this one-time key")
