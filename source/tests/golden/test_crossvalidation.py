"""Validations croisées : chaque calcul est comparé à une méthode indépendante (force brute,
Monte Carlo, scipy, formule fermée). Complète test_golden.py."""
import itertools

import numpy as np
import pytest
from scipy.optimize import linprog
from scipy.stats import multivariate_normal, norm

import polyrisk.formulas as f


# --- bvn_cdf contre scipy et contre la forme fermée en 0 ----------------------------
GRID = [-6, -3, -1.5, -0.3, 0, 0.4, 1.2, 3, 5]
# Couples de référence couvrant queues, signes, centre et asymétrie. Le test complet
# 9x9 par rho réalisait plus de 1 100 appels SciPy 2D sans gain de couverture utile.
BVN_PROBES = [(-6, 5), (-3, -1.5), (-1.5, 0.4), (-0.3, 1.2),
              (0, 0), (0.4, 0.4), (1.2, 3), (5, -6)]


@pytest.mark.parametrize("rho", [-0.999999, -0.999, -0.9951, -0.99, -0.5, -0.01, 0.01, 0.5, 0.9, 0.99,
                                 0.995, 0.9951, 0.999, 0.999999])
def test_bvn_matches_scipy(rho):
    cov = [[1, rho], [rho, 1]]
    worst = 0.0
    for a, b in BVN_PROBES:
        ref = multivariate_normal.cdf(
            [a, b], mean=[0, 0], cov=cov, allow_singular=True,
            maxpts=100_000, abseps=1e-10, releps=1e-10,
            rng=np.random.default_rng(20261211))
        worst = max(worst, abs(float(f.bvn_cdf(a, b, rho)[0]) - ref))
    assert worst < 2e-8, worst


@pytest.mark.parametrize("rho", [-0.9, -0.3, 0.0, 0.3, 0.8, 0.999])
def test_bvn_origin_closed_form_and_symmetry(rho):
    assert f.bvn_cdf(0, 0, rho)[0] == pytest.approx(0.25 + np.arcsin(rho) / (2 * np.pi), abs=1e-9)
    assert f.bvn_cdf(0.7, -0.2, rho)[0] == pytest.approx(f.bvn_cdf(-0.2, 0.7, rho)[0], abs=1e-12)


def test_bvn_exact_limits_and_frechet():
    assert f.bvn_cdf(0.3, 0.9, 1.0)[0] == pytest.approx(norm.cdf(0.3))
    assert f.bvn_cdf(0.3, 0.9, -1.0)[0] == pytest.approx(max(norm.cdf(0.3) + norm.cdf(0.9) - 1, 0))
    for rho in (-0.7, 0.2, 0.996):
        v = f.bvn_cdf(-0.4, 0.6, rho)[0]
        assert max(0, norm.cdf(-0.4) + norm.cdf(0.6) - 1) <= v <= min(norm.cdf(-0.4), norm.cdf(0.6))


def test_bvn_switch_at_0995_is_continuous_to_1e7():
    """La coupure 0,995 introduit un écart de l'ordre de 1e-8 (mesuré) : négligeable, documenté."""
    lo, hi = f.bvn_cdf(GRID, GRID[::-1], 0.995), f.bvn_cdf(GRID, GRID[::-1], 0.995 + 1e-12)
    assert np.max(np.abs(lo - hi)) < 1e-7


def test_bvn_rejects_bad_inputs():
    for rho in (1.0000001, -1.1, np.nan):
        with pytest.raises(ValueError):
            f.bvn_cdf(0, 0, rho)
    with pytest.raises(ValueError):
        f.bvn_cdf(np.inf, 0, 0.5)


# --- Table de stress extrême contre énumération exacte et Monte Carlo ------------------
def test_extreme_stress_table_matches_monte_carlo():
    p = np.array([0.05, 0.3, 0.5, 0.5, 0.8, 0.97])
    side = np.array([1, -1, 1, -1, 1, 1])
    st, pr = f.extreme_stress_table(p, side)
    assert pr.sum() == pytest.approx(1.0, abs=1e-12) and (pr > 0).all()
    rng = np.random.default_rng(2024)
    u = rng.standard_normal(1_000_000)
    z = norm.ppf(p)
    # Encode chaque état binaire sur 6 bits : évite np.unique(axis=0), qui trie
    # un million de lignes et rend ce test disproportionné sans ajouter de couverture.
    codes = np.zeros(len(u), dtype=np.int64)
    for j in range(len(p)):
        bit = (side[j] * u <= z[j]).astype(np.int64)
        codes |= bit << j
    counts = np.bincount(codes, minlength=1 << len(p))
    for row, prob in zip(st, pr):
        code = int(np.dot(row.astype(np.int64), 1 << np.arange(len(p), dtype=np.int64)))
        assert counts[code] / len(u) == pytest.approx(prob, abs=4e-3)
    # les marges sont exactement p
    assert (pr @ st) == pytest.approx(p, abs=1e-12)


