"""Noyau mathématique POLYRISK v0.6 (patch v0.5 ; corrections marquées « v0.6 F-nn »).

Ce module est volontairement pur : aucune entrée/sortie, aucun réseau, aucune base,
aucun LLM, aucune clé ni opération de signature. Les fonctions refusent les entrées
incohérentes plutôt que de retourner un risque nul ou un chiffre partiel implicite.

Convention : side=+1 pour YES détenu, side=-1 pour NO détenu ; les quantités sont >= 0.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import ceil
from time import perf_counter
from typing import Iterable, Iterator, Literal, Mapping, Sequence
import itertools
import hashlib
import json

import numpy as np
from scipy import sparse
from scipy.integrate import quad
from scipy.optimize import brentq, linprog, minimize_scalar
from scipy.special import expit, logit
from scipy.stats import norm

from ._checks import (TOL, _alpha, _check_corr, _constraint_members, _index, _side,  # noqa: F401  v0.6 F-05
                      _validate_states, _vector)


# -----------------------------------------------------------------------------
# Matrices de corrélation : validation stricte et réparation explicite
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class CorrelationRepair:
    matrix: np.ndarray
    status: Literal["unchanged", "repaired"]
    frobenius_distance: float
    min_eigenvalue_before: float
    min_eigenvalue_after: float
    iterations: int


def repair_correlation_higham(matrix: np.ndarray, *, tol: float = 1e-10,
                               max_iter: int = 500) -> CorrelationRepair:
    """Projection explicite de Higham vers la matrice de corrélation PSD la plus proche.

    La réparation n'est jamais appelée automatiquement par les autres fonctions.
    L'appelant doit conserver le statut et la distance de réparation dans l'audit.
    """
    a = np.asarray(matrix, dtype=float)
    if a.ndim != 2 or a.shape[0] == 0 or a.shape[0] != a.shape[1] or not np.isfinite(a).all():
        raise ValueError("matrice carrée, non vide et finie attendue")
    if not np.isfinite(tol) or tol <= 0 or not isinstance(max_iter, int) or max_iter < 1:
        raise ValueError("tol > 0 et max_iter >= 1 attendus")
    raw = a.copy()
    a = (a + a.T) / 2
    np.fill_diagonal(a, 1.0)
    input_adjustment = float(np.linalg.norm(a - raw, ord="fro"))
    eig_before = float(np.linalg.eigvalsh(a).min())
    if eig_before >= -tol and input_adjustment <= tol:
        return CorrelationRepair(a.copy(), "unchanged", 0.0, eig_before, eig_before, 0)
    if eig_before >= -tol:
        return CorrelationRepair(a.copy(), "repaired", input_adjustment, eig_before, eig_before, 0)

    y = a.copy()
    delta_s = np.zeros_like(a)
    iterations = 0
    for iterations in range(1, max_iter + 1):
        r = y - delta_s
        vals, vecs = np.linalg.eigh((r + r.T) / 2)
        x = (vecs * np.clip(vals, 0.0, None)) @ vecs.T
        delta_s = x - r
        y_old = y
        y = (x + x.T) / 2
        np.fill_diagonal(y, 1.0)
        if np.linalg.norm(y - y_old, ord="fro") <= tol * max(1.0, np.linalg.norm(y, ord="fro")):
            break

    # Une dernière projection alternée pour réduire le résidu numérique.
    for _ in range(20):
        vals, vecs = np.linalg.eigh((y + y.T) / 2)
        if vals.min() >= -10 * tol:
            break
        x = (vecs * np.clip(vals, 0.0, None)) @ vecs.T
        d = np.sqrt(np.maximum(np.diag(x), np.finfo(float).tiny))
        y = x / np.outer(d, d)
        np.fill_diagonal(y, 1.0)
    y = (y + y.T) / 2
    np.fill_diagonal(y, 1.0)
    eig_after = float(np.linalg.eigvalsh(y).min())
    if eig_after < -1e-7:
        raise RuntimeError(f"projection Higham non convergée (lambda_min={eig_after:.3g})")
    # La distance inclut symétrisation, normalisation de la diagonale et projection PSD.
    return CorrelationRepair(y, "repaired", float(np.linalg.norm(y - raw, ord="fro")),
                             eig_before, eig_after, iterations)


# -----------------------------------------------------------------------------
# Concentration et diversité des signaux
# -----------------------------------------------------------------------------
def n_equiv(qty, side, p_yes, phi) -> tuple[float | None, str]:
    """Nombre équivalent de paris indépendants, fondé sur la variance.

    `phi` est la corrélation des issues YES, et non celle des prix.
    Une valeur > n indique une couverture nette ; elle n'est pas renommée
    artificiellement en « nombre de paris indépendants ».
    """
    phi = _check_corr(phi)
    n = len(phi)
    qty = _vector("qty", qty, length=n)
    side = _vector("side", side, length=n)
    p = _vector("p_yes", p_yes, length=n)
    if (qty < 0).any() or not np.isin(side, (-1, 1)).all() or ((p < 0) | (p > 1)).any():
        raise ValueError("qty >= 0, side dans {-1,+1}, p_yes dans [0,1]")
    side = side.astype(int)
    x = qty * np.sqrt(p * (1 - p))
    keep = x > 0
    n_active = int(keep.sum())
    if n_active == 0:
        return None, "undefined"
    c = (np.outer(side, side) * phi)[np.ix_(keep, keep)]
    var = float(x[keep] @ c @ x[keep])
    total = float(x[keep].sum()) ** 2
    if var < -TOL * max(1.0, total):
        raise ValueError("variance négative : matrice ou données incohérentes")
    if var <= TOL * max(1.0, total):
        return None, "fully_hedged"
    value = total / var
    return value, "net_hedge" if value > n_active * (1 + 1e-9) else "ok"


def n_eff_signal(weights, r_signal) -> tuple[float | None, str]:
    """Taille effective d'un panel de signaux à partir de sa matrice de corrélation.

    Cette mesure ne remplace ni la corrélation des erreurs, ni l'analyse de compétence.
    """
    r = _check_corr(r_signal)
    w = _vector("weights", weights, length=len(r))
    if (w < 0).any():
        raise ValueError("les poids doivent être >= 0")
    active = w > 0
    if not active.any():
        return None, "no_positive_weight"
    w = w[active]
    r = r[np.ix_(active, active)]
    denom = float(w @ r @ w)
    if denom <= TOL * float(w.sum() ** 2):
        return None, "singular_or_cancelling"
    result = float(w.sum() ** 2 / denom)
    return result, "negative_dependence" if result > len(w) * (1 + 1e-9) else "ok"


# -----------------------------------------------------------------------------
# Blocs logiques et tables de paiement exactes
# -----------------------------------------------------------------------------
def admissible_states(n: int, constraints=()) -> np.ndarray:
    """Énumère les états YES/NO admissibles pour n <= 16.

    Contraintes : implies(i,j), excludes(i,j), at_most_one([...]),
    at_least_one([...]), exactly_one([...]).
    """
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or not 1 <= int(n) <= 16:
        raise ValueError("énumération exacte limitée à 1..16 marchés")
    n = int(n)
    s = np.array(list(itertools.product((0, 1), repeat=n)), dtype=np.int8)
    ok = np.ones(len(s), dtype=bool)
    for item in constraints:
        if not isinstance(item, (list, tuple)) or not item:
            raise ValueError("contrainte mal formée")
        kind, *args = item
        if kind in ("implies", "excludes"):
            if len(args) != 2:
                raise ValueError(f"{kind} attend exactement deux indices")
            i, j = _index(args[0], n), _index(args[1], n)
            if i == j:
                raise ValueError("une contrainte binaire doit référencer deux marchés distincts")
            if kind == "implies":
                ok &= s[:, i] <= s[:, j]
            else:
                ok &= s[:, i] + s[:, j] <= 1
        elif kind in ("at_most_one", "at_least_one", "exactly_one"):
            members = _constraint_members(args, n)
            count = s[:, members].sum(axis=1)
            if kind == "at_most_one":
                ok &= count <= 1
            elif kind == "at_least_one":
                ok &= count >= 1
            else:
                ok &= count == 1
        else:
            raise ValueError(f"contrainte inconnue : {kind}")
    if not ok.any():
        raise ValueError("contraintes contradictoires")
    return s[ok]



@dataclass(frozen=True)
class AdmissibleStateSpace:
    """Espace d'états généré côté serveur à partir de contraintes explicites.

    Ne pas construire cet objet depuis un tableau reçu d'une API. Utiliser
    `admissible_state_space(n, constraints)` puis conserver `fingerprint` dans
    la provenance du calcul. Les tableaux numpy sont rendus non modifiables.
    """
    n_markets: int
    constraints: tuple
    states: np.ndarray
    fingerprint: str


def _canonical_constraints(n: int, constraints=()) -> tuple:
    canonical = []
    for item in constraints:
        if not isinstance(item, (list, tuple)) or not item:
            raise ValueError("contrainte mal formée")
        kind, *args = item
        if kind in ("implies", "excludes"):
            if len(args) != 2:
                raise ValueError(f"{kind} attend exactement deux indices")
            i, j = _index(args[0], n), _index(args[1], n)
            if i == j:
                raise ValueError("une contrainte binaire doit référencer deux marchés distincts")
            canonical.append((str(kind), i, j))
        elif kind in ("at_most_one", "at_least_one", "exactly_one"):
            members = _constraint_members(args, n)
            canonical.append((str(kind), tuple(members)))
        else:
            raise ValueError(f"contrainte inconnue : {kind}")
    return tuple(canonical)


def _state_space_fingerprint(n: int, constraints: tuple, states: np.ndarray) -> str:
    metadata = json.dumps({"n_markets": n, "constraints": constraints},
                          sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    payload = metadata.encode("utf-8") + b"\0" + np.ascontiguousarray(states, dtype=np.int8).tobytes()
    return hashlib.sha256(payload).hexdigest()


def admissible_state_space(n: int, constraints=()) -> AdmissibleStateSpace:
    """Construit un espace d'états vérifié à partir de contraintes canoniques."""
    if isinstance(n, bool) or not isinstance(n, (int, np.integer)) or not 1 <= int(n) <= 16:
        raise ValueError("espace exact limité à 1..16 marchés")
    n = int(n)
    canonical = _canonical_constraints(n, constraints)
    states = admissible_states(n, canonical)
    states = np.ascontiguousarray(states, dtype=np.int8)
    states.setflags(write=False)
    return AdmissibleStateSpace(n, canonical, states,
                                _state_space_fingerprint(n, canonical, states))


