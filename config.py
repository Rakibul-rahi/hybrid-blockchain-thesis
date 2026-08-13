import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    SECRET_KEY    = os.getenv("SECRET_KEY", "super-secret-key-12345")
    DATABASE_NAME = "thesis_blockchain.db"

    # ─────────────────────────────────────────────────────────
    # DUAL-BUCKET FILEBASE CREDENTIALS
    # Bucket A → User encrypted asset files
    # Bucket B → Raw block ledger JSONs (validator only)
    #
    # No fallback defaults: a missing credential must fail loudly
    # rather than silently fall back to a key committed to source.
    # ─────────────────────────────────────────────────────────
    FILEBASE_ACCESS_KEY_A = os.getenv("FILEBASE_ACCESS_KEY_A", "")
    FILEBASE_SECRET_KEY_A = os.getenv("FILEBASE_SECRET_KEY_A", "")
    USER_ASSET_BUCKET     = os.getenv("USER_ASSET_BUCKET", "rakibul-blockchain-thesis-assets")

    FILEBASE_ACCESS_KEY_B = os.getenv("FILEBASE_ACCESS_KEY_B", "")
    FILEBASE_SECRET_KEY_B = os.getenv("FILEBASE_SECRET_KEY_B", "")
    LEDGER_BLOCK_BUCKET   = os.getenv("LEDGER_BLOCK_BUCKET", "rakibul-blockchain-thesis-ledger")

    FILEBASE_ENDPOINT = os.getenv("FILEBASE_ENDPOINT", "https://s3.filebase.io")

    # ─────────────────────────────────────────────────────────
    # PINATA — secondary IPFS pinning provider
    #
    # The same bytes are uploaded to both providers. Filebase stays
    # authoritative: its CID is the one anchored on-chain. Pinata is
    # a redundant pin, so a single provider outage does not make
    # off-chain content unretrievable.
    #
    # Groups are Pinata's nearest analogue to the two S3 buckets:
    #   Bucket A (user assets)       → PINATA_ASSET_GROUP_ID
    #   Bucket B (raw ledger blocks) → PINATA_LEDGER_GROUP_ID
    #
    # PINATA_STRATEGY:
    #   "upload"     — POST the bytes to Pinata (synchronous, reliable)
    #   "pin_by_cid" — ask Pinata to locate and pin the Filebase CID
    #                  (no re-upload, but asynchronous and may expire)
    # ─────────────────────────────────────────────────────────
    PINATA_JWT             = os.getenv("PINATA_JWT", "")
    PINATA_ASSET_GROUP_ID  = os.getenv("PINATA_ASSET_GROUP_ID", "")
    PINATA_LEDGER_GROUP_ID = os.getenv("PINATA_LEDGER_GROUP_ID", "")
    PINATA_GATEWAY         = os.getenv("PINATA_GATEWAY", "https://gateway.pinata.cloud")
    PINATA_STRATEGY        = os.getenv("PINATA_STRATEGY", "upload")

    # Replicate to Pinata in a background thread (default) so the
    # reported Filebase upload latency stays a clean single-provider
    # measurement. Set true to measure end-to-end dual-provider time.
    PINATA_BLOCKING = os.getenv("PINATA_BLOCKING", "false").lower() == "true"

    # Flask
    FLASK_HOST  = os.getenv("FLASK_HOST", "0.0.0.0")
    FLASK_PORT  = int(os.getenv("FLASK_PORT", "5000"))
    FLASK_DEBUG = os.getenv("FLASK_DEBUG", "false").lower() == "true"

    # ─────────────────────────────────────────────────────────
    # Blockchain Core
    # ─────────────────────────────────────────────────────────
    MAX_BLOCK_SIZE_BYTES        = 1024 * 1024   # 1 MB hard limit
    MIN_TRANSACTIONS_PER_BLOCK  = int(os.getenv("MIN_TRANSACTIONS_PER_BLOCK", "5"))
    BLOCK_REWARD                = 10.0

    # ─────────────────────────────────────────────────────────
    # Transaction Validation
    # ─────────────────────────────────────────────────────────
    REPLAY_WINDOW_SECONDS = 300     # 5 minute anti-replay window
    INITIAL_BALANCE       = 1000.0  # Opening balance for every new user
                                    # (must match INITIAL_BALANCE in database.py)


