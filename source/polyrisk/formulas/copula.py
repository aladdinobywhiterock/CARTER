"""Simulateur de copule gaussienne / t d'issues binaires (spec §5.5, v0.6) et stabilité de N_eq (§8).

Le simulateur est déterministe à graine fixée. Il sépare l'erreur Monte Carlo
(`mc_standard_error`, réductible par le nombre de tirages) de l'incertitude de modèle.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import numpy as np
from scipy.stats import norm, t as student_t

from ._checks import _check_corr, _vector


def _simulate_outcomes_unconstrained(p_yes, corr, n_draws: int, *, kind: str = "gaussian", nu: float = 5.0,
                      seed: int = 0) -> np.ndarray:
    """Tirages d'issues YES (1) / NO (0) : I_i = 1[T_i <= F^-1(p_i)].

    Fonction interne réservée à l'orchestrateur : aucune contrainte logique dure
    n'est acceptée ici. Le point d'entrée de portefeuille est
    `simulate_portfolio_outcomes`, qui refuse ce chemin lorsqu'une contrainte est
    présente. Les marges valent p_i exactement ; R doit être PSD.
    """
    r = _check_corr(corr)
    n = len(r)
    p = _vector("p_yes", p_yes, length=n)
    if ((p < 0) | (p > 1)).any():
        raise ValueError("p_yes dans [0,1]")
    if isinstance(n_draws, bool) or not isinstance(n_draws, (int, np.integer)) or n_draws < 1:
        raise ValueError("n_draws >= 1 attendu")
    if kind not in ("gaussian", "t"):
        raise ValueError("kind dans {'gaussian','t'}")
    if kind == "t" and (not np.isfinite(nu) or nu <= 2):
        raise ValueError("nu > 2 attendu pour la copule t")
    rng = np.random.Generator(np.random.PCG64(seed))
    vals, vecs = np.linalg.eigh(r)
    root = vecs * np.sqrt(np.clip(vals, 0.0, None))
    z = rng.standard_normal((int(n_draws), n)) @ root.T
    if kind == "gaussian":
        return (z <= norm.ppf(p)).astype(np.int8)
    w = rng.chisquare(nu, size=(int(n_draws), 1))
    return ((z / np.sqrt(w / nu)) <= student_t.ppf(p, nu)).astype(np.int8)


def mc_standard_error(prob: float, n_draws: int) -> float:
    """Erreur-type Monte Carlo d'une probabilité estimée par n tirages indépendants."""
    p = float(prob)
    if not 0 <= p <= 1 or n_draws < 1:
        raise ValueError("prob dans [0,1] et n_draws >= 1 requis")
    return float(np.sqrt(p * (1 - p) / n_draws))


def n_equiv_stability(qty, side, p_yes, phi, *, price_shift: float = 0.02, phi_noise: float = 0.0,
                      n_draws: int = 200, seed: int = 0) -> dict:
    """Stabilité de N_eq sous perturbation uniforme des prix (± price_shift) et bruit sur φ.

    Le bruit sur φ est symétrique, puis la matrice est réparée par Higham ; une matrice
    réparée reste signalée dans `n_repaired`. Retourne min, max, médiane, étendue relative
    et le nombre de tirages exploitables (statut `ok` / `net_hedge`).
    """
    from . import n_equiv, repair_correlation_higham

    phi = _check_corr(phi)
    n = len(phi)
    p = _vector("p_yes", p_yes, length=n)
    if not np.isfinite(price_shift) or not 0 <= price_shift < 0.5 or not np.isfinite(phi_noise) or phi_noise < 0:
        raise ValueError("price_shift dans [0,0.5[ et phi_noise >= 0 requis")
    rng = np.random.default_rng(seed)
    values, repaired = [], 0
    for _ in range(int(n_draws)):
        pp = np.clip(p + rng.uniform(-price_shift, price_shift, n), 1e-6, 1 - 1e-6)
        m = phi.copy()
        if phi_noise > 0:
            e = rng.normal(0, phi_noise, (n, n))
            m = np.clip(m + (e + e.T) / 2, -1, 1)
            fix = repair_correlation_higham(m)
            repaired += fix.status == "repaired"
            m = fix.matrix
        v, status = n_equiv(qty, side, pp, m)
        if v is not None and status in ("ok", "net_hedge"):
            values.append(v)
    if not values:
        return {"status": "unavailable", "n_valid": 0}
    arr = np.asarray(values)
    med = float(np.median(arr))
    return {"status": "ok", "n_valid": len(arr), "n_repaired": int(repaired), "min": float(arr.min()),
            "max": float(arr.max()), "median": med, "relative_range": float((arr.max() - arr.min()) / med)}


@dataclass(frozen=True)
class ScenarioSimulationResult:
    """Échantillons de scénarios immuables avec provenance suffisante au rejeu."""
    outcomes: np.ndarray
    model_kind: str
    state_space_fingerprint: str | None
    n_draws: int
    marginal_probabilities: np.ndarray
    state_probabilities: np.ndarray | None
    rng_seed: int
    rng_algorithm: str
    correlation_fingerprint: str | None
    distribution_fingerprint: str | None
    model_parameters: tuple[tuple[str, str], ...]


