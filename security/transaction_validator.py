# ============================================================
# security/transaction_validator.py
# Multi-Criteria Transaction Validation Pipeline
# Based on Supervisor's paper Section 4.7
#
# Checkpoint 1: Cryptographic Signature Verification
# Checkpoint 2: Temporal Anti-Replay Guard (5 min window)
# Checkpoint 3: Account Balance Verification
# ============================================================

import time
import hashlib
import base64

from config import Config


class TransactionValidator:

    @staticmethod
    def validate(tx_data: dict, sender_balance: float, public_key_pem: str = None) -> dict:
        """
        Run all validation checks on a transaction.
        Returns: { "valid": bool, "checks": [...], "error": str }
        """
        checks = []
        errors = []

        # ── Check 1: Signature Verification ──────────────
        sig        = tx_data.get("signature", "")
        sig_result = TransactionValidator._check_signature(
            tx_data, sig, public_key_pem
        )
        checks.append(sig_result)
        if not sig_result["passed"] and sig:
            errors.append(sig_result["message"])

        # ── Check 2: Anti-Replay (Timestamp) ─────────────
        replay_result = TransactionValidator._check_replay(tx_data)
        checks.append(replay_result)
        if not replay_result["passed"]:
            errors.append(replay_result["message"])

        # ── Check 3: Balance Check ────────────────────────
        balance_result = TransactionValidator._check_balance(
            tx_data, sender_balance
        )
        checks.append(balance_result)
        if not balance_result["passed"]:
            errors.append(balance_result["message"])

        # All critical checks must pass
        # Signature is optional (warn only if present but invalid)
        critical_failed = [
            c for c in checks
            if not c["passed"] and c.get("critical", True)
        ]

        return {
            "valid":  len(critical_failed) == 0,
            "checks": checks,
            "error":  errors[0] if errors else None
        }

    @staticmethod
    def _check_signature(tx_data: dict, signature: str, public_key_pem: str) -> dict:
        """
        Checkpoint 1: ECDSA SECP384R1 signature verification.
        Optional — warns if signature present but invalid.
        """
        if not signature:
            return {
                "name":     "Signature Check",
                "passed":   True,
                "critical": False,
                "message":  "No signature provided (unsigned transaction)",
                "icon":     "⚪"
            }

        if not public_key_pem:
            return {
                "name":     "Signature Check",
                "passed":   True,
                "critical": False,
                "message":  "Public key not available for verification",
                "icon":     "⚠"
            }

        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.hazmat.backends import default_backend
            from cryptography.exceptions import InvalidSignature
            import json

            # Rebuild payload exactly as signed
            payload_dict = {
                k: v for k, v in tx_data.items()
                if k not in ("signature", "sig_verified", "tx_hash")
            }
            payload = json.dumps(payload_dict, sort_keys=True, default=str).encode("utf-8")
            pub_key = serialization.load_pem_public_key(
                public_key_pem.encode("utf-8"),
                backend=default_backend()
            )
            pub_key.verify(
                base64.b64decode(signature),
                payload,
                ec.ECDSA(hashes.SHA256())
            )
            return {
                "name":     "Signature Check",
                "passed":   True,
                "critical": False,
                "message":  "ECDSA SECP384R1 signature verified ✓",
                "icon":     "✍"
            }
        except Exception:
            return {
                "name":     "Signature Check",
                "passed":   False,
                "critical": False,  # warn only, don't block
                "message":  "Signature verification failed",
                "icon":     "✗"
            }

    @staticmethod
    def _check_replay(tx_data: dict) -> dict:
        """
        Checkpoint 2: Temporal Anti-Replay Guard.
        Transaction must be within 5-minute window.
        """
        tx_time  = float(tx_data.get("timestamp", 0))
        now      = time.time()
        delta    = now - tx_time
        window   = Config.REPLAY_WINDOW_SECONDS  # 300 seconds

        if tx_time == 0:
            return {
                "name":     "Anti-Replay Check",
                "passed":   True,
                "critical": False,
                "message":  "No timestamp in transaction",
                "icon":     "⚠"
            }

        if delta > window:
            return {
                "name":     "Anti-Replay Check",
                "passed":   False,
                "critical": True,
                "message":  f"Transaction expired — {round(delta)}s old (max {window}s)",
                "icon":     "⏰"
            }

        return {
            "name":     "Anti-Replay Check",
            "passed":   True,
            "critical": True,
            "message":  f"Timestamp valid — {round(delta)}s ago ✓",
            "icon":     "⏱"
        }

    @staticmethod
    def _check_balance(tx_data: dict, sender_balance: float) -> dict:
        """
        Checkpoint 3: Account Balance Verification.
        Sender must have enough coins.
        """
        amount = float(tx_data.get("amount", 0))

        if amount <= 0:
            return {
                "name":     "Balance Check",
                "passed":   False,
                "critical": True,
                "message":  "Amount must be greater than zero",
                "icon":     "💰"
            }

        if sender_balance < amount:
            return {
                "name":     "Balance Check",
                "passed":   False,
                "critical": True,
                "message":  f"Insufficient balance: has {sender_balance}, needs {amount}",
                "icon":     "💰"
            }

        return {
            "name":     "Balance Check",
            "passed":   True,
            "critical": True,
            "message":  f"Balance sufficient: {sender_balance} ≥ {amount} ✓",
            "icon":     "💰"
        }
