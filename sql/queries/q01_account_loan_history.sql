-- Q-01: Personal lending and borrowing history (FR-02).
-- Bind account_id via psycopg. Returns one row per loan the account took part in, as the
-- lender (owner of the item) or as the borrower, newest booking first. Works for closed
-- (inactive) accounts too, because history is never deleted.
SELECT
    'lender' AS role,
    l.loan_id,
    i.title AS item_title,
    borrower.account_id AS other_party_id,
    borrower.full_name AS other_party_name,
    br.start_date,
    br.end_date,
    l.status,
    (l.status IN ('active', 'return_reported')
        AND br.end_date < (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date
    ) AS is_overdue
FROM public.loan AS l
JOIN public.borrow_request AS br ON br.request_id = l.request_id
JOIN public.item AS i ON i.item_id = br.item_id
JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
WHERE i.owner_id = %(account_id)s

UNION ALL

SELECT
    'borrower' AS role,
    l.loan_id,
    i.title AS item_title,
    owner.account_id AS other_party_id,
    owner.full_name AS other_party_name,
    br.start_date,
    br.end_date,
    l.status,
    (l.status IN ('active', 'return_reported')
        AND br.end_date < (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date
    ) AS is_overdue
FROM public.loan AS l
JOIN public.borrow_request AS br ON br.request_id = l.request_id
JOIN public.item AS i ON i.item_id = br.item_id
JOIN public.account AS owner ON owner.account_id = i.owner_id
WHERE br.borrower_id = %(account_id)s

ORDER BY start_date DESC, loan_id DESC;
