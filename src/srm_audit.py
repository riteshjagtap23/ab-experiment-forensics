"""Stage 2: Chi-Square Goodness-of-Fit Sample Ratio Mismatch (SRM) detector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Sequence

import numpy as np
import pandas as pd
from scipy.stats import chi2

SRMStatus = Literal["PASS", "WARNING", "FAIL"]

DEFAULT_SRM_FAIL_ALPHA = 0.001
DEFAULT_SRM_WARN_ALPHA = 0.01
UPWORTHY_ERRATUM_START = pd.Timestamp("2013-06-25 00:00:00")
UPWORTHY_ERRATUM_END = pd.Timestamp("2014-01-10 23:59:59.999999")


@dataclass(frozen=True)
class SRMTestResult:
    """Chi-Square Goodness-of-Fit audit result for a single multi-arm test."""

    n_arms: int
    total_impressions: int
    chi2_stat: float
    degrees_of_freedom: int
    p_srm: float
    srm_status: SRMStatus
    max_arm_share: float
    min_arm_share: float
    allocation_skew: float
    max_abs_share_deviation: float
    min_expected_impressions: float
    low_expected_cell_flag: bool


def classify_srm_status(
    p_srm: float,
    fail_alpha: float = DEFAULT_SRM_FAIL_ALPHA,
    warn_alpha: float = DEFAULT_SRM_WARN_ALPHA,
) -> SRMStatus:
    """Map an SRM p-value to PASS / WARNING / FAIL using strict industry thresholds."""
    if p_srm < fail_alpha:
        return "FAIL"
    if p_srm < warn_alpha:
        return "WARNING"
    return "PASS"


def evaluate_srm_chi_square(
    observed_impressions: Sequence[int | float],
    expected_weights: Sequence[float] | None = None,
    fail_alpha: float = DEFAULT_SRM_FAIL_ALPHA,
    warn_alpha: float = DEFAULT_SRM_WARN_ALPHA,
) -> SRMTestResult:
    """Run a Chi-Square Goodness-of-Fit test across k variant impression counts.

    Parameters
    ----------
    observed_impressions:
        Impression counts per arm (length ``k >= 2``).
    expected_weights:
        Optional intended traffic allocation weights. Defaults to uniform ``1/k``.
    fail_alpha:
        Threshold below which SRM status is ``FAIL`` (default ``0.001``).
    warn_alpha:
        Threshold below which SRM status is ``WARNING`` (default ``0.01``).
    """
    obs = np.asarray(observed_impressions, dtype=float)
    if obs.ndim != 1 or obs.size < 2:
        raise ValueError("observed_impressions must be a 1D sequence with at least 2 arms.")
    if np.any(~np.isfinite(obs)) or np.any(obs < 0):
        raise ValueError("observed_impressions must contain finite non-negative counts.")

    total = float(obs.sum())
    if total <= 0:
        raise ValueError("Total observed impressions must be positive.")

    k = int(obs.size)
    if expected_weights is None:
        weights = np.full(k, 1.0 / k, dtype=float)
    else:
        weights = np.asarray(expected_weights, dtype=float)
        if weights.shape != obs.shape:
            raise ValueError("expected_weights must match the length of observed_impressions.")
        if np.any(~np.isfinite(weights)) or np.any(weights <= 0):
            raise ValueError("expected_weights must contain strictly positive finite values.")
        weights = weights / weights.sum()

    expected = total * weights
    chi2_stat = float(np.sum(((obs - expected) ** 2) / expected))
    df = k - 1
    p_srm = float(chi2.sf(chi2_stat, df))

    observed_shares = obs / total
    max_arm_share = float(observed_shares.max())
    min_arm_share = float(observed_shares.min())
    allocation_skew = float(max_arm_share - min_arm_share)
    max_abs_dev = float(np.max(np.abs(observed_shares - weights)))
    min_expected = float(expected.min())

    return SRMTestResult(
        n_arms=k,
        total_impressions=int(round(total)),
        chi2_stat=chi2_stat,
        degrees_of_freedom=df,
        p_srm=p_srm,
        srm_status=classify_srm_status(p_srm, fail_alpha=fail_alpha, warn_alpha=warn_alpha),
        max_arm_share=max_arm_share,
        min_arm_share=min_arm_share,
        allocation_skew=allocation_skew,
        max_abs_share_deviation=max_abs_dev,
        min_expected_impressions=min_expected,
        low_expected_cell_flag=bool(min_expected < 5.0),
    )


def run_srm_audit(
    variants_df: pd.DataFrame,
    fail_alpha: float = DEFAULT_SRM_FAIL_ALPHA,
    warn_alpha: float = DEFAULT_SRM_WARN_ALPHA,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Run vectorized Chi-Square SRM detection across all experiments in ``variants_df``.

    Expected columns in ``variants_df``:
    ``clickability_test_id``, ``impressions``, ``clicks``, ``created_at`` (or ``test_created_at``).

    Returns
    -------
    srm_test_df:
        One row per ``clickability_test_id`` with Chi-Square statistic, p-value, status,
        allocation skew, and Upworthy June 2024 erratum-window indicator.
    enriched_variants_df:
        Copy of ``variants_df`` enriched with ``expected_share``, ``observed_share``,
        ``share_deviation``, and ``chi2_component``.
    """
    required = {"clickability_test_id", "impressions", "clicks"}
    missing = required - set(variants_df.columns)
    if missing:
        raise ValueError(f"variants_df is missing required columns: {sorted(missing)}")

    if variants_df.empty:
        empty_tests = pd.DataFrame(
            columns=[
                "clickability_test_id",
                "n_arms",
                "total_impressions",
                "total_clicks",
                "chi2_stat",
                "degrees_of_freedom",
                "p_srm",
                "srm_status",
                "max_arm_share",
                "min_arm_share",
                "allocation_skew",
                "max_abs_share_deviation",
                "imbalance_ratio",
                "min_expected_impressions",
                "low_expected_cell_flag",
                "test_created_at",
                "test_month",
                "source_split",
                "in_upworthy_erratum_window",
            ]
        )
        return empty_tests, variants_df.copy()

    df = variants_df.copy()
    group_totals = df.groupby("clickability_test_id", sort=False)["impressions"].transform("sum")
    group_arms = df.groupby("clickability_test_id", sort=False)["impressions"].transform("size")

    if (group_arms < 2).any():
        raise ValueError("All tests passed to run_srm_audit must have at least 2 arms.")
    if (group_totals <= 0).any():
        raise ValueError("All tests passed to run_srm_audit must have positive total impressions.")

    df["expected_share"] = 1.0 / group_arms.astype(float)
    df["expected_impressions"] = group_totals.astype(float) * df["expected_share"]
    df["observed_share"] = df["impressions"].astype(float) / group_totals.astype(float)
    df["share_deviation"] = df["observed_share"] - df["expected_share"]
    df["abs_share_deviation"] = df["share_deviation"].abs()
    df["chi2_component"] = (
        (df["impressions"].astype(float) - df["expected_impressions"]) ** 2
    ) / df["expected_impressions"]

    created_col = "test_created_at" if "test_created_at" in df.columns else "created_at"
    agg_spec: dict[str, tuple[str, str]] = {
        "n_arms": ("impressions", "size"),
        "total_impressions": ("impressions", "sum"),
        "total_clicks": ("clicks", "sum"),
        "chi2_stat": ("chi2_component", "sum"),
        "max_arm_share": ("observed_share", "max"),
        "min_arm_share": ("observed_share", "min"),
        "max_abs_share_deviation": ("abs_share_deviation", "max"),
        "min_expected_impressions": ("expected_impressions", "min"),
    }
    if created_col in df.columns:
        agg_spec["test_created_at"] = (created_col, "min")
    if "test_month" in df.columns:
        agg_spec["test_month"] = ("test_month", "first")
    if "source_split" in df.columns:
        agg_spec["source_split"] = ("source_split", "first")

    tests = df.groupby("clickability_test_id", sort=False).agg(**agg_spec).reset_index()
    tests["degrees_of_freedom"] = tests["n_arms"] - 1
    tests["p_srm"] = chi2.sf(tests["chi2_stat"].to_numpy(dtype=float), tests["degrees_of_freedom"].to_numpy(dtype=int))
    tests["srm_status"] = np.where(
        tests["p_srm"] < fail_alpha,
        "FAIL",
        np.where(tests["p_srm"] < warn_alpha, "WARNING", "PASS"),
    )
    tests["allocation_skew"] = tests["max_arm_share"] - tests["min_arm_share"]
    tests["imbalance_ratio"] = np.where(
        tests["min_arm_share"] > 0,
        tests["max_arm_share"] / tests["min_arm_share"],
        np.nan,
    )
    tests["low_expected_cell_flag"] = tests["min_expected_impressions"] < 5.0

    if "test_created_at" in tests.columns:
        ts = pd.to_datetime(tests["test_created_at"])
        tests["test_created_at"] = ts
        if "test_month" not in tests.columns:
            tests["test_month"] = ts.dt.to_period("M").dt.to_timestamp().dt.date
        tests["in_upworthy_erratum_window"] = (ts >= UPWORTHY_ERRATUM_START) & (ts <= UPWORTHY_ERRATUM_END)
    else:
        tests["test_created_at"] = pd.NaT
        tests["test_month"] = pd.NaT
        tests["in_upworthy_erratum_window"] = False

    if "source_split" not in tests.columns:
        tests["source_split"] = "unknown"

    df = df.drop(columns=["abs_share_deviation"])
    return tests, df
