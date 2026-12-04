# Low-Latency Adaptive Off-Chain Storage — Revision 3 prototype

Implementation of *Final Thesis Pipeline: Low-Latency Adaptive Off-Chain Storage (Revision 3)*.

A file is stored so that no single company or person can lose it, read it or fake it, and an
allowed reader gets it back quickly. **LAJTS** jointly picks the storage threshold (k, n) and
the decryption threshold (t, m), and which endpoints to use.

## The trust rule

The key **K** and the plain file exist **only on the user's device**. That is why there are two
programs:

| Program | What it is | Sees |
|---|---|---|
| `client_cli.py`, `client_app.py` | the **client** (owner's or reader's device) | everything about its own file |
| `app.py` | the **node** | public records and ciphertext only |
| `storage/emulated_endpoint.py`, Filebase, Kubo | storage providers | one ciphertext shard |
| `authority/server.py` (x7) | authorities | the record, the proof, their own key share |
| `issuer/server.py` | credential issuer | who it issued to |

## Quick start

```bash
pip install -r requirements.txt
python -m testbed.setup
python -m testbed.launch
```

`testbed.launch` starts 8 emulated storage endpoints, 7 authorities, the issuer, the node and,
when the `ipfs` program is installed, a local Kubo node
(dashboard at http://127.0.0.1:5000). In a second terminal start the client:

```bash
python client_app.py
```

Open http://127.0.0.1:5050, then: **Access** tab → request a credential and create a policy →
**Upload** tab → upload a file → **Read** tab → read it back.

To act as a second person with a different identity:

```bash
python client_app.py --profile bob --port 5051
```

The same from the command line:

```bash
python client_cli.py policy --require role=member --require project=thesis
python client_cli.py credential --attr role=member --attr project=thesis
python client_cli.py upload myfile.pdf
python client_cli.py --profile bob credential --attr role=member --attr project=thesis
python client_cli.py --profile bob get <fileID>
```

## Running with Docker

Needs Docker Desktop (Compose v2.24 or later).

```bash
docker compose up --build                  # testbed + client
docker compose --profile bob up --build    # also a second client as "bob" on :5051
```

* Node dashboard: http://127.0.0.1:5000. Client UI: http://127.0.0.1:5050 (bob: :5051).
* The `testbed` container runs `python -m testbed.launch`, so every party is still its own
  process. The client containers share its network (`network_mode: service:testbed`) because
  `public.json` addresses every party at `127.0.0.1`.
* `.env` is passed in at run time and is never copied into the image.
* State lives in the named volumes `testbed_data`, `node_data` and `client_data`. A fresh
  `testbed_data` volume generates new keys on first start. `docker compose down -v` wipes it all.
* `INSTALL_KUBO=true docker compose up --build` also installs the `ipfs` program, so the
  testbed starts the local Kubo node.
* Client ports are published to the host's loopback only. The node binds to loopback too unless
  you set `NODE_PUBLISH=0.0.0.0`.
* CLI client inside the container:
  `docker compose exec client python client_cli.py upload /app/README.md`

## Where each part of the PDF lives

| Revision 3 item | Code |
|---|---|
| AES-256-GCM file encryption | `security/encryption.py` |
| TDH2 labelled threshold encryption, Shamir sharing, DLEQ proofs (Hole 1) | `security/tdh2.py`, `security/group.py` |
| One-time reader key, encrypted replies (Hole 2) | `security/reply_box.py` |
| BBS proof bound to the nonce, ECDSA fallback | `security/credentials.py` |
| The five authority checks | `authority/checks.py` |
| Systematic Reed-Solomon | `storage/reed_solomon.py` |
| CIDs computed locally | `storage/cid.py` |
| Storage endpoints and failure domains (Hole 3) | `storage/endpoints.py`, `testbed/setup.py` |
| Self-contained signed record, label, nonce, receipt | `core/record.py` |
| Durable mempool, dual-trigger batching, Merkle root, block hash | `blockchain/blockchain.py`, `blockchain/merkle.py`, `database.py` |
| Upload (9 steps) and retrieval (two parallel branches, hedging) | `client/pipeline.py` |
| LAJTS formulas, predictor, decision rule, baselines S1–S5 | `lajts/model.py`, `lajts/selector.py` |
| Telemetry | `lajts/telemetry.py` |
| Evaluation Part A / B / C (Hole 4) | `evaluation/part_a.py`, `part_b.py`, `part_c.py` |

## Evaluation

Each runner starts its own isolated, fully emulated deployment under `evaluation/run/` and
writes CSV and JSON to `evaluation/results/`. Stop the main testbed first (same ports).

```bash
python -m evaluation.part_c
python -m evaluation.part_a --quick
python -m evaluation.part_b --quick
```

Further experiments for thesis Chapter 4 (each also takes `--quick`):

| Runner | Question | Output |
|---|---|---|
| `part_d` | Does a read survive 0..n−k+1 storage / 0..m−t+1 authority failures? | `part_d_failures.csv` |
| `part_e` | Latency/throughput vs file size; 1–8 concurrent readers | `part_e_scalability.csv` |
| `part_f` | CPU cost of AES, Reed–Solomon, CID, TDH2; time per pipeline stage (`--micro-only` skips the testbed) | `part_f_micro.csv`, `part_f_stages.csv` |
| `part_g` | Predicted vs measured latency (MAPE, Spearman rank) | `part_g_predictor*.csv` |
| `part_h` | Merkle proof size/time vs batch size; admission→anchor delay | `part_h_*.csv` |
| `carbon` | Runs the parts, samples CPU use, computes kWh and CO₂ at 0.62 kg/kWh (thesis 4.5) | `part_i_carbon.csv` |

```bash
pip install matplotlib psutil
python -m evaluation.carbon --p-idle 15 --p-max 65      # runs every part; use your machine's watts
python -m evaluation.plot_results                        # PNGs in evaluation/results/figures/
```

Without `--quick`, Part A and Part B use the thesis file sizes (41.1 KB to 6.7 MB) and 30 reads
per cell. Part A covers strategies S1–S6 under five conditions; Part B is the B0–B5 ablation;
Part C runs the seven attacks, each of which must fail.

Unit tests (no processes needed) and a health check:

```bash
python -m unittest discover -s tests
python verify_setup.py
```

## Things to state in the thesis

* **Emulated endpoints.** The 8 `em*` storage endpoints and the 7 authorities are local
  processes with injected delay and bandwidth. Results from them are emulated. Filebase
  and any Kubo nodes join the pool when configured in `.env` (`REAL_PROVIDERS=off` disables them).
* **Local Kubo node.** `testbed.launch` also starts a real IPFS node (Kubo) on this machine when
  the `ipfs` program is found, as endpoint `kubo-local` (`testbed/kubo.py`). It is real IPFS
  software, but on the local machine its latency is near zero, so LAJTS ranks it first. It runs
  offline by default (`KUBO_OFFLINE=true`).
* **One Filebase bucket.** Shards and batches share one Filebase account and bucket, stored under
  their CID. The old batch bucket (`*_B`, `LEDGER_BLOCK_BUCKET`) is only read, for batches
  anchored before the change.
* **Measured upload path.** Shards go straight from the client to the providers (no node relay).
* **Light client vs full node.** `--mode light` asks the node for the record (one round);
  `--mode full` reads the node's local index on the same machine (no round).
* **Trusted setup.** `testbed/setup.py` is the dealer and briefly sees each profile key.
* **Per-endpoint availability.** The thesis formulas use one p; the code evaluates the same sums
  with each endpoint's own measured p (identical when they are equal).
* **Group.** TDH2 runs over NIST P-256 in pure Python; it is not constant-time.
* **Not implemented:** revocation / re-encryption, distributed key generation, node relay for
  shard uploads, and the sweep of injected failures from 1 to n−k endpoints.
* **Removed from the earlier prototype:** coin transfers and balances, server-side key
  generation, and the wallet PDF. They are not part of the Revision 3 pipeline.

## Housekeeping

`testbed_data/secrets/`, `client_data/` and `node_data/` hold keys and state and are git-ignored.
`python wipe_all.py` (dry run by default) clears test data.