def validate_risk_state_space(states) -> np.ndarray:
    """Renvoie les états d'un espace complet vérifié, ou refuse les sous-ensembles.

    Les tableaux bruts ne sont acceptés que s'ils contiennent l'hypercube binaire
    complet non contraint. Tout espace réduit doit provenir du factory ci-dessus.
    """
    if isinstance(states, AdmissibleStateSpace):
        canonical = admissible_state_space(states.n_markets, states.constraints)
        supplied = np.asarray(states.states)
        if (states.fingerprint != canonical.fingerprint or
                supplied.shape != canonical.states.shape or
                not np.array_equal(supplied, canonical.states)):
            raise ValueError("AdmissibleStateSpace altéré ou fingerprint invalide")
        return canonical.states
    raw = _validate_states(states)
    full = admissible_states(raw.shape[1])
    if raw.shape != full.shape or not np.array_equal(raw, full):
        raise ValueError("espace d'états incomplet/non attesté : utiliser admissible_state_space(n, constraints)")
    return raw


def pnl_by_state(states: np.ndarray, legs, combos=(), *, payout_yes=None,
                 combo_rule: Literal["all_or_nothing", "product", "unknown"] = "unknown") -> np.ndarray:
    """P&L par état, avec règlement YES fractionnaire possible.

    legs : (market_index, side, quantity, unit_cost)
    combos : ([(market_index, side), ...], quantity, unit_cost)
    `payout_yes[i]` remplace l'état binaire du marché i par son paiement de règlement.
    Le paiement du token NO est supposé complémentaire : 1 - payout_yes.

    Les combos exigent une règle déclarée : `all_or_nothing` (toutes les jambes
    paient 1) ou `product` (produit des paiements). `unknown` échoue volontairement.
    """
    s = _validate_states(states)
    n_states, n_markets = s.shape
    pay = s.T.astype(float)
    if payout_yes is not None:
        py = np.asarray(payout_yes, dtype=float)
        if py.shape != (n_markets,):
            raise ValueError("payout_yes doit contenir une valeur par marché")
        bad = ~(np.isnan(py) | np.isfinite(py))
        if bad.any() or ((py[~np.isnan(py)] < 0) | (py[~np.isnan(py)] > 1)).any():
            raise ValueError("payout_yes doit être dans [0,1] ou NaN pour garder l'état")
        pay = np.where(np.isnan(py)[:, None], pay, py[:, None])

    def token_payoff(index, side):
        i = _index(index, n_markets)
        sgn = _side(side)
        return pay[i] if sgn == 1 else 1.0 - pay[i]

    pnl = np.zeros(n_states, dtype=float)
    for leg in legs:
        if len(leg) != 4:
            raise ValueError("une jambe simple doit être (index, side, qty, cost)")
        i, side, qty, cost = leg
        qty, cost = float(qty), float(cost)
        if not np.isfinite(qty) or qty < 0 or not np.isfinite(cost) or not 0 <= cost <= 1:
            raise ValueError("qty >= 0 et coût unitaire dans [0,1]")
        pnl += qty * (token_payoff(i, side) - cost)

    if combos and combo_rule not in ("all_or_nothing", "product"):
        raise ValueError("règle de paiement du combo inconnue : calcul refusé")
    for combo in combos:
        if len(combo) != 3:
            raise ValueError("combo attendu : (combo_legs, qty, cost)")
        combo_legs, qty, cost = combo
        if not combo_legs:
            raise ValueError("combo sans jambe")
        qty, cost = float(qty), float(cost)
        if not np.isfinite(qty) or qty < 0 or not np.isfinite(cost) or not 0 <= cost <= 1:
            raise ValueError("qty >= 0 et coût combo dans [0,1]")
        parts = np.stack([token_payoff(i, side) for i, side in combo_legs])
        if combo_rule == "all_or_nothing":
            if not np.isin(parts, (0.0, 1.0)).all():
                raise ValueError("combo all_or_nothing incompatible avec un règlement fractionnaire")
            payoff = np.all(parts == 1.0, axis=0).astype(float)
        else:  # modèle explicitement choisi, pas une règle universelle de plateforme
            payoff = np.prod(parts, axis=0)
        pnl += qty * (payoff - cost)
    return pnl


