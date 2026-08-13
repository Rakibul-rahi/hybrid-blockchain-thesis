# ============================================================
# database.py — Live balance accounting
#   - get_user_balance() reads from user_balances (no constant)
#   - deduct/credit are atomic single-statement UPDATEs
#   - transfer_balance() moves coins between two users in one
#     transaction, so no amount is ever debited-but-uncredited
# ============================================================

import sqlite3
import hashlib
import os
import time

DB_FILE = "thesis_blockchain.db"

# ─────────────────────────────────────────────────────────────
# Starting balance credited to a user the first time their
# balance row is created. Keep this in sync with
# Config.INITIAL_BALANCE in config.py.
# ─────────────────────────────────────────────────────────────
INITIAL_BALANCE = 1000.0


def get_db():
    conn = sqlite3.connect(DB_FILE)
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

    # transactions — includes file_hash column (was missing, causing
    # INSERT failures that left transactions stuck in the mempool)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS transactions (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            sender_email    TEXT NOT NULL,
            receiver_email  TEXT NOT NULL,
            amount          REAL,
            description     TEXT,
            file_name       TEXT,
            file_key        TEXT,
            file_cid        TEXT,
            file_hash       TEXT,
            block_cid       TEXT,
            block_index     INTEGER,
            validator       TEXT,
            tx_hash         TEXT,
            signature       TEXT,
            sig_verified    INTEGER DEFAULT 0,
            timestamp       REAL
        )
    ''')

    # Migrate existing databases: add any columns that may be missing
    _migrate_column(cursor, "transactions", "file_hash",    "TEXT")
    _migrate_column(cursor, "transactions", "tx_hash",      "TEXT")
    _migrate_column(cursor, "transactions", "signature",    "TEXT")
    _migrate_column(cursor, "transactions", "sig_verified", "INTEGER DEFAULT 0")

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_balances (
            email   TEXT PRIMARY KEY,
            balance REAL NOT NULL DEFAULT 1000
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

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_keys (
            user_id    INTEGER PRIMARY KEY,
            public_key TEXT NOT NULL
        )
    ''')

    conn.commit()
    conn.close()
    print("[DB] Database initialized")


def _migrate_column(cursor, table: str, column: str, coldef: str):
    """Add a column to an existing table if it is absent (safe migration)."""
    try:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {coldef}")
    except Exception:
        pass  # Column already exists — this is expected on subsequent runs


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
        # Seed the opening balance at registration time
        _ensure_balance_row(email, INITIAL_BALANCE)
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


def get_user_by_email(email: str) -> dict:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT u.*, w.wallet_address FROM users u "
        "JOIN wallets w ON u.id = w.user_id WHERE u.email = ?",
        (email,)
    )
    user = cursor.fetchone()
    conn.close()
    return dict(user) if user else None


