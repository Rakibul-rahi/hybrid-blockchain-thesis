"""
verify_setup.py — run from the project root:  python verify_setup.py

Read-only health check of every layer of the Revision 3 system:
configuration, the public directory and key material, the
cryptographic stack, chain integrity, the record index, and (when
they are running) the testbed processes and real providers.
"""

import json
import os
import sys

results = {"pass": 0, "fail": 0, "warn": 0}


def ok(msg):
    print(f"  [PASS] {msg}"); results["pass"] += 1


def bad(msg):
    print(f"  [FAIL] {msg}"); results["fail"] += 1


def warn(msg):
    print(f"  [WARN] {msg}"); results["warn"] += 1


def info(msg):
    print(f"         {msg}")


def section(title):
    print(f"\n=== {title} " + "=" * max(0, 52 - len(title)))


# ─────────────────────────────────────────────────────────────
section("1. Configuration")
try:
    from config import (Config, filebase_configured, kubo_binary, kubo_endpoints,
                        local_kubo_enabled, validate_config)
    ok("config.py loaded") if validate_config(verbose=False) else warn("config has warnings — run: python config.py")
    info(f"Batch: B={Config.BATCH_MAX_RECORDS} records or Delta={Config.BATCH_MAX_WAIT_S}s")
    info(f"LAJTS limits: A_min={Config.A_MIN} R_max={Config.R_MAX} O_max={Config.O_MAX} q={Config.Q}")
    info(f"Real providers: {Config.REAL_PROVIDERS} | Filebase {'on' if filebase_configured() else 'off'}"
         f" | Kubo nodes {len(kubo_endpoints())}")
    if local_kubo_enabled():
        info(f"Local Kubo: {kubo_binary()} (repo {Config.KUBO_REPO})")
    elif Config.KUBO_LOCAL != "off":
        info("Local Kubo: ipfs program not found — set KUBO_BIN to use it")
except Exception as exc:
    bad(f"config.py failed to load: {exc}")
    sys.exit(1)


# ─────────────────────────────────────────────────────────────
section("2. Cryptographic stack")
try:
    from security import credentials, encryption, reply_box, tdh2
    from storage import reed_solomon as rs
    from storage.cid import compute_cid

    pk, shares = tdh2.deal(3, 5)
    key = os.urandom(32)
    ct = tdh2.encrypt(pk, key, b"label")
    parts = {i: tdh2.share_decrypt(pk, ct, b"label", i, shares[i]) for i in (1, 3, 5)}
    good = (tdh2.verify_ciphertext(pk, ct, b"label")
            and not tdh2.verify_ciphertext(pk, ct, b"another label")
            and all(tdh2.verify_share(pk, ct, i, s) for i, s in parts.items())
            and tdh2.combine(pk, ct, b"label", parts) == key)
    ok(f"TDH2 (3,5): label binding, DLEQ and combination work ({len(ct)}-byte ciphertext)") \
        if good else bad("TDH2 self-test failed")

    data = os.urandom(50_001)
    sh = rs.encode(data, 4, 7)
    ok("Reed-Solomon (4,7): rebuilt from 4 of 7 shards") \
        if rs.decode({i: sh[i] for i in (1, 4, 5, 6)}, 4, 7, len(data)) == data \
        else bad("Reed-Solomon self-test failed")

    ok("Local CID matches the IPFS reference vector") \
        if compute_cid(b"hello world\n") == "QmT78zSuBmuS4z925WZfrqQ1qHaJ56DQaTfyMUF7F8ff5o" \
        else bad("CID computation is wrong")

    esk, epk = reply_box.new_one_time_key()
    ok("Reply encryption to a one-time key works") \
        if reply_box.open_box(esk, reply_box.seal(epk, b"x")) == b"x" else bad("reply box failed")

    c = encryption.encrypt(key, b"\x00" * 12, b"plain")
    ok("AES-256-GCM round trip") if encryption.decrypt(key, b"\x00" * 12, c) == b"plain" \
        else bad("AES-GCM failed")

    if credentials.BBS_AVAILABLE:
        ok("BBS library available (zero-knowledge credentials)")
    else:
        warn("BBS library missing — the ECDSA fallback credential will be used "
             "(pip install ursa-bbs-signatures)")
except Exception as exc:
    bad(f"crypto self-test crashed: {type(exc).__name__}: {exc}")


