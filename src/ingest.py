"""Stage 1: CSV ingestion, schema validation, and test-level aggregation in DuckDB."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import duckdb

REQUIRED_COLUMNS: tuple[str, ...] = (
    "clickability_test_id",
    "impressions",
    "clicks",
    "headline",
    "eyecatcher_id",
    "created_at",
)

OPTIONAL_COLUMNS: tuple[str, ...] = (
    "excerpt",
    "lede",
    "slug",
    "significance",
    "first_place",
    "winner",
    "share_text",
    "square",
    "test_week",
    "updated_at",
)


class SchemaValidationError(ValueError):
    """Raised when an input CSV is missing required experiment columns."""


@dataclass(frozen=True)
class IngestionResult:
    """Summary of Stage 1 DuckDB ingestion and degenerate-test filtering."""

    db_path: str
    input_files: tuple[str, ...]
    audit_counts: dict[str, int]


def infer_source_split(csv_path: Path) -> str:
    """Infer dataset split label from the input CSV filename."""
    name = csv_path.name.lower()
    for split in ("exploratory", "confirmatory", "holdout", "undeployed", "sample"):
        if split in name:
            return split
    return csv_path.stem


def resolve_input_csvs(input_path: str | Path | Sequence[str | Path]) -> list[Path]:
    """Resolve a file, directory, or sequence of CSV paths into validated Path objects."""
    if isinstance(input_path, (str, Path)):
        path = Path(input_path)
        if not path.exists():
            raise FileNotFoundError(f"Input path does not exist: {path}")
        if path.is_dir():
            archive_files = sorted(path.glob("upworthy-archive-*.csv"))
            if archive_files:
                return archive_files
            sample_file = path / "sample_upworthy_500.csv"
            if sample_file.exists():
                return [sample_file]
            csv_files = sorted(path.glob("*.csv"))
            if csv_files:
                return csv_files
            raise FileNotFoundError(f"No CSV files found in directory: {path}")
        return [path]

    resolved = [Path(p) for p in input_path]
    if not resolved:
        raise ValueError("input_path sequence must not be empty.")
    for path in resolved:
        if not path.exists():
            raise FileNotFoundError(f"Input CSV does not exist: {path}")
    return resolved


def create_duckdb_connection(
    db_path: str | Path = ":memory:",
    read_only: bool = False,
) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection, keeping file format compatible with Evidence.dev (v1.4)."""
    target = str(db_path)
    if target != ":memory:" and not read_only:
        Path(target).parent.mkdir(parents=True, exist_ok=True)

    conn = duckdb.connect(target, read_only=read_only)
    if target != ":memory:" and not read_only:
        version_parts = tuple(int(part) for part in duckdb.__version__.split(".")[:2])
        if version_parts >= (1, 5):
            try:
                conn.execute("SET storage_compatibility_version = 'v1.4.0'")
            except duckdb.Error:
                pass
    return conn


def _validate_csv_schema(conn: duckdb.DuckDBPyConnection, csv_path: Path) -> set[str]:
    """Verify required columns exist in the CSV before full load."""
    describe_rows = conn.execute(
        """
        DESCRIBE
        SELECT *
        FROM read_csv(
            ?,
            header = true,
            all_varchar = true,
            sample_size = 1000,
            strict_mode = false
        )
        """,
        [str(csv_path)],
    ).fetchall()
    present_columns = {row[0] for row in describe_rows}
    missing = [col for col in REQUIRED_COLUMNS if col not in present_columns]
    if missing:
        raise SchemaValidationError(
            f"CSV '{csv_path}' is missing required columns: {missing}. "
            f"Found columns: {sorted(present_columns)}"
        )
    return present_columns


def _sql_varchar_expr(col_name: str, present_columns: set[str]) -> str:
    """Return SQL expression selecting an optional VARCHAR column or NULL."""
    if col_name in present_columns:
        return f'NULLIF(TRIM(CAST("{col_name}" AS VARCHAR)), \'\')'
    return "CAST(NULL AS VARCHAR)"


