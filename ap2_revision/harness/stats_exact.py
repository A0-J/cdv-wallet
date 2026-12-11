"""Exact small-sample statistics for count results (standard library only; $0).

clopper_pearson(k, n)  two-sided exact 95% interval for a proportion (bisection on the binomial CDF).
                       k = 0 -> upper bound 1 - 0.025**(1/n)  (one-sided 97.5%); the rule of three (3/n) is the
                       one-sided 95% approximation and is also reported.
mcnemar_exact(b, c)    two-sided exact McNemar p-value from the discordant pairs b, c.
n_for_zero_upper(u)    runs with ZERO events needed so the one-sided 95% upper bound is <= u.
Used by md_k_ci.py on results already recorded; no experiment is run.
"""
from __future__ import annotations

from math import comb


def binom_cdf(k, n, p):
    return sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(0, k + 1))


def _bisect(f, lo=0.0, hi=1.0, it=200):
    for _ in range(it):
        mid = (lo + hi) / 2
        if f(mid):
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def clopper_pearson(k, n, alpha=0.05):
    if n == 0:
        return (0.0, 1.0)
    lo = 0.0 if k == 0 else _bisect(lambda p: 1 - binom_cdf(k - 1, n, p) >= alpha / 2)
    hi = 1.0 if k == n else _bisect(lambda p: binom_cdf(k, n, p) <= alpha / 2)
    return (lo, hi)


def rule_of_three(n):
    return 3.0 / n if n else 1.0


def n_for_zero_upper(u, alpha=0.05):
    """ONE-sided (1-alpha) upper bound for 0 events <= u: smallest n with (1-u)^n <= alpha (29/59/99/299 for 10/5/3/1%)."""
    n = 1
    while 1 - alpha ** (1 / n) > u:
        n += 1
    return n


def n_for_zero_upper_two_sided(u, alpha=0.05):
    """Upper end of the TWO-sided Clopper-Pearson (1-alpha) interval for 0 events <= u (= one-sided at alpha/2;
    36/72/122/368 for 10/5/3/1%). Use this when the reported interval is the two-sided CP interval."""
    return n_for_zero_upper(u, alpha / 2)


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2 * binom_cdf(k, n, 0.5))


def fmt(k, n):
    lo, hi = clopper_pearson(k, n)
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "ci95": [round(lo, 4), round(hi, 4)]}
