"""
clean_and_merge.py
------------------
Production-style pandas ETL pipeline for Product Returns & Refund Analysis.

Responsibilities:
1. Load raw CSVs from data/raw/.
2. Clean returns data: deduplicate exact duplicates, parse mixed/bad dates,
   standardize return_reason text, impute/flag nulls, negative amounts, and
   invalid quantities.
3. Left-join returns with order_items, orders, and products.
4. Separate & export orphan returns (no matching order or order-product line)
   while keeping full accounting: matched + orphan == total deduplicated returns.
5. Handle partial returns, repeated returns, and over-returns by capping
   cumulative returned quantity per (order_id, product_id) at ordered quantity.
6. Build Star Schema tables (DIM_PRODUCT, DIM_DATE, DIM_REASON,
   FACT_ORDER_ITEMS, FACT_RETURNS) and export to data/cleaned/ and
   powerbi/powerbi_data/.
7. Compute analytical aggregations (product, category, reason, monthly trend).
"""

from __future__ import annotations

import json
from pathlib import Path
import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw"
CLEANED_DIR = PROJECT_ROOT / "data" / "cleaned"
POWERBI_DATA_DIR = PROJECT_ROOT / "powerbi" / "powerbi_data"

REASON_CANONICAL_MAP = {
    "defective": "Defective",
    "wrong item": "Wrong Item",
    "size/fit": "Size/Fit",
    "size / fit": "Size/Fit",
    "not as described": "Not as Described",
    "changed mind": "Changed Mind",
    "late delivery": "Late Delivery",
    "damaged in transit": "Damaged in Transit",
}

REASON_METADATA = [
    ("RSN-01", "Defective", "Product Quality", 1),
    ("RSN-02", "Wrong Item", "Fulfillment Error", 1),
    ("RSN-03", "Size/Fit", "Sizing & Merchandising", 1),
    ("RSN-04", "Not as Described", "Listing Accuracy", 1),
    ("RSN-05", "Changed Mind", "Customer Preference", 0),
    ("RSN-06", "Late Delivery", "Logistics & SLA", 1),
    ("RSN-07", "Damaged in Transit", "Packaging & Carrier", 1),
    ("RSN-08", "Unknown", "Unclassified", 0),
]


