# ============================================================
# app.py — THE NODE (Revision 3)
#
#   python app.py                 start the node on FLASK_PORT
#   python -m testbed.launch      start the node AND the testbed
#
# What the node does:
#   * checks file records and keeps them in a durable mempool
#   * returns a signed receipt (the user's upload wait ends there)
#   * groups records into batches (dual trigger), anchors each batch
#     with a Merkle root, serves records with Merkle proofs
#   * serves block headers to light clients
#
# What the node must NEVER see: the key K and the plain file.
# Encryption, erasure coding, locking K and decryption all happen in
# the separate client program (client_cli.py / client_app.py). This
# process only ever handles public records and ciphertext, so there
# is no upload-a-file or download-a-file route here on purpose.
# ============================================================

import argparse
import os
import threading
import time

from flask import Flask, jsonify, redirect, render_template, request, session

import database as db
from blockchain.blockchain import AdmissionError, HybridBlockchainEngine
from blockchain.pos_consensus import ProofOfStakeEngine
from config import Config, validate_config
from core.directory import Directory
from core.serve import serve
from core.util import summarize
from lajts import selector
from lajts.telemetry import Collector, TelemetryStore, profiles_from
from security import signing
from security.audit_log import get_audit_log, init_audit_table, log_action
from security.encryption import cipher_info
from storage.endpoints import EndpointPool, batch_replicas
from testbed import setup as tb_setup

app = Flask(__name__, template_folder="ui/templates", static_folder="ui/static")
app.config.from_object(Config)

db.init_db()
init_audit_table()
validate_config()

# ── Deployment directory and the node's own key ─────────────
tb_setup.build(Config.TESTBED_DIR, quiet=True)
directory = Directory.load()
node_sk = signing.private_from_pem(tb_setup.read_secret(Config.TESTBED_DIR, "node_key.pem"))
node_pk = signing.public_hex(node_sk)
if node_pk != directory.node["pk"]:
    raise SystemExit("[NODE] node_key.pem does not match public.json — "
                     "run: python -m testbed.setup --force")

os.makedirs(Config.NODE_DATA_DIR, exist_ok=True)
pool = EndpointPool(directory.storage_descriptors())
consensus_engine = ProofOfStakeEngine()
blockchain_network = HybridBlockchainEngine(
    directory, node_sk, node_pk,
    batch_targets=batch_replicas(pool, Config.BATCH_REPLICAS),
    consensus=consensus_engine,
)

# ── Node-side telemetry and LAJTS view (for the dashboard) ──
telemetry = TelemetryStore(os.path.join(Config.NODE_DATA_DIR, "telemetry.json"))
decisions = selector.DecisionCache(os.path.join(Config.NODE_DATA_DIR, "decisions.json"))
collector = Collector(pool, directory, telemetry, Config.TELEMETRY_PROBE_BYTES)
LIMITS = selector.Limits(Config.A_MIN, Config.R_MAX, Config.O_MAX, Config.Q)

metrics = {"admission_ms": [], "anchor_ms": [], "batch_wait_s": [], "record_bytes": [],
           "rejected": 0, "started_at": time.time()}


def snapshot():
    storage = telemetry.storage_infos(directory.storage_descriptors(), Config.P_S_PRIOR)
    authorities = telemetry.authority_infos(list(directory.authorities), Config.P_A_PRIOR)
    return storage, authorities, profiles_from(directory)


def refresh_lajts():
    collector.refresh()
    storage, authorities, profiles = snapshot()
    decisions.recompute(storage, authorities, profiles, Config.SIZE_CLASSES, LIMITS)


def _batcher_loop():
    """Steps 8 and 9 run here, off the user's critical path."""
    while True:
        time.sleep(0.5)
        try:
            block = blockchain_network.close_batch_if_due()
            if block:
                info = blockchain_network.last_batch
                metrics["anchor_ms"].append(info["anchor_ms"])
                metrics["batch_wait_s"].append(info["max_wait_s"])
                log_action("node", "BLOCK_CREATED",
                           f"Block #{block['Index']} by {block['Validator']} | "
                           f"{block['Record Count']} record(s) | trigger: {info['trigger']} | "
                           f"BatchCID {block['Batch CID'][:16]}")
        except Exception as exc:
            print(f"[BATCHER] {type(exc).__name__}: {exc}")


