# ============================================================
# lajts/model.py — the four calculations and the latency predictor
#
#   A_s(k,n)  chance that at least k of the n shards are reachable
#   A_a(t,m)  chance that at least t of the m authorities answer
#   A_joint   A_s x A_a   (a read needs both)
#   R_c(t,m)  chance that t or more authorities are compromised
#
# The thesis writes the sums for one shared p. Here every endpoint
# has its own measured p_e, so the sums are evaluated as a
# Poisson-binomial tail. With equal probabilities this is exactly the
# binomial sum in the document.
#
# The formulas assume endpoints fail independently. That is why the
# selector places at most one shard per failure domain.
# ============================================================


def at_least(need: int, probs) -> float:
    """P(at least `need` successes) for independent trials with the given probabilities."""
    probs = list(probs)
    if need <= 0:
        return 1.0
    if need > len(probs):
        return 0.0
    dist = [1.0] + [0.0] * len(probs)        # dist[j] = P(exactly j successes so far)
    for p in probs:
        for j in range(len(probs), 0, -1):
            dist[j] = dist[j] * (1 - p) + dist[j - 1] * p
        dist[0] *= (1 - p)
    return min(1.0, sum(dist[need:]))


def binomial_tail(need: int, n: int, p: float) -> float:
    """sum_{i=need}^{n} C(n,i) p^i (1-p)^(n-i) — the form printed in the thesis."""
    return at_least(need, [p] * n)


def storage_availability(k: int, probs) -> float:
    return at_least(k, probs)


def authority_availability(t: int, probs) -> float:
    return at_least(t, probs)


def compromise_risk(t: int, m: int, q: float) -> float:
    return binomial_tail(t, m, q)


def kth_fastest(times, k: int) -> float:
    """
    The wait for k replies out of several equals the k-th fastest
    reply, not the average. This is the order statistic that makes
    the predictor match a pipeline that stops at the first k replies.
    """
    s = sorted(times)
    if k < 1 or k > len(s):
        return float("inf")
    return s[k - 1]


def shard_time(rtt_s: float, bw_bps: float, ciphertext_bytes: int, k: int) -> float:
    """T_e = RTT_e + (|C| / k) / BW_e. A larger k means smaller shards."""
    return rtt_s + (ciphertext_bytes / k) / max(bw_bps, 1.0)
