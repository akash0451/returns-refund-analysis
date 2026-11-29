"""
generate_data.py
================
Generates a realistic synthetic retail dataset for the
"Product Returns & Refund Analysis" portfolio project.

Seed = 42 for reproducibility.
Output: data/raw/orders.csv, order_items.csv, products.csv, returns.csv

Edge cases deliberately injected (documented in docs/03_data_quality_report.md):
  a) Orphan returns  — return rows with no matching order_id
  b) Partial returns — return_qty < ordered qty
  c) Repeated returns — multiple return rows for the same order/product
  d) Nulls, duplicate rows, bad date formats, negative amounts
"""

import numpy as np
import pandas as pd
from pathlib import Path
import random
from datetime import date, timedelta

# ─────────────────────────── config ───────────────────────────
SEED          = 42
N_ORDERS      = 5_000
N_PRODUCTS    = 50
TARGET_RETURN = 0.10        # ~10 % average return rate

OUT_DIR = Path(__file__).parent.parent / "data" / "raw"
OUT_DIR.mkdir(parents=True, exist_ok=True)

rng = np.random.default_rng(SEED)
random.seed(SEED)

# ─────────────────────────── reference data ───────────────────
CATEGORIES = {
    "Electronics":    {"base_return": 0.14, "avg_price": 320, "std_price": 180},
    "Clothing":       {"base_return": 0.18, "avg_price": 55,  "std_price": 30},
    "Home & Kitchen": {"base_return": 0.09, "avg_price": 85,  "std_price": 60},
    "Sports":         {"base_return": 0.08, "avg_price": 70,  "std_price": 45},
    "Beauty":         {"base_return": 0.07, "avg_price": 40,  "std_price": 25},
    "Books":          {"base_return": 0.04, "avg_price": 20,  "std_price": 10},
    "Toys":           {"base_return": 0.11, "avg_price": 35,  "std_price": 20},
    "Furniture":      {"base_return": 0.06, "avg_price": 450, "std_price": 300},
}

RETURN_REASONS = [
    "Defective",
    "Wrong Item",
    "Size/Fit",
    "Not as Described",
    "Changed Mind",
    "Late Delivery",
    "Damaged in Transit",
]

REASON_WEIGHTS = {
    "Electronics":    [0.30, 0.15, 0.05, 0.25, 0.10, 0.10, 0.05],
    "Clothing":       [0.05, 0.10, 0.45, 0.15, 0.15, 0.05, 0.05],
    "Home & Kitchen": [0.20, 0.10, 0.05, 0.25, 0.15, 0.10, 0.15],
    "Sports":         [0.15, 0.10, 0.20, 0.20, 0.20, 0.10, 0.05],
    "Beauty":         [0.10, 0.10, 0.10, 0.35, 0.25, 0.05, 0.05],
    "Books":          [0.10, 0.20, 0.00, 0.30, 0.25, 0.10, 0.05],
    "Toys":           [0.20, 0.15, 0.10, 0.20, 0.20, 0.05, 0.10],
    "Furniture":      [0.15, 0.05, 0.05, 0.20, 0.10, 0.10, 0.35],
}

REFUND_STATUS    = ["Approved", "Pending", "Rejected"]
PAYMENT_METHODS  = ["Credit Card", "Debit Card", "PayPal", "Bank Transfer", "Gift Card"]
ORDER_STATUSES   = ["Delivered", "Shipped", "Cancelled", "Processing"]

# ─────────────────────────── helpers ──────────────────────────
def rand_date(start, end, size):
    delta   = (end - start).days
    offsets = rng.integers(0, delta, size=size)
    return [start + timedelta(days=int(o)) for o in offsets]

def gen_id(prefix, n, start=1):
    return [f"{prefix}{i:06d}" for i in range(start, n + start)]


# ═══════════════════════════════════════════════════════════════
# 1. PRODUCTS
# ═══════════════════════════════════════════════════════════════
print("Generating products …")
cat_list   = list(CATEGORIES.keys())
n_per_cat  = N_PRODUCTS // len(cat_list)
categories = []
for cat in cat_list:
    categories.extend([cat] * n_per_cat)
while len(categories) < N_PRODUCTS:
    categories.append(rng.choice(cat_list))
rng.shuffle(categories)

products_data = []
for i, cat in enumerate(categories):
    cfg   = CATEGORIES[cat]
    price = round(max(5.0, float(rng.normal(cfg["avg_price"], cfg["std_price"]))), 2)
    products_data.append({
        "product_id":   f"P{i+1:04d}",
        "product_name": f"{cat} Product {i+1:02d}",
        "category":     cat,
        "unit_price":   price,
        "brand":        f"Brand_{chr(65 + i % 26)}",
        "is_active":    bool(rng.choice([True, True, True, False])),
    })