def ingest_to_duckdb(
    csv_paths: str | Path | Sequence[str | Path],
    db_path: str | Path = ":memory:",
    min_arms: int = 2,
    min_total_clicks: int = 1,
    min_total_impressions: int = 100,
    min_arm_impressions: int = 1,
    conn: duckdb.DuckDBPyConnection | None = None,
) -> IngestionResult:
    """Load Upworthy-format CSV(s) into DuckDB, validate schema, and filter degenerate tests.

    Creates tables:
    - ``raw_rows_clean``: sanitized variant rows with validity annotations
    - ``test_aggregates``: per-test summary across all discovered tests
    - ``dropped_tests``: degenerate tests removed prior to statistical testing
    - ``valid_tests``: eligible multi-arm tests retained for SRM and lift analysis
    - ``valid_variants``: arm-level rows for ``valid_tests`` with deterministic ``arm_index``
    - ``ingestion_audit``: exact counts of loaded, invalid, dropped, and retained records
    """
    resolved_paths = resolve_input_csvs(csv_paths)
    owns_conn = conn is None
    active_conn = conn if conn is not None else create_duckdb_connection(db_path)

    try:
        active_conn.execute("DROP TABLE IF EXISTS _raw_staging")
        for idx, csv_path in enumerate(resolved_paths):
            present_columns = _validate_csv_schema(active_conn, csv_path)
            split_label = infer_source_split(csv_path)

            select_sql = f"""
            SELECT
                ? AS source_file,
                ? AS source_split,
                ROW_NUMBER() OVER () AS file_row_number,
                NULLIF(TRIM(CAST("clickability_test_id" AS VARCHAR)), '') AS clickability_test_id_raw,
                TRY_CAST(NULLIF(TRIM(CAST("impressions" AS VARCHAR)), '') AS BIGINT) AS impressions_raw,
                TRY_CAST(NULLIF(TRIM(CAST("clicks" AS VARCHAR)), '') AS BIGINT) AS clicks_raw,
                COALESCE(
                    TRY_CAST(NULLIF(TRIM(CAST("created_at" AS VARCHAR)), '') AS TIMESTAMP),
                    TRY_STRPTIME(NULLIF(TRIM(CAST("created_at" AS VARCHAR)), ''), '%Y-%m-%d %H:%M:%S')
                ) AS created_at_raw,
                COALESCE(
                    TRY_CAST({_sql_varchar_expr("updated_at", present_columns)} AS TIMESTAMP),
                    TRY_STRPTIME({_sql_varchar_expr("updated_at", present_columns)}, '%Y-%m-%d %H:%M:%S')
                ) AS updated_at_raw,
                COALESCE({_sql_varchar_expr("headline", present_columns)}, '') AS headline,
                {_sql_varchar_expr("eyecatcher_id", present_columns)} AS eyecatcher_id,
                {_sql_varchar_expr("excerpt", present_columns)} AS excerpt,
                {_sql_varchar_expr("lede", present_columns)} AS lede,
                {_sql_varchar_expr("slug", present_columns)} AS slug,
                TRY_CAST({_sql_varchar_expr("significance", present_columns)} AS DOUBLE) AS upworthy_significance,
                TRY_CAST({_sql_varchar_expr("first_place", present_columns)} AS BOOLEAN) AS upworthy_first_place,
                TRY_CAST({_sql_varchar_expr("winner", present_columns)} AS BOOLEAN) AS upworthy_winner,
                {_sql_varchar_expr("share_text", present_columns)} AS share_text,
                {_sql_varchar_expr("square", present_columns)} AS square,
                {_sql_varchar_expr("test_week", present_columns)} AS test_week
            FROM read_csv(
                ?,
                header = true,
                all_varchar = true,
                strict_mode = false
            )
            """
            if idx == 0:
                active_conn.execute(
                    f"CREATE TABLE _raw_staging AS {select_sql}",
                    [csv_path.name, split_label, str(csv_path)],
                )
            else:
                active_conn.execute(
                    f"INSERT INTO _raw_staging {select_sql}",
                    [csv_path.name, split_label, str(csv_path)],
                )

        active_conn.execute(
            """
            CREATE OR REPLACE TABLE raw_rows_clean AS
            SELECT
                source_file,
                source_split,
                file_row_number,
                clickability_test_id_raw AS clickability_test_id,
                impressions_raw AS impressions,
                clicks_raw AS clicks,
                created_at_raw AS created_at,
                updated_at_raw AS updated_at,
                headline,
                eyecatcher_id,
                excerpt,
                lede,
                slug,
                upworthy_significance,
                upworthy_first_place,
                upworthy_winner,
                share_text,
                square,
                test_week,
                CASE
                    WHEN clickability_test_id_raw IS NULL THEN 'missing_test_id'
                    WHEN impressions_raw IS NULL OR impressions_raw < 0 THEN 'invalid_impressions'
                    WHEN clicks_raw IS NULL OR clicks_raw < 0 THEN 'invalid_clicks'
                    WHEN clicks_raw > impressions_raw THEN 'clicks_exceed_impressions'
                    WHEN created_at_raw IS NULL THEN 'invalid_created_at'
                    ELSE NULL
                END AS row_invalid_reason,
                (
                    clickability_test_id_raw IS NOT NULL
                    AND impressions_raw IS NOT NULL AND impressions_raw >= 0
                    AND clicks_raw IS NOT NULL AND clicks_raw >= 0
                    AND clicks_raw <= impressions_raw
                    AND created_at_raw IS NOT NULL
                ) AS row_valid
            FROM _raw_staging
            """
        )
        active_conn.execute("DROP TABLE IF EXISTS _raw_staging")

        active_conn.execute(
            f"""
            CREATE OR REPLACE TABLE test_aggregates AS
            WITH grouped AS (
                SELECT
                    clickability_test_id,
                    COUNT(*)::INTEGER AS n_arms,
                    SUM(impressions)::BIGINT AS total_impressions,
                    SUM(clicks)::BIGINT AS total_clicks,
                    MIN(impressions)::BIGINT AS min_arm_impressions,
                    MAX(impressions)::BIGINT AS max_arm_impressions,
                    MIN(created_at) AS test_created_at,
                    DATE_TRUNC('month', MIN(created_at))::DATE AS test_month,
                    MIN(source_split) AS source_split
                FROM raw_rows_clean
                WHERE row_valid
                GROUP BY clickability_test_id
            )
            SELECT
                clickability_test_id,
                n_arms,
                total_impressions,
                total_clicks,
                min_arm_impressions,
                max_arm_impressions,
                test_created_at,
                test_month,
                source_split,
                (n_arms < {int(min_arms)}) AS is_single_variant,
                (total_clicks < {int(min_total_clicks)}) AS is_zero_clicks,
                (total_impressions < {int(min_total_impressions)}) AS is_low_impressions,
                (min_arm_impressions < {int(min_arm_impressions)}) AS is_invalid_arm,
                CASE
                    WHEN n_arms < {int(min_arms)} THEN 'single_variant'
                    WHEN min_arm_impressions < {int(min_arm_impressions)} THEN 'zero_impression_arm'
                    WHEN total_clicks < {int(min_total_clicks)} THEN 'zero_clicks'
                    WHEN total_impressions < {int(min_total_impressions)} THEN 'low_impressions'
                    ELSE NULL
                END AS drop_reason,
                (
                    n_arms >= {int(min_arms)}
                    AND min_arm_impressions >= {int(min_arm_impressions)}
                    AND total_clicks >= {int(min_total_clicks)}
                    AND total_impressions >= {int(min_total_impressions)}
                ) AS is_valid_test
            FROM grouped
            """
        )

        active_conn.execute(
            """
            CREATE OR REPLACE TABLE dropped_tests AS
            SELECT *
            FROM test_aggregates
            WHERE NOT is_valid_test
            ORDER BY test_created_at, clickability_test_id
            """
        )

        active_conn.execute(
            """
            CREATE OR REPLACE TABLE valid_tests AS
            SELECT
                clickability_test_id,
                n_arms,
                total_impressions,
                total_clicks,
                min_arm_impressions,
                max_arm_impressions,
                test_created_at,
                test_month,
                source_split
            FROM test_aggregates
            WHERE is_valid_test
            ORDER BY test_created_at, clickability_test_id
            """
        )

        active_conn.execute(
            """
            CREATE OR REPLACE TABLE valid_variants AS
            SELECT
                r.clickability_test_id,
                ROW_NUMBER() OVER (
                    PARTITION BY r.clickability_test_id
                    ORDER BY
                        r.created_at ASC,
                        COALESCE(r.slug, '') ASC,
                        r.headline ASC,
                        COALESCE(r.eyecatcher_id, '') ASC,
                        r.source_file ASC,
                        r.file_row_number ASC
                )::INTEGER AS arm_index,
                vt.n_arms,
                vt.total_impressions,
                vt.total_clicks,
                vt.test_created_at,
                vt.test_month,
                r.source_split,
                r.created_at,
                r.headline,
                r.eyecatcher_id,
                r.excerpt,
                r.lede,
                r.slug,
                r.share_text,
                r.impressions,
                r.clicks,
                (CAST(r.clicks AS DOUBLE) / r.impressions) AS arm_ctr,
                r.upworthy_significance,
                r.upworthy_first_place,
                r.upworthy_winner
            FROM raw_rows_clean r
            INNER JOIN valid_tests vt
                ON r.clickability_test_id = vt.clickability_test_id
            WHERE r.row_valid
            ORDER BY r.clickability_test_id, arm_index
            """
        )

        counts_row = active_conn.execute(
            """
            SELECT
                (SELECT COUNT(*)::BIGINT FROM raw_rows_clean) AS raw_rows_loaded,
                (SELECT COUNT(*)::BIGINT FROM raw_rows_clean WHERE NOT row_valid) AS invalid_rows_dropped,
                (SELECT COUNT(*)::BIGINT FROM test_aggregates) AS raw_tests_discovered,
                (SELECT COUNT(*)::BIGINT FROM dropped_tests) AS total_tests_dropped,
                (SELECT COUNT(*)::BIGINT FROM dropped_tests WHERE drop_reason = 'single_variant') AS dropped_single_variant,
                (SELECT COUNT(*)::BIGINT FROM dropped_tests WHERE drop_reason = 'zero_impression_arm') AS dropped_zero_impression_arm,
                (SELECT COUNT(*)::BIGINT FROM dropped_tests WHERE drop_reason = 'zero_clicks') AS dropped_zero_clicks,
                (SELECT COUNT(*)::BIGINT FROM dropped_tests WHERE drop_reason = 'low_impressions') AS dropped_low_impressions,
                (SELECT COUNT(*)::BIGINT FROM valid_tests) AS valid_tests_retained,
                (SELECT COUNT(*)::BIGINT FROM valid_variants) AS valid_arms_retained
            """
        ).fetchone()

        metric_specs = [
            ("raw_rows_loaded", counts_row[0], "Total variant rows read from input CSV(s)"),
            ("invalid_rows_dropped", counts_row[1], "Malformed rows removed (null ID, negative counts, clicks > impressions, bad timestamp)"),
            ("raw_tests_discovered", counts_row[2], "Unique clickability_test_id values across valid rows"),
            ("total_tests_dropped", counts_row[3], "Total degenerate tests excluded prior to statistical inference"),
            ("dropped_single_variant", counts_row[4], f"Dropped tests with fewer than {min_arms} arms"),
            ("dropped_zero_impression_arm", counts_row[5], f"Dropped tests containing an arm with < {min_arm_impressions} impressions"),
            ("dropped_zero_clicks", counts_row[6], f"Dropped tests with < {min_total_clicks} total clicks"),
            ("dropped_low_impressions", counts_row[7], f"Dropped tests with < {min_total_impressions} total impressions"),
            ("valid_tests_retained", counts_row[8], "Eligible multi-arm experiments passed to Stage 2 SRM audit"),
            ("valid_arms_retained", counts_row[9], "Eligible experiment variant rows retained"),
        ]

        active_conn.execute(
            """
            CREATE OR REPLACE TABLE ingestion_audit (
                metric_order INTEGER,
                metric_name VARCHAR,
                metric_value BIGINT,
                description VARCHAR
            )
            """
        )
        active_conn.executemany(
            "INSERT INTO ingestion_audit VALUES (?, ?, ?, ?)",
            [(i + 1, name, int(val), desc) for i, (name, val, desc) in enumerate(metric_specs)],
        )

        audit_counts = {name: int(val) for name, val, _ in metric_specs}
        return IngestionResult(
            db_path=str(db_path),
            input_files=tuple(str(p) for p in resolved_paths),
            audit_counts=audit_counts,
        )
    finally:
        if owns_conn:
            active_conn.close()
