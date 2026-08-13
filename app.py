import base64
import hashlib
import io
import os
import time

print(f"[DEBUG] Running app.py from: {os.path.abspath(__file__)}")
from flask import Flask, jsonify, redirect, render_template, request, send_file, session
from werkzeug.utils import secure_filename
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.backends import default_backend
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from config import Config, validate_config
from security.encryption import decrypt_file, encrypt_file
from security.digital_signature import DigitalSignatureManager
from security.transaction_validator import TransactionValidator
from security.audit_log import init_audit_table, log_action, get_audit_log
from blockchain.blockchain import HybridBlockchainEngine
from blockchain.pos_consensus import ProofOfStakeEngine
from storage.filebase_uploader import FilebaseUploader
from storage.pinata_uploader import DualStorageGateway, PinataUploader
from database import (
    get_all_users,
    get_db,
    get_user_balance,
    get_user_transactions,
    transfer_balance,
    deduct_balance,
    credit_balance,
    set_user_balance,
    init_db,
    login_user,
    register_user,
    save_transaction,
    save_user_keypair,
    update_transactions_block,
    update_validator_reward,
)

app = Flask(__name__, template_folder="ui/templates", static_folder="ui/static")
app.config.from_object(Config)

LOCAL_ASSET_DIR = "local_assets"
os.makedirs(LOCAL_ASSET_DIR, exist_ok=True)

storage_gateway = DualStorageGateway(
    FilebaseUploader(),
    PinataUploader(),
    blocking=Config.PINATA_BLOCKING,
)
# The engine uploads raw blocks through the same gateway, so Bucket B
# content is replicated to Pinata exactly as Bucket A content is.
blockchain_network = HybridBlockchainEngine(uploader=storage_gateway)
consensus_engine = ProofOfStakeEngine()
metrics = {
    "tx_durations": [],
    "block_creation_ms": [],
    "encryption_ms": [],
    "upload_latency_ms": [],
    "retrieval_latency_ms": [],
    "files_encrypted": 0,
    "retrievals_by_source": {},
    "original_bytes": 0,
    "encrypted_bytes": 0,
}

init_db()
init_audit_table()
validate_config()
storage_gateway.pinata.test_authentication()


def current_user():
    return session.get("user")


def client_ip():
    return request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()


def short_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stat(values):
    if not values:
        return {"avg": 0, "min": 0, "max": 0, "samples": 0}
    return {
        "avg": round(sum(values) / len(values), 2),
        "min": round(min(values), 2),
        "max": round(max(values), 2),
        "samples": len(values),
    }


def generate_keypair():
    private_key = ec.generate_private_key(ec.SECP384R1(), default_backend())
    public_key = private_key.public_key()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    public_pem = public_key.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return private_pem, public_pem


def sign_transaction(private_key_pem, transaction_metadata):
    private_key = serialization.load_pem_private_key(
        private_key_pem.encode("utf-8"), password=None, backend=default_backend()
    )
    payload = app.json.dumps(transaction_metadata, sort_keys=True, default=str).encode("utf-8")
    signature = private_key.sign(payload, ec.ECDSA(hashes.SHA256()))
    return base64.b64encode(signature).decode("utf-8")


def chain_as_api():
    chain = []
    for block in blockchain_network.chain:
        normalized = dict(block)
        if "CID" not in normalized:
            normalized["CID"] = normalized.get("Block CID", "")
        if "Block CID" not in normalized:
            normalized["Block CID"] = normalized.get("CID", "")
        normalized.setdefault("Transactions", [])
        normalized["db_transactions"] = get_db_transactions_for_block(normalized.get("Index"))
        chain.append(normalized)
    return chain


def get_db_transactions_for_block(block_index):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM transactions WHERE block_index = ? ORDER BY timestamp ASC",
        (block_index,),
    )
    rows = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return rows


def is_chain_valid():
    """Hash-link validation lives on the engine so the same check is
    used at startup (restored chain) and here."""
    return blockchain_network.validate_chain()


def require_login_json():
    user = current_user()
    if not user:
        return None, (jsonify({"success": False, "error": "Login required"}), 401)
    return user, None


