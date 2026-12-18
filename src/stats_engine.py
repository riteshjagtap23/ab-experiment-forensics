"""Stage 3: Effect sizes, Newcombe-Wilson CIs, naive z-tests, BH FDR, MDE/power, and false-winner flags."""

from __future__ import annotations

from typing import Sequence

import numpy as np
import pandas as pd
from scipy.stats import norm

DEFAULT_ALPHA = 0.05
DEFAULT_TARGET_POWER = 0.80


def wilson_score_interval(
    clicks: int | float | np.ndarray,
    impressions: int | float | np.ndarray,
    alpha: float = DEFAULT_ALPHA,
) -> tuple[np.ndarray | float, np.ndarray | float]:
    """Compute Wilson score confidence interval bounds for one or more binomial proportions."""
    scalar_input = np.ndim(clicks) == 0 and np.ndim(impressions) == 0
    c = np.asarray(clicks, dtype=float)
    n = np.asarray(impressions, dtype=float)
    if np.any(n <= 0):
        raise ValueError("impressions must be strictly positive.")
    if np.any(c < 0) or np.any(c > n):
        raise ValueError("clicks must lie within [0, impressions].")

    z = float(norm.ppf(1.0 - alpha / 2.0))
    z2 = z * z
    p_hat = c / n
    denom = 1.0 + z2 / n
    center = (p_hat + z2 / (2.0 * n)) / denom
    half_width = (z * np.sqrt((p_hat * (1.0 - p_hat)) / n + z2 / (4.0 * n * n))) / denom

    lower = np.clip(center - half_width, 0.0, 1.0)
    upper = np.clip(center + half_width, 0.0, 1.0)
    if scalar_input:
        return float(lower.item()), float(upper.item())
    return lower, upper


