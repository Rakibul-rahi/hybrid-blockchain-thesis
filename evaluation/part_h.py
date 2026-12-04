# ============================================================
# evaluation/part_h.py — what does anchoring on the chain cost?
#
#   python -m evaluation.part_h              full run
#   python -m evaluation.part_h --quick
#   python -m evaluation.part_h --micro-only
#
# 1. Merkle micro-benchmark (CPU only): for batch sizes 1 .. 1024,
#    time to build the root, size of one inclusion proof (hashes and
#    bytes) and time to verify it. Proof size should grow as log2(B).
# 2. Anchoring on the emulated testbed: bursts of B records are
#    admitted by several uploaders at once. Per record we report the
#    delay from admission to anchoring (block timestamp - admission
#    time, both on the node's clock), and per block its record count,
#    trigger (size or time), header and batch size. This shows the
#    dual trigger at work: small bursts wait for BATCH_MAX_WAIT_S,
#    bursts of BATCH_MAX_RECORDS or more close a batch at once.
#
# Anchoring runs off the user's critical path: a reader can use the
# node's signed receipt before the record is anchored.
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import argparse
import json
import math
import os
import statistics
import threading
import time

import requests

from blockchain import merkle
from client.pipeline import Client, ClientError
from config import Config
from core.util import summarize

BATCH_SIZES = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024]
BURSTS = [1, 10, 50, 120]
QUICK_BURSTS = [1, 10, 60]


def micro(repeats, rows):
    for b in BATCH_SIZES:
        hashes = [os.urandom(32).hex() for _ in range(b)]
        t_root = []
        for _ in range(repeats):
            t = time.perf_counter()
            root = merkle.merkle_root(hashes)
            t_root.append((time.perf_counter() - t) * 1000)
        idx = b // 2
        proof = merkle.merkle_proof(hashes, idx)
        t_ver = []
        for _ in range(repeats):
            t = time.perf_counter()
            ok = merkle.verify_proof(hashes[idx], proof, root)
            t_ver.append((time.perf_counter() - t) * 1000)
        rows.append({"part": "merkle", "batch_records": b,
                     "root_ms": round(statistics.median(t_root), 4),
                     "proof_hashes": len(proof), "log2_B": math.ceil(math.log2(b)) if b > 1 else 0,
                     "proof_bytes": len(json.dumps(proof, separators=(",", ":"))),
                     "verify_ms": round(statistics.median(t_ver), 4), "verifies": ok})


def burst(uploaders, policy_id, count, nbytes):
    """Upload `count` small files spread over the uploader clients at once."""
    ids, errors, lock = [], [], threading.Lock()
    share = [count // len(uploaders) + (1 if i < count % len(uploaders) else 0)
             for i in range(len(uploaders))]

    def work(c, n):
        for _ in range(n):
            try:
                up = c.upload(os.urandom(nbytes), "anchor.bin", policy_id)
                with lock:
                    ids.append(up["file_id"])
            except ClientError as exc:
                with lock:
                    errors.append(str(exc))

    threads = [threading.Thread(target=work, args=(c, n)) for c, n in zip(uploaders, share) if n]
    t0 = time.perf_counter()
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    return ids, errors, time.perf_counter() - t0


