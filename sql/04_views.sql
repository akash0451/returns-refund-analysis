-- ============================================================================
-- 04_views.sql
-- Reporting Views for Oracle Analytics & Power BI Direct Export
-- ============================================================================

CREATE OR REPLACE VIEW VW_PRODUCT_RETURN_RATE AS
WITH sold_agg AS (
    SELECT
        product_id,
        COUNT(order_item_id) AS order_lines,
        SUM(quantity)        AS units_sold,
        ROUND(SUM(line_total), 2) AS gross_revenue
    FROM FACT_ORDER_ITEMS
    GROUP BY product_id
),
ret_agg AS (
    SELECT
        product_id,
        COUNT(return_id)             AS return_events,
        SUM(effective_return_qty)    AS units_returned,
        ROUND(SUM(clean_refund_amount), 2) AS total_refund_amount
    FROM FACT_RETURNS
    WHERE is_orphan = 0
    GROUP BY product_id
)
SELECT
    p.product_id,
    p.product_name,
    p.category,
    p.sub_category,
    p.brand,
    p.unit_price,
    p.unit_cost,
    NVL(s.order_lines, 0)         AS order_lines,
    NVL(s.units_sold, 0)          AS units_sold,
    NVL(s.gross_revenue, 0)       AS gross_revenue,
    NVL(r.return_events, 0)       AS return_events,
    NVL(r.units_returned, 0)      AS units_returned,
    NVL(r.total_refund_amount, 0) AS total_refund_amount,
    ROUND(NVL(r.units_returned, 0) * 100.0 / NULLIF(s.units_sold, 0), 2) AS return_rate_pct
FROM DIM_PRODUCT p
LEFT JOIN sold_agg s ON p.product_id = s.product_id
LEFT JOIN ret_agg  r ON p.product_id = r.product_id;

CREATE OR REPLACE VIEW VW_CATEGORY_RETURNS AS
SELECT
    category,
    COUNT(product_id)         AS product_count,
    SUM(units_sold)           AS units_sold,
    SUM(units_returned)       AS units_returned,
    ROUND(SUM(gross_revenue), 2)       AS gross_revenue,
    ROUND(SUM(total_refund_amount), 2) AS total_refund_amount,
    SUM(return_events)        AS return_events,
    ROUND(SUM(units_returned) * 100.0 / NULLIF(SUM(units_sold), 0), 2) AS return_rate_pct,
    ROUND(SUM(total_refund_amount) * 100.0 / NULLIF(SUM(gross_revenue), 0), 2) AS refund_pct_of_revenue
FROM VW_PRODUCT_RETURN_RATE
GROUP BY category;

CREATE OR REPLACE VIEW VW_RETURN_REASONS AS
WITH reason_counts AS (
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
    DENSE_RANK() OVER (PARTITION BY category ORDER BY return_events DESC) AS reason_rank
FROM reason_counts;

CREATE OR REPLACE VIEW VW_MONTHLY_RETURNS AS
WITH sold_m AS (
    SELECT
        d.year_month,
        COUNT(DISTINCT oi.order_id) AS total_orders,
        SUM(oi.quantity) AS units_sold,
        ROUND(SUM(oi.line_total), 2) AS gross_revenue
    FROM FACT_ORDER_ITEMS oi
    JOIN DIM_DATE d ON oi.order_date_key = d.date_key
    GROUP BY d.year_month
),
ret_m AS (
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
merged_m AS (
    SELECT
        COALESCE(s.year_month, r.year_month) AS year_month,
        NVL(s.total_orders, 0)        AS total_orders,
        NVL(s.units_sold, 0)          AS units_sold,
        NVL(s.gross_revenue, 0)       AS gross_revenue,
        NVL(r.return_events, 0)       AS return_events,
        NVL(r.units_returned, 0)      AS units_returned,
        NVL(r.total_refund_amount, 0) AS total_refund_amount
    FROM sold_m s
    FULL OUTER JOIN ret_m r ON s.year_month = r.year_month
)
SELECT
    year_month,
    total_orders,
    units_sold,
    gross_revenue,
    return_events,
    units_returned,
    total_refund_amount,
    CASE
        WHEN units_sold > 0 THEN ROUND(units_returned * 100.0 / units_sold, 2)
        ELSE 0
    END AS return_rate_pct,
    LAG(total_refund_amount) OVER (ORDER BY year_month) AS prev_month_refund,
    ROUND(
        (total_refund_amount - LAG(total_refund_amount) OVER (ORDER BY year_month)) * 100.0
        / NULLIF(LAG(total_refund_amount) OVER (ORDER BY year_month), 0),
        2
    ) AS refund_mom_change_pct
FROM merged_m;