products_df = pd.DataFrame(products_data)
print(f"  Products: {len(products_df)}")


# ═══════════════════════════════════════════════════════════════
# 2. ORDERS
# ═══════════════════════════════════════════════════════════════
print("Generating orders …")
start_date  = date(2023, 1, 1)
end_date    = date(2024, 12, 31)
order_dates = rand_date(start_date, end_date, N_ORDERS)

orders_df = pd.DataFrame({
    "order_id":       gen_id("ORD", N_ORDERS),
    "customer_id":    [f"CUST{int(rng.integers(1, 2001)):05d}" for _ in range(N_ORDERS)],
    "order_date":     order_dates,
    "ship_date":      [d + timedelta(days=int(rng.integers(1, 8))) for d in order_dates],
    "order_status":   list(rng.choice(ORDER_STATUSES, size=N_ORDERS, p=[0.75, 0.10, 0.08, 0.07])),
    "payment_method": list(rng.choice(PAYMENT_METHODS, size=N_ORDERS)),
    "shipping_state": list(rng.choice(
        ["CA", "TX", "NY", "FL", "WA", "IL", "PA", "OH", "GA", "NC"], size=N_ORDERS
    )),
})
print(f"  Orders: {len(orders_df)}")


# ═══════════════════════════════════════════════════════════════
# 3. ORDER ITEMS
# ═══════════════════════════════════════════════════════════════
print("Generating order_items …")
TARGET_LINES   = 12_000
p_ids          = products_df["product_id"].values
p_prices       = dict(zip(products_df["product_id"], products_df["unit_price"]))
lines_per_order = rng.integers(1, 6, size=N_ORDERS)
scale           = TARGET_LINES / lines_per_order.sum()
lines_per_order = np.maximum(1, (lines_per_order * scale).astype(int))

items_rows = []
item_id    = 1
for idx, row in orders_df.iterrows():
    n_lines = int(lines_per_order[idx])
    n_lines = min(n_lines, len(p_ids))
    chosen  = rng.choice(p_ids, size=n_lines, replace=False)
    for pid in chosen:
        qty      = int(rng.integers(1, 6))
        price    = p_prices[pid]
        disc     = round(float(rng.choice([0.0, 0.05, 0.10, 0.15, 0.20], p=[0.5, 0.2, 0.15, 0.1, 0.05])), 2)
        items_rows.append({
            "item_id":      f"ITM{item_id:07d}",
            "order_id":     row["order_id"],
            "product_id":   pid,
            "qty_ordered":  qty,
            "unit_price":   price,
            "discount_pct": disc,
            "line_total":   round(qty * price * (1 - disc), 2),
        })
        item_id += 1

order_items_df = pd.DataFrame(items_rows)
print(f"  Order items: {len(order_items_df)}")

# Build lookup for validation later
item_lookup = (
    order_items_df.groupby(["order_id", "product_id"])["qty_ordered"].sum().to_dict()
)


# ═══════════════════════════════════════════════════════════════
# 4. RETURNS
# ═══════════════════════════════════════════════════════════════
print("Generating returns …")

delivered      = orders_df[orders_df["order_status"] == "Delivered"]["order_id"].tolist()
delivered_items = order_items_df[order_items_df["order_id"].isin(delivered)]
n_returns_target = int(len(delivered_items) * TARGET_RETURN)
sampled_items  = delivered_items.sample(n=n_returns_target, random_state=SEED).copy()

order_date_map = dict(zip(orders_df["order_id"], orders_df["order_date"]))

returns_rows = []
ret_id       = 1

for _, it in sampled_items.iterrows():
    oid         = it["order_id"]
    pid         = it["product_id"]
    ordered_qty = int(it["qty_ordered"])
    cat         = products_df.loc[products_df["product_id"] == pid, "category"].values[0]
    reason      = str(rng.choice(RETURN_REASONS, p=REASON_WEIGHTS[cat]))

    # Partial return: 70 % chance
    if ordered_qty > 1 and rng.random() < 0.70:
        ret_qty = int(rng.integers(1, ordered_qty))
    else:
        ret_qty = ordered_qty

    o_date   = order_date_map[oid]
    ret_date = o_date + timedelta(days=int(rng.integers(5, 46)))
    unit_p   = float(it["unit_price"])
    disc     = float(it["discount_pct"])
    refund   = round(ret_qty * unit_p * (1 - disc), 2)
    status   = str(rng.choice(REFUND_STATUS, p=[0.70, 0.20, 0.10]))

    returns_rows.append({
        "return_id":     f"RET{ret_id:06d}",
        "order_id":      oid,
        "product_id":    pid,
        "return_date":   ret_date,
        "return_qty":    ret_qty,
        "return_reason": reason,
        "refund_amount": refund,
        "refund_status": status,
    })
    ret_id += 1