def database_ready():
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'users'")
        ready = cursor.fetchone() is not None
        conn.close()
        return ready
    except Exception:
        return False


@app.before_request
def ensure_database_tables():
    if not database_ready():
        init_db()
        init_audit_table()


@app.route("/")
def index():
    return redirect("/dashboard") if current_user() else render_template("index.html")


@app.route("/login")
def login_page():
    return render_template("login.html")


@app.route("/register")
def register_page():
    return render_template("register.html")


@app.route("/dashboard")
def dashboard():
    user = current_user()
    if not user:
        return redirect("/login")
    log_action(user["email"], "VIEW_DASHBOARD", "Opened dashboard", client_ip())
    return render_template("dashboard.html", user=user)


@app.route("/logout")
def logout():
    user = current_user()
    if user:
        log_action(user["email"], "LOGOUT", "User logged out", client_ip())
    session.clear()
    return redirect("/login")


@app.route("/api/register", methods=["POST"])
def api_register():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not name or not email or len(password) < 6:
        return jsonify({"success": False, "error": "Name, valid email and 6+ character password required"}), 400

    result = register_user(name, email, password)
    if not result.get("success"):
        return jsonify(result), 400

    private_key, public_key = generate_keypair()
    save_user_keypair(result["user_id"], public_key)
    session["user"] = {
        "id": result["user_id"],
        "name": name,
        "email": email,
        "wallet_address": result["wallet_address"],
    }
    log_action(email, "REGISTER",
               f"Account and ECDSA key pair created | Opening balance: {get_user_balance(email)} coins",
               client_ip())
    return jsonify({
        "success": True,
        "wallet_address": result["wallet_address"],
        "public_key": public_key,
        "private_key": private_key,
        "balance": get_user_balance(email),
    })


@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""
    result = login_user(email, password)
    if not result.get("success"):
        log_action(email, "LOGIN_FAILED", "Invalid credentials", client_ip())
        return jsonify(result), 401

    session["user"] = result["user"]
    log_action(email, "LOGIN", "User logged in", client_ip())
    return jsonify({"success": True})


@app.route("/api/users")
def api_users():
    user, error = require_login_json()
    if error:
        return error
    users = [u for u in get_all_users() if u["email"] != user["email"]]
    return jsonify(users)


