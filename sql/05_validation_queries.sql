-- ============================================================================
-- 05_validation_queries.sql
-- Post-Load Audit & Python-vs-SQL Cross-Validation Queries
-- ============================================================================

-- 1. Accounting check: matched + orphan = total deduplicated returns
SELECT
    COUNT(*) AS total_returns,
    SUM(CASE WHEN is_orphan = 0 THEN 1 ELSE 0 END) AS matched_returns,
    SUM(CASE WHEN is_orphan = 1 THEN 1 ELSE 0 END) AS orphan_returns,
    COUNT(*) - (
        SUM(CASE WHEN is_orphan = 0 THEN 1 ELSE 0 END)
      + SUM(CASE WHEN is_orphan = 1 THEN 1 ELSE 0 END)
    ) AS reconciliation_diff
FROM FACT_RETURNS;

-- 2. Verify no order line has effective_return_qty > ordered quantity
SELECT
    oi.order_id,
    oi.product_id,
    oi.quantity AS ordered_qty,
    SUM(r.effective_return_qty) AS sum_effective_returned
FROM FACT_ORDER_ITEMS oi
JOIN FACT_RETURNS r
    ON oi.order_id = r.order_id
   AND oi.product_id = r.product_id
WHERE r.is_orphan = 0
GROUP BY oi.order_id, oi.product_id, oi.quantity
HAVING SUM(r.effective_return_qty) > oi.quantity;

-- 3. Top 5 overall return reasons (for Acceptance Criteria check)
SELECT
    dr.return_reason,
    COUNT(r.return_id) AS return_events,
    SUM(r.effective_return_qty) AS units_returned,
    ROUND(SUM(r.clean_refund_amount), 2) AS total_refund_amount,
    ROUND(COUNT(r.return_id) * 100.0 / SUM(COUNT(r.return_id)) OVER (), 2) AS share_pct
FROM FACT_RETURNS r
JOIN DIM_REASON dr ON r.reason_id = dr.reason_id
WHERE r.is_orphan = 0
GROUP BY dr.return_reason
ORDER BY return_events DESC
FETCH FIRST 5 ROWS ONLY;

-- 4. Manual verification sample: 5 specific products across categories
SELECT
    product_id,
    product_name,
    category,
    units_sold,
    units_returned,
    return_rate_pct,
    total_refund_amount
FROM VW_PRODUCT_RETURN_RATE
WHERE product_id IN ('PROD-001', 'PROD-003', 'PROD-009', 'PROD-017', 'PROD-045')
ORDER BY product_id;
