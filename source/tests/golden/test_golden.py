"""Jeu de référence du §5.12 (v0.6). Lancer : pytest -q tests/golden

Porte les 27 tests du jeu v0.4 sur l'API v0.5/v0.6 (`es_bounds` retourne un `ESBoundsResult`)
et ajoute les régressions des défauts F-nn trouvés à l'audit du patch v0.5.
"""
import numpy as np
import pytest
from hypothesis import given, settings, strategies as st
from scipy.stats import multivariate_normal, norm

import polyrisk.formulas as f


def equi(n, rho):
    return (1 - rho) * np.eye(n) + rho * np.ones((n, n))


def neq(phi, qty=None, side=None, p=None):
    n = len(phi)
    return f.n_equiv(np.ones(n) if qty is None else qty, np.ones(n) if side is None else side,
                     np.full(n, 0.5) if p is None else p, phi)


def bounds(states, p, loss, alpha=0.95):
    r = f.es_bounds(states, p, loss, alpha)
    assert r.es_min_status == "computed" and r.es_max_status == "computed"
    return r.es_min, r.es_max


# --- Concentration -------------------------------------------------------------
@pytest.mark.parametrize("rho, expected", [(0, 5), (1e-6, 5.0), (0.001, 4.980), (0.5, 5 / 3), (1, 1)])
def test_n_equiv_is_continuous(rho, expected):
    assert neq(equi(5, rho))[0] == pytest.approx(expected, abs=1e-3)


def test_v03_enb_regression():
    """Documente le défaut corrigé : l'ENB sur composantes principales saute de 5 à 1."""
    def enb_v03(cov, h):
        lam, e = np.linalg.eigh(cov)
        c = np.clip(lam, 0, None) * (e.T @ h) ** 2
        p = c[c > 1e-10 * c.sum()] / c.sum()
        return np.exp(-(p * np.log(p)).sum())
    assert enb_v03(0.25 * np.eye(5), np.ones(5)) == pytest.approx(5)
    assert enb_v03(0.25 * equi(5, 1e-6), np.ones(5)) == pytest.approx(1)


def test_blocks_unequal_sizes_and_hedges():
    two_blocks = np.block([[np.ones((2, 2)), np.zeros((2, 2))], [np.zeros((2, 2)), np.ones((2, 2))]])
    assert neq(two_blocks)[0] == pytest.approx(2)
    assert neq(np.eye(3), qty=[3, 1, 1])[0] == pytest.approx(25 / 11)
    assert neq(equi(2, 1), side=[1, -1]) == (None, "fully_hedged")
    assert neq(equi(2, 0.9), side=[1, -1])[1] == "net_hedge"
    assert neq(np.eye(2), qty=[0, 0]) == (None, "undefined")


def test_invalid_matrix_rejected():
    with pytest.raises(ValueError):
        neq(np.array([[1, 0.9, -0.9], [0.9, 1, 0.9], [-0.9, 0.9, 1]]))


@settings(max_examples=60, deadline=None)
@given(st.integers(2, 6), st.floats(0, 1), st.floats(0.1, 100))
def test_n_equiv_bounds_and_split_invariance(n, rho, q):
    qty = np.ones(n)
    qty[0] = q
    value = neq(equi(n, rho), qty=qty)[0]
    assert 1 - 1e-9 <= value <= n + 1e-9
    split = np.eye(n + 1)
    split[:n, :n] = equi(n, rho)
    split[n, :n] = split[:n, n] = equi(n, rho)[0]
    split[n, 0] = split[0, n] = 1
    q2 = np.append(qty, q / 2)
    q2[0] = q / 2
    assert neq(split, qty=q2)[0] == pytest.approx(value, rel=1e-6)


def test_two_extreme_positions_are_not_four_independent_bets():
    """Limite documentée : N_eq est fondé sur la variance, deux p=0,97 indépendants donnent 2."""
    value, status = f.n_equiv([1, 1], [1, 1], [0.97, 0.97], np.eye(2))
    assert (value, status) == (pytest.approx(2.0), "ok")


# --- Blocs logiques et tables de paiement ------------------------------------------
def test_no_on_every_outcome_is_riskless():
    s = f.admissible_states(3, [("exactly_one", [0, 1, 2])])
    pnl = f.pnl_by_state(s, [(i, -1, 100, 0.65) for i in range(3)])
    assert np.allclose(pnl, 100 * (2 - 3 * 0.65))


