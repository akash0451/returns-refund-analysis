-- ============================================================================
-- 03_queries_return_rate.sql
-- Core Analytical Queries in Oracle SQL
-- ============================================================================

-- ----------------------------------------------------------------------------
-- Q1. Return Rate by Product (handles repeated & over-returns via CTE capping)
--     Filters to products with >= 100 units sold using HAVING.
-- ----------------------------------------------------------------------------
WITH line_returns AS (
    SELECT
        oi.order_item_id,
        oi.product_id,
        oi.quantity AS ordered_qty,
        LEAST(NVL(SUM(r.clean_return_qty), 0), oi.quantity) AS capped_returned_qty,
        NVL(SUM(r.clean_refund_amount), 0) AS line_refund_amount,
        COUNT(r.return_id) AS return_events
    FROM FACT_ORDER_ITEMS oi
    LEFT JOIN FACT_RETURNS r
        ON oi.order_id = r.order_id
       AND oi.product_id = r.product_id
       AND r.is_orphan = 0
    GROUP BY oi.order_item_id, oi.product_id, oi.quantity
)
SELECT
    p.product_id,
    p.product_name,
    p.category,
    SUM(lr.ordered_qty) AS units_sold,
    SUM(lr.capped_returned_qty) AS units_returned,
    ROUND(SUM(lr.capped_returned_qty) * 100.0 / NULLIF(SUM(lr.ordered_qty), 0), 2) AS return_rate_pct,
    ROUND(SUM(lr.line_refund_amount), 2) AS total_refund_amount,
    SUM(lr.return_events) AS return_events
FROM DIM_PRODUCT p
JOIN line_returns lr
    ON p.product_id = lr.product_id
GROUP BY p.product_id, p.product_name, p.category
HAVING SUM(lr.ordered_qty) >= 100
ORDER BY return_rate_pct DESC, total_refund_amount DESC;

-- ----------------------------------------------------------------------------
-- Q2. Return Rate by Category
-- ----------------------------------------------------------------------------
WITH line_returns AS (
    SELECT
        oi.order_item_id,
        oi.product_id,
        oi.quantity AS ordered_qty,
        oi.line_total,
        LEAST(NVL(SUM(r.clean_return_qty), 0), oi.quantity) AS capped_returned_qty,
        NVL(SUM(r.clean_refund_amount), 0) AS line_refund_amount
    FROM FACT_ORDER_ITEMS oi
    LEFT JOIN FACT_RETURNS r
        ON oi.order_id = r.order_id
       AND oi.product_id = r.product_id
       AND r.is_orphan = 0
    GROUP BY oi.order_item_id, oi.product_id, oi.quantity, oi.line_total
)
SELECT
    p.category,
    COUNT(DISTINCT p.product_id) AS product_count,
    SUM(lr.ordered_qty) AS units_sold,
    SUM(lr.capped_returned_qty) AS units_returned,
    ROUND(SUM(lr.capped_returned_qty) * 100.0 / NULLIF(SUM(lr.ordered_qty), 0), 2) AS return_rate_pct,
    ROUND(SUM(lr.line_total), 2) AS gross_revenue,
    ROUND(SUM(lr.line_refund_amount), 2) AS total_refund_amount,
    ROUND(SUM(lr.line_refund_amount) * 100.0 / NULLIF(SUM(lr.line_total), 0), 2) AS refund_pct_of_revenue
FROM DIM_PRODUCT p
JOIN line_returns lr
    ON p.product_id = lr.product_id
GROUP BY p.category
HAVING SUM(lr.ordered_qty) > 0
ORDER BY return_rate_pct DESC;

-- ----------------------------------------------------------------------------
-- Q3A. Top 5 Products by Return Rate (%)
-- ----------------------------------------------------------------------------
SELECT
    product_id,
    product_name,
    category,
    units_sold,
    units_returned,
    return_rate_pct,
    total_refund_amount
FROM VW_PRODUCT_RETURN_RATE
ORDER BY return_rate_pct DESC, total_refund_amount DESC
FETCH FIRST 5 ROWS ONLY;

-- ----------------------------------------------------------------------------
-- Q3B. Top 5 Products by Refund Value (INR / ₹)
-- ----------------------------------------------------------------------------
SELECT
    product_id,
    product_name,
    category,
    units_sold,
    units_returned,
    return_rate_pct,
    total_refund_amount
FROM VW_PRODUCT_RETURN_RATE
ORDER BY total_refund_amount DESC, return_rate_pct DESC
FETCH FIRST 5 ROWS ONLY;

