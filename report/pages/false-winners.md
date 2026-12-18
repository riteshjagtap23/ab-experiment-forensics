---
title: False Winners Spotlight — Naive Winners Invalidated by SRM
---

Every experiment below achieved a naive two-proportion z-test result of **`p < 0.05`**—appearing to deliver a winning headline—yet **failed Sample Ratio Mismatch (`p_SRM < 0.001`)**. Shipping any of these variants based on raw CTR lift risks deploying cache-skew or selection artifacts instead of genuine user preference.

<Dropdown name=fw_erratum title="Archive Period">
    <DropdownOption value="%" valueLabel="All Periods"/>
    <DropdownOption value="true" valueLabel="Inside Erratum Window (Jun 2013 – Jan 2014)"/>
    <DropdownOption value="false" valueLabel="Outside Erratum Window"/>
</Dropdown>

<Dropdown name=fw_arms title="Experiment Arms (k)">
    <DropdownOption value="%" valueLabel="All Arm Counts"/>
    <DropdownOption value="2" valueLabel="2 Arms"/>
    <DropdownOption value="3" valueLabel="3 Arms"/>
    <DropdownOption value="4" valueLabel="4 Arms"/>
    <DropdownOption value="5" valueLabel="5 Arms"/>
    <DropdownOption value="6" valueLabel="6 Arms"/>
</Dropdown>

<Slider
    title="Minimum Allocation Skew (%)"
    name=min_skew_pct
    min=0
    max=90
    step=5
    defaultValue=10
/>

<TextInput
    title="Search Top Headline"
    name=headline_query
    placeholder="e.g. Obama, climate, Walmart..."
    defaultValue=""
/>

```sql filtered_false_winners
SELECT
    clickability_test_id,
    test_created_at,
    source_split,
    n_arms,
    total_impressions,
    total_clicks,
    allocation_skew,
    max_arm_share,
    min_arm_share,
    p_srm,
    baseline_headline,
    baseline_impressions,
    baseline_ctr,
    top_headline,
    top_impressions,
    top_ctr,
    abs_lift,
    rel_lift,
    ci_lower_abs,
    ci_upper_abs,
    p_naive,
    p_fdr_within_test,
    achieved_power,
    in_upworthy_erratum_window
FROM forensics.false_winners
WHERE CAST(in_upworthy_erratum_window AS VARCHAR) LIKE '${inputs.fw_erratum.value}'
  AND CAST(n_arms AS VARCHAR) LIKE '${inputs.fw_arms.value}'
  AND allocation_skew >= (${inputs.min_skew_pct} / 100.0)
  AND top_headline ILIKE '%${inputs.headline_query}%'
ORDER BY allocation_skew DESC, p_naive ASC
```

```sql fw_kpis
SELECT
    COUNT(*)::BIGINT AS matching_false_winners,
    MEDIAN(allocation_skew) AS median_skew,
    MEDIAN(rel_lift) AS median_rel_lift,
    AVG(total_impressions) AS avg_impressions
FROM forensics.false_winners
WHERE CAST(in_upworthy_erratum_window AS VARCHAR) LIKE '${inputs.fw_erratum.value}'
  AND CAST(n_arms AS VARCHAR) LIKE '${inputs.fw_arms.value}'
  AND allocation_skew >= (${inputs.min_skew_pct} / 100.0)
  AND top_headline ILIKE '%${inputs.headline_query}%'
```

<BigValue data={fw_kpis} value=matching_false_winners title="Matching False Winners" fmt="num0"/>
<BigValue data={fw_kpis} value=median_skew title="Median Allocation Skew" fmt="pct1"/>
<BigValue data={fw_kpis} value=median_rel_lift title="Median Apparent Rel. Lift" fmt="pct1"/>
<BigValue data={fw_kpis} value=avg_impressions title="Mean Impressions / Test" fmt="num0"/>

<ScatterPlot
    data={filtered_false_winners}
    x=allocation_skew
    xFmt="pct0"
    y=rel_lift
    yFmt="pct0"
    title="Allocation Skew vs. Apparent Relative CTR Lift (False Winners)"
    xAxisTitle="Allocation Skew (max arm share - min arm share)"
    yAxisTitle="Apparent Relative CTR Lift"
/>

## Inspect Compromised Winning Headlines

<DataTable data={filtered_false_winners} rows=20>
    <Column id=test_created_at title="Date" fmt="yyyy-mm-dd"/>
    <Column id=n_arms title="Arms"/>
    <Column id=allocation_skew title="Alloc. Skew" fmt="pct1"/>
    <Column id=max_arm_share title="Max Share" fmt="pct1"/>
    <Column id=min_arm_share title="Min Share" fmt="pct1"/>
    <Column id=top_headline title="Apparent Winning Headline"/>
    <Column id=baseline_headline title="Lowest-CTR Baseline Headline"/>
    <Column id=baseline_ctr title="Base CTR" fmt="pct2"/>
    <Column id=top_ctr title="Top CTR" fmt="pct2"/>
    <Column id=rel_lift title="Rel. Lift" fmt="pct1"/>
    <Column id=ci_lower_abs title="95% NW CI Low" fmt="pct2"/>
    <Column id=ci_upper_abs title="95% NW CI High" fmt="pct2"/>
    <Column id=p_naive title="Naive p" fmt="num4"/>
    <Column id=p_srm title="SRM p" fmt="num4"/>
</DataTable>