def test_implication_and_combo():
    s = f.admissible_states(2, [("implies", 0, 1)])
    assert not ((s[:, 0] == 1) & (s[:, 1] == 0)).any()
    all_states = f.admissible_states(2)
    pnl = f.pnl_by_state(all_states, [], combos=[([(0, 1), (1, 1)], 10, 0.25)], combo_rule="all_or_nothing")
    assert sorted(pnl) == pytest.approx([-2.5, -2.5, -2.5, 7.5])


def test_fractional_settlement_and_complementary_no():
    s = f.admissible_states(1)
    pnl = f.pnl_by_state(s, [(0, 1, 10, 0.4), (0, -1, 10, 0.6)], payout_yes=[0.5])
    assert np.allclose(pnl, 10 * (0.5 - 0.4) + 10 * (0.5 - 0.6))


# --- VaR / ES ---------------------------------------------------------------------
def test_es_with_atom():
    var, es = f.var_es([-0.03, 0.97], [0.97, 0.03])
    assert (var, es) == (pytest.approx(-0.03), pytest.approx(0.57))


def test_f01_var_has_float_tolerance():
    """v0.6 F-01 : 10 atomes de 0,1, alpha=0,9 => VaR = 8 (v0.5 renvoyait 9 : cumsum[8]=0,8999999999999999)."""
    var, es = f.var_es(np.arange(10.0), np.full(10, 0.1), alpha=0.9)
    assert var == 8.0
    assert es == pytest.approx(9.0)
    var20, es20 = f.var_es(np.arange(20.0), np.full(20, 0.05), alpha=0.95)
    assert var20 == 18.0 and es20 == pytest.approx(19.0)


def test_var_es_is_invariant_to_atom_order_and_merging():
    loss = np.array([3.0, -1.0, 2.0, 2.0, 0.0])
    prob = np.array([0.1, 0.4, 0.15, 0.15, 0.2])
    a = f.var_es(loss, prob, 0.8)
    perm = np.array([4, 2, 0, 3, 1])
    b = f.var_es(loss[perm], prob[perm], 0.8)
    merged = f.var_es([3.0, -1.0, 2.0, 0.0], [0.1, 0.4, 0.3, 0.2], 0.8)
    assert a == pytest.approx(b) and a == pytest.approx(merged)


def test_es_bounds_without_correlation():
    s = f.admissible_states(2)
    loss = -f.pnl_by_state(s, [(0, 1, 1, 0.5), (1, 1, 1, 0.5)])
    lo, hi = bounds(s, [0.5, 0.5], loss)
    assert (lo, hi) == (pytest.approx(0, abs=1e-8), pytest.approx(1))


def test_es_bounds_with_logical_constraint():
    space = f.admissible_state_space(2, [("excludes", 0, 1)])
    s = space.states
    loss = -f.pnl_by_state(s, [(0, 1, 1, 0.5), (1, 1, 1, 0.5)])
    lo, hi = bounds(space, [0.5, 0.5], loss)
    assert (lo, hi) == (pytest.approx(0, abs=1e-8), pytest.approx(0, abs=1e-8))
    with pytest.raises(ValueError):
        f.es_bounds(space, [0.7, 0.7], loss)


def test_es_upper_bound_dominates_independence():
    s = f.admissible_states(5)
    p = np.array([0.9, 0.8, 0.6, 0.5, 0.2])
    loss = -f.pnl_by_state(s, [(i, 1, 10 + i, p[i]) for i in range(5)])
    indep = np.prod(np.where(s == 1, p, 1 - p), axis=1)
    low, high = bounds(s, p, loss)
    assert low - 1e-8 <= f.var_es(loss, indep)[1] <= high + 1e-8


def test_es_max_additive_matches_lp_without_constraints():
    p, q, side, c = [0.9, 0.8, 0.6, 0.5], [10, 20, 30, 40], [1, -1, 1, -1], [0.9, 0.2, 0.6, 0.5]
    s = f.admissible_states(4)
    loss = -f.pnl_by_state(s, [(i, side[i], q[i], c[i]) for i in range(4)])
    assert bounds(s, p, loss)[1] == pytest.approx(f.es_max_additive(p, q, side, c), abs=1e-7)


def test_es_bounds_statuses_are_explicit():
    s = f.admissible_states(3)
    loss = -f.pnl_by_state(s, [(i, 1, 10 + 3 * i, 0.5) for i in range(3)])
    r = f.es_bounds(s, [0.5] * 3, loss, max_loss_levels=2)
    assert r.es_min is None and r.es_min_status == "too_many_loss_levels" and r.es_max_status == "computed"


# --- Stress, copules, horizon -----------------------------------------------------
def test_stress_makes_losses_coincide():
    r = f.stress_correlation(np.eye(2), [1, -1], 1.0)
    assert r[0, 1] == -1

    def both_lose(rho):  # YES A et NO B à p = 0,5 : P(double perte) = P(Z_A > 0, Z_B <= 0)
        return 0.5 - f.bvn_cdf(0, 0, rho)[0]
    assert both_lose(-0.5) > both_lose(0) > both_lose(0.5)


