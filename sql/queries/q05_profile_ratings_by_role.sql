-- Q-05: Profile ratings by role (FR-02, FR-09).
-- Bind account_id (the profile being viewed) via psycopg.
-- The reviewed person is the other participant of the loan: an owner's review rates the
-- borrower, and a borrower's review rates the lender. Returns one row per role (lender,
-- borrower); a role without reviews has review_count = 0 and average_rating NULL ("unrated").
WITH received_reviews AS (
    SELECT
        CASE WHEN r.author_id = i.owner_id THEN br.borrower_id ELSE i.owner_id END AS reviewed_id,
        CASE WHEN r.author_id = i.owner_id THEN 'borrower' ELSE 'lender' END AS reviewed_role,
        r.rating
    FROM public.review AS r
    JOIN public.loan AS l ON l.loan_id = r.loan_id
    JOIN public.borrow_request AS br ON br.request_id = l.request_id
    JOIN public.item AS i ON i.item_id = br.item_id
    WHERE %(account_id)s IN (i.owner_id, br.borrower_id)
        AND r.author_id <> %(account_id)s
)
SELECT
    a.account_id,
    a.full_name,
    roles.role,
    COUNT(rr.rating) AS review_count,
    COALESCE(SUM(rr.rating), 0) AS rating_sum,
    ROUND(AVG(rr.rating), 2) AS average_rating
FROM public.account AS a
CROSS JOIN (VALUES (1, 'lender'), (2, 'borrower')) AS roles (sort_order, role)
LEFT JOIN received_reviews AS rr
    ON rr.reviewed_id = a.account_id AND rr.reviewed_role = roles.role
WHERE a.account_id = %(account_id)s
GROUP BY a.account_id, a.full_name, roles.sort_order, roles.role
ORDER BY roles.sort_order;
