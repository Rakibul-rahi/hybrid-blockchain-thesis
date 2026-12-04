# ============================================================
# evaluation/part_e.py — how does the system scale?
#
#   python -m evaluation.part_e              full run
#   python -m evaluation.part_e --quick
#
# 1. File-size sweep: 41.1 KB .. 6.7 MB. LAJTS (S5) picks (k,n)+(t,m)
#    for each size; we report the choice, storage overhead, upload
#    time, read latency p50/p95 and effective read throughput.
# 2. Concurrency sweep: 1, 2, 4, 8 readers read the same file at the
#    same time (each on its own client object and connection pool);
#    we report per-read latency and aggregate throughput.
#
# All endpoints here are emulated and run on one machine, so the
# concurrency numbers include contention for this machine's CPU.
# ============================================================

from evaluation import common  # must be first: selects the isolated deployment

import argparse
import os
import threading
import time

from client.pipeline import Client, ClientError
from core.util import summarize
from lajts import selector

SIZES = [41_100, 100_000, 250_000, 500_000, 1_000_000, 2_500_000, 6_700_000]
QUICK_SIZES = [41_100, 250_000, 1_000_000]
READERS = [1, 2, 4, 8]


def size_sweep(owner, reader, policy_id, sizes, uploads_per, runs, rows):
    for nbytes in sizes:
        storage, authorities, profiles = owner.snapshot()
        d = selector.select("S5", storage, authorities, profiles, nbytes, owner.limits)
        data = os.urandom(nbytes)
        up_ms, fid, up = [], None, None
        for _ in range(uploads_per):
            up = owner.upload(data, "scale.bin", policy_id, d.to_json())
            up_ms.append(up["timings"]["total_ms"])
            fid = up["file_id"]
        common.wait_anchored(reader, [fid])
        lat, fails = [], 0
        for _ in range(runs):
            try:
                _n, _d, st = reader.retrieve(fid)
                lat.append(st["timings"]["total_ms"])
            except ClientError:
                fails += 1
        s, u = summarize(lat), summarize(up_ms)
        row = {"experiment": "size", "bytes": nbytes, "config": d.key(),
               "overhead": round(d.overhead, 3), "stored_bytes": up["stored_bytes"],
               "record_bytes": up["record_bytes"], "predicted_ms": round(d.predicted_s * 1000, 2),
               "upload_p50_ms": u["p50"], "read_p50_ms": s["p50"], "read_p95_ms": s["p95"],
               "read_p99_ms": s["p99"], "failed_reads": fails,
               "read_throughput_MBps": round(nbytes / 1e6 / (s["p50"] / 1000), 3)
               if s["p50"] else 0,
               "upload_throughput_MBps": round(nbytes / 1e6 / (u["p50"] / 1000), 3)
               if u["p50"] else 0}
        rows.append(row)
        print(f"   {nbytes:>9} B  {d.key():<14} upload p50 {u['p50']:>8.1f} ms  "
              f"read p50 {s['p50']:>8.1f} ms  ({row['read_throughput_MBps']} MB/s)")


def concurrency_sweep(owner, reader, policy_id, nbytes, readers_list, per_reader, rows):
    storage, authorities, profiles = owner.snapshot()
    d = selector.select("S5", storage, authorities, profiles, nbytes, owner.limits)
    up = owner.upload(os.urandom(nbytes), "concurrent.bin", policy_id, d.to_json())
    common.wait_anchored(reader, [up["file_id"]])
    for count in readers_list:
        clients = [Client(reader.home) for _ in range(count)]
        lat, fails, lock = [], [0], threading.Lock()

        def work(c):
            for _ in range(per_reader):
                try:
                    _n, _d, st = c.retrieve(up["file_id"])
                    with lock:
                        lat.append(st["timings"]["total_ms"])
                except ClientError:
                    with lock:
                        fails[0] += 1

        threads = [threading.Thread(target=work, args=(c,)) for c in clients]
        t0 = time.perf_counter()
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        wall = time.perf_counter() - t0
        s = summarize(lat)
        row = {"experiment": "concurrency", "bytes": nbytes, "config": d.key(),
               "readers": count, "reads": len(lat), "failed_reads": fails[0],
               "wall_s": round(wall, 3), "read_p50_ms": s["p50"], "read_p95_ms": s["p95"],
               "read_p99_ms": s["p99"],
               "reads_per_s": round(len(lat) / wall, 3) if wall else 0,
               "aggregate_MBps": round(len(lat) * nbytes / 1e6 / wall, 3) if wall else 0}
        rows.append(row)
        print(f"   {count} reader(s)  p50 {s['p50']:>8.1f} ms  p95 {s['p95']:>8.1f} ms  "
              f"{row['reads_per_s']} reads/s  {row['aggregate_MBps']} MB/s")


def main():
    ap = argparse.ArgumentParser(description="Part E: scalability")
    ap.add_argument("--runs", type=int, default=20, help="reads per file size")
    ap.add_argument("--uploads", type=int, default=3, help="uploads per file size")
    ap.add_argument("--per-reader", type=int, default=10, help="reads per concurrent reader")
    ap.add_argument("--concurrent-bytes", type=int, default=1_000_000)
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args()
    sizes = SIZES
    if args.quick:
        args.runs, args.uploads, args.per_reader = 5, 2, 3
        args.concurrent_bytes = 250_000
        sizes = QUICK_SIZES

    started = time.time()
    rows = []
    tb = common.start_testbed()
    try:
        owner, reader, policy_id = common.make_parties()
        owner.refresh_telemetry(rounds=3)
        reader.refresh_telemetry(rounds=3)
        print("-- file-size sweep")
        size_sweep(owner, reader, policy_id, sizes, args.uploads, args.runs, rows)
        print("-- concurrency sweep")
        concurrency_sweep(owner, reader, policy_id, args.concurrent_bytes, READERS,
                          args.per_reader, rows)
    finally:
        tb.stop()

    path = common.write_csv("part_e_scalability.csv", rows)
    common.write_json("part_e_scalability.json",
                      {"emulated": True, "runs": args.runs, "uploads": args.uploads,
                       "per_reader": args.per_reader, "sizes": sizes,
                       "client_location": "same host as all endpoints",
                       "seconds": round(time.time() - started, 1)}, rows)
    print(f"\nAll endpoints emulated. Results: {path}")


if __name__ == "__main__":
    main()