@app.route("/api/send_transaction", methods=["POST"])
@app.route("/submit_transaction", methods=["POST"])
def api_send_transaction():
    start = time.perf_counter()
    user = current_user()

    sender_email = user["email"] if user else (request.form.get("sender") or "demo@local")
    receiver_email = request.form.get("receiver_email") or request.form.get("receiver") or "receiver@local"
    amount = float(request.form.get("amount") or 0)
    description = request.form.get("description") or "No description"
    private_key = (request.form.get("private_key") or "").strip()
    uploaded_file = request.files.get("file") or request.files.get("asset_file")

    if amount <= 0:
        return jsonify({"success": False, "error": "Amount must be greater than zero"}), 400

    if sender_email == receiver_email:
        return jsonify({"success": False, "error": "Sender and receiver must be different"}), 400

    # ── Balance check early ───────────────────────────────
    # Rejected here before any encryption or Filebase upload work is
    # done. This is an advisory check only — the authoritative check
    # is the atomic conditional UPDATE inside transfer_balance()
    # further down, which is what actually prevents a double-spend.
    sender_balance = get_user_balance(sender_email)
    if sender_balance < amount:
        log_action(sender_email, "TX_REJECTED",
                   f"Insufficient balance: has {sender_balance}, needs {amount}", client_ip())
        return jsonify({
            "success": False,
            "error": f"Insufficient balance — you have {sender_balance:.2f} coins, "
                     f"this transaction needs {amount:.2f}",
            "balance": sender_balance,
        }), 400

    # ── File Processing ───────────────────────────────────
    file_name = None
    file_key = None
    file_cid = ""
    encryption_ms = 0
    upload_ms = 0
    file_hash = ""

    if uploaded_file and uploaded_file.filename:
        file_name = secure_filename(uploaded_file.filename)
        file_bytes = uploaded_file.read()
        file_hash = hashlib.sha256(file_bytes).hexdigest()

        enc_start = time.perf_counter()
        encrypted_payload = encrypt_file(file_bytes, sender_email, receiver_email)
        encryption_ms = (time.perf_counter() - enc_start) * 1000

        file_key = f"{int(time.time())}_{file_name}.enc"
        local_path = os.path.join(LOCAL_ASSET_DIR, file_key)
        with open(local_path, "wb") as fh:
            fh.write(encrypted_payload)

        upload_start = time.perf_counter()
        try:
            file_cid = storage_gateway.upload_data(
                encrypted_payload, file_key, bucket_type="asset"
            )
        except Exception as exc:
            return jsonify({"success": False, "error": f"File upload failed: {exc}"}), 500

        upload_ms = (time.perf_counter() - upload_start) * 1000
        metrics["files_encrypted"] += 1
        metrics["original_bytes"] += len(file_bytes)
        metrics["encrypted_bytes"] += len(encrypted_payload)
        metrics["encryption_ms"].append(encryption_ms)
        metrics["upload_latency_ms"].append(upload_ms)
        log_action(sender_email, "AES_ENCRYPTION", f"Encrypted {file_name} ({len(file_bytes)} bytes)", client_ip())
        log_action(sender_email, "FILE_UPLOAD", f"CID: {file_cid}", client_ip())

    # ── Build Transaction Metadata ────────────────────────
    transaction_metadata = {
        "sender": sender_email,
        "receiver": receiver_email,
        "amount": amount,
        "description": description,
        "file_cid": file_cid,
        "file_hash": file_hash,
        "timestamp": time.time(),
    }

    # ── Digital Signature ─────────────────────────────────
    signature = ""
    sig_verified = False
    if private_key:
        try:
            signature = sign_transaction(private_key, transaction_metadata)
            pub_key_pem = serialization.load_pem_private_key(
                private_key.encode("utf-8"), password=None, backend=default_backend()
            ).public_key().public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            ).decode("utf-8")
            sig_verified = DigitalSignatureManager.verify_transaction_gate(
                pub_key_pem, transaction_metadata, signature
            )
            log_action(
                sender_email,
                "SIGNATURE_VERIFIED" if sig_verified else "SIGNATURE_INVALID",
                "ECDSA SECP384R1",
                client_ip(),
            )
        except Exception as exc:
            return jsonify({"success": False, "error": f"Invalid private key: {exc}"}), 400

    transaction_metadata.update({
        "signature": signature,
        "sig_verified": sig_verified,
    })

    # ── Multi-Criteria Validation ─────────────────────────

    pub_key_for_validation = None
    if private_key and sig_verified:
        try:
            pub_key_for_validation = serialization.load_pem_private_key(
                private_key.encode("utf-8"), password=None, backend=default_backend()
            ).public_key().public_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PublicFormat.SubjectPublicKeyInfo,
            ).decode("utf-8")
        except Exception:
            pass

    validation_result = TransactionValidator.validate(
        transaction_metadata,
        sender_balance=sender_balance,
        public_key_pem=pub_key_for_validation
    )

    if not validation_result["valid"]:
        return jsonify({
            "success": False,
            "error": validation_result["error"],
            "checks": validation_result["checks"]
        }), 400

    # ── TX Hash ───────────────────────────────────────────
    tx_hash = short_hash(
        app.json.dumps(transaction_metadata, sort_keys=True).encode("utf-8")
    )
    transaction_metadata["tx_hash"] = tx_hash

    # ── Settle Balances (atomic) ──────────────────────────
    # Sender is debited and receiver credited in a single DB
    # transaction, before the transaction is persisted or queued.
    # Settling both sides here means no coins sit in limbo while a
    # transaction waits in the mempool for the block threshold.
    if not transfer_balance(sender_email, receiver_email, amount):
        current = get_user_balance(sender_email)
        log_action(sender_email, "TX_REJECTED",
                   f"Transfer failed at settlement | balance {current}, amount {amount}", client_ip())
        return jsonify({
            "success": False,
            "error": f"Insufficient balance at settlement — you have {current:.2f} coins",
            "balance": current,
        }), 400

    sender_balance_after = get_user_balance(sender_email)
    log_action(sender_email, "BALANCE_SETTLED",
               f"-{amount} coins → {receiver_email} | New balance: {sender_balance_after}",
               client_ip())

    # ── Save to DB (pending) ──────────────────────────────
    block_cid = ""
    block_index = None
    validator_name = ""

    save_transaction({
        "sender_email": sender_email,
        "receiver_email": receiver_email,
        "amount": amount,
        "description": description,
        "file_name": file_name,
        "file_key": file_key,
        "file_cid": file_cid,
        "file_hash": file_hash,
        "block_cid": block_cid,
        "block_index": block_index,
        "validator": validator_name,
        "tx_hash": tx_hash,
        "signature": signature,
        "sig_verified": sig_verified,
    })

    # ── Add to Mempool ────────────────────────────────────
    blockchain_network.add_transaction_to_mempool(transaction_metadata)
    pending_count = len(blockchain_network.mempool)
    pending_bytes = blockchain_network.get_mempool_size_bytes()

    log_action(sender_email, "TX_MEMPOOL",
               f"TX {tx_hash[:12]} added | Mempool: {pending_count}/{Config.MIN_TRANSACTIONS_PER_BLOCK} tx",
               client_ip())

    # ── Mine Block if batch ready ─────────────────────────
    validator_info = {}
    minted_block = None

    if blockchain_network.is_batch_ready():
        validator_name, validator_info = consensus_engine.select_validator_slot()
        log_action(sender_email, "VALIDATOR_SELECTED", f"{validator_name} selected for block", client_ip())

        block_start = time.perf_counter()
        minted_block = blockchain_network.process_and_mint_batch(validator_name)
        block_ms = (time.perf_counter() - block_start) * 1000

        if minted_block:
            consensus_engine.distribute_minting_incentive(validator_name)
            update_validator_reward(validator_name, Config.BLOCK_REWARD)
            block_cid = minted_block.get("Block CID") or minted_block.get("CID") or ""
            block_index = minted_block.get("Index")
            tx_hashes = [h for h in minted_block.get("Transaction Hashes", []) if h]
            update_transactions_block(tx_hashes, block_cid, block_index, validator_name)
            metrics["block_creation_ms"].append(block_ms)

            # NOTE: balances are NOT touched here. Each transaction was
            # already settled atomically at submission time, so crediting
            # again at mint would double-pay every receiver.

            log_action(
                sender_email, "BLOCK_CREATED",
                f"Block #{block_index} by {validator_name} | {len(tx_hashes)} txs | CID: {block_cid[:20]}",
                client_ip(),
            )

    log_action(sender_email, "SEND_TRANSACTION",
               f"Sent {amount} coins to {receiver_email}", client_ip())

    duration = time.perf_counter() - start
    metrics["tx_durations"].append(duration)

    # ── Build steps for UI ────────────────────────────────
    val_checks = validation_result["checks"]
    steps = [
        {
            "status": "success", "icon": "1",
            "title": "Transaction Created",
            "detail": f"TX Hash: {tx_hash[:20]}...",
            "sub": f"{sender_email} → {receiver_email} | {amount} coins"
        },
        {
            "status": "success", "icon": "2",
            "title": "Multi-Criteria Validation ✓",
            "detail": " | ".join([f"{c['icon']} {c['name']}: {'✓' if c['passed'] else '✗'}" for c in val_checks]),
            "sub": f"Signature + Anti-Replay + Balance checks passed "
                   f"(had {sender_balance:.2f} coins)"
        },
        {
            "status": "success", "icon": "3",
            "title": f"AES-256 Encryption ({round(encryption_ms, 1)}ms)",
            "detail": file_name or "No file",
            "sub": f"SHA-256: {file_hash[:16]}..." if file_hash else "No file attached"
        },
        {
            "status": "success", "icon": "4",
            "title": f"Filebase Upload — Bucket A ({round(upload_ms, 1)}ms)",
            "detail": file_cid or "No file",
            "sub": f"User Asset Bucket ({Config.USER_ASSET_BUCKET})"
        },
        {
            "status": "success", "icon": "5",
            "title": "Balance Settled",
            "detail": f"-{amount:.2f} coins → {receiver_email}",
            "sub": f"New balance: {sender_balance_after:.2f} coins "
                   f"(was {sender_balance:.2f})"
        },
        {
            "status": "success", "icon": "6",
            "title": f"Mempool: {pending_count}/{Config.MIN_TRANSACTIONS_PER_BLOCK} transactions",
            "detail": f"{pending_bytes} bytes / {Config.MAX_BLOCK_SIZE_BYTES} bytes limit",
            "sub": f"Block triggers at {Config.MIN_TRANSACTIONS_PER_BLOCK} tx OR 1MB"
        },
        {
            "status": "success" if minted_block else "warn",
            "icon": "7",
            "title": "Raw Block → Filebase Bucket B → Hash Block" if minted_block else "Queued in Mempool",
            "detail": f"Block CID: {block_cid[:24]}..." if block_cid else f"Waiting ({pending_count}/{Config.MIN_TRANSACTIONS_PER_BLOCK} txs)",
            "sub": f"Block #{block_index} by {validator_name}" if block_index is not None else f"Need {Config.MIN_TRANSACTIONS_PER_BLOCK - pending_count} more transactions"
        },
        {
            "status": "success" if sig_verified else "warn",
            "icon": "8",
            "title": "Digital Signature",
            "detail": "ECDSA SECP384R1 Verified ✓" if sig_verified else "Unsigned Transaction",
            "sub": f"Sig: {signature[:20]}..." if signature else "No private key provided"
        },
    ]

    return jsonify({
        "success": True,
        "status": "minted" if minted_block else "queued",
        "steps": steps,
        "block_index": block_index,
        "hash_anchor_committed": minted_block.get("Block Hash") if minted_block else None,
        "offchain_block_cid": block_cid,
        "mempool_count": len(blockchain_network.mempool),
        "sender_balance": sender_balance_after,
        "sender_balance_before": sender_balance,
        "receiver_balance": get_user_balance(receiver_email),
        "validation_checks": val_checks,
    })


