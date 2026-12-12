"""Blocs logiques et agrégation du risque à la résolution (v0.6, comble M2 / LOG-07).

Un *bloc* est une composante connexe du graphe formé par les contraintes logiques
et les combos. Il n'existe aucune contrainte entre deux blocs : toute loi jointe de
leurs états est donc admissible tant que chaque bloc respecte ses propres marges.
Conséquences exactes (vérifiées par force brute dans tests/golden) :

* ES_max du portefeuille = somme des ES_max des blocs (couplage comonotone des blocs) ;
* E[L] est additive ; elle donne un plancher valide pour toute ES ;
* ES_min n'est PAS additive : elle n'est publiée que pour un seul bloc actif.
"""
from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import Literal

import numpy as np
from scipy import sparse
from scipy.optimize import linprog

from ._checks import _alpha, _constraint_members, _index, _validate_states, _vector

MAX_BLOCK_SIZE = 16


def _constraint_nodes(item, n: int) -> list[int]:
    if not isinstance(item, (list, tuple)) or not item:
        raise ValueError("contrainte mal formée")
    kind, *args = item
    if kind in ("implies", "excludes"):
        if len(args) != 2:
            raise ValueError(f"{kind} attend exactement deux indices")
        i, j = _index(args[0], n), _index(args[1], n)
        if i == j:
            raise ValueError("une contrainte binaire doit référencer deux marchés distincts")
        return [i, j]
    if kind in ("at_most_one", "at_least_one", "exactly_one"):
        return _constraint_members(args, n)
    raise ValueError(f"contrainte inconnue : {kind}")


def logical_blocks(n: int, constraints=(), combos=()) -> list[tuple[int, ...]]:
    """Composantes connexes (union-find) des marchés liés par contrainte ou combo.

    Chaque marché apparaît dans exactement un bloc ; un marché sans lien forme un bloc
    singleton. Les blocs et leurs membres sont triés : la sortie est déterministe.
    `combos` : ([(market_index, side), ...], qty, cost) comme dans `pnl_by_state`.
    """
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or n < 1:
        raise ValueError("n >= 1 attendu")
    n = int(n)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(nodes: list[int]) -> None:
        roots = [find(x) for x in nodes]
        for r in roots[1:]:
            parent[r] = roots[0]

    for item in constraints:
        union(_constraint_nodes(item, n))
    for combo in combos:
        if len(combo) != 3 or not combo[0]:
            raise ValueError("combo attendu : (combo_legs non vide, qty, cost)")
        union([_index(i, n) for i, _ in combo[0]])
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return sorted(tuple(g) for g in groups.values())


def expected_loss_range(states: np.ndarray, p_yes, loss) -> tuple[float, float]:
    """Bornes de E[L] sur toutes les lois compatibles avec les marges et les états.

    Si le P&L est une somme de jambes simples, les deux bornes coïncident.
    Lève ValueError si les marges sont incompatibles avec les états admissibles.
    """
    from . import validate_risk_state_space
    s = validate_risk_state_space(states)
    k, n = s.shape
    p = _vector("p_yes", p_yes, length=n)
    l = _vector("loss", loss, length=k)
    if ((p < 0) | (p > 1)).any():
        raise ValueError("p_yes dans [0,1]")
    a_eq = sparse.csr_matrix(np.vstack([np.ones(k), s.T]))
    b_eq = np.concatenate([[1.0], p])
    out = []
    for sign in (1.0, -1.0):
        r = linprog(sign * l, A_eq=a_eq, b_eq=b_eq, method="highs")
        if not r.success:
            raise ValueError("marges incohérentes avec les états admissibles")
        out.append(sign * float(r.fun))
    return out[0], out[1]


@dataclass(frozen=True)
class BlockBounds:
    markets: tuple[int, ...]
    n_states: int
    es_min: float | None
    es_max: float | None
    es_min_status: str
    es_max_status: str
    el_min: float | None
    el_max: float | None


@dataclass(frozen=True)
class PortfolioESBounds:
    es_max: float | None
    es_max_status: Literal["computed", "unavailable"]
    es_min: float | None
    es_min_status: Literal["computed", "non_additive_across_blocks", "unavailable"]
    es_floor: float | None  # somme des minima de E[L] : plancher valide de toute ES
    blocks: tuple[BlockBounds, ...]
    elapsed_ms: float