# EDGE CASE b+c: REPEATED RETURNS (60 rows, same order+product)
repeats = random.sample(returns_rows, min(60, len(returns_rows)))
for r in repeats:
    new_r = r.copy()
    new_r["return_id"]   = f"RET{ret_id:06d}"
    new_r["return_date"] = r["return_date"] + timedelta(days=int(rng.integers(1, 15)))
    returns_rows.append(new_r)
    ret_id += 1

# EDGE CASE a: ORPHAN RETURNS (25 rows, fake order IDs)
N_ORPHANS = 25
for _ in range(N_ORPHANS):
    fake_order = f"ORD{int(rng.integers(900_000, 999_999)):06d}"
    pid        = str(rng.choice(p_ids))
    cat        = products_df.loc[products_df["product_id"] == pid, "category"].values[0]
    reason     = str(rng.choice(RETURN_REASONS, p=REASON_WEIGHTS[cat]))
    ret_date   = rand_date(date(2023, 6, 1), date(2024, 12, 31), 1)[0]
    unit_p     = float(products_df.loc[products_df["product_id"] == pid, "unit_price"].values[0])
    ret_qty    = int(rng.integers(1, 4))
    refund     = round(ret_qty * unit_p * 0.9, 2)
    returns_rows.append({
        "return_id":     f"RET{ret_id:06d}",
        "order_id":      fake_order,
        "product_id":    pid,
        "return_date":   ret_date,
        "return_qty":    ret_qty,
        "return_reason": reason,
        "refund_amount": refund,
        "refund_status": str(rng.choice(REFUND_STATUS)),
    })
    ret_id += 1

returns_df = pd.DataFrame(returns_rows)

# EDGE CASE d: DATA QUALITY ISSUES
print("  Injecting data quality issues …")

# d1) Duplicate rows (exact copy of 10 returns)
dup_rows   = returns_df.sample(10, random_state=SEED)
returns_df = pd.concat([returns_df, dup_rows], ignore_index=True)

# d2) Null values
returns_df["return_date"] = returns_df["return_date"].astype(str)
null_reason_idx = rng.choice(returns_df.index.tolist(), size=15, replace=False)
returns_df.loc[null_reason_idx, "return_reason"] = None

null_refund_idx = rng.choice(returns_df.index.tolist(), size=10, replace=False)
returns_df.loc[null_refund_idx, "refund_amount"] = None

# d3) Negative refund amounts
neg_idx = rng.choice(returns_df.index.tolist(), size=8, replace=False)
returns_df.loc[neg_idx, "refund_amount"] = returns_df.loc[neg_idx, "refund_amount"].abs() * -1

# d4) Bad date formats
bad_date_idx = rng.choice(returns_df.index.tolist(), size=5, replace=False)
for i in bad_date_idx:
    d_str = returns_df.loc[i, "return_date"]
    try:
        d_obj = pd.Timestamp(d_str)
        returns_df.loc[i, "return_date"] = d_obj.strftime("%d/%m/%Y")
    except Exception:
        pass

# d5) Over-returns (return_qty > ordered_qty)
valid_mask  = returns_df["order_id"].str.startswith("ORD0")
over_pool   = returns_df[valid_mask].index.tolist()
over_idx    = rng.choice(over_pool, size=5, replace=False)
for i in over_idx:
    oid = returns_df.loc[i, "order_id"]
    pid = returns_df.loc[i, "product_id"]
    max_qty = item_lookup.get((oid, pid), 1)
    returns_df.loc[i, "return_qty"] = int(max_qty) + int(rng.integers(1, 4))

print(f"  Returns (raw, with issues): {len(returns_df)}")


# ═══════════════════════════════════════════════════════════════
# 5. SAVE
# ═══════════════════════════════════════════════════════════════
products_df.to_csv(OUT_DIR / "products.csv", index=False)
orders_df.to_csv(OUT_DIR / "orders.csv", index=False)
order_items_df.to_csv(OUT_DIR / "order_items.csv", index=False)
returns_df.to_csv(OUT_DIR / "returns.csv", index=False)

print("\n✅ Raw data written to data/raw/")
print(f"   products.csv      : {len(products_df):>6,} rows")
print(f"   orders.csv        : {len(orders_df):>6,} rows")
print(f"   order_items.csv   : {len(order_items_df):>6,} rows")
print(f"   returns.csv (raw) : {len(returns_df):>6,} rows")
print("\nEdge cases injected:")
print(f"   Orphan returns     : {N_ORPHANS}")
print(f"   Repeated returns   : {min(60, len(returns_rows) - N_ORPHANS)}")
print(f"   Duplicate rows     : 10")
print(f"   Null reasons       : 15")
print(f"   Null refund amounts: 10")
print(f"   Negative refunds   : 8")
print(f"   Bad date formats   : 5")
print(f"   Over-returns       : 5")
