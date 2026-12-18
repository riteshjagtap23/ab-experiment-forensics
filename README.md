# A/B Experiment Forensics & Imbalance Auditor

An end-to-end experimentation auditing pipeline and static BI-as-code dashboard (**Python + DuckDB + Evidence.dev**) that evaluates whether A/B/n experiment randomization can be trusted *before* estimating headline lift or declaring statistical winners.

Applied across **32,487 headline A/B/n experiments (150,817 variant rows)** from the **Upworthy Research Archive** (`CC BY 4.0`), the pipeline independently detects the archive's **June 2013 – January 2014 randomization bug** directly from aggregate impression counts and quantifies how many naive "statistically significant" winners were artifacts of broken traffic allocation.

---

## Key Audit Findings (Full 32,487-Test Run)

| Audit Metric | Count | Rate / Share |
|---|---:|---:|
| Raw variant rows ingested (`confirmatory` + `exploratory` + `holdout`) | 150,817 | — |
| Raw experiments discovered (`clickability_test_id`) | 32,487 | 100.0% |
| Degenerate tests excluded (`<2` arms, `0` clicks, or `<100` impressions) | 16 | 0.05% |
| **Valid experiments audited** | **32,471** | **99.95%** |
| **SRM FAIL ($p_{\text{SRM}} < 0.001$)** | **5,005** | **15.41%** |
| SRM WARNING ($0.001 \le p_{\text{SRM}} < 0.01$) | 1,095 | 3.37% |
| SRM PASS ($p_{\text{SRM}} \ge 0.01$) | 26,371 | 81.21% |
| Naive two-proportion z-test winners ($p < 0.05$) | 21,676 | 66.75% of valid tests |
| **False Winners invalidated by SRM (`naive_sig AND SRM FAIL`)** | **3,254** | **15.01% of naive winners** |
| Additional winners invalidated by multi-arm BH FDR | 4,432 | 20.45% of naive winners |
| Credible winners (SRM PASS + within-test & global BH FDR) | 13,400 | 41.27% of valid tests |

### Empirical Validation Against the June 2024 Upworthy Erratum
In June 2024, the Upworthy archive curators disclosed that a third-party caching bug likely compromised randomization between **June 25, 2013 and January 10, 2014** (~7,004 tests, or ~22% of the archive). Without hardcoding any date rules into the SRM detector:
* **Inside Jun 25, 2013 – Jan 10, 2014 (`7,004` valid tests):** **4,886 failed SRM (69.76%)**, peaking at **87.01% monthly failure in November 2013**, producing **3,172 false-positive winners**.
* **Outside the erratum window (`25,467` valid tests):** **119 failed SRM (0.47%)**, dropping to `0.06%–0.40%` per month in 2014–2015, matching expected Type-I false-alarm behavior at $\alpha_{\text{SRM}} = 0.001$.

---

## Repository Architecture

```text
ab-experiment-forensics/
├── .github/workflows/ci.yml    # Automated pytest + sample pipeline verification on push/PR
├── data/
│   ├── sample_upworthy_500.csv # 500-row sample CSV (107 complete tests) committed for CI & tests
│   └── processed/              # (.gitignored) forensics.duckdb & ZSTD Parquet exports
├── src/
│   ├── ingest.py               # DuckDB CSV ingestion, schema validation, degenerate-test audit log
│   ├── srm_audit.py            # Vectorized multi-arm (1/k) Chi-Square SRM detector & allocation skew
│   ├── stats_engine.py         # Lift, 95% Newcombe-Wilson CIs, naive z-test, BH FDR, MDE & power
│   └── pipeline.py             # CLI orchestrator -> DuckDB tables + Parquet outputs
├── tests/
│   └── test_stats.py           # 11 pytest unit & integration tests (50/50 vs 60/40 SRM, BH FDR, E2E)
├── report/                     # Evidence.dev BI-as-code dashboard (SQL + Markdown + DuckDB-WASM)
│   ├── sources/forensics/      # connection.yaml + SQL models reading forensics.duckdb
│   └── pages/
│       ├── index.md            # Executive Audit Overview & monthly SRM time series
│       ├── srm-failures.md     # Erratum validation, multi-arm breakdown & skew distributions
│       ├── false-winners.md    # Searchable spotlight of all 3,254 SRM-invalidated winners
│       └── methodology.md      # Ingestion audit trail, statistical formulas & failure modes
├── requirements.txt
└── README.md
```

---

## Quickstart

### 1. Run the Python + DuckDB Forensics Pipeline
```bash
pip install -r requirements.txt

# Run on full Upworthy CSVs in data/ (falls back to data/sample_upworthy_500.csv if raw CSVs aren't downloaded)
python -m src.pipeline

# Or run explicitly against the committed 500-row test dataset:
python -m src.pipeline --input data/sample_upworthy_500.csv
```

> **Dataset Setup:** Raw archive CSVs (`upworthy-archive-exploratory-packages-03.12.2020.csv`, `upworthy-archive-confirmatory-packages-03.12.2020.csv`, `upworthy-archive-holdout-packages-03.12.2020.csv`) are publicly available under CC BY 4.0 from the Upworthy Research Archive on OSF (`https://osf.io/jd64p/`). Place them in `data/` before running the full-archive audit.

### 2. Run the Automated Test Suite
```bash
pytest -v
```

### 3. Build & Preview the Static Evidence.dev Dashboard
```bash
cd report
npm install
npm run sources   # Extracts DuckDB tables into Parquet for Evidence DuckDB-WASM
npm run build     # Compiles static site into report/build/
npm run preview   # Preview production static bundle locally
```

### 4. Zero-Cost Static Deployment
Deploy `report/build/` directly to **GitHub Pages**, **Cloudflare Pages**, or **Vercel**:
* **Build command:** `cd report && npm install && npm run sources && npm run build` (after running `python -m src.pipeline` or committing extracted sources)
* **Publish directory:** `report/build`

---

## Portfolio / Resume Summary
> **A/B Experiment Forensics & Imbalance Auditor** | *Python, DuckDB, SQL, Evidence.dev, pytest*
> * Audited **32,487 headline A/B/n experiments** (Upworthy Archive) to flag **15.4% allocation-imbalanced tests (5,005 SRM failures)** and **3,254 false-positive "winners" (15.0% of naive winners)** before lift estimation, by building an automated Chi-Square SRM, 95% Newcombe-Wilson CI, and Benjamini-Hochberg FDR pipeline in Python and DuckDB.
> * Shipped a zero-latency interactive **BI-as-code audit report** (Evidence.dev static build with DuckDB-WASM) backed by unit-tested statistical modules (`pytest` + GitHub Actions CI), surfacing an **87.0% monthly randomization failure spike** in late 2013 that raw p-value reporting missed.
