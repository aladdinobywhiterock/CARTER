"""Liquidité de sortie et valeur de liquidation (spec §5.11, v0.6).

Le carnet est une photographie : la profondeur instantanée ne garantit pas la
liquidité future. Carnet vide, périmé ou croisé => `unavailable`, jamais un zéro.
Les sorties sans carnet (fusion YES+NO, conversion neg_risk) sont chiffrées à part
par `merge_pair_value` ; POLYRISK ne les exécute pas.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence

import numpy as np

from ._checks import _vector

PARTIAL_FLAG = "exit_partial"
VERY_ILLIQUID_FLAG = "exit_very_illiquid"


def _levels(name: str, levels) -> np.ndarray:
    arr = np.asarray(levels, dtype=float)
    if arr.size == 0:
        return arr.reshape(0, 2)
    if arr.ndim != 2 or arr.shape[1] != 2 or not np.isfinite(arr).all():
        raise ValueError(f"{name} : liste de (prix, taille) finis attendue")
    if ((arr[:, 0] < 0) | (arr[:, 0] > 1)).any() or (arr[:, 1] < 0).any():
        raise ValueError(f"{name} : prix dans [0,1] et tailles >= 0 attendus")
    return arr[arr[:, 1] > 0]


def book_status(bids, asks=None, *, age_s: float | None = None,
                max_age_s: float | None = None) -> Literal["ok", "empty", "stale", "crossed"]:
    """Contrôle de validité du carnet avant tout calcul."""
    b = _levels("bids", bids)
    if len(b) == 0:
        return "empty"
    if max_age_s is not None:
        if age_s is None or not np.isfinite(age_s) or age_s < 0:
            return "stale"  # âge inconnu avec un seuil exigé : jamais un feu vert implicite
        if age_s > max_age_s:
            return "stale"
    if asks is not None:
        a = _levels("asks", asks)
        if len(a) and b[:, 0].max() >= a[:, 0].min():
            return "crossed"
    return "ok"


@dataclass(frozen=True)
class ExitValue:
    status: Literal["ok", "partial", "unavailable"]
    reason: str | None
    quantity: float
    executable_quantity: float
    executable_fraction: float | None
    vwap_sell: float | None
    gross_proceeds: float | None
    fees: float | None
    net_proceeds: float | None
    slippage: float | None  # (mid - VWAP) / mid, sur la part exécutable
    flags: tuple[str, ...]


def liquidation_value(bids, quantity: float, *, mid: float, fee_rate: float = 0.0,
                      max_slippage: float = 0.05, asks=None, age_s: float | None = None,
                      max_age_s: float | None = None) -> ExitValue:
    """Parcourt les bids du token détenu, du meilleur au pire prix.

    Seuls les niveaux dont le slippage individuel (mid - prix)/mid <= max_slippage
    sont exécutables. Frais taker par niveau : taille × taux × p × (1-p).
    Drapeaux : `exit_partial` (< 100 % exécutable), `exit_very_illiquid` (< 10 %).
    """
    q = float(quantity)
    mid = float(mid)
    if not np.isfinite(q) or q < 0 or not np.isfinite(mid) or not 0 < mid < 1:
        raise ValueError("quantity >= 0 et mid dans ]0,1[ requis")
    if not np.isfinite(fee_rate) or fee_rate < 0 or not np.isfinite(max_slippage) or max_slippage < 0:
        raise ValueError("fee_rate >= 0 et max_slippage >= 0 requis")
    status = book_status(bids, asks, age_s=age_s, max_age_s=max_age_s)
    if status != "ok":
        return ExitValue("unavailable", f"book_{status}", q, 0.0, None, None, None, None, None, None, ())
    if q == 0:
        return ExitValue("ok", None, 0.0, 0.0, 1.0, None, 0.0, 0.0, 0.0, None, ())
    b = _levels("bids", bids)
    b = b[np.argsort(-b[:, 0], kind="stable")]
    ok = (mid - b[:, 0]) / mid <= max_slippage + 1e-12
    b = b[ok]
    remaining, proceeds, fees, filled = q, 0.0, 0.0, 0.0
    for price, size in b:
        take = min(size, remaining)
        proceeds += take * price
        fees += take * fee_rate * price * (1.0 - price)
        filled += take
        remaining -= take
        if remaining <= 1e-15:
            break
    fraction = filled / q
    flags = []
    if fraction < 1.0 - 1e-12:
        flags.append(PARTIAL_FLAG)
    if fraction < 0.10:
        flags.append(VERY_ILLIQUID_FLAG)
    vwap = proceeds / filled if filled > 0 else None
    slip = (mid - vwap) / mid if vwap is not None else None
    return ExitValue("partial" if flags else "ok", None, q, float(filled), float(fraction), vwap,
                     float(proceeds), float(fees), float(proceeds - fees), slip, tuple(flags))


def depth_at_slippage(bids, mid: float, max_slippage: float) -> float:
    """Quantité vendable en ne touchant que des niveaux de slippage <= max_slippage."""
    mid = float(mid)
    if not np.isfinite(mid) or not 0 < mid < 1 or not np.isfinite(max_slippage) or max_slippage < 0:
        raise ValueError("mid dans ]0,1[ et max_slippage >= 0 requis")
    b = _levels("bids", bids)
    return float(b[(mid - b[:, 0]) / mid <= max_slippage + 1e-12, 1].sum()) if len(b) else 0.0


def days_to_liquidate(quantity: float, median_daily_volume: float, participation_max: float) -> float | None:
    """DDL = Q / (volume journalier médian × participation max). None si volume nul."""
    q, v, part = float(quantity), float(median_daily_volume), float(participation_max)
    if not np.isfinite([q, v, part]).all() or q < 0 or v < 0 or not 0 < part <= 1:
        raise ValueError("quantity >= 0, volume >= 0, participation dans ]0,1] requis")
    if v == 0:
        return None
    return q / (v * part)


def merge_pair_value(qty_yes: float, qty_no: float) -> float:
    """Valeur de fusion YES+NO : chaque paire se rembourse à 1 sans carnet.

    Chiffre seulement ; l'exécution (frais de gaz, délai) n'est pas modélisée.
    """
    a, b = float(qty_yes), float(qty_no)
    if not np.isfinite([a, b]).all() or a < 0 or b < 0:
        raise ValueError("quantités >= 0 requises")
    return min(a, b)