# -----------------------------------------------------------------------------
# VaR / ES et bornes de dépendance
# -----------------------------------------------------------------------------
def var_es(loss, prob, alpha: float = 0.95) -> tuple[float, float]:
    """VaR et ES (Acerbi-Tasche) pour une distribution discrète pondérée."""
    alpha = _alpha(alpha)
    loss = _vector("loss", loss)
    prob = _vector("prob", prob, length=len(loss))
    if len(loss) == 0 or (prob < -TOL).any():
        raise ValueError("distribution non vide et probabilités >= 0 attendues")
    prob = np.clip(prob, 0.0, None)
    total = float(prob.sum())
    if total <= 0 or abs(total - 1.0) > 1e-8:
        raise ValueError("les probabilités doivent sommer à 1")
    prob = prob / total
    order = np.argsort(loss, kind="stable")
    loss, prob = loss[order], prob[order]
    cdf = np.cumsum(prob)
    # v0.6 F-01 : 10 atomes de 0,1 donnent cumsum[8] = 0,8999999999999999 < 0,9.
    # Sans tolérance, la VaR 90 % sautait d'un atome (l'ES, elle, était robuste).
    idx = min(int(np.searchsorted(cdf, alpha - 1e-12, side="left")), len(loss) - 1)
    var = float(loss[idx])
    strict_tail = loss > var
    es = (float(loss[strict_tail] @ prob[strict_tail]) +
          var * (float(prob[~strict_tail].sum()) - alpha)) / (1.0 - alpha)
    return var, float(es)


@dataclass(frozen=True)
class ESBoundsResult:
    es_min: float | None
    es_max: float | None
    es_min_status: Literal["computed", "too_many_loss_levels", "time_budget_exceeded", "solver_error"]
    es_max_status: Literal["computed", "time_budget_exceeded", "solver_error"]
    n_loss_levels: int
    elapsed_ms: float


def es_bounds(states: np.ndarray, p_yes, loss, alpha: float = 0.95, *,
              max_loss_levels: int = 512, time_budget_s: float = 5.0) -> ESBoundsResult:
    """Bornes ES sur toutes les lois jointes compatibles avec les marges et états.

    ES_min et ES_max ne sont pas additifs entre blocs. Au-delà de la limite ou
    du budget temps, le statut précise pourquoi la borne n'est pas publiée.
    """
    started = perf_counter()
    alpha = _alpha(alpha)
    s = validate_risk_state_space(states)
    k, n = s.shape
    p = _vector("p_yes", p_yes, length=n)
    l = _vector("loss", loss, length=k)
    if ((p < 0) | (p > 1)).any():
        raise ValueError("p_yes dans [0,1]")
    if not isinstance(max_loss_levels, int) or max_loss_levels < 1:
        raise ValueError("max_loss_levels >= 1 attendu")
    if not np.isfinite(time_budget_s) or time_budget_s <= 0:
        raise ValueError("time_budget_s > 0 attendu")

    marg = sparse.csr_matrix(np.vstack([np.ones(k), s.T]))
    rhs = np.concatenate([[1.0], p])
    zero = sparse.csr_matrix((marg.shape[0], k))
    a_eq_hi = sparse.vstack([
        sparse.hstack([marg, zero]),
        sparse.hstack([sparse.csr_matrix((1, k)), sparse.csr_matrix(np.ones((1, k)))]),
    ]).tocsr()
    a_ub_hi = sparse.hstack([-sparse.identity(k) / (1.0 - alpha), sparse.identity(k)]).tocsr()
    remaining = max(0.001, time_budget_s - (perf_counter() - started))
    hi = linprog(np.concatenate([np.zeros(k), -l]), A_ub=a_ub_hi, b_ub=np.zeros(k),
                 A_eq=a_eq_hi, b_eq=np.concatenate([rhs, [1.0]]), method="highs",
                 options={"time_limit": remaining})
    if not hi.success:
        if hi.status == 2:
            raise ValueError("marges incohérentes avec les états admissibles")
        status = "time_budget_exceeded" if hi.status == 1 else "solver_error"
        return ESBoundsResult(None, None, status, status, len(np.unique(l)),
                              (perf_counter() - started) * 1000)
    es_max = float(-hi.fun)

    # Sur chaque intervalle entre deux pertes consécutives, la valeur optimale
    # de t + min_pi E[(L-t)+]/(1-alpha) est concave, linéaire par morceaux.
    # Son minimum est donc atteint à une extrémité : tester les pertes distinctes suffit.
    levels = np.unique(l)  # pas d'arrondi : ne pas fusionner deux pertes distinctes
    if len(levels) > max_loss_levels:
        return ESBoundsResult(None, es_max, "too_many_loss_levels", "computed", len(levels),
                              (perf_counter() - started) * 1000)

    low = np.inf
    a_eq_low = marg.tocsr()
    for t in levels:
        remaining = time_budget_s - (perf_counter() - started)
        if remaining <= 0:
            return ESBoundsResult(None, es_max, "time_budget_exceeded", "computed", len(levels),
                                  (perf_counter() - started) * 1000)
        objective = np.maximum(l - t, 0.0) / (1.0 - alpha)
        result = linprog(objective, A_eq=a_eq_low, b_eq=rhs, method="highs",
                         options={"time_limit": max(0.001, remaining)})
        if not result.success:
            if result.status == 2:
                raise ValueError("marges incohérentes avec les états admissibles")
            status = "time_budget_exceeded" if result.status == 1 else "solver_error"
            return ESBoundsResult(None, es_max, status, "computed", len(levels),
                                  (perf_counter() - started) * 1000)
        low = min(low, float(t + result.fun))
    return ESBoundsResult(float(low), es_max, "computed", "computed", len(levels),
                          (perf_counter() - started) * 1000)


