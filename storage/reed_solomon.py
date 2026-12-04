# ============================================================
# storage/reed_solomon.py — systematic Reed-Solomon (k, n)
#
# The only redundancy layer for user files in Revision 3. The
# ciphertext becomes n shards and any k of them rebuild it.
#
# SYSTEMATIC: the first k shards are the ciphertext itself cut into
# k parts, so when those k arrive first, "decoding" is just joining
# them. The remaining n-k shards are parity.
#
# Generator matrix: [ I_k ; C ] with C a Cauchy matrix over GF(2^8).
# Every k x k submatrix of that is invertible, which is the MDS
# property "any k of n".
#
# Speed: pure Python, but the per-byte work is pushed into C.
#   multiply a whole shard by a constant -> bytes.translate(table)
#   add two shards                       -> XOR of two big integers
# so a multi-megabyte file encodes in tens of milliseconds.
# ============================================================

_POLY = 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= _POLY
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]

_MUL_TABLES = {}


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _gf_inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError("GF(256) inverse of zero")
    return _EXP[255 - _LOG[a]]


def _mul_table(c: int) -> bytes:
    table = _MUL_TABLES.get(c)
    if table is None:
        table = bytes(_gf_mul(c, v) for v in range(256))
        _MUL_TABLES[c] = table
    return table


def _scale(data: bytes, c: int) -> bytes:
    if c == 1:
        return data
    return data.translate(_mul_table(c))


def _combine(coeffs, shards, length: int) -> bytes:
    """sum_i coeffs[i] * shards[i] over GF(256), on whole shards."""
    acc = 0
    for c, shard in zip(coeffs, shards):
        if c:
            acc ^= int.from_bytes(_scale(shard, c), "little")
    return acc.to_bytes(length, "little")


def _parity_row(i: int, k: int):
    """Row i of the Cauchy block: 1 / (x_i + y_j), x_i = k + i, y_j = j."""
    return [_gf_inv((k + i) ^ j) for j in range(k)]


def _generator_row(index: int, k: int):
    if index < k:
        return [1 if j == index else 0 for j in range(k)]
    return _parity_row(index - k, k)


def _invert(matrix):
    """Gauss-Jordan inverse of a k x k matrix over GF(256)."""
    k = len(matrix)
    aug = [list(row) + [1 if i == j else 0 for j in range(k)] for i, row in enumerate(matrix)]
    for col in range(k):
        pivot = next((r for r in range(col, k) if aug[r][col]), None)
        if pivot is None:
            raise ValueError("shard set is not decodable (singular matrix)")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        inv = _gf_inv(aug[col][col])
        aug[col] = [_gf_mul(v, inv) for v in aug[col]]
        for r in range(k):
            if r != col and aug[r][col]:
                factor = aug[r][col]
                aug[r] = [a ^ _gf_mul(factor, b) for a, b in zip(aug[r], aug[col])]
    return [row[k:] for row in aug]


def shard_size(data_len: int, k: int) -> int:
    return max(1, -(-data_len // k))


def encode(data: bytes, k: int, n: int) -> list:
    """Split `data` into n shards, any k of which rebuild it."""
    if not (1 <= k <= n <= 255):
        raise ValueError("need 1 <= k <= n <= 255")
    size = shard_size(len(data), k)
    padded = data + b"\x00" * (size * k - len(data))
    shards = [padded[i * size:(i + 1) * size] for i in range(k)]
    for i in range(n - k):
        shards.append(_combine(_parity_row(i, k), shards[:k], size))
    return shards


def decode(shards: dict, k: int, n: int, data_len: int) -> bytes:
    """
    Rebuild the original bytes from any k shards.
    `shards` maps shard index (0..n-1) to its bytes.
    """
    if len(shards) < k:
        raise ValueError(f"need {k} shards, have {len(shards)}")
    size = shard_size(data_len, k)
    for idx, shard in shards.items():
        if not (0 <= idx < n) or len(shard) != size:
            raise ValueError("shard has the wrong index or length")

    # Fast path: the k data shards are all here, so just join them.
    if all(i in shards for i in range(k)):
        return b"".join(shards[i] for i in range(k))[:data_len]

    # Otherwise prefer the data shards that did arrive and fill the
    # gaps with parity, then solve only for the missing data shards.
    have = [i for i in range(k) if i in shards]
    extra = [i for i in sorted(shards) if i >= k]
    chosen = (have + extra)[:k]
    inverse = _invert([_generator_row(i, k) for i in chosen])
    chosen_shards = [shards[i] for i in chosen]

    out = []
    for j in range(k):
        out.append(shards[j] if j in shards else _combine(inverse[j], chosen_shards, size))
    return b"".join(out)[:data_len]


def is_systematic_set(indices, k: int) -> bool:
    """True when the given shard indices are exactly the k data shards."""
    return set(range(k)).issubset(set(indices))
