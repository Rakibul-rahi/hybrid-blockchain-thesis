# ============================================================
# authority/server.py — one key-share authority
#
#   python -m authority.server --id a1 --port 7201
#
# Each authority is its own process holding ONE share of each
# profile key it belongs to. Together the m authorities of a profile
# are the guards of K; fewer than t of them learn nothing.
#
# Endpoints
#   GET  /health        liveness + mean checking time (for telemetry)
#   POST /decrypt       (R, policy, proof, nonce) -> encrypted partial decryption
#   POST /verify        the separate verification round of the ORIGINAL
#                       pipeline; only used by the Part B ablation
#   POST /admin/fault   delay / down / byzantine, for the evaluation
# ============================================================

import argparse
import json
import os
import time

from flask import Flask, Response, jsonify, request

from authority import checks
from config import Config
from core.directory import Directory
from core.serve import serve


def create_app(authority_id: str, directory: Directory, shares: dict,
               delay_ms: float = 0.0, admin_token: str = "",
               allow_ablation: bool = False) -> Flask:
    app = Flask(f"authority-{authority_id}")
    index = directory.authorities[authority_id]["index"]
    profile_pks = {name: directory.profile_pk(name) for name in shares}

    state = {"delay_s": delay_ms / 1000.0, "extra_delay_s": 0.0, "down": False,
             "byzantine": False, "served": 0, "rejected": 0, "proc_ms": 0.0}

    def gate():
        if state["down"]:
            return Response("authority down", status=503)
        time.sleep(state["delay_s"] + state["extra_delay_s"])
        return None

    def run_checks(body):
        start = time.perf_counter()
        try:
            reply = checks.process(
                body, authority_id=authority_id, index=index, shares=shares,
                profile_pks=profile_pks, freshness_s=Config.FRESHNESS_WINDOW_S,
                allow_ablation=allow_ablation, byzantine=state["byzantine"],
            )
            state["served"] += 1
            return reply, 200
        except checks.Rejected as rej:
            state["rejected"] += 1
            return rej.to_json(), 403
        finally:
            ms = (time.perf_counter() - start) * 1000
            state["proc_ms"] = ms if not state["proc_ms"] else 0.8 * state["proc_ms"] + 0.2 * ms

    @app.get("/health")
    def health():
        bad = gate()
        if bad:
            return bad
        return jsonify({"id": authority_id, "index": index, "ok": True,
                        "profiles": sorted(shares), "proc_ms": round(state["proc_ms"], 3),
                        "served": state["served"], "rejected": state["rejected"]})

    @app.post("/decrypt")
    def decrypt():
        bad = gate()
        if bad:
            return bad
        reply, status = run_checks(request.get_json(silent=True) or {})
        return jsonify(reply), status

    @app.post("/verify")
    def verify():
        bad = gate()
        if bad:
            return bad
        reply, status = run_checks(request.get_json(silent=True) or {})
        if status != 200:
            return jsonify(reply), status
        return jsonify({"ok": True, "authority": authority_id, "verified": True})

    @app.post("/admin/fault")
    def fault():
        if admin_token and request.headers.get("X-Admin-Token") != admin_token:
            return Response("forbidden", status=403)
        body = request.get_json(silent=True) or {}
        if body.get("reset"):
            state.update(extra_delay_s=0.0, down=False, byzantine=False)
        for key in ("down", "byzantine"):
            if key in body:
                state[key] = bool(body[key])
        if "extra_delay_ms" in body:
            state["extra_delay_s"] = float(body["extra_delay_ms"]) / 1000.0
        return jsonify({k: state[k] for k in ("down", "byzantine", "extra_delay_s")})

    return app


def main():
    ap = argparse.ArgumentParser(description="Threshold-decryption authority")
    ap.add_argument("--id", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--delay-ms", type=float, default=0)
    ap.add_argument("--testbed", default=Config.TESTBED_DIR)
    ap.add_argument("--admin-token", default=os.getenv("TESTBED_ADMIN_TOKEN", ""))
    ap.add_argument("--allow-ablation", action="store_true",
                    help="accept the insecure Part B ablation modes (evaluation only)")
    args = ap.parse_args()

    directory = Directory.load(os.path.join(args.testbed, "public.json"))
    with open(os.path.join(args.testbed, "secrets", f"authority_{args.id}.json"),
              "r", encoding="utf-8") as fh:
        shares = {name: int(value, 16) for name, value in json.load(fh)["shares"].items()}

    app = create_app(args.id, directory, shares, args.delay_ms, args.admin_token,
                     args.allow_ablation)
    print(f"[AUTHORITY {args.id}] port {args.port} | profiles {sorted(shares)} | "
          f"delay {args.delay_ms} ms", flush=True)
    serve(app, "127.0.0.1", args.port)


if __name__ == "__main__":
    main()
