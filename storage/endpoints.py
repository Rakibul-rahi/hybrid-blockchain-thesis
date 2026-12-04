# ============================================================
# storage/endpoints.py — one interface for every storage endpoint
#
# A shard is addressed by its CID on every endpoint:
#
#   put(cid, data)        store one object
#   get(cid, cancel=...)  fetch it (streamed, so a hedged request
#                         that lost the race can be cancelled);
#                         timing={} receives the time to first byte
#   ping()                round-trip time of a tiny request
#
# Kinds:
#   emulated  a local server with injected delay, bandwidth and loss
#             (storage/emulated_endpoint.py) — results from these are
#             labelled "emulated" in the evaluation
#   filebase  hosted IPFS, S3-compatible API
#   kubo      an IPFS node you run yourself: the local node started by
#             testbed/kubo.py, plus any listed in KUBO_ENDPOINTS
#
# Every adapter keeps its connection open and reuses it, so a request
# does not pay a new TCP/TLS handshake. `reuse=False` turns that off
# for the Part B ablation that measures what connection reuse buys.
# ============================================================

import json
import threading
import time

import requests
from requests.adapters import HTTPAdapter

from config import Config

_CHUNK = 64 * 1024


class EndpointError(Exception):
    pass


class Cancelled(EndpointError):
    pass


def _first_byte(timing, started):
    """Record when the response headers arrived (time to first byte)."""
    if timing is not None and started is not None:
        timing["ttfb_s"] = time.perf_counter() - started


def _new_session() -> requests.Session:
    s = requests.Session()
    adapter = HTTPAdapter(pool_connections=4, pool_maxsize=16, max_retries=0)
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    return s


class StorageEndpoint:
    kind = "abstract"

    def __init__(self, desc: dict, reuse: bool = True):
        self.id = desc["id"]
        self.domain = desc.get("domain", desc["id"])
        self.emulated = bool(desc.get("emulated", False))
        self.desc = desc
        self.reuse = reuse
        self._session = _new_session()

    def session(self) -> requests.Session:
        return self._session if self.reuse else _new_session()

    def _release(self, s):
        if not self.reuse:
            s.close()

    def _read_stream(self, resp, cancel) -> bytes:
        parts = []
        try:
            for chunk in resp.iter_content(_CHUNK):
                if cancel is not None and cancel.is_set():
                    raise Cancelled(f"{self.id}: cancelled")
                parts.append(chunk)
        finally:
            resp.close()
        return b"".join(parts)

    def put(self, cid: str, data: bytes, timeout: float = None) -> None:
        raise NotImplementedError

    def get(self, cid: str, timeout: float = None, cancel: threading.Event = None,
            timing: dict = None) -> bytes:
        raise NotImplementedError

    def ping(self, timeout: float = 5.0) -> float:
        raise NotImplementedError

    def provider_cid(self, cid: str, timeout: float = None) -> str:
        """
        Ask the provider which CID it holds for this object. Only used
        by the Part B ablation that models 'upload, then wait for the
        provider's CID' instead of computing the CID locally.
        """
        return cid


# ── Emulated endpoint ───────────────────────────────────────
class EmulatedEndpoint(StorageEndpoint):
    kind = "emulated"

    def __init__(self, desc, reuse=True):
        super().__init__(desc, reuse)
        self.base = desc["url"].rstrip("/")

    def put(self, cid, data, timeout=None):
        s = self.session()
        try:
            r = s.put(f"{self.base}/shard/{cid}", data=data,
                      headers={"Content-Type": "application/octet-stream"},
                      timeout=timeout or Config.REQUEST_TIMEOUT)
            if r.status_code != 200:
                raise EndpointError(f"{self.id}: PUT HTTP {r.status_code}")
        except requests.RequestException as exc:
            raise EndpointError(f"{self.id}: {type(exc).__name__}")
        finally:
            self._release(s)

    def get(self, cid, timeout=None, cancel=None, timing=None):
        started = time.perf_counter()
        s = self.session()
        try:
            r = s.get(f"{self.base}/shard/{cid}", stream=True,
                      timeout=timeout or Config.REQUEST_TIMEOUT)
            if r.status_code != 200:
                r.close()
                raise EndpointError(f"{self.id}: GET HTTP {r.status_code}")
            _first_byte(timing, started)
            return self._read_stream(r, cancel)
        except requests.RequestException as exc:
            raise EndpointError(f"{self.id}: {type(exc).__name__}")
        finally:
            self._release(s)

    def ping(self, timeout=5.0):
        s = self.session()
        try:
            start = time.perf_counter()
            r = s.get(f"{self.base}/health", timeout=timeout)
            if r.status_code != 200:
                raise EndpointError(f"{self.id}: health HTTP {r.status_code}")
            return time.perf_counter() - start
        except requests.RequestException as exc:
            raise EndpointError(f"{self.id}: {type(exc).__name__}")
        finally:
            self._release(s)

    def provider_cid(self, cid, timeout=None):
        s = self.session()
        try:
            r = s.get(f"{self.base}/stat/{cid}", timeout=timeout or Config.REQUEST_TIMEOUT)
            if r.status_code != 200:
                raise EndpointError(f"{self.id}: stat HTTP {r.status_code}")
            return r.json().get("cid", "")
        except requests.RequestException as exc:
            raise EndpointError(f"{self.id}: {type(exc).__name__}")
        finally:
            self._release(s)