@app.route("/api/chain")
def api_chain():
    user = current_user()
    if user:
        log_action(user["email"], "VIEW_CHAIN", "Loaded chain explorer", client_ip())
    chain = chain_as_api()
    return jsonify({"chain": chain, "length": len(chain), "valid": is_chain_valid()})


@app.route("/api/validators")
def api_validators():
    conn = get_db()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT * FROM validator_rewards")
        rewards = {row["validator_name"]: dict(row) for row in cursor.fetchall()}
    except Exception:
        rewards = {}
    conn.close()

    total_stake = sum(v["stake"] for v in consensus_engine.validators.values()) or 1
    result = []
    for name, info in consensus_engine.validators.items():
        reward = rewards.get(name, {})
        result.append({
            "name": name,
            "stake": info["stake"],
            "address": info["address"],
            "probability": round((info["stake"] / total_stake) * 100, 2),
            "times_selected": reward.get("blocks_mined", 0),
            "blocks_mined": reward.get("blocks_mined", 0),
            "total_reward": reward.get("total_reward", 0),
            "rewards_earned": reward.get("total_reward", 0),
        })
    return jsonify(result)


@app.route("/api/my_transactions")
def api_my_transactions():
    user, error = require_login_json()
    if error:
        return error
    return jsonify(get_user_transactions(user["email"]))