def _telemetry_loop():
    while True:
        try:
            refresh_lajts()
        except Exception as exc:
            print(f"[TELEMETRY] {type(exc).__name__}: {exc}")
        if Config.TELEMETRY_REFRESH_S <= 0:
            return
        time.sleep(Config.TELEMETRY_REFRESH_S)


_background_started = False


def start_background():
    global _background_started
    if _background_started:
        return
    _background_started = True
    threading.Thread(target=_batcher_loop, daemon=True, name="batcher").start()
    threading.Thread(target=_telemetry_loop, daemon=True, name="telemetry").start()


# ── helpers ─────────────────────────────────────────────────
def current_user():
    return session.get("user")


def client_ip():
    return request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()


def require_login_json():
    user = current_user()
    if not user:
        return None, (jsonify({"success": False, "error": "Login required"}), 401)
    return user, None


def public_entry(entry: dict, block: dict = None) -> dict:
    """What the node serves for one record: R, its policy, and its proof of inclusion."""
    out = {
        "file_id": entry["file_id"],
        "record_hash": entry["record_hash"],
        "record": entry["record"],
        "policy": entry["policy"],
        "status": entry["status"],
        "admitted_at": entry["admitted_at"],
        "receipt": entry["receipt"],
    }
    if entry["status"] == "anchored":
        out["block_index"] = entry["block_index"]
        out["leaf_index"] = entry["leaf_index"]
        out["merkle_proof"] = entry["merkle_proof"]
        if block is not None:
            out["header"] = block
    return out


# ============================================================
# Pages
# ============================================================
@app.route("/")
def index():
    return redirect("/dashboard") if current_user() else render_template("index.html")


@app.route("/login")
def login_page():
    return render_template("login.html")


@app.route("/register")
def register_page():
    return render_template("register.html")


@app.route("/dashboard")
def dashboard():
    user = current_user()
    if not user:
        return redirect("/login")
    log_action(user["email"], "VIEW_DASHBOARD", "Opened node dashboard", client_ip())
    return render_template("dashboard.html", user=user, client_port=Config.CLIENT_PORT)


@app.route("/logout")
def logout():
    user = current_user()
    if user:
        log_action(user["email"], "LOGOUT", "User logged out", client_ip())
    session.clear()
    return redirect("/login")


@app.route("/api/register", methods=["POST"])
def api_register():
    """
    A dashboard account only. No key pair is generated here any more:
    owner keys are created by the client program on the user's own
    device and never travel to the node.
    """
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not name or not email or len(password) < 6:
        return jsonify({"success": False,
                        "error": "Name, valid email and 6+ character password required"}), 400

    result = db.register_user(name, email, password)
    if not result.get("success"):
        return jsonify(result), 400

    session["user"] = {"id": result["user_id"], "name": name, "email": email,
                       "wallet_address": result["wallet_address"]}
    log_action(email, "REGISTER", "Dashboard account created", client_ip())
    return jsonify({"success": True, "wallet_address": result["wallet_address"]})


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    result = db.login_user(email, data.get("password") or "")
    if not result.get("success"):
        log_action(email, "LOGIN_FAILED", "Invalid credentials", client_ip())
        return jsonify(result), 401
    session["user"] = result["user"]
    log_action(email, "LOGIN", "User logged in", client_ip())
    return jsonify({"success": True})


# ============================================================
# Public node API (used by the client program)
# ============================================================
@app.route("/api/health")
def api_health():
    return jsonify({"ok": True, "height": blockchain_network.height(), "node_pk": node_pk})


@app.route("/api/directory")
def api_directory():
    data = dict(directory.data)
    data["storage"] = directory.storage_descriptors()
    return jsonify(data)


