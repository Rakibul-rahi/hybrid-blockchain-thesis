# ============================================================
# lajts/selector.py — Latency-Aware Joint Threshold Selector
#
# LAJTS answers one question: out of every allowed combination of
# (k, n, t, m), which one gives the fastest read while staying
# available enough, safe enough and cheap enough? It is a search
# over a list, not machine learning.
#
# Decision rule (Revision 3):
#   1. List every (k,n) the endpoint pool allows, at most one shard
#      per failure domain, and pair each with every (t,m) profile.
#   2. Throw away any pair where A_joint < A_min, R_c > R_max or
#      n/k > O_max.
#   3. For each survivor pick the n fastest eligible endpoints and
#      predict the read latency.
#   4. Choose the lowest predicted latency. On a tie, the lower
#      storage overhead.
#   5. Keep one decision per file-size class; recompute when
#      telemetry refreshes. Uploads just read the stored answer.
#
# The same module also implements the baselines the evaluation
# compares against (Part A, strategies S1 to S5). They all run on
# the same pipeline; only the way (k, n, t, m) is chosen differs.
# ============================================================

import json
import os
import time
from dataclasses import asdict, dataclass, field

from lajts import model

AES_BYTES_PER_S = 400e6       # local AES-GCM throughput used for T_AES


@dataclass
class StorageInfo:
    id: str
    domain: str
    p: float                  # chance the endpoint is up
    rtt_s: float
    bw_bps: float             # bytes per second
    up: bool = True
    emulated: bool = False


@dataclass
class AuthorityInfo:
    id: str
    p: float
    time_s: float             # round trip plus the authority's checking time
    up: bool = True


@dataclass
class Profile:
    name: str
    t: int
    m: int
    members: list


@dataclass
class Limits:
    a_min: float
    r_max: float
    o_max: float
    q: float


@dataclass
class Decision:
    k: int
    n: int
    t: int
    m: int
    profile: str
    endpoints: list           # n endpoint ids, fastest first (data shards go first)
    predicted_s: float
    t_shards_s: float
    t_auth_s: float
    a_s: float
    a_a: float
    a_joint: float
    r_c: float
    overhead: float
    feasible: bool
    strategy: str = "lajts"
    reasons: list = field(default_factory=list)

    def key(self) -> str:
        return f"({self.k},{self.n})+({self.t},{self.m})"

    def to_json(self) -> dict:
        d = asdict(self)
        for name in ("predicted_s", "t_shards_s", "t_auth_s"):
            d[name] = round(d[name], 6) if d[name] != float("inf") else None
        for name in ("a_s", "a_a", "a_joint", "r_c", "overhead"):
            d[name] = round(d[name], 8)
        d["config"] = self.key()
        return d


# ── Storage side ────────────────────────────────────────────
def rank_endpoints(storage, size: int, k: int):
    """
    Eligible endpoints for a given k, fastest first, at most one per
    failure domain. An endpoint that failed its last probe is not
    eligible.
    """
    best = {}
    for e in storage:
        if not e.up:
            continue
        t = model.shard_time(e.rtt_s, e.bw_bps, size, k)
        if e.domain not in best or t < best[e.domain][0]:
            best[e.domain] = (t, e)
    return sorted(best.values(), key=lambda item: (item[0], item[1].id))


def storage_option(storage, size: int, k: int, n: int, predictor: str = "kth"):
    """Returns (endpoints, T_shards, A_s) for one (k,n), or None if the pool is too small."""
    ranked = rank_endpoints(storage, size, k)
    if len(ranked) < n:
        return None
    chosen = ranked[:n]
    times = [t for t, _ in chosen]
    if predictor == "avg":
        t_shards = sum(times) / len(times)
    else:
        # The reader asks the k+1 fastest and stops at the k-th reply.
        t_shards = model.kth_fastest(times[:min(k + 1, n)], k)
    a_s = model.storage_availability(k, [e.p for _, e in chosen])
    return [e.id for _, e in chosen], t_shards, a_s


def storage_pairs(storage) -> list:
    """Every (k,n) with n at most the number of live failure domains."""
    domains = len({e.domain for e in storage if e.up})
    return [(k, n) for n in range(2, domains + 1) for k in range(1, n)]


# ── Authority side ──────────────────────────────────────────
def authority_option(authorities, profile: Profile, q: float, predictor: str = "kth"):
    """Returns (T_auth, A_a, R_c) for one (t,m) profile."""
    by_id = {a.id: a for a in authorities}
    members = [by_id[i] for i in profile.members if i in by_id]
    times = [a.time_s if a.up else float("inf") for a in members]
    if predictor == "avg":
        live = [t for t in times if t != float("inf")]
        t_auth = sum(live) / len(live) if len(live) >= profile.t else float("inf")
    else:
        t_auth = model.kth_fastest(times, profile.t)
    a_a = model.authority_availability(profile.t, [a.p for a in members])
    r_c = model.compromise_risk(profile.t, profile.m, q)
    return t_auth, a_a, r_c


# ── Enumerate every configuration ───────────────────────────
def enumerate_configs(storage, authorities, profiles, size: int, limits: Limits,
                      predictor: str = "kth") -> list:
    t_aes = size / AES_BYTES_PER_S
    auth = {p.name: authority_option(authorities, p, limits.q, predictor) for p in profiles}
    out = []
    for k, n in storage_pairs(storage):
        opt = storage_option(storage, size, k, n, predictor)
        if opt is None:
            continue
        endpoints, t_shards, a_s = opt
        for p in profiles:
            t_auth, a_a, r_c = auth[p.name]
            a_joint = a_s * a_a
            overhead = n / k
            reasons = []
            if a_joint < limits.a_min:
                reasons.append("A_joint below A_min")
            if r_c > limits.r_max:
                reasons.append("R_c above R_max")
            if overhead > limits.o_max + 1e-12:
                reasons.append("overhead above O_max")
            if t_auth == float("inf"):
                reasons.append("fewer than t authorities reachable")
            out.append(Decision(
                k=k, n=n, t=p.t, m=p.m, profile=p.name, endpoints=endpoints,
                predicted_s=max(t_shards, t_auth) + t_aes,
                t_shards_s=t_shards, t_auth_s=t_auth,
                a_s=a_s, a_a=a_a, a_joint=a_joint, r_c=r_c, overhead=overhead,
                feasible=not reasons, reasons=reasons,
            ))
    return out


