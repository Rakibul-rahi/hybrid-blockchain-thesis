# ============================================================
# evaluation/part_f.py — where does the time and space go?
#
#   python -m evaluation.part_f              full run
#   python -m evaluation.part_f --quick
#   python -m evaluation.part_f --micro-only     no testbed, CPU costs only
#
# 1. Micro-benchmarks (local CPU only, no network):
#      AES-256-GCM encrypt / decrypt
#      Reed-Solomon encode, systematic decode, decode with a lost data shard
#      CID computation for all n shards
#      TDH2 encrypt, ciphertext check, partial decryption + DLEQ proof,
#      share check, combine — for each authority profile (t, m)
# 2. End-to-end stage breakdown (emulated testbed): median time of
#      every upload stage and every retrieval stage, plus the space
#      cost (stored bytes / plain bytes, record size).
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import argparse
import os
import statistics
import time

from client.pipeline import ClientError
from core.util import summarize
from lajts import selector
from security import encryption, tdh2
from storage import reed_solomon as rs
from storage.cid import compute_cid
from testbed.setup import PROFILES

SIZES = [41_100, 1_000_000, 6_700_000]
QUICK_SIZES = [41_100, 600_000]
RS_CONFIGS = [(2, 3), (3, 5), (4, 8)]
UPLOAD_STAGES = ["encrypt_ms", "decision_ms", "split_lock_ms", "upload_ms", "record_ms",
                 "admit_ms", "total_ms"]
READ_STAGES = ["t_record_ms", "t_shards_ms", "t_auth_ms", "t_branches_ms", "t_decode_ms",
               "t_aes_ms", "total_ms"]


def timed(fn, repeats: int) -> float:
    """Median wall time of fn() in milliseconds."""
    out = []
    for _ in range(repeats):
        t = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t) * 1000)
    return round(statistics.median(out), 3)