-- ----------------------------------------------------------------------------
-- Q4. Top Return Reasons by Category (Window Functions: RANK & ROW_NUMBER)
-- ----------------------------------------------------------------------------
WITH reason_agg AS (
    SELECT
        p.category,
        dr.return_reason,
        COUNT(r.return_id) AS return_events,
        SUM(r.effective_return_qty) AS units_returned,
        ROUND(SUM(r.clean_refund_amount), 2) AS total_refund_amount
    FROM FACT_RETURNS r
    JOIN DIM_PRODUCT p ON r.product_id = p.product_id
    JOIN DIM_REASON dr ON r.reason_id  = dr.reason_id
    WHERE r.is_orphan = 0
    GROUP BY p.category, dr.return_reason
)
SELECT
    category,
    return_reason,
    return_events,
    units_returned,
    total_refund_amount,
    RANK() OVER (PARTITION BY category ORDER BY return_events DESC) AS reason_rank,
    ROW_NUMBER() OVER (PARTITION BY category ORDER BY return_events DESC, total_refund_amount DESC) AS reason_rownum
FROM reason_agg
ORDER BY category, reason_rank;

-- ----------------------------------------------------------------------------
-- Q5. Monthly Return Trend with LAG() for Month-over-Month Change
-- ----------------------------------------------------------------------------
WITH monthly_sold AS (
    SELECT
        d.year_month,
        COUNT(DISTINCT oi.order_id) AS total_orders,
        SUM(oi.quantity) AS units_sold,
        ROUND(SUM(oi.line_total), 2) AS gross_revenue
    FROM FACT_ORDER_ITEMS oi
    JOIN DIM_DATE d ON oi.order_date_key = d.date_key
    GROUP BY d.year_month
),
monthly_ret AS (
    SELECT
        d.year_month,
        COUNT(r.return_id) AS return_events,
        SUM(r.effective_return_qty) AS units_returned,
        ROUND(SUM(r.clean_refund_amount), 2) AS total_refund_amount
    FROM FACT_RETURNS r
    JOIN DIM_DATE d ON r.return_date_key = d.date_key
    WHERE r.is_orphan = 0
    GROUP BY d.year_month
),
combined AS (
    SELECT
        COALESCE(ms.year_month, mr.year_month) AS year_month,
        NVL(ms.total_orders, 0) AS total_orders,
        NVL(ms.units_sold, 0) AS units_sold,
        NVL(mr.return_events, 0) AS return_events,
        NVL(mr.units_returned, 0) AS units_returned,
        NVL(mr.total_refund_amount, 0) AS total_refund_amount,
        CASE
            WHEN NVL(ms.units_sold, 0) > 0
            THEN ROUND(NVL(mr.units_returned, 0) * 100.0 / ms.units_sold, 2)
            ELSE 0
        END AS return_rate_pct
    FROM monthly_sold ms
    FULL OUTER JOIN monthly_ret mr
        ON ms.year_month = mr.year_month
)
SELECT
    year_month,
    total_orders,
    units_sold,
    return_events,
    units_returned,
    return_rate_pct,
    total_refund_amount,
    LAG(total_refund_amount) OVER (ORDER BY year_month) AS prev_month_refund,
    ROUND(
        (total_refund_amount - LAG(total_refund_amount) OVER (ORDER BY year_month)) * 100.0
        / NULLIF(LAG(total_refund_amount) OVER (ORDER BY year_month), 0),
        2
    ) AS refund_mom_change_pct
FROM combined
ORDER BY year_month;

-- ----------------------------------------------------------------------------
-- Q6. Orphan Returns Detection via LEFT JOIN ... WHERE order_item_id IS NULL
-- ----------------------------------------------------------------------------
SELECT
    r.return_id,
    r.order_id,
    r.product_id,
    p.product_name,
    p.category,
    d.full_date AS return_date,
    dr.return_reason,
    r.raw_return_qty,
    r.clean_refund_amount,
    r.orphan_type,
    r.dq_flag
FROM FACT_RETURNS r
LEFT JOIN FACT_ORDER_ITEMS oi
    ON r.order_id = oi.order_id
   AND r.product_id = oi.product_id
JOIN DIM_PRODUCT p  ON r.product_id      = p.product_id
JOIN DIM_DATE d     ON r.return_date_key = d.date_key
JOIN DIM_REASON dr  ON r.reason_id       = dr.reason_id
WHERE oi.order_item_id IS NULL
ORDER BY r.return_id;