def test_extreme_stress_table_has_perfectly_correlated_extremes():
    st, pr = f.extreme_stress_table([0.5, 0.5], [1, -1])
    # YES A et NO B à p=0,5 : A et B ne gagnent jamais ensemble, ni ne perdent ensemble... états (1,0) et (0,1)
    assert {tuple(r) for r in st} <= {(1, 0), (0, 1)}


def test_stress_correlation_is_valid_for_all_deltas():
    r = np.array([[1, 0.3, -0.2], [0.3, 1, 0.1], [-0.2, 0.1, 1]])
    s = [1, -1, 1]
    for d in (0, 0.25, 0.5, 1):
        m = f.stress_correlation(r, s, d)
        assert np.allclose(np.diag(m), 1) and np.linalg.eigvalsh(m).min() > -1e-12
    with pytest.raises(ValueError):
        f.stress_correlation(r, s, 1.5)


# --- Higham -----------------------------------------------------------------------
def test_higham_reference_matrix():
    """Higham (2002), exemple 1 : plus proche matrice de corrélation de [[1,1,0],[1,1,1],[0,1,1]]."""
    a = np.array([[1, 1, 0], [1, 1, 1], [0, 1, 1]], dtype=float)
    out = f.repair_correlation_higham(a)
    ref = np.array([[1, 0.7607, 0.1573], [0.7607, 1, 0.7607], [0.1573, 0.7607, 1]])
    assert out.status == "repaired" and np.allclose(out.matrix, ref, atol=2e-4)
    assert out.frobenius_distance == pytest.approx(np.linalg.norm(out.matrix - a, "fro"), abs=1e-9)
    assert out.min_eigenvalue_after > -1e-8


def test_higham_leaves_valid_matrices_unchanged():
    out = f.repair_correlation_higham(np.eye(3))
    assert out.status == "unchanged" and out.frobenius_distance == 0.0


# --- ES_min / ES_max contre force brute -------------------------------------------------
def _es(loss, pi, alpha):
    return f.var_es(loss, pi, alpha)[1]


def _vertex_laws(states, p, rng, draws=400):
    """Sommets du polytope des lois compatibles, par objectifs linéaires aléatoires."""
    k = len(states)
    a_eq = np.vstack([np.ones(k), states.T.astype(float)])
    b_eq = np.concatenate([[1.0], p])
    out = []
    for _ in range(draws):
        r = linprog(rng.normal(size=k), A_eq=a_eq, b_eq=b_eq, method="highs-ds")
        if r.success:
            out.append(np.clip(r.x, 0, None))
    return out


@pytest.mark.parametrize("n, constraints, alpha", [
    (3, [], 0.8), (3, [("implies", 0, 1)], 0.7), (4, [], 0.9),
    (4, [("at_most_one", [0, 1, 2])], 0.75), (4, [("exactly_one", [0, 1, 2]), ("implies", 3, 0)], 0.6),
])
def test_es_bounds_match_brute_force(n, constraints, alpha):
    rng = np.random.default_rng(100 + n)
    space = f.admissible_state_space(n, constraints)
    s = space.states
    # marges réalisables : celles d'une loi tirée au hasard sur les états admissibles
    pi0 = rng.dirichlet(np.ones(len(s)))
    p = pi0 @ s
    legs = [(i, 1 if rng.random() < 0.5 else -1, rng.integers(5, 50), rng.uniform(0.1, 0.9)) for i in range(n)]
    loss = -f.pnl_by_state(s, legs)
    r = f.es_bounds(space, p, loss, alpha, time_budget_s=20)
    assert r.es_min_status == r.es_max_status == "computed"
    laws = _vertex_laws(s, p, rng) + [pi0]
    laws += [0.5 * a + 0.5 * b for a, b in zip(laws[::2], laws[1::2])]
    values = np.array([_es(loss, pi / pi.sum(), alpha) for pi in laws])
    # ES est concave en la loi : le minimum est atteint à un sommet, le maximum peut être intérieur.
    assert values.min() >= r.es_min - 1e-7 and values.max() <= r.es_max + 1e-7
    assert values.min() == pytest.approx(r.es_min, abs=1e-6)