def es_max_additive(p_yes, qty, side, cost, alpha: float = 0.95) -> float:
    """ES_max exact = somme des ES individuels pour P&L additif sans contrainte/combo.

    Le couplage comonotone atteint la borne de sous-additivité. Ne pas utiliser si
    une contrainte logique réduit l'ensemble des lois ou si des combos sont présents.
    """
    alpha = _alpha(alpha)
    p = _vector("p_yes", p_yes)
    q = _vector("qty", qty, length=len(p))
    s = _vector("side", side, length=len(p))
    c = _vector("cost", cost, length=len(p))
    if (q < 0).any() or not np.isin(s, (-1, 1)).all() or ((p < 0) | (p > 1)).any() or ((c < 0) | (c > 1)).any():
        raise ValueError("p dans [0,1], qty >= 0, side ±1, coût dans [0,1]")
    s = s.astype(int)
    total = 0.0
    for pi, qi, si, ci in zip(p, q, s, c):
        p_win = pi if si == 1 else 1.0 - pi
        _, es = var_es(np.array([-qi * (1.0 - ci), qi * ci]),
                       np.array([p_win, 1.0 - p_win]), alpha)
        total += es
    return float(total)


def expected_loss_additive(p_yes, qty, side, cost) -> float:
    """E[L] exacte depuis les marges, uniquement pour une somme de jambes simples."""
    p = _vector("p_yes", p_yes)
    q = _vector("qty", qty, length=len(p))
    s = _vector("side", side, length=len(p))
    c = _vector("cost", cost, length=len(p))
    if (q < 0).any() or not np.isin(s, (-1, 1)).all() or ((p < 0) | (p > 1)).any() or ((c < 0) | (c > 1)).any():
        raise ValueError("p dans [0,1], qty >= 0, side ±1, coût dans [0,1]")
    s = s.astype(int)
    p_win = np.where(s == 1, p, 1.0 - p)
    return float(np.sum(q * (c - p_win)))


# -----------------------------------------------------------------------------
# Réconciliation des marges sous contraintes logiques
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class MarginalReconciliation:
    p_adjusted: np.ndarray | None
    distance_l1: float | None
    status: Literal["already_feasible", "reconciled", "unavailable"]
    solver_message: str


def reconcile_marginals(p, states, *, weights=None, time_budget_s: float = 3.0) -> MarginalReconciliation:
    """Projette les marges observées sur l'enveloppe convexe des états admissibles.

    Projection L1 pondérée exacte par LP. Cette sortie est une distribution/marge
    ajustée distincte des quotes sources ; elle ne remplace jamais silencieusement p.
    """
    s = validate_risk_state_space(states)
    k, n = s.shape
    p = _vector("p", p, length=n)
    if ((p < 0) | (p > 1)).any():
        raise ValueError("p dans [0,1]")
    w = np.ones(n) if weights is None else _vector("weights", weights, length=n)
    if (w <= 0).any():
        raise ValueError("weights strictement positifs attendus")
    if not np.isfinite(time_budget_s) or time_budget_s <= 0:
        raise ValueError("time_budget_s > 0 attendu")

    # Variables : pi(k), p_adjusted(n), u(n), avec |p_adjusted - p| <= u.
    c = np.concatenate([np.zeros(k + n), w])
    a_eq = sparse.vstack([
        sparse.hstack([sparse.csr_matrix(np.ones((1, k))), sparse.csr_matrix((1, 2 * n))]),
        sparse.hstack([sparse.csr_matrix(s.T), -sparse.identity(n), sparse.csr_matrix((n, n))]),
    ]).tocsr()
    b_eq = np.concatenate([[1.0], np.zeros(n)])
    a_ub = sparse.vstack([
        sparse.hstack([-sparse.csr_matrix((n, k)), sparse.identity(n), -sparse.identity(n)]),
        sparse.hstack([-sparse.csr_matrix((n, k)), -sparse.identity(n), -sparse.identity(n)]),
    ]).tocsr()
    b_ub = np.concatenate([p, -p])
    bounds = [(0, None)] * k + [(0, 1)] * n + [(0, None)] * n
    result = linprog(c, A_ub=a_ub, b_ub=b_ub, A_eq=a_eq, b_eq=b_eq,
                     bounds=bounds, method="highs", options={"time_limit": time_budget_s})
    if not result.success:
        return MarginalReconciliation(None, None, "unavailable", result.message)
    adj = np.asarray(result.x[k:k + n], dtype=float)
    distance = float(result.fun)
    status = "already_feasible" if distance <= 1e-9 else "reconciled"
    return MarginalReconciliation(adj, distance, status, result.message)


# -----------------------------------------------------------------------------
# Stress extrême exact et corrélation
# -----------------------------------------------------------------------------
def stress_correlation(r, side, delta: float) -> np.ndarray:
    """Stress adverse Rδ=(1-δ)R+δssᵀ ; PSD et diagonale 1 si R l'est."""
    r = _check_corr(r)
    s = _vector("side", side, length=len(r))
    delta = float(delta)
    if not np.isfinite(delta) or not 0 <= delta <= 1 or not np.isin(s, (-1, 1)).all():
        raise ValueError("delta dans [0,1], side dans {-1,+1}")
    s = s.astype(int)
    out = (1.0 - delta) * r + delta * np.outer(s, s)
    return (out + out.T) / 2


def extreme_stress_table(p_yes, side) -> tuple[np.ndarray, np.ndarray]:
    """Table exacte pour δ=1 : un seul facteur latent U~N(0,1).

    I_i=1[s_i U <= Phi^-1(p_i)]. Les marchés basculent aux seuils z_i (YES)
    ou -z_i (NO). Les intervalles de probabilité nulle sont omis.

    Coût : la table contient jusqu'à n+1 états de n marchés, donc O(n²) en
    mémoire et en temps (v0.5 annonçait à tort O(n log n)). Mesuré : n=10 000
    en 0,11 s, n=40 000 en 1,6 s. # v0.6 F-04 (documentation)
    """
    p = _vector("p_yes", p_yes)
    s = _vector("side", side, length=len(p))
    if len(p) == 0 or ((p <= 0) | (p >= 1)).any() or not np.isin(s, (-1, 1)).all():
        raise ValueError("p_yes dans ]0,1[ et side dans {-1,+1} attendus")
    s = s.astype(int)
    z = norm.ppf(p)
    thresholds = np.where(s == 1, z, -z)
    unique_thresholds = np.unique(thresholds)
    edges = np.concatenate(([-np.inf], unique_thresholds, [np.inf]))
    cdf = norm.cdf(edges)
    state = np.where(s == 1, 1, 0).astype(np.int8)
    states, probs = [], []
    for idx, threshold in enumerate(unique_thresholds):
        mass = float(cdf[idx + 1] - cdf[idx])
        if mass > 0:
            states.append(state.copy())
            probs.append(mass)
        tied = np.flatnonzero(thresholds == threshold)
        state[tied] = 1 - state[tied]
    final_mass = float(cdf[-1] - cdf[-2])
    if final_mass > 0:
        states.append(state.copy())
        probs.append(final_mass)
    st = np.asarray(states, dtype=np.int8)
    pr = np.asarray(probs, dtype=float)
    if not len(pr) or not np.isfinite(pr).all() or abs(pr.sum() - 1.0) > 1e-10:
        raise RuntimeError("construction de la table extrême numériquement invalide")
    return st, pr / pr.sum()


