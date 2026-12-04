# ============================================================
# storage/emulated_endpoint.py — an emulated storage endpoint
#
#   python -m storage.emulated_endpoint --id em1 --port 7101 \
#          --rtt-ms 40 --bw-mbps 1.5
#
# Revision 3 needs at least 8 storage endpoints in separate failure
# domains. Where real machines are not available the gap is filled
# with processes like this one, with INJECTED delay, bandwidth and
# loss. Results obtained from them must be reported as emulated.
#
# What is emulated:
#   * round-trip time     a fixed delay before every reply (+ jitter)
#   * bandwidth           the body is streamed at BW bytes/second,
#                         so a shard takes RTT + size/BW
#   * connection setup    a NEW connection costs two extra round
#                         trips (TCP + TLS); a reused one does not
#   * loss                a request fails with a given probability
#
# Faults for the evaluation are switched at run time through
# POST /admin/fault (slow provider, provider down, corrupt shard).
# ============================================================

import argparse
import os
import random
import threading
import time

from flask import Flask, Response, jsonify, request

from core.serve import serve
from storage.cid import compute_cid


def create_app(endpoint_id: str, data_dir: str, rtt_ms: float, bw_mbps: float,
               jitter_ms: float = 0.0, loss: float = 0.0, admin_token: str = "",
               handshake_rtts: float = 2.0) -> Flask:
    app = Flask(f"endpoint-{endpoint_id}")
    os.makedirs(data_dir, exist_ok=True)

    state = {
        "rtt_s": rtt_ms / 1000.0,
        "bw_bps": bw_mbps * 1e6,
        "jitter_s": jitter_ms / 1000.0,
        "loss": loss,
        # faults
        "down": False,
        "extra_delay_s": 0.0,
        "bw_factor": 1.0,
        "corrupt": False,
    }
    seen_connections = {}
    lock = threading.Lock()

    def path_for(cid: str) -> str:
        safe = "".join(ch for ch in cid if ch.isalnum())
        return os.path.join(data_dir, safe)

    def network_delay():
        """RTT, jitter, any injected slowdown and the cost of a new connection."""
        delay = state["rtt_s"] + state["extra_delay_s"]
        if state["jitter_s"]:
            delay += random.uniform(0, state["jitter_s"])
        conn = (request.environ.get("REMOTE_ADDR"), request.environ.get("REMOTE_PORT"))
        with lock:
            fresh = conn not in seen_connections
            seen_connections[conn] = time.time()
            if len(seen_connections) > 4096:
                for key in sorted(seen_connections, key=seen_connections.get)[:2048]:
                    del seen_connections[key]
        if fresh:
            delay += handshake_rtts * state["rtt_s"]
        time.sleep(delay)

    def unavailable():
        if state["down"]:
            return Response("endpoint down", status=503)
        if state["loss"] and random.random() < state["loss"]:
            return Response("request lost", status=503)
        return None

    def transfer_time(nbytes: int) -> float:
        return nbytes / max(state["bw_bps"] * state["bw_factor"], 1.0)

    @app.get("/health")
    def health():
        bad = unavailable()
        if bad:
            return bad
        network_delay()
        return jsonify({"id": endpoint_id, "ok": True, "emulated": True})

    @app.put("/shard/<cid>")
    def put_shard(cid):
        bad = unavailable()
        if bad:
            return bad
        data = request.get_data()
        network_delay()
        time.sleep(transfer_time(len(data)))
        tmp = path_for(cid) + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path_for(cid))
        return jsonify({"ok": True, "size": len(data)})

    @app.get("/shard/<cid>")
    def get_shard(cid):
        bad = unavailable()
        if bad:
            return bad
        path = path_for(cid)
        if not os.path.exists(path):
            return Response("not found", status=404)
        with open(path, "rb") as fh:
            data = fh.read()
        if state["corrupt"] and data:
            data = bytes([data[0] ^ 0xFF]) + data[1:]
        network_delay()

        bps = max(state["bw_bps"] * state["bw_factor"], 1.0)
        chunk = int(max(16 * 1024, bps * 0.02))

        def stream():
            start = time.perf_counter()
            sent = 0
            while sent < len(data):
                piece = data[sent:sent + chunk]
                sent += len(piece)
                yield piece
                # Pace against the wall clock so sleep granularity does not
                # drift. The response only ends once the last piece's time
                # has passed, so the whole body takes size / bandwidth.
                wait = start + sent / bps - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)

        return Response(stream(), mimetype="application/octet-stream",
                        headers={"Content-Length": str(len(data))})

    @app.get("/stat/<cid>")
    def stat(cid):
        """The provider computes and reports the CID (ablation only)."""
        bad = unavailable()
        if bad:
            return bad
        path = path_for(cid)
        if not os.path.exists(path):
            return Response("not found", status=404)
        with open(path, "rb") as fh:
            data = fh.read()
        network_delay()
        return jsonify({"cid": compute_cid(data), "size": len(data)})

    @app.post("/admin/fault")
    def fault():
        if admin_token and request.headers.get("X-Admin-Token") != admin_token:
            return Response("forbidden", status=403)
        body = request.get_json(silent=True) or {}
        if body.get("reset"):
            state.update(down=False, extra_delay_s=0.0, bw_factor=1.0, corrupt=False)
        for key in ("down", "corrupt"):
            if key in body:
                state[key] = bool(body[key])
        if "extra_delay_ms" in body:
            state["extra_delay_s"] = float(body["extra_delay_ms"]) / 1000.0
        if "bw_factor" in body:
            state["bw_factor"] = max(0.001, float(body["bw_factor"]))
        return jsonify({k: state[k] for k in ("down", "extra_delay_s", "bw_factor", "corrupt")})

    return app


def main():
    ap = argparse.ArgumentParser(description="Emulated storage endpoint")
    ap.add_argument("--id", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--data", default="")
    ap.add_argument("--rtt-ms", type=float, default=40)
    ap.add_argument("--bw-mbps", type=float, default=1.5)
    ap.add_argument("--jitter-ms", type=float, default=0)
    ap.add_argument("--loss", type=float, default=0)
    ap.add_argument("--admin-token", default=os.getenv("TESTBED_ADMIN_TOKEN", ""))
    args = ap.parse_args()

    data_dir = args.data or os.path.join("testbed_data", "shards", args.id)
    app = create_app(args.id, data_dir, args.rtt_ms, args.bw_mbps, args.jitter_ms,
                     args.loss, args.admin_token)
    print(f"[ENDPOINT {args.id}] emulated | port {args.port} | "
          f"RTT {args.rtt_ms} ms | {args.bw_mbps} MB/s", flush=True)
    serve(app, "127.0.0.1", args.port)


if __name__ == "__main__":
    main()
