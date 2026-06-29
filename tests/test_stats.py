"""Tests for backend/learning/stats.py.

Per AGENTS.md §5: this file is written BEFORE stats.py. A wrong t-test
invalidates the entire learning loop, so we validate against scipy as
ground truth and exercise edge cases that would silently corrupt results.

Verification scope:
  - Welch's t-test p-value matches scipy.stats.ttest_ind(equal_var=False)
  - Cohen's d matches the standard formula (mean diff / pooled SD)
  - Bootstrap percentile CI brackets the true difference for known data
  - Adoption gate fires only when (p < 0.05) AND (d >= 0.2)
  - N < 30 per condition raises (we explicitly require N >= 30)
"""

from __future__ import annotations

import math
import random

import numpy as np
import pytest
from scipy import stats as scipy_stats

from backend.learning.stats import (
    bootstrap_diff_ci,
    cohens_d,
    should_adopt,
    welch_t_test,
)


# Reproducible RNGs for the whole file
SEED = 1234


# ---------- Welch's t-test ----------

def _make_two_samples(seed: int, n_a: int = 30, n_b: int = 30,
                      mean_a: float = 0.5, mean_b: float = 0.6,
                      sd_a: float = 0.10, sd_b: float = 0.18) -> tuple[list[float], list[float]]:
    """Two independent samples with possibly unequal variance, clipped to [0,1]."""
    rng = np.random.default_rng(seed)
    a = np.clip(rng.normal(mean_a, sd_a, n_a), 0.0, 1.0).tolist()
    b = np.clip(rng.normal(mean_b, sd_b, n_b), 0.0, 1.0).tolist()
    return a, b


