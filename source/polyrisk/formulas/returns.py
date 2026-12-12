"""Rendement sur capital immobilisé (spec §5.10, v0.6).

Toujours du côté acheté ; le coût est celui du token acheté, frais taker inclus.
L'annualisation simple n'est publiée qu'au-delà d'une durée minimale (7 jours,
paramètre à valider) car elle explose sur les horizons courts.
"""
from __future__ import annotations

import numpy as np


def unit_cost(vwap_ask: float, fee_rate: float) -> float:
    """c_s = VWAP_ask + taux × p_exec × (1 - p_exec), avec p_exec = VWAP_ask."""
    p, r = float(vwap_ask), float(fee_rate)
    if not np.isfinite([p, r]).all() or not 0 < p < 1 or r < 0:
        raise ValueError("vwap_ask dans ]0,1[ et taux >= 0 requis")
    return p + r * p * (1.0 - p)


def _cost(c: float) -> float:
    c = float(c)
    if not np.isfinite(c) or not 0 < c < 1:
        raise ValueError("coût unitaire dans ]0,1[ requis")
    return c


def expected_return(p_win: float, cost: float) -> float:
    """r_espéré_période = p_s / c_s - 1."""
    p = float(p_win)
    if not np.isfinite(p) or not 0 <= p <= 1:
        raise ValueError("p_win dans [0,1] requis")
    return p / _cost(cost) - 1.0


def return_if_win(cost: float) -> float:
    """r_si_gagne = 1 / c_s - 1."""
    return 1.0 / _cost(cost) - 1.0


def annualised_return(period_return: float, days: float, *, min_days: float = 7.0) -> float | None:
    """r_annualisé = r_période × 365 / jours (simple, non composé) ; None sous min_days."""
    r, d, m = float(period_return), float(days), float(min_days)
    if not np.isfinite([r, d, m]).all() or d <= 0 or m <= 0:
        raise ValueError("period_return fini, days > 0 et min_days > 0 requis")
    if d < m:
        return None
    return r * 365.0 / d
