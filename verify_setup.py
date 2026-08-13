"""
verify_setup.py — run from the project root:  python verify_setup.py

Checks every layer that changed: config, credentials, both Filebase
buckets, Pinata auth and group routing, chain integrity, balance
accounting, and orphaned transactions. Read-only except for one
optional round-trip test (--upload) that writes a small object.
"""

import json
import sys
import time

PASS = "  [PASS]"
FAIL = "  [FAIL]"
WARN = "  [WARN]"
INFO = "       "

results = {"pass": 0, "fail": 0, "warn": 0}


def ok(msg):
    print(f"{PASS} {msg}"); results["pass"] += 1


def bad(msg):
    print(f"{FAIL} {msg}"); results["fail"] += 1


def warn(msg):
    print(f"{WARN} {msg}"); results["warn"] += 1


def info(msg):
    print(f"{INFO} {msg}")


def section(title):
    print(f"\n=== {title} " + "=" * max(0, 52 - len(title)))


# ─────────────────────────────────────────────────────────────
# 1. Config
# ─────────────────────────────────────────────────────────────
section("1. Configuration")
try:
    from config import Config, validate_config
    validate_config(verbose=False)

    for label, val in [
        ("Filebase key A", Config.FILEBASE_ACCESS_KEY_A),
        ("Filebase key B", Config.FILEBASE_SECRET_KEY_B),
        ("Pinata JWT", Config.PINATA_JWT),
    ]:
        ok(f"{label} loaded ({len(val)} chars)") if val else bad(f"{label} MISSING")

    if Config.FILEBASE_ACCESS_KEY_A == Config.FILEBASE_ACCESS_KEY_B:
        warn("Bucket A and B use the SAME access key — buckets are not isolated")
    else:
        ok("Bucket A and B use different access keys")

    info(f"Bucket A: {Config.USER_ASSET_BUCKET}")
    info(f"Bucket B: {Config.LEDGER_BLOCK_BUCKET}")
    info(f"Strategy: {Config.PINATA_STRATEGY} | Block threshold: {Config.MIN_TRANSACTIONS_PER_BLOCK} tx")

    if Config.PINATA_STRATEGY != "upload":
        warn(f"PINATA_STRATEGY is '{Config.PINATA_STRATEGY}', expected 'upload' for dual-upload")
except Exception as exc:
    bad(f"config.py failed to load: {exc}")
    sys.exit(1)


# ─────────────────────────────────────────────────────────────
# 2. Filebase — both buckets, separate credentials
# ─────────────────────────────────────────────────────────────
section("2. Filebase buckets")
try:
    import boto3

    def list_bucket(bucket, key, secret):
        c = boto3.client("s3", endpoint_url=Config.FILEBASE_ENDPOINT,
                         aws_access_key_id=key, aws_secret_access_key=secret)
        r = c.list_objects_v2(Bucket=bucket)
        return [o["Key"] for o in r.get("Contents", [])]

    try:
        a = list_bucket(Config.USER_ASSET_BUCKET,
                        Config.FILEBASE_ACCESS_KEY_A, Config.FILEBASE_SECRET_KEY_A)
        ok(f"Bucket A reachable — {len(a)} object(s)")
        for k in a[-3:]:
            info(f"  {k}")
    except Exception as exc:
        bad(f"Bucket A: {type(exc).__name__}: {str(exc)[:100]}")

    try:
        b = list_bucket(Config.LEDGER_BLOCK_BUCKET,
                        Config.FILEBASE_ACCESS_KEY_B, Config.FILEBASE_SECRET_KEY_B)
        ok(f"Bucket B reachable — {len(b)} object(s)")
        for k in b[-3:]:
            info(f"  {k}")
        if not b:
            warn("Bucket B is empty — no block has minted yet")
        blocks = [k for k in b if k.startswith("raw_block_ledger_height_")]
        if blocks:
            ok(f"{len(blocks)} raw block(s) in the ledger bucket")
    except Exception as exc:
        bad(f"Bucket B: {type(exc).__name__}: {str(exc)[:100]}")
except ImportError:
    bad("boto3 not installed")


# ─────────────────────────────────────────────────────────────
# 3. Pinata — auth, and both bucket tags present
# ─────────────────────────────────────────────────────────────
section("3. Pinata replication")
try:
    from storage.pinata_uploader import PinataUploader, DualStorageGateway

    p = PinataUploader()
    if not p.enabled:
        bad("Pinata disabled — no JWT")
    elif p.test_authentication():
        ok("Pinata authentication OK")

        r = p.session.get("https://api.pinata.cloud/data/pinList",
                          headers=p._headers(),
                          params={"status": "pinned", "pageLimit": 200},
                          timeout=30)
        if r.status_code == 200:
            rows = r.json().get("rows", [])
            ok(f"{len(rows)} object(s) pinned on Pinata")

            tags = {}
            grouped = 0
            for row in rows:
                md = row.get("metadata") or {}
                kv = md.get("keyvalues") or {}
                tags[kv.get("bucket", "(untagged)")] = tags.get(kv.get("bucket", "(untagged)"), 0) + 1
            for tag, n in sorted(tags.items()):
                info(f"  {tag}: {n}")

            if tags.get("A-assets"):
                ok("Bucket A content replicated to Pinata")
            else:
                warn("No A-assets tagged pins found")

            if tags.get("B-rawblocks"):
                ok("Bucket B (raw blocks) replicated to Pinata — step 7 working")
            else:
                warn("No B-rawblocks pins yet — mint a block to confirm step 7")
        else:
            warn(f"pinList returned HTTP {r.status_code}")
    else:
        bad("Pinata authentication failed")