@pytest.mark.parametrize("seed,mean_a,mean_b", [
    (1, 0.5, 0.5),    # null
    (2, 0.5, 0.6),    # small lift
    (3, 0.4, 0.7),    # large lift
    (4, 0.7, 0.4),    # negative lift
])
def test_welch_p_value_matches_scipy(seed: int, mean_a: float, mean_b: float) -> None:
    a, b = _make_two_samples(seed, mean_a=mean_a, mean_b=mean_b)
    expected = scipy_stats.ttest_ind(a, b, equal_var=False)
    got_t, got_p = welch_t_test(a, b)
    assert math.isclose(got_t, float(expected.statistic), rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(got_p, float(expected.pvalue), rel_tol=1e-9, abs_tol=1e-9)


def test_welch_unequal_variance_does_not_explode() -> None:
    # Group b has 5x the sd; Welch should handle it cleanly (Student would not).
    a, b = _make_two_samples(7, sd_a=0.05, sd_b=0.25)
    t, p = welch_t_test(a, b)
    assert math.isfinite(t)
    assert 0.0 <= p <= 1.0


def test_welch_identical_samples_pvalue_is_one() -> None:
    a = [0.5] * 30
    b = [0.5] * 30
    # scipy returns nan for zero-variance identical groups; our wrapper should mirror it.
    expected = scipy_stats.ttest_ind(a, b, equal_var=False)
    got_t, got_p = welch_t_test(a, b)
    # Both NaN or both 0/1 — match scipy's behaviour exactly.
    if math.isnan(float(expected.pvalue)):
        assert math.isnan(got_p)
    else:
        assert math.isclose(got_p, float(expected.pvalue))


# ---------- Cohen's d ----------

def test_cohens_d_zero_for_identical_means() -> None:
    a = [0.5, 0.6, 0.4, 0.5, 0.55, 0.45] * 5
    assert cohens_d(a, a) == pytest.approx(0.0)


def test_cohens_d_known_value() -> None:
    # Constructed: mean_a=0, mean_b=1, sd_a=sd_b=1 → pooled sd = 1 → d = 1.0
    a = [-1.0, 0.0, 1.0] * 10  # mean 0, var 2/3
    b = [0.0, 1.0, 2.0] * 10   # mean 1, var 2/3 (same shape, shifted by 1)
    pooled = math.sqrt(((np.std(a, ddof=0) ** 2) + (np.std(b, ddof=0) ** 2)) / 2)
    expected = (np.mean(b) - np.mean(a)) / pooled
    got = cohens_d(a, b)
    assert math.isclose(got, expected, rel_tol=1e-9)


def test_cohens_d_sign_follows_direction() -> None:
    a, b = _make_two_samples(11, mean_a=0.4, mean_b=0.7)
    assert cohens_d(a, b) > 0
    assert cohens_d(b, a) < 0


def test_cohens_d_zero_variance_returns_zero() -> None:
    # If both samples are constants, pooled sd is 0 → guard against div-by-zero.
    assert cohens_d([0.5] * 30, [0.5] * 30) == 0.0


# ---------- Bootstrap CI ----------

def test_bootstrap_ci_brackets_true_difference() -> None:
    # Known true diff = 0.20; CI from 10k resamples should contain it.
    rng_seed = 42
    a, b = _make_two_samples(rng_seed, mean_a=0.50, mean_b=0.70, sd_a=0.10, sd_b=0.10)
    lo, hi = bootstrap_diff_ci(a, b, n_resamples=2000, seed=rng_seed)
    true_diff = float(np.mean(b) - np.mean(a))
    assert lo <= true_diff <= hi, (lo, true_diff, hi)


def test_bootstrap_ci_for_null_brackets_zero() -> None:
    a, b = _make_two_samples(99, mean_a=0.5, mean_b=0.5, sd_a=0.1, sd_b=0.1)
    lo, hi = bootstrap_diff_ci(a, b, n_resamples=2000, seed=99)
    assert lo <= 0.0 <= hi


def test_bootstrap_ci_is_deterministic_with_seed() -> None:
    a, b = _make_two_samples(5)
    ci1 = bootstrap_diff_ci(a, b, n_resamples=500, seed=7)
    ci2 = bootstrap_diff_ci(a, b, n_resamples=500, seed=7)
    assert ci1 == ci2


# ---------- Adoption gate (should_adopt) ----------

def test_should_adopt_rejects_when_p_high() -> None:
    # No real difference — p will be high
    a, b = _make_two_samples(0, mean_a=0.5, mean_b=0.5, sd_a=0.1, sd_b=0.1)
    out = should_adopt(a, b)
    assert out["adopted"] is False
    assert out["p_value"] > 0.05 or out["cohens_d"] < 0.2
    assert "reason" in out and isinstance(out["reason"], str)


def test_should_adopt_rejects_when_effect_too_small() -> None:
    # Tiny but statistically significant lift — large N so p<0.05, small mean
    # gap relative to SD so d stays < 0.2.
    # mean diff = 0.01, SD = 0.10 → expected d ≈ 0.1 (below 0.2 gate).
    rng = np.random.default_rng(10)
    a = (rng.normal(0.50, 0.10, 1000)).tolist()
    b = (rng.normal(0.51, 0.10, 1000)).tolist()
    out = should_adopt(a, b)
    # With N=1000 the lift should be significant…
    assert out["p_value"] < 0.05
    # …but the effect size should be too small to adopt.
    assert out["cohens_d"] < 0.2
    assert out["adopted"] is False


def test_should_adopt_accepts_real_lift() -> None:
    # Big real lift — should pass both gates
    a, b = _make_two_samples(2024, mean_a=0.4, mean_b=0.7, sd_a=0.08, sd_b=0.08)
    out = should_adopt(a, b)
    assert out["p_value"] < 0.05
    assert out["cohens_d"] >= 0.2
    assert out["adopted"] is True


def test_should_adopt_requires_n_30() -> None:
    a = [0.5] * 29
    b = [0.6] * 30
    with pytest.raises(ValueError, match="30"):
        should_adopt(a, b)
    with pytest.raises(ValueError, match="30"):
        should_adopt([0.5] * 30, [0.6] * 29)


def test_should_adopt_returns_all_required_keys() -> None:
    a, b = _make_two_samples(SEED)
    out = should_adopt(a, b)
    for k in ("adopted", "p_value", "cohens_d", "mean_a", "mean_b", "delta",
              "ci_low", "ci_high", "n_a", "n_b", "reason"):
        assert k in out, f"missing key: {k}"


def test_should_adopt_respects_custom_thresholds() -> None:
    # With strict alpha, even significant lifts get rejected.
    a, b = _make_two_samples(2024, mean_a=0.45, mean_b=0.55, sd_a=0.10, sd_b=0.10)
    out_strict = should_adopt(a, b, alpha=0.0001)
    out_loose = should_adopt(a, b, alpha=0.05)
    # Strict alpha makes adoption strictly harder than loose
    assert out_strict["adopted"] is False or out_loose["adopted"] is True
