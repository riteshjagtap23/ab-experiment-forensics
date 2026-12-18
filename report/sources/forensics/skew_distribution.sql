SELECT
    FLOOR(LEAST(allocation_skew, 0.98) * 50) / 50.0 AS skew_bin_start,
    srm_status,
    in_upworthy_erratum_window,
    COUNT(*)::BIGINT AS test_count
FROM test_audit_summary
GROUP BY 1, 2, 3
ORDER BY 1, 2, 3
