-- Q-04: Overdue loans queue (FR-07, FR-08).
-- Bind viewer_id from the authenticated Flask session via psycopg.
-- Admins see all overdue loans; other active accounts see only their own.
WITH overdue_loans AS (
    SELECT
        l.loan_id,
        l.status,
        i.item_id,
        i.title AS item_title,
        lender.account_id AS lender_id,
        lender.full_name AS lender_name,
        borrower.account_id AS borrower_id,
        borrower.full_name AS borrower_name,
        br.end_at,
        GREATEST(
            1,
            FLOOR(EXTRACT(EPOCH FROM (statement_timestamp() - br.end_at)) / 60)
        )::bigint AS overdue_minutes
    FROM public.loan AS l
    JOIN public.borrow_request AS br ON br.request_id = l.request_id
    JOIN public.item AS i ON i.item_id = br.item_id
    JOIN public.account AS lender ON lender.account_id = i.owner_id
    JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
    JOIN public.account AS viewer ON viewer.account_id = %(viewer_id)s
    WHERE l.status IN ('active', 'return_reported')
        AND br.end_at < statement_timestamp()
        AND viewer.is_active
        AND (viewer.role = 'admin' OR viewer.account_id IN (i.owner_id, br.borrower_id))
), ranked_events AS (
    SELECT
        e.loan_id,
        e.event_id,
        e.to_status,
        e.occurred_at,
        ROW_NUMBER() OVER (
            PARTITION BY e.loan_id ORDER BY e.occurred_at DESC, e.event_id DESC
        ) AS event_rank
    FROM public.loan_event AS e
    JOIN overdue_loans AS ol ON ol.loan_id = e.loan_id
)
SELECT
    ol.loan_id,
    ol.status,
    ol.item_id,
    ol.item_title,
    ol.lender_id,
    ol.lender_name,
    ol.borrower_id,
    ol.borrower_name,
    ol.end_at,
    ol.overdue_minutes,
    re.event_id AS last_event_id,
    re.to_status AS last_action,
    re.occurred_at AS last_action_at
FROM overdue_loans AS ol
LEFT JOIN ranked_events AS re ON re.loan_id = ol.loan_id AND re.event_rank = 1
ORDER BY ol.overdue_minutes DESC, ol.loan_id;