# -----------------------------------------------------------------------------
# Risque à horizon, martingale avec diagnostics de recentrage
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class HorizonResult:
    pnl: np.ndarray
    recentering_shifts: np.ndarray
    max_abs_shift: float
    status: Literal["validated", "unvalidated"]
    observations: int


def horizon_simulation(p_now, qty, side, dlogit_hist, *, min_obs: int = 250,
                       clip: float = 1e-6, unvalidated_shift: float | None = None) -> HorizonResult:
    """P&L historique à horizon, après recentrage martingale de chaque marge.

    Le recentrage non linéaire modifie la forme des marginales. Les shifts sont
    retournés et un seuil élevé dégrade le statut en `unvalidated`.
    """
    p = _vector("p_now", p_now)
    n = len(p)
    q = _vector("qty", qty, length=n)
    s = _vector("side", side, length=n)
    d = np.asarray(dlogit_hist, dtype=float)
    if n == 0 or d.ndim != 2 or d.shape[1] != n:
        raise ValueError("dlogit_hist doit avoir la forme (T,n) alignée sur p_now")
    if not np.isfinite(d).all():
        raise ValueError("dlogit_hist doit être fini")
    if not isinstance(min_obs, int) or min_obs < 2 or d.shape[0] < min_obs:
        raise ValueError("historique insuffisant : horizon unavailable")
    if (q < 0).any() or not np.isin(s, (-1, 1)).all():
        raise ValueError("qty >= 0 et side dans {-1,+1}")
    if not np.isfinite(clip) or not 0 < clip < 0.5 or ((p <= clip) | (p >= 1.0 - clip)).any():
        raise ValueError("p au bord ou hors plage : horizon unavailable")
    if unvalidated_shift is not None and (not np.isfinite(unvalidated_shift) or unvalidated_shift < 0):
        raise ValueError("unvalidated_shift >= 0 attendu lorsqu'il est défini")

    future = np.empty_like(d, dtype=float)
    shifts = np.empty(n, dtype=float)
    for i in range(n):
        z = logit(p[i]) + d[:, i]
        g = lambda a: float(expit(z + a).mean() - p[i])
        lo, hi = -1.0, 1.0
        for _ in range(64):
            if g(lo) <= 0:
                break
            lo *= 2.0
        else:
            raise RuntimeError("impossible de borner la racine basse du recentrage")
        for _ in range(64):
            if g(hi) >= 0:
                break
            hi *= 2.0
        else:
            raise RuntimeError("impossible de borner la racine haute du recentrage")
        shifts[i] = brentq(g, lo, hi, xtol=1e-13, rtol=1e-13)
        future[:, i] = expit(z + shifts[i])
    pnl = np.asarray((future - p) @ (q * s), dtype=float)
    shifts = np.asarray(shifts, dtype=float)
    pnl.setflags(write=False)
    shifts.setflags(write=False)
    max_shift = float(np.max(np.abs(shifts)))
    # Sans seuil calibré et versionné, le recentrage ne reçoit jamais un feu vert implicite.
    status = "unvalidated" if unvalidated_shift is None or max_shift > unvalidated_shift else "validated"
    return HorizonResult(pnl, shifts, max_shift, status, d.shape[0])


def horizon_pnl(p_now, qty, side, dlogit_hist, **kwargs) -> HorizonResult:
    """Retourne le P&L ET ses diagnostics de validation.

    Depuis v0.6.2, cette fonction ne masque plus `status`, `max_abs_shift`, les
    shifts individuels ou le nombre d'observations. Les consommateurs doivent
    persister l'objet complet et ne peuvent extraire `.pnl` qu'après avoir traité
    explicitement son statut.
    """
    return horizon_simulation(p_now, qty, side, dlogit_hist, **kwargs)


# -----------------------------------------------------------------------------
# CDF normale bivariée et estimation de dépendance des issues
# -----------------------------------------------------------------------------
_GL_NODES, _GL_WEIGHTS = np.polynomial.legendre.leggauss(64)


def _bvn_positive_near_one(a: float, b: float, rho: float) -> float:
    """CDF bivariée stable pour rho positif proche de 1.

    Avec S=(X+Y)/sqrt(2), D=(X-Y)/sqrt(2), S et D sont indépendants,
    Var(S)=1+rho et Var(D)=1-rho. Conditionner sur D réduit la CDF à une
    intégrale 1D régulière. On coupe l'intégrale au point où les deux bornes
    conditionnelles s'échangent afin de ne pas cacher le coude à QUAD.
    """
    sd_d = float(np.sqrt(1.0 - rho))
    sd_s = float(np.sqrt(1.0 + rho))
    root2 = np.sqrt(2.0)
    if sd_d == 0.0:
        return float(norm.cdf(min(a, b)))
    z_cross = float((a - b) / (root2 * sd_d))

    def integrand(z: float) -> float:
        upper_s = min((root2 * a - sd_d * z) / sd_s,
                      (root2 * b + sd_d * z) / sd_s)
        return float(norm.pdf(z) * norm.cdf(upper_s))

    if -10.0 < z_cross < 10.0:
        left = quad(integrand, -np.inf, z_cross, epsabs=2e-14,
                    epsrel=2e-13, limit=250)[0]
        right = quad(integrand, z_cross, np.inf, epsabs=2e-14,
                     epsrel=2e-13, limit=250)[0]
        value = left + right
    else:
        # Le coude est dans une queue gaussienne négligeable ; un découpage à
        # |z_cross| >> 10 déstabiliserait QUAD sur un intervalle quasi infini.
        value = quad(integrand, -np.inf, np.inf, epsabs=2e-14,
                     epsrel=2e-13, limit=250)[0]
    # Protection uniquement contre les quelques ulp d'arrondi ; les bornes
    # de Fréchet sont exactes et servent de contrôle interne.
    lo = max(0.0, float(norm.cdf(a) + norm.cdf(b) - 1.0))
    hi = min(float(norm.cdf(a)), float(norm.cdf(b)))
    if value < lo - 1e-10 or value > hi + 1e-10:
        raise ArithmeticError("quadrature bivariée hors bornes de Frechet")
    return float(np.clip(value, lo, hi))


def _bvn_scalar(a: float, b: float, rho: float) -> float:
    if rho == 1.0:
        return float(norm.cdf(min(a, b)))
    if rho == -1.0:
        return float(max(norm.cdf(a) + norm.cdf(b) - 1.0, 0.0))
    if rho == 0.0:
        return float(norm.cdf(a) * norm.cdf(b))
    # Près de +1, le changement de variables somme/différence évite la couche
    # d'intégration quasi-singulière. Pour rho proche de -1, on réfléchit Y :
    # Phi2(a,b;rho)=Phi(a)-Phi2(a,-b;-rho), avec corrélation positive.
    if rho > 0.995:
        return _bvn_positive_near_one(a, b, rho)
    if rho < -0.995:
        reflected = _bvn_positive_near_one(a, -b, -rho)
        return float(np.clip(norm.cdf(a) - reflected,
                             max(0.0, norm.cdf(a) + norm.cdf(b) - 1.0),
                             min(norm.cdf(a), norm.cdf(b))))

    upper = float(np.arcsin(rho))
    half = upper / 2.0
    theta = half * (_GL_NODES + 1.0)
    st, ct = np.sin(theta), np.cos(theta)
    numerator = a * a + b * b - 2.0 * a * b * st
    vals = np.exp(-numerator / (2.0 * ct * ct))
    integral = half * float(vals @ _GL_WEIGHTS)
    value = float(norm.cdf(a) * norm.cdf(b) + integral / (2.0 * np.pi))
    lo = max(0.0, float(norm.cdf(a) + norm.cdf(b) - 1.0))
    hi = min(float(norm.cdf(a)), float(norm.cdf(b)))
    if value < lo - 1e-10 or value > hi + 1e-10:
        raise ArithmeticError("quadrature bivariée hors bornes de Frechet")
    return float(np.clip(value, lo, hi))


