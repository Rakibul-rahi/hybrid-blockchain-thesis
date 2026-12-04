# ============================================================
# security/encryption.py — AES-256-GCM file encryption
#
# Revision 3 trust rule: the key K and the plain file exist only on
# the user's device. This module is therefore imported by the CLIENT
# only. The node, the storage endpoints and the authorities never
# call it.
#
# The earlier prototype derived the key from the sender and receiver
# e-mail addresses, so anyone who knew the two addresses could derive
# the key. K is now 256 random bits per file; the only way to obtain
# it is t-of-m threshold decryption of E(K).
#
#   C = AES-256-GCM(K, N, F)       C includes the 128-bit tag
#
# The fileID is bound in as associated data, so a ciphertext cannot
# be passed off as belonging to another record.
# ============================================================

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32       # 256-bit key
NONCE_BYTES = 12     # 96-bit nonce, the size GCM is specified for
TAG_BYTES = 16       # 128-bit tag


class DecryptionError(Exception):
    """The tag check failed: the ciphertext or the key is wrong."""


def new_key() -> bytes:
    return os.urandom(KEY_BYTES)


def new_nonce() -> bytes:
    return os.urandom(NONCE_BYTES)


def encrypt(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    return AESGCM(key).encrypt(nonce, plaintext, aad)


def decrypt(key: bytes, nonce: bytes, ciphertext: bytes, aad: bytes = b"") -> bytes:
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag:
        raise DecryptionError(
            "AES-GCM tag check failed: the ciphertext was altered or the key is wrong"
        )


# ── File envelope ───────────────────────────────────────────
# The file name travels inside the encrypted payload so a reader gets
# it back without the public record having to reveal it.
def pack_file(name: str, data: bytes) -> bytes:
    raw = name.encode("utf-8")[:65535]
    return len(raw).to_bytes(2, "big") + raw + data


def unpack_file(payload: bytes):
    if len(payload) < 2:
        raise DecryptionError("decrypted payload is too short")
    n = int.from_bytes(payload[:2], "big")
    if len(payload) < 2 + n:
        raise DecryptionError("decrypted payload is malformed")
    return payload[2:2 + n].decode("utf-8", "replace"), payload[2 + n:]


def cipher_info() -> dict:
    return {
        "algorithm": "AES-256-GCM",
        "key_bits": KEY_BYTES * 8,
        "nonce_bits": NONCE_BYTES * 8,
        "tag_bits": TAG_BYTES * 8,
        "key_source": "random per file, locked with TDH2",
        "aad": "fileID",
    }
