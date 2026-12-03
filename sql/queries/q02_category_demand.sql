-- Count requests submitted during the inclusive Istanbul calendar date range.
WITH requests_per_item AS (
    SELECT item_id, COUNT(*) AS request_count
    FROM public.borrow_request
    WHERE created_at >= (%(start_date)s::date::timestamp AT TIME ZONE 'Europe/Istanbul')
      AND created_at < ((%(end_date)s::date + 1)::timestamp AT TIME ZONE 'Europe/Istanbul')
    GROUP BY item_id
)
SELECT c.category_id, c.name,
       COUNT(i.item_id) AS item_count,
       COALESCE(SUM(r.request_count), 0)::bigint AS request_count,
       ROUND(COALESCE(SUM(r.request_count), 0) / NULLIF(COUNT(i.item_id), 0), 2)
           AS requests_per_listing
FROM public.category AS c
LEFT JOIN public.item AS i ON i.category_id = c.category_id AND i.is_listed
LEFT JOIN requests_per_item AS r ON r.item_id = i.item_id
WHERE c.is_active
GROUP BY c.category_id, c.name
ORDER BY lower(c.name), c.category_id;