@app.route("/api/records", methods=["POST"])
def api_admit_record():
    """Upload step 7: admit a record and return a signed receipt."""
    start = time.perf_counter()
    body = request.get_json(silent=True) or {}
    record = body.get("record")
    try:
        receipt = blockchain_network.admit(record, body.get("policy"))
    except AdmissionError as exc:
        metrics["rejected"] += 1
        log_action("node", "RECORD_REJECTED", exc.reason, client_ip())
        return jsonify({"success": False, "error": exc.reason}), exc.status

    elapsed = (time.perf_counter() - start) * 1000
    metrics["admission_ms"].append(elapsed)
    metrics["record_bytes"].append(len(request.get_data()))
    log_action(record["owner_pk"][:16], "RECORD_ADMITTED",
               f"file {record['file_id'][:12]} | ({record['k']},{record['n']})+"
               f"({record['t']},{record['m']}) | {round(elapsed, 1)} ms", client_ip())
    return jsonify({"success": True, "receipt": receipt, "admission_ms": round(elapsed, 2)})


@app.route("/api/records/<file_id>")
def api_get_record(file_id):
    """
    Retrieval step 1 for a light client: the record and its Merkle
    proof in one round. The client checks the proof against its own
    block headers, so it does not have to trust this node. A record
    not yet anchored is served with the node's receipt instead.
    """
    entry = db.get_record_entry(file_id)
    if not entry:
        return jsonify({"success": False, "error": "unknown fileID"}), 404
    block = None
    if entry["status"] == "anchored":
        headers = blockchain_network.headers(entry["block_index"])
        block = headers[0] if headers else None
    return jsonify({"success": True, **public_entry(entry, block)})


@app.route("/api/records")
def api_list_records():
    limit = min(int(request.args.get("limit", 50)), 500)
    owner = request.args.get("owner", "")
    entries = db.list_records(limit)
    if owner:
        entries = [e for e in entries if e["owner_pk"] == owner]
    return jsonify([public_entry(e) for e in entries])


@app.route("/api/headers")
def api_headers():
    """Block headers for light clients."""
    start = int(request.args.get("from", 0))
    return jsonify({"headers": blockchain_network.headers(start),
                    "height": blockchain_network.height()})


@app.route("/api/batches/<int:index>")
def api_batch(index):
    batch = blockchain_network.load_batch(index)
    if batch is None:
        return jsonify({"success": False, "error": "unknown batch"}), 404
    return jsonify(batch)


@app.route("/api/chain")
def api_chain():
    chain = []
    for block in blockchain_network.headers():
        item = dict(block)
        item["records"] = [
            {"file_id": e["file_id"], "record_hash": e["record_hash"],
             "owner_pk": e["owner_pk"], "k": e["record"]["k"], "n": e["record"]["n"],
             "t": e["record"]["t"], "m": e["record"]["m"], "size": e["record"]["size"],
             "policy_id": e["record"]["policy_id"],
             "endpoints": [s["e"] for s in e["record"]["shards"]]}
            for e in db.list_records(block_index=block["Index"])
        ] if block["Index"] else []
        chain.append(item)
    return jsonify({"chain": chain, "length": len(chain),
                    "valid": blockchain_network.validate_chain()})


@app.route("/api/mempool_status")
def api_mempool_status():
    status = blockchain_network.mempool_status()
    pending = status.pop("pending")
    status["records"] = [
        {"file_id": p["file_id"], "owner_pk": p["owner_pk"][:20] + "...",
         "config": f"({p['record']['k']},{p['record']['n']})+({p['record']['t']},{p['record']['m']})",
         "waiting_s": round(time.time() - p["admitted_at"], 1)}
        for p in pending
    ]
    status["last_batch"] = blockchain_network.last_batch
    return jsonify(status)