def _rank(d: Decision):
    # Lowest predicted latency; ties go to the lower storage overhead,
    # then to the faster authority side, then to fewer authorities.
    return (round(d.predicted_s, 6), round(d.overhead, 6), round(d.t_auth_s, 6), d.m)


def _best_effort(configs, limits: Limits):
    """Nothing meets every limit: keep the safety limits and maximise availability."""
    pool = [c for c in configs if c.r_c <= limits.r_max and c.overhead <= limits.o_max + 1e-12
            and c.t_auth_s != float("inf")] or configs
    return max(pool, key=lambda c: (c.a_joint, -c.predicted_s)) if pool else None


# ── Strategies ──────────────────────────────────────────────
def select_lajts(storage, authorities, profiles, size, limits, predictor="kth"):
    """S5 (predictor='kth') and S4 (predictor='avg')."""
    configs = enumerate_configs(storage, authorities, profiles, size, limits, predictor)
    feasible = [c for c in configs if c.feasible]
    choice = min(feasible, key=_rank) if feasible else _best_effort(configs, limits)
    if choice is not None:
        choice.strategy = "lajts" if predictor == "kth" else "lajts_avg"
    return choice


def select_fixed(storage, authorities, profiles, size, limits, k, n, profile_name, label):
    """S1 / S2: a fixed configuration, whatever telemetry says."""
    for c in enumerate_configs(storage, authorities, profiles, size, limits):
        if (c.k, c.n, c.profile) == (k, n, profile_name):
            c.strategy = label
            return c
    return None


def select_independent(storage, authorities, profiles, size, limits):
    """
    S3: each side must reach sqrt(A_min) on its own, then each picks
    its own fastest option. This is the key comparison for the word
    "joint" in LAJTS.
    """
    target = limits.a_min ** 0.5
    configs = enumerate_configs(storage, authorities, profiles, size, limits)
    s_ok = [c for c in configs if c.a_s >= target and c.overhead <= limits.o_max + 1e-12]
    a_ok = [c for c in configs if c.a_a >= target and c.r_c <= limits.r_max
            and c.t_auth_s != float("inf")]
    if not s_ok or not a_ok:
        return None
    s_best = min(s_ok, key=lambda c: (round(c.t_shards_s, 6), c.overhead))
    a_best = min(a_ok, key=lambda c: (round(c.t_auth_s, 6), c.m))
    for c in configs:
        if (c.k, c.n, c.profile) == (s_best.k, s_best.n, a_best.profile):
            c.strategy = "independent"
            return c
    return None


def select_authority_first(storage, authorities, profiles, size, limits):
    """Fix the fastest acceptable authority profile first, then fit storage to it."""
    configs = enumerate_configs(storage, authorities, profiles, size, limits)
    a_ok = [c for c in configs if c.r_c <= limits.r_max and c.a_a >= limits.a_min
            and c.t_auth_s != float("inf")]
    if not a_ok:
        return None
    profile = min(a_ok, key=lambda c: (round(c.t_auth_s, 6), c.m)).profile
    pool = [c for c in configs if c.profile == profile and c.feasible]
    if not pool:
        return None
    choice = min(pool, key=lambda c: (round(c.t_shards_s, 6), c.overhead))
    choice.strategy = "authority_first"
    return choice


STRATEGIES = {
    "S1": ("Fixed small (2,3)+(2,3)",
           lambda *a: select_fixed(*a, 2, 3, "2of3", "fixed_small")),
    "S2": ("Fixed cautious (4,8)+(4,7)",
           lambda *a: select_fixed(*a, 4, 8, "4of7", "fixed_cautious")),
    "S3": ("Independent selection", select_independent),
    "S4": ("LAJTS, average predictor",
           lambda *a: select_lajts(*a, predictor="avg")),
    "S5": ("LAJTS as specified", select_lajts),
}


def select(strategy: str, storage, authorities, profiles, size, limits):
    if strategy == "authority_first":
        return select_authority_first(storage, authorities, profiles, size, limits)
    return STRATEGIES[strategy][1](storage, authorities, profiles, size, limits)


# ── Size-class decision cache ───────────────────────────────
class DecisionCache:
    """
    One stored decision per file-size class. Uploads read it; nothing
    is probed during an upload. It is recomputed when telemetry
    refreshes.
    """

    def __init__(self, path: str):
        self.path = path
        self.data = {"computed_at": 0, "classes": {}}
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    self.data = json.load(fh)
            except (OSError, ValueError):
                pass

    def recompute(self, storage, authorities, profiles, size_classes, limits,
                  strategy: str = "S5") -> dict:
        classes = {}
        for name, _upper, representative in size_classes:
            d = select(strategy, storage, authorities, profiles, representative, limits)
            if d is not None:
                entry = d.to_json()
                entry["representative_bytes"] = representative
                classes[name] = entry
        self.data = {"computed_at": time.time(), "strategy": strategy, "classes": classes}
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=1)
        os.replace(tmp, self.path)
        return self.data

    def get(self, size_class_name: str):
        return self.data.get("classes", {}).get(size_class_name)

    def empty(self) -> bool:
        return not self.data.get("classes")