def parse_mixed_dates(series: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Parse ISO and mixed date strings, returning (parsed_ts, is_non_iso, is_unparseable)."""
    raw_str = series.astype(str).str.strip()
    iso_parsed = pd.to_datetime(raw_str, format="%Y-%m-%d", errors="coerce")
    is_non_iso = iso_parsed.isna() & series.notna()

    # Fallback formats for mixed inputs
    fallback = iso_parsed.copy()
    for fmt in ("%Y/%m/%d", "%d-%m-%Y", "%b %d, %Y", "%m/%d/%Y"):
        mask = fallback.isna()
        if mask.any():
            fallback.loc[mask] = pd.to_datetime(raw_str.loc[mask], format=fmt, errors="coerce")

    is_unparseable = fallback.isna()
    return fallback, is_non_iso, is_unparseable


def standardize_reason(series: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Standardize return_reason text and flag null or non-canonical values."""
    is_null = series.isna() | (series.astype(str).str.strip() == "")
    normalized = (
        series.fillna("")
        .astype(str)
        .str.replace("_", " ", regex=False)
        .str.strip()
        .str.replace(r"\s+", " ", regex=True)
        .str.lower()
    )
    cleaned = normalized.map(REASON_CANONICAL_MAP).fillna("Unknown")
    # Flag rows where original non-null text differed from canonical label
    was_messy = (~is_null) & (series.astype(str) != cleaned)
    return cleaned, is_null, was_messy


def compute_effective_returns(merged_df: pd.DataFrame) -> pd.DataFrame:
    """
    Compute capped effective_return_qty per (order_id, product_id) without
    double counting repeated returns or exceeding ordered quantity.

    Orphan rows (no matching order_item_id) receive effective_return_qty = 0.
    """
    df = merged_df.copy()
    df["is_orphan"] = df["order_item_id"].isna().astype(int)
    df["is_invalid_qty"] = (df["return_qty"].isna() | (df["return_qty"] <= 0)).astype(int)
    df["clean_return_qty"] = np.where(df["is_invalid_qty"] == 1, 0, df["return_qty"].fillna(0)).astype(int)

    # Sort deterministically so cumulative allocation is reproducible
    df = df.sort_values(["order_id", "product_id", "parsed_return_date", "return_id"]).reset_index(drop=True)

    df["effective_return_qty"] = 0
    df["is_over_return"] = 0
    df["is_repeated_return"] = 0
    df["is_partial_return"] = 0

    matched_mask = df["is_orphan"] == 0
    if matched_mask.any():
        matched = df.loc[matched_mask].copy()
        grp_keys = ["order_id", "product_id"]
        matched["line_return_count"] = matched.groupby(grp_keys)["return_id"].transform("count")
        matched["cum_raw_qty"] = matched.groupby(grp_keys)["clean_return_qty"].cumsum()
        matched["prev_cum_qty"] = matched["cum_raw_qty"] - matched["clean_return_qty"]
        matched["ordered_qty_int"] = matched["ordered_qty"].astype(int)

        remaining_allowable = np.maximum(0, matched["ordered_qty_int"] - matched["prev_cum_qty"])
        matched["effective_return_qty"] = np.minimum(matched["clean_return_qty"], remaining_allowable).astype(int)

        # Flag over-return if cumulative requested qty exceeds ordered qty
        matched["is_over_return"] = (matched["cum_raw_qty"] > matched["ordered_qty_int"]).astype(int)
        matched["is_repeated_return"] = (matched["line_return_count"] > 1).astype(int)

        # Partial return: total effective returned for this order item is >0 and < ordered_qty
        total_eff_per_line = matched.groupby(grp_keys)["effective_return_qty"].transform("sum")
        matched["is_partial_return"] = (
            (total_eff_per_line > 0) & (total_eff_per_line < matched["ordered_qty_int"])
        ).astype(int)

        df.loc[matched_mask, "effective_return_qty"] = matched["effective_return_qty"]
        df.loc[matched_mask, "is_over_return"] = matched["is_over_return"]
        df.loc[matched_mask, "is_repeated_return"] = matched["is_repeated_return"]
        df.loc[matched_mask, "is_partial_return"] = matched["is_partial_return"]

    return df


def build_dim_date(min_date: pd.Timestamp, max_date: pd.Timestamp) -> pd.DataFrame:
    dates = pd.date_range(min_date, max_date, freq="D")
    return pd.DataFrame(
        {
            "date_key": dates.strftime("%Y%m%d").astype(int),
            "full_date": dates.strftime("%Y-%m-%d"),
            "year": dates.year,
            "quarter": dates.quarter,
            "month_num": dates.month,
            "month_name": dates.strftime("%b"),
            "year_month": dates.strftime("%Y-%m"),
            "day_of_month": dates.day,
            "day_of_week": dates.strftime("%a"),
            "is_weekend": dates.weekday.isin([5, 6]).astype(int),
        }
    )


def compute_analytics_tables(
    dim_product: pd.DataFrame,
    dim_reason: pd.DataFrame,
    fact_order_items: pd.DataFrame,
    fact_returns: pd.DataFrame,
    dim_date: pd.DataFrame,
) -> dict[str, pd.DataFrame]:
    """Compute product, category, reason, and monthly analytics matching SQL views."""
    matched_ret = fact_returns[fact_returns["is_orphan"] == 0].copy()

    # 1. Product return rate
    sold_by_prod = (
        fact_order_items.groupby("product_id", as_index=False)
        .agg(units_sold=("quantity", "sum"), gross_revenue=("line_total", "sum"), order_lines=("order_item_id", "count"))
    )
    ret_by_prod = (
        matched_ret.groupby("product_id", as_index=False)
        .agg(
            return_events=("return_id", "count"),
            units_returned=("effective_return_qty", "sum"),
            total_refund_amount=("clean_refund_amount", "sum"),
        )
    )
    prod_perf = dim_product.merge(sold_by_prod, on="product_id", how="left").merge(ret_by_prod, on="product_id", how="left")
    for col in ("units_sold", "order_lines", "return_events", "units_returned"):
        prod_perf[col] = prod_perf[col].fillna(0).astype(int)
    for col in ("gross_revenue", "total_refund_amount"):
        prod_perf[col] = prod_perf[col].fillna(0.0).round(2)
    prod_perf["return_rate_pct"] = np.where(
        prod_perf["units_sold"] > 0,
        (prod_perf["units_returned"] / prod_perf["units_sold"] * 100.0).round(2),
        0.0,
    )
    prod_perf = prod_perf.sort_values(["return_rate_pct", "total_refund_amount"], ascending=[False, False]).reset_index(
        drop=True
    )

    # 2. Category return rate
    cat_perf = (
        prod_perf.groupby("category", as_index=False)
        .agg(
            product_count=("product_id", "count"),
            units_sold=("units_sold", "sum"),
            units_returned=("units_returned", "sum"),
            gross_revenue=("gross_revenue", "sum"),
            total_refund_amount=("total_refund_amount", "sum"),
            return_events=("return_events", "sum"),
        )
    )
    cat_perf["gross_revenue"] = cat_perf["gross_revenue"].round(2)
    cat_perf["total_refund_amount"] = cat_perf["total_refund_amount"].round(2)
    cat_perf["return_rate_pct"] = (cat_perf["units_returned"] / cat_perf["units_sold"] * 100.0).round(2)
    cat_perf["refund_pct_of_revenue"] = (cat_perf["total_refund_amount"] / cat_perf["gross_revenue"] * 100.0).round(2)
    cat_perf = cat_perf.sort_values("return_rate_pct", ascending=False).reset_index(drop=True)

    # 3. Top return reasons (overall & by category)
    ret_with_meta = (
        matched_ret.merge(dim_product[["product_id", "category"]], on="product_id", how="left")
        .merge(dim_reason[["reason_id", "return_reason"]], on="reason_id", how="left")
    )
    reason_overall = (
        ret_with_meta.groupby("return_reason", as_index=False)
        .agg(
            return_events=("return_id", "count"),
            units_returned=("effective_return_qty", "sum"),
            total_refund_amount=("clean_refund_amount", "sum"),
        )
    )
    reason_overall["total_refund_amount"] = reason_overall["total_refund_amount"].round(2)
    total_events = reason_overall["return_events"].sum()
    reason_overall["share_pct"] = (reason_overall["return_events"] / total_events * 100.0).round(2)
    reason_overall = reason_overall.sort_values("return_events", ascending=False).reset_index(drop=True)

    reason_by_cat = (
        ret_with_meta.groupby(["category", "return_reason"], as_index=False)
        .agg(
            return_events=("return_id", "count"),
            units_returned=("effective_return_qty", "sum"),
            total_refund_amount=("clean_refund_amount", "sum"),
        )
    )
    reason_by_cat["total_refund_amount"] = reason_by_cat["total_refund_amount"].round(2)
    reason_by_cat["reason_rank"] = (
        reason_by_cat.groupby("category")["return_events"].rank(method="dense", ascending=False).astype(int)
    )
    reason_by_cat = reason_by_cat.sort_values(["category", "reason_rank", "return_events"], ascending=[True, True, False])

    # 4. Monthly trend (by order month for sold, return month for returns)
    sold_monthly = (
        fact_order_items.merge(dim_date[["date_key", "year_month"]], left_on="order_date_key", right_on="date_key", how="left")
        .groupby("year_month", as_index=False)
        .agg(units_sold=("quantity", "sum"), gross_revenue=("line_total", "sum"), total_orders=("order_id", "nunique"))
    )
    ret_monthly = (
        matched_ret.merge(dim_date[["date_key", "year_month"]], left_on="return_date_key", right_on="date_key", how="left")
        .groupby("year_month", as_index=False)
        .agg(
            return_events=("return_id", "count"),
            units_returned=("effective_return_qty", "sum"),
            total_refund_amount=("clean_refund_amount", "sum"),
        )
    )
    monthly = sold_monthly.merge(ret_monthly, on="year_month", how="outer").sort_values("year_month").reset_index(drop=True)
    for col in ("units_sold", "total_orders", "return_events", "units_returned"):
        monthly[col] = monthly[col].fillna(0).astype(int)
    for col in ("gross_revenue", "total_refund_amount"):
        monthly[col] = monthly[col].fillna(0.0).round(2)
    monthly["return_rate_pct"] = np.where(
        monthly["units_sold"] > 0, (monthly["units_returned"] / monthly["units_sold"] * 100.0).round(2), 0.0
    )
    monthly["prev_month_refund"] = monthly["total_refund_amount"].shift(1)
    monthly["refund_mom_change_pct"] = np.where(
        monthly["prev_month_refund"].notna() & (monthly["prev_month_refund"] > 0),
        ((monthly["total_refund_amount"] - monthly["prev_month_refund"]) / monthly["prev_month_refund"] * 100.0).round(2),
        np.nan,
    )

    return {
        "vw_product_return_rate": prod_perf,
        "vw_category_returns": cat_perf,
        "vw_return_reasons_overall": reason_overall,
        "vw_return_reasons": reason_by_cat,
        "vw_monthly_returns": monthly,
    }


def clean_and_merge_pipeline(raw_dir: Path = RAW_DIR, cleaned_dir: Path = CLEANED_DIR, powerbi_dir: Path = POWERBI_DATA_DIR) -> dict:
    cleaned_dir.mkdir(parents=True, exist_ok=True)
    powerbi_dir.mkdir(parents=True, exist_ok=True)

    products_df = pd.read_csv(raw_dir / "products.csv")
    orders_df = pd.read_csv(raw_dir / "orders.csv")
    order_items_df = pd.read_csv(raw_dir / "order_items.csv")
    returns_raw = pd.read_csv(raw_dir / "returns.csv")

    raw_row_count = len(returns_raw)
    nulls_before = returns_raw.isna().sum().to_dict()

    # 1. Deduplicate exact duplicate return rows
    returns_dedup = returns_raw.drop_duplicates().copy()
    # Guard against duplicate return_id with slightly different formatting
    returns_dedup = returns_dedup.drop_duplicates(subset=["return_id"], keep="first").reset_index(drop=True)
    duplicates_removed = raw_row_count - len(returns_dedup)

    # 2. Parse & normalize dates
    parsed_ret_dt, is_non_iso_date, is_unparseable_date = parse_mixed_dates(returns_dedup["return_date"])
    returns_dedup["parsed_return_date"] = parsed_ret_dt
    returns_dedup["is_non_iso_date"] = is_non_iso_date.astype(int)
    returns_dedup["is_unparseable_date"] = is_unparseable_date.astype(int)

    # 3. Standardize return_reason
    clean_reason, is_null_reason, was_messy_reason = standardize_reason(returns_dedup["return_reason"])
    returns_dedup["clean_return_reason"] = clean_reason
    returns_dedup["is_null_reason"] = is_null_reason.astype(int)
    returns_dedup["was_messy_reason"] = was_messy_reason.astype(int)

    # 4. Left-join returns with order_items, orders, and products
    orders_df["order_date_ts"] = pd.to_datetime(orders_df["order_date"])
    oi_enriched = order_items_df.merge(
        orders_df[["order_id", "customer_id", "order_date", "order_date_ts", "channel", "region", "payment_method"]],
        on="order_id",
        how="left",
    ).rename(columns={"quantity": "ordered_qty", "unit_price": "sold_unit_price"})

    merged = returns_dedup.merge(
        oi_enriched[["order_item_id", "order_id", "product_id", "ordered_qty", "sold_unit_price", "discount_pct", "order_date_ts"]],
        on=["order_id", "product_id"],
        how="left",
    ).merge(
        products_df[["product_id", "product_name", "category", "unit_price"]],
        on="product_id",
        how="left",
    )

    # Identify orphan type explicitly
    existing_order_ids = set(orders_df["order_id"])
    merged["orphan_type"] = np.where(
        merged["order_item_id"].notna(),
        "MATCHED",
        np.where(merged["order_id"].isin(existing_order_ids), "ORDER_PRODUCT_MISMATCH", "MISSING_ORDER"),
    )

    # Impute unparseable return dates (order_date + 7d for matched; median date for orphans)
    median_valid_date = merged["parsed_return_date"].dropna().median()
    unparse_mask = merged["parsed_return_date"].isna()
    if unparse_mask.any():
        imputed_dates = np.where(
            merged.loc[unparse_mask, "order_date_ts"].notna(),
            merged.loc[unparse_mask, "order_date_ts"] + pd.Timedelta(days=7),
            median_valid_date,
        )
        merged.loc[unparse_mask, "parsed_return_date"] = pd.to_datetime(imputed_dates)

    # 5. Handle partial, repeated, over-returns, and invalid quantities
    merged = compute_effective_returns(merged)

    # 6. Clean refund_amount (negative -> abs(), null -> imputed from unit price)
    merged["raw_refund_amount"] = merged["refund_amount"]
    merged["is_negative_refund"] = (merged["raw_refund_amount"] < 0).astype(int)
    merged["is_null_refund"] = merged["raw_refund_amount"].isna().astype(int)

    net_unit_price = np.where(
        merged["sold_unit_price"].notna(),
        merged["sold_unit_price"] * (1.0 - merged["discount_pct"].fillna(0.0)),
        merged["unit_price"].fillna(0.0),
    )
    qty_for_refund = np.where(merged["is_orphan"] == 0, merged["effective_return_qty"], merged["clean_return_qty"])
    imputed_refund = np.round(qty_for_refund * net_unit_price, 2)

    cleaned_refund = merged["raw_refund_amount"].copy()
    cleaned_refund = np.where(cleaned_refund < 0, np.abs(cleaned_refund), cleaned_refund)
    cleaned_refund = np.where(pd.isna(cleaned_refund), imputed_refund, cleaned_refund)
    merged["clean_refund_amount"] = np.round(cleaned_refund, 2)
    merged["refund_status"] = merged["refund_status"].fillna("Pending").astype(str).str.strip().str.title()

    # Build concise dq_flag string per row
    def make_dq_flag(r) -> str:
        flags = []
        if r["is_orphan"]:
            flags.append(f"ORPHAN:{r['orphan_type']}")
        if r["is_over_return"]:
            flags.append("OVER_RETURN_CAPPED")
        if r["is_invalid_qty"]:
            flags.append("INVALID_QTY_ZEROED")
        if r["is_negative_refund"]:
            flags.append("NEG_REFUND_ABS")
        if r["is_null_refund"]:
            flags.append("NULL_REFUND_IMPUTED")
        if r["is_unparseable_date"]:
            flags.append("BAD_DATE_IMPUTED")
        elif r["is_non_iso_date"]:
            flags.append("MIXED_DATE_PARSED")
        if r["is_null_reason"]:
            flags.append("NULL_REASON")
        elif r["was_messy_reason"]:
            flags.append("REASON_STANDARDIZED")
        return "|".join(flags) if flags else "CLEAN"

    merged["dq_flag"] = merged.apply(make_dq_flag, axis=1)

    # 7. Build Star Schema Tables
    dim_product = products_df.copy()
    dim_reason = pd.DataFrame(REASON_METADATA, columns=["reason_id", "return_reason", "reason_category", "is_controllable"])
    reason_id_map = dict(zip(dim_reason["return_reason"], dim_reason["reason_id"]))

    min_dt = min(orders_df["order_date_ts"].min(), merged["parsed_return_date"].min())
    max_dt = max(orders_df["order_date_ts"].max(), merged["parsed_return_date"].max())
    dim_date = build_dim_date(min_dt, max_dt)

    fact_order_items = (
        order_items_df.merge(
            orders_df[["order_id", "customer_id", "order_date", "channel", "region", "payment_method"]],
            on="order_id",
            how="left",
        )
        .assign(order_date_key=lambda d: pd.to_datetime(d["order_date"]).dt.strftime("%Y%m%d").astype(int))
        [
            [
                "order_item_id",
                "order_id",
                "customer_id",
                "product_id",
                "order_date_key",
                "channel",
                "region",
                "payment_method",
                "quantity",
                "unit_price",
                "discount_pct",
                "line_total",
            ]
        ]
    )

    merged["return_date_str"] = merged["parsed_return_date"].dt.strftime("%Y-%m-%d")
    merged["return_date_key"] = merged["parsed_return_date"].dt.strftime("%Y%m%d").astype(int)
    merged["reason_id"] = merged["clean_return_reason"].map(reason_id_map)

    fact_returns = merged[
        [
            "return_id",
            "order_id",
            "order_item_id",
            "product_id",
            "return_date_key",
            "reason_id",
            "return_qty",
            "clean_return_qty",
            "effective_return_qty",
            "raw_refund_amount",
            "clean_refund_amount",
            "refund_status",
            "is_orphan",
            "orphan_type",
            "is_partial_return",
            "is_repeated_return",
            "is_over_return",
            "dq_flag",
        ]
    ].rename(columns={"return_qty": "raw_return_qty"})

    orphan_returns = merged[merged["is_orphan"] == 1][
        [
            "return_id",
            "order_id",
            "product_id",
            "product_name",
            "category",
            "return_date_str",
            "return_qty",
            "clean_return_reason",
            "raw_refund_amount",
            "clean_refund_amount",
            "refund_status",
            "orphan_type",
            "dq_flag",
        ]
    ].rename(columns={"return_date_str": "return_date", "clean_return_reason": "return_reason"})

    returns_enriched = merged[
        [
            "return_id",
            "order_id",
            "order_item_id",
            "product_id",
            "product_name",
            "category",
            "return_date_str",
            "return_date_key",
            "clean_return_reason",
            "ordered_qty",
            "return_qty",
            "clean_return_qty",
            "effective_return_qty",
            "raw_refund_amount",
            "clean_refund_amount",
            "refund_status",
            "is_orphan",
            "orphan_type",
            "is_partial_return",
            "is_repeated_return",
            "is_over_return",
            "dq_flag",
        ]
    ].rename(columns={"return_date_str": "return_date", "clean_return_reason": "return_reason"})

    # 8. Export Star Schema + Enriched CSVs
    exports = {
        "dim_product.csv": dim_product,
        "dim_date.csv": dim_date,
        "dim_reason.csv": dim_reason,
        "fact_order_items.csv": fact_order_items,
        "fact_returns.csv": fact_returns,
        "orphan_returns.csv": orphan_returns,
        "returns_enriched.csv": returns_enriched,
    }
    for fname, frame in exports.items():
        frame.to_csv(cleaned_dir / fname, index=False)

    # Compute analytical views & export to Power BI folder
    analytics = compute_analytics_tables(dim_product, dim_reason, fact_order_items, fact_returns, dim_date)
    for fname in ("dim_product.csv", "dim_date.csv", "dim_reason.csv", "fact_order_items.csv", "fact_returns.csv", "orphan_returns.csv"):
        exports[fname].to_csv(powerbi_dir / fname, index=False)
    for view_name, frame in analytics.items():
        frame.to_csv(powerbi_dir / f"{view_name}.csv", index=False)

    matched_count = int((fact_returns["is_orphan"] == 0).sum())
    orphan_count = int((fact_returns["is_orphan"] == 1).sum())
    total_dedup = len(fact_returns)
    assert matched_count + orphan_count == total_dedup, "Accounting invariant failed!"

    dq_metrics = {
        "raw_returns_rows": raw_row_count,
        "exact_duplicates_removed": duplicates_removed,
        "dedup_returns_rows": total_dedup,
        "matched_returns_rows": matched_count,
        "orphan_returns_rows": orphan_count,
        "orphan_missing_order": int((merged["orphan_type"] == "MISSING_ORDER").sum()),
        "orphan_order_product_mismatch": int((merged["orphan_type"] == "ORDER_PRODUCT_MISMATCH").sum()),
        "non_iso_dates_parsed": int(merged["is_non_iso_date"].sum() - merged["is_unparseable_date"].sum()),
        "unparseable_dates_imputed": int(merged["is_unparseable_date"].sum()),
        "messy_reasons_standardized": int(merged["was_messy_reason"].sum()),
        "null_reasons_imputed": int(merged["is_null_reason"].sum()),
        "null_refunds_imputed": int(merged["is_null_refund"].sum()),
        "negative_refunds_fixed": int(merged["is_negative_refund"].sum()),
        "invalid_qty_zeroed": int(merged["is_invalid_qty"].sum()),
        "partial_return_rows": int(merged["is_partial_return"].sum()),
        "repeated_return_rows": int(merged["is_repeated_return"].sum()),
        "over_return_rows_capped": int(merged["is_over_return"].sum()),
        "nulls_before": nulls_before,
        "total_units_sold": int(fact_order_items["quantity"].sum()),
        "total_units_returned_effective": int(fact_returns.loc[fact_returns["is_orphan"] == 0, "effective_return_qty"].sum()),
        "overall_return_rate_pct": round(
            fact_returns.loc[fact_returns["is_orphan"] == 0, "effective_return_qty"].sum()
            / fact_order_items["quantity"].sum()
            * 100.0,
            2,
        ),
        "total_clean_refund_matched": round(
            float(fact_returns.loc[fact_returns["is_orphan"] == 0, "clean_refund_amount"].sum()), 2
        ),
        "total_clean_refund_orphan": round(
            float(fact_returns.loc[fact_returns["is_orphan"] == 1, "clean_refund_amount"].sum()), 2
        ),
    }

    with open(cleaned_dir / "data_quality_summary.json", "w", encoding="utf-8") as f:
        json.dump(dq_metrics, f, indent=2)

    return {"metrics": dq_metrics, "exports": exports, "analytics": analytics}


if __name__ == "__main__":
    result = clean_and_merge_pipeline()
    print("Cleaning & merge pipeline completed:")
    for k, v in result["metrics"].items():
        if k != "nulls_before":
            print(f"  {k}: {v}")