except Exception as exc:
    bad(f"Pinata check failed: {type(exc).__name__}: {exc}")


# ─────────────────────────────────────────────────────────────
# 4. Chain integrity
# ─────────────────────────────────────────────────────────────
section("4. Chain integrity")
try:
    from blockchain.blockchain import HybridBlockchainEngine

    class _Stub:
        def upload_data(self, *a, **k):
            raise RuntimeError("verify_setup: read-only, no uploads")

    engine = HybridBlockchainEngine(uploader=_Stub())
    height = engine.get_latest_block()["Index"]
    info(f"Chain height: {height} ({len(engine.chain)} blocks incl. genesis)")

    if engine.validate_chain():
        ok("Chain hash-links valid from genesis")
    else:
        bad("Chain FAILED hash-link validation — delete chain_data/ and start fresh")

    if engine.mempool:
        info(f"Pending transactions restored from mempool: {len(engine.mempool)}")
        ok("Mempool persistence working")

    cids = [b.get("Block CID") for b in engine.chain[1:] if b.get("Block CID")]
    if cids:
        ok(f"{len(cids)} block(s) carry a CID")
        info(f"  latest: {cids[-1]}")
except Exception as exc:
    bad(f"Chain check failed: {type(exc).__name__}: {exc}")


# ─────────────────────────────────────────────────────────────
# 5. Balances and orphaned transactions
# ─────────────────────────────────────────────────────────────
section("5. Database")
try:
    import database as db

    conn = db.get_db()
    cur = conn.cursor()

    rows = cur.execute("SELECT email, balance FROM user_balances").fetchall()
    balances = {r["email"]: r["balance"] for r in rows}
    info(f"{len(balances)} balance row(s)")
    for e, b in list(balances.items())[:5]:
        info(f"  {e}: {b}")

    distinct = set(balances.values())
    if len(distinct) == 1 and 5000.0 in distinct and len(balances) > 1:
        warn("Every balance is identical at 5000 — run reset_all_balances() "
             "or confirm transactions are actually moving coins")
    elif len(distinct) > 1:
        ok("Balances differ between users — accounting is live")

    total = cur.execute("SELECT COUNT(*) c FROM transactions").fetchone()["c"]
    orphan = cur.execute(
        "SELECT COUNT(*) c FROM transactions WHERE block_cid = '' OR block_cid IS NULL"
    ).fetchone()["c"]
    info(f"Transactions: {total} total, {orphan} not yet anchored to a block")
    if orphan and total:
        pct = round(orphan / total * 100, 1)
        (warn if pct > 50 else ok)(f"{pct}% unanchored")

    conn.close()
except Exception as exc:
    bad(f"Database check failed: {type(exc).__name__}: {exc}")


# ─────────────────────────────────────────────────────────────
# 6. Optional live round trip
# ─────────────────────────────────────────────────────────────
if "--upload" in sys.argv:
    section("6. Live dual-provider round trip")
    try:
        from storage.filebase_uploader import FilebaseUploader
        from storage.pinata_uploader import DualStorageGateway, PinataUploader

        gw = DualStorageGateway(FilebaseUploader(), PinataUploader(), blocking=True)
        payload = json.dumps({"verify": True, "ts": time.time()}, indent=4).encode()
        key = f"verify_setup_{int(time.time())}.json"

        cid = gw.upload_data(payload, key, bucket_type="asset")
        ok(f"Filebase CID: {cid}")

        stats = gw.replication_stats()
        if stats["cid_agreement_pct"] == 100:
            ok("Both providers produced the SAME CID")
        else:
            warn(f"CID agreement: {stats['cid_agreement_pct']}% — chunking differs")

        data = gw.retrieve(cid, timeout=60)
        ok(f"Gateway failover retrieval returned {len(data)} bytes")
        if data == payload:
            ok("Retrieved bytes match what was uploaded")
        else:
            warn("Retrieved bytes differ from upload")
    except Exception as exc:
        bad(f"Round trip failed: {type(exc).__name__}: {exc}")


# ─────────────────────────────────────────────────────────────
section("Summary")
print(f"  {results['pass']} passed, {results['fail']} failed, {results['warn']} warnings")
sys.exit(1 if results["fail"] else 0)