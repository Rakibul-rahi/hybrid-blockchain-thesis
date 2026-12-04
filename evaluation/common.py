# ============================================================
# evaluation/common.py — shared by the Part A / B / C runners
#
# IMPORT THIS MODULE FIRST. It points the whole process at an
# isolated evaluation deployment (evaluation/run/) before config.py
# is read, so an evaluation never touches your working chain,
# database or client profiles.
#
# The evaluation testbed is fully EMULATED: real providers are
# switched off so results are repeatable. Report these results as
# emulated, as the thesis requires.
# ============================================================

import csv
import json
import os
import time

RUN_DIR = os.environ.get("EVAL_RUN_DIR", os.path.join("evaluation", "run"))
RESULTS_DIR = os.path.join("evaluation", "results")

os.environ["TESTBED_DIR"] = os.path.join(RUN_DIR, "testbed")
os.environ["NODE_DATA_DIR"] = os.path.join(RUN_DIR, "node")
os.environ["CLIENT_DATA_DIR"] = os.path.join(RUN_DIR, "clients")
os.environ["NODE_DB"] = os.path.join(RUN_DIR, "node.db")
os.environ["REAL_PROVIDERS"] = "off"
os.environ["TELEMETRY_REFRESH_S"] = "0"        # the runner decides when telemetry refreshes
os.environ.setdefault("BATCH_MAX_WAIT_S", "2")
os.environ.setdefault("BATCH_MAX_RECORDS", "50")
os.environ.setdefault("FLASK_PORT", "5000")

import requests  # noqa: E402

from client.pipeline import Client, PipelineOptions  # noqa: E402
from config import Config  # noqa: E402
from testbed import setup as tb_setup  # noqa: E402
from testbed.launch import Testbed  # noqa: E402

POLICY_ATTRS = {"role": "member", "project": "thesis"}


def start_testbed(bw_scale: float = 1.0, allow_ablation: bool = False) -> Testbed:
    os.makedirs(RUN_DIR, exist_ok=True)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    public_path = os.path.join(Config.TESTBED_DIR, "public.json")
    rebuild = True
    if os.path.exists(public_path):
        with open(public_path, "r", encoding="utf-8") as fh:
            current = json.load(fh)["storage"][0]["net"]["bw_mbps"]
        rebuild = abs(current - tb_setup.EMULATED_STORAGE[0][1] * bw_scale) > 1e-6
    if rebuild and os.path.exists(public_path):
        # Only the emulated bandwidth changes; keys are kept.
        with open(public_path, "r", encoding="utf-8") as fh:
            public = json.load(fh)
        for s, (_rtt, bw) in zip(public["storage"], tb_setup.EMULATED_STORAGE):
            s["net"]["bw_mbps"] = round(bw * bw_scale, 3)
        with open(public_path, "w", encoding="utf-8") as fh:
            json.dump(public, fh, indent=1)
    else:
        tb_setup.build(Config.TESTBED_DIR, bw_scale=bw_scale, quiet=True)
    return Testbed(Config.TESTBED_DIR, with_node=True, allow_ablation=allow_ablation,
                   quiet=True).start()


def make_parties(options: PipelineOptions = None):
    """An owner and a reader on separate client profiles, plus the owner's policy."""
    code = tb_setup.read_secret(Config.TESTBED_DIR, "enrol_code.txt")
    owner = Client(os.path.join(Config.CLIENT_DATA_DIR, "owner"), options=options)
    reader = Client(os.path.join(Config.CLIENT_DATA_DIR, "reader"), options=options)
    policy_id = owner.create_policy(POLICY_ATTRS, "evaluation policy")
    for party, who in ((owner, "owner"), (reader, "reader")):
        if not party.find_credential(owner.policies()[policy_id]):
            party.request_credential({**POLICY_ATTRS, "name": who}, code)
    return owner, reader, policy_id


def set_fault(tb: Testbed, target_id: str, **fault):
    """Inject a fault into one emulated storage endpoint or authority."""
    for group in ("storage", "authorities"):
        for item in tb.public[group]:
            if item["id"] == target_id:
                r = requests.post(f"{item['url']}/admin/fault", json=fault, timeout=5,
                                  headers={"X-Admin-Token": tb.admin_token})
                r.raise_for_status()
                return r.json()
    raise KeyError(target_id)


def reset_faults(tb: Testbed):
    for group in ("storage", "authorities"):
        for item in tb.public[group]:
            requests.post(f"{item['url']}/admin/fault", json={"reset": True}, timeout=5,
                          headers={"X-Admin-Token": tb.admin_token})


def wait_anchored(client: Client, file_ids, timeout: float = 60.0):
    """Block until the node has anchored every listed record."""
    deadline = time.time() + timeout
    pending = set(file_ids)
    while pending and time.time() < deadline:
        for fid in list(pending):
            r = requests.get(f"{client.node_url}/api/records/{fid}", timeout=10).json()
            if r.get("status") == "anchored":
                pending.discard(fid)
        if pending:
            time.sleep(0.5)
    if pending:
        raise RuntimeError(f"{len(pending)} record(s) were not anchored in time")
    client.sync_headers()


def find_config(client: Client, size: int, k: int, n: int, profile: str):
    """A Decision for an exact (k, n) + profile from current telemetry, feasible or not."""
    from lajts import selector
    storage, authorities, profiles = client.snapshot()
    for c in selector.enumerate_configs(storage, authorities, profiles, size, client.limits):
        if (c.k, c.n, c.profile) == (k, n, profile):
            return c
    return None


def write_json(name: str, meta: dict, rows: list) -> str:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    path = os.path.join(RESULTS_DIR, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"meta": meta, "rows": rows}, fh, indent=1)
    return path


def write_csv(name: str, rows: list) -> str:
    os.makedirs(RESULTS_DIR, exist_ok=True)
    path = os.path.join(RESULTS_DIR, name)
    if rows:
        fields = []
        for row in rows:
            for key in row:
                if key not in fields:
                    fields.append(key)
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
    return path


def table(rows: list, columns: list) -> str:
    widths = [max(len(str(c)), *(len(str(r.get(c, ""))) for r in rows)) for c in columns]
    line = "  ".join(str(c).ljust(w) for c, w in zip(columns, widths))
    out = [line, "  ".join("-" * w for w in widths)]
    for r in rows:
        out.append("  ".join(str(r.get(c, "")).ljust(w) for c, w in zip(columns, widths)))
    return "\n".join(out)