def test_es_is_at_least_expected_loss():
    rng = np.random.default_rng(5)
    space = f.admissible_state_space(4, [("excludes", 0, 1)])
    s = space.states
    p = rng.dirichlet(np.ones(len(s))) @ s
    loss = -f.pnl_by_state(s, [(i, 1, 10 * (i + 1), 0.4) for i in range(4)])
    r = f.es_bounds(space, p, loss, 0.9)
    el_lo, el_hi = f.expected_loss_range(space, p, loss)
    assert el_lo == pytest.approx(el_hi, abs=1e-9)  # jambes simples : E[L] ne dépend que des marges
    assert r.es_min >= el_lo - 1e-9 and r.es_max >= r.es_min


def test_es_max_attained_by_comonotone_coupling():
    """Sans contrainte, le couplage comonotone atteint la somme des ES individuels."""
    p, q, side, c = [0.7, 0.55, 0.2], [10, 25, 40], [1, 1, -1], [0.7, 0.5, 0.8]
    s = f.admissible_states(3)
    loss = -f.pnl_by_state(s, [(i, side[i], q[i], c[i]) for i in range(3)])
    r = f.es_bounds(s, p, loss, 0.9)
    assert r.es_max == pytest.approx(f.es_max_additive(p, q, side, c, 0.9), abs=1e-7)


def test_es_min_is_not_additive_across_blocks():
    """Contre-exemple : 2 blocs, 1 YES à 0,5 chacun (q=10, c=0,5), alpha=0,5.
    Chaque bloc a ES = 5 (sa loi est imposée par sa marge). Un couplage contre-monotone des blocs
    annule la somme : ES_min(portefeuille) = 0 < 5 + 5. ES_max = 10 = somme (couplage comonotone)."""
    one = f.admissible_states(1)
    single = f.es_bounds(one, [0.5], -f.pnl_by_state(one, [(0, 1, 10, 0.5)]), 0.5)
    assert single.es_min == pytest.approx(5.0) and single.es_max == pytest.approx(5.0)
    two = f.admissible_states(2)
    joint = f.es_bounds(two, [0.5, 0.5], -f.pnl_by_state(two, [(0, 1, 10, 0.5), (1, 1, 10, 0.5)]), 0.5)
    assert joint.es_min == pytest.approx(0.0, abs=1e-8) and joint.es_max == pytest.approx(10.0)
    pf = f.portfolio_es_bounds([0.5, 0.5], [(0, 1, 10, 0.5), (1, 1, 10, 0.5)], alpha=0.5)
    assert pf.es_max == pytest.approx(10.0) and pf.es_min is None
    assert pf.es_min_status == "non_additive_across_blocks" and pf.es_floor == pytest.approx(0.0, abs=1e-8)


@pytest.mark.parametrize("seed", range(4))
def test_portfolio_es_max_is_sum_of_blocks_and_matches_full_lp(seed):
    """ES_max(portefeuille) = Σ ES_max(blocs) : vérifié contre le LP sur la table jointe complète."""
    rng = np.random.default_rng(seed)
    n = 6
    constraints = [("implies", 0, 1), ("at_most_one", [3, 4, 5])]
    space = f.admissible_state_space(n, constraints)
    s = space.states
    # marges réalisables par produit de deux lois indépendantes entre blocs
    b2 = f.admissible_states(3, [("at_most_one", [0, 1, 2])])
    # bloc {2} est un singleton (marché 2) : on construit un p réalisable bloc par bloc
    p = np.empty(n)
    # blocs réels : (0,1) / (2,) / (3,4,5)
    pa = rng.dirichlet(np.ones(3)) @ f.admissible_states(2, [("implies", 0, 1)])
    p[[0, 1]] = pa
    p[2] = rng.uniform(0.2, 0.8)
    p[[3, 4, 5]] = rng.dirichlet(np.ones(4)) @ b2
    legs = [(i, 1 if rng.random() < 0.5 else -1, int(rng.integers(5, 40)), float(rng.uniform(0.2, 0.8))) for i in range(n)]
    loss = -f.pnl_by_state(s, legs)
    full = f.es_bounds(space, p, loss, 0.9, time_budget_s=20)
    part = f.portfolio_es_bounds(p, legs, constraints=constraints, alpha=0.9, time_budget_s=20)
    assert part.es_max_status == "computed"
    assert part.es_max == pytest.approx(full.es_max, abs=1e-6)
    assert full.es_min >= part.es_floor - 1e-8  # plancher E[L] valide
    assert part.es_min_status == "non_additive_across_blocks"
    assert [b.markets for b in part.blocks] == [(0, 1), (2,), (3, 4, 5)]


