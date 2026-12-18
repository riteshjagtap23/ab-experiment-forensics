SELECT
    audit_verdict,
    srm_status,
    n_arms,
    source_split,
    in_upworthy_erratum_window,
    naive_significant,
    false_winner_flag,
    fdr_invalidated_flag,
    credible_winner_flag,
    COUNT(*)::BIGINT AS test_count,
    SUM(total_impressions)::BIGINT AS total_impressions,
    SUM(total_clicks)::BIGINT AS total_clicks,
    AVG(allocation_skew) AS avg_allocation_skew,
    AVG(abs_lift) AS avg_abs_lift,
    AVG(achieved_power) AS avg_achieved_power
FROM test_audit_summary
GROUP BY
    audit_verdict,
    srm_status,
    n_arms,
    source_split,
    in_upworthy_erratum_window,
    naive_significant,
    false_winner_flag,
    fdr_invalidated_flag,
    credible_winner_flag