@app.route("/api/audit_log")
def api_audit_log():
    user, error = require_login_json()
    if error:
        return error
    return jsonify(get_audit_log(user["email"], limit=100))


@app.route("/api/metrics")
def api_metrics():
    user = current_user()
    if user:
        log_action(user["email"], "VIEW_METRICS", "Opened metrics tab", client_ip())
    tps_values = [1 / d for d in metrics["tx_durations"] if d > 0]
    overhead = 0
    if metrics["original_bytes"]:
        overhead = ((metrics["encrypted_bytes"] - metrics["original_bytes"]) / metrics["original_bytes"]) * 100
    chain = chain_as_api()
    block_sizes = [len(app.json.dumps(b).encode("utf-8")) for b in chain]
    return jsonify({
        "tps": stat(tps_values),
        "block_creation_ms": stat(metrics["block_creation_ms"]),
        "encryption_ms": stat(metrics["encryption_ms"]),
        "upload_latency_ms": stat(metrics["upload_latency_ms"]),
        "retrieval_latency_ms": stat(metrics["retrieval_latency_ms"]),
        "avg_block_size_bytes": round(sum(block_sizes) / len(block_sizes), 2) if block_sizes else 0,
        "storage_overhead_pct": round(overhead, 2),
        "chain_length": len(chain),
        "chain_valid": is_chain_valid(),
        "blocks_mined": max(0, len(chain) - 1),
        "files_encrypted": metrics["files_encrypted"],
        "retrievals_by_source": metrics["retrievals_by_source"],
        "replication": storage_gateway.replication_stats(),
        "replication_by_size": storage_gateway.latency_by_size(),
    })


