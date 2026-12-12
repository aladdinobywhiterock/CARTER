"""Tests des fonctions ajoutées en v0.6 (blocs, liquidité, rendement, scoring, backtest, copule)."""
import numpy as np
import pytest
from hypothesis import given, settings, strategies as st
from scipy.stats import binom, chi2, norm

import polyrisk.formulas as f


# --- Blocs logiques ------------------------------------------------------------------
def test_logical_blocks_union_find():
    assert f.logical_blocks(5, [("implies", 0, 1), ("exactly_one", [2, 3])]) == [(0, 1), (2, 3), (4,)]
    assert f.logical_blocks(4, [("implies", 0, 1), ("excludes", 1, 2)]) == [(0, 1, 2), (3,)]
    # un combo couple ses marchés même sans contrainte logique
    assert f.logical_blocks(3, [], combos=[([(0, 1), (2, -1)], 5, 0.3)]) == [(0, 2), (1,)]
    assert f.logical_blocks(3) == [(0,), (1,), (2,)]


def test_logical_blocks_rejects_malformed():
    for bad in ([("implies", 0, 0)], [("implies", 0, 9)], [("foo", 0, 1)], [("at_most_one", [])], [()]):
        with pytest.raises(ValueError):
            f.logical_blocks(3, bad)
    with pytest.raises(ValueError):
        f.logical_blocks(0)


def test_portfolio_block_too_large_is_unavailable_not_partial():
    n = 18
    legs = [(i, 1, 10, 0.5) for i in range(n)]
    out = f.portfolio_es_bounds([0.5] * n, legs, constraints=[("at_most_one", list(range(n)))], alpha=0.9)
    assert out.es_max is None and out.es_max_status == "unavailable"
    assert out.blocks[0].es_max_status == "block_too_large"


def test_portfolio_without_positions_is_zero_and_with_combo_uses_one_block():
    out = f.portfolio_es_bounds([0.5, 0.5], [], alpha=0.9)
    assert out.es_max == 0.0 and out.es_min == 0.0 and out.blocks == ()
    out = f.portfolio_es_bounds([0.5, 0.4], [], combos=[([(0, 1), (1, 1)], 10, 0.2)],
                                combo_rule="all_or_nothing", alpha=0.9)
    assert len(out.blocks) == 1 and out.es_min_status == "computed" and out.es_max >= out.es_min
    with pytest.raises(ValueError):  # règle de combo non déclarée : refus
        f.portfolio_es_bounds([0.5, 0.4], [], combos=[([(0, 1), (1, 1)], 10, 0.2)])


# --- Liquidité -----------------------------------------------------------------------
BIDS = [(0.60, 100), (0.58, 200), (0.50, 300)]


def test_liquidation_walk_and_vwap():
    r = f.liquidation_value(BIDS, 250, mid=0.62, fee_rate=0.0, max_slippage=0.5)
    assert r.status == "ok" and r.executable_fraction == 1.0
    assert r.vwap_sell == pytest.approx((100 * 0.60 + 150 * 0.58) / 250)
    assert r.slippage == pytest.approx((0.62 - r.vwap_sell) / 0.62)
    assert r.net_proceeds == pytest.approx(r.gross_proceeds)


def test_liquidation_fee_per_level():
    r = f.liquidation_value(BIDS, 100, mid=0.62, fee_rate=0.05, max_slippage=0.5)
    assert r.fees == pytest.approx(100 * 0.05 * 0.6 * 0.4) and r.net_proceeds == pytest.approx(60 - r.fees)


def test_liquidation_flags_and_slippage_cut():
    r = f.liquidation_value(BIDS, 600, mid=0.62, max_slippage=0.07)  # 0,50 exclu (-19 %), 0,58 inclus (-6,5 %)
    assert r.status == "partial" and r.executable_quantity == 300
    assert "exit_partial" in r.flags and "exit_very_illiquid" not in r.flags
    tiny = f.liquidation_value([(0.60, 10)], 1000, mid=0.62)
    assert tiny.flags == ("exit_partial", "exit_very_illiquid")
    assert f.depth_at_slippage(BIDS, 0.62, 0.07) == 300


