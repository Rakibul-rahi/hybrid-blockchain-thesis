# ============================================================
# testbed/setup.py — one-time trusted setup
#
#   python -m testbed.setup              create what is missing
#   python -m testbed.setup --force      regenerate ALL keys (old
#                                        records become unreadable)
#
# Writes testbed_data/:
#
#   public.json                 the public directory (no secrets)
#   secrets/authority_<id>.json one key share per profile, per authority
#   secrets/node_key.pem        the node's receipt-signing key
#   secrets/issuer_key.json     the credential issuer's key
#   secrets/enrol_code.txt      code the issuer asks for
#   secrets/admin_token.txt     token for fault injection
#
# Testbed shape required by Revision 3:
#   * at least 8 storage endpoints in separate failure domains
#   * 7 authorities, with profiles (2,3), (3,5) and (4,7)
#
# TRUSTED SETUP: this script is the dealer. It generates each profile
# key and Shamir-shares it, so it briefly sees the private keys. A
# distributed key generation protocol would remove that trust and is
# listed as future work in the thesis. In a real deployment each
# secrets/authority_<id>.json would be moved to its own machine.
# ============================================================

import argparse
import json
import os
import secrets

from config import Config
from security import credentials, signing, tdh2

AUTHORITY_COUNT = 7
PROFILES = [("2of3", 2, 3), ("3of5", 3, 5), ("4of7", 4, 7)]

# Emulated network conditions. Bandwidths span 1.0 to 2.0 MB/s, as in
# the worked example of the thesis. (round trip ms, bandwidth MB/s)
EMULATED_STORAGE = [
    (20, 2.00), (25, 1.96), (30, 1.80), (35, 1.67),
    (45, 1.41), (50, 1.33), (60, 1.10), (70, 1.00),
]
EMULATED_AUTHORITY_DELAY_MS = [15, 20, 25, 30, 35, 45, 55]

STORAGE_BASE_PORT = 7101
AUTHORITY_BASE_PORT = 7201
ISSUER_PORT = 7300


def _write(path: str, text: str):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def build(testbed_dir: str, force: bool = False, scheme: str = "", bw_scale: float = 1.0,
          node_url: str = "", quiet: bool = False) -> dict:
    public_path = os.path.join(testbed_dir, "public.json")
    secrets_dir = os.path.join(testbed_dir, "secrets")

    if os.path.exists(public_path) and not force:
        with open(public_path, "r", encoding="utf-8") as fh:
            public = json.load(fh)
        if not quiet:
            print(f"[SETUP] {public_path} already exists — keeping existing keys "
                  f"(use --force to regenerate)")
        return public

    scheme = scheme or Config.CREDENTIAL_SCHEME or credentials.DEFAULT_SCHEME
    os.makedirs(secrets_dir, exist_ok=True)

    # ── authorities and (t,m) profiles ──────────────────────
    authorities = [
        {"id": f"a{i}", "index": i, "url": f"http://127.0.0.1:{AUTHORITY_BASE_PORT + i - 1}",
         "emulated": True, "delay_ms": EMULATED_AUTHORITY_DELAY_MS[i - 1]}
        for i in range(1, AUTHORITY_COUNT + 1)
    ]
    shares_by_authority = {a["id"]: {} for a in authorities}
    profiles = []
    for name, t, m in PROFILES:
        pk, shares = tdh2.deal(t, m)
        members = [f"a{i}" for i in range(1, m + 1)]
        for i, share in shares.items():
            shares_by_authority[f"a{i}"][name] = format(share, "064x")
        profiles.append({"name": name, "t": t, "m": m, "members": members,
                         "pk": pk.to_json()})
    for aid, shares in shares_by_authority.items():
        _write(os.path.join(secrets_dir, f"authority_{aid}.json"),
               json.dumps({"id": aid, "shares": shares}, indent=1))

    # ── emulated storage endpoints ──────────────────────────
    storage = []
    for i, (rtt_ms, bw) in enumerate(EMULATED_STORAGE, start=1):
        storage.append({
            "id": f"em{i}", "kind": "emulated", "domain": f"em{i}", "emulated": True,
            "url": f"http://127.0.0.1:{STORAGE_BASE_PORT + i - 1}",
            "net": {"rtt_ms": rtt_ms, "bw_mbps": round(bw * bw_scale, 3), "jitter_ms": 4},
        })

    # ── node, issuer, tokens ────────────────────────────────
    node_sk = signing.generate_private_key()
    _write(os.path.join(secrets_dir, "node_key.pem"), signing.private_to_pem(node_sk))

    issuer_key = credentials.issuer_keygen(scheme)
    _write(os.path.join(secrets_dir, "issuer_key.json"), json.dumps(issuer_key, indent=1))
    _write(os.path.join(secrets_dir, "enrol_code.txt"), secrets.token_hex(8))
    _write(os.path.join(secrets_dir, "admin_token.txt"), secrets.token_hex(16))

    public = {
        "version": 3,
        "group": "P-256",
        "node": {"url": node_url or f"http://127.0.0.1:{Config.FLASK_PORT}",
                 "pk": signing.public_hex(node_sk)},
        "issuer": {"url": f"http://127.0.0.1:{ISSUER_PORT}", "scheme": scheme,
                   "pk": issuer_key["pk"]},
        "authorities": authorities,
        "profiles": profiles,
        "storage": storage,
    }
    _write(public_path, json.dumps(public, indent=1))

    if not quiet:
        print(f"[SETUP] Wrote {public_path}")
        print(f"[SETUP] {len(authorities)} authorities, profiles "
              f"{', '.join(f'({t},{m})' for _, t, m in PROFILES)}")
        print(f"[SETUP] {len(storage)} emulated storage endpoints, one failure domain each")
        print(f"[SETUP] Credential scheme: {scheme}")
        print(f"[SETUP] Secrets are in {secrets_dir} — never commit them")
    return public


def read_secret(testbed_dir: str, name: str) -> str:
    with open(os.path.join(testbed_dir, "secrets", name), "r", encoding="utf-8") as fh:
        return fh.read().strip()


def main():
    ap = argparse.ArgumentParser(description="One-time trusted setup of the testbed")
    ap.add_argument("--dir", default=Config.TESTBED_DIR)
    ap.add_argument("--force", action="store_true", help="regenerate every key")
    ap.add_argument("--scheme", choices=["bbs", "ecdsa"], default="")
    ap.add_argument("--bw-scale", type=float, default=1.0,
                    help="multiply emulated bandwidth (e.g. 10 for quicker test runs)")
    ap.add_argument("--node-url", default="")
    args = ap.parse_args()
    build(args.dir, args.force, args.scheme, args.bw_scale, args.node_url)


if __name__ == "__main__":
    main()
