# ============================================================
# security/tdh2.py — TDH2 labelled threshold encryption
#
# Shoup and Gennaro's CCA-secure threshold ElGamal. It replaces the
# plain threshold ElGamal of the earlier pipeline revisions.
#
# What it gives the system (Hole 1 in the Revision 3 document):
#
#   * The ciphertext E(K) is created together with a LABEL. Here the
#     label is SHA-256(fileID, policyID, owner public key).
#   * E(K) carries a validity proof (e, f) that covers the label. It
#     can only be produced by whoever knew the encryption randomness.
#   * Authorities recompute the label from the signed record and
#     refuse to touch a ciphertext whose proof does not verify under
#     it. Copying E(K) into another record changes the label, so the
#     proof fails and nothing is decrypted.
#
# It also encrypts the 256-bit AES key directly (c = H1(h^r) XOR K),
# so there is no conversion of K into a curve point.
#
# The private key is Shamir-shared once, at setup, among the m
# authorities of a profile (t, m). Each partial decryption comes with
# a DLEQ (Chaum-Pedersen) proof so a reader can discard fake replies.
#
# Wire sizes:
#   ciphertext  c(32) | u(33) | ubar(33) | e(32) | f(32) = 162 bytes
#   share       u_i(33) | e_i(32) | f_i(32)              =  97 bytes
# ============================================================

from dataclasses import dataclass, field

from core.util import hash_parts
from security import group as G

MSG_BYTES = 32
CT_BYTES = MSG_BYTES + 2 * G.POINT_BYTES + 2 * G.SCALAR_BYTES    # 162
SHARE_BYTES = G.POINT_BYTES + 2 * G.SCALAR_BYTES                 # 97


class TDH2Error(Exception):
    pass


@dataclass
class PublicKey:
    """Public key of one (t, m) profile, with per-authority verification keys."""
    t: int
    m: int
    h: tuple                                   # g^x
    vks: dict                                  # authority index -> g^(x_i)
    _h_fixed: G.FixedBase = field(default=None, repr=False, compare=False)

    @property
    def h_fixed(self) -> G.FixedBase:
        if self._h_fixed is None:
            self._h_fixed = G.FixedBase(self.h)
        return self._h_fixed

    def to_json(self) -> dict:
        return {
            "t": self.t, "m": self.m,
            "h": G.encode(self.h).hex(),
            "vks": {str(i): G.encode(v).hex() for i, v in sorted(self.vks.items())},
        }

    @staticmethod
    def from_json(d: dict) -> "PublicKey":
        return PublicKey(
            t=int(d["t"]), m=int(d["m"]),
            h=G.decode(bytes.fromhex(d["h"])),
            vks={int(i): G.decode(bytes.fromhex(v)) for i, v in d["vks"].items()},
        )


# ── Setup: trusted dealer ───────────────────────────────────
def deal(t: int, m: int):
    """
    Shamir-share a fresh private key x among m authorities so that any
    t rebuild it. Run once per profile at setup, not per file.
    Returns (PublicKey, {index: share}).

    The dealer is trusted (it sees x). Replacing it with distributed
    key generation is future work, as the thesis states.
    """
    if not (1 <= t <= m):
        raise ValueError("need 1 <= t <= m")
    coeffs = [G.random_scalar() for _ in range(t)]          # coeffs[0] = x
    shares = {}
    for i in range(1, m + 1):
        acc = 0
        for c in reversed(coeffs):                          # Horner
            acc = (acc * i + c) % G.N
        shares[i] = acc
    pk = PublicKey(t=t, m=m, h=G.G.mul(coeffs[0]),
                   vks={i: G.G.mul(s) for i, s in shares.items()})
    return pk, shares


# ── Hashes ──────────────────────────────────────────────────
def _h1(point) -> bytes:
    return hash_parts(b"TDH2/H1", G.encode(point))


def _h2(pk: PublicKey, c: bytes, label: bytes, u, w, ubar, wbar) -> int:
    return G.hash_to_scalar(
        b"TDH2/H2", G.encode(pk.h), c, label,
        G.encode(u), G.encode(w), G.encode(ubar), G.encode(wbar),
    )


def _h4(u, u_i, h_i, a1, a2) -> int:
    return G.hash_to_scalar(
        b"TDH2/H4", G.encode(u), G.encode(u_i), G.encode(h_i),
        G.encode(a1), G.encode(a2),
    )


def _xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


# ── Encryption (client side, no authority contacted) ────────
def encrypt(pk: PublicKey, msg: bytes, label: bytes) -> bytes:
    if len(msg) != MSG_BYTES:
        raise TDH2Error("TDH2 encrypts exactly 32 bytes")
    r = G.random_scalar()
    s = G.random_scalar()
    c = _xor(_h1(pk.h_fixed.mul(r)), msg)
    u = G.G.mul(r)
    w = G.G.mul(s)
    ubar = G.GBAR.mul(r)
    wbar = G.GBAR.mul(s)
    e = _h2(pk, c, label, u, w, ubar, wbar)
    f = (s + r * e) % G.N
    return c + G.encode(u) + G.encode(ubar) + G.scalar_bytes(e) + G.scalar_bytes(f)


