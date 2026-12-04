# ============================================================
# client_cli.py — the client program, command line
#
# A separate program from the node. Keys and plain files stay on
# this device.
#
#   python client_cli.py credential --attr role=member --attr project=X
#   python client_cli.py policy --require role=member --require project=X
#   python client_cli.py telemetry
#   python client_cli.py upload report.pdf --policy <policyID>
#   python client_cli.py get <fileID> -o report.pdf
#   python client_cli.py list
#
# --profile picks which local identity to use (default "default"),
# so you can play owner and reader on one machine:
#   python client_cli.py --profile bob credential --attr role=member --attr project=X
#   python client_cli.py --profile bob get <fileID>
# ============================================================

import argparse
import json
import os
import sys

from config import Config
from client.pipeline import Client, ClientError, PipelineOptions
from core.directory import DirectoryError


def _pairs(items) -> dict:
    out = {}
    for item in items or []:
        if "=" not in item:
            raise ClientError(f"expected name=value, got '{item}'")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _default_enrol_code() -> str:
    path = os.path.join(Config.TESTBED_DIR, "secrets", "enrol_code.txt")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    return ""


def _ms(value) -> str:
    return f"{value:8.1f} ms"


def cmd_whoami(client, args):
    print(f"Profile      : {client.home}")
    print(f"Owner key    : {client.owner_pk}")
    print(f"Credentials  : {len(client.credentials())}")
    print(f"Policies     : {len(client.policies())}")
    print(f"Files        : {len(client.catalog())}")


def cmd_credential(client, args):
    attrs = _pairs(args.attr)
    if not attrs:
        raise ClientError("give at least one --attr name=value")
    cred = client.request_credential(attrs, args.enrol_code or _default_enrol_code())
    print(f"Credential issued ({cred['scheme']}): {attrs}")


def cmd_policy(client, args):
    pid = client.create_policy(_pairs(args.require), args.description or "")
    print(f"Policy ID: {pid}")
    print(json.dumps(client.policies()[pid], indent=1))


def cmd_policies(client, args):
    for pid, policy in client.policies().items():
        print(f"{pid}  require={policy['require']}  scheme={policy['scheme']}")


def cmd_telemetry(client, args):
    data = client.refresh_telemetry(rounds=args.rounds)
    storage, authorities, _ = client.snapshot()
    print("Storage endpoints")
    for s in sorted(storage, key=lambda s: s.id):
        print(f"  {s.id:<10} {'up  ' if s.up else 'DOWN'} p={s.p:.3f} "
              f"RTT={s.rtt_s * 1000:6.1f} ms  BW={s.bw_bps / 1e6:5.2f} MB/s"
              f"{'  (emulated)' if s.emulated else ''}")
    print("Authorities")
    for a in authorities:
        print(f"  {a.id:<10} {'up  ' if a.up else 'DOWN'} p={a.p:.3f} time={a.time_s * 1000:6.1f} ms")
    _print_decisions(data)


def _print_decisions(data):
    print("LAJTS decision per size class")
    for name, d in data.get("classes", {}).items():
        print(f"  {name:<7} {d['config']:<16} predicted {d['predicted_s'] * 1000:7.1f} ms  "
              f"A_joint={d['a_joint']:.5f}  R_c={d['r_c']:.4f}  overhead={d['overhead']:.2f}"
              f"{'' if d['feasible'] else '  (best effort: no configuration meets every limit)'}")
        print(f"          endpoints: {', '.join(d['endpoints'])}")


def cmd_decision(client, args):
    if client.decisions.empty():
        client.refresh_telemetry(rounds=2)
    _print_decisions(client.decisions.data)


def cmd_upload(client, args):
    policies = client.policies()
    pid = args.policy
    if not pid:
        if len(policies) != 1:
            raise ClientError("pass --policy <policyID> (see: client_cli.py policies)")
        pid = next(iter(policies))
    with open(args.file, "rb") as fh:
        data = fh.read()
    result = client.upload(data, os.path.basename(args.file), pid)
    t = result["timings"]
    print(f"File ID      : {result['file_id']}")
    print(f"Config       : ({result['k']},{result['n']}) + ({result['t']},{result['m']})")
    print(f"Endpoints    : {', '.join(result['endpoints'])}")
    print(f"Record       : {result['record_bytes']} bytes, hash {result['record_hash'][:24]}...")
    print(f"Stored       : {result['stored_bytes']} bytes for a {result['plain_bytes']}-byte file "
          f"(x{result['stored_bytes'] / max(result['cipher_bytes'], 1):.2f})")
    print(f"  encrypt      {_ms(t['encrypt_ms'])}")
    print(f"  split + lock {_ms(t['split_lock_ms'])}")
    print(f"  shard upload {_ms(t['upload_ms'])}")
    print(f"  admit        {_ms(t['admit_ms'])}")
    print(f"Upload to receipt: {_ms(t['total_ms'])}")