@app.route("/api/replication")
def api_replication():
    """Multi-provider replication status — Filebase + Pinata."""
    user, error = require_login_json()
    if error:
        return error
    stats = storage_gateway.replication_stats()
    return jsonify({
        "strategy": storage_gateway.strategy,
        "pinata_enabled": storage_gateway.pinata.enabled,
        "blocking": storage_gateway.blocking,
        "stats": stats,
        "by_size": storage_gateway.latency_by_size(),
    })


@app.route("/api/replication/heal", methods=["POST"])
def api_replication_heal():
    """Re-check every replicated CID and re-pin anything missing."""
    user, error = require_login_json()
    if error:
        return error
    result = storage_gateway.verify_and_heal()
    log_action(user["email"], "REPLICATION_HEAL",
               f"checked={result['checked']} repaired={result['repaired']}", client_ip())
    return jsonify(result)


@app.route("/api/retrieve/<path:file_key>")
def api_retrieve(file_key):
    user, error = require_login_json()
    if error:
        return error

    # Authorization: only sender or receiver can download
    from database import get_db as _get_db
    conn = _get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM transactions WHERE file_key = ? AND (sender_email = ? OR receiver_email = ?)",
        (file_key, user["email"], user["email"])
    )
    tx_row = cursor.fetchone()
    conn.close()

    if not tx_row:
        log_action(user["email"], "UNAUTHORIZED_DOWNLOAD", file_key, client_ip())
        return jsonify({"success": False, "error": "Unauthorized — not sender or receiver"}), 403

    tx = dict(tx_row)
    path = os.path.join(LOCAL_ASSET_DIR, secure_filename(file_key))

    # ── Three-tier retrieval cascade ──────────────────────
    #   1. local cache      (fast path, no network)
    #   2. Filebase gateway (primary provider)
    #   3. Pinata gateway   (replica)
    #
    # Tiers 2 and 3 are what the replication exists for: losing the
    # local cache, or losing a whole provider, does not make the
    # content unretrievable. The CID is provider-independent, so the
    # same identifier resolves at every gateway.
    start = time.perf_counter()
    source = ""
    provider = ""
    gateway_ms = 0
    failed_over = []
    encrypted_data = None

    if os.path.exists(path):
        with open(path, "rb") as fh:
            encrypted_data = fh.read()
        source = "local_cache"
    else:
        file_cid = tx.get("file_cid") or ""
        if not file_cid:
            log_action(user["email"], "FILE_NOT_FOUND",
                       f"{file_key} | no local copy and no CID recorded", client_ip())
            return jsonify({
                "success": False,
                "error": "File not in local cache and no CID recorded for IPFS recovery",
            }), 404

        log_action(user["email"], "CACHE_MISS",
                   f"{file_key} | falling back to IPFS gateways", client_ip())
        try:
            fetched = storage_gateway.retrieve_with_source(file_cid)
            encrypted_data = fetched["content"]
            provider = fetched["provider"]
            gateway_ms = fetched["latency_ms"]
            failed_over = [a["provider"] for a in fetched["attempts"]]
            source = "ipfs_gateway"
            log_action(user["email"], "IPFS_RETRIEVAL",
                       f"{file_key} | served by {provider} in {round(gateway_ms)}ms"
                       + (f" after {', '.join(failed_over)} failed" if failed_over else ""),
                       client_ip())
        except Exception as exc:
            log_action(user["email"], "RETRIEVAL_FAILED",
                       f"{file_key} | {exc}", client_ip())
            return jsonify({
                "success": False,
                "error": f"Content unavailable from local cache and all IPFS gateways: {exc}",
                "cid": file_cid,
            }), 502

        # Re-populate the local cache so the next read is a hit. This
        # is the self-healing half of the cascade.
        try:
            with open(path, "wb") as fh:
                fh.write(encrypted_data)
        except Exception as exc:
            print(f"[RETRIEVE] Could not re-cache {file_key}: {exc}")

    # Decrypt with correct sender+receiver pair
    try:
        decrypted = decrypt_file(encrypted_data, tx.get("sender_email", ""),
                                 tx.get("receiver_email", ""))
    except Exception as exc:
        log_action(user["email"], "DECRYPT_FAILED", f"{file_key} | {exc}", client_ip())
        return jsonify({
            "success": False,
            "error": f"Decryption failed (source: {source}): {exc}",
        }), 500

    # Integrity check — a gateway returning HTTP 200 is not proof it
    # returned the right bytes, so verify against the hash recorded at
    # submission time before handing anything back.
    actual_hash = hashlib.sha256(decrypted).hexdigest()
    stored_hash = tx.get("file_hash", "")
    integrity_ok = (actual_hash == stored_hash) if stored_hash else True

    elapsed_ms = (time.perf_counter() - start) * 1000
    metrics["retrieval_latency_ms"].append(elapsed_ms)
    label = f"ipfs:{provider}" if provider else source
    metrics["retrievals_by_source"][label] = metrics["retrievals_by_source"].get(label, 0) + 1

    if not integrity_ok:
        log_action(user["email"], "INTEGRITY_FAILURE",
                   f"{file_key} | source: {source} | hash mismatch", client_ip())

    log_action(user["email"], "DOWNLOAD_FILE",
               f"{file_key} | source: {provider or source} | {round(elapsed_ms)}ms | "
               f"Integrity: {integrity_ok}", client_ip())

    return jsonify({
        "success": True,
        "integrity_ok": integrity_ok,
        "actual_hash": actual_hash,
        "stored_hash": stored_hash,
        "source": source,
        "provider": provider,
        "gateway_ms": gateway_ms,
        "failed_over": failed_over,
        "cid": tx.get("file_cid", ""),
        "retrieval_ms": round(elapsed_ms, 2),
        "data": {
            "content": base64.b64encode(decrypted).decode("utf-8")
        }
    })