def micro(sizes, repeats, rows):
    for nbytes in sizes:
        data = os.urandom(nbytes)
        key, nonce = encryption.new_key(), encryption.new_nonce()
        ct = encryption.encrypt(key, nonce, data)
        for op, fn in (("AES-GCM encrypt", lambda: encryption.encrypt(key, nonce, data)),
                       ("AES-GCM decrypt", lambda: encryption.decrypt(key, nonce, ct))):
            ms = timed(fn, repeats)
            rows.append({"part": "micro", "component": "AES", "operation": op, "bytes": nbytes,
                         "config": "", "median_ms": ms,
                         "MBps": round(nbytes / 1e6 / (ms / 1000), 1) if ms else ""})
        for k, n in RS_CONFIGS:
            shards = rs.encode(ct, k, n)
            all_sh = dict(enumerate(shards))
            lost = {i: s for i, s in all_sh.items() if i != 0}       # data shard 0 missing
            ops = [("RS encode", lambda: rs.encode(ct, k, n)),
                   ("RS decode, systematic", lambda: rs.decode(all_sh, k, n, len(ct))),
                   ("RS decode, 1 data shard lost", lambda: rs.decode(lost, k, n, len(ct))),
                   ("CID of all n shards", lambda: [compute_cid(s) for s in shards])]
            for op, fn in ops:
                ms = timed(fn, repeats)
                rows.append({"part": "micro", "component": "Reed-Solomon / CID", "operation": op,
                             "bytes": nbytes, "config": f"({k},{n})", "median_ms": ms,
                             "MBps": round(nbytes / 1e6 / (ms / 1000), 1) if ms else ""})
        print(f"   micro: {nbytes} bytes done")

    label = os.urandom(32)
    msg = os.urandom(32)
    for name, t, m in PROFILES:
        pk, shares = tdh2.deal(t, m)
        ct = tdh2.encrypt(pk, msg, label)
        parts = {i: tdh2.share_decrypt(pk, ct, label, i, shares[i]) for i in range(1, t + 1)}
        ops = [("TDH2 encrypt (lock K)", lambda: tdh2.encrypt(pk, msg, label)),
               ("TDH2 ciphertext / label check", lambda: tdh2.verify_ciphertext(pk, ct, label)),
               ("partial decryption + DLEQ proof (one authority)",
                lambda: tdh2.share_decrypt(pk, ct, label, 1, shares[1])),
               ("DLEQ share check (one share)", lambda: tdh2.verify_share(pk, ct, 1, parts[1])),
               (f"combine {t} shares", lambda: tdh2.combine(pk, ct, label, parts))]
        for op, fn in ops:
            rows.append({"part": "micro", "component": "TDH2 threshold", "operation": op,
                         "bytes": 32, "config": f"({t},{m})",
                         "median_ms": timed(fn, max(3, repeats // 2)), "MBps": ""})
        print(f"   micro: TDH2 {name} done")


def end_to_end(sizes, uploads, runs, rows):
    tb = common.start_testbed()
    try:
        owner, reader, policy_id = common.make_parties()
        owner.refresh_telemetry(rounds=3)
        reader.refresh_telemetry(rounds=3)
        for nbytes in sizes:
            storage, authorities, profiles = owner.snapshot()
            d = selector.select("S5", storage, authorities, profiles, nbytes, owner.limits)
            data = os.urandom(nbytes)
            ups = [owner.upload(data, "overhead.bin", policy_id, d.to_json())
                   for _ in range(uploads)]
            common.wait_anchored(reader, [ups[-1]["file_id"]])
            reads = []
            for _ in range(runs):
                try:
                    reads.append(reader.retrieve(ups[-1]["file_id"])[2])
                except ClientError:
                    pass
            up = ups[-1]
            row = {"part": "end_to_end", "bytes": nbytes, "config": d.key(),
                   "stored_bytes": up["stored_bytes"], "cipher_bytes": up["cipher_bytes"],
                   "record_bytes": up["record_bytes"],
                   "storage_overhead": round(up["stored_bytes"] / nbytes, 3),
                   "reads": len(reads)}
            for s in UPLOAD_STAGES:
                row["up_" + s] = summarize([u["timings"][s] for u in ups])["p50"]
            for s in READ_STAGES:
                row["rd_" + s] = summarize([r["timings"][s] for r in reads])["p50"]
            rows.append(row)
            print(f"   end-to-end {nbytes} B {d.key()}: upload {row['up_total_ms']} ms, "
                  f"read {row['rd_total_ms']} ms")
    finally:
        tb.stop()


def main():
    ap = argparse.ArgumentParser(description="Part F: overhead breakdown")
    ap.add_argument("--repeats", type=int, default=10, help="repeats per micro-benchmark")
    ap.add_argument("--uploads", type=int, default=5)
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--micro-only", action="store_true")
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    sizes = SIZES
    if args.quick:
        args.repeats, args.uploads, args.runs = 3, 2, 5
        sizes = QUICK_SIZES

    started = time.time()
    rows = []
    print("-- micro-benchmarks")
    micro(sizes, args.repeats, rows)
    if not args.micro_only:
        print("-- end-to-end stage breakdown")
        end_to_end(sizes, args.uploads, args.runs, rows)

    micro_rows = [r for r in rows if r["part"] == "micro"]
    e2e_rows = [r for r in rows if r["part"] == "end_to_end"]
    path = common.write_csv("part_f_micro.csv", micro_rows)
    if e2e_rows:
        common.write_csv("part_f_stages.csv", e2e_rows)
    common.write_json("part_f_overhead.json",
                      {"emulated_network": True, "repeats": args.repeats, "runs": args.runs,
                       "sizes": sizes, "tdh2_group": "NIST P-256, pure Python",
                       "seconds": round(time.time() - started, 1)}, rows)
    print()
    print(common.table(micro_rows, ["component", "operation", "bytes", "config", "median_ms",
                                    "MBps"]))
    print(f"\nResults: {path}" + ("  and part_f_stages.csv" if e2e_rows else ""))


if __name__ == "__main__":
    main()