# --- Réconciliation L1 --------------------------------------------------------------
def test_reconcile_marginals_l1_projection():
    space = f.admissible_state_space(2, [("excludes", 0, 1)])
    s = space.states
    r = f.reconcile_marginals([0.7, 0.7], space)
    assert r.status == "reconciled" and r.distance_l1 == pytest.approx(0.4, abs=1e-8)
    assert r.p_adjusted.sum() == pytest.approx(1.0, abs=1e-8)
    ok = f.reconcile_marginals([0.3, 0.4], space)
    assert ok.status == "already_feasible" and np.allclose(ok.p_adjusted, [0.3, 0.4])
    # l'ajustée est elle-même compatible avec les états
    f.es_bounds(space, r.p_adjusted, np.array([0.0, 1.0, 2.0]))


def test_reconcile_weights_move_the_cheaper_market():
    space = f.admissible_state_space(2, [("excludes", 0, 1)])
    r = f.reconcile_marginals([0.7, 0.7], space, weights=[1, 10])
    assert r.p_adjusted[0] == pytest.approx(0.3, abs=1e-7) and r.p_adjusted[1] == pytest.approx(0.7, abs=1e-7)


# --- Horizon -----------------------------------------------------------------------
def test_horizon_does_not_mutate_inputs_and_flags_unvalidated():
    rng = np.random.default_rng(1)
    d = rng.standard_t(4, (400, 2)) * 0.15
    d0 = d.copy()
    p = np.array([0.2, 0.6])
    r = f.horizon_simulation(p, [10, 20], [1, -1], d)
    assert np.array_equal(d, d0) and np.array_equal(p, [0.2, 0.6])
    assert r.status == "unvalidated" and r.observations == 400
    assert f.horizon_simulation(p, [10, 20], [1, -1], d, unvalidated_shift=10.0).status == "validated"
    assert f.horizon_simulation(p, [10, 20], [1, -1], d, unvalidated_shift=0.0).status == "unvalidated"
    with pytest.raises(ValueError):
        f.horizon_simulation(p, [10, 20], [1, -1], d[:100])  # historique < 250
    with pytest.raises(ValueError):
        f.horizon_simulation([0.0000001, 0.6], [10, 20], [1, -1], d)  # p au bord


# --- fit_rho -----------------------------------------------------------------------
@pytest.mark.parametrize("true_rho", [-0.7, 0.0, 0.7])
def test_fit_rho_is_unbiased_over_the_range(true_rho):
    """Biais moyen sur 12 répliques (n=1000). Mesuré hors test sur 60 répliques à n=1500 :
    biais -0,001 (rho=-0,7) et +0,004 (rho=+0,7), écart-type 0,025, couverture IC 98 %.
    Un test « l'IC d'une seule réplique contient la vérité » est volontairement évité : la graine 300
    (rho=-0,7, n=1500) donne -0,7712, confirmé par un maximum de vraisemblance indépendant
    (scipy.multivariate_normal) — c'est un tirage à 2,7 sigma, pas un défaut du module."""
    est = []
    for rep in range(12):
        rng = np.random.default_rng(7000 + rep)
        n = 1000
        p1, p2 = rng.uniform(0.15, 0.85, n), rng.uniform(0.15, 0.85, n)
        z = rng.multivariate_normal([0, 0], [[1, true_rho], [true_rho, 1]], n)
        est.append(f.fit_rho(p1, p2, z[:, 0] <= norm.ppf(p1), z[:, 1] <= norm.ppf(p2)).rho)
    assert np.mean(est) == pytest.approx(true_rho, abs=0.03)


