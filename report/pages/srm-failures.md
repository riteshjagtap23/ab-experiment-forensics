---
title: SRM Failures — Broken Randomization Deep-Dive
---

Sample Ratio Mismatch (SRM) compares observed arm impressions against the intended uniform traffic share (`1/k` across `k >= 2` headline arms) via a Chi-Square Goodness-of-Fit test at `alpha_SRM = 0.001`.

```sql erratum_comparison
SELECT
    CASE
        WHEN in_upworthy_erratum_window THEN 'Erratum Window (Jun 25, 2013 – Jan 10, 2014)'
        ELSE 'Outside Erratum Window'
    END AS period_group,
    SUM(test_count)::BIGINT AS total_tests,
    SUM(CASE WHEN srm_status = 'FAIL' THEN test_count ELSE 0 END)::BIGINT AS srm_fail_tests,
    SUM(CASE WHEN srm_status = 'WARNING' THEN test_count ELSE 0 END)::BIGINT AS srm_warning_tests,
    SUM(CASE WHEN srm_status = 'FAIL' THEN test_count ELSE 0 END)::DOUBLE / NULLIF(SUM(test_count), 0) AS srm_fail_rate,
    SUM(CASE WHEN false_winner_flag THEN test_count ELSE 0 END)::BIGINT AS false_winners
FROM forensics.verdict_summary
GROUP BY 1
ORDER BY 1 DESC
```

## Empirical Validation Against the June 2024 Upworthy Erratum

Our independent SRM pipeline surfaces **7,004 experiments** inside the June 25, 2013 – January 10, 2014 window—**69.8% fail SRM** (`4,886` tests)—while the remaining **25,467 tests** outside that window fail at just **0.47%** (`119` tests).

<DataTable data={erratum_comparison} rows=5>
    <Column id=period_group title="Archive Period"/>
    <Column id=total_tests title="Valid Tests" fmt="num0"/>
    <Column id=srm_fail_tests title="SRM FAIL (p < 0.001)" fmt="num0"/>
    <Column id=srm_warning_tests title="SRM WARNING" fmt="num0"/>
    <Column id=srm_fail_rate title="SRM Fail Rate" fmt="pct2"/>
    <Column id=false_winners title="False Winners" fmt="num0"/>
</DataTable>

## Multi-Arm Complexity (k = 2 to 20)

Upworthy experiments frequently test 4 to 6 variants simultaneously, making dynamic $E_i = N/k$ sizing essential rather than hardcoding 50/50 checks.

```sql srm_by_arms
SELECT
    CASE WHEN n_arms >= 8 THEN '8+ arms' ELSE CAST(n_arms AS VARCHAR) || ' arms' END AS arm_bucket,
    MIN(n_arms) AS sort_key,
    SUM(test_count)::BIGINT AS total_tests,
    SUM(CASE WHEN srm_status = 'FAIL' THEN test_count ELSE 0 END)::BIGINT AS srm_fail_tests,
    SUM(CASE WHEN srm_status = 'FAIL' THEN test_count ELSE 0 END)::DOUBLE / NULLIF(SUM(test_count), 0) AS srm_fail_rate
FROM forensics.verdict_summary
GROUP BY 1
ORDER BY sort_key
```

<BarChart
    data={srm_by_arms}
    x=arm_bucket
    y=srm_fail_rate
    yFmt="pct1"
    title="SRM Failure Rate by Number of Experiment Arms"
    yAxisTitle="SRM Fail Rate"
/>

## Allocation Skew Magnitude (`max_share - min_share`)

Statistical significance (`p_SRM`) scales with sample size; **allocation skew** reveals the operational severity of the traffic bug. Clean tests cluster tightly below 3% skew, whereas SRM failures exhibit skews reaching 50%–99%.

```sql skew_hist
SELECT
    skew_bin_start,
    srm_status,
    SUM(test_count)::BIGINT AS experiments
FROM forensics.skew_distribution
GROUP BY 1, 2
ORDER BY 1, 2
```

<BarChart
    data={skew_hist}
    x=skew_bin_start
    xFmt="pct0"
    y=experiments
    series=srm_status
    type="stacked"
    title="Distribution of Allocation Skew by SRM Status"
    xAxisTitle="Allocation Skew Bin (max arm share - min arm share)"
/>

## Most Severe SRM Failures (Top 1,500 Sample)

<Dropdown name=srm_status_filter title="SRM Status">
    <DropdownOption value="%" valueLabel="FAIL & WARNING"/>
    <DropdownOption value="FAIL" valueLabel="FAIL Only (p < 0.001)"/>
    <DropdownOption value="WARNING" valueLabel="WARNING Only (0.001 <= p < 0.01)"/>
</Dropdown>

<Dropdown name=erratum_filter title="Erratum Window">
    <DropdownOption value="%" valueLabel="All Dates"/>
    <DropdownOption value="true" valueLabel="Inside Jun 2013 – Jan 2014 Window"/>
    <DropdownOption value="false" valueLabel="Outside Erratum Window"/>
</Dropdown>

```sql severe_srm_rows
SELECT
    clickability_test_id,
    test_created_at,
    n_arms,
    total_impressions,
    srm_status,
    allocation_skew,
    max_arm_share,
    min_arm_share,
    chi2_stat,
    p_srm,
    false_winner_flag,
    top_headline
FROM forensics.srm_failures_sample
WHERE srm_status LIKE '${inputs.srm_status_filter.value}'
  AND CAST(in_upworthy_erratum_window AS VARCHAR) LIKE '${inputs.erratum_filter.value}'
ORDER BY allocation_skew DESC, p_srm ASC
```

<ScatterPlot
    data={severe_srm_rows}
    x=total_impressions
    y=allocation_skew
    yFmt="pct1"
    series=srm_status
    title="Traffic Volume vs. Allocation Skew Among Flagged Experiments"
/>

<DataTable data={severe_srm_rows} search=true rows=15>
    <Column id=clickability_test_id title="Test ID"/>
    <Column id=test_created_at title="Created At" fmt="yyyy-mm-dd"/>
    <Column id=n_arms title="Arms"/>
    <Column id=total_impressions title="Impressions" fmt="num0"/>
    <Column id=srm_status title="SRM Status"/>
    <Column id=allocation_skew title="Skew" fmt="pct1"/>
    <Column id=chi2_stat title="Chi2" fmt="num1"/>
    <Column id=false_winner_flag title="False Winner"/>
    <Column id=top_headline title="Top Headline"/>
</DataTable>
