"""Tests déterministes des correctifs QNT-01/QNT-03 livrés en v0.6.2."""
import numpy as np
import pytest
import polyrisk.formulas as f


def test_es_bounds_rejects_incomplete_raw_state_matrix():
    all_states = f.admissible_states(2)
    with pytest.raises(ValueError, match="incomplet/non attesté"):
        f.es_bounds(all_states[[0, 3]], [0.5, 0.5], [0.0, 0.0])


def test_es_bounds_accepts_factory_attested_hard_constraints():
    space = f.admissible_state_space(2, [("exactly_one", [0, 1])])
    loss = -f.pnl_by_state(space.states, [(0, 1, 1, 0.5), (1, 1, 1, 0.5)])
    result = f.es_bounds(space, [0.5, 0.5], loss)
    assert result.es_min_status == "computed"
    assert result.es_max_status == "computed"
    assert result.es_min == pytest.approx(0.0, abs=1e-9)
    assert result.es_max == pytest.approx(0.0, abs=1e-9)


def test_es_bounds_rejects_tampered_state_space_fingerprint():
    space = f.admissible_state_space(2, [("exactly_one", [0, 1])])
    altered = space.states.copy()
    altered[0, 1] = 0
    forged = f.AdmissibleStateSpace(space.n_markets, space.constraints, altered, space.fingerprint)
    with pytest.raises(ValueError, match="fingerprint invalide|altéré"):
        f.es_bounds(forged, [0.5, 0.5], [0.0, 1.0])


def test_scenario_orchestrator_fails_closed_for_hard_constraints():
    with pytest.raises(ValueError, match="copule générique interdite"):
        f.simulate_portfolio_outcomes(
            [0.5, 0.5], None, 1000,
            constraints=[("exactly_one", [0, 1])], seed=7,
        )


def test_categorical_scenario_sampler_never_violates_exactly_one():
    result = f.simulate_portfolio_outcomes(
        [0.5, 0.5], None, 20_000,
        constraints=[("exactly_one", [0, 1])],
        state_probabilities=[0.5, 0.5], seed=7,
    )
    assert result.model_kind == "categorical_admissible_state_space"
    assert result.state_space_fingerprint
    assert np.all(result.outcomes.sum(axis=1) == 1)
    assert result.outcomes.mean(axis=0) == pytest.approx([0.5, 0.5], abs=0.02)


def test_categorical_sampler_rejects_incompatible_marginals():
    with pytest.raises(ValueError, match="marges p_yes incompatibles"):
        f.simulate_portfolio_outcomes(
            [0.7, 0.7], None, 100,
            constraints=[("exactly_one", [0, 1])],
            state_probabilities=[0.5, 0.5],
        )
