# ============================================================
# testbed/launch.py — start the whole testbed
#
#   python -m testbed.launch             everything, including the node
#   python -m testbed.launch --no-node   storage, authorities, issuer only
#   python -m testbed.launch --no-kubo   without the local Kubo node
#
# Each party is its own process, as the evaluation plan requires:
#
#   8 emulated storage endpoints   ports 7101-7108
#   7 authorities                  ports 7201-7207
#   1 credential issuer            port  7300
#   1 node (app.py)                port  5000
#
# The LOCAL Kubo (IPFS) node is started here too when the ipfs
# program is found (testbed/kubo.py, KUBO_* in .env). Hosted providers
# (Filebase) join the endpoint pool automatically when their
# credentials are in .env and REAL_PROVIDERS is not "off".
#
# Logs go to testbed_data/logs/. Ctrl+C stops everything.
# ============================================================

import argparse
import os
import subprocess
import sys
import time
from urllib.parse import urlparse

import requests

from config import Config
from config import local_kubo_enabled
from testbed import kubo
from testbed import setup as tb_setup


class Testbed:
    def __init__(self, testbed_dir: str = None, with_node: bool = True,
                 allow_ablation: bool = False, env: dict = None, quiet: bool = False,
                 with_kubo: bool = False):
        self.dir = testbed_dir or Config.TESTBED_DIR
        self.with_node = with_node
        self.allow_ablation = allow_ablation
        self.extra_env = env or {}
        self.quiet = quiet
        self.with_kubo = with_kubo
        self.kubo_proc = None
        self.kubo_status = "off"
        self.procs = []
        self.public = None
        self.admin_token = ""

    def _spawn(self, name: str, args: list):
        log_dir = os.path.join(self.dir, "logs")
        os.makedirs(log_dir, exist_ok=True)
        log = open(os.path.join(log_dir, f"{name}.log"), "w", encoding="utf-8")
        env = dict(os.environ)
        env.update(self.extra_env)
        env["TESTBED_ADMIN_TOKEN"] = self.admin_token
        env["TESTBED_DIR"] = self.dir
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen([sys.executable] + args, stdout=log, stderr=subprocess.STDOUT,
                                env=env, cwd=os.getcwd())
        self.procs.append((name, proc, log))

    def start(self, timeout: float = 60.0):
        self.public = tb_setup.build(self.dir, quiet=True)
        self.admin_token = tb_setup.read_secret(self.dir, "admin_token.txt")
        waits = []
        self._start_kubo()

        for s in self.public["storage"]:
            port = urlparse(s["url"]).port
            net = s.get("net", {})
            self._spawn(f"storage_{s['id']}", [
                "-m", "storage.emulated_endpoint", "--id", s["id"], "--port", str(port),
                "--data", os.path.join(self.dir, "shards", s["id"]),
                "--rtt-ms", str(net.get("rtt_ms", 40)),
                "--bw-mbps", str(net.get("bw_mbps", 1.5)),
                "--jitter-ms", str(net.get("jitter_ms", 0)),
            ])
            waits.append((s["id"], f"{s['url']}/health"))

        for a in self.public["authorities"]:
            port = urlparse(a["url"]).port
            args = ["-m", "authority.server", "--id", a["id"], "--port", str(port),
                    "--testbed", self.dir, "--delay-ms", str(a.get("delay_ms", 0))]
            if self.allow_ablation:
                args.append("--allow-ablation")
            self._spawn(f"authority_{a['id']}", args)
            waits.append((a["id"], f"{a['url']}/health"))

        issuer_url = self.public["issuer"]["url"]
        self._spawn("issuer", ["-m", "issuer.server", "--port", str(urlparse(issuer_url).port),
                               "--testbed", self.dir])
        waits.append(("issuer", f"{issuer_url}/info"))

        if self.with_node:
            node_url = self.public["node"]["url"]
            self._spawn("node", ["app.py", "--port", str(urlparse(node_url).port)])
            waits.append(("node", f"{node_url}/api/health"))

        self._wait(waits, timeout)
        return self

    def _start_kubo(self):
        if not self.with_kubo or not local_kubo_enabled():
            return
        log_dir = os.path.join(self.dir, "logs")
        os.makedirs(log_dir, exist_ok=True)
        try:
            self.kubo_proc = kubo.start(os.path.join(log_dir, "kubo.log"))
            self.kubo_status = "started" if self.kubo_proc else "already running"
        except kubo.KuboError as exc:
            # Kubo is one optional endpoint; the testbed works without it.
            self.kubo_status = f"failed: {exc}"

    def _wait(self, waits, timeout):
        deadline = time.time() + timeout
        pending = dict(waits)
        while pending and time.time() < deadline:
            for name, url in list(pending.items()):
                try:
                    if requests.get(url, timeout=2).status_code == 200:
                        del pending[name]
                except requests.RequestException:
                    pass
            for name, proc, _ in self.procs:
                if proc.poll() is not None:
                    self.stop()
                    raise RuntimeError(
                        f"{name} exited during start-up — see "
                        f"{os.path.join(self.dir, 'logs', name + '.log')}")
            if pending:
                time.sleep(0.3)
        if pending:
            self.stop()
            raise RuntimeError(f"testbed did not come up: {sorted(pending)} "
                               f"(are the ports already in use?)")
        if not self.quiet:
            print(f"[TESTBED] {len(self.procs)} processes running")

    def stop(self):
        for _name, proc, _log in self.procs:
            if proc.poll() is None:
                proc.terminate()
        for _name, proc, log in self.procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            log.close()
        self.procs = []
        kubo.stop(self.kubo_proc)
        self.kubo_proc = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


def main():
    ap = argparse.ArgumentParser(description="Start the testbed")
    ap.add_argument("--dir", default=Config.TESTBED_DIR)
    ap.add_argument("--no-node", action="store_true")
    ap.add_argument("--no-kubo", action="store_true", help="do not start the local Kubo node")
    ap.add_argument("--allow-ablation", action="store_true",
                    help="authorities accept the insecure Part B ablation modes")
    args = ap.parse_args()

    tb = Testbed(args.dir, with_node=not args.no_node, allow_ablation=args.allow_ablation,
                 with_kubo=not args.no_kubo)
    try:
        tb.start()
    except RuntimeError as exc:
        print(f"[TESTBED] {exc}")
        sys.exit(1)

    pub = tb.public
    print(f"[TESTBED] Storage endpoints : {', '.join(s['id'] for s in pub['storage'])} (emulated)")
    if tb.kubo_status != "off":
        print(f"[TESTBED] Local Kubo (IPFS) : {kubo.api_url()} ({tb.kubo_status})")
    print(f"[TESTBED] Authorities       : {', '.join(a['id'] for a in pub['authorities'])}")
    print(f"[TESTBED] Issuer            : {pub['issuer']['url']} ({pub['issuer']['scheme']})")
    if not args.no_node:
        print(f"[TESTBED] Node dashboard    : {pub['node']['url']}")
    print("[TESTBED] Client UI         : python client_app.py   (a separate program)")
    print("[TESTBED] Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
            for name, proc, _ in tb.procs:
                if proc.poll() is not None:
                    print(f"[TESTBED] {name} stopped unexpectedly — see {args.dir}/logs/{name}.log")
                    raise KeyboardInterrupt
    except KeyboardInterrupt:
        print("\n[TESTBED] Stopping...")
    finally:
        tb.stop()


if __name__ == "__main__":
    main()