def _seed_value(seed) -> int:
    if isinstance(seed, bool) or not isinstance(seed, (int, np.integer)):
        raise ValueError("seed doit être un entier non booléen")
    value = int(seed)
    if not 0 <= value < 2**128:
        raise ValueError("seed doit appartenir à [0, 2**128[")
    return value


def _fingerprint_array(value: np.ndarray, *, prefix: bytes = b"") -> str:
    """Fingerprint canonique incluant type et forme, pas seulement les octets aplatis."""
    arr = np.ascontiguousarray(np.asarray(value, dtype="<f8"))
    shape = json.dumps({"dtype": "<f8", "shape": list(arr.shape)},
                       sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(prefix + shape + b"\0" + arr.tobytes()).hexdigest()


def simulate_portfolio_outcomes(p_yes, corr=None, n_draws: int = 0, *, constraints=(),
                                state_probabilities=None, kind: str = "gaussian",
                                nu: float = 5.0, seed: int = 0,
                                marginal_tol: float = 1e-9) -> ScenarioSimulationResult:
    """Orchestrateur sûr pour les scénarios de portefeuille.

    - Sans contrainte logique dure : délègue à la copule gaussienne/t.
    - Avec contrainte logique : refuse la copule binaire générique. Il exige une
      loi catégorielle explicite sur l'espace d'états admissibles, dont les marges
      doivent correspondre à p_yes. Il ne fabrique pas une loi conditionnelle
      arbitraire et ne projette pas silencieusement les probabilités.

    La loi catégorielle reste un modèle à calibrer ; son choix et son fingerprint
    doivent être conservés dans le registre de calcul.
    """
    from . import admissible_state_space
    from ._checks import _vector

    p = _vector("p_yes", p_yes)
    seed = _seed_value(seed)
    if len(p) == 0 or ((p < 0) | (p > 1)).any():
        raise ValueError("p_yes non vide dans [0,1] attendu")
    if isinstance(n_draws, bool) or not isinstance(n_draws, (int, np.integer)) or n_draws < 1:
        raise ValueError("n_draws >= 1 attendu")
    if not np.isfinite(marginal_tol) or marginal_tol <= 0:
        raise ValueError("marginal_tol > 0 attendu")

    if constraints:
        if kind != "gaussian" or nu != 5.0:
            raise ValueError("kind/nu ne s'appliquent pas à une loi catégorielle explicite")
        if corr is not None:
            raise ValueError("la loi catégorielle contrainte n'utilise pas corr ; ne pas fournir de matrice de copule")
        if state_probabilities is None:
            raise ValueError(
                "contraintes logiques dures : copule générique interdite ; "
                "une loi explicite sur l'espace admissible est requise"
            )
        space = admissible_state_space(len(p), constraints)
        pi = _vector("state_probabilities", state_probabilities, length=len(space.states))
        if (pi < 0).any() or abs(float(pi.sum()) - 1.0) > 1e-10:
            raise ValueError("state_probabilities doivent être >= 0 et sommer à 1")
        implied = pi @ space.states
        if not np.allclose(implied, p, atol=marginal_tol, rtol=0):
            raise ValueError(
                "marges p_yes incompatibles avec la loi catégorielle admissible ; "
                "réconcilier explicitement les marges avant simulation"
            )
        rng = np.random.Generator(np.random.PCG64(seed))
        chosen = rng.choice(len(space.states), size=int(n_draws), p=pi)
        samples = np.asarray(space.states[chosen], dtype=np.int8)
        samples.setflags(write=False)
        marginals = np.asarray(implied, dtype=float)
        marginals.setflags(write=False)
        pi_copy = np.asarray(pi, dtype=float).copy()
        pi_copy.setflags(write=False)
        distribution_fingerprint = _fingerprint_array(pi_copy, prefix=space.fingerprint.encode("ascii") + b"\0")
        return ScenarioSimulationResult(
            samples, "categorical_admissible_state_space", space.fingerprint, int(n_draws),
            marginals, pi_copy, seed, "PCG64", None, distribution_fingerprint,
            (("kind", "categorical"), ("state_count", str(len(space.states))),
             ("marginal_tolerance", format(float(marginal_tol), ".17g"))),
        )

    if state_probabilities is not None:
        raise ValueError("state_probabilities ne s'utilisent qu'avec des contraintes explicites")
    if corr is None:
        raise ValueError("corr est obligatoire pour la simulation par copule sans contrainte logique")
    corr_checked = _check_corr(corr)
    samples = _simulate_outcomes_unconstrained(p, corr_checked, n_draws, kind=kind, nu=nu, seed=seed)
    marginals = np.asarray(p, dtype=float).copy()
    marginals.setflags(write=False)
    samples.setflags(write=False)
    corr_fingerprint = _fingerprint_array(corr_checked)
    parameters = (("kind", kind), ("nu", format(float(nu), ".17g")) if kind == "t" else ("nu", "not_applicable"))
    return ScenarioSimulationResult(samples, f"{kind}_copula", None, int(n_draws), marginals,
                                    None, seed, "PCG64", corr_fingerprint, None, parameters)
