"""Statistical primitives for the learning loop.

Per AGENTS.md §7:
  - Welch's t-test (independent samples, unequal variance) is the right test
    for our use case (independent conversation sets, not paired).
  - Cohen's d ≥ 0.2 is the practical-significance gate. p-value alone on
    N=30 can flag trivially small effects as significant.
  - Bootstrap percentile CI on the difference of means makes no normality
    assumption — useful given our scores are bounded (0–1) and may be skewed.
  - N ≥ 30 per condition. Less is noise.

scipy is used for the t-test (ground truth). Cohen's d and bootstrap are
implemented in-house with explicit guards (zero variance, identical samples).
"""

from __future__ import annotations

import math

import numpy as np
from scipy import stats as _scipy_stats




def welch_t_test(a: list[float], b: list[float]) -> tuple[float, float]:
    """Run Welch's t-test (unequal variance). Returns (t_statistic, p_value).

    Thin wrapper around scipy.stats.ttest_ind(equal_var=False) so all our
    numbers are exactly what scipy reports — easy to defend in interview.
    """
    res = _scipy_stats.ttest_ind(a, b, equal_var=False)
    return float(res.statistic), float(res.pvalue)


def cohens_d(a: list[float], b: list[float]) -> float:
    """Cohen's d for independent samples. Sign convention: (mean_b - mean_a) / pooled_sd.

    Pooled SD uses ddof=0 (population std). Returns 0.0 if pooled SD is 0
    (both samples constant) — there is no effect to standardise.
    """
    arr_a = np.asarray(a, dtype=float)
    arr_b = np.asarray(b, dtype=float)
    if arr_a.size == 0 or arr_b.size == 0:
        raise ValueError("cohens_d requires non-empty samples")
    var_a = float(np.var(arr_a, ddof=0))
    var_b = float(np.var(arr_b, ddof=0))
    pooled_sd = math.sqrt((var_a + var_b) / 2.0)

    # the samples as effectively constant and return 0.0. Without this guard,
    # near-identical mock data produced d ~ 1e15 in legacy runs.
    if pooled_sd < 1e-9:
        return 0.0
    return float((np.mean(arr_b) - np.mean(arr_a)) / pooled_sd)


def bootstrap_diff_ci(
    a: list[float],
    b: list[float],
    *,
    n_resamples: int = 10_000,
    confidence: float = 0.95,
    seed: int | None = None,
) -> tuple[float, float]:
    """Percentile bootstrap CI on (mean_b - mean_a). Returns (low, high).

    Resamples each group with replacement, computes the difference of means
    on each resample, returns the central `confidence` interval of those
    differences. Deterministic given `seed`.
    """
    if not 0.0 < confidence < 1.0:
        raise ValueError(f"confidence must be in (0,1), got {confidence}")
    arr_a = np.asarray(a, dtype=float)
    arr_b = np.asarray(b, dtype=float)
    rng = np.random.default_rng(seed)

    n_a, n_b = arr_a.size, arr_b.size
    diffs = np.empty(n_resamples, dtype=float)
    for i in range(n_resamples):
        sa = rng.choice(arr_a, size=n_a, replace=True)
        sb = rng.choice(arr_b, size=n_b, replace=True)
        diffs[i] = sb.mean() - sa.mean()

    alpha = (1.0 - confidence) / 2.0
    lo = float(np.percentile(diffs, 100 * alpha))
    hi = float(np.percentile(diffs, 100 * (1.0 - alpha)))
    return lo, hi


def should_adopt(
    scores_a: list[float],
    scores_b: list[float],
    *,
    alpha: float = 0.05,
    min_d: float = 0.2,
    min_n: int = 30,
    bootstrap_resamples: int = 2_000,
    bootstrap_seed: int | None = None,
) -> dict:
    """Decide whether to adopt prompt B over prompt A. Full statistical record.

    Adoption gate (per AGENTS.md §7):
        adopted := (p_value < alpha) AND (cohens_d >= min_d)

    The bootstrap CI is reported alongside as a sanity check — it should
    bracket zero when the test fails to reject the null. The caller may
    use it to spot disagreements between Welch and bootstrap (a sign of
    non-normal score distributions worth flagging to the meta-evaluator).

    Raises:
        ValueError if either sample has fewer than `min_n` observations.
    """
    if len(scores_a) < min_n:
        raise ValueError(f"need at least {min_n} samples in scores_a, got {len(scores_a)}")
    if len(scores_b) < min_n:
        raise ValueError(f"need at least {min_n} samples in scores_b, got {len(scores_b)}")

    t, p = welch_t_test(scores_a, scores_b)
    d = cohens_d(scores_a, scores_b)
    mean_a = float(np.mean(scores_a))
    mean_b = float(np.mean(scores_b))
    delta = mean_b - mean_a
    ci_low, ci_high = bootstrap_diff_ci(
        scores_a, scores_b,
        n_resamples=bootstrap_resamples,
        seed=bootstrap_seed,
    )

    # NaN p (zero-variance identical samples) is treated as "no signal" → reject.
    p_passes = (not math.isnan(p)) and (p < alpha)
    d_passes = d >= min_d
    adopted = p_passes and d_passes

    if adopted:
        reason = (
            f"Adopted: significant (p={p:.4f} < {alpha}) and meaningful "
            f"(d={d:.3f} >= {min_d})"
        )
    elif not p_passes and not d_passes:
        reason = (
            f"Rejected: not significant (p={p:.4f} >= {alpha}) and "
            f"effect too small (d={d:.3f} < {min_d})"
        )
    elif not p_passes:
        reason = f"Rejected: not statistically significant (p={p:.4f} >= {alpha})"
    else:
        reason = f"Rejected: effect too small (d={d:.3f} < {min_d})"

    return {
        "adopted": adopted,
        "p_value": round(p, 6) if not math.isnan(p) else float("nan"),
        "cohens_d": round(d, 6),
        "t_stat": round(t, 6) if not math.isnan(t) else float("nan"),
        "mean_a": round(mean_a, 6),
        "mean_b": round(mean_b, 6),
        "delta": round(delta, 6),
        "ci_low": round(ci_low, 6),
        "ci_high": round(ci_high, 6),
        "n_a": len(scores_a),
        "n_b": len(scores_b),
        "alpha": alpha,
        "min_d": min_d,
        "reason": reason,
    }


__all__ = ["welch_t_test", "cohens_d", "bootstrap_diff_ci", "should_adopt"]