def _parse(ct: bytes):
    if len(ct) != CT_BYTES:
        raise TDH2Error("ciphertext has the wrong length")
    o = 0
    c = ct[o:o + MSG_BYTES]; o += MSG_BYTES
    try:
        u = G.decode(ct[o:o + G.POINT_BYTES]); o += G.POINT_BYTES
        ubar = G.decode(ct[o:o + G.POINT_BYTES]); o += G.POINT_BYTES
        e = G.scalar_from(ct[o:o + G.SCALAR_BYTES]); o += G.SCALAR_BYTES
        f = G.scalar_from(ct[o:o + G.SCALAR_BYTES])
    except ValueError as exc:
        raise TDH2Error(f"malformed ciphertext: {exc}")
    return c, u, ubar, e, f


def verify_ciphertext(pk: PublicKey, ct: bytes, label: bytes) -> bool:
    """
    The validity check every authority (and the node, at admission)
    runs before anything else. True only if the ciphertext was built
    honestly for exactly this label and this profile key.
    """
    try:
        c, u, ubar, e, f = _parse(ct)
    except TDH2Error:
        return False
    neg_e = (-e) % G.N
    w = G.lincomb([(f, G.G), (neg_e, u)])            # g^f / u^e
    wbar = G.lincomb([(f, G.GBAR), (neg_e, ubar)])   # gbar^f / ubar^e
    if w is None or wbar is None:
        return False
    return _h2(pk, c, label, u, w, ubar, wbar) == e


# ── Partial decryption (authority side) ─────────────────────
def share_decrypt(pk: PublicKey, ct: bytes, label: bytes, index: int, share: int,
                  check: bool = True) -> bytes:
    """
    One authority's contribution u_i = u^(x_i) plus a DLEQ proof that
    log_u(u_i) = log_g(h_i), i.e. that the real key share was used.

    check=False exists only for the Part B ablation that measures what
    the label check costs. Never disable it otherwise.
    """
    if check and not verify_ciphertext(pk, ct, label):
        raise TDH2Error("ciphertext validity proof failed for this label")
    _, u, _, _, _ = _parse(ct)
    u_i = G.mul(share, u)
    s = G.random_scalar()
    a1 = G.mul(s, u)
    a2 = G.G.mul(s)
    e_i = _h4(u, u_i, pk.vks[index], a1, a2)
    f_i = (s + share * e_i) % G.N
    return G.encode(u_i) + G.scalar_bytes(e_i) + G.scalar_bytes(f_i)


def verify_share(pk: PublicKey, ct: bytes, index: int, share_bytes: bytes) -> bool:
    """Reader-side DLEQ check. A wrong partial decryption fails here."""
    if len(share_bytes) != SHARE_BYTES or index not in pk.vks:
        return False
    try:
        _, u, _, _, _ = _parse(ct)
        u_i = G.decode(share_bytes[:G.POINT_BYTES])
        e_i = G.scalar_from(share_bytes[G.POINT_BYTES:G.POINT_BYTES + G.SCALAR_BYTES])
        f_i = G.scalar_from(share_bytes[G.POINT_BYTES + G.SCALAR_BYTES:])
    except (TDH2Error, ValueError):
        return False
    h_i = pk.vks[index]
    neg_e = (-e_i) % G.N
    a1 = G.lincomb([(f_i, u), (neg_e, u_i)])          # u^f / u_i^e
    a2 = G.lincomb([(f_i, G.G), (neg_e, h_i)])        # g^f / h_i^e
    if a1 is None or a2 is None:
        return False
    return _h4(u, u_i, h_i, a1, a2) == e_i


def _lagrange_at_zero(indices):
    coeffs = {}
    for i in indices:
        num, den = 1, 1
        for j in indices:
            if j != i:
                num = num * j % G.N
                den = den * (j - i) % G.N
        coeffs[i] = num * pow(den, -1, G.N) % G.N
    return coeffs


def combine(pk: PublicKey, ct: bytes, label: bytes, shares: dict,
            check: bool = True) -> bytes:
    """
    Combine t partial decryptions into the 32-byte message by Lagrange
    interpolation in the exponent. `shares` maps authority index to the
    bytes returned by share_decrypt. Call verify_share on each first.
    """
    if check and not verify_ciphertext(pk, ct, label):
        raise TDH2Error("ciphertext validity proof failed for this label")
    if len(shares) < pk.t:
        raise TDH2Error(f"need {pk.t} shares, have {len(shares)}")
    chosen = sorted(shares)[:pk.t]
    lam = _lagrange_at_zero(chosen)
    terms = [(lam[i], G.decode(shares[i][:G.POINT_BYTES])) for i in chosen]
    hr = G.lincomb(terms)                               # = h^r
    if hr is None:
        raise TDH2Error("combination produced the identity")
    c = ct[:MSG_BYTES]
    return _xor(_h1(hr), c)
