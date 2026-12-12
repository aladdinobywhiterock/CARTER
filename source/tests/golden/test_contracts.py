"""Contrats d'entrée : le module refuse l'incohérent au lieu de renvoyer un risque nul."""
import numpy as np
import pytest

import polyrisk.formulas as f


@pytest.mark.parametrize("call", [
    lambda: f.n_equiv([np.nan, 1], [1, 1], [0.5, 0.5], np.eye(2)),
    lambda: f.n_equiv([1, 1], [1, 0], [0.5, 0.5], np.eye(2)),
    lambda: f.n_equiv([-1, 1], [1, 1], [0.5, 0.5], np.eye(2)),
    lambda: f.n_equiv([1, 1], [1, 1], [0.5, 1.5], np.eye(2)),
    lambda: f.n_equiv([1, 1], [1, 1], [0.5, 0.5], np.array([[1, 0.5], [0.4, 1]])),
    lambda: f.n_equiv([1, 1], [1, 1], [0.5, 0.5], np.array([[0.9, 0], [0, 1]])),
    lambda: f.admissible_states(0),
    lambda: f.admissible_states(17),
    lambda: f.admissible_states(True),
    lambda: f.admissible_states(3, [("implies", 0, 3)]),
    lambda: f.admissible_states(3, [("exactly_one", [0, 0])]),
    lambda: f.admissible_states(2, [("exactly_one", [0]), ("exactly_one", [1]), ("excludes", 0, 1)]),
    lambda: f.pnl_by_state(f.admissible_states(2), [(0, 1, 1, 1.2)]),
    lambda: f.pnl_by_state(f.admissible_states(2), [(0, 2, 1, 0.5)]),
    lambda: f.pnl_by_state(f.admissible_states(2), [(5, 1, 1, 0.5)]),
    lambda: f.pnl_by_state(f.admissible_states(2), [(0, 1, np.nan, 0.5)]),
    lambda: f.pnl_by_state(f.admissible_states(2), [], combos=[([(0, 1), (1, 1)], 1, 0.5)]),
    lambda: f.pnl_by_state(f.admissible_states(2), [], payout_yes=[1.2, 0.0]),
    lambda: f.pnl_by_state(np.array([[0, 1], [0, 1]]), []),
    lambda: f.pnl_by_state(np.array([[0, 2]]), []),
    lambda: f.var_es([1, 2], [0.5, 0.4]),
    lambda: f.var_es([1, 2], [0.5, 0.5], alpha=1.0),
    lambda: f.var_es([np.nan, 2], [0.5, 0.5]),
    lambda: f.kelly_fraction(0.5, 1.0),
    lambda: f.kelly_fraction(1.2, 0.5),
    lambda: f.taker_fee(-1, 0.5, 0.05),
    lambda: f.stress_correlation(np.eye(2), [1, 1], -0.1),
    lambda: f.extreme_stress_table([0.0, 0.5], [1, 1]),
    lambda: f.extreme_stress_table([0.5, 0.5], [1, 0]),
    lambda: f.reconcile_marginals([0.5, 0.5], f.admissible_states(2), weights=[1, 0]),
    lambda: f.es_bounds(f.admissible_states(2), [0.5, 0.5], [0, 1, 1, 2], time_budget_s=0),
    lambda: f.blocks_needed(0.0),
    lambda: f.blocks_needed(0.05, alpha=0.6),
    lambda: f.n_eff_signal([1, 1], np.array([[1, 2], [2, 1]])),
])
def test_invalid_inputs_are_rejected(call):
    with pytest.raises(ValueError):
        call()


def test_accepted_numeric_types():
    s = f.admissible_states(2)
    a = f.pnl_by_state(s, [(0, 1.0, 5, 0.5), (np.int64(1), np.int64(-1), 5, 0.5)])
    b = f.pnl_by_state(s, [(0, 1, 5, 0.5), (1, -1, 5, 0.5)])
    assert np.array_equal(a, b)
    with pytest.raises(ValueError):
        f.pnl_by_state(s, [(True, 1, 5, 0.5)])  # un booléen n'est pas un index de marché


def test_product_combo_with_fractional_payout_and_all_or_nothing_refuses_fractions():
    s = f.admissible_states(2)
    pnl = f.pnl_by_state(s, [], combos=[([(0, 1), (1, 1)], 10, 0.2)], payout_yes=[0.5, np.nan], combo_rule="product")
    assert sorted(set(np.round(pnl, 9))) == [-2.0, 3.0]  # état 1 : 10*(0.5*1-0.2) = 3 ; état 0 : -2
    with pytest.raises(ValueError):
        f.pnl_by_state(s, [], combos=[([(0, 1), (1, 1)], 10, 0.2)], payout_yes=[0.5, np.nan],
                       combo_rule="all_or_nothing")


def test_consensus_edge_cases():
    # sans tick_size : une quote extrême n'est jamais corrigée silencieusement
    with pytest.raises(ValueError):
        f.consensus(0.9995, [0.7], [0.4], [1], 1.0)
    # poids nuls => beta effectif nul
    assert f.consensus(0.4, [0.7], [0.4], [0], 1.0) == pytest.approx(0.4)
    assert f.consensus(0.4, [], [], [], 1.0) == pytest.approx(0.4)
    # avec tick_size, le clipping de frontière est autorisé
    assert 0.0 < f.consensus(0.9995, [0.7], [0.4], [1], 0.5, tick_size=0.01) < 1.0


def test_n_eff_signal():
    assert f.n_eff_signal([1, 1, 1], np.eye(3)) == (pytest.approx(3.0), "ok")
    assert f.n_eff_signal([1, 1, 1], np.ones((3, 3))) == (pytest.approx(1.0), "ok")
    assert f.n_eff_signal([0, 0], np.eye(2)) == (None, "no_positive_weight")
    value, status = f.n_eff_signal([1, 1], np.array([[1, -0.5], [-0.5, 1]]))
    assert status == "negative_dependence" and value == pytest.approx(4.0)
    assert f.n_eff_signal([1, 1], np.array([[1, -1], [-1, 1]])) == (None, "singular_or_cancelling")


def test_expected_loss_additive_matches_state_table():
    p, q, side, c = [0.3, 0.8], [10, 20], [1, -1], [0.35, 0.25]
    s = f.admissible_states(2)
    loss = -f.pnl_by_state(s, [(i, side[i], q[i], c[i]) for i in range(2)])
    pi = np.prod(np.where(s == 1, p, 1 - np.array(p)), axis=1)
    assert f.expected_loss_additive(p, q, side, c) == pytest.approx(float(loss @ pi))
