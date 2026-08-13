# ============================================================
# storage/replication_manager.py
#
# Multi-provider replication layer for the hybrid off-chain
# storage architecture.
#
# Upload path:
#   1. Bytes are uploaded ONCE to Filebase (primary) -> CID
#   2. Pinata is asked to pin that CID  (pin-by-hash, no re-upload)
#   3. Local Kubo node is asked to pin that CID (no re-upload)
#
# All three replicas sit behind the SAME CID, so the on-chain
# record never changes. Replication is by CID, never by
# re-upload, to avoid divergent CIDs from different chunkers.
# ============================================================

import threading
import time

import requests

from config import Config


class ReplicationManager:
    """
    Wraps the primary FilebaseUploader and fans the returned CID
    out to secondary pinning providers (Pinata + local IPFS node).

    Policies:
      - "eventual" (default): return as soon as Filebase confirms;
        secondary pins happen in a background thread.
      - "strict":  block until at least `min_replicas` providers
        confirm the pin (or timeout).
    """

    PINATA_API = "https://api.pinata.cloud"

    def __init__(self, filebase_uploader, policy: str = "eventual",
                 min_replicas: int = 2, strict_timeout_s: int = 120):
        self.filebase = filebase_uploader
        self.policy = policy
        self.min_replicas = min_replicas
        self.strict_timeout_s = strict_timeout_s

        # Set these in config.py / .env — never hardcode.
        self.pinata_jwt = getattr(Config, "PINATA_JWT", "") or ""
        self.kubo_api = getattr(Config, "KUBO_API_URL", "") or "http://127.0.0.1:5001"

        # cid -> {"filebase": bool, "pinata": bool, "self_node": bool}
        self.pin_status = {}
        self._lock = threading.Lock()

    # ── Public entry point ────────────────────────────────
    def upload_and_replicate(self, data: bytes, key: str,
                             bucket_type: str = "asset") -> str:
        """
        Upload bytes once to Filebase, then replicate the CID.
        Returns the CID (same value the caller previously got
        from storage_gateway.upload_data).
        """
        cid = self.filebase.upload_data(data, key, bucket_type=bucket_type)

        with self._lock:
            self.pin_status[cid] = {
                "filebase": True, "pinata": False, "self_node": False,
                "created": time.time(),
            }

        if self.policy == "strict":
            self._replicate(cid, key)
            self._wait_for_replicas(cid)
        else:
            t = threading.Thread(target=self._replicate, args=(cid, key),
                                 daemon=True)
            t.start()

        return cid

    # ── Secondary pinning ─────────────────────────────────
    def _replicate(self, cid: str, key: str):
        self._pin_pinata(cid, key)
        self._pin_self_node(cid)

    def _pin_pinata(self, cid: str, key: str):
        if not self.pinata_jwt:
            return
        try:
            resp = requests.post(
                f"{self.PINATA_API}/pinning/pinByHash",
                headers={"Authorization": f"Bearer {self.pinata_jwt}"},
                json={"hashToPin": cid, "pinataMetadata": {"name": key}},
                timeout=30,
            )
            if resp.ok:
                # pinByHash is async on Pinata's side; poll the job.
                self._poll_pinata_job(cid)
        except requests.RequestException:
            pass  # background verifier will retry

    def _poll_pinata_job(self, cid: str, attempts: int = 12, delay_s: int = 10):
        for _ in range(attempts):
            try:
                resp = requests.get(
                    f"{self.PINATA_API}/pinning/pinJobs",
                    headers={"Authorization": f"Bearer {self.pinata_jwt}"},
                    params={"ipfs_pin_hash": cid},
                    timeout=15,
                )
                rows = resp.json().get("rows", [])
                # Job disappears from the queue once pinned, or its
                # status becomes 'pinned' depending on API version.
                if not rows or rows[0].get("status") in ("pinned",):
                    with self._lock:
                        if cid in self.pin_status:
                            self.pin_status[cid]["pinata"] = True
                    return
            except requests.RequestException:
                pass
            time.sleep(delay_s)

    def _pin_self_node(self, cid: str):
        try:
            resp = requests.post(
                f"{self.kubo_api}/api/v0/pin/add",
                params={"arg": cid},
                timeout=180,  # node must fetch content over IPFS first
            )
            if resp.ok:
                with self._lock:
                    if cid in self.pin_status:
                        self.pin_status[cid]["self_node"] = True
        except requests.RequestException:
            pass

    def _wait_for_replicas(self, cid: str):
        deadline = time.time() + self.strict_timeout_s
        while time.time() < deadline:
            if self.replica_count(cid) >= self.min_replicas:
                return
            time.sleep(2)
        raise RuntimeError(
            f"Replication policy not met for {cid}: "
            f"{self.replica_count(cid)}/{self.min_replicas} replicas"
        )

    # ── Status / self-healing ─────────────────────────────
    def replica_count(self, cid: str) -> int:
        with self._lock:
            st = self.pin_status.get(cid, {})
        return sum(1 for k in ("filebase", "pinata", "self_node") if st.get(k))

    def verify_and_heal(self):
        """
        Re-check every tracked CID and retry any missing secondary
        pin. Call periodically (e.g. from a scheduler thread) —
        this is the self-healing behaviour to report in the thesis.
        """
        with self._lock:
            cids = list(self.pin_status.keys())
        for cid in cids:
            st = self.pin_status.get(cid, {})
            if not st.get("pinata"):
                self._pin_pinata(cid, cid)
            if not st.get("self_node"):
                self._pin_self_node(cid)

    # ── Redundant retrieval (gateway failover) ────────────
    def retrieve(self, cid: str) -> bytes:
        """
        Try each gateway in order; first success wins. The caller
        should verify the bytes against the CID / stored file_hash.
        """
        gateways = [
            f"https://ipfs.filebase.io/ipfs/{cid}",
            f"https://gateway.pinata.cloud/ipfs/{cid}",
            f"{getattr(Config, 'SELF_GATEWAY_URL', 'http://127.0.0.1:8080')}/ipfs/{cid}",
        ]
        last_err = None
        for url in gateways:
            try:
                resp = requests.get(url, timeout=60)
                if resp.ok:
                    return resp.content
                last_err = f"{url} -> HTTP {resp.status_code}"
            except requests.RequestException as exc:
                last_err = f"{url} -> {exc}"
        raise RuntimeError(f"All gateways failed for {cid}: {last_err}")