# ── Filebase (S3-compatible) ────────────────────────────────
class FilebaseEndpoint(StorageEndpoint):
    """
    Objects are stored under their CID as the S3 key, in ONE bucket:
    file shards and batches alike. The owner's machine reads through
    the authenticated S3 API; a reader without the account's
    credentials falls back to the public IPFS gateway.

    If the old batch bucket of the two-bucket layout is still set in
    .env, an object missing from the main bucket is looked up there
    too, so batches anchored before the change stay readable.
    """
    kind = "filebase"
    GATEWAY = "https://ipfs.filebase.io/ipfs/"

    def __init__(self, desc, reuse=True):
        super().__init__(desc, reuse)
        self._creds = (Config.FILEBASE_ACCESS_KEY, Config.FILEBASE_SECRET_KEY)
        self.bucket = Config.FILEBASE_BUCKET
        self._client = None
        self._legacy = None
        self._lock = threading.Lock()

    def _s3(self):
        if not all(self._creds) or not self.bucket:
            return None
        if not self.reuse:
            return self._make_client(*self._creds)
        with self._lock:
            if self._client is None:
                self._client = self._make_client(*self._creds)
            return self._client

    def _legacy_s3(self):
        from config import filebase_legacy_configured
        if not filebase_legacy_configured():
            return None
        with self._lock:
            if self._legacy is None:
                self._legacy = self._make_client(Config.FILEBASE_LEGACY_ACCESS_KEY,
                                                 Config.FILEBASE_LEGACY_SECRET_KEY)
            return self._legacy

    @staticmethod
    def _make_client(access_key, secret_key):
        import boto3
        from botocore.config import Config as BotoConfig
        return boto3.client(
            "s3", endpoint_url=Config.FILEBASE_ENDPOINT,
            aws_access_key_id=access_key, aws_secret_access_key=secret_key,
            config=BotoConfig(retries={"max_attempts": 1}, max_pool_connections=16,
                              connect_timeout=10, read_timeout=Config.REQUEST_TIMEOUT),
        )

    @staticmethod
    def _is_missing(exc) -> bool:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        return code in ("NoSuchKey", "404", "NotFound")

    def put(self, cid, data, timeout=None):
        client = self._s3()
        if client is None:
            raise EndpointError("filebase: no credentials configured")
        try:
            client.put_object(Bucket=self.bucket, Key=cid, Body=data,
                              ContentType="application/octet-stream")
        except Exception as exc:
            raise EndpointError(f"filebase: {type(exc).__name__}: {str(exc)[:120]}")

    def get(self, cid, timeout=None, cancel=None, timing=None):
        started = time.perf_counter()
        client = self._s3()
        if client is None:
            return self._gateway_get(cid, timeout, cancel, timing, started)
        try:
            try:
                body = client.get_object(Bucket=self.bucket, Key=cid)["Body"]
            except Exception as exc:
                legacy = self._legacy_s3() if self._is_missing(exc) else None
                if legacy is None:
                    raise
                body = legacy.get_object(Bucket=Config.FILEBASE_LEGACY_BUCKET, Key=cid)["Body"]
            _first_byte(timing, started)
            parts = []
            try:
                for chunk in body.iter_chunks(_CHUNK):
                    if cancel is not None and cancel.is_set():
                        raise Cancelled("filebase: cancelled")
                    parts.append(chunk)
            finally:
                body.close()
            return b"".join(parts)
        except EndpointError:
            raise
        except Exception as exc:
            raise EndpointError(f"filebase: {type(exc).__name__}: {str(exc)[:120]}")

    def _gateway_get(self, cid, timeout, cancel, timing=None, started=None):
        s = self.session()
        try:
            r = s.get(self.GATEWAY + cid, stream=True, timeout=timeout or Config.REQUEST_TIMEOUT)
            if r.status_code != 200:
                r.close()
                raise EndpointError(f"filebase gateway: HTTP {r.status_code}")
            _first_byte(timing, started)
            return self._read_stream(r, cancel)
        except requests.RequestException as exc:
            raise EndpointError(f"filebase gateway: {type(exc).__name__}")
        finally:
            self._release(s)

    def ping(self, timeout=5.0):
        client = self._s3()
        start = time.perf_counter()
        try:
            if client is None:
                self.session().head(self.GATEWAY, timeout=timeout)
            else:
                client.head_bucket(Bucket=self.bucket)
        except Exception as exc:
            raise EndpointError(f"filebase: {type(exc).__name__}")
        return time.perf_counter() - start

    def provider_cid(self, cid, timeout=None):
        client = self._s3()
        if client is None:
            return cid
        for _ in range(10):
            head = client.head_object(Bucket=self.bucket, Key=cid)
            found = head.get("ResponseMetadata", {}).get("HTTPHeaders", {}).get("x-amz-meta-cid")
            if found:
                return found
            time.sleep(0.5)
        return ""