# Validators
VALIDATORS = {
    "Node_A": {"stake": 500, "address": "0xValidatorNodeAddressAAA"},
    "Node_B": {"stake": 300, "address": "0xValidatorNodeAddressBBB"},
    "Node_C": {"stake": 200, "address": "0xValidatorNodeAddressCCC"},
}


def validate_config(verbose: bool = True) -> bool:
    """
    Check configuration at startup and print a one-line summary.
    Returns True when nothing is missing or malformed.
    """
    problems = []

    if not Config.FILEBASE_ACCESS_KEY_A or not Config.FILEBASE_SECRET_KEY_A:
        problems.append("Filebase Bucket A credentials missing (FILEBASE_ACCESS_KEY_A / _SECRET_KEY_A)")
    if not Config.FILEBASE_ACCESS_KEY_B or not Config.FILEBASE_SECRET_KEY_B:
        problems.append("Filebase Bucket B credentials missing (FILEBASE_ACCESS_KEY_B / _SECRET_KEY_B)")

    if Config.PINATA_STRATEGY not in ("upload", "pin_by_cid"):
        problems.append(f"PINATA_STRATEGY must be 'upload' or 'pin_by_cid', got '{Config.PINATA_STRATEGY}'")

    # A JWT pasted with surrounding quotes is the most common .env mistake
    # and produces a 401 that looks like an invalid key.
    if Config.PINATA_JWT and (Config.PINATA_JWT.startswith(('"', "'")) or
                              Config.PINATA_JWT.endswith(('"', "'"))):
        problems.append("PINATA_JWT has quote characters in it — remove the quotes in .env")

    if Config.PINATA_JWT and Config.PINATA_JWT.count(".") != 2:
        problems.append("PINATA_JWT does not look like a JWT (expected three dot-separated parts)")

    if Config.MIN_TRANSACTIONS_PER_BLOCK < 1:
        problems.append("MIN_TRANSACTIONS_PER_BLOCK must be at least 1")

    if verbose:
        print(
            "[CONFIG] Filebase A: {a} | Filebase B: {b} | Pinata: {p} | "
            "Strategy: {s} | Block threshold: {t} tx".format(
                a="OK" if Config.FILEBASE_ACCESS_KEY_A else "MISSING",
                b="OK" if Config.FILEBASE_ACCESS_KEY_B else "MISSING",
                p="OK" if Config.PINATA_JWT else "DISABLED",
                s=Config.PINATA_STRATEGY,
                t=Config.MIN_TRANSACTIONS_PER_BLOCK,
            )
        )
        print(
            "[CONFIG] Buckets — A: {a} | B: {b}".format(
                a=Config.USER_ASSET_BUCKET,
                b=Config.LEDGER_BLOCK_BUCKET,
            )
        )
        if Config.PINATA_JWT:
            print(
                "[CONFIG] Pinata groups — assets: {a} | rawblocks: {b}".format(
                    a=Config.PINATA_ASSET_GROUP_ID or "(none)",
                    b=Config.PINATA_LEDGER_GROUP_ID or "(none)",
                )
            )
        for p in problems:
            print(f"[CONFIG] WARNING: {p}")

    return not problems


if __name__ == "__main__":
    # python3 config.py — verify .env is being picked up correctly
    ok = validate_config()
    print(f"[CONFIG] JWT length: {len(Config.PINATA_JWT)} chars")
    print("[CONFIG] All checks passed" if ok else "[CONFIG] Fix the warnings above")