@app.route("/api/verify_cid", methods=["POST"])
def api_verify_cid():
    """
    Verify that the recorded CID actually resolves to the recorded
    content, across every pinning provider.

    This is a content-address check, not a file-existence check: each
    gateway is fetched independently and the returned bytes are hashed.
    Passing means (a) at least one provider still serves the CID, (b)
    every provider that answered returned byte-identical content, and
    (c) that content decrypts to the SHA-256 recorded at submission.
    A warm local cache is irrelevant to the result.
    """
    user, error = require_login_json()
    if error:
        return error

    data = request.get_json(silent=True) or {}
    file_key = secure_filename(data.get("file_key") or "")
    if not file_key:
        return jsonify({"verified": False, "error": "No file_key supplied"}), 400

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM transactions WHERE file_key = ? AND (sender_email = ? OR receiver_email = ?)",
        (file_key, user["email"], user["email"])
    )
    tx_row = cursor.fetchone()
    conn.close()

    if not tx_row:
        log_action(user["email"], "UNAUTHORIZED_VERIFY", file_key, client_ip())
        return jsonify({"verified": False,
                        "error": "Unauthorized — not sender or receiver"}), 403

    tx = dict(tx_row)
    cid = tx.get("file_cid") or ""
    if not cid:
        return jsonify({"verified": False, "cid": "",
                        "error": "No CID recorded for this transaction"}), 404

    # Ask every provider for the same CID and hash what each returns.
    probes = storage_gateway.probe_gateways(cid)
    available = [p for p in probes if p["available"]]
    hashes = {p["sha256"] for p in available}

    providers_agree = len(hashes) <= 1
    resolvable = bool(available)

    # Decrypt one served copy and check it against the hash recorded at
    # submission — this is what proves the CID maps to the ORIGINAL
    # content, not merely to something consistently retrievable.
    content_verified = None
    integrity_error = ""
    if available:
        try:
            plaintext = decrypt_file(
                storage_gateway.pinata.session.get(available[0]["url"], timeout=45).content,
                tx.get("sender_email", ""), tx.get("receiver_email", "")
            )
            stored_hash = tx.get("file_hash", "")
            if stored_hash:
                content_verified = hashlib.sha256(plaintext).hexdigest() == stored_hash
            else:
                integrity_error = "No file_hash recorded — content check skipped"
        except Exception as exc:
            content_verified = False
            integrity_error = f"{type(exc).__name__}: {exc}"

    verified = resolvable and providers_agree and (content_verified is not False)

    summary = " | ".join(
        f"{p['provider']}:{'OK ' + str(round(p['latency_ms'])) + 'ms' if p['available'] else p['error']}"
        for p in probes
    )
    log_action(user["email"], "VERIFY_CID",
               f"{cid[:16]} verified={verified} | {summary}", client_ip())

    return jsonify({
        "verified": verified,                 # kept for the existing UI
        "cid": cid,
        "resolvable": resolvable,
        "providers_agree": providers_agree,
        "content_verified": content_verified,
        "integrity_error": integrity_error,
        "providers_available": len(available),
        "providers_checked": len(probes),
        "gateways": probes,
    })


