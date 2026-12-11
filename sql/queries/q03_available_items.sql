-- Q-03: Items and matching availability windows free for a time range (FR-04, FR-05, FR-06).
-- Bind viewer_id from the authenticated Flask session and start_at, end_at, item_id,
-- category_id, keyword_pattern, row_limit and row_offset via psycopg. The item, category and
-- keyword filters accept NULL. The keyword pattern is escaped before binding so it matches
-- literally. row_limit and row_offset select one page of the result; match_count is the total
-- number of matching windows across all pages.
--
-- A window of a listed item (active owner and category, not the viewer's own item) matches
-- when it overlaps [start_at, end_at), no open loan overlaps the part of the window inside
-- that range, and the item has no overdue loan (active or return_reported with
-- end_at < statement_timestamp()). Two half-open ranges [a, b) and [c, d) overlap when
-- a < d AND b > c.
--
-- Touching windows are stored as separate rows. Matching windows of one item that touch,
-- such as [09:00, 12:00) and [12:00, 15:00), are joined by range_agg into one continuous
-- window, because a request may span them (the same rule as sending and accepting a request).
-- Each continuous window is one result row; windows separated by a gap are listed separately:
--   * window_start_at..window_end_at spans the joined matching windows (a touching window
--     that does not overlap [start_at, end_at) is not part of it),
--   * slot_start_at..slot_end_at is the requestable part inside [start_at, end_at),
--   * is_full_match is TRUE when the window covers the entire searched range.
WITH free_window AS (
    SELECT
        i.item_id,
        tstzrange(ap.start_at, ap.end_at, '[)') AS span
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
), continuous_window AS (
    -- range_agg joins touching ranges, so each element is one continuous window.
    SELECT per_item.item_id, joined.span
    FROM (
        SELECT item_id, range_agg(span) AS spans
        FROM free_window
        GROUP BY item_id
    ) AS per_item
    CROSS JOIN LATERAL unnest(per_item.spans) AS joined (span)
)
SELECT
    i.item_id,
    i.title,
    i.condition,
    i.pickup_location,
    i.hourly_price,
    i.daily_price,
    c.category_id,
    c.name AS category_name,
    owner.account_id AS owner_id,
    owner.full_name AS owner_name,
    lower(cw.span) AS window_start_at,
    upper(cw.span) AS window_end_at,
    GREATEST(lower(cw.span), %(start_at)s::timestamptz) AS slot_start_at,
    LEAST(upper(cw.span), %(end_at)s::timestamptz) AS slot_end_at,
    (lower(cw.span) <= %(start_at)s::timestamptz
     AND upper(cw.span) >= %(end_at)s::timestamptz) AS is_full_match,
    -- Price of the free slot shown in the row (NULL for a free listing).
    public.rental_price(
        i.hourly_price, i.daily_price,
        GREATEST(lower(cw.span), %(start_at)s::timestamptz),
        LEAST(upper(cw.span), %(end_at)s::timestamptz)
    ) AS slot_price,
    COUNT(*) OVER () AS match_count
FROM continuous_window AS cw
JOIN public.item AS i ON i.item_id = cw.item_id
JOIN public.category AS c ON c.category_id = i.category_id
JOIN public.account AS owner ON owner.account_id = i.owner_id
ORDER BY is_full_match DESC, c.name, i.title, slot_start_at, i.item_id
LIMIT %(row_limit)s OFFSET %(row_offset)s;
