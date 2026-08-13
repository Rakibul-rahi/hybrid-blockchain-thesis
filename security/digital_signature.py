import time
import json
import base64
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.backends import default_backend


class DigitalSignatureManager:
    @staticmethod
    def verify_transaction_gate(sender_public_key_pem, transaction_metadata, signature_base64):
        try:
            # 1. Temporal Anti-Replay Gate Check
            tx_timestamp = transaction_metadata.get("timestamp", 0)
            current_time = time.time()
            if abs(current_time - tx_timestamp) > 300:
                print("[GATE REJECT] Stale Transaction (Anti-Replay Triggered).")
                return False

            # 2. PEM স্ট্রিং থেকে পাবলিক কী অবজেক্ট লোড করা
            public_key = serialization.load_pem_public_key(
                sender_public_key_pem.encode('utf-8'), backend=default_backend()
            )

            tx_str = json.dumps(transaction_metadata, sort_keys=True, default=str).encode('utf-8')
            sig_bytes = base64.b64decode(signature_base64)

            # 3. Verification
            public_key.verify(sig_bytes, tx_str, ec.ECDSA(hashes.SHA256()))
            return True

        except Exception as e:
            print(f"[GATE REJECT] Cryptographic Check Failure: {str(e)}")
            return False