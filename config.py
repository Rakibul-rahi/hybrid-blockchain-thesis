import os

from dotenv import load_dotenv

load_dotenv()


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, str(default)))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


class Config:
    SECRET_KEY    = os.getenv("SECRET_KEY", "super-secret-key-12345")
    DATABASE_NAME = "thesis_blockchain.db"

    # Where generated state lives. All three are git-ignored.
    NODE_DATA_DIR   = os.getenv("NODE_DATA_DIR", "node_data")       # chain, batches
    TESTBED_DIR     = os.getenv("TESTBED_DIR", "testbed_data")      # keys, directory, emulated shards
    CLIENT_DATA_DIR = os.getenv("CLIENT_DATA_DIR", "client_data")   # owner keys, credentials

    # ─────────────────────────────────────────────────────────
    # Flask (the node)
    # ─────────────────────────────────────────────────────────
    FLASK_HOST  = os.getenv("FLASK_HOST", "0.0.0.0")
    FLASK_PORT  = _i("FLASK_PORT", 5000)
    FLASK_DEBUG = os.getenv("FLASK_DEBUG", "false").lower() == "true"

    # The client program's own local web UI. It binds to loopback only:
    # it handles keys and plain files, which must stay on the device.
    CLIENT_PORT = _i("CLIENT_PORT", 5050)
    CLIENT_HOST = os.getenv("CLIENT_HOST", "127.0.0.1")

    # ─────────────────────────────────────────────────────────
    # Real storage providers (optional)
    #
    # REAL_PROVIDERS:
    #   auto — add Filebase / Kubo to the endpoint pool when
    #          they are configured
    #   off  — emulated endpoints only (fully offline testbed)
    # ─────────────────────────────────────────────────────────
    REAL_PROVIDERS = os.getenv("REAL_PROVIDERS", "auto").lower()

    # Filebase: ONE account and ONE bucket. File shards and batches are
    # both stored under their CID, so they cannot collide. The older
    # *_A names are still accepted.
    FILEBASE_ACCESS_KEY = os.getenv("FILEBASE_ACCESS_KEY") or os.getenv("FILEBASE_ACCESS_KEY_A", "")
    FILEBASE_SECRET_KEY = os.getenv("FILEBASE_SECRET_KEY") or os.getenv("FILEBASE_SECRET_KEY_A", "")
    FILEBASE_BUCKET     = os.getenv("FILEBASE_BUCKET") or os.getenv("USER_ASSET_BUCKET", "")
    FILEBASE_ENDPOINT   = os.getenv("FILEBASE_ENDPOINT", "https://s3.filebase.io")

    # Read-only fallback for deployments made with the old two-bucket
    # layout: batches anchored before the change live in this bucket.
    # Nothing new is written there. Leave empty when starting fresh.
    FILEBASE_LEGACY_ACCESS_KEY = os.getenv("FILEBASE_ACCESS_KEY_B", "")
    FILEBASE_LEGACY_SECRET_KEY = os.getenv("FILEBASE_SECRET_KEY_B", "")
    FILEBASE_LEGACY_BUCKET     = os.getenv("LEDGER_BLOCK_BUCKET", "")


    # The LOCAL Kubo (IPFS) node, started by `python -m testbed.launch`.
    #   KUBO_LOCAL   auto — start it when the ipfs program is found; off — never
    #   KUBO_BIN     path to ipfs / ipfs.exe (default: PATH, then ../tools/kubo/)
    #   KUBO_REPO    the node's data folder
    #   KUBO_OFFLINE true keeps the node off the public IPFS network
    KUBO_LOCAL      = os.getenv("KUBO_LOCAL", "auto").lower()
    KUBO_BIN        = os.getenv("KUBO_BIN", "")
    KUBO_REPO       = os.getenv("KUBO_REPO", os.path.join(TESTBED_DIR, "kubo"))
    KUBO_API_PORT   = _i("KUBO_API_PORT", 5001)
    KUBO_GATEWAY_PORT = _i("KUBO_GATEWAY_PORT", 8180)
    KUBO_SWARM_PORT = _i("KUBO_SWARM_PORT", 4101)
    KUBO_OFFLINE    = os.getenv("KUBO_OFFLINE", "true").lower() == "true"

    # Further Kubo nodes you run yourself on other machines, e.g.
    #   KUBO_ENDPOINTS=kubo-dhaka=http://10.0.0.5:5001,kubo-sg=http://10.0.1.9:5001
    # Each one is its own failure domain.
    KUBO_ENDPOINTS = os.getenv("KUBO_ENDPOINTS", "")

    # ─────────────────────────────────────────────────────────
    # Batching and anchoring (dual trigger)
    #
    # A batch closes when B records are waiting OR the oldest record
    # has waited Delta seconds, whichever comes first. Delta is also
    # the longest time a record is protected only by the owner's
    # signature and the node's receipt, not yet by the chain.
    # ─────────────────────────────────────────────────────────
    BATCH_MAX_RECORDS = _i("BATCH_MAX_RECORDS", _i("MIN_TRANSACTIONS_PER_BLOCK", 10))
    BATCH_MAX_WAIT_S  = _f("BATCH_MAX_WAIT_S", 15.0)
    BATCH_REPLICAS    = _i("BATCH_REPLICAS", 3)      # batches are tiny: full replication
    BLOCK_REWARD      = 10.0

    # A record older than this at admission is refused.
    REPLAY_WINDOW_SECONDS = _i("REPLAY_WINDOW_SECONDS", 300)

    # Authorities refuse an access request whose nonce timestamp is
    # older (or further in the future) than this.
    FRESHNESS_WINDOW_S = _i("FRESHNESS_WINDOW_S", 60)

    # ─────────────────────────────────────────────────────────
    # LAJTS — policy limits and threat-model setting
    # ─────────────────────────────────────────────────────────
    A_MIN = _f("LAJTS_A_MIN", 0.994)     # minimum end-to-end availability
    R_MAX = _f("LAJTS_R_MAX", 0.01)      # maximum compromise risk
    O_MAX = _f("LAJTS_O_MAX", 2.0)       # maximum storage overhead n/k
    Q     = _f("LAJTS_Q", 0.05)          # assumed chance one authority is compromised

    # Used until telemetry has enough samples of its own.
    P_S_PRIOR = _f("LAJTS_P_S_PRIOR", 0.95)
    P_A_PRIOR = _f("LAJTS_P_A_PRIOR", 0.98)

    # File-size classes: (name, upper bound in bytes, representative size).
    # LAJTS keeps one cached decision per class.
    SIZE_CLASSES = [
        ("small",  256 * 1024,        128 * 1024),
        ("medium", 2 * 1024 * 1024,   1024 * 1024),
        ("large",  None,              6 * 1024 * 1024),
    ]

    # Retrieval: a shard later than HEDGE_FACTOR x its predicted time
    # triggers one extra request to a spare endpoint.
    HEDGE_FACTOR    = _f("HEDGE_FACTOR", 1.5)
    HEDGE_MIN_S     = _f("HEDGE_MIN_S", 0.15)
    REQUEST_TIMEOUT = _f("REQUEST_TIMEOUT", 60.0)

    TELEMETRY_REFRESH_S = _f("TELEMETRY_REFRESH_S", 30.0)
    TELEMETRY_PROBE_BYTES = _i("TELEMETRY_PROBE_BYTES", 256 * 1024)

    # "bbs" (zero-knowledge, selective disclosure) or the "ecdsa" fallback.
    CREDENTIAL_SCHEME = os.getenv("CREDENTIAL_SCHEME", "").lower()


