# ============================================================
# security/audit_log.py — Enhanced with all action types
# ============================================================

import sqlite3
import time
from database import get_db

# All supported action types
ACTIONS = [
    "REGISTER", "LOGIN", "LOGIN_FAILED", "LOGOUT", "VIEW_DASHBOARD",
    "SEND_TRANSACTION", "FILE_UPLOAD", "AES_ENCRYPTION", "FILEBASE_UPLOAD",
    "CID_GENERATED", "BLOCK_CREATED", "VALIDATOR_SELECTED",
    "SIGNATURE_CREATED", "SIGNATURE_VERIFIED", "SIGNATURE_INVALID",
    "DOWNLOAD_FILE", "VERIFY_CID", "UNAUTHORIZED_DOWNLOAD",
    "VIEW_CHAIN", "VIEW_METRICS",
    # Legacy compat
    "SEND_TX",
]


def init_audit_table():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS audit_log (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_email TEXT,
            action     TEXT NOT NULL,
            details    TEXT,
            ip_address TEXT,
            timestamp  REAL
        )
    ''')
    conn.commit()
    conn.close()


def log_action(user_email: str, action: str, details: str = "", ip: str = ""):
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO audit_log (user_email, action, details, ip_address, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_email, action, details, ip, time.time())
        )
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[AUDIT] Log error: {e}")


def get_audit_log(user_email: str = None, limit: int = 100) -> list:
    conn = get_db()
    cursor = conn.cursor()
    if user_email:
        cursor.execute(
            "SELECT * FROM audit_log WHERE user_email = ? "
            "ORDER BY timestamp DESC LIMIT ?",
            (user_email, limit)
        )
    else:
        cursor.execute(
            "SELECT * FROM audit_log ORDER BY timestamp DESC LIMIT ?",
            (limit,)
        )
    logs = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return logs
