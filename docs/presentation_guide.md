# Teacher & Viva Presentation Guide — Product Returns & Refund Analysis

**Live Repo:** https://github.com/akash0451/returns-refund-analysis  
**GitHub Pages Site (after enabling Pages):** https://akash0451.github.io/returns-refund-analysis/  
**Local FastAPI Dashboard:** http://127.0.0.1:8000 (via `run_dashboard.bat`)

---

## 1. Pre-Demo Setup (Open 3 Tabs)
1. **Interactive Dashboard:** Open https://akash0451.github.io/returns-refund-analysis/ (or local `http://127.0.0.1:8000` via `run_dashboard.bat`).
2. **GitHub Repository:** Open https://github.com/akash0451/returns-refund-analysis to show folder structure, [README.md](../README.md), and [er_diagram.png](er_diagram.png).
3. **VS Code / Notebook:** Keep [notebook_returns_analysis.ipynb](../python/notebook_returns_analysis.ipynb), [01_ddl.sql](../sql/01_ddl.sql), and [05_manual_verification.md](05_manual_verification.md) open.

---

## 2. 5-Minute Presentation Flow

### Part 1: Business Problem & Scope (30 sec)
- Show `README.md` / `01_problem_statement_kpis.md`.
- **Key talking point:** Across **5,000 orders** and **19,094 units sold** (**₹16.70 Crore** gross revenue), returns cause **₹1.78 Crore** in refunds (**10.68%** of revenue) with a **9.09%** unit return rate.

### Part 2: Data Engineering & Dirty-Data Edge Cases (1 min)
- Open the **Data Quality & Orphan Audit** tab in the dashboard (or `03_data_quality_report.md`).
- **Key talking points:**
  - Removed **18 exact duplicates** (`1,381` raw → `1,363` deduplicated returns).
  - Quarantined **34 orphan returns** (**₹3,50,468.60** exposure: missing order or order-product mismatch).
  - Handled **partial returns** (`363` rows) and **repeated returns** (`94` rows), capping **16 over-return rows** at ordered quantity so return rates never exceed 100%.
  - Fixed negative refunds (`abs()`), imputed null refunds, normalized messy reason strings, and parsed mixed dates. All **8/8 DQ checks** and **7/7 automated tests** pass.

### Part 3: Star Schema & Oracle SQL Verification (1 min)
- Show `docs/er_diagram.png` and `sql/03_queries_return_rate.sql`.
- **Key talking points:**
  - 5-table Conformed Star Schema (`DIM_PRODUCT`, `DIM_DATE`, `DIM_REASON`, `FACT_ORDER_ITEMS`, `FACT_RETURNS`).
  - `FACT_RETURNS.order_item_id` is **nullable** so orphan returns stay auditable via `LEFT JOIN ... WHERE oi.order_item_id IS NULL`.
  - Window functions (`RANK`, `ROW_NUMBER`, `LAG`) and CTE capping (`LEAST(SUM(...), quantity)`) achieve **100% numeric parity** between Python, SQL, and manual hand verification (`docs/05_manual_verification.md`).

### Part 4: Live Interactive Dashboard Demo (1.5 min)
1. Show headline KPIs (`9.09%` Return Rate, `₹1,78,33,780.26` Refunds, `Size/Fit` Top Reason, `34` Orphans).
2. Click **`Apparel & Footwear`** bar → show highest return rate (**17.18%**), led by *Running Mesh Sneakers* (**27.42%**) due to `Size/Fit`.
3. Reset Filters → click **`Electronics`** → show contrast: lower rate (**11.33%**), but **48.4% of all refund value (₹86.27 Lakh)** driven by `Defective` high-ticket SKUs.
4. Open **Product Risk Explorer** tab and search `"Sneakers"` or `"Webcam"`.

### Part 5: Actionable Recommendations (30 sec)
1. **Apparel & Footwear:** Add fit-feedback badges & cm sizing charts on top footwear SKUs.
2. **Electronics:** Audit suppliers on top-5 refund SKUs (which drive **38%** of total refunds) and add setup QR inserts.
3. **RMA Controls:** Validate `(order_id, product_id)` and remaining returnable qty before issuing refund authorizations.

---

## 3. Expected Teacher / Viva Q&A

| Question | Concise Answer |
|---|---|
| Why Star Schema instead of one flat table? | Avoids duplication, separates order-line vs. return-event grains, and shares conformed `DIM_PRODUCT` & `DIM_DATE` across SQL and Power BI. |
| How did you prevent double-counting repeated returns? | Grouped by `(order_id, product_id)` and capped cumulative `effective_return_qty` at `ordered_qty` (`PROD-003` capped `105` → `102`). |
| Why keep orphan returns instead of deleting them? | Deleting hides ₹3.50 Lakh of potential fraud/sync gaps; flagging `is_orphan = 1` keeps KPIs clean while preserving an audit trail. |
| How did you verify accuracy? | 7 automated unit tests (`test_returns.py`), SQLite Star Schema parity (`Python == SQL`), and manual arithmetic check on 5 SKUs (`05_manual_verification.md`). |
