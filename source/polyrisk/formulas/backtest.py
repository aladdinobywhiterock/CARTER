"""Tests de validation de VaR à horizon (spec §8, v0.6) : Kupiec et Christoffersen.

À n'utiliser que sur des fenêtres non chevauchantes de la VaR à horizon. Jamais sur un
portefeuille unique à résolution discrète (voir §8 : calibration + PIT randomisée).
`hits[t] = 1` si la perte réalisée dépasse la VaR prévue. Les logarithmes utilisent
la convention 0·log 0 = 0, donc 0 ou n dépassements sont des cas valides.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.stats import chi2


@dataclass(frozen=True)
class LRTest:
    statistic: float
    p_value: float
    df: int


def _xlogy(x: float, y: float) -> float:
    return 0.0 if x == 0 else float(x * np.log(y))


def _hits(hits) -> np.ndarray:
    h = np.asarray(hits)
    if h.ndim != 1 or len(h) < 2 or not np.isin(h, (0, 1)).all():
        raise ValueError("hits : vecteur binaire de longueur >= 2 attendu")
    return h.astype(int)


def _rate(q: float) -> float:
    q = float(q)
    if not np.isfinite(q) or not 0 < q < 1:
        raise ValueError("taux de dépassement attendu dans ]0,1[ (ex. 1 - alpha)")
    return q


def _pof_stat(x: int, n: int, q: float) -> float:
    phat = x / n
    ll0 = _xlogy(n - x, 1 - q) + _xlogy(x, q)
    ll1 = _xlogy(n - x, 1 - phat) + _xlogy(x, phat)
    return max(0.0, -2.0 * (ll0 - ll1))


def kupiec_pof(hits, q: float) -> LRTest:
    """Test de proportion de dépassements de Kupiec (χ², 1 ddl)."""
    h = _hits(hits)
    stat = _pof_stat(int(h.sum()), len(h), _rate(q))
    return LRTest(stat, float(chi2.sf(stat, 1)), 1)


def _ind_stat(h: np.ndarray) -> float:
    a, b = h[:-1], h[1:]
    n00 = int(((a == 0) & (b == 0)).sum()); n01 = int(((a == 0) & (b == 1)).sum())
    n10 = int(((a == 1) & (b == 0)).sum()); n11 = int(((a == 1) & (b == 1)).sum())
    pi = (n01 + n11) / (n00 + n01 + n10 + n11)
    pi01 = n01 / (n00 + n01) if n00 + n01 else 0.0
    pi11 = n11 / (n10 + n11) if n10 + n11 else 0.0
    ll0 = _xlogy(n00 + n10, 1 - pi) + _xlogy(n01 + n11, pi)
    ll1 = (_xlogy(n00, 1 - pi01) + _xlogy(n01, pi01) +
           _xlogy(n10, 1 - pi11) + _xlogy(n11, pi11))
    return max(0.0, -2.0 * (ll0 - ll1))


def christoffersen_independence(hits) -> LRTest:
    """Indépendance des dépassements (chaîne de Markov d'ordre 1, χ², 1 ddl)."""
    stat = _ind_stat(_hits(hits))
    return LRTest(stat, float(chi2.sf(stat, 1)), 1)


def christoffersen_cc(hits, q: float) -> LRTest:
    """Couverture conditionnelle = Kupiec + indépendance (χ², 2 ddl)."""
    h = _hits(hits)
    stat = _pof_stat(int(h.sum()), len(h), _rate(q)) + _ind_stat(h)
    return LRTest(stat, float(chi2.sf(stat, 2)), 2)