@app.route("/api/generate_wallet_pdf", methods=["POST"])
def api_generate_wallet_pdf():
    data = request.get_json(silent=True) or {}
    pdf = io.BytesIO()
    c = canvas.Canvas(pdf, pagesize=letter)
    y = 750
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, y, "Hybrid Blockchain Wallet")
    y -= 30
    c.setFont("Helvetica", 9)
    for label in ["wallet_address", "public_key", "private_key"]:
        value = data.get(label, "")
        c.setFont("Helvetica-Bold", 10)
        c.drawString(40, y, label.replace("_", " ").title())
        y -= 14
        c.setFont("Courier", 7)
        for line in str(value).splitlines() or [""]:
            c.drawString(40, y, line[:110])
            y -= 10
            if y < 50:
                c.showPage()
                y = 750
        y -= 12
    c.save()
    pdf.seek(0)
    return send_file(pdf, mimetype="application/pdf", as_attachment=True, download_name="wallet.pdf")


@app.route("/api/mempool_status")
def api_mempool_status():
    """Real-time mempool status"""
    pending = blockchain_network.mempool
    threshold = Config.MIN_TRANSACTIONS_PER_BLOCK
    return jsonify({
        "pending_count": len(pending),
        "threshold": threshold,
        "pending_bytes": blockchain_network.get_mempool_size_bytes(),
        "max_bytes": Config.MAX_BLOCK_SIZE_BYTES,
        "ready": blockchain_network.is_batch_ready(),
        "needed": max(0, threshold - len(pending)),
        "transactions": [
            {
                "tx_hash": tx.get("tx_hash", "")[:16] + "...",
                "sender": tx.get("sender", ""),
                "receiver": tx.get("receiver", ""),
                "amount": tx.get("amount", 0),
                "timestamp": tx.get("timestamp", 0),
            }
            for tx in pending
        ]
    })


@app.route("/api/user_balance")
def api_user_balance():
    """Get current user balance"""
    user, error = require_login_json()
    if error:
        return error
    balance = get_user_balance(user["email"])
    return jsonify({"email": user["email"], "balance": balance})


if __name__ == "__main__":
    app.run(host=Config.FLASK_HOST, port=Config.FLASK_PORT, debug=Config.FLASK_DEBUG)