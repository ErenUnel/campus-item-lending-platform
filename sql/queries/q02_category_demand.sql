-- Q-02: Borrowing demand and acceptance by category.
-- Bind start_date and end_date via psycopg. Counts requests submitted during the inclusive
-- Istanbul calendar date range for items that are visible in the catalog now.
-- Every active category is returned. Without visible items requests_per_listing is NULL, and
-- without requests acceptance_rate is NULL.
-- acceptance_rate is the percentage of all submitted requests that were accepted, so pending,
-- rejected and withdrawn requests lower it.
WITH requests_per_item AS (
    SELECT item_id,
           COUNT(*) AS request_count,
           COUNT(*) FILTER (WHERE status = 'accepted') AS accepted_count
    FROM public.borrow_request
    WHERE created_at >= (%(start_date)s::date::timestamp AT TIME ZONE 'Europe/Istanbul')
      AND created_at < ((%(end_date)s::date + 1)::timestamp AT TIME ZONE 'Europe/Istanbul')
    GROUP BY item_id
),
visible_item AS (
    SELECT i.item_id, i.category_id
    FROM public.item AS i
    JOIN public.account AS a ON a.account_id = i.owner_id
    WHERE i.is_listed AND a.is_active
)
SELECT c.category_id, c.name,
       COUNT(v.item_id) AS item_count,
       COALESCE(SUM(r.request_count), 0)::bigint AS request_count,
       COALESCE(SUM(r.accepted_count), 0)::bigint AS accepted_count,
       ROUND(COALESCE(SUM(r.request_count), 0) / NULLIF(COUNT(v.item_id), 0), 2)
           AS requests_per_listing,
       ROUND(100 * SUM(r.accepted_count) / NULLIF(SUM(r.request_count), 0), 1)
           AS acceptance_rate
FROM public.category AS c
LEFT JOIN visible_item AS v ON v.category_id = c.category_id
LEFT JOIN requests_per_item AS r ON r.item_id = v.item_id
WHERE c.is_active
GROUP BY c.category_id, c.name
ORDER BY lower(c.name), c.category_id;
