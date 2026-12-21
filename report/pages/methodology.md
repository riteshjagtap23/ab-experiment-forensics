---
title: Methodology & Statistical Failure Modes
---

This audit pipeline replaces naive p-value reporting with a four-stage statistical forensics architecture implemented in **Python** and **DuckDB**.

## Stage 1: Ingestion Hygiene & Audit Trail

Raw experiment packages from the Upworthy Research Archive (`exploratory`, `confirmatory`, and `holdout` splits totaling **150,817 variant rows** across **32,487 experiments**) are validated in DuckDB prior to any inference. Degenerate tests (`n_arms < 2`, `total_clicks = 0`, or `total_impressions < 100`) are explicitly excluded and logged.

```sql ingestion_log
SELECT metric_name, metric_value, description
FROM forensics.ingestion_audit
ORDER BY metric_order
```

<DataTable data={ingestion_log} rows=12>
    <Column id=metric_name title="Audit Metric"/>
    <Column id=metric_value title="Count" fmt="num0"/>
    <Column id=description title="Rule / Description"/>
</DataTable>

### Excluded Degenerate Experiments (Full Archive: 16 Dropped Tests)

```sql dropped_log
SELECT
    clickability_test_id,
    n_arms,
    total_impressions,
    total_clicks,
    drop_reason,
    source_split,
    test_created_at
FROM forensics.dropped_tests
ORDER BY drop_reason, test_created_at
```

<DataTable data={dropped_log} rows=20>
    <Column id=clickability_test_id title="Test ID"/>
    <Column id=drop_reason title="Exclusion Reason"/>
    <Column id=n_arms title="Arms"/>
    <Column id=total_impressions title="Impressions" fmt="num0"/>
    <Column id=total_clicks title="Clicks" fmt="num0"/>
    <Column id=source_split title="Split"/>
</DataTable>

## Stage 2: Sample Ratio Mismatch (SRM) Detector

For each experiment with `k >= 2` headline variants and total impressions `N = sum(O_i)`, expected traffic per arm under equal randomization is `E_i = N / k`. We compute the Chi-Square Goodness-of-Fit statistic across all `k` arms:

> **Chi-Square Statistic:** `chi2 = sum_{i=1..k} (O_i - E_i)^2 / E_i`, with `df = k - 1` degrees of freedom.

* **PASS:** `p_SRM >= 0.01`
* **WARNING:** `0.001 <= p_SRM < 0.01`
* **FAIL:** `p_SRM < 0.001` (strict industry threshold following Microsoft/Booking.com practice to limit false alarms across tens of thousands of experiments)
* **Allocation Skew:** `max(O_i / N) - min(O_i / N)` to distinguish tiny statistically significant imbalances from severe caching/routing failures.

## Stage 3: Effect Sizes, Uncertainty, & Multiple Testing

Because Upworthy tests do not carry an explicit "control" tag, each experiment sets its **lowest-CTR arm** as baseline and compares the remaining `k - 1` arms against it:

1. **Naive Baseline:** Unadjusted two-sided pooled two-proportion z-test (`p < 0.05`).
2. **95% Newcombe-Wilson Confidence Intervals:** Method 10 hybrid Wilson score bounds for `p_treat - p_ctrl`, avoiding Wald boundary overshoot on low 1%–3% click-through rates and zero-click baselines.
3. **Benjamini-Hochberg (FDR) Correction:** Computed both **within each experiment** (across `k - 1` headline arms) and **globally across tests** to prevent multi-arm multiple-comparisons inflation.
4. **MDE & Achieved Power:** Normal-approximation minimum detectable effect (at `alpha = 0.05`, `target_power = 0.80`) and achieved post-hoc power per arm comparison.
5. **False Winner Flag:** `naive_significant = True` AND `srm_status = 'FAIL'`.

## Known Limitations & Failure Modes

<Alert status="warning">
  **Aggregate-Level Observability:** The public Upworthy Research Archive reports aggregate `impressions` and `clicks` per package rather than user-level cookies or assignment timestamps.
</Alert>

1. **Equal-Weight Assumption:** This audit assumes intended uniform `1/k` traffic splits. If Upworthy intentionally ran unequal traffic weights (e.g., adaptive bandit reallocation or manual ramping) on a subset of tests, uniform Chi-Square tests would flag intentional imbalance as SRM. However, the sharp drop from **69.8% SRM failure** inside the June 2013 – January 2014 cache-bug window to **0.47% outside it** confirms uniform `1/k` randomization was the norm.
2. **Silent Within-Period SRM Canceling Out:** Without user-level IDs, a caching bug that alternates serving Arm A for an hour and Arm B for an hour could accidentally produce balanced total impressions while violating i.i.d. user randomization (time-of-day confounding). Aggregate SRM detects *net* allocation skew, so passing SRM is necessary—not sufficient—for causal validity.
3. **Extreme-Selection Conditioning:** Using the lowest-CTR arm as baseline when no control label exists measures the spread between the worst and best observed variants; conditional on picking the empirical minimum and maximum among `k` noisy estimates, raw unadjusted lifts exhibit winner's curse upward bias, reinforcing why BH FDR correction and MDE/power checks are essential.