@pytest.mark.parametrize("kwargs, reason", [
    (dict(bids=[]), "book_empty"),
    (dict(bids=BIDS, asks=[(0.59, 50)]), "book_crossed"),
    (dict(bids=BIDS, age_s=120, max_age_s=60), "book_stale"),
    (dict(bids=BIDS, max_age_s=60), "book_stale"),  # âge inconnu avec seuil exigé : jamais un feu vert implicite
])
def test_unavailable_books_never_yield_numbers(kwargs, reason):
    r = f.liquidation_value(kwargs.pop("bids"), 10, mid=0.6, **kwargs)
    assert r.status == "unavailable" and r.reason == reason and r.net_proceeds is None and r.vwap_sell is None


def test_ddl_and_pair_merge():
    assert f.days_to_liquidate(1000, 2000, 0.1) == pytest.approx(5.0)
    assert f.days_to_liquidate(1000, 0, 0.1) is None
    assert f.merge_pair_value(30, 20) == 20
    with pytest.raises(ValueError):
        f.days_to_liquidate(1, 1, 0)


@settings(max_examples=80, deadline=None)
@given(st.lists(st.tuples(st.floats(0.05, 0.95), st.floats(1, 500)), min_size=1, max_size=6),
       st.floats(1, 2000), st.floats(0.0, 0.3))
def test_liquidation_properties(levels, qty, slip):
    r = f.liquidation_value(levels, qty, mid=0.97, max_slippage=slip, fee_rate=0.02)
    if r.status == "unavailable":
        return
    assert 0 <= r.executable_quantity <= qty + 1e-9
    if r.vwap_sell is not None:
        prices = [p for p, _ in levels]
        assert min(prices) - 1e-9 <= r.vwap_sell <= max(prices) + 1e-9
        assert r.net_proceeds <= r.gross_proceeds + 1e-12
    # davantage de tolérance au slippage ne réduit jamais la part exécutable
    wide = f.liquidation_value(levels, qty, mid=0.97, max_slippage=slip + 0.1)
    assert wide.executable_fraction >= r.executable_fraction - 1e-12


# --- Rendement ---------------------------------------------------------------------
def test_return_on_capital():
    assert f.unit_cost(0.95, 0.0) == 0.95 and f.unit_cost(0.5, 0.05) == pytest.approx(0.5125)
    assert f.expected_return(0.97, 0.95) == pytest.approx(0.97 / 0.95 - 1)
    assert f.return_if_win(0.95) == pytest.approx(1 / 0.95 - 1)
    assert f.annualised_return(0.02, 30) == pytest.approx(0.02 * 365 / 30)
    assert f.annualised_return(0.02, 3) is None  # sous 7 jours : pas d'annualisation
    assert f.annualised_return(0.02, 3, min_days=1) == pytest.approx(0.02 * 365 / 3)
    for bad in (0.0, 1.0, np.nan):
        with pytest.raises(ValueError):
            f.expected_return(0.5, bad)


# --- Scoring -----------------------------------------------------------------------
def test_brier_bss_and_shrinkage():
    o = np.array([1, 0, 1, 0])
    assert f.brier([0.9, 0.2, 0.7, 0.4], o) == pytest.approx((0.01 + 0.04 + 0.09 + 0.16) / 4)
    assert f.brier([0.5] * 4, o) == pytest.approx(0.25)
    assert f.bss([0.9, 0.2, 0.7, 0.4], [0.5] * 4, o) == pytest.approx(1 - 0.075 / 0.25)
    assert f.bss([0.5] * 4, [0.5] * 4, o) == pytest.approx(0.0)
    assert f.bss([0.9, 0.1], [1.0, 0.0], [1, 0]) is None  # marché parfait : BSS indéfini
    assert f.bss_shrunk(0.10, 100, 100) == pytest.approx(0.05)
    assert f.brier([0.5], [0.5]) == 0.0  # issue 50-50 fractionnaire
    assert f.brier([0.2, 0.8], [0, 1], weights=[1, 3]) == pytest.approx((1 * 0.04 + 3 * 0.04) / 4)


