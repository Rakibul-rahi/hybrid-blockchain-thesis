"""
wipe_all.py — clear test data before a clean run. Stop the testbed first.

  python wipe_all.py                    dry run: lists what WOULD be deleted
  python wipe_all.py --confirm          delete chain, batches, records, emulated and local Kubo shards
  python wipe_all.py --confirm --wipe-clients    also client profiles (owner keys, credentials!)
  python wipe_all.py --confirm --wipe-keys       also the testbed keys (authority shares, node, issuer)
  python wipe_all.py --confirm --wipe-users      also dashboard accounts
  python wipe_all.py --confirm --wipe-providers  also objects this project stored on Filebase

Without --wipe-keys the deployment keys are kept, so the testbed
starts again with the same authorities and issuer.
"""

import os
import shutil
import sys

from config import Config, filebase_configured, filebase_legacy_configured

CONFIRM = "--confirm" in sys.argv
FLAGS = {f: f in sys.argv for f in
         ("--wipe-clients", "--wipe-keys", "--wipe-users", "--wipe-providers")}

print("DRY RUN — nothing will be deleted. Re-run with --confirm to apply.\n"
      if not CONFIRM else "DELETING — this cannot be undone.\n")


def remove_dir(path: str, why: str):
    if os.path.isdir(path):
        n = sum(len(files) for _, _, files in os.walk(path))
        print(f"  {'DELETE' if CONFIRM else 'would delete'}: {path}/ ({n} file(s)) — {why}")
        if CONFIRM:
            shutil.rmtree(path, ignore_errors=True)
    else:
        print(f"  (absent): {path}/")


print("[1] Node and testbed data")
remove_dir(Config.NODE_DATA_DIR, "chain, batches, telemetry")
remove_dir(os.path.join(Config.TESTBED_DIR, "shards"), "emulated endpoints' shards")
remove_dir(Config.KUBO_REPO, "local Kubo node's shards and batches (recreated on next start)")
remove_dir(os.path.join(Config.TESTBED_DIR, "logs"), "process logs")
remove_dir(os.path.join("evaluation", "run"), "isolated evaluation deployment")
for legacy in ("chain_data", "local_assets", "local_assets_backup"):
    if os.path.isdir(legacy):
        remove_dir(legacy, "left over from the pre-Revision-3 prototype")

print("\n[2] Client profiles")
if FLAGS["--wipe-clients"]:
    remove_dir(Config.CLIENT_DATA_DIR, "owner keys, credentials, policies, catalogs")
else:
    print(f"  (kept): {Config.CLIENT_DATA_DIR}/ — pass --wipe-clients to remove. Kept catalogs "
          f"will list files whose records are gone.")

print("\n[3] Testbed keys")
if FLAGS["--wipe-keys"]:
    remove_dir(Config.TESTBED_DIR, "public directory and ALL secret keys")
else:
    print(f"  (kept): {Config.TESTBED_DIR}/public.json and secrets/ — pass --wipe-keys to remove")

print("\n[4] Database")
try:
    import database as db

    if not os.path.exists(db.DB_FILE):
        print("  (absent): database")
    else:
        conn = db.get_db()
        cur = conn.cursor()
        tables = ["records", "validator_rewards", "audit_log",
                  "transactions", "user_balances", "user_keys"]     # last three are legacy
        if FLAGS["--wipe-users"]:
            tables += ["users", "wallets"]
        for table in tables:
            try:
                n = cur.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
            except Exception:
                continue
            print(f"  {'DELETE' if CONFIRM else 'would delete'}: {table} — {n} row(s)")
            if CONFIRM:
                cur.execute(f"DELETE FROM {table}")
        if not FLAGS["--wipe-users"]:
            print("  (kept): users, wallets — pass --wipe-users to remove")
        if CONFIRM:
            conn.commit()
        conn.close()
except Exception as exc:
    print(f"  ERROR: {type(exc).__name__}: {exc}")

print("\n[5] Real providers")
if not FLAGS["--wipe-providers"]:
    print("  (kept): nothing on Filebase is touched — pass --wipe-providers to remove "
          "this project's objects")
else:
    try:
        import boto3

        def wipe_bucket(bucket, key, secret, label):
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
            print(f"  {'DELETE' if CONFIRM else 'would delete'}: {label} '{bucket}' — "
                  f"{len(keys)} object(s)")
            if CONFIRM:
                for k in keys:
                    c.delete_object(Bucket=bucket, Key=k)

        if filebase_configured():
            wipe_bucket(Config.FILEBASE_BUCKET, Config.FILEBASE_ACCESS_KEY,
                        Config.FILEBASE_SECRET_KEY, "bucket")
        if filebase_legacy_configured():
            wipe_bucket(Config.FILEBASE_LEGACY_BUCKET, Config.FILEBASE_LEGACY_ACCESS_KEY,
                        Config.FILEBASE_LEGACY_SECRET_KEY, "old batch bucket")
        if not filebase_configured() and not filebase_legacy_configured():
            print("  (skipped): Filebase is not configured")
    except Exception as exc:
        print(f"  ERROR: {type(exc).__name__}: {str(exc)[:120]}")

print("\n" + ("Done." if CONFIRM else "Dry run complete. Re-run with --confirm to apply."))