def bvn_cdf(a, b, rho: float) -> np.ndarray:
    """P(Z1<=a,Z2<=b), scalaire ou vectorisé par broadcasting.

    Les corrélations ±1 sont traitées exactement. rho hors [-1,1] est rejeté.
    """
    rho = float(rho)
    if not np.isfinite(rho) or not -1.0 <= rho <= 1.0:
        raise ValueError("rho doit appartenir à [-1,1]")
    aa, bb = np.broadcast_arrays(np.asarray(a, dtype=float), np.asarray(b, dtype=float))
    if not np.isfinite(aa).all() or not np.isfinite(bb).all():
        raise ValueError("a et b doivent être finis ; clipper p avant norm.ppf")
    shape = aa.shape
    if abs(rho) <= 0.995 and aa.size:
        # Chemin vectorisé pour les lots de paires utilisés par le fit rho.
        # Évite une boucle Python par observation et conserve la même quadrature GL.
        upper = float(np.arcsin(rho))
        half = upper / 2.0
        theta = half * (_GL_NODES + 1.0)
        st, ct = np.sin(theta), np.cos(theta)
        av, bv = aa.ravel()[:, None], bb.ravel()[:, None]
        numerator = av * av + bv * bv - 2.0 * av * bv * st[None, :]
        vals = np.exp(-numerator / (2.0 * ct[None, :] ** 2))
        base = norm.cdf(av[:, 0]) * norm.cdf(bv[:, 0])
        out = base + half * (vals @ _GL_WEIGHTS) / (2.0 * np.pi)
        lo = np.maximum(0.0, norm.cdf(av[:, 0]) + norm.cdf(bv[:, 0]) - 1.0)
        hi = np.minimum(norm.cdf(av[:, 0]), norm.cdf(bv[:, 0]))
        if np.any(out < lo - 1e-10) or np.any(out > hi + 1e-10):
            raise ArithmeticError("quadrature bivariée hors bornes de Frechet")
        out = np.clip(out, lo, hi).reshape(shape)
    else:
        out = np.fromiter((_bvn_scalar(float(x), float(y), rho)
                           for x, y in zip(aa.ravel(), bb.ravel())), dtype=float, count=aa.size)
        out = out.reshape(shape)
    return np.atleast_1d(out)


@dataclass(frozen=True)
class RhoFit:
    rho: float
    ci_low: float | None
    ci_high: float | None
    ci_left_censored: bool
    ci_right_censored: bool
    ci_method: str
    n_pairs: int
    n_blocks: int
    status: Literal["estimated", "ci_unavailable", "not_identified"]

    def __iter__(self) -> Iterator[float]:
        # Compatibilité de déballage historique : rho, borne basse, borne haute.
        yield self.rho
        yield np.nan if self.ci_low is None else self.ci_low
        yield np.nan if self.ci_high is None else self.ci_high


def _fit_rho_point(p1, p2, y1, y2, *, lim: float = 0.995) -> tuple[float, float, float, bool, bool]:
    a, b = norm.ppf(p1), norm.ppf(p2)

    def nll(rho: float) -> float:
        both = bvn_cdf(a, b, rho)
        lik = np.select([y1 & y2, y1 & ~y2, ~y1 & y2],
                        [both, p1 - both, p2 - both], 1.0 - p1 - p2 + both)
        if not np.isfinite(lik).all():
            return np.inf
        return float(-np.log(np.clip(lik, 1e-15, 1.0)).sum())

    grid = np.linspace(-lim, lim, 81)
    vals = np.array([nll(float(r)) for r in grid])
    if not np.isfinite(vals).any() or np.ptp(vals[np.isfinite(vals)]) < 1e-10:
        return 0.0, -1.0, 1.0, True, True
    i_best = int(np.nanargmin(vals))
    left = float(grid[max(0, i_best - 1)])
    right = float(grid[min(len(grid) - 1, i_best + 1)])
    if left == right:
        best_x, best_fun = float(grid[i_best]), float(vals[i_best])
    else:
        opt = minimize_scalar(nll, bounds=(left, right), method="bounded",
                              options={"xatol": 1e-10, "maxiter": 300})
        best_x, best_fun = float(opt.x), float(opt.fun)
    gap = lambda r: nll(float(r)) - best_fun - 1.920729410347062
    at_left, at_right = gap(-lim), gap(lim)
    left_censored = at_left <= 0
    right_censored = at_right <= 0
    lo = -1.0 if left_censored else float(brentq(gap, -lim, best_x))
    hi = 1.0 if right_censored else float(brentq(gap, best_x, lim))
    return best_x, lo, hi, left_censored, right_censored


