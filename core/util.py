# ============================================================
# core/util.py — helpers shared by client, node, authorities
# ============================================================

import base64
import hashlib
import json
import time


def canon(obj) -> bytes:
    """
    Canonical JSON. Every hash and signature in the system is taken
    over these bytes, so two parties that hold the same object always
    derive the same hash. Floats are avoided in signed objects
    (timestamps are integer milliseconds) because their text form is
    not stable across languages.
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True).encode("utf-8")


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_parts(domain: bytes, *parts: bytes) -> bytes:
    """
    SHA-256 over length-prefixed parts. The prefixes stop two different
    part lists from concatenating to the same byte string.
    """
    h = hashlib.sha256()
    h.update(len(domain).to_bytes(2, "big") + domain)
    for p in parts:
        h.update(len(p).to_bytes(4, "big") + p)
    return h.digest()


def b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def now_ms() -> int:
    return int(time.time() * 1000)


def percentile(values, pct: float) -> float:
    """Linear-interpolated percentile; pct in [0, 100]."""
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    pos = (len(s) - 1) * pct / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def summarize(values) -> dict:
    if not values:
        return {"n": 0, "mean": 0, "p50": 0, "p95": 0, "p99": 0, "min": 0, "max": 0}
    return {
        "n": len(values),
        "mean": round(sum(values) / len(values), 3),
        "p50": round(percentile(values, 50), 3),
        "p95": round(percentile(values, 95), 3),
        "p99": round(percentile(values, 99), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
    }
