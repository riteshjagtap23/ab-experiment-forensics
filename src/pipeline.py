"""Stage 4 Orchestrator: End-to-end Upworthy A/B Forensics pipeline (CSV -> DuckDB -> Parquet)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

import pandas as pd

try:
    from src.ingest import create_duckdb_connection, ingest_to_duckdb
    from src.srm_audit import DEFAULT_SRM_FAIL_ALPHA, DEFAULT_SRM_WARN_ALPHA, run_srm_audit
    from src.stats_engine import DEFAULT_ALPHA, DEFAULT_TARGET_POWER, run_stats_engine
except ImportError:  # pragma: no cover - supports running directly via `python src/pipeline.py`
    from ingest import create_duckdb_connection, ingest_to_duckdb
    from srm_audit import DEFAULT_SRM_FAIL_ALPHA, DEFAULT_SRM_WARN_ALPHA, run_srm_audit
    from stats_engine import DEFAULT_ALPHA, DEFAULT_TARGET_POWER, run_stats_engine

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "processed" / "forensics.duckdb"
DEFAULT_PARQUET_DIR = PROJECT_ROOT / "data" / "processed"


@dataclass(frozen=True)
class PipelineSummary:
    """High-level metrics produced by a full pipeline run."""

    db_path: str
    parquet_dir: str
    input_files: tuple[str, ...]
    raw_tests_discovered: int
    total_tests_dropped: int
    valid_tests_audited: int
    srm_fail_count: int
    srm_warning_count: int
    srm_pass_count: int
    srm_fail_rate: float
    naive_significant_count: int
    false_winner_count: int
    false_winner_share_of_naive: float
    fdr_invalidated_count: int
    credible_winner_count: int


def run_pipeline(
    input_path: str | Path | Sequence[str | Path] = DEFAULT_DATA_DIR,
    db_path: str | Path = DEFAULT_DB_PATH,
    parquet_dir: str | Path | None = DEFAULT_PARQUET_DIR,
    min_arms: int = 2,
    min_total_clicks: int = 1,
    min_total_impressions: int = 100,
    srm_fail_alpha: float = DEFAULT_SRM_FAIL_ALPHA,
    srm_warn_alpha: float = DEFAULT_SRM_WARN_ALPHA,
    alpha: float = DEFAULT_ALPHA,
    target_power: float = DEFAULT_TARGET_POWER,
) -> PipelineSummary:
    """Execute Stages 1-3 and write curated DuckDB tables and Parquet outputs."""
    db_target = str(db_path)
    conn = create_duckdb_connection(db_target)
    try:
        ingest_res = ingest_to_duckdb(
            csv_paths=input_path,
            db_path=db_target,
            min_arms=min_arms,
            min_total_clicks=min_total_clicks,
            min_total_impressions=min_total_impressions,
            conn=conn,
        )

        variants_df = conn.execute("SELECT * FROM valid_variants").df()
        srm_tests_df, enriched_variants_df = run_srm_audit(
            variants_df,
            fail_alpha=srm_fail_alpha,
            warn_alpha=srm_warn_alpha,
        )
        test_summary_df, arm_comparisons_df = run_stats_engine(
            enriched_variants_df,
            srm_tests_df,
            alpha=alpha,
            target_power=target_power,
        )

        conn.register("_srm_tests_df", srm_tests_df)
        conn.execute("CREATE OR REPLACE TABLE srm_test_results AS SELECT * FROM _srm_tests_df")
        conn.unregister("_srm_tests_df")

        conn.register("_variant_audit_df", enriched_variants_df)
        conn.execute("CREATE OR REPLACE TABLE variant_audit AS SELECT * FROM _variant_audit_df")
        conn.unregister("_variant_audit_df")

        conn.register("_arm_comparisons_df", arm_comparisons_df)
        conn.execute("CREATE OR REPLACE TABLE arm_comparisons AS SELECT * FROM _arm_comparisons_df")
        conn.unregister("_arm_comparisons_df")

        conn.register("_test_summary_df", test_summary_df)
        conn.execute("CREATE OR REPLACE TABLE test_audit_summary AS SELECT * FROM _test_summary_df")
        conn.unregister("_test_summary_df")

        conn.execute(
            """
            CREATE OR REPLACE TABLE monthly_audit_summary AS
            SELECT
                test_month,
                COUNT(*)::BIGINT AS total_tests,
                SUM(CASE WHEN srm_status = 'FAIL' THEN 1 ELSE 0 END)::BIGINT AS srm_fail_tests,
                SUM(CASE WHEN srm_status = 'WARNING' THEN 1 ELSE 0 END)::BIGINT AS srm_warning_tests,
                SUM(CASE WHEN srm_status = 'PASS' THEN 1 ELSE 0 END)::BIGINT AS srm_pass_tests,
                AVG(CASE WHEN srm_status = 'FAIL' THEN 1.0 ELSE 0.0 END) AS srm_fail_rate,
                SUM(CASE WHEN naive_significant THEN 1 ELSE 0 END)::BIGINT AS naive_significant_tests,
                SUM(CASE WHEN false_winner_flag THEN 1 ELSE 0 END)::BIGINT AS false_winner_tests,
                SUM(CASE WHEN credible_winner_flag THEN 1 ELSE 0 END)::BIGINT AS credible_winner_tests,
                AVG(allocation_skew) AS avg_allocation_skew,
                BOOL_OR(in_upworthy_erratum_window) AS overlaps_erratum_window
            FROM test_audit_summary
            GROUP BY test_month
            ORDER BY test_month
            """
        )

        valid_count = len(test_summary_df)
        srm_fail_count = int((test_summary_df["srm_status"] == "FAIL").sum()) if valid_count else 0
        srm_warn_count = int((test_summary_df["srm_status"] == "WARNING").sum()) if valid_count else 0
        srm_pass_count = int((test_summary_df["srm_status"] == "PASS").sum()) if valid_count else 0
        naive_sig_count = int(test_summary_df["naive_significant"].sum()) if valid_count else 0
        false_winner_count = int(test_summary_df["false_winner_flag"].sum()) if valid_count else 0
        fdr_invalid_count = int(test_summary_df["fdr_invalidated_flag"].sum()) if valid_count else 0
        credible_winner_count = int(test_summary_df["credible_winner_flag"].sum()) if valid_count else 0

        srm_fail_rate = (srm_fail_count / valid_count) if valid_count else 0.0
        fw_share_of_naive = (false_winner_count / naive_sig_count) if naive_sig_count else 0.0

        meta_df = pd.DataFrame(
            [
                {
                    "run_timestamp_utc": datetime.now(timezone.utc).isoformat(),
                    "input_files": ", ".join(Path(p).name for p in ingest_res.input_files),
                    "raw_tests_discovered": ingest_res.audit_counts["raw_tests_discovered"],
                    "total_tests_dropped": ingest_res.audit_counts["total_tests_dropped"],
                    "valid_tests_audited": valid_count,
                    "srm_fail_alpha": srm_fail_alpha,
                    "srm_warn_alpha": srm_warn_alpha,
                    "inference_alpha": alpha,
                    "target_power": target_power,
                    "srm_fail_count": srm_fail_count,
                    "srm_warning_count": srm_warn_count,
                    "srm_pass_count": srm_pass_count,
                    "srm_fail_rate": srm_fail_rate,
                    "naive_significant_count": naive_sig_count,
                    "false_winner_count": false_winner_count,
                    "false_winner_share_of_naive": fw_share_of_naive,
                    "fdr_invalidated_count": fdr_invalid_count,
                    "credible_winner_count": credible_winner_count,
                }
            ]
        )
        conn.register("_meta_df", meta_df)
        conn.execute("CREATE OR REPLACE TABLE pipeline_metadata AS SELECT * FROM _meta_df")
        conn.unregister("_meta_df")

        if parquet_dir is not None:
            out_dir = Path(parquet_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            export_tables = (
                "test_audit_summary",
                "arm_comparisons",
                "variant_audit",
                "dropped_tests",
                "ingestion_audit",
                "monthly_audit_summary",
            )
            for tbl in export_tables:
                pq_path = (out_dir / f"{tbl}.parquet").as_posix()
                conn.execute(f"COPY {tbl} TO '{pq_path}' (FORMAT PARQUET, COMPRESSION ZSTD)")

        return PipelineSummary(
            db_path=db_target,
            parquet_dir=str(parquet_dir) if parquet_dir is not None else "",
            input_files=ingest_res.input_files,
            raw_tests_discovered=ingest_res.audit_counts["raw_tests_discovered"],
            total_tests_dropped=ingest_res.audit_counts["total_tests_dropped"],
            valid_tests_audited=valid_count,
            srm_fail_count=srm_fail_count,
            srm_warning_count=srm_warn_count,
            srm_pass_count=srm_pass_count,
            srm_fail_rate=srm_fail_rate,
            naive_significant_count=naive_sig_count,
            false_winner_count=false_winner_count,
            false_winner_share_of_naive=fw_share_of_naive,
            fdr_invalidated_count=fdr_invalid_count,
            credible_winner_count=credible_winner_count,
        )
    finally:
        conn.close()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the A/B Experiment Forensics & SRM Audit pipeline."
    )
    parser.add_argument(
        "--input",
        default=str(DEFAULT_DATA_DIR),
        help="Path to a CSV file or directory containing Upworthy CSVs (default: data/).",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help="Output DuckDB path (default: data/processed/forensics.duckdb).",
    )
    parser.add_argument(
        "--parquet-dir",
        default=str(DEFAULT_PARQUET_DIR),
        help="Directory for Parquet exports (default: data/processed/).",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    summary = run_pipeline(
        input_path=args.input,
        db_path=args.db,
        parquet_dir=args.parquet_dir,
    )
    print("=== A/B Experiment Forensics Pipeline Complete ===")
    print(f"Input files            : {len(summary.input_files)}")
    print(f"Raw tests discovered   : {summary.raw_tests_discovered:,}")
    print(f"Degenerate tests drop  : {summary.total_tests_dropped:,}")
    print(f"Valid tests audited    : {summary.valid_tests_audited:,}")
    print(f"SRM FAIL (p < 0.001)   : {summary.srm_fail_count:,} ({summary.srm_fail_rate:.2%})")
    print(f"SRM WARNING            : {summary.srm_warning_count:,}")
    print(f"SRM PASS               : {summary.srm_pass_count:,}")
    print(f"Naive sig winners      : {summary.naive_significant_count:,}")
    print(
        f"False winners (SRM)    : {summary.false_winner_count:,} "
        f"({summary.false_winner_share_of_naive:.2%} of naive winners)"
    )
    print(f"FDR-invalidated winners: {summary.fdr_invalidated_count:,}")
    print(f"Credible winners       : {summary.credible_winner_count:,}")
    print(f"DuckDB output          : {summary.db_path}")


if __name__ == "__main__":
    main()
