"""
webapp/app.py
-------------
Interactive Web Dashboard for Product Returns & Refund Analysis.
Powered by FastAPI + Uvicorn reading from the cleaned Star Schema (data/cleaned/).

Run locally:
    C:\\Users\\akash\\AppData\\Local\\Python\\bin\\python.exe webapp\\app.py
Then open:
    http://127.0.0.1:8000
"""

from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import uvicorn
from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse, JSONResponse

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CLEANED_DIR = PROJECT_ROOT / "data" / "cleaned"
PYTHON_DIR = PROJECT_ROOT / "python"
TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "index.html"

if str(PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(PYTHON_DIR))

from clean_and_merge import clean_and_merge_pipeline  # noqa: E402
from data_quality_checks import run_quality_checks  # noqa: E402

app = FastAPI(
    title="Product Returns & Refund Analysis",
    description="Interactive Star Schema Analytics & Data Quality Dashboard",
    version="1.0.0",
)


@lru_cache(maxsize=1)
def load_warehouse() -> dict:
    dim_product = pd.read_csv(CLEANED_DIR / "dim_product.csv")
    dim_date = pd.read_csv(CLEANED_DIR / "dim_date.csv")
    dim_reason = pd.read_csv(CLEANED_DIR / "dim_reason.csv")
    fact_oi = pd.read_csv(CLEANED_DIR / "fact_order_items.csv")
    fact_ret = pd.read_csv(CLEANED_DIR / "fact_returns.csv")
    orphans = pd.read_csv(CLEANED_DIR / "orphan_returns.csv")
    with open(CLEANED_DIR / "data_quality_summary.json", encoding="utf-8") as f:
        dq_summary = json.load(f)

    # Enrich fact tables with dimension attributes once for fast slicing
    oi_full = (
        fact_oi.merge(dim_product[["product_id", "product_name", "category", "sub_category", "brand"]], on="product_id", how="left")
        .merge(dim_date[["date_key", "full_date", "year_month"]], left_on="order_date_key", right_on="date_key", how="left")
    )

    ret_full = (
        fact_ret.merge(dim_product[["product_id", "product_name", "category", "sub_category", "brand"]], on="product_id", how="left")
        .merge(dim_reason[["reason_id", "return_reason", "reason_category", "is_controllable"]], on="reason_id", how="left")
        .merge(dim_date[["date_key", "full_date", "year_month"]], left_on="return_date_key", right_on="date_key", how="left")
        .merge(fact_oi[["order_item_id", "channel", "region"]], on="order_item_id", how="left")
    )
    ret_full["channel"] = ret_full["channel"].fillna("Unknown")
    ret_full["region"] = ret_full["region"].fillna("Unknown")

    return {
        "dim_product": dim_product,
        "dim_date": dim_date,
        "dim_reason": dim_reason,
        "oi_full": oi_full,
        "ret_full": ret_full,
        "orphans": orphans,
        "dq_summary": dq_summary,
    }


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(TEMPLATE_PATH.read_text(encoding="utf-8"))


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "project": "returns-refund-analysis"}


@app.get("/api/filters")
def get_filters() -> dict:
    wh = load_warehouse()
    oi = wh["oi_full"]
    ret = wh["ret_full"]
    months = sorted(set(oi["year_month"].dropna()).union(set(ret["year_month"].dropna())))
    return {
        "categories": sorted(wh["dim_product"]["category"].unique().tolist()),
        "reasons": sorted(wh["dim_reason"]["return_reason"].unique().tolist()),
        "channels": sorted(oi["channel"].unique().tolist()),
        "months": months,
    }