def fit_rho(p1, p2, y1, y2, *, blocks=None, bootstrap_reps: int = 300,
            random_seed: int = 7) -> RhoFit:
    """Estime une corrélation latente gaussienne par pseudo-vraisemblance.

    Sans `blocks`, l'IC profilé suppose les paires indépendantes. Avec `blocks`,
    l'IC est un bootstrap par grappes (blocs entiers rééchantillonnés). rho reste
    un paramètre de copule, pas une corrélation empirique « vraie » directement observée.
    """
    p1 = _vector("p1", p1)
    n = len(p1)
    p2 = _vector("p2", p2, length=n)
    y1_raw = _vector("y1", y1, length=n)
    y2_raw = _vector("y2", y2, length=n)
    if n < 5 or ((p1 <= 0) | (p1 >= 1) | (p2 <= 0) | (p2 >= 1)).any():
        raise ValueError("au moins 5 paires et probabilités ex ante dans ]0,1[ requises")
    if not np.isin(y1_raw, (0, 1)).all() or not np.isin(y2_raw, (0, 1)).all():
        raise ValueError("issues non binaires : modéliser séparément les règlements fractionnaires")
    y1b, y2b = y1_raw.astype(bool), y2_raw.astype(bool)
    rho, lo, hi, left_cens, right_cens = _fit_rho_point(p1, p2, y1b, y2b)

    if blocks is None:
        return RhoFit(rho, lo, hi, left_cens, right_cens,
                      "profile_likelihood_independent_pairs", n, n,
                      "not_identified" if left_cens and right_cens else "estimated")

    block_labels = _vector("blocks", blocks, length=n, finite=False, dtype=object)
    unique_blocks = np.unique(block_labels)
    nb = len(unique_blocks)
    if nb < 20:
        return RhoFit(rho, None, None, False, False, "cluster_bootstrap_unavailable_lt20_blocks",
                      n, nb, "ci_unavailable")
    if not isinstance(bootstrap_reps, int) or bootstrap_reps < 100:
        raise ValueError("bootstrap_reps >= 100 attendu")
    rng = np.random.default_rng(random_seed)
    rows_by_block = [np.flatnonzero(block_labels == b) for b in unique_blocks]
    estimates = []
    for _ in range(bootstrap_reps):
        sampled = rng.integers(0, nb, size=nb)
        ix = np.concatenate([rows_by_block[j] for j in sampled])
        try:
            est = _fit_rho_point(p1[ix], p2[ix], y1b[ix], y2b[ix])[0]
            if np.isfinite(est):
                estimates.append(est)
        except (ValueError, RuntimeError, ArithmeticError):  # v0.6 F-03 : ArithmeticError (bvn hors Fréchet)
            continue
    if len(estimates) < max(50, int(0.8 * bootstrap_reps)):
        return RhoFit(rho, None, None, False, False, "cluster_bootstrap_failed",
                      n, nb, "ci_unavailable")
    low, high = np.quantile(estimates, [0.025, 0.975])
    return RhoFit(rho, float(low), float(high), bool(low <= -0.995), bool(high >= 0.995),
                  f"cluster_bootstrap_percentile_{bootstrap_reps}", n, nb, "estimated")


# -----------------------------------------------------------------------------
# Risque commun plateforme / collatéral
# -----------------------------------------------------------------------------
@dataclass(frozen=True)
class PlatformExposure:
    platform: str
    contract_set: str
    collateral_unit: str
    as_of: str
    available_units: float
    locked_units: float
    unsettled_units: float
    gross_units: float
    gross_usd: float | None
    frozen_units: float
    frozen_usd: float | None
    haircut_loss_usd: tuple[tuple[float, float], ...] | None
    status: Literal["validated", "unvalidated", "unavailable"]