def portfolio_es_bounds(p_yes, legs, *, constraints=(), combos=(), combo_rule="unknown",
                        alpha: float = 0.95, time_budget_s: float = 5.0,
                        max_loss_levels: int = 512) -> PortfolioESBounds:
    """Chaîne complète : blocs → tables de paiement → bornes ES par bloc → agrégation.

    legs : (market_index, side, qty, unit_cost). Les blocs sans position sont ignorés
    (perte nulle) mais leurs marchés restent dans le bloc s'ils portent une contrainte
    avec un marché détenu. Un bloc > 16 marchés rend l'agrégat `unavailable` (jamais
    une somme partielle présentée comme complète).
    """
    # Import local : pnl_by_state / es_bounds vivent dans le noyau, qui importe ce module.
    from . import admissible_state_space, es_bounds, pnl_by_state

    alpha = _alpha(alpha)
    started = perf_counter()
    p = _vector("p_yes", p_yes)
    n = len(p)
    if n == 0 or ((p < 0) | (p > 1)).any():
        raise ValueError("p_yes non vide dans [0,1] attendu")
    legs = [tuple(leg) for leg in legs]
    combos = [tuple(c) for c in combos]
    for leg in legs:
        if len(leg) != 4:
            raise ValueError("une jambe simple doit être (index, side, qty, cost)")
        _index(leg[0], n)
    blocks = logical_blocks(n, constraints, combos)

    held = {int(leg[0]) for leg in legs} | {int(i) for c in combos for i, _ in c[0]}
    active = [b for b in blocks if held & set(b)]
    results: list[BlockBounds] = []
    es_max_total: float | None = 0.0
    floor_total: float | None = 0.0
    for block in active:
        pos = {m: k for k, m in enumerate(block)}
        if len(block) > MAX_BLOCK_SIZE:
            results.append(BlockBounds(block, 0, None, None, "block_too_large",
                                       "block_too_large", None, None))
            es_max_total = floor_total = None
            continue
        local_constraints = []
        for item in constraints:
            nodes = _constraint_nodes(item, n)
            if nodes[0] in pos:
                kind, *args = item
                if kind in ("implies", "excludes"):
                    local_constraints.append((kind, pos[args[0]], pos[args[1]]))
                else:
                    local_constraints.append((kind, [pos[i] for i in args[0]]))
        local_legs = [(pos[int(i)], s, q, c) for i, s, q, c in legs if int(i) in pos]
        local_combos = [([(pos[int(i)], s) for i, s in cl], q, c)
                        for cl, q, c in combos if int(cl[0][0]) in pos]
        state_space = admissible_state_space(len(block), local_constraints)
        states = state_space.states
        loss = -pnl_by_state(states, local_legs, local_combos, combo_rule=combo_rule)
        p_local = p[list(block)]
        remaining = max(0.001, time_budget_s - (perf_counter() - started))
        eb = es_bounds(state_space, p_local, loss, alpha, max_loss_levels=max_loss_levels,
                       time_budget_s=remaining)
        el_lo, el_hi = expected_loss_range(state_space, p_local, loss)
        results.append(BlockBounds(block, len(states), eb.es_min, eb.es_max,
                                   eb.es_min_status, eb.es_max_status, el_lo, el_hi))
        if es_max_total is not None:
            es_max_total = es_max_total + eb.es_max if eb.es_max is not None else None
        if floor_total is not None:
            floor_total += el_lo
    if es_max_total is None:
        max_status = "unavailable"
    else:
        max_status = "computed"
    if len(results) == 0:
        es_min, min_status = 0.0, "computed"
        es_max_total = 0.0 if es_max_total is not None else None
    elif len(results) == 1:
        r = results[0]
        es_min = r.es_min
        min_status = "computed" if r.es_min is not None else "unavailable"
    else:
        es_min, min_status = None, "non_additive_across_blocks"
    return PortfolioESBounds(es_max_total, max_status, es_min, min_status, floor_total,
                             tuple(results), (perf_counter() - started) * 1000)