@app.get("/api/dashboard")
def get_dashboard(
    category: str = Query("All"),
    reason: str = Query("All"),
    channel: str = Query("All"),
    start_month: Optional[str] = Query(None),
    end_month: Optional[str] = Query(None),
) -> JSONResponse:
    wh = load_warehouse()
    oi = wh["oi_full"].copy()
    ret_all = wh["ret_full"].copy()

    # Apply common filters to sold lines
    if category != "All":
        oi = oi[oi["category"] == category]
        ret_all = ret_all[ret_all["category"] == category]
    if channel != "All":
        oi = oi[oi["channel"] == channel]
        ret_all = ret_all[(ret_all["channel"] == channel) | (ret_all["is_orphan"] == 1)]
    if start_month:
        oi = oi[oi["year_month"] >= start_month]
        ret_all = ret_all[ret_all["year_month"] >= start_month]
    if end_month:
        oi = oi[oi["year_month"] <= end_month]
        ret_all = ret_all[ret_all["year_month"] <= end_month]

    matched_ret = ret_all[ret_all["is_orphan"] == 0].copy()
    if reason != "All":
        matched_ret = matched_ret[matched_ret["return_reason"] == reason]

    orphan_ret = ret_all[ret_all["is_orphan"] == 1].copy()
    if reason != "All":
        orphan_ret = orphan_ret[orphan_ret["return_reason"] == reason]

    total_orders = int(oi["order_id"].nunique())
    units_sold = int(oi["quantity"].sum())
    gross_revenue = round(float(oi["line_total"].sum()), 2)
    units_returned = int(matched_ret["effective_return_qty"].sum())
    return_events = int(len(matched_ret))
    total_refund = round(float(matched_ret["clean_refund_amount"].sum()), 2)
    return_rate_pct = round((units_returned / units_sold * 100.0), 2) if units_sold > 0 else 0.0
    avg_refund = round((total_refund / return_events), 2) if return_events > 0 else 0.0
    refund_pct_rev = round((total_refund / gross_revenue * 100.0), 2) if gross_revenue > 0 else 0.0

    # Reasons breakdown
    reason_agg = (
        matched_ret.groupby(["return_reason", "reason_category", "is_controllable"], as_index=False)
        .agg(
            return_events=("return_id", "count"),
            units_returned=("effective_return_qty", "sum"),
            total_refund=("clean_refund_amount", "sum"),
        )
        .sort_values("return_events", ascending=False)
    )
    reason_agg["total_refund"] = reason_agg["total_refund"].round(2)
    tot_ev = int(reason_agg["return_events"].sum())
    reason_agg["share_pct"] = (reason_agg["return_events"] / tot_ev * 100.0).round(2) if tot_ev > 0 else 0.0
    top_reason = str(reason_agg.iloc[0]["return_reason"]) if len(reason_agg) > 0 else "N/A"

    # Product aggregation
    sold_prod = oi.groupby(["product_id", "product_name", "category", "sub_category", "brand"], as_index=False).agg(
        units_sold=("quantity", "sum"),
        gross_revenue=("line_total", "sum"),
    )
    ret_prod = matched_ret.groupby("product_id", as_index=False).agg(
        units_returned=("effective_return_qty", "sum"),
        total_refund=("clean_refund_amount", "sum"),
        return_events=("return_id", "count"),
    )
    prod_df = sold_prod.merge(ret_prod, on="product_id", how="left").fillna(
        {"units_returned": 0, "total_refund": 0.0, "return_events": 0}
    )
    prod_df["units_returned"] = prod_df["units_returned"].astype(int)
    prod_df["return_events"] = prod_df["return_events"].astype(int)
    prod_df["gross_revenue"] = prod_df["gross_revenue"].round(2)
    prod_df["total_refund"] = prod_df["total_refund"].round(2)
    prod_df["return_rate_pct"] = np.where(
        prod_df["units_sold"] > 0, (prod_df["units_returned"] / prod_df["units_sold"] * 100.0).round(2), 0.0
    )

    # Category aggregation
    cat_df = (
        prod_df.groupby("category", as_index=False)
        .agg(
            product_count=("product_id", "count"),
            units_sold=("units_sold", "sum"),
            units_returned=("units_returned", "sum"),
            gross_revenue=("gross_revenue", "sum"),
            total_refund=("total_refund", "sum"),
            return_events=("return_events", "sum"),
        )
        .sort_values("units_returned", ascending=False)
    )
    cat_df["gross_revenue"] = cat_df["gross_revenue"].round(2)
    cat_df["total_refund"] = cat_df["total_refund"].round(2)
    cat_df["return_rate_pct"] = np.where(
        cat_df["units_sold"] > 0, (cat_df["units_returned"] / cat_df["units_sold"] * 100.0).round(2), 0.0
    )
    cat_df["refund_pct_rev"] = np.where(
        cat_df["gross_revenue"] > 0, (cat_df["total_refund"] / cat_df["gross_revenue"] * 100.0).round(2), 0.0
    )
    cat_df = cat_df.sort_values("return_rate_pct", ascending=False)

    # Monthly trend
    sold_m = oi.groupby("year_month", as_index=False).agg(units_sold=("quantity", "sum"), gross_revenue=("line_total", "sum"))
    ret_m = matched_ret.groupby("year_month", as_index=False).agg(
        units_returned=("effective_return_qty", "sum"),
        total_refund=("clean_refund_amount", "sum"),
        return_events=("return_id", "count"),
    )
    monthly = sold_m.merge(ret_m, on="year_month", how="outer").fillna(0).sort_values("year_month").reset_index(drop=True)
    monthly["units_sold"] = monthly["units_sold"].astype(int)
    monthly["units_returned"] = monthly["units_returned"].astype(int)
    monthly["return_events"] = monthly["return_events"].astype(int)
    monthly["total_refund"] = monthly["total_refund"].round(2)
    monthly["return_rate_pct"] = np.where(
        monthly["units_sold"] > 0, (monthly["units_returned"] / monthly["units_sold"] * 100.0).round(2), 0.0
    )
    prev_refund = monthly["total_refund"].shift(1)
    monthly["refund_mom_pct"] = np.where(
        prev_refund > 0, ((monthly["total_refund"] - prev_refund) / prev_refund * 100.0).round(2), None
    )

    # Channel breakdown
    ch_sold = oi.groupby("channel", as_index=False).agg(units_sold=("quantity", "sum"), gross_revenue=("line_total", "sum"))
    ch_ret = matched_ret.groupby("channel", as_index=False).agg(
        units_returned=("effective_return_qty", "sum"), total_refund=("clean_refund_amount", "sum")
    )
    ch_df = ch_sold.merge(ch_ret, on="channel", how="left").fillna(0)
    ch_df["units_returned"] = ch_df["units_returned"].astype(int)
    ch_df["total_refund"] = ch_df["total_refund"].round(2)
    ch_df["return_rate_pct"] = np.where(
        ch_df["units_sold"] > 0, (ch_df["units_returned"] / ch_df["units_sold"] * 100.0).round(2), 0.0
    )
    ch_df = ch_df.sort_values("return_rate_pct", ascending=False)

    top10_products = prod_df.sort_values(["return_rate_pct", "total_refund"], ascending=[False, False]).head(10)
    top5_refund_products = prod_df.sort_values("total_refund", ascending=False).head(5)

    return JSONResponse(
        {
            "kpis": {
                "total_orders": total_orders,
                "units_sold": units_sold,
                "units_returned": units_returned,
                "return_events": return_events,
                "return_rate_pct": return_rate_pct,
                "gross_revenue": gross_revenue,
                "total_refund": total_refund,
                "avg_refund": avg_refund,
                "refund_pct_rev": refund_pct_rev,
                "top_reason": top_reason,
                "orphan_count": int(len(orphan_ret)),
                "orphan_refund_exposure": round(float(orphan_ret["clean_refund_amount"].sum()), 2),
            },
            "categories": cat_df.to_dict(orient="records"),
            "top_products_rate": top10_products.to_dict(orient="records"),
            "top_products_refund": top5_refund_products.to_dict(orient="records"),
            "all_products": prod_df.sort_values("return_rate_pct", ascending=False).to_dict(orient="records"),
            "reasons": reason_agg.to_dict(orient="records"),
            "monthly": monthly.where(pd.notna(monthly), None).to_dict(orient="records"),
            "channels": ch_df.to_dict(orient="records"),
        }
    )


@app.get("/api/dq")
def get_dq_audit() -> JSONResponse:
    wh = load_warehouse()
    dq_res = run_quality_checks(report_path=None)
    orphans = wh["orphans"].fillna("").to_dict(orient="records")
    return JSONResponse(
        {
            "summary": wh["dq_summary"],
            "checks": dq_res["checks"],
            "all_passed": dq_res["all_passed"],
            "orphans": orphans,
        }
    )


@app.post("/api/pipeline/refresh")
def refresh_pipeline() -> JSONResponse:
    res = clean_and_merge_pipeline()
    dq_res = run_quality_checks(report_path=PROJECT_ROOT / "docs" / "03_data_quality_report.md")
    load_warehouse.cache_clear()
    return JSONResponse(
        {
            "status": "refreshed",
            "all_checks_passed": dq_res["all_passed"],
            "metrics": res["metrics"],
        }
    )


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
