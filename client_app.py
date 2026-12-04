# ============================================================
# client_app.py — the client program, local web UI
#
#   python client_app.py                         http://127.0.0.1:5050
#   python client_app.py --profile bob --port 5051
#
# This is NOT the node. It is the user's own device: the only place
# where the key K and the plain file exist. It therefore binds to
# 127.0.0.1 only and must never be exposed to a network.
#
# Run a second instance with another --profile to act as a reader
# with a different identity and different credentials.
# ============================================================

import argparse
import io
import os
import secrets
import threading
import time

from flask import Flask, jsonify, render_template, request, send_file

from client.pipeline import Client, ClientError, PipelineOptions
from config import Config
from core.directory import DirectoryError
from security import credentials

app = Flask(__name__, template_folder="ui/templates", static_folder="ui/static")
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024

client: Client = None
profile_name = "default"
downloads = {}                 # token -> (name, bytes); plain files stay in this process
lock = threading.Lock()


def _default_enrol_code() -> str:
    path = os.path.join(Config.TESTBED_DIR, "secrets", "enrol_code.txt")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    return ""


def _fail(exc, status=400):
    return jsonify({"success": False, "error": str(exc)}), status


def _telemetry_view() -> dict:
    storage, authorities, _profiles = client.snapshot()
    return {
        "storage": [vars(s) for s in sorted(storage, key=lambda s: s.id)],
        "authorities": [vars(a) for a in authorities],
        "decisions": client.decisions.data,
        "updated_at": client.telemetry.data.get("updated_at", 0),
        "limits": {"A_min": Config.A_MIN, "R_max": Config.R_MAX, "O_max": Config.O_MAX,
                   "q": Config.Q},
    }


@app.route("/")
def home():
    return render_template("client.html", profile=profile_name)


@app.route("/api/state")
def api_state():
    policies = client.policies()
    return jsonify({
        "profile": profile_name,
        "owner_pk": client.owner_pk,
        "mode": client.options.mode,
        "node_url": client.node_url,
        "issuer": {"url": client.directory.issuer["url"],
                   "scheme": client.directory.issuer["scheme"]},
        "enrol_code": _default_enrol_code(),
        "credentials": [{"scheme": c["scheme"],
                         "attributes": credentials.credential_attributes(c)}
                        for c in client.credentials()],
        "policies": [{"id": pid, **p} for pid, p in policies.items()],
        "files": sorted(client.catalog().values(), key=lambda e: -e.get("uploaded_at", 0)),
    })


@app.route("/api/credential", methods=["POST"])
def api_credential():
    body = request.get_json(silent=True) or {}
    attrs = {str(k).strip(): str(v).strip() for k, v in (body.get("attributes") or {}).items()
             if str(k).strip()}
    if not attrs:
        return _fail("give at least one attribute")
    try:
        client.request_credential(attrs, body.get("enrol_code") or _default_enrol_code())
    except ClientError as exc:
        return _fail(exc)
    return jsonify({"success": True})


@app.route("/api/policy", methods=["POST"])
def api_policy():
    body = request.get_json(silent=True) or {}
    require = {str(k).strip(): str(v).strip() for k, v in (body.get("require") or {}).items()
               if str(k).strip()}
    if not require:
        return _fail("a policy needs at least one required attribute")
    return jsonify({"success": True,
                    "policy_id": client.create_policy(require, body.get("description", ""))})


@app.route("/api/telemetry", methods=["GET", "POST"])
def api_telemetry():
    if request.method == "POST":
        try:
            with lock:
                client.refresh_telemetry(rounds=2)
        except Exception as exc:
            return _fail(exc, 502)
    return jsonify({"success": True, **_telemetry_view()})


