# ============================================================
# testbed/kubo.py — the local Kubo (IPFS) node
#
#   python -m testbed.kubo            start the node on its own
#   python -m testbed.kubo --status   is it running?
#
# testbed.launch calls start() automatically when the ipfs program
# is found (see KUBO_* in config.py). The node joins the storage pool
# as endpoint "kubo-local", its own failure domain, and is a REAL
# IPFS implementation, not an emulated one.
#
# Its data lives in KUBO_REPO (testbed_data/kubo by default). The
# repository is created on first use and its ports are set every
# time, so they never clash with the testbed:
#
#   API      127.0.0.1:5001   what the endpoint adapter talks to
#   gateway  127.0.0.1:8180
#   swarm    4101             only used when KUBO_OFFLINE=false
#
# With KUBO_OFFLINE=true (the default) the node does not join the
# public IPFS network: shards stay on this machine, a lookup of an
# unknown CID fails at once instead of searching the internet, and
# measurements are not disturbed by network traffic. That makes it a
# local IPFS endpoint: real IPFS software and storage, local network.
# ============================================================

import argparse
import json
import os
import subprocess
import sys
import time

import requests

from config import Config, kubo_binary


class KuboError(Exception):
    pass


def api_url() -> str:
    return f"http://127.0.0.1:{Config.KUBO_API_PORT}"


def is_running(timeout: float = 2.0) -> bool:
    try:
        return requests.post(f"{api_url()}/api/v0/version", timeout=timeout).status_code == 200
    except requests.RequestException:
        return False


def _env(repo: str) -> dict:
    env = dict(os.environ)
    env["IPFS_PATH"] = os.path.abspath(repo)
    return env


def _run(binary: str, repo: str, *args):
    result = subprocess.run([binary, *args], env=_env(repo), capture_output=True, text=True)
    if result.returncode != 0:
        raise KuboError(f"ipfs {' '.join(args)} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def ensure_repo(binary: str, repo: str):
    """Create the node's repository on first use and set its ports."""
    if not os.path.exists(os.path.join(repo, "config")):
        os.makedirs(repo, exist_ok=True)
        _run(binary, repo, "init", "--profile=lowpower")
    settings = {
        "Addresses.API": f"/ip4/127.0.0.1/tcp/{Config.KUBO_API_PORT}",
        "Addresses.Gateway": f"/ip4/127.0.0.1/tcp/{Config.KUBO_GATEWAY_PORT}",
        "Addresses.Swarm": json.dumps([f"/ip4/0.0.0.0/tcp/{Config.KUBO_SWARM_PORT}",
                                       f"/ip4/0.0.0.0/udp/{Config.KUBO_SWARM_PORT}/quic-v1"]),
    }
    for key, value in settings.items():
        if value.startswith("["):
            _run(binary, repo, "config", "--json", key, value)
        else:
            _run(binary, repo, "config", key, value)


def start(log_path: str = None, timeout: float = 60.0):
    """
    Start the local node. Returns the Popen handle, or None when a node
    is already answering on the API port (it is then left alone).
    """
    if is_running():
        return None
    binary = kubo_binary()
    if not binary:
        raise KuboError("the ipfs program was not found — set KUBO_BIN in .env")
    repo = Config.KUBO_REPO
    ensure_repo(binary, repo)

    args = [binary, "daemon"]
    if Config.KUBO_OFFLINE:
        args.append("--offline")
    log = open(log_path, "w", encoding="utf-8") if log_path else subprocess.DEVNULL
    proc = subprocess.Popen(args, env=_env(repo), stdout=log, stderr=subprocess.STDOUT)
    proc.log_file = log if log_path else None

    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise KuboError(f"ipfs daemon exited during start-up (code {proc.returncode})"
                            + (f" — see {log_path}" if log_path else ""))
        if is_running():
            return proc
        time.sleep(0.3)
    stop(proc)
    raise KuboError("ipfs daemon did not answer in time")


def stop(proc):
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    log = getattr(proc, "log_file", None)
    if log:
        log.close()


def main():
    ap = argparse.ArgumentParser(description="The local Kubo (IPFS) node")
    ap.add_argument("--status", action="store_true", help="only report whether it is running")
    args = ap.parse_args()

    if args.status:
        print(f"[KUBO] {'running' if is_running() else 'not running'} at {api_url()}")
        sys.exit(0 if is_running() else 1)

    try:
        proc = start()
    except KuboError as exc:
        print(f"[KUBO] {exc}")
        sys.exit(1)
    if proc is None:
        print(f"[KUBO] already running at {api_url()}")
        return
    print(f"[KUBO] running at {api_url()} | repo {Config.KUBO_REPO} | "
          f"{'offline' if Config.KUBO_OFFLINE else 'online'} | Ctrl+C to stop")
    try:
        proc.wait()
    except KeyboardInterrupt:
        pass
    finally:
        stop(proc)


if __name__ == "__main__":
    main()
