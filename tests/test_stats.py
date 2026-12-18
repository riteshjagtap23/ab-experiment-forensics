"""Unit and integration tests for ingestion, SRM detection, stats engine, and pipeline."""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from src.ingest import SchemaValidationError, ingest_to_duckdb
from src.pipeline import run_pipeline
from src.srm_audit import evaluate_srm_chi_square, run_srm_audit
from src.stats_engine import (
    benjamini_hochberg,
    compute_mde_and_power,
    newcombe_wilson_diff_ci,
    run_stats_engine,
    two_proportion_z_test,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_CSV = PROJECT_ROOT / "data" / "sample_upworthy_500.csv"


def test_srm_balanced_50_50_passes() -> None:
    res = evaluate_srm_chi_square([5000, 5000])
    assert res.chi2_stat == pytest.approx(0.0)
    assert res.p_srm == pytest.approx(1.0)
    assert res.srm_status == "PASS"
    assert res.allocation_skew == pytest.approx(0.0)
    assert res.degrees_of_freedom == 1


def test_srm_imbalanced_60_40_fails() -> None:
    res = evaluate_srm_chi_square([6000, 4000])
    assert res.chi2_stat == pytest.approx(400.0)
    assert res.p_srm < 1e-50
    assert res.srm_status == "FAIL"
    assert res.max_arm_share == pytest.approx(0.60)
    assert res.min_arm_share == pytest.approx(0.40)
    assert res.allocation_skew == pytest.approx(0.20)


def test_srm_warning_band_001_to_01() -> None:
    # For N=10000, +/-145 gives chi2 = 8.41 (df=1), p ~= 0.00373 (WARNING band)
    res = evaluate_srm_chi_square([5145, 4855])
    assert res.chi2_stat == pytest.approx(8.41)
    assert 0.001 <= res.p_srm < 0.01
    assert res.srm_status == "WARNING"


def test_srm_dynamic_multi_arm_uniform_1_over_k() -> None:
    balanced_4 = evaluate_srm_chi_square([2500, 2500, 2500, 2500])
    assert balanced_4.degrees_of_freedom == 3
    assert balanced_4.srm_status == "PASS"

    skewed_4 = evaluate_srm_chi_square([4000, 2000, 2000, 2000])
    assert skewed_4.degrees_of_freedom == 3
    assert skewed_4.srm_status == "FAIL"
    assert skewed_4.allocation_skew == pytest.approx(0.20)

    balanced_5 = evaluate_srm_chi_square([2000, 2000, 2000, 2000, 2000])
    assert balanced_5.degrees_of_freedom == 4
    assert balanced_5.srm_status == "PASS"


def test_srm_custom_weights_and_edge_cases() -> None:
    weighted_ok = evaluate_srm_chi_square([7000, 3000], expected_weights=[0.7, 0.3])
    assert weighted_ok.srm_status == "PASS"

    weighted_fail = evaluate_srm_chi_square([5000, 5000], expected_weights=[0.7, 0.3])
    assert weighted_fail.srm_status == "FAIL"

    low_cell = evaluate_srm_chi_square([7, 1])
    assert low_cell.low_expected_cell_flag is True

    with pytest.raises(ValueError):
        evaluate_srm_chi_square([1000])
    with pytest.raises(ValueError):
        evaluate_srm_chi_square([0, 0])


def test_newcombe_wilson_ci_properties_and_zero_clicks() -> None:
    lo, hi = newcombe_wilson_diff_ci(
        clicks_treat=250,
        impressions_treat=5000,
        clicks_ctrl=150,
        impressions_ctrl=5000,
    )
    observed_diff = (250 / 5000) - (150 / 5000)
    assert lo < observed_diff < hi
    assert lo > 0.0  # significant positive lift
    assert -1.0 <= lo <= hi <= 1.0

    # Zero clicks in baseline must still produce a finite, valid Newcombe-Wilson interval
    lo0, hi0 = newcombe_wilson_diff_ci(
        clicks_treat=20,
        impressions_treat=1000,
        clicks_ctrl=0,
        impressions_ctrl=1000,
    )
    assert np.isfinite(lo0) and np.isfinite(hi0)
    assert 0.0 < lo0 < 0.02 < hi0 < 0.05


def test_two_proportion_z_and_mde_power() -> None:
    z, p = two_proportion_z_test(250, 5000, 150, 5000)
    assert z > 4.0
    assert p < 1e-5

    z0, p0 = two_proportion_z_test(0, 1000, 0, 1000)
    assert z0 == pytest.approx(0.0)
    assert p0 == pytest.approx(1.0)

    small_n = compute_mde_and_power(0.03, 1000, 1000, observed_treat_ctr=0.045)
    large_n = compute_mde_and_power(0.03, 20000, 20000, observed_treat_ctr=0.045)
    assert large_n["mde_abs"] < small_n["mde_abs"]
    assert large_n["achieved_power"] > small_n["achieved_power"]
    assert large_n["achieved_power"] > 0.99


def test_benjamini_hochberg_step_up_exact() -> None:
    raw = np.array([0.04, 0.001, 0.20, 0.015])
    adj = benjamini_hochberg(raw)
    # Sorted: [0.001, 0.015, 0.04, 0.20] -> scaled: [0.004, 0.03, 0.053333..., 0.20]
    expected = np.array([0.04 * 4 / 3, 0.001 * 4 / 1, 0.20, 0.015 * 4 / 2])
    np.testing.assert_allclose(adj, expected, rtol=1e-12)


def test_false_winner_and_fdr_invalidated_classification() -> None:
    rows = [
        # Test 1: Severe 70/30 SRM + large naive lift -> FALSE_WINNER_SRM
        {
            "clickability_test_id": "t_false_winner",
            "arm_index": 1,
            "created_at": "2013-09-01 12:00:00",
            "test_created_at": "2013-09-01 12:00:00",
            "test_month": "2013-09-01",
            "source_split": "synthetic",
            "headline": "Control Headline",
            "eyecatcher_id": "eye1",
            "impressions": 3000,
            "clicks": 60,
            "arm_ctr": 0.02,
            "upworthy_winner": False,
        },
        {
            "clickability_test_id": "t_false_winner",
            "arm_index": 2,
            "created_at": "2013-09-01 12:00:00",
            "test_created_at": "2013-09-01 12:00:00",
            "test_month": "2013-09-01",
            "source_split": "synthetic",
            "headline": "Broken Cache Skew Winner",
            "eyecatcher_id": "eye2",
            "impressions": 7000,
            "clicks": 280,
            "arm_ctr": 0.04,
            "upworthy_winner": True,
        },
        # Test 2: Clean 5-arm split, 1 arm barely p~0.025 -> fails within-test BH FDR (4 comps)
        {
            "clickability_test_id": "t_fdr_inflated",
            "arm_index": 1,
            "created_at": "2014-06-01 12:00:00",
            "test_created_at": "2014-06-01 12:00:00",
            "test_month": "2014-06-01",
            "source_split": "synthetic",
            "headline": "Base 5-arm",
            "eyecatcher_id": "e1",
            "impressions": 2000,
            "clicks": 40,  # 2.0%
            "arm_ctr": 0.02,
            "upworthy_winner": False,
        },
        {
            "clickability_test_id": "t_fdr_inflated",
            "arm_index": 2,
            "created_at": "2014-06-01 12:00:00",
            "test_created_at": "2014-06-01 12:00:00",
            "test_month": "2014-06-01",
            "source_split": "synthetic",
            "headline": "Arm 2",
            "eyecatcher_id": "e2",
            "impressions": 2000,
            "clicks": 41,
            "arm_ctr": 0.0205,
            "upworthy_winner": False,
        },
        {
            "clickability_test_id": "t_fdr_inflated",
            "arm_index": 3,
            "created_at": "2014-06-01 12:00:00",
            "test_created_at": "2014-06-01 12:00:00",
            "test_month": "2014-06-01",
            "source_split": "synthetic",
            "headline": "Arm 3",
            "eyecatcher_id": "e3",
            "impressions": 2000,
            "clicks": 42,
            "arm_ctr": 0.021,
            "upworthy_winner": False,
        },
        {
            "clickability_test_id": "t_fdr_inflated",
            "arm_index": 4,
            "created_at": "2014-06-01 12:00:00",
            "test_created_at": "2014-06-01 12:00:00",
            "test_month": "2014-06-01",
            "source_split": "synthetic",
            "headline": "Arm 4",
            "eyecatcher_id": "e4",
            "impressions": 2000,
            "clicks": 43,
            "arm_ctr": 0.0215,
            "upworthy_winner": False,
        },
        {
            "clickability_test_id": "t_fdr_inflated",
            "arm_index": 5,
            "created_at": "2014-06-01 12:00:00",
            "test_created_at": "2014-06-01 12:00:00",
            "test_month": "2014-06-01",
            "source_split": "synthetic",
            "headline": "Lucky 5th Arm",
            "eyecatcher_id": "e5",
            "impressions": 2000,
            "clicks": 62,  # 3.1% vs 2.0%, z~2.21, p~0.027 -> BH across 4 comps ~0.108
            "arm_ctr": 0.031,
            "upworthy_winner": True,
        },
        # Test 3: Clean 50/50 split + strong real effect -> CREDIBLE_WINNER
        {
            "clickability_test_id": "t_credible",
            "arm_index": 1,
            "created_at": "2014-07-01 12:00:00",
            "test_created_at": "2014-07-01 12:00:00",
            "test_month": "2014-07-01",
            "source_split": "synthetic",
            "headline": "Credible Base",
            "eyecatcher_id": "c1",
            "impressions": 5000,
            "clicks": 100,
            "arm_ctr": 0.02,
            "upworthy_winner": False,
        },
        {
            "clickability_test_id": "t_credible",
            "arm_index": 2,
            "created_at": "2014-07-01 12:00:00",
            "test_created_at": "2014-07-01 12:00:00",
            "test_month": "2014-07-01",
            "source_split": "synthetic",
            "headline": "Credible Winner",
            "eyecatcher_id": "c2",
            "impressions": 5000,
            "clicks": 250,
            "arm_ctr": 0.05,
            "upworthy_winner": True,
        },
    ]
    df = pd.DataFrame(rows)
    srm_df, enriched_df = run_srm_audit(df)
    summary_df, comps_df = run_stats_engine(enriched_df, srm_df)
    by_id = summary_df.set_index("clickability_test_id")

    assert bool(by_id.loc["t_false_winner", "false_winner_flag"]) is True
    assert by_id.loc["t_false_winner", "audit_verdict"] == "FALSE_WINNER_SRM"
    assert bool(by_id.loc["t_false_winner", "in_upworthy_erratum_window"]) is True

    assert bool(by_id.loc["t_fdr_inflated", "naive_significant"]) is True
    assert by_id.loc["t_fdr_inflated", "srm_status"] == "PASS"
    assert bool(by_id.loc["t_fdr_inflated", "fdr_within_significant"]) is False
    assert bool(by_id.loc["t_fdr_inflated", "fdr_invalidated_flag"]) is True

    assert bool(by_id.loc["t_credible", "credible_winner_flag"]) is True
    assert by_id.loc["t_credible", "audit_verdict"] == "CREDIBLE_WINNER"
    assert len(comps_df) == 6  # 1 + 4 + 1 non-baseline comparisons


def test_ingest_validation_and_degenerate_filtering(tmp_path: Path) -> None:
    bad_csv = tmp_path / "bad.csv"
    pd.DataFrame({"clickability_test_id": ["a"], "impressions": [100]}).to_csv(bad_csv, index=False)
    with pytest.raises(SchemaValidationError):
        ingest_to_duckdb(bad_csv, db_path=":memory:")

    messy_csv = tmp_path / "messy.csv"
    pd.DataFrame(
        [
            # Valid 2-arm test
            {"clickability_test_id": "ok_test", "impressions": 500, "clicks": 20, "headline": "H1", "eyecatcher_id": "E1", "created_at": "2014-05-01 10:00:00"},
            {"clickability_test_id": "ok_test", "impressions": 500, "clicks": 10, "headline": "H2", "eyecatcher_id": "E2", "created_at": "2014-05-01 10:00:00"},
            # Degenerate: single variant
            {"clickability_test_id": "one_arm", "impressions": 500, "clicks": 10, "headline": "H3", "eyecatcher_id": "E3", "created_at": "2014-05-01 10:00:00"},
            # Degenerate: zero clicks
            {"clickability_test_id": "no_clicks", "impressions": 500, "clicks": 0, "headline": "H4", "eyecatcher_id": "E4", "created_at": "2014-05-01 10:00:00"},
            {"clickability_test_id": "no_clicks", "impressions": 500, "clicks": 0, "headline": "H5", "eyecatcher_id": "E5", "created_at": "2014-05-01 10:00:00"},
            # Degenerate: < 100 total impressions
            {"clickability_test_id": "tiny_imp", "impressions": 40, "clicks": 2, "headline": "H6", "eyecatcher_id": "E6", "created_at": "2014-05-01 10:00:00"},
            {"clickability_test_id": "tiny_imp", "impressions": 40, "clicks": 1, "headline": "H7", "eyecatcher_id": "E7", "created_at": "2014-05-01 10:00:00"},
            # Invalid row: clicks > impressions
            {"clickability_test_id": "ok_test", "impressions": 10, "clicks": 50, "headline": "BAD", "eyecatcher_id": "EB", "created_at": "2014-05-01 10:00:00"},
        ]
    ).to_csv(messy_csv, index=False)

    db_file = tmp_path / "test_ingest.duckdb"
    res = ingest_to_duckdb(messy_csv, db_path=db_file)
    assert res.audit_counts["raw_rows_loaded"] == 8
    assert res.audit_counts["invalid_rows_dropped"] == 1
    assert res.audit_counts["dropped_single_variant"] == 1
    assert res.audit_counts["dropped_zero_clicks"] == 1
    assert res.audit_counts["dropped_low_impressions"] == 1
    assert res.audit_counts["valid_tests_retained"] == 1
    assert res.audit_counts["valid_arms_retained"] == 2


def test_end_to_end_pipeline_on_500_row_sample(tmp_path: Path) -> None:
    assert SAMPLE_CSV.exists(), f"Missing sample CSV at {SAMPLE_CSV}"
    db_file = tmp_path / "sample_forensics.duckdb"
    pq_dir = tmp_path / "parquet"

    summary = run_pipeline(input_path=SAMPLE_CSV, db_path=db_file, parquet_dir=pq_dir)
    assert summary.raw_tests_discovered == 107
    assert summary.valid_tests_audited > 0
    assert (
        summary.srm_fail_count + summary.srm_warning_count + summary.srm_pass_count
        == summary.valid_tests_audited
    )
    assert (pq_dir / "test_audit_summary.parquet").exists()
    assert (pq_dir / "arm_comparisons.parquet").exists()

    conn = duckdb.connect(str(db_file), read_only=True)
    try:
        tables = {row[0] for row in conn.execute("SHOW TABLES").fetchall()}
        assert {
            "ingestion_audit",
            "dropped_tests",
            "srm_test_results",
            "variant_audit",
            "arm_comparisons",
            "test_audit_summary",
            "monthly_audit_summary",
            "pipeline_metadata",
        }.issubset(tables)
        count = conn.execute("SELECT COUNT(*) FROM test_audit_summary").fetchone()[0]
        assert count == summary.valid_tests_audited
    finally:
        conn.close()