def test_power_is_consistent_with_brier_scale():
    """Plancher optimiste : 4 z² (1-BSS)/BSS ; la planification multiplie, ne divise jamais."""
    assert f.blocks_needed_planning(0.05) == f.blocks_needed(0.05)
    assert f.blocks_needed(0.05) == 470
    assert f.blocks_needed_planning(0.05, design_effect=2.0) == 940 or f.blocks_needed_planning(0.05, design_effect=2.0) == 941
    assert 4 * 469 <= f.blocks_needed_planning(0.05, skill_retention=0.5) <= 4 * 471
    with pytest.raises(ValueError):
        f.blocks_needed_planning(0.05, design_effect=0.5)


# --- Kupiec / Christoffersen ---------------------------------------------------------
def test_kupiec_matches_independent_binomial_likelihood():
    n, x, q = 250, 9, 0.01
    hits = np.zeros(n, int)
    hits[:x] = 1
    ll0 = binom.logpmf(x, n, q)
    ll1 = binom.logpmf(x, n, x / n)
    expected = -2 * (ll0 - ll1)
    r = f.kupiec_pof(hits, q)
    assert r.statistic == pytest.approx(expected, rel=1e-10) and r.df == 1
    assert r.p_value == pytest.approx(chi2.sf(expected, 1)) and r.p_value < 0.01


def test_kupiec_edge_cases_zero_hits_and_perfect_rate():
    r0 = f.kupiec_pof(np.zeros(100, int), 0.05)
    assert r0.statistic == pytest.approx(-2 * 100 * np.log(0.95))  # 0·log 0 = 0
    assert f.kupiec_pof([1] + [0] * 99, 0.01).statistic == pytest.approx(0.0, abs=1e-12)


def test_christoffersen_detects_clustering_and_cc_is_the_sum():
    clustered = np.array(([1] * 5 + [0] * 45) * 5)
    spread = np.array(([1] + [0] * 9) * 25)
    q = 0.1
    assert f.christoffersen_independence(clustered).p_value < 0.001
    assert f.christoffersen_independence(spread).statistic > 0  # dépendance négative détectée aussi
    for h in (clustered, spread):
        cc = f.christoffersen_cc(h, q)
        assert cc.statistic == pytest.approx(f.kupiec_pof(h, q).statistic + f.christoffersen_independence(h).statistic)
        assert cc.df == 2
    # iid : statistiques non significatives en moyenne (taux de rejet proche de 5 %)
    rng = np.random.default_rng(1)
    rej = np.mean([f.christoffersen_independence(rng.random(500) < 0.1).p_value < 0.05 for _ in range(300)])
    assert 0.02 < rej < 0.09


def test_backtest_rejects_bad_input():
    for bad in ([0], [0, 2], [[0, 1]]):
        with pytest.raises(ValueError):
            f.kupiec_pof(bad, 0.05)
    with pytest.raises(ValueError):
        f.kupiec_pof([0, 1, 0], 1.0)


# --- Copule ------------------------------------------------------------------------
def test_copula_simulation_matches_bvn_and_marginals():
    p = np.array([0.2, 0.7, 0.5])
    r = np.array([[1, 0.6, -0.3], [0.6, 1, 0.2], [-0.3, 0.2, 1]])
    n = 400_000
    x = f.simulate_portfolio_outcomes(p, r, n, seed=5).outcomes
    assert x.shape == (n, 3) and x.dtype == np.int8
    assert x.mean(0) == pytest.approx(p, abs=4 * f.mc_standard_error(0.5, n))
    for i, j in ((0, 1), (0, 2), (1, 2)):
        a, b = norm.ppf(p[i]), norm.ppf(p[j])
        target = f.bvn_cdf(a, b, r[i, j])[0]
        both = ((x[:, i] == 1) & (x[:, j] == 1)).mean()
        assert both == pytest.approx(target, abs=4 * f.mc_standard_error(target, n))
    assert np.array_equal(x, f.simulate_portfolio_outcomes(p, r, n, seed=5).outcomes)  # déterministe