# ── Kubo (self-hosted IPFS node) ────────────────────────────
class KuboEndpoint(StorageEndpoint):
    kind = "kubo"

    def __init__(self, desc, reuse=True):
        super().__init__(desc, reuse)
        self.api = desc["url"].rstrip("/")

    def put(self, cid, data, timeout=None):
        s = self.session()
        try:
            r = s.post(f"{self.api}/api/v0/add",
                       params={"cid-version": 0, "pin": "true", "quieter": "true"},
                       files={"file": (cid, data, "application/octet-stream")},
                       timeout=timeout or Config.REQUEST_TIMEOUT)
            if r.status_code != 200:
                raise EndpointError(f"{self.id}: add HTTP {r.status_code}")
            got = json.loads(r.text.strip().splitlines()[-1]).get("Hash", "")
            if got != cid:
                raise EndpointError(f"{self.id}: CID mismatch (local {cid[:12]}, node {got[:12]})")
        except requests.RequestException as exc:
            raise EndpointError(f"{self.id}: {type(exc).__name__}")
        finally:
            self._release(s)

    def get(self, cid, timeout=None, cancel=None, timing=None):
        started = time.perf_counter()
        s = self.session()
        try:
            r = s.post(f"{self.api}/api/v0/cat", params={"arg": cid}, stream=True,
                       timeout=timeout or Config.REQUEST_TIMEOUT)
            if r.status_code != 200:
                r.close()
                raise EndpointError(f"{self.id}: cat HTTP {r.status_code}")
            _first_byte(timing, started)
            return self._read_stream(r, cancel)
        except requests.RequestException as exc:
            raise EndpointError(f"{self.id}: {type(exc).__name__}")
        finally:
            self._release(s)

    def ping(self, timeout=5.0):
        s = self.session()
        try:
            start = time.perf_counter()
            r = s.post(f"{self.api}/api/v0/version", timeout=timeout)
            if r.status_code != 200:
                raise EndpointError(f"{self.id}: version HTTP {r.status_code}")
            return time.perf_counter() - start
        except requests.RequestException as exc:
            raise EndpointError(f"{self.id}: {type(exc).__name__}")
        finally:
            self._release(s)


_KINDS = {
    "emulated": EmulatedEndpoint,
    "filebase": FilebaseEndpoint,
    "kubo": KuboEndpoint,
}


def build_endpoint(desc: dict, reuse: bool = True) -> StorageEndpoint:
    try:
        return _KINDS[desc["kind"]](desc, reuse=reuse)
    except KeyError:
        raise EndpointError(f"unknown endpoint kind '{desc.get('kind')}'")


class EndpointPool:
    """Every storage endpoint this party can reach, by id."""

    def __init__(self, descriptors, reuse: bool = True):
        self.endpoints = {d["id"]: build_endpoint(d, reuse) for d in descriptors}

    def __getitem__(self, endpoint_id: str) -> StorageEndpoint:
        try:
            return self.endpoints[endpoint_id]
        except KeyError:
            raise EndpointError(f"endpoint '{endpoint_id}' is not in this machine's directory")

    def __contains__(self, endpoint_id):
        return endpoint_id in self.endpoints

    def all(self) -> list:
        return list(self.endpoints.values())


def batch_replicas(pool: EndpointPool, count: int) -> list:
    """
    Where the node stores batch objects. Batches are tiny, so they get
    plain full replication, one copy per failure domain: real
    providers first, then emulated ones.
    """
    targets, domains = [], set()
    ordered = sorted(pool.all(), key=lambda e: (e.emulated, e.id))
    for ep in ordered:
        if len(targets) >= count:
            break
        if ep.domain not in domains:
            targets.append(ep)
            domains.add(ep.domain)
    return targets