# Proof-of-Stake validators. Consensus is existing infrastructure in
# this thesis, not part of the contribution.
VALIDATORS = {
    "Node_A": {"stake": 500, "address": "0xValidatorNodeAddressAAA"},
    "Node_B": {"stake": 300, "address": "0xValidatorNodeAddressBBB"},
    "Node_C": {"stake": 200, "address": "0xValidatorNodeAddressCCC"},
}


def size_class(nbytes: int) -> str:
    for name, upper, _ in Config.SIZE_CLASSES:
        if upper is None or nbytes < upper:
            return name
    return Config.SIZE_CLASSES[-1][0]


def real_providers_enabled() -> bool:
    return Config.REAL_PROVIDERS != "off"


def filebase_configured() -> bool:
    return bool(real_providers_enabled() and Config.FILEBASE_ACCESS_KEY
                and Config.FILEBASE_SECRET_KEY and Config.FILEBASE_BUCKET)


def filebase_legacy_configured() -> bool:
    """The old batch bucket is set, so old batches can still be read from it."""
    return bool(real_providers_enabled() and Config.FILEBASE_LEGACY_ACCESS_KEY
                and Config.FILEBASE_LEGACY_SECRET_KEY and Config.FILEBASE_LEGACY_BUCKET
                and Config.FILEBASE_LEGACY_BUCKET != Config.FILEBASE_BUCKET)


