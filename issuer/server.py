# ============================================================
# issuer/server.py — the credential issuer
#
#   python -m issuer.server --port 7300
#
# The organisation that hands out credentials, for example the
# university department. It signs a credential such as
# "role = member, project = X" for people an owner's policy allows.
#
# The issuer knows who it issued credentials to. It never learns
# which files a holder later reads: with BBS the proof shown to the
# authorities cannot be linked back to the issued credential.
#
# Issuance here is gated by an enrolment code written at setup
# (testbed_data/secrets/enrol_code.txt). Deciding who deserves a
# credential is outside the thesis.
# ============================================================

import argparse
import hmac
import json
import os

from flask import Flask, jsonify, request

from config import Config
from core.serve import serve
from security import credentials


def create_app(issuer_key: dict, enrol_code: str) -> Flask:
    app = Flask("issuer")
    issued = {"count": 0}

    @app.get("/info")
    def info():
        return jsonify({"scheme": issuer_key["scheme"], "pk": issuer_key["pk"],
                        "issued": issued["count"]})

    @app.post("/issue")
    def issue():
        body = request.get_json(silent=True) or {}
        if not hmac.compare_digest(str(body.get("enrol_code", "")), enrol_code):
            return jsonify({"ok": False, "error": "wrong enrolment code"}), 403
        attributes = body.get("attributes")
        if not isinstance(attributes, dict) or not attributes:
            return jsonify({"ok": False, "error": "attributes are required"}), 400
        try:
            cred = credentials.issue(issuer_key, attributes, body.get("holder_pk", ""))
        except credentials.CredentialError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        issued["count"] += 1
        return jsonify({"ok": True, "credential": cred})

    return app


def main():
    ap = argparse.ArgumentParser(description="Credential issuer")
    ap.add_argument("--port", type=int, default=7300)
    ap.add_argument("--testbed", default=Config.TESTBED_DIR)
    args = ap.parse_args()

    secrets_dir = os.path.join(args.testbed, "secrets")
    with open(os.path.join(secrets_dir, "issuer_key.json"), "r", encoding="utf-8") as fh:
        issuer_key = json.load(fh)
    with open(os.path.join(secrets_dir, "enrol_code.txt"), "r", encoding="utf-8") as fh:
        enrol_code = fh.read().strip()

    print(f"[ISSUER] port {args.port} | scheme {issuer_key['scheme']}", flush=True)
    serve(create_app(issuer_key, enrol_code), "127.0.0.1", args.port, threads=8)


if __name__ == "__main__":
    main()
