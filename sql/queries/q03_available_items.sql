-- Q-03: Items free for a date range (FR-04, FR-05, FR-06).
-- Bind viewer_id from the authenticated Flask session and start_date, end_date, item_id,
-- category_id, keyword_pattern, row_limit and row_offset via psycopg. The item, category and
-- keyword filters accept NULL. The keyword pattern is escaped before binding so it matches
-- literally. row_limit and row_offset select
-- one page of the result; match_count is the number of matching items on all pages.
--
-- An item is returned when it is listed, its owner and category are active, it is not the
-- viewer's own item, and
--   * one availability window covers the whole requested range (nested EXISTS), and
--   * no open loan of the item overlaps the range and the item has no overdue loan (NOT EXISTS).
-- An overdue loan (active or return_reported, due date before today) keeps the item unavailable
-- for every range until the owner confirms the return. Two inclusive ranges overlap when
-- booked.start_date <= requested end AND booked.end_date >= requested start.
SELECT
    i.item_id,
    i.title,
    i.condition,
    i.pickup_location,
    c.category_id,
    c.name AS category_name,
    owner.account_id AS owner_id,
    owner.full_name AS owner_name,
    COUNT(*) OVER () AS match_count
FROM public.item AS i
JOIN public.category AS c ON c.category_id = i.category_id AND c.is_active
JOIN public.account AS owner ON owner.account_id = i.owner_id AND owner.is_active
JOIN public.account AS viewer ON viewer.account_id = %(viewer_id)s AND viewer.is_active
WHERE i.is_listed
    AND i.owner_id <> viewer.account_id
    AND (%(item_id)s::bigint IS NULL OR i.item_id = %(item_id)s::bigint)
    AND (%(category_id)s::bigint IS NULL OR i.category_id = %(category_id)s::bigint)
    AND (
        %(keyword_pattern)s::text IS NULL
        OR i.title ILIKE %(keyword_pattern)s::text
        OR i.description ILIKE %(keyword_pattern)s::text
    )
    AND EXISTS (
        SELECT 1
        FROM public.availability_period AS ap
        WHERE ap.item_id = i.item_id
            AND ap.start_date <= %(start_date)s::date
            AND ap.end_date >= %(end_date)s::date
    )
    AND NOT EXISTS (
        SELECT 1
        FROM public.borrow_request AS booked
        JOIN public.loan AS l ON l.request_id = booked.request_id
        WHERE booked.item_id = i.item_id
            AND (
                (l.status IN ('awaiting_pickup', 'active', 'return_reported')
                 AND booked.start_date <= %(end_date)s::date
                 AND booked.end_date >= %(start_date)s::date)
                OR (l.status IN ('active', 'return_reported')
                    AND booked.end_date <
                        (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date)
            )
    )
ORDER BY c.name, i.title, i.item_id
LIMIT %(row_limit)s OFFSET %(row_offset)s;
