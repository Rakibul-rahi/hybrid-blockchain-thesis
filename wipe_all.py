"""
wipe_all.py — clear every layer of test data before re-running with
AES-256-GCM. Existing CBC-encrypted objects are not readable under the
new key derivation, so they are removed rather than left as noise.

  python wipe_all.py            # dry run — lists what WOULD be deleted
  python wipe_all.py --confirm  # actually delete

User accounts, wallets, and ECDSA public keys are preserved. Pass
--wipe-users to remove those too.
"""

import os
import shutil
import sys

CONFIRM = "--confirm" in sys.argv
WIPE_USERS = "--wipe-users" in sys.argv

print("DRY RUN — nothing will be deleted. Re-run with --confirm to apply.\n"
      if not CONFIRM else "DELETING — this cannot be undone.\n")


def act(desc):
    print(f"  {'DELETE' if CONFIRM else 'would delete'}: {desc}")


# ── 1. Local directories ─────────────────────────────────────
print("[1] Local directories")
for d in ("local_assets", "local_assets_backup", "chain_data"):
    if os.path.isdir(d):
        n = sum(len(files) for _, _, files in os.walk(d))
        act(f"{d}/ ({n} file(s))")
        if CONFIRM:
            shutil.rmtree(d, ignore_errors=True)
    else:
        print(f"  (absent): {d}/")


# ── 2. Filebase buckets ──────────────────────────────────────
print("\n[2] Filebase buckets")
try:
    import boto3
    from config import Config

    def wipe_bucket(bucket, key, secret, label):
        try:
            c = boto3.client("s3", endpoint_url=Config.FILEBASE_ENDPOINT,
                             aws_access_key_id=key, aws_secret_access_key=secret)
            keys, token = [], None
            while True:
                kw = {"Bucket": bucket}
                if token:
                    kw["ContinuationToken"] = token
                r = c.list_objects_v2(**kw)
                keys += [o["Key"] for o in r.get("Contents", [])]
                if not r.get("IsTruncated"):
                    break
                token = r.get("NextContinuationToken")

            act(f"{label} '{bucket}' — {len(keys)} object(s)")
            if CONFIRM:
                for k in keys:
                    c.delete_object(Bucket=bucket, Key=k)
                print(f"         removed {len(keys)} object(s)")
        except Exception as exc:
            print(f"  ERROR on {label}: {type(exc).__name__}: {str(exc)[:90]}")

    wipe_bucket(Config.USER_ASSET_BUCKET,
                Config.FILEBASE_ACCESS_KEY_A, Config.FILEBASE_SECRET_KEY_A, "Bucket A")
    wipe_bucket(Config.LEDGER_BLOCK_BUCKET,
                Config.FILEBASE_ACCESS_KEY_B, Config.FILEBASE_SECRET_KEY_B, "Bucket B")
except ImportError as exc:
    print(f"  SKIPPED — {exc}")


# ── 3. Pinata pins ───────────────────────────────────────────
print("\n[3] Pinata pins")
try:
    from storage.pinata_uploader import PinataUploader

    p = PinataUploader()
    if not p.enabled:
        print("  SKIPPED — Pinata disabled")
    else:
        pins, offset = [], 0
        while True:
            r = p.session.get("https://api.pinata.cloud/data/pinList",
                              headers=p._headers(),
                              params={"status": "pinned", "pageLimit": 100,
                                      "pageOffset": offset},
                              timeout=30)
            if r.status_code != 200:
                print(f"  ERROR: pinList HTTP {r.status_code}")
                break
            rows = r.json().get("rows", [])
            if not rows:
                break
            pins += rows
            offset += len(rows)

        # Only remove pins this project created, identified by the
        # source tag — never touch unrelated content in the account.
        ours = [
            row for row in pins
            if ((row.get("metadata") or {}).get("keyvalues") or {}).get("source")
            in ("hybrid-blockchain-thesis", "filebase-replication")
        ]
        act(f"{len(ours)} project pin(s) of {len(pins)} total in the account")

        if CONFIRM:
            removed = 0
            for row in ours:
                d = p.session.delete(
                    f"https://api.pinata.cloud/pinning/unpin/{row['ipfs_pin_hash']}",
                    headers=p._headers(), timeout=30)
                if d.status_code in (200, 202):
                    removed += 1
            print(f"         unpinned {removed}/{len(ours)}")
except Exception as exc:
    print(f"  ERROR: {type(exc).__name__}: {str(exc)[:120]}")


# ── 4. Database ──────────────────────────────────────────────
print("\n[4] Database")
try:
    import database as db

    conn = db.get_db()
    cur = conn.cursor()

    for table in ("transactions", "validator_rewards", "audit_log"):
        try:
            n = cur.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
            act(f"{table} — {n} row(s)")
            if CONFIRM:
                cur.execute(f"DELETE FROM {table}")
        except Exception:
            print(f"  (absent): {table}")

    if WIPE_USERS:
        for table in ("users", "wallets", "user_keys", "user_balances"):
            try:
                n = cur.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
                act(f"{table} — {n} row(s)")
                if CONFIRM:
                    cur.execute(f"DELETE FROM {table}")
            except Exception:
                pass
    else:
        print("  (kept): users, wallets, user_keys — pass --wipe-users to remove")

    if CONFIRM:
        conn.commit()
    conn.close()

    if CONFIRM and not WIPE_USERS:
        db.reset_all_balances()
except Exception as exc:
    print(f"  ERROR: {type(exc).__name__}: {exc}")


print("\n" + ("Done. Restart the app and re-run your test transactions."
              if CONFIRM else
              "Dry run complete. Re-run with --confirm to apply."))