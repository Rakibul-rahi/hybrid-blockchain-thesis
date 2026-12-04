# ============================================================
# storage/cid.py — IPFS CIDs computed locally
#
# The client names every shard, and the node names every batch, by
# its content fingerprint WITHOUT asking a provider. That removes the
# "upload, then poll the provider for the CID" round the earlier
# prototype paid on every upload, and it lets a reader check each
# arriving shard against the CID in the signed record.
#
# The CID is built exactly the way `ipfs add` builds it with default
# settings, which is also what Filebase and Kubo (cidVersion 0) do:
#
#   * fixed-size chunks of 262144 bytes
#   * each chunk wrapped as a UnixFS file node in dag-pb
#   * a balanced tree with at most 174 links per node
#   * CIDv0 = base58btc( sha2-256 multihash of the root block )
#
# so the locally computed CID equals the one the provider reports.
# ============================================================

import hashlib

CHUNK_SIZE = 262144
MAX_LINKS = 174

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _b58encode(data: bytes) -> str:
    num = int.from_bytes(data, "big")
    out = []
    while num:
        num, rem = divmod(num, 58)
        out.append(_B58[rem])
    pad = len(data) - len(data.lstrip(b"\x00"))
    return "1" * pad + "".join(reversed(out))


def _multihash(block: bytes) -> bytes:
    return b"\x12\x20" + hashlib.sha256(block).digest()


def _leaf_block(chunk: bytes) -> bytes:
    # UnixFS { Type = File(2), Data = chunk, filesize = len(chunk) }
    unixfs = b"\x08\x02"
    if chunk:
        unixfs += b"\x12" + _varint(len(chunk)) + chunk
    unixfs += b"\x18" + _varint(len(chunk))
    # PBNode { Data = unixfs }
    return b"\x0a" + _varint(len(unixfs)) + unixfs


def _parent_block(children) -> bytes:
    """children: list of (multihash, cumulative_dag_size, file_bytes)."""
    links = b""
    unixfs = b"\x08\x02\x18" + _varint(sum(c[2] for c in children))
    for mh, tsize, fsize in children:
        link = b"\x0a" + _varint(len(mh)) + mh + b"\x12\x00" + b"\x18" + _varint(tsize)
        links += b"\x12" + _varint(len(link)) + link
        unixfs += b"\x20" + _varint(fsize)
    return links + b"\x0a" + _varint(len(unixfs)) + unixfs


def compute_cid(data: bytes) -> str:
    """CIDv0 of `data` as `ipfs add` would produce it."""
    if len(data) <= CHUNK_SIZE:
        return _b58encode(_multihash(_leaf_block(data)))

    level = []
    for off in range(0, len(data), CHUNK_SIZE):
        chunk = data[off:off + CHUNK_SIZE]
        block = _leaf_block(chunk)
        level.append((_multihash(block), len(block), len(chunk)))

    while len(level) > 1:
        nxt = []
        for off in range(0, len(level), MAX_LINKS):
            group = level[off:off + MAX_LINKS]
            block = _parent_block(group)
            nxt.append((_multihash(block),
                        len(block) + sum(c[1] for c in group),
                        sum(c[2] for c in group)))
        level = nxt
    return _b58encode(level[0][0])


def matches(data: bytes, cid: str) -> bool:
    return compute_cid(data) == cid
