"""Scoring de prévisions (spec §5.8, v0.6) : Brier, BSS et rétrécissement.

Les issues peuvent être fractionnaires (règlement 50-50 : o = 0,5), ce qui reste un
score de Brier bien défini ; la puissance de `blocks_needed` suppose, elle, des issues
binaires. `n_eff` doit compter des blocs d'événements indépendants.
"""
from __future__ import annotations

import numpy as np

from ._checks import _vector


def _pair(p, o, weights):
    p = _vector("p", p)
    o = _vector("o", o, length=len(p))
    if len(p) == 0 or ((p < 0) | (p > 1) | (o < 0) | (o > 1)).any():
        raise ValueError("p et o non vides dans [0,1] requis")
    w = np.ones(len(p)) if weights is None else _vector("weights", weights, length=len(p))
    if (w < 0).any() or w.sum() <= 0:
        raise ValueError("poids >= 0 de somme > 0 requis")
    return p, o, w


def brier(p, o, weights=None) -> float:
    """Brier_i = Σ_j a_j (p_ij - o_j)² / Σ_j a_j."""
    p, o, w = _pair(p, o, weights)
    return float(np.sum(w * (p - o) ** 2) / w.sum())


def bss(p_forecast, p_market, o, weights=None) -> float | None:
    """BSS = 1 - Brier_prévision / Brier_marché ; None si le marché est parfait (division par 0)."""
    b_mkt = brier(p_market, o, weights)
    b_f = brier(p_forecast, o, weights)
    if b_mkt <= 1e-15:
        return None
    return 1.0 - b_f / b_mkt


def bss_shrunk(bss_value: float, n_eff: float, n0: float) -> float:
    """BSS_shr = n_eff / (n_eff + n0) × BSS ; n_eff = blocs indépendants, n0 > 0 = a priori."""
    b, n, n0 = float(bss_value), float(n_eff), float(n0)
    if not np.isfinite([b, n, n0]).all() or n < 0 or n0 <= 0:
        raise ValueError("bss fini, n_eff >= 0 et n0 > 0 requis")
    return n / (n + n0) * b