def test_copula_reference_values():
    assert f.bvn_cdf(0, 0, 0.8)[0] == pytest.approx(0.397584, abs=1e-6)
    a, b = norm.ppf(0.2), norm.ppf(0.7)
    ref = multivariate_normal.cdf([a, b], cov=[[1, 0.7012], [0.7012, 1]])
    assert f.bvn_cdf(a, b, 0.7012)[0] == pytest.approx(ref, abs=1e-6)
    phi = (ref - 0.14) / np.sqrt(0.2 * 0.8 * 0.7 * 0.3)
    assert phi == pytest.approx(0.30, abs=1e-4)


def test_t_copula_changes_nothing_at_half():
    rng = np.random.default_rng(7)
    z = rng.multivariate_normal(np.zeros(4), equi(4, 0.6), 100_000)
    t = z / np.sqrt(rng.chisquare(5, (100_000, 1)) / 5)
    assert np.array_equal(z <= 0, t <= 0)


def test_horizon_is_a_martingale():
    rng = np.random.default_rng(3)
    result = f.horizon_pnl([0.03, 0.7], [100, 50], [1, -1], rng.standard_t(3, (2000, 2)) * 0.2)
    assert result.status == "unvalidated"  # le statut ne peut plus être perdu par le wrapper
    assert result.observations == 2000 and result.max_abs_shift >= 0
    assert result.pnl.mean() == pytest.approx(0, abs=1e-8)
    with pytest.raises(ValueError):
        result.pnl[0] = 100.0
    with pytest.raises(ValueError):
        result.recentering_shifts[0] = 100.0


def test_fit_rho_recovers_truth():
    rng = np.random.default_rng(11)
    n = 4000
    p1, p2 = rng.uniform(0.1, 0.9, n), rng.uniform(0.1, 0.9, n)
    z = rng.multivariate_normal([0, 0], [[1, 0.5], [0.5, 1]], n)
    fit = f.fit_rho(p1, p2, z[:, 0] <= norm.ppf(p1), z[:, 1] <= norm.ppf(p2))
    rho, lo, hi = fit
    assert rho == pytest.approx(0.5, abs=0.08) and lo < rho < hi and fit.status == "estimated"


# --- Sizing et crowd --------------------------------------------------------------
def test_kelly_uses_bought_side_cost():
    assert f.kelly_fraction(0.50, 0.40) == pytest.approx(1 / 6)
    # YES bid 0,38 / ask 0,40 : un NO coûte 0,62 et non 0,60.
    assert 0.25 * f.kelly_fraction(0.65, 0.62) == pytest.approx(0.019737, abs=1e-6)
    assert 0.25 * f.kelly_fraction(0.65, 0.60) == pytest.approx(0.03125)


def test_fee_and_return():
    assert f.taker_fee(100, 0.5, 0.05) == pytest.approx(1.25)
    assert f.annualised_return(f.expected_return(0.97, 0.95), 30) == pytest.approx(0.2561, abs=1e-4)


def test_consensus_anchored_on_market():
    assert f.consensus(0.4, [0.7, 0.6], [0.4, 0.4], [1, 1], beta=0, tick_size=0.01) == pytest.approx(0.4)
    assert f.consensus(0.4, [0.7, 0.6], [0.4, 0.4], [1, 1], beta=1, tick_size=0.01) == pytest.approx(0.65167, abs=1e-5)


@pytest.mark.parametrize("bss, n", [(0.01, 2449), (0.02, 1212), (0.05, 470), (0.10, 223)])
def test_power(bss, n):
    assert f.blocks_needed(bss) == n


def test_es_bounds_rejects_unattested_incomplete_state_tables():
    # QNT-01: un sous-ensemble arbitraire ne doit jamais resserrer silencieusement les bornes.
    full = f.admissible_states(2)
    incomplete = full[[0, 3]]
    with pytest.raises(ValueError, match="incomplet/non attesté"):
        f.es_bounds(incomplete, [0.5, 0.5], [0.0, 0.0])
    space = f.admissible_state_space(2, [("exactly_one", [0, 1])])
    with pytest.raises(ValueError, match="fingerprint invalide|altéré"):
        altered = space.states.copy()
        altered[0, 1] = 0
        forged = f.AdmissibleStateSpace(space.n_markets, space.constraints, altered, space.fingerprint)
        f.es_bounds(forged, [0.5, 0.5], [0.0, 1.0])
