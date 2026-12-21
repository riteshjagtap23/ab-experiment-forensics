SELECT
    clickability_test_id,
    n_arms,
    total_impressions,
    total_clicks,
    drop_reason,
    source_split,
    test_created_at
FROM dropped_tests
UNION ALL
SELECT
    'NONE' AS clickability_test_id,
    0::INTEGER AS n_arms,
    0::BIGINT AS total_impressions,
    0::BIGINT AS total_clicks,
    'No degenerate tests in this dataset' AS drop_reason,
    '—' AS source_split,
    NULL::TIMESTAMP AS test_created_at
WHERE NOT EXISTS (SELECT 1 FROM dropped_tests)
ORDER BY test_created_at, clickability_test_id