def platform_exposure(rows: Iterable[Mapping], *, haircut_rates=(0.05, 0.10, 0.20)) -> list[PlatformExposure]:
    """Agrège le risque commun de collatéral sans inventer de probabilité de défaut.

    Chaque ligne doit fournir platform, contract_set, collateral_unit, as_of,
    available_collateral, locked_collateral, unsettled_collateral,
    collateral_price_usd (nullable) et quality. Les instants sont normalisés en UTC.
    Les snapshots différents restent séparés ; plusieurs prix USD contradictoires
    pour le même instant rendent la valorisation USD indisponible. Le gel est une
    valeur immobilisée, pas une perte ; les haircuts sont des scénarios déterministes.
    """
    rates = _vector("haircut_rates", haircut_rates)
    if len(rates) == 0 or ((rates < 0) | (rates > 1)).any():
        raise ValueError("haircut_rates non vide dans [0,1] requis")
    groups: dict[tuple[str, str, str, str], dict] = {}
    required = {"platform", "contract_set", "collateral_unit", "as_of", "available_collateral",
                "locked_collateral", "unsettled_collateral", "collateral_price_usd", "quality"}
    for row in rows:
        if not isinstance(row, Mapping) or not required.issubset(row.keys()):
            raise ValueError(f"ligne plateforme incomplète ; champs requis : {sorted(required)}")
        as_of_raw = row["as_of"]
        if isinstance(as_of_raw, datetime):
            instant = as_of_raw
        elif isinstance(as_of_raw, str):
            try:
                instant = datetime.fromisoformat(as_of_raw.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("as_of doit être un timestamp ISO-8601 avec fuseau") from exc
        else:
            raise ValueError("as_of doit être un timestamp ISO-8601 avec fuseau")
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError("as_of doit inclure un fuseau horaire")
        as_of = instant.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
        key = (str(row["platform"]), str(row["contract_set"]), str(row["collateral_unit"]), as_of)
        if not all(key):
            raise ValueError("plateforme, contract_set, collateral_unit et as_of doivent être renseignés")
        values = [float(row[k]) for k in ("available_collateral", "locked_collateral", "unsettled_collateral")]
        if not np.isfinite(values).all() or any(v < 0 for v in values):
            raise ValueError("expositions de collatéral finies et >= 0 attendues")
        price_raw = row["collateral_price_usd"]
        price = None if price_raw is None else float(price_raw)
        if price is not None and (not np.isfinite(price) or price < 0):
            raise ValueError("collateral_price_usd doit être >= 0 ou None")
        quality = row["quality"]
        if quality not in ("ok", "stale", "partial", "unavailable"):
            raise ValueError("qualité de snapshot inconnue")
        g = groups.setdefault(key, {"available": 0.0, "locked": 0.0, "unsettled": 0.0,
                                    "price": None, "price_conflict": False,
                                    "has_missing_price": False, "quality": "validated"})
        a, l, u = values
        g["available"] += a; g["locked"] += l; g["unsettled"] += u
        if price is None:
            if a + l + u > 0:
                g["has_missing_price"] = True
        else:
            if g["price"] is None:
                g["price"] = price
            elif not np.isclose(g["price"], price, rtol=0.0, atol=1e-8):
                g["price_conflict"] = True
        if quality == "unavailable":
            g["quality"] = "unavailable"
        elif quality != "ok" and g["quality"] != "unavailable":
            g["quality"] = "unvalidated"
    result = []
    for (platform, contract_set, unit, as_of), g in sorted(groups.items()):
        total_units = g["available"] + g["locked"] + g["unsettled"]
        missing = g["has_missing_price"] or g["price"] is None
        price_conflict = g["price_conflict"]
        status = "unavailable" if g["quality"] == "unavailable" else (
            "unvalidated" if missing or price_conflict or g["quality"] != "validated" else "validated")
        # v0.6 F-02 : un snapshot `unavailable` ne produit aucun chiffre USD (v0.5 en affichait).
        no_usd = missing or price_conflict or status == "unavailable"
        gross_usd = None if no_usd else float(total_units * g["price"])
        frozen_usd = None if no_usd else float((g["locked"] + g["unsettled"]) * g["price"])
        haircuts = None if no_usd else tuple((float(r), float(gross_usd * r)) for r in rates)
        result.append(PlatformExposure(platform, contract_set, unit, as_of,
                                       float(g["available"]), float(g["locked"]),
                                       float(g["unsettled"]), float(total_units),
                                       gross_usd, float(g["locked"] + g["unsettled"]),
                                       frozen_usd, haircuts, status))
    return result


# -----------------------------------------------------------------------------
# Frais, Kelly simple, consensus et puissance
# -----------------------------------------------------------------------------
def taker_fee(shares: float, price: float, rate: float) -> float:
    """Formule taker documentée ; le taux doit être fourni par le marché."""
    shares, price, rate = float(shares), float(price), float(rate)
    if not all(np.isfinite(v) for v in (shares, price, rate)) or shares < 0 or not 0 <= price <= 1 or rate < 0:
        raise ValueError("shares >= 0, price dans [0,1], rate >= 0")
    return float(shares * rate * price * (1.0 - price))


def kelly_fraction(p_win_prudent: float, unit_cost: float) -> float:
    """Kelly binaire du token acheté, avec sa propre probabilité et son propre coût."""
    p, c = float(p_win_prudent), float(unit_cost)
    if not np.isfinite(p) or not np.isfinite(c) or not 0 <= p <= 1 or not 0 < c < 1:
        raise ValueError("probabilité dans [0,1] et coût dans ]0,1[ requis")
    return max(0.0, (p - c) / (1.0 - c))


def consensus(p_mkt: float, p_forecasters, p_mkt_at_submission, weights, beta: float,
              *, tick_size: float | None = None, base_clip: float = 0.001) -> float:
    """Consensus ancré au marché ; poids nuls ou absents => beta effectif nul.

    Les probabilités sont bornées par le clipping de base et, si fourni, par le
    pas minimal de cotation. Ce clipping doit être journalisé dans le rapport.
    """
    p_mkt = float(p_mkt)
    beta = float(beta)
    base_clip = float(base_clip)
    if not np.isfinite(p_mkt) or not 0 <= p_mkt <= 1 or not np.isfinite(beta):
        raise ValueError("p_mkt dans [0,1] et beta fini requis")
    if not np.isfinite(base_clip) or not 0 < base_clip < 0.5:
        raise ValueError("base_clip dans ]0,0.5[ requis")
    lo, hi = base_clip, 1.0 - base_clip
    if tick_size is not None:
        tick = float(tick_size)
        if not np.isfinite(tick) or not 0 < tick < 0.5:
            raise ValueError("tick_size dans ]0,0.5[ requis")
        lo, hi = max(lo, tick), min(hi, 1.0 - tick)
    pf = _vector("p_forecasters", p_forecasters)
    ps = _vector("p_mkt_at_submission", p_mkt_at_submission, length=len(pf))
    w = _vector("weights", weights, length=len(pf))
    if ((pf < 0) | (pf > 1) | (ps < 0) | (ps > 1)).any() or (w < 0).any():
        raise ValueError("probabilités dans [0,1], poids >= 0")
    # Ne pas imposer un clipping de frontière si le pas de cotation est inconnu.
    # Les probabilités déjà dans l'intervalle de base restent utilisables ; en
    # revanche, corriger 0/1 ou une quote extrême sans tick_size serait silencieux.
    raw_probs = np.concatenate(([p_mkt], pf, ps))
    if tick_size is None and ((raw_probs < lo) | (raw_probs > hi)).any():
        raise ValueError("tick_size inconnu : clipping de frontière interdit sans métadonnée")
    pm = float(np.clip(p_mkt, lo, hi))
    if not len(w) or float(w.sum()) <= 0:
        return pm
    pf = np.clip(pf, lo, hi)
    ps = np.clip(ps, lo, hi)
    signal = logit(pf) - logit(ps)
    weighted_signal = float(np.average(signal, weights=w))
    return float(expit(logit(pm) + beta * weighted_signal))


def blocks_needed(bss: float, alpha: float = 0.05, power: float = 0.8) -> int:
    """Plancher optimiste de blocs indépendants (prévisionniste connaissant p vraie)."""
    bss, alpha, power = float(bss), float(alpha), float(power)
    if not np.isfinite(bss) or not 0 < bss < 1:
        raise ValueError("0 < bss < 1 requis")
    if not np.isfinite(alpha) or not 0 < alpha < 0.5:
        raise ValueError("alpha dans ]0,0.5[ requis pour le test unilatéral")
    if not np.isfinite(power) or not 0.5 < power < 1:
        raise ValueError("power dans ]0.5,1[ requis")
    z = norm.ppf(1.0 - alpha) + norm.ppf(power)
    return int(ceil(4.0 * z * z * (1.0 - bss) / bss))


def blocks_needed_planning(bss: float, *, design_effect: float = 1.0,
                           skill_retention: float = 1.0,
                           alpha: float = 0.05, power: float = 0.8) -> int:
    """Scénario de planification, pas un estimateur universel.

    Multiplie le plancher par le design effect et divise par skill_retention².
    `skill_retention` et `design_effect` doivent venir d'une simulation ou de
    données pilote, jamais de constantes arbitraires présentées comme des faits.
    """
    de, sr = float(design_effect), float(skill_retention)
    if not np.isfinite(de) or de < 1 or not np.isfinite(sr) or not 0 < sr <= 1:
        raise ValueError("design_effect >= 1 et skill_retention dans ]0,1] requis")
    return int(ceil(blocks_needed(bss, alpha, power) * de / (sr * sr)))


# Sous-modules ajoutés en v0.6 (importés en fin de fichier : ils utilisent le noyau ci-dessus).
from .backtest import LRTest, christoffersen_cc, christoffersen_independence, kupiec_pof  # noqa: E402
from .blocks import (BlockBounds, PortfolioESBounds, expected_loss_range,  # noqa: E402
                     logical_blocks, portfolio_es_bounds)
from .copula import (mc_standard_error, n_equiv_stability,
                     simulate_portfolio_outcomes, ScenarioSimulationResult)  # noqa: E402
from .liquidity import (ExitValue, book_status, days_to_liquidate, depth_at_slippage,  # noqa: E402
                        liquidation_value, merge_pair_value)
from .returns import annualised_return, expected_return, return_if_win, unit_cost  # noqa: E402
from .scoring import brier, bss, bss_shrunk  # noqa: E402

__all__ = [
    "CorrelationRepair", "ESBoundsResult", "HorizonResult", "MarginalReconciliation", "PlatformExposure", "RhoFit",
    "AdmissibleStateSpace", "admissible_state_space", "validate_risk_state_space", "admissible_states",
    "blocks_needed", "blocks_needed_planning", "bvn_cdf", "consensus",
    "es_bounds", "es_max_additive", "expected_loss_additive", "extreme_stress_table",
    "fit_rho", "horizon_pnl", "horizon_simulation", "kelly_fraction", "n_eff_signal", "n_equiv",
    "pnl_by_state", "reconcile_marginals", "repair_correlation_higham", "stress_correlation",
    "taker_fee", "var_es", "platform_exposure",
    # v0.6
    "LRTest", "christoffersen_cc", "christoffersen_independence", "kupiec_pof",
    "BlockBounds", "PortfolioESBounds", "expected_loss_range", "logical_blocks", "portfolio_es_bounds",
    "mc_standard_error", "n_equiv_stability", "simulate_portfolio_outcomes", "ScenarioSimulationResult",
    "ExitValue", "book_status", "days_to_liquidate", "depth_at_slippage", "liquidation_value", "merge_pair_value",
    "annualised_return", "expected_return", "return_if_win", "unit_cost",
    "brier", "bss", "bss_shrunk",
]
