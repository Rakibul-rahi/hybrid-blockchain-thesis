# ============================================================
# database.py — the node's SQLite store
#
# Three jobs:
#
#   1. Dashboard accounts (users, wallets).
#   2. The DURABLE MEMPOOL. A file record is committed to disk here,
#      with synchronous=FULL, BEFORE the node sends its receipt.
#      Otherwise a crash right after the receipt would lose a record
#      the user believes is stored.
#   3. The LOCAL INDEX: fileID -> record, Merkle proof, block. It is a
#      cache. The chain stays the source of truth and the index can be
#      rebuilt from the chain and its batches.
#
# Only public data lives here: records, policies, receipts, proofs.
# No key K and no plain file ever reaches this database.
# ============================================================

import hashlib
import os
import json
import sqlite3
import time

DB_FILE = os.getenv("NODE_DB", "thesis_blockchain.db")


def get_db():
    conn = sqlite3.connect(DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def get_db_readonly(path: str = None):
    """Used by a client running in full-node mode, next to the node."""
    conn = sqlite3.connect(f"file:{path or DB_FILE}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            email      TEXT UNIQUE NOT NULL,
            password   TEXT NOT NULL,
            created_at REAL
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS wallets (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL,
            wallet_address TEXT UNIQUE NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS validator_rewards (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            validator_name TEXT NOT NULL,
            total_reward   REAL DEFAULT 0,
            blocks_mined   INTEGER DEFAULT 0
        )
    ''')

    # Durable mempool + local index, one row per file record.
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS records (
            seq          INTEGER PRIMARY KEY AUTOINCREMENT,
            file_id      TEXT UNIQUE NOT NULL,
            record_hash  TEXT UNIQUE NOT NULL,
            owner_pk     TEXT NOT NULL,
            record_json  TEXT NOT NULL,
            policy_json  TEXT,
            receipt_json TEXT NOT NULL,
            admitted_at  REAL NOT NULL,
            status       TEXT NOT NULL DEFAULT 'mempool',
            block_index  INTEGER,
            leaf_index   INTEGER,
            merkle_proof TEXT
        )
    ''')
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_records_status ON records(status)")

    conn.commit()
    conn.close()
    print("[DB] Database initialized")


# ─────────────────────────────────────────────────────────────
# Dashboard accounts
# ─────────────────────────────────────────────────────────────
def hash_password(password: str) -> str:
    return hashlib.sha256(password.encode()).hexdigest()


def generate_wallet_address(email: str) -> str:
    hash_val = hashlib.sha256((email + str(time.time())).encode()).hexdigest()
    return "0x" + hash_val[:40].upper()


def register_user(name: str, email: str, password: str) -> dict:
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO users (name, email, password, created_at) VALUES (?, ?, ?, ?)",
            (name, email, hash_password(password), time.time())
        )
        user_id = cursor.lastrowid
        wallet_address = generate_wallet_address(email)
        cursor.execute(
            "INSERT INTO wallets (user_id, wallet_address) VALUES (?, ?)",
            (user_id, wallet_address)
        )
        conn.commit()
        conn.close()
        return {"success": True, "user_id": user_id, "wallet_address": wallet_address}
    except sqlite3.IntegrityError:
        return {"success": False, "error": "Email already registered"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def login_user(email: str, password: str) -> dict:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT u.*, w.wallet_address FROM users u "
        "JOIN wallets w ON u.id = w.user_id "
        "WHERE u.email = ? AND u.password = ?",
        (email, hash_password(password))
    )
    user = cursor.fetchone()
    conn.close()
    if user:
        return {
            "success": True,
            "user": {
                "id":             user["id"],
                "name":           user["name"],
                "email":          user["email"],
                "wallet_address": user["wallet_address"]
            }
        }
    return {"success": False, "error": "Invalid email or password"}


# ─────────────────────────────────────────────────────────────
# Validator rewards (Proof of Stake is existing infrastructure)
# ─────────────────────────────────────────────────────────────
def update_validator_reward(validator_name: str, reward: float = 10.0):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM validator_rewards WHERE validator_name = ?",
                   (validator_name,))
    if cursor.fetchone():
        cursor.execute(
            "UPDATE validator_rewards SET total_reward = total_reward + ?, "
            "blocks_mined = blocks_mined + 1 WHERE validator_name = ?",
            (reward, validator_name)
        )
    else:
        cursor.execute(
            "INSERT INTO validator_rewards (validator_name, total_reward, blocks_mined) "
            "VALUES (?, ?, 1)",
            (validator_name, reward)
        )
    conn.commit()
    conn.close()