@app.route("/api/upload", methods=["POST"])
def api_upload():
    """Encrypt, split, lock and upload — all in this process, on this device."""
    uploaded = request.files.get("file")
    policy_id = request.form.get("policy_id", "")
    if not uploaded or not uploaded.filename:
        return _fail("choose a file")
    if not policy_id:
        return _fail("choose an access policy")
    try:
        result = client.upload(uploaded.read(), os.path.basename(uploaded.filename), policy_id)
    except ClientError as exc:
        return _fail(exc, 502)
    return jsonify({"success": True, "result": result})


@app.route("/api/retrieve", methods=["POST"])
def api_retrieve():
    file_id = ((request.get_json(silent=True) or {}).get("file_id") or "").strip().lower()
    if len(file_id) != 32:
        return _fail("a fileID is 32 hex characters")
    try:
        name, data, stats = client.retrieve(file_id)
    except ClientError as exc:
        return _fail(exc, 403)
    token = secrets.token_urlsafe(16)
    with lock:
        if len(downloads) >= 8:
            downloads.pop(next(iter(downloads)))
        downloads[token] = (name, data)
    return jsonify({"success": True, "stats": stats, "token": token, "name": name})


@app.route("/api/download/<token>")
def api_download(token):
    item = downloads.get(token)
    if not item:
        return _fail("download expired — read the file again", 404)
    return send_file(io.BytesIO(item[1]), as_attachment=True, download_name=item[0] or "file",
                     mimetype="application/octet-stream")


@app.route("/api/node_records")
def api_node_records():
    """Public records the node knows about, so a reader can pick a fileID."""
    try:
        rows = client.node_records()
    except ClientError as exc:
        return _fail(exc, 502)
    mine = client.owner_pk
    held = client.credentials()
    out = []
    for e in rows:
        policy = e.get("policy")
        out.append({
            "file_id": e["file_id"], "status": e["status"], "block_index": e.get("block_index"),
            "k": e["record"]["k"], "n": e["record"]["n"], "t": e["record"]["t"],
            "m": e["record"]["m"], "size": e["record"]["size"],
            "mine": e["record"]["owner_pk"] == mine,
            "require": (policy or {}).get("require"),
            "can_read": bool(policy) and any(credentials.satisfies(c, policy) for c in held),
            "admitted_at": e["admitted_at"],
        })
    return jsonify({"success": True, "records": out})


def _background_telemetry():
    while True:
        try:
            with lock:
                client.refresh_telemetry(rounds=1)
        except Exception as exc:
            print(f"[CLIENT] telemetry refresh failed: {type(exc).__name__}: {exc}")
        if Config.TELEMETRY_REFRESH_S <= 0:
            return
        time.sleep(Config.TELEMETRY_REFRESH_S)


def main():
    global client, profile_name
    ap = argparse.ArgumentParser(description="Client program — local web UI")
    ap.add_argument("--profile", default="default", help="local identity to use")
    ap.add_argument("--port", type=int, default=Config.CLIENT_PORT)
    ap.add_argument("--mode", choices=["light", "full"], default="light")
    # Loopback by default: the client handles keys and plain files. Docker sets
    # CLIENT_HOST=0.0.0.0 so the port can be published (to the host's loopback only).
    ap.add_argument("--host", default=Config.CLIENT_HOST)
    args = ap.parse_args()

    profile_name = args.profile
    try:
        client = Client(os.path.join(Config.CLIENT_DATA_DIR, args.profile),
                        options=PipelineOptions(mode=args.mode))
    except DirectoryError as exc:
        raise SystemExit(f"[CLIENT] {exc}")
    client.owner_pk                                       # create the identity on first run
    threading.Thread(target=_background_telemetry, daemon=True).start()

    import logging
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    print(f"[CLIENT] profile '{args.profile}' | http://127.0.0.1:{args.port} | "
          f"node {client.node_url} | {args.mode}-client mode")
    print(f"[CLIENT] Keys and plain files stay in this process. Bound to {args.host}.")
    app.run(host=args.host, port=args.port, debug=False, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