def _newcombe_wilson_arrays(
    c_treat: np.ndarray,
    n_treat: np.ndarray,
    c_ctrl: np.ndarray,
    n_ctrl: np.ndarray,
    alpha: float = DEFAULT_ALPHA,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized Newcombe-Wilson Method 10 CI for p_treat - p_ctrl."""
    l1, u1 = wilson_score_interval(c_treat, n_treat, alpha=alpha)
    l0, u0 = wilson_score_interval(c_ctrl, n_ctrl, alpha=alpha)

    p1 = c_treat / n_treat
    p0 = c_ctrl / n_ctrl
    diff = p1 - p0

    lower = diff - np.sqrt((p1 - l1) ** 2 + (u0 - p0) ** 2)
    upper = diff + np.sqrt((u1 - p1) ** 2 + (p0 - l0) ** 2)
    return np.clip(lower, -1.0, 1.0), np.clip(upper, -1.0, 1.0)


def newcombe_wilson_diff_ci(
    clicks_treat: int,
    impressions_treat: int,
    clicks_ctrl: int,
    impressions_ctrl: int,
    alpha: float = DEFAULT_ALPHA,
) -> tuple[float, float]:
    """Compute the 95% Newcombe-Wilson score interval for ``p_treat - p_ctrl``."""
    lower, upper = _newcombe_wilson_arrays(
        np.asarray([clicks_treat], dtype=float),
        np.asarray([impressions_treat], dtype=float),
        np.asarray([clicks_ctrl], dtype=float),
        np.asarray([impressions_ctrl], dtype=float),
        alpha=alpha,
    )
    return float(lower[0]), float(upper[0])


def _two_proportion_z_arrays(
    c_treat: np.ndarray,
    n_treat: np.ndarray,
    c_ctrl: np.ndarray,
    n_ctrl: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Vectorized unadjusted two-sided pooled two-proportion z-test."""
    if np.any(n_treat <= 0) or np.any(n_ctrl <= 0):
        raise ValueError("Sample sizes must be strictly positive.")

    p1 = c_treat / n_treat
    p0 = c_ctrl / n_ctrl
    p_pool = (c_treat + c_ctrl) / (n_treat + n_ctrl)
    se_pool = np.sqrt(np.maximum(0.0, p_pool * (1.0 - p_pool) * (1.0 / n_treat + 1.0 / n_ctrl)))

    z_stat = np.zeros_like(p1, dtype=float)
    valid = se_pool > 0.0
    z_stat[valid] = (p1[valid] - p0[valid]) / se_pool[valid]

    p_val = np.ones_like(p1, dtype=float)
    p_val[valid] = 2.0 * norm.sf(np.abs(z_stat[valid]))
    return z_stat, np.clip(p_val, 0.0, 1.0)


def two_proportion_z_test(
    clicks_treat: int,
    impressions_treat: int,
    clicks_ctrl: int,
    impressions_ctrl: int,
) -> tuple[float, float]:
    """Compute naive two-proportion z-statistic and two-sided p-value."""
    z, p = _two_proportion_z_arrays(
        np.asarray([clicks_treat], dtype=float),
        np.asarray([impressions_treat], dtype=float),
        np.asarray([clicks_ctrl], dtype=float),
        np.asarray([impressions_ctrl], dtype=float),
    )
    return float(z[0]), float(p[0])


def benjamini_hochberg(p_values: Sequence[float] | np.ndarray) -> np.ndarray:
    """Apply Benjamini-Hochberg (BH) step-up FDR correction to a 1D array of p-values."""
    p = np.asarray(p_values, dtype=float)
    if p.ndim != 1:
        raise ValueError("p_values must be a 1D sequence.")
    m = p.size
    if m == 0:
        return np.array([], dtype=float)
    if np.any(~np.isfinite(p)) or np.any(p < 0.0) or np.any(p > 1.0):
        raise ValueError("p_values must be finite numbers in [0, 1].")

    order = np.argsort(p, kind="mergesort")
    sorted_p = p[order]
    ranks = np.arange(1, m + 1, dtype=float)
    scaled = sorted_p * (m / ranks)
    adjusted_sorted = np.minimum.accumulate(scaled[::-1])[::-1]
    adjusted_sorted = np.clip(adjusted_sorted, 0.0, 1.0)

    adjusted = np.empty(m, dtype=float)
    adjusted[order] = adjusted_sorted
    return adjusted


def _safe_divide(numerator: np.ndarray, denominator: np.ndarray) -> np.ndarray:
    """Elementwise division returning NaN where denominator <= 0 without RuntimeWarnings."""
    out = np.full(np.broadcast_shapes(numerator.shape, denominator.shape), np.nan, dtype=float)
    np.divide(numerator, denominator, out=out, where=denominator > 0.0)
    return out


def _mde_and_power_arrays(
    p_ctrl: np.ndarray,
    n_ctrl: np.ndarray,
    n_treat: np.ndarray,
    p_treat: np.ndarray | None = None,
    alpha: float = DEFAULT_ALPHA,
    target_power: float = DEFAULT_TARGET_POWER,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized absolute MDE, relative MDE, and achieved statistical power."""
    z_alpha = float(norm.ppf(1.0 - alpha / 2.0))
    z_beta = float(norm.ppf(target_power))

    n_eff = (n_ctrl * n_treat) / (n_ctrl + n_treat)
    mde_abs = (z_alpha + z_beta) * np.sqrt(np.maximum(0.0, p_ctrl * (1.0 - p_ctrl)) / n_eff)
    mde_rel = _safe_divide(mde_abs, p_ctrl)

    if p_treat is None:
        achieved_power = np.full_like(p_ctrl, np.nan, dtype=float)
    else:
        c_ctrl = p_ctrl * n_ctrl
        c_treat = p_treat * n_treat
        p_pool = (c_ctrl + c_treat) / (n_ctrl + n_treat)
        se_pool = np.sqrt(np.maximum(0.0, p_pool * (1.0 - p_pool) * (1.0 / n_ctrl + 1.0 / n_treat)))
        se_alt = np.sqrt(
            np.maximum(
                0.0,
                (p_ctrl * (1.0 - p_ctrl)) / n_ctrl + (p_treat * (1.0 - p_treat)) / n_treat,
            )
        )
        abs_diff = np.abs(p_treat - p_ctrl)
        achieved_power = np.where(abs_diff > 0.0, 1.0, alpha)
        valid_alt = se_alt > 0.0
        if np.any(valid_alt):
            upper_arg = (z_alpha * se_pool[valid_alt] - abs_diff[valid_alt]) / se_alt[valid_alt]
            lower_arg = (-z_alpha * se_pool[valid_alt] - abs_diff[valid_alt]) / se_alt[valid_alt]
            achieved_power[valid_alt] = norm.sf(upper_arg) + norm.cdf(lower_arg)
        achieved_power = np.clip(achieved_power, 0.0, 1.0)

    return mde_abs, mde_rel, achieved_power


def compute_mde_and_power(
    baseline_ctr: float,
    impressions_ctrl: int,
    impressions_treat: int,
    observed_treat_ctr: float | None = None,
    alpha: float = DEFAULT_ALPHA,
    target_power: float = DEFAULT_TARGET_POWER,
) -> dict[str, float | None]:
    """Compute absolute MDE, relative MDE, and optional achieved power for two arms."""
    if impressions_ctrl <= 0 or impressions_treat <= 0:
        raise ValueError("Arm impressions must be strictly positive.")
    if not (0.0 <= baseline_ctr <= 1.0):
        raise ValueError("baseline_ctr must lie in [0, 1].")
    if observed_treat_ctr is not None and not (0.0 <= observed_treat_ctr <= 1.0):
        raise ValueError("observed_treat_ctr must lie in [0, 1].")

    p_treat_arr = (
        None if observed_treat_ctr is None else np.asarray([observed_treat_ctr], dtype=float)
    )
    mde_abs, mde_rel, power = _mde_and_power_arrays(
        np.asarray([baseline_ctr], dtype=float),
        np.asarray([impressions_ctrl], dtype=float),
        np.asarray([impressions_treat], dtype=float),
        p_treat=p_treat_arr,
        alpha=alpha,
        target_power=target_power,
    )
    return {
        "mde_abs": float(mde_abs[0]),
        "mde_rel": None if np.isnan(mde_rel[0]) else float(mde_rel[0]),
        "achieved_power": None if np.isnan(power[0]) else float(power[0]),
    }


def _bh_within_groups(df: pd.DataFrame, group_col: str, p_col: str) -> np.ndarray:
    """Vectorized Benjamini-Hochberg correction applied independently within each group."""
    if df.empty:
        return np.array([], dtype=float)

    work = df[[group_col, p_col]].copy()
    work["_orig_idx"] = np.arange(len(work))
    work = work.sort_values([group_col, p_col], ascending=[True, True], kind="mergesort")
    work["_rank"] = work.groupby(group_col, sort=False).cumcount() + 1
    work["_m"] = work.groupby(group_col, sort=False)[p_col].transform("size")
    work["_scaled"] = np.minimum(1.0, work[p_col] * (work["_m"] / work["_rank"]))
    work["_adj"] = (
        work.iloc[::-1].groupby(group_col, sort=False)["_scaled"].cummin().iloc[::-1]
    )

    out = np.empty(len(work), dtype=float)
    out[work["_orig_idx"].to_numpy()] = np.clip(work["_adj"].to_numpy(dtype=float), 0.0, 1.0)
    return out


def run_stats_engine(
    enriched_variants_df: pd.DataFrame,
    srm_tests_df: pd.DataFrame,
    alpha: float = DEFAULT_ALPHA,
    target_power: float = DEFAULT_TARGET_POWER,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run Stage 3 inference: baseline selection, lift, Newcombe-Wilson CIs, BH FDR, and false winners.

    Baseline rule: lowest-CTR arm per ``clickability_test_id`` (ties broken by higher
    impressions, then ascending ``arm_index``). Every remaining arm (``k - 1`` arms)
    is compared against that baseline.
    """
    if enriched_variants_df.empty or srm_tests_df.empty:
        return pd.DataFrame(), pd.DataFrame()

    variants = enriched_variants_df.copy()
    if "arm_ctr" not in variants.columns:
        variants["arm_ctr"] = variants["clicks"].astype(float) / variants["impressions"].astype(float)
    if "arm_index" not in variants.columns:
        variants["arm_index"] = variants.groupby("clickability_test_id", sort=False).cumcount() + 1

    # Select lowest-CTR arm as baseline deterministically
    baseline_sorted = variants.sort_values(
        ["clickability_test_id", "arm_ctr", "impressions", "arm_index"],
        ascending=[True, True, False, True],
        kind="mergesort",
    )
    baseline_arms = baseline_sorted.drop_duplicates("clickability_test_id", keep="first").copy()
    baseline_keys = baseline_arms[["clickability_test_id", "arm_index"]].assign(is_baseline=True)

    variants = variants.merge(baseline_keys, on=["clickability_test_id", "arm_index"], how="left")
    variants["is_baseline"] = variants["is_baseline"].fillna(False).astype(bool)

    treatment_arms = variants[~variants["is_baseline"]].copy()
    base_cols = baseline_arms[
        [
            "clickability_test_id",
            "arm_index",
            "headline",
            "eyecatcher_id",
            "impressions",
            "clicks",
            "arm_ctr",
            "observed_share",
        ]
    ].rename(
        columns={
            "arm_index": "baseline_arm_index",
            "headline": "baseline_headline",
            "eyecatcher_id": "baseline_eyecatcher_id",
            "impressions": "baseline_impressions",
            "clicks": "baseline_clicks",
            "arm_ctr": "baseline_ctr",
            "observed_share": "baseline_share",
        }
    )

    comps = treatment_arms.merge(base_cols, on="clickability_test_id", how="inner")
    c1 = comps["clicks"].to_numpy(dtype=float)
    n1 = comps["impressions"].to_numpy(dtype=float)
    c0 = comps["baseline_clicks"].to_numpy(dtype=float)
    n0 = comps["baseline_impressions"].to_numpy(dtype=float)
    p1 = c1 / n1
    p0 = c0 / n0

    z_stat, p_naive = _two_proportion_z_arrays(c1, n1, c0, n0)
    ci_low_abs, ci_high_abs = _newcombe_wilson_arrays(c1, n1, c0, n0, alpha=alpha)
    mde_abs, mde_rel, power = _mde_and_power_arrays(
        p0, n0, n1, p_treat=p1, alpha=alpha, target_power=target_power
    )

    comps["abs_lift"] = p1 - p0
    comps["rel_lift"] = _safe_divide(p1 - p0, p0)
    comps["ci_lower_abs"] = ci_low_abs
    comps["ci_upper_abs"] = ci_high_abs
    comps["ci_lower_rel"] = _safe_divide(ci_low_abs, p0)
    comps["ci_upper_rel"] = _safe_divide(ci_high_abs, p0)
    comps["z_stat"] = z_stat
    comps["p_naive"] = p_naive
    comps["naive_significant"] = comps["p_naive"] < alpha
    comps["mde_abs"] = mde_abs
    comps["mde_rel"] = mde_rel
    comps["achieved_power"] = power
    comps["underpowered_flag"] = comps["achieved_power"] < target_power

    comps["p_fdr_within_test"] = _bh_within_groups(comps, "clickability_test_id", "p_naive")
    comps["fdr_within_significant"] = comps["p_fdr_within_test"] < alpha
    comps["p_fdr_global"] = benjamini_hochberg(comps["p_naive"].to_numpy(dtype=float))
    comps["fdr_global_significant"] = comps["p_fdr_global"] < alpha

    comps = comps.merge(
        srm_tests_df[
            [
                "clickability_test_id",
                "p_srm",
                "srm_status",
                "allocation_skew",
                "in_upworthy_erratum_window",
            ]
        ],
        on="clickability_test_id",
        how="left",
    )
    comps["false_winner_flag"] = comps["naive_significant"] & (comps["srm_status"] == "FAIL")

    # Select the top-performing arm (highest CTR) per test for test_audit_summary
    top_sorted = comps.sort_values(
        ["clickability_test_id", "arm_ctr", "clicks", "impressions", "arm_index"],
        ascending=[True, False, False, False, True],
        kind="mergesort",
    )
    top_arms = top_sorted.drop_duplicates("clickability_test_id", keep="first").copy()
    top_arms["p_fdr_across_tests"] = benjamini_hochberg(top_arms["p_naive"].to_numpy(dtype=float))
    top_arms["fdr_across_tests_significant"] = top_arms["p_fdr_across_tests"] < alpha

    # Per-test aggregates across all k-1 arms
    per_test_arm_agg = (
        comps.groupby("clickability_test_id", sort=False)
        .agg(
            n_comparisons=("arm_index", "size"),
            n_naive_sig_arms=("naive_significant", "sum"),
            n_fdr_within_sig_arms=("fdr_within_significant", "sum"),
            min_p_naive_in_test=("p_naive", "min"),
            min_p_fdr_within_in_test=("p_fdr_within_test", "min"),
        )
        .reset_index()
    )

    upworthy_col = "upworthy_winner" if "upworthy_winner" in variants.columns else None
    if upworthy_col is not None:
        upw_agg = (
            variants.assign(_upw_win=variants[upworthy_col].fillna(False).astype(bool))
            .groupby("clickability_test_id", sort=False)["_upw_win"]
            .any()
            .reset_index()
            .rename(columns={"_upw_win": "upworthy_flagged_winner"})
        )
    else:
        upw_agg = pd.DataFrame(
            {
                "clickability_test_id": srm_tests_df["clickability_test_id"],
                "upworthy_flagged_winner": False,
            }
        )

    top_summary_cols = top_arms[
        [
            "clickability_test_id",
            "baseline_arm_index",
            "baseline_headline",
            "baseline_eyecatcher_id",
            "baseline_impressions",
            "baseline_clicks",
            "baseline_ctr",
            "baseline_share",
            "arm_index",
            "headline",
            "eyecatcher_id",
            "impressions",
            "clicks",
            "arm_ctr",
            "observed_share",
            "abs_lift",
            "rel_lift",
            "ci_lower_abs",
            "ci_upper_abs",
            "ci_lower_rel",
            "ci_upper_rel",
            "z_stat",
            "p_naive",
            "naive_significant",
            "p_fdr_within_test",
            "fdr_within_significant",
            "p_fdr_across_tests",
            "fdr_across_tests_significant",
            "mde_abs",
            "mde_rel",
            "achieved_power",
            "underpowered_flag",
        ]
    ].rename(
        columns={
            "arm_index": "top_arm_index",
            "headline": "top_headline",
            "eyecatcher_id": "top_eyecatcher_id",
            "impressions": "top_impressions",
            "clicks": "top_clicks",
            "arm_ctr": "top_ctr",
            "observed_share": "top_share",
        }
    )

    test_summary = (
        srm_tests_df.merge(top_summary_cols, on="clickability_test_id", how="inner")
        .merge(per_test_arm_agg, on="clickability_test_id", how="inner")
        .merge(upw_agg, on="clickability_test_id", how="left")
    )
    test_summary["overall_ctr"] = (
        test_summary["total_clicks"].astype(float) / test_summary["total_impressions"].astype(float)
    )
    test_summary["any_arm_naive_significant"] = test_summary["n_naive_sig_arms"] > 0
    test_summary["any_arm_fdr_within_significant"] = test_summary["n_fdr_within_sig_arms"] > 0
    test_summary["false_winner_flag"] = (
        test_summary["naive_significant"] & (test_summary["srm_status"] == "FAIL")
    )
    test_summary["srm_warning_winner_flag"] = (
        test_summary["naive_significant"] & (test_summary["srm_status"] == "WARNING")
    )
    test_summary["fdr_invalidated_flag"] = (
        test_summary["naive_significant"]
        & (test_summary["srm_status"] != "FAIL")
        & (~test_summary["fdr_within_significant"])
    )
    test_summary["credible_winner_flag"] = (
        test_summary["naive_significant"]
        & (test_summary["srm_status"] == "PASS")
        & test_summary["fdr_within_significant"]
        & test_summary["fdr_across_tests_significant"]
    )
    test_summary["audit_verdict"] = np.select(
        [
            test_summary["false_winner_flag"],
            test_summary["srm_status"] == "FAIL",
            test_summary["srm_warning_winner_flag"],
            test_summary["fdr_invalidated_flag"],
            test_summary["credible_winner_flag"],
            test_summary["naive_significant"] & (test_summary["srm_status"] == "PASS"),
        ],
        [
            "FALSE_WINNER_SRM",
            "SRM_FAIL_NON_SIG",
            "SRM_WARNING_WINNER",
            "FDR_INVALIDATED",
            "CREDIBLE_WINNER",
            "PASS_SIG_GLOBAL_FDR_NS",
        ],
        default="NO_SIGNIFICANT_LIFT",
    )

    return test_summary, comps
