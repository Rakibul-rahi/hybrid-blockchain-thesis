# ============================================================
# core/directory.py — the public directory of the deployment
#
# testbed_data/public.json is written once at setup. It lists who
# the parties are and their PUBLIC keys: authority profiles (t,m)
# with their TDH2 keys, the storage endpoints with their failure
# domains, the node and the credential issuer.
#
# It contains no secret. Clients, the node and the authorities all
# load the same file.
# ============================================================

import json
import os

from config import (
    Config, filebase_configured, kubo_endpoints,
)
from security import tdh2


class DirectoryError(Exception):
    pass


class Directory:
    def __init__(self, data: dict):
        self.data = data
        self.node = data["node"]
        self.issuer = data["issuer"]
        self.authorities = {a["id"]: a for a in data["authorities"]}
        self.profiles = {p["name"]: p for p in data["profiles"]}
        self._pks = {}

    @staticmethod
    def default_path() -> str:
        return os.path.join(Config.TESTBED_DIR, "public.json")

    @classmethod
    def load(cls, path: str = None) -> "Directory":
        path = path or cls.default_path()
        if not os.path.exists(path):
            raise DirectoryError(
                f"{path} not found. Run:  python -m testbed.setup"
            )
        with open(path, "r", encoding="utf-8") as fh:
            return cls(json.load(fh))

    # ── authority profiles ──────────────────────────────────
    def profile_pk(self, name: str) -> tdh2.PublicKey:
        if name not in self._pks:
            if name not in self.profiles:
                raise DirectoryError(f"unknown authority profile '{name}'")
            self._pks[name] = tdh2.PublicKey.from_json(self.profiles[name]["pk"])
        return self._pks[name]

    def profile_members(self, name: str) -> list:
        """[(authority id, share index, url)] for one profile."""
        return [(aid, self.authorities[aid]["index"], self.authorities[aid]["url"])
                for aid in self.profiles[name]["members"]]

    def profile_for(self, t: int, m: int):
        for p in self.profiles.values():
            if p["t"] == t and p["m"] == m:
                return p["name"]
        return None

    # ── storage endpoints ───────────────────────────────────
    def storage_descriptors(self) -> list:
        """
        Emulated endpoints from the directory plus whichever real
        providers this machine has credentials for. Emulated ones are
        flagged so results from them can be reported separately.
        """
        out = [dict(d) for d in self.data.get("storage", [])]
        if filebase_configured():
            out.append({"id": "filebase", "kind": "filebase", "domain": "filebase",
                        "emulated": False})
        for name, url in kubo_endpoints():
            out.append({"id": name, "kind": "kubo", "domain": name, "url": url,
                        "emulated": False})
        return out