def save_transaction(tx_data: dict):
    """Persist a transaction record to the database."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO transactions
        (sender_email, receiver_email, amount, description,
         file_name, file_key, file_cid, file_hash, block_cid, block_index,
         validator, tx_hash, signature, sig_verified, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        tx_data.get("sender_email"),
        tx_data.get("receiver_email"),
        tx_data.get("amount"),
        tx_data.get("description"),
        tx_data.get("file_name"),
        tx_data.get("file_key"),
        tx_data.get("file_cid"),
        tx_data.get("file_hash"),
        tx_data.get("block_cid"),
        tx_data.get("block_index"),
        tx_data.get("validator"),
        tx_data.get("tx_hash"),
        tx_data.get("signature", ""),
        1 if tx_data.get("sig_verified") else 0,
        time.time()
    ))
    conn.commit()
    conn.close()


def update_transactions_block(tx_hashes: list, block_cid: str, block_index: int, validator: str):
    if not tx_hashes:
        return
    conn = get_db()
    cursor = conn.cursor()
    placeholders = ",".join("?" for _ in tx_hashes)
    cursor.execute(
        f"""
        UPDATE transactions
        SET block_cid = ?, block_index = ?, validator = ?
        WHERE tx_hash IN ({placeholders})
        """,
        [block_cid, block_index, validator] + tx_hashes,
    )
    conn.commit()
    conn.close()


def get_user_transactions(email: str) -> list:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM transactions WHERE sender_email = ? OR receiver_email = ? "
        "ORDER BY timestamp DESC",
        (email, email)
    )
    txs = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return txs


def get_all_users() -> list:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT u.name, u.email, w.wallet_address "
        "FROM users u JOIN wallets w ON u.id = w.user_id"
    )
    users = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return users


def update_validator_reward(validator_name: str, reward: float = 10.0):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id FROM validator_rewards WHERE validator_name = ?",
        (validator_name,)
    )
    row = cursor.fetchone()
    if row:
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


def get_validator_rewards() -> list:
    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT * FROM validator_rewards ORDER BY total_reward DESC"
        )
        rewards = [dict(row) for row in cursor.fetchall()]
    except Exception:
        rewards = []
    conn.close()
    return rewards


def save_user_keypair(user_id: int, public_key: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO user_keys (user_id, public_key) VALUES (?, ?)",
        (user_id, public_key)
    )
    conn.commit()
    conn.close()


def get_user_public_key(user_id: int) -> str:
    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT public_key FROM user_keys WHERE user_id = ?", (user_id,)
        )
        row = cursor.fetchone()
        conn.close()
        return row["public_key"] if row else None
    except Exception:
        conn.close()
        return None


def get_all_audit_logs(limit: int = 100) -> list:
    """Admin view — all users"""
    from security.audit_log import get_audit_log
    return get_audit_log(limit=limit)


# ─────────────────────────────────────────────────────────────
# Balance Management (live accounting)
#
# Every mutation is a single UPDATE statement so the read and the
# write cannot be interleaved by a concurrent request. Guarding
# with "WHERE balance >= ?" is what prevents a double-spend: two
# simultaneous transfers cannot both pass the check, because the
# second one matches zero rows once the first has committed.
# ─────────────────────────────────────────────────────────────

def _ensure_balance_row(email: str, default: float = INITIAL_BALANCE):
    """Insert a balance row for the user if one does not yet exist."""
    if not email:
        return
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT OR IGNORE INTO user_balances (email, balance) VALUES (?, ?)",
            (email, default)
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def get_user_balance(email: str) -> float:
    """Return the user's current balance, reading live from the DB."""
    _ensure_balance_row(email, INITIAL_BALANCE)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT balance FROM user_balances WHERE email = ?", (email,))
    row = cursor.fetchone()
    conn.close()
    return float(row["balance"]) if row else 0.0


def set_user_balance(email: str, balance: float):
    """Overwrite the stored balance for a user (admin / seeding use)."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT OR REPLACE INTO user_balances (email, balance) VALUES (?, ?)",
        (email, balance)
    )
    conn.commit()
    conn.close()


def deduct_balance(sender_email: str, amount: float) -> bool:
    """
    Deduct `amount` from the sender.
    Returns False (and writes nothing) if funds are insufficient.
    """
    if amount is None or amount <= 0:
        return False
    _ensure_balance_row(sender_email, INITIAL_BALANCE)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE user_balances SET balance = balance - ? "
        "WHERE email = ? AND balance >= ?",
        (amount, sender_email, amount)
    )
    ok = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return ok


def credit_balance(receiver_email: str, amount: float):
    """Credit `amount` to the receiver."""
    if not receiver_email or amount is None or amount <= 0:
        return
    _ensure_balance_row(receiver_email, INITIAL_BALANCE)
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE user_balances SET balance = balance + ? WHERE email = ?",
        (amount, receiver_email)
    )
    conn.commit()
    conn.close()


def transfer_balance(sender_email: str, receiver_email: str, amount: float) -> bool:
    """
    Move `amount` from sender to receiver inside one DB transaction.

    Use this instead of a deduct-now / credit-later pair: it keeps
    the two sides of the transfer atomic, so coins are never debited
    from a sender while a transaction waits in the mempool for the
    block threshold to be reached. Returns False on insufficient
    funds, leaving both balances untouched.
    """
    if amount is None or amount <= 0:
        return False
    if not sender_email or not receiver_email:
        return False

    _ensure_balance_row(sender_email, INITIAL_BALANCE)
    _ensure_balance_row(receiver_email, INITIAL_BALANCE)

    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute(
            "UPDATE user_balances SET balance = balance - ? "
            "WHERE email = ? AND balance >= ?",
            (amount, sender_email, amount)
        )
        if cursor.rowcount == 0:
            conn.rollback()
            return False
        cursor.execute(
            "UPDATE user_balances SET balance = balance + ? WHERE email = ?",
            (amount, receiver_email)
        )
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        return False
    finally:
        conn.close()


def reset_all_balances(amount: float = INITIAL_BALANCE):
    """
    Reset every registered user to the opening balance.
    Handy for a clean demo run before your defense.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM user_balances")
    cursor.execute("SELECT email FROM users")
    emails = [row["email"] for row in cursor.fetchall()]
    cursor.executemany(
        "INSERT INTO user_balances (email, balance) VALUES (?, ?)",
        [(e, amount) for e in emails]
    )
    conn.commit()
    conn.close()
    print(f"[DB] Reset {len(emails)} balances to {amount}")