# ============================================================
# core/serve.py — run a Flask app with persistent connections
#
# Flask's built-in development server answers every request with
# "Connection: close", so a client can never reuse a connection.
# Connection reuse is one of the measured improvements (Part B, B4),
# so the node, the authorities and the emulated storage endpoints are
# served by waitress, which keeps HTTP/1.1 connections open.
#
# If waitress is not installed the development server is used and a
# warning is printed: everything still works, but every request then
# pays a new connection.
# ============================================================


def serve(app, host: str, port: int, threads: int = 32):
    try:
        from waitress import serve as waitress_serve
    except ImportError:
        print("[SERVE] waitress is not installed — falling back to the Flask development "
              "server (no connection reuse). Run: pip install waitress", flush=True)
        app.run(host=host, port=port, threaded=True, use_reloader=False, debug=False)
        return
    waitress_serve(app, host=host, port=port, threads=threads, connection_limit=1000,
                   channel_timeout=120, ident=None, _quiet=True)
