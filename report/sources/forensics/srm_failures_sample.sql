SELECT
    clickability_test_id,
    test_created_at,
    test_month,
    source_split,
    n_arms,
    total_impressions,
    total_clicks,
    chi2_stat,
    p_srm,
    srm_status,
    max_arm_share,
    min_arm_share,
    allocation_skew,
    in_upworthy_erratum_window,
    naive_significant,
    false_winner_flag,
    top_headline,
    abs_lift,
    rel_lift,
    p_naive
FROM test_audit_summary
WHERE srm_status IN ('FAIL', 'WARNING')
ORDER BY p_srm ASC, allocation_skew DESC
LIMIT 1500