# ─────────────────────────────────────────────────────────────
section("3. Public directory and keys")
directory = None
try:
    from core.directory import Directory
    from security import signing

    directory = Directory.load()
    ok(f"{Directory.default_path()} loaded")
    emulated = [s for s in directory.storage_descriptors() if s.get("emulated")]
    real = [s for s in directory.storage_descriptors() if not s.get("emulated")]
    total = len(emulated) + len(real)
    (ok if total >= 8 else bad)(f"{total} storage endpoints ({len(emulated)} emulated, "
                                f"{len(real)} real) — Revision 3 needs at least 8")
    (ok if len(directory.authorities) >= 7 else bad)(
        f"{len(directory.authorities)} authorities — Revision 3 needs 7")
    info("Profiles: " + ", ".join(f"({p['t']},{p['m']})" for p in directory.profiles.values()))
    info(f"Credential scheme: {directory.issuer['scheme']}")

    secrets_dir = os.path.join(Config.TESTBED_DIR, "secrets")
    with open(os.path.join(secrets_dir, "node_key.pem"), "r", encoding="ascii") as fh:
        node_pk = signing.public_hex(signing.private_from_pem(fh.read()))
    ok("Node key matches the directory") if node_pk == directory.node["pk"] \
        else bad("node_key.pem does not match public.json")

    from security import group
    mismatched = 0
    for a in directory.authorities.values():
        with open(os.path.join(secrets_dir, f"authority_{a['id']}.json"), "r",
                  encoding="utf-8") as fh:
            held = json.load(fh)["shares"]
        for name, share_hex in held.items():
            if group.G.mul(int(share_hex, 16)) != directory.profile_pk(name).vks[a["index"]]:
                mismatched += 1
    ok("Every authority key share matches its public verification key") if not mismatched \
        else bad(f"{mismatched} key share(s) do not match the directory")
except Exception as exc:
    bad(f"{type(exc).__name__}: {exc}")
    info("Run:  python -m testbed.setup")


# ─────────────────────────────────────────────────────────────
section("4. Chain integrity")
try:
    from blockchain.blockchain import verify_header_chain
    from blockchain import merkle

    chain_dir = os.path.join(Config.NODE_DATA_DIR, "chain")
    blocks = []
    if os.path.isdir(chain_dir):
        for name in sorted(os.listdir(chain_dir), key=lambda n: int(n.split(".")[0])
                           if n.split(".")[0].isdigit() else -1):
            if name.endswith(".json") and name.split(".")[0].isdigit():
                with open(os.path.join(chain_dir, name), "r", encoding="utf-8") as fh:
                    blocks.append(json.load(fh))
    info(f"{len(blocks)} block(s) on disk")
    if blocks:
        ok("Every block hash recomputes and links to the previous block") \
            if verify_header_chain(blocks) else bad("chain FAILED validation")
        wrong = 0
        for b in blocks:
            path = os.path.join(Config.NODE_DATA_DIR, "batches", f"{b['Index']}.json")
            if os.path.exists(path):
                with open(path, "rb") as fh:
                    batch = json.loads(fh.read())
                if merkle.merkle_root(batch["record_hashes"]) != b["Merkle Root"]:
                    wrong += 1
        ok("Every stored batch matches its anchored Merkle root") if not wrong \
            else bad(f"{wrong} batch(es) do not match the chain")
    else:
        info("No blocks yet — upload a file with the client program")
except Exception as exc:
    bad(f"chain check failed: {type(exc).__name__}: {exc}")


# ─────────────────────────────────────────────────────────────
section("5. Record index")
try:
    import database as db
    if os.path.exists(db.DB_FILE):
        conn = db.get_db()
        has = conn.execute("SELECT name FROM sqlite_master WHERE name = 'records'").fetchone()
        conn.close()
        if has:
            counts = db.record_counts()
            ok(f"{counts['anchored']} record(s) anchored, {counts['mempool']} in the mempool")
        else:
            info("records table not created yet — start the node once")
    else:
        info("no database yet — start the node once")
except Exception as exc:
    bad(f"database check failed: {type(exc).__name__}: {exc}")


# ─────────────────────────────────────────────────────────────
section("6. Running services")
if directory is not None:
    import requests
    from storage.endpoints import EndpointPool

    up = down = 0
    for ep in EndpointPool(directory.storage_descriptors()).all():
        try:
            rtt = ep.ping(timeout=4)
            up += 1
            if not ep.emulated:
                ok(f"real provider '{ep.id}' reachable ({round(rtt * 1000)} ms)")
        except Exception as exc:
            down += 1
            if ep.kind == "kubo" and ep.desc.get("url", "").startswith("http://127.0.0.1"):
                warn(f"local Kubo node '{ep.id}' is not running — it starts with "
                     f"python -m testbed.launch")
            elif not ep.emulated:
                bad(f"real provider '{ep.id}': {exc}")
    a_up = 0
    for a in directory.authorities.values():
        try:
            a_up += requests.get(f"{a['url']}/health", timeout=3).status_code == 200
        except requests.RequestException:
            pass
    if up + a_up == 0:
        info("Testbed is not running — start it with:  python -m testbed.launch")
    else:
        (ok if down == 0 else warn)(f"{up} storage endpoint(s) up, {down} unreachable")
        (ok if a_up == len(directory.authorities) else warn)(
            f"{a_up}/{len(directory.authorities)} authorities up")
        try:
            h = requests.get(f"{directory.node['url']}/api/health", timeout=3).json()
            ok(f"Node up at height {h['height']}")
        except Exception:
            warn("Node is not running")


section("Summary")
print(f"  {results['pass']} passed, {results['fail']} failed, {results['warn']} warnings")
sys.exit(1 if results["fail"] else 0)