LOCAL_KUBO_ID = "kubo-local"


def kubo_binary() -> str:
    """Path of the ipfs program, or '' when it cannot be found."""
    import shutil
    if Config.KUBO_BIN:
        return Config.KUBO_BIN if os.path.isfile(Config.KUBO_BIN) else ""
    found = shutil.which("ipfs")
    if found:
        return found
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ("ipfs.exe", "ipfs"):
        path = os.path.join(here, os.pardir, "tools", "kubo", name)
        if os.path.isfile(path):
            return os.path.normpath(path)
    return ""


def local_kubo_enabled() -> bool:
    return bool(real_providers_enabled() and Config.KUBO_LOCAL != "off" and kubo_binary())


def kubo_endpoints() -> list:
    """[(id, api_url)]: the local node (when enabled) plus KUBO_ENDPOINTS."""
    out = []
    if not real_providers_enabled():
        return out
    if local_kubo_enabled():
        out.append((LOCAL_KUBO_ID, f"http://127.0.0.1:{Config.KUBO_API_PORT}"))
    for item in Config.KUBO_ENDPOINTS.split(","):
        if "=" in item:
            name, url = item.split("=", 1)
            if name.strip() and url.strip():
                out.append((name.strip(), url.strip().rstrip("/")))
    return out


def validate_config(verbose: bool = True) -> bool:
    """Check configuration at startup and print a short summary."""
    problems = []

    if Config.BATCH_MAX_RECORDS < 1:
        problems.append("BATCH_MAX_RECORDS must be at least 1")
    if Config.BATCH_MAX_WAIT_S <= 0:
        problems.append("BATCH_MAX_WAIT_S must be positive")
    if not (0 < Config.A_MIN < 1) or not (0 < Config.R_MAX < 1) or Config.O_MAX < 1:
        problems.append("LAJTS limits out of range (A_MIN, R_MAX in (0,1); O_MAX >= 1)")
    if Config.CREDENTIAL_SCHEME not in ("", "bbs", "ecdsa"):
        problems.append("CREDENTIAL_SCHEME must be 'bbs' or 'ecdsa'")

    if verbose:
        print("[CONFIG] Real providers: {r} | Filebase: {a} | Kubo nodes: {k}".format(
            r=Config.REAL_PROVIDERS,
            a="OK" if filebase_configured() else "off",
            k=len(kubo_endpoints()),
        ))
        print("[CONFIG] Batch: B={b} records or Delta={d}s | replicas={r}".format(
            b=Config.BATCH_MAX_RECORDS, d=Config.BATCH_MAX_WAIT_S, r=Config.BATCH_REPLICAS))
        print("[CONFIG] LAJTS limits: A_min={a} R_max={r} O_max={o} q={q}".format(
            a=Config.A_MIN, r=Config.R_MAX, o=Config.O_MAX, q=Config.Q))
        for p in problems:
            print(f"[CONFIG] WARNING: {p}")

    return not problems


if __name__ == "__main__":
    ok = validate_config()
    print("[CONFIG] All checks passed" if ok else "[CONFIG] Fix the warnings above")