def anchoring(bursts, uploader_count, nbytes, rows):
    tb = common.start_testbed()
    try:
        owner, reader, policy_id = common.make_parties()
        owner.refresh_telemetry(rounds=2)
        policy = owner.policies()[policy_id]
        uploaders = []
        for i in range(uploader_count):
            c = Client(os.path.join(Config.CLIENT_DATA_DIR, f"uploader{i}"))
            c._save("policies.json", {policy_id: policy})
            c.refresh_telemetry(rounds=1)
            uploaders.append(c)
        node = owner.node_url
        for count in bursts:
            height_before = requests.get(f"{node}/api/headers", timeout=10).json()["height"]
            ids, errors, upload_s = burst(uploaders, policy_id, count, nbytes)
            common.wait_anchored(reader, ids, timeout=120)
            delays, blocks = [], {}
            for fid in ids:
                e = requests.get(f"{node}/api/records/{fid}", timeout=10).json()
                hdr = e["header"]
                delays.append(hdr["Timestamp"] / 1000 - e["admitted_at"])
                blocks[hdr["Index"]] = hdr
            s = summarize(delays)
            rows.append({"part": "anchoring", "burst_records": count, "uploaders": uploader_count,
                         "upload_errors": len(errors), "burst_upload_s": round(upload_s, 2),
                         "blocks": len(blocks), "records_per_block": " ".join(
                             str(blocks[i]["Record Count"]) for i in sorted(blocks)),
                         "anchor_delay_p50_s": round(s["p50"], 2),
                         "anchor_delay_max_s": round(s["max"], 2),
                         "batch_max_records": Config.BATCH_MAX_RECORDS,
                         "batch_max_wait_s": Config.BATCH_MAX_WAIT_S,
                         "height_before": height_before})
            for i in sorted(blocks):
                batch = requests.get(f"{node}/api/batches/{i}", timeout=10)
                hdr = blocks[i]
                rows.append({"part": "block", "burst_records": count, "block_index": i,
                             "block_records": hdr["Record Count"],
                             "trigger": "size" if hdr["Record Count"] >= Config.BATCH_MAX_RECORDS
                             else "time",
                             "header_bytes": len(json.dumps(hdr, separators=(",", ":"))),
                             "batch_bytes": len(batch.content),
                             "batch_bytes_per_record": round(len(batch.content)
                                                             / hdr["Record Count"])})
            print(f"   burst {count:>4}: {len(blocks)} block(s) "
                  f"[{rows[-len(blocks) - 1]['records_per_block']}]  "
                  f"admission->anchor p50 {s['p50']:.2f} s, max {s['max']:.2f} s")
    finally:
        tb.stop()


def main():
    ap = argparse.ArgumentParser(description="Part H: blockchain anchoring cost")
    ap.add_argument("--repeats", type=int, default=50)
    ap.add_argument("--uploaders", type=int, default=8)
    ap.add_argument("--bytes", type=int, default=2_000, help="file size for anchoring bursts")
    ap.add_argument("--micro-only", action="store_true")
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    bursts = QUICK_BURSTS if args.quick else BURSTS
    if args.quick:
        args.repeats, args.uploaders = 10, 6

    started = time.time()
    rows = []
    print("-- Merkle micro-benchmark")
    micro(args.repeats, rows)
    print(common.table(rows, ["batch_records", "root_ms", "proof_hashes", "proof_bytes",
                              "verify_ms"]))
    if not args.micro_only:
        print(f"-- anchoring bursts (BATCH_MAX_RECORDS={Config.BATCH_MAX_RECORDS}, "
              f"BATCH_MAX_WAIT_S={Config.BATCH_MAX_WAIT_S})")
        anchoring(bursts, args.uploaders, args.bytes, rows)

    common.write_csv("part_h_merkle.csv", [r for r in rows if r["part"] == "merkle"])
    common.write_csv("part_h_anchoring.csv", [r for r in rows if r["part"] == "anchoring"])
    common.write_csv("part_h_blocks.csv", [r for r in rows if r["part"] == "block"])
    common.write_json("part_h_blockchain.json",
                      {"emulated": True, "repeats": args.repeats, "uploaders": args.uploaders,
                       "bursts": bursts, "batch_max_records": Config.BATCH_MAX_RECORDS,
                       "batch_max_wait_s": Config.BATCH_MAX_WAIT_S,
                       "seconds": round(time.time() - started, 1)}, rows)
    print(f"\nResults: {common.RESULTS_DIR}/part_h_*.csv")


if __name__ == "__main__":
    main()