def test_fit_rho_ci_coverage_is_near_nominal():
    """Couverture empirique de l'IC profilé à 95 % : mesurée à 92 % (n=150, 150 répliques)."""
    hits, reps = 0, 60
    for rep in range(reps):
        rng = np.random.default_rng(900 + rep)
        n = 150
        p1, p2 = rng.uniform(0.15, 0.85, n), rng.uniform(0.15, 0.85, n)
        z = rng.multivariate_normal([0, 0], [[1, 0.3], [0.3, 1]], n)
        fit = f.fit_rho(p1, p2, z[:, 0] <= norm.ppf(p1), z[:, 1] <= norm.ppf(p2))
        hits += fit.ci_low <= 0.3 <= fit.ci_high
    assert hits / reps >= 0.85  # tolérance large : 60 répliques seulement


def test_fit_rho_block_bootstrap_requires_20_blocks_and_rejects_fractional():
    rng = np.random.default_rng(3)
    n = 200
    p1, p2 = rng.uniform(0.2, 0.8, n), rng.uniform(0.2, 0.8, n)
    y1, y2 = rng.random(n) < p1, rng.random(n) < p2
    few = f.fit_rho(p1, p2, y1, y2, blocks=np.repeat(np.arange(10), 20))
    assert few.status == "ci_unavailable" and few.ci_low is None
    with pytest.raises(ValueError):
        f.fit_rho(p1, p2, np.where(y1, 1.0, 0.5), y2)


# --- Plateforme --------------------------------------------------------------------
def _row(**kw):
    base = dict(platform="polymarket", contract_set="main", collateral_unit="pUSD", as_of="2026-12-09T10:00:00Z",
                available_collateral=100.0, locked_collateral=50.0, unsettled_collateral=10.0,
                collateral_price_usd=1.0, quality="ok")
    base.update(kw)
    return base


def test_platform_exposure_basic_and_haircuts():
    (e,) = f.platform_exposure([_row(), _row(available_collateral=20.0)])
    assert e.gross_units == pytest.approx(240.0) and e.gross_usd == pytest.approx(240.0)
    assert e.frozen_usd == pytest.approx(120.0) and e.status == "validated"
    assert dict(e.haircut_loss_usd)[0.10] == pytest.approx(24.0)


def test_f02_unavailable_snapshot_has_no_usd_figures():
    (e,) = f.platform_exposure([_row(quality="unavailable")])
    assert e.status == "unavailable" and e.gross_usd is None and e.frozen_usd is None and e.haircut_loss_usd is None


def test_platform_exposure_conflicting_prices_and_naive_timestamps():
    (e,) = f.platform_exposure([_row(), _row(collateral_price_usd=0.98)])
    assert e.status == "unvalidated" and e.gross_usd is None
    with pytest.raises(ValueError):
        f.platform_exposure([_row(as_of="2026-12-09T10:00:00")])
    # deux écritures du même instant UTC sont agrégées
    out = f.platform_exposure([_row(as_of="2026-12-09T11:00:00+01:00"), _row(as_of="2026-12-09T10:00:00Z")])
    assert len(out) == 1


def test_portfolio_simulator_refuses_generic_copula_for_hard_constraints():
    with pytest.raises(ValueError, match="copule générique interdite"):
        f.simulate_portfolio_outcomes([0.5, 0.5], None, 5000,
                                      constraints=[("exactly_one", [0, 1])], seed=9)
    out = f.simulate_portfolio_outcomes([0.5, 0.5], None, 20_000,
                                        constraints=[("exactly_one", [0, 1])],
                                        state_probabilities=[0.5, 0.5], seed=9)
    assert out.model_kind == "categorical_admissible_state_space"
    assert out.state_space_fingerprint
    assert np.all(out.outcomes.sum(axis=1) == 1)
    assert out.outcomes.mean(axis=0) == pytest.approx([0.5, 0.5], abs=0.02)
    with pytest.raises(ValueError, match="marges p_yes incompatibles"):
        f.simulate_portfolio_outcomes([0.7, 0.7], None, 100,
                                      constraints=[("exactly_one", [0, 1])],
                                      state_probabilities=[0.5, 0.5])