def test_scenario_result_contains_replay_provenance_and_immutable_arrays():
    p = [0.2, 0.7]
    r = np.array([[1.0, 0.25], [0.25, 1.0]])
    first = f.simulate_portfolio_outcomes(p, r, 1000, seed=2**80 + 17)
    second = f.simulate_portfolio_outcomes(p, r, 1000, seed=2**80 + 17)
    assert first.rng_seed == 2**80 + 17
    assert first.rng_algorithm == "PCG64"
    assert first.correlation_fingerprint and len(first.correlation_fingerprint) == 64
    assert first.distribution_fingerprint is None
    assert first.model_parameters == (("kind", "gaussian"), ("nu", "not_applicable"))
    assert np.array_equal(first.outcomes, second.outcomes)
    assert not first.outcomes.flags.writeable
    with pytest.raises(ValueError):
        first.outcomes[0, 0] = 0


def test_categorical_result_contains_probability_fingerprint_and_state_space():
    result = f.simulate_portfolio_outcomes(
        [0.5, 0.5], None, 100,
        constraints=[("exactly_one", [0, 1])],
        state_probabilities=[0.5, 0.5], seed=9,
    )
    assert result.rng_algorithm == "PCG64"
    assert result.correlation_fingerprint is None
    assert result.state_space_fingerprint
    assert result.distribution_fingerprint and len(result.distribution_fingerprint) == 64
    assert result.state_probabilities.sum() == pytest.approx(1.0)
    assert not result.state_probabilities.flags.writeable
    assert dict(result.model_parameters)["kind"] == "categorical"


def test_public_formula_facade_exposes_only_portfolio_scenario_orchestrator():
    assert hasattr(f, "simulate_portfolio_outcomes")
    assert not hasattr(f, "simulate_outcomes")


def test_scenario_sampler_rejects_bad_seed():
    for seed in (-1, 2**128, True, 1.5):
        with pytest.raises(ValueError):
            f.simulate_portfolio_outcomes([0.5], [[1.0]], 10, seed=seed)


def test_t_copula_has_exact_marginals_and_fatter_joint_tail():
    p = np.array([0.05, 0.05])
    r = np.array([[1, 0.5], [0.5, 1]])
    n = 600_000
    g = f.simulate_portfolio_outcomes(p, r, n, seed=1).outcomes
    t = f.simulate_portfolio_outcomes(p, r, n, kind="t", nu=4, seed=1).outcomes
    assert t.mean(0) == pytest.approx(p, abs=4e-3)
    assert (t.all(axis=1)).mean() > (g.all(axis=1)).mean() * 1.2  # dépendance de queue


def test_copula_accepts_rank_one_stress_matrix_and_rejects_non_psd():
    r = f.stress_correlation(np.eye(2), [1, -1], 1.0)
    x = f.simulate_portfolio_outcomes([0.5, 0.5], r, 1000, seed=0).outcomes
    assert ((x[:, 0] + x[:, 1]) == 1).all()  # YES A et NO B à 0,5 : exactement une des deux gagne
    with pytest.raises(ValueError):
        f.simulate_portfolio_outcomes([0.5] * 3, np.array([[1, 0.9, -0.9], [0.9, 1, 0.9], [-0.9, 0.9, 1]]), 10)
    with pytest.raises(ValueError):
        f.simulate_portfolio_outcomes([0.5, 0.5], np.eye(2), 10, kind="t", nu=2.0)


def test_n_equiv_stability():
    phi = np.eye(4)
    out = f.n_equiv_stability([1, 1, 1, 1], [1, 1, 1, 1], [0.5, 0.4, 0.6, 0.3], phi, price_shift=0.02, seed=1)
    assert out["status"] == "ok" and out["max"] <= 4 + 1e-9 and out["relative_range"] < 0.05
    noisy = f.n_equiv_stability([1, 1, 1, 1], [1, 1, 1, 1], [0.5] * 4, np.eye(4), phi_noise=0.2, n_draws=50, seed=2)
    assert noisy["n_valid"] > 0 and noisy["n_repaired"] >= 0
    assert f.n_equiv_stability([0, 0], [1, 1], [0.5, 0.5], np.eye(2))["status"] == "unavailable"
