-- Q-02 (category demand) counts the requests sent in a date range: it filters borrow_request
-- on created_at, which had no index, so every report read the whole table.
-- With 200,000 requests (measurement in docs/q02_index.md), a one-week report went from a
-- sequential scan (25.6 ms) to an index scan (2.1 ms). For very wide ranges PostgreSQL still
-- chooses the sequential scan, which is the right plan when most rows match.
CREATE INDEX borrow_request_created_at_idx ON public.borrow_request (created_at);
