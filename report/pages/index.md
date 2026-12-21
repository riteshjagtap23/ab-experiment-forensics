---
title: A/B Experiment Forensics — Executive Audit Overview
---

<Alert status="info">
  **Live Sample Dataset:** This deployed interactive report is built from the repository's committed 500-row CI sample (`data/sample_upworthy_500.csv`, 107 valid tests). Full 32,487-test Upworthy Research Archive figures are referenced in the audit narrative below.
</Alert>

<Alert status="negative">
  **Core Audit Finding:** Across **32,471 valid multi-arm headline experiments** in the Upworthy Research Archive, **5,005 tests (15.4%) fail Sample Ratio Mismatch (p_SRM below 0.001)**. Without pre-inference SRM gating, **3,254 naive "statistically significant" winners (15.0% of 21,676 raw winners)** would have been shipped from broken traffic randomization.
</Alert>

```sql overview_kpis
SELECT
    SUM(test_count)::BIGINT AS valid_tests_audited,
    SUM(CASE WHEN srm_status = 'FAIL' THEN test_count ELSE 0 END)::BIGINT AS srm_fail_tests,
    SUM(CASE WHEN srm_status = 'FAIL' THEN test_count ELSE 0 END)::DOUBLE / NULLIF(SUM(test_count), 0) AS srm_fail_rate,
    SUM(CASE WHEN naive_significant THEN test_count ELSE 0 END)::BIGINT AS naive_winners,
    SUM(CASE WHEN false_winner_flag THEN test_count ELSE 0 END)::BIGINT AS false_winners_srm,
    SUM(CASE WHEN false_winner_flag THEN test_count ELSE 0 END)::DOUBLE / NULLIF(SUM(CASE WHEN naive_significant THEN test_count ELSE 0 END), 0) AS false_winner_share,
    SUM(CASE WHEN fdr_invalidated_flag THEN test_count ELSE 0 END)::BIGINT AS fdr_invalidated_winners,
    SUM(CASE WHEN credible_winner_flag THEN test_count ELSE 0 END)::BIGINT AS credible_winners
FROM forensics.verdict_summary
WHERE source_split LIKE '${inputs.split_filter.value}'
```

```sql meta_row
SELECT * FROM forensics.pipeline_metadata
```

Filter by archive split (Exploratory, Confirmatory, Holdout, or All):

<Dropdown name=split_filter title="Dataset Split">
    <DropdownOption value="%" valueLabel="All Splits (Full Archive)"/>
    <DropdownOption value="confirmatory" valueLabel="Confirmatory (70%)"/>
    <DropdownOption value="exploratory" valueLabel="Exploratory (15%)"/>
    <DropdownOption value="holdout" valueLabel="Holdout (15%)"/>
</Dropdown>

<BigValue
    data={overview_kpis}
    value=valid_tests_audited
    title="Valid Tests Audited"
    fmt="num0"
/>
<BigValue
    data={overview_kpis}
    value=srm_fail_rate
    title="SRM Failure Rate (p < 0.001)"
    fmt="pct1"
/>
<BigValue
    data={overview_kpis}
    value=false_winners_srm
    title="False Winners Invalidated by SRM"
    fmt="num0"
/>
<BigValue
    data={overview_kpis}
    value=false_winner_share
    title="Share of Naive Winners Broken"
    fmt="pct1"
/>
<BigValue
    data={overview_kpis}
    value=credible_winners
    title="Credible Winners (PASS + FDR)"
    fmt="num0"
/>

## Temporal Forensics: SRM Failure Rate & False Winners Over Time

The archive authors disclosed in June 2024 that a web-cache misconfiguration compromised randomization between **June 25, 2013 and January 10, 2014**. Our automated Chi-Square SRM detector surfaces that exact window directly from aggregate arm impressions, peaking at **87.0% monthly SRM failures in November 2013** before dropping below **0.5%** once fixed.

```sql monthly_trend
SELECT
    test_month,
    total_tests,
    srm_fail_tests,
    srm_fail_rate,
    false_winner_tests,
    credible_winner_tests,
    avg_allocation_skew
FROM forensics.monthly_audit_summary
ORDER BY test_month
```

<LineChart
    data={monthly_trend}
    x=test_month
    y=srm_fail_rate
    yFmt="pct1"
    title="Monthly SRM Failure Rate (p < 0.001)"
    subtitle="Shaded region marks the June 2013 – January 2014 caching bug window"
>
    <ReferenceArea xMin="2013-06-25" xMax="2014-01-10" label="Cache Bug Window" color="negative"/>
</LineChart>

<BarChart
    data={monthly_trend}
    x=test_month
    y={['false_winner_tests', 'credible_winner_tests']}
    type="stacked"
    title="False-Positive Winners vs. Credible Winners by Month"
    yAxisTitle="Experiments"
/>

## Naive p-Value Funnel vs. Forensic Audit Verdict

Naive two-proportion z-tests (`p < 0.05`) crown **66.8% of all tests** as "winners." Auditing randomization integrity (SRM) and multi-arm false discovery rate (Benjamini-Hochberg FDR) removes **3,254 SRM-compromised winners** and **4,432 multi-arm FDR-inflated winners**.

```sql verdict_breakdown
SELECT
    CASE audit_verdict
        WHEN 'CREDIBLE_WINNER' THEN '1. Credible Winner (PASS + FDR)'
        WHEN 'PASS_SIG_GLOBAL_FDR_NS' THEN '2. Passes Within-Test FDR, Fails Global FDR'
        WHEN 'FDR_INVALIDATED' THEN '3. Invalidated by Multi-Arm BH FDR'
        WHEN 'SRM_WARNING_WINNER' THEN '4. SRM Warning Winner (0.001 <= p < 0.01)'
        WHEN 'FALSE_WINNER_SRM' THEN '5. False Winner (SRM FAIL)'
        WHEN 'SRM_FAIL_NON_SIG' THEN '6. SRM FAIL (Not Naive Significant)'
        ELSE '7. No Significant Lift'
    END AS verdict_label,
    SUM(test_count)::BIGINT AS experiments,
    AVG(avg_allocation_skew) AS mean_skew
FROM forensics.verdict_summary
WHERE source_split LIKE '${inputs.split_filter.value}'
GROUP BY 1
ORDER BY 1
```

<BarChart
    data={verdict_breakdown}
    x=verdict_label
    y=experiments
    swapXY=true
    title="Experiment Outcomes After Forensics Audit"
/>

## Continue Exploring

- [SRM Failures Deep-Dive](/srm-failures) — Broken randomization by month, erratum window, multi-arm count (`k`), and allocation skew distribution.
- [False Winners Spotlight](/false-winners) — Searchable table of all **3,254 naive winners** invalidated by SRM, with actual Upworthy headlines and 95% Newcombe-Wilson CIs.
- [Methodology & Failure Modes](/methodology) — Ingestion audit trail, statistical formulas, and aggregate-level detection limits.