def get_validator_rewards() -> dict:
    conn = get_db()
    try:
        rows = conn.execute("SELECT * FROM validator_rewards").fetchall()
        return {row["validator_name"]: dict(row) for row in rows}
    except Exception:
        return {}
    finally:
        conn.close()


# ─────────────────────────────────────────────────────────────
# Durable mempool
# ─────────────────────────────────────────────────────────────
def admit_record(record: dict, record_hash: str, policy, receipt: dict) -> bool:
    """
    Write a checked record to disk. Returns only after the row is
    durable (synchronous=FULL), which is what lets the node hand out a
    receipt. Returns False if the fileID or record is already known.
    """
    conn = get_db()
    try:
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute(
            "INSERT INTO records (file_id, record_hash, owner_pk, record_json, policy_json, "
            "receipt_json, admitted_at, status) VALUES (?, ?, ?, ?, ?, ?, ?, 'mempool')",
            (record["file_id"], record_hash, record["owner_pk"], json.dumps(record),
             json.dumps(policy) if policy is not None else None,
             json.dumps(receipt), time.time())
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def _row_to_entry(row) -> dict:
    return {
        "file_id": row["file_id"],
        "record_hash": row["record_hash"],
        "owner_pk": row["owner_pk"],
        "record": json.loads(row["record_json"]),
        "policy": json.loads(row["policy_json"]) if row["policy_json"] else None,
        "receipt": json.loads(row["receipt_json"]),
        "admitted_at": row["admitted_at"],
        "status": row["status"],
        "block_index": row["block_index"],
        "leaf_index": row["leaf_index"],
        "merkle_proof": json.loads(row["merkle_proof"]) if row["merkle_proof"] else None,
    }


def pending_records() -> list:
    """Checked records waiting for a batch, oldest first."""
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM records WHERE status = 'mempool' ORDER BY seq ASC").fetchall()
    conn.close()
    return [_row_to_entry(r) for r in rows]


def mark_anchored(entries: list, block_index: int):
    """entries: [(file_id, leaf_index, merkle_proof)]. Index each record with its proof."""
    conn = get_db()
    conn.execute("PRAGMA synchronous = FULL")
    conn.executemany(
        "UPDATE records SET status = 'anchored', block_index = ?, leaf_index = ?, "
        "merkle_proof = ? WHERE file_id = ?",
        [(block_index, leaf, json.dumps(proof), fid) for fid, leaf, proof in entries]
    )
    conn.commit()
    conn.close()


def restore_record(record: dict, record_hash: str, block_index: int, leaf_index: int,
                   proof: list, admitted_at: float):
    """Re-insert an anchored record while rebuilding the index from the chain."""
    conn = get_db()
    conn.execute(
        "INSERT OR IGNORE INTO records (file_id, record_hash, owner_pk, record_json, "
        "receipt_json, admitted_at, status, block_index, leaf_index, merkle_proof) "
        "VALUES (?, ?, ?, ?, '{}', ?, 'anchored', ?, ?, ?)",
        (record["file_id"], record_hash, record["owner_pk"], json.dumps(record),
         admitted_at, block_index, leaf_index, json.dumps(proof))
    )
    conn.commit()
    conn.close()


def get_record_entry(file_id: str, conn=None):
    own = conn is None
    conn = conn or get_db()
    row = conn.execute("SELECT * FROM records WHERE file_id = ?", (file_id,)).fetchone()
    if own:
        conn.close()
    return _row_to_entry(row) if row else None


def get_record_by_hash(record_hash: str):
    conn = get_db()
    row = conn.execute("SELECT * FROM records WHERE record_hash = ?", (record_hash,)).fetchone()
    conn.close()
    return _row_to_entry(row) if row else None


def list_records(limit: int = 50, block_index: int = None) -> list:
    conn = get_db()
    if block_index is None:
        rows = conn.execute(
            "SELECT * FROM records ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM records WHERE block_index = ? ORDER BY leaf_index ASC",
            (block_index,)).fetchall()
    conn.close()
    return [_row_to_entry(r) for r in rows]


def record_counts() -> dict:
    conn = get_db()
    rows = conn.execute("SELECT status, COUNT(*) c FROM records GROUP BY status").fetchall()
    conn.close()
    counts = {r["status"]: r["c"] for r in rows}
    return {"mempool": counts.get("mempool", 0), "anchored": counts.get("anchored", 0)}