def cmd_get(client, args):
    name, data, stats = client.retrieve(args.file_id)
    out = args.output or name or f"{args.file_id}.bin"
    with open(out, "wb") as fh:
        fh.write(data)
    t = stats["timings"]
    s, a = stats["storage"], stats["authority"]
    print(f"Saved        : {out} ({len(data)} bytes)")
    print(f"Record       : from {stats['record_source']}, "
          f"{'anchored (Merkle proof verified)' if stats['anchored'] else 'not yet anchored (receipt verified)'}")
    print(f"Shards       : used {s['shards_used']} "
          f"({'joined' if s['systematic'] else 'Reed-Solomon decoded'}), "
          f"{s['requested']} requested, {s['hedges']} hedge(s)")
    if s["failures"]:
        print(f"  discarded  : {'; '.join(s['failures'])}")
    print(f"Authorities  : replies used {a['replies_used']} of {a['asked']} asked")
    if a["rejected"]:
        print(f"  discarded  : {'; '.join(a['rejected'])}")
    print(f"  T_record   {_ms(t['t_record_ms'])}")
    print(f"  T_shards   {_ms(t['t_shards_ms'])}   }} in parallel:")
    print(f"  T_auth     {_ms(t['t_auth_ms'])}   }} {_ms(t["t_branches_ms"])}")
    print(f"  T_decode   {_ms(t['t_decode_ms'])}")
    print(f"  T_AES      {_ms(t['t_aes_ms'])}")
    print(f"Read latency : {_ms(t['total_ms'])}  ({stats['rounds']} dependent network round(s))")


def cmd_list(client, args):
    catalog = client.catalog()
    if not catalog:
        print("No files uploaded from this profile yet.")
    for fid, e in catalog.items():
        print(f"{fid}  {e['name']:<28} {e['plain_bytes']:>9} B  "
              f"({e['k']},{e['n']})+({e['t']},{e['m']})")


def cmd_headers(client, args):
    print(f"Holding {client.sync_headers()} block header(s)")


def main():
    ap = argparse.ArgumentParser(description="Client program (keys and plain files stay here)")
    ap.add_argument("--profile", default="default", help="local identity to use")
    ap.add_argument("--mode", choices=["light", "full"], default="light",
                    help="light: ask a node for records; full: read the node's local index")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("whoami").set_defaults(fn=cmd_whoami)
    p = sub.add_parser("credential", help="ask the issuer for a credential")
    p.add_argument("--attr", action="append")
    p.add_argument("--enrol-code", default="")
    p.set_defaults(fn=cmd_credential)
    p = sub.add_parser("policy", help="create an access policy")
    p.add_argument("--require", action="append", required=True)
    p.add_argument("--description", default="")
    p.set_defaults(fn=cmd_policy)
    sub.add_parser("policies").set_defaults(fn=cmd_policies)
    p = sub.add_parser("telemetry", help="probe endpoints and recompute LAJTS")
    p.add_argument("--rounds", type=int, default=2)
    p.set_defaults(fn=cmd_telemetry)
    sub.add_parser("decision").set_defaults(fn=cmd_decision)
    p = sub.add_parser("upload")
    p.add_argument("file")
    p.add_argument("--policy", default="")
    p.set_defaults(fn=cmd_upload)
    p = sub.add_parser("get")
    p.add_argument("file_id")
    p.add_argument("-o", "--output", default="")
    p.set_defaults(fn=cmd_get)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("headers").set_defaults(fn=cmd_headers)

    args = ap.parse_args()
    try:
        client = Client(os.path.join(Config.CLIENT_DATA_DIR, args.profile),
                        options=PipelineOptions(mode=args.mode))
        args.fn(client, args)
    except (ClientError, DirectoryError, OSError) as exc:
        print(f"Error: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