# ============================================================
# Dashboard API
# ============================================================
@app.route("/api/lajts")
def api_lajts():
    """Node-side view of telemetry and of what LAJTS would choose."""
    storage, authorities, profiles = snapshot()
    size_name = request.args.get("size_class", Config.SIZE_CLASSES[-1][0])
    rep = next((r for n, _u, r in Config.SIZE_CLASSES if n == size_name),
               Config.SIZE_CLASSES[-1][2])

    configs = selector.enumerate_configs(storage, authorities, profiles, rep, LIMITS)
    configs.sort(key=lambda c: (not c.feasible, c.predicted_s, c.overhead))
    baselines = {}
    for sid, (label, _fn) in selector.STRATEGIES.items():
        d = selector.select(sid, storage, authorities, profiles, rep, LIMITS)
        baselines[sid] = {"label": label, "decision": d.to_json() if d else None}

    return jsonify({
        "limits": {"A_min": Config.A_MIN, "R_max": Config.R_MAX, "O_max": Config.O_MAX,
                   "q": Config.Q},
        "size_classes": [{"name": n, "upper_bytes": u, "representative_bytes": r}
                         for n, u, r in Config.SIZE_CLASSES],
        "size_class": size_name,
        "decisions": decisions.data,
        "candidates": [c.to_json() for c in configs[:40]],
        "candidate_count": len(configs),
        "feasible_count": sum(1 for c in configs if c.feasible),
        "baselines": baselines,
        "storage": [vars(s) for s in storage],
        "authorities": [vars(a) for a in authorities],
        "profiles": [vars(p) for p in profiles],
        "telemetry_updated_at": telemetry.data.get("updated_at", 0),
    })


@app.route("/api/lajts/refresh", methods=["POST"])
def api_lajts_refresh():
    user, error = require_login_json()
    if error:
        return error
    refresh_lajts()
    log_action(user["email"], "TELEMETRY_REFRESH", "Probed every endpoint and authority",
               client_ip())
    return jsonify({"success": True, "decisions": decisions.data})


@app.route("/api/validators")
def api_validators():
    rewards = db.get_validator_rewards()
    total_stake = sum(v["stake"] for v in consensus_engine.validators.values()) or 1
    result = []
    for name, info in consensus_engine.validators.items():
        reward = rewards.get(name, {})
        result.append({
            "name": name,
            "stake": info["stake"],
            "address": info["address"],
            "probability": round((info["stake"] / total_stake) * 100, 2),
            "blocks_mined": reward.get("blocks_mined", 0),
            "total_reward": reward.get("total_reward", 0),
        })
    return jsonify(result)


@app.route("/api/audit_log")
def api_audit_log():
    user, error = require_login_json()
    if error:
        return error
    return jsonify(get_audit_log(limit=150))


@app.route("/api/metrics")
def api_metrics():
    counts = db.record_counts()
    return jsonify({
        "admission_ms": summarize(metrics["admission_ms"]),
        "anchor_ms": summarize(metrics["anchor_ms"]),
        "batch_wait_s": summarize(metrics["batch_wait_s"]),
        "record_bytes": summarize(metrics["record_bytes"]),
        "records_anchored": counts["anchored"],
        "records_pending": counts["mempool"],
        "records_rejected": metrics["rejected"],
        "chain_length": len(blockchain_network.chain),
        "chain_valid": blockchain_network.validate_chain(),
        "blocks": max(0, len(blockchain_network.chain) - 1),
        "batch_replicas": [t.id for t in blockchain_network.batch_targets],
        "storage_endpoints": len(pool.all()),
        "emulated_endpoints": sum(1 for e in pool.all() if e.emulated),
        "authorities": len(directory.authorities),
        "cipher": cipher_info(),
        "credential_scheme": directory.issuer["scheme"],
        "uptime_s": round(time.time() - metrics["started_at"]),
    })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="The node")
    parser.add_argument("--port", type=int, default=Config.FLASK_PORT)
    parser.add_argument("--host", default=Config.FLASK_HOST)
    cli = parser.parse_args()

    start_background()
    print(f"[NODE] http://127.0.0.1:{cli.port} | height {blockchain_network.height()} | "
          f"batch replicas: {[t.id for t in blockchain_network.batch_targets]}")
    # Served by waitress so clients can keep their connection open.
    serve(app, cli.host, cli.port)
