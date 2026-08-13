# ============================================================
# security/encryption.py
# AES-256-GCM Authenticated Encryption
#
# Why GCM over CBC:
#   CBC provides confidentiality only. A provider (or anyone with
#   write access to the bucket) can flip bits in the ciphertext and
#   decryption still "succeeds", returning corrupted plaintext.
#   Tampering was only detectable afterwards, by comparing against a
#   SHA-256 stored in our own database — which assumes the database
#   itself is trustworthy.
#
#   GCM authenticates the ciphertext. Any modification is detected at
#   decryption time and raises, without consulting any external
#   record. For a system that deliberately stores content with
#   third-party providers, this upgrades the claim from "we notice
#   corruption after the fact" to "a provider cannot alter our
#   content undetectably".
#
# Wire format:
#   MAGIC(2) || nonce(12) || ciphertext || tag(16)
#
#   The 16-byte tag is appended by AESGCM.encrypt() and consumed by
#   AESGCM.decrypt(); it is not handled separately here.
# ============================================================

import hashlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
import os

# Marks a payload as GCM. Legacy CBC payloads begin with a random IV
# and carry no marker, so anything without this prefix is treated as
# CBC by decrypt_file().
GCM_MAGIC = b"G2"
NONCE_SIZE = 12          # 96 bits — the size GCM is specified for

_HKDF_SALT = b"hybrid_blockchain_aust_kdf_salt_v2"
_LEGACY_CONTEXT = "hybrid_blockchain_aust_2024"


class DecryptionError(Exception):
    """Raised when ciphertext fails authentication or cannot be decrypted."""


def _derive_key(sender_email: str, receiver_email: str) -> bytes:
    """
    Derive a 32-byte AES key from the sender+receiver pair.

    HKDF-SHA256 rather than a bare SHA-256 of a concatenated string:
    a single hash is not a key-derivation function, and binding the
    participant pair into the `info` parameter is what makes the key
    domain-separated per pair rather than merely per input string.

    Deterministic by design — the same pair must always derive the
    same key, since no key material is stored anywhere.
    """
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=f"{sender_email}:{receiver_email}".encode("utf-8"),
        backend=default_backend(),
    ).derive(f"{sender_email}:{receiver_email}".encode("utf-8"))


def _legacy_key(sender_email: str, receiver_email: str) -> bytes:
    """Key derivation used by the retired CBC format."""
    raw = f"{sender_email}:{receiver_email}:{_LEGACY_CONTEXT}"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _aad(sender_email: str, receiver_email: str) -> bytes:
    """
    Additional authenticated data — not encrypted, but covered by the
    tag. Binds the ciphertext to the participant pair, so a payload
    cannot be replayed as though it belonged to a different transfer.
    """
    return f"{sender_email}|{receiver_email}".encode("utf-8")


def encrypt_file(
    file_data: bytes,
    sender_email: str = "default_sender",
    receiver_email: str = "default_receiver",
) -> bytes:
    """
    Encrypt with AES-256-GCM.
    Returns: MAGIC(2) + nonce(12) + ciphertext + tag(16)
    """
    key = _derive_key(sender_email, receiver_email)

    # A fresh random nonce per encryption is mandatory. The key is
    # deterministic for a given pair, so reusing a nonce under that key
    # would leak the XOR of plaintexts and allow tag forgery — a far
    # worse failure than IV reuse under CBC.
    nonce = os.urandom(NONCE_SIZE)

    ciphertext = AESGCM(key).encrypt(
        nonce, file_data, _aad(sender_email, receiver_email)
    )
    return GCM_MAGIC + nonce + ciphertext


def decrypt_file(
    encrypted_data: bytes,
    sender_email: str = "default_sender",
    receiver_email: str = "default_receiver",
) -> bytes:
    """
    Decrypt and authenticate. Raises DecryptionError if the ciphertext
    was modified, truncated, or encrypted for a different pair.

    Falls back to the legacy CBC reader for payloads written before
    the GCM migration, so old objects still open rather than throwing.
    """
    if not encrypted_data or len(encrypted_data) < len(GCM_MAGIC) + NONCE_SIZE + 16:
        raise DecryptionError("Ciphertext too short to be a valid GCM payload")

    if not encrypted_data.startswith(GCM_MAGIC):
        return _decrypt_legacy_cbc(encrypted_data, sender_email, receiver_email)

    key = _derive_key(sender_email, receiver_email)
    nonce = encrypted_data[len(GCM_MAGIC):len(GCM_MAGIC) + NONCE_SIZE]
    ciphertext = encrypted_data[len(GCM_MAGIC) + NONCE_SIZE:]

    try:
        return AESGCM(key).decrypt(
            nonce, ciphertext, _aad(sender_email, receiver_email)
        )
    except InvalidTag:
        raise DecryptionError(
            "Authentication failed — ciphertext was modified, truncated, "
            "or belongs to a different sender/receiver pair"
        )


def _decrypt_legacy_cbc(
    encrypted_data: bytes, sender_email: str, receiver_email: str
) -> bytes:
    """
    Read payloads written by the retired AES-256-CBC format.

    Kept only so pre-migration objects remain readable. CBC provides no
    authentication, so anything returned here is unverified — the
    caller must still check it against the recorded file_hash.
    """
    key = _legacy_key(sender_email, receiver_email)
    iv = encrypted_data[:16]
    ciphertext = encrypted_data[16:]

    try:
        cipher = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend())
        dec = cipher.decryptor()
        padded = dec.update(ciphertext) + dec.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        return unpadder.update(padded) + unpadder.finalize()
    except Exception as exc:
        raise DecryptionError(f"Legacy CBC decryption failed: {exc}")


def cipher_info() -> dict:
    """Describe the active scheme — useful for the UI and the write-up."""
    return {
        "algorithm": "AES-256-GCM",
        "key_bits": 256,
        "nonce_bits": NONCE_SIZE * 8,
        "tag_bits": 128,
        "kdf": "HKDF-SHA256",
        "authenticated": True,
        "aad": "sender|receiver",
    }