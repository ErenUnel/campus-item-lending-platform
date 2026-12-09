-- Q-03: Items and matching availability windows free for a time range (FR-04, FR-05, FR-06).
-- Bind viewer_id from the authenticated Flask session and start_at, end_at, item_id,
-- category_id, keyword_pattern, row_limit and row_offset via psycopg. The item, category and
-- keyword filters accept NULL. The keyword pattern is escaped before binding so it matches
-- literally. row_limit and row_offset select one page of the result; match_count is the total
-- number of matching windows across all pages.
--
-- Each availability window of a listed item (active owner and category, not the viewer's own
-- item) that overlaps [start_at, end_at) is returned as its own row so separate time windows
-- on the same day are listed individually. For each matching window:
--   * slot_start_at..slot_end_at is the requestable overlap inside that window,
--   * is_full_match is TRUE when the window covers the entire searched range,
--   * no open loan overlaps [slot_start_at, slot_end_at), and
--   * the item has no overdue loan (active or return_reported with end_at < statement_timestamp()).
-- Two half-open ranges [a, b) and [c, d) overlap when a < d AND b > c.
SELECT
    i.item_id,
    i.title,
    i.condition,
    i.pickup_location,
    c.category_id,
    c.name AS category_name,
    owner.account_id AS owner_id,
    owner.full_name AS owner_name,
    ap.period_id,
    ap.start_at AS window_start_at,
    ap.end_at AS window_end_at,
    GREATEST(ap.start_at, %(start_at)s::timestamptz) AS slot_start_at,
    LEAST(ap.end_at, %(end_at)s::timestamptz) AS slot_end_at,
    (ap.start_at <= %(start_at)s::timestamptz
     AND ap.end_at >= %(end_at)s::timestamptz) AS is_full_match,
    COUNT(*) OVER () AS match_count
FROM public.item AS i
JOIN public.category AS c ON c.category_id = i.category_id AND c.is_active
JOIN public.account AS owner ON owner.account_id = i.owner_id AND owner.is_active
JOIN public.account AS viewer ON viewer.account_id = %(viewer_id)s AND viewer.is_active
JOIN public.availability_period AS ap
    ON ap.item_id = i.item_id
    AND ap.start_at < %(end_at)s::timestamptz
    AND ap.end_at > %(start_at)s::timestamptz
WHERE i.is_listed
    AND i.owner_id <> viewer.account_id
    AND (%(item_id)s::bigint IS NULL OR i.item_id = %(item_id)s::bigint)
    AND (%(category_id)s::bigint IS NULL OR i.category_id = %(category_id)s::bigint)
    AND (
        %(keyword_pattern)s::text IS NULL
        OR i.title ILIKE %(keyword_pattern)s::text
        OR i.description ILIKE %(keyword_pattern)s::text
    )
    AND NOT EXISTS (
        SELECT 1
        FROM public.borrow_request AS booked
        JOIN public.loan AS l ON l.request_id = booked.request_id
        WHERE booked.item_id = i.item_id
            AND (
                (l.status IN ('awaiting_pickup', 'active', 'return_reported')
                 AND booked.start_at < LEAST(ap.end_at, %(end_at)s::timestamptz)
                 AND booked.end_at > GREATEST(ap.start_at, %(start_at)s::timestamptz))
                OR (l.status IN ('active', 'return_reported')
                    AND booked.end_at < statement_timestamp())
            )
    )
ORDER BY is_full_match DESC, c.name, i.title, ap.start_at, i.item_id
LIMIT %(row_limit)s OFFSET %(row_offset)s;
