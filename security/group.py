# ============================================================
# security/group.py — the prime-order group used by TDH2
#
# NIST P-256, written out in plain Python integers. The
# `cryptography` package only exposes ECDSA/ECDH, not the point
# addition and scalar multiplication a threshold cipher needs, so
# the arithmetic lives here. P-256 has cofactor 1: every point on
# the curve other than infinity has prime order N, which is exactly
# the group TDH2 is defined over.
#
# Points are affine (x, y) tuples outside this module and None is
# the point at infinity. Jacobian coordinates are used internally.
# This code is not constant-time; it is a research prototype.
# ============================================================

import hashlib
import secrets

P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5

POINT_BYTES = 33     # compressed SEC1
SCALAR_BYTES = 32

_INF = (0, 1, 0)


# ── Jacobian arithmetic (a = -3) ────────────────────────────
def _dbl(pt):
    X, Y, Z = pt
    if Z == 0 or Y == 0:
        return _INF
    delta = Z * Z % P
    gamma = Y * Y % P
    beta = X * gamma % P
    alpha = 3 * (X - delta) * (X + delta) % P
    X3 = (alpha * alpha - 8 * beta) % P
    Z3 = ((Y + Z) * (Y + Z) - gamma - delta) % P
    Y3 = (alpha * (4 * beta - X3) - 8 * gamma * gamma) % P
    return (X3, Y3, Z3)


def _add(p1, p2):
    X1, Y1, Z1 = p1
    X2, Y2, Z2 = p2
    if Z1 == 0:
        return p2
    if Z2 == 0:
        return p1
    Z1Z1 = Z1 * Z1 % P
    Z2Z2 = Z2 * Z2 % P
    U1 = X1 * Z2Z2 % P
    U2 = X2 * Z1Z1 % P
    S1 = Y1 * Z2 * Z2Z2 % P
    S2 = Y2 * Z1 * Z1Z1 % P
    H = (U2 - U1) % P
    R = (S2 - S1) % P
    if H == 0:
        return _dbl(p1) if R == 0 else _INF
    HH = H * H % P
    HHH = H * HH % P
    V = U1 * HH % P
    X3 = (R * R - HHH - 2 * V) % P
    Y3 = (R * (V - X3) - S1 * HHH) % P
    Z3 = H * Z1 * Z2 % P
    return (X3, Y3, Z3)


def _to_jac(pt):
    return _INF if pt is None else (pt[0], pt[1], 1)


def _to_affine(pt):
    X, Y, Z = pt
    if Z == 0:
        return None
    zi = pow(Z, -1, P)
    zi2 = zi * zi % P
    return (X * zi2 % P, Y * zi2 * zi % P)


def _window_table(pt_jac):
    """Multiples 0..15 of a point, for a 4-bit window."""
    table = [_INF, pt_jac]
    for i in range(2, 16):
        table.append(_dbl(table[i // 2]) if i % 2 == 0 else _add(table[i - 1], pt_jac))
    return table


def _mul_jac(k: int, pt_jac):
    k %= N
    if k == 0 or pt_jac[2] == 0:
        return _INF
    table = _window_table(pt_jac)
    acc = _INF
    for shift in range(252, -1, -4):
        if acc[2]:
            acc = _dbl(_dbl(_dbl(_dbl(acc))))
        nib = (k >> shift) & 0xF
        if nib:
            acc = _add(acc, table[nib])
    return acc


class FixedBase:
    """
    Precomputed multiples of one base point, so a scalar multiplication
    is 64 additions and no doublings. Used for the two generators and
    for the long-lived public keys.
    """

    def __init__(self, point):
        self.point = point
        self._rows = None

    def _build(self):
        rows = []
        base = _to_jac(self.point)
        for _ in range(64):
            row = _window_table(base)
            rows.append(row)
            base = _dbl(_dbl(_dbl(_dbl(base))))
        self._rows = rows

    def mul_jac(self, k: int):
        if self._rows is None:
            self._build()
        k %= N
        acc = _INF
        for i in range(64):
            nib = (k >> (4 * i)) & 0xF
            if nib:
                acc = _add(acc, self._rows[i][nib])
        return acc

    def mul(self, k: int):
        return _to_affine(self.mul_jac(k))


# ── Public point API ────────────────────────────────────────
def is_on_curve(pt) -> bool:
    if pt is None:
        return False
    x, y = pt
    if not (0 <= x < P and 0 <= y < P):
        return False
    return (y * y - (x * x * x - 3 * x + B)) % P == 0


def mul(k: int, pt):
    """k * pt for an arbitrary point."""
    return _to_affine(_mul_jac(k, _to_jac(pt)))


def add(p1, p2):
    return _to_affine(_add(_to_jac(p1), _to_jac(p2)))


def neg(pt):
    return None if pt is None else (pt[0], (-pt[1]) % P)


def lincomb(terms):
    """
    Sum of k_i * P_i. Each term is (k, point) or (k, FixedBase).
    One inversion at the end instead of one per multiplication.
    """
    acc = _INF
    for k, base in terms:
        part = base.mul_jac(k) if isinstance(base, FixedBase) else _mul_jac(k, _to_jac(base))
        acc = _add(acc, part)
    return _to_affine(acc)


def encode(pt) -> bytes:
    if pt is None:
        raise ValueError("cannot encode the point at infinity")
    return bytes([2 + (pt[1] & 1)]) + pt[0].to_bytes(32, "big")


def decode(data: bytes):
    """Decode a compressed point, rejecting anything not on the curve."""
    if len(data) != POINT_BYTES or data[0] not in (2, 3):
        raise ValueError("bad point encoding")
    x = int.from_bytes(data[1:], "big")
    if x >= P:
        raise ValueError("bad point encoding")
    rhs = (x * x * x - 3 * x + B) % P
    y = pow(rhs, (P + 1) // 4, P)
    if y * y % P != rhs:
        raise ValueError("point is not on the curve")
    if (y & 1) != (data[0] & 1):
        y = P - y
    return (x, y)


def random_scalar() -> int:
    return secrets.randbelow(N - 1) + 1


def scalar_bytes(k: int) -> bytes:
    return (k % N).to_bytes(SCALAR_BYTES, "big")


def scalar_from(data: bytes) -> int:
    k = int.from_bytes(data, "big")
    if k >= N:
        raise ValueError("scalar out of range")
    return k


def hash_to_scalar(domain: bytes, *parts: bytes) -> int:
    h = hashlib.sha512()
    h.update(len(domain).to_bytes(2, "big") + domain)
    for p in parts:
        h.update(len(p).to_bytes(4, "big") + p)
    return int.from_bytes(h.digest(), "big") % N


def _derive_generator(seed: bytes):
    """
    A second generator whose discrete log to G nobody knows: hash a
    public seed to an x-coordinate and take the first one on the curve.
    """
    ctr = 0
    while True:
        x = int.from_bytes(hashlib.sha256(seed + ctr.to_bytes(4, "big")).digest(), "big") % P
        rhs = (x * x * x - 3 * x + B) % P
        y = pow(rhs, (P + 1) // 4, P)
        if y * y % P == rhs:
            return (x, y if y % 2 == 0 else P - y)
        ctr += 1


G_POINT = (GX, GY)
GBAR_POINT = _derive_generator(b"LAJTS-TDH2-P256-second-generator-v1")

G = FixedBase(G_POINT)
GBAR = FixedBase(GBAR_POINT)
