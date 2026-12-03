# Date-Range Search Performance (NFR-04)

Responsible member: İsmail Köylü

**Requirement.** With a benchmark workload of 1,000 items, 10,000 requests and 5,000 loans,
the date-range search returns in under 2 seconds for a single user on a development machine.

## Workload

The database was built from the migrations and filled with
[`seeds/availability_and_requests.py`](../seeds/availability_and_requests.py) (seed 302) on top
of 200 accounts, 12 categories and 1,000 items:

| Table | Rows |
|---|---|
| item | 1,000 |
| availability_period | 2,023 |
| borrow_request | 10,000 |
| loan | 4,861 |

## Method

`python -m benchmarks.nfr04_search` ([source](../benchmarks/nfr04_search.py)) runs 200 random
searches (seed 4) as a signed-in student: a range of 1–10 days starting in the next 120 days,
in 25 % of the searches also a category and in 20 % a keyword. After five warm-up searches it
measures with `time.perf_counter()`:

1. Q-03 executed and fetched through psycopg as the application runs it for the first result
   page (50 rows, offset 0),
2. the same query without a row limit (every matching item), and
3. the whole page, `GET /items/available`, through the Flask app (new database connection,
   query, Jinja rendering).

It also prints `EXPLAIN (ANALYZE, BUFFERS)` for the first search.

## Results (3 December 2026)

Machine: Intel Core i5-12500H, 16 GB RAM, Windows 11, PostgreSQL 16.15 on the same machine,
Python 3.14, psycopg 3.3.

| Measurement (200 searches) | Median | 95th percentile | Maximum |
|---|---|---|---|
| Q-03, first page of 50 rows (as the app) | 14.7 ms | 15.6 ms | 16.3 ms |
| Q-03, all matching rows (up to 303) | 14.8 ms | 15.8 ms | 16.8 ms |
| Whole page `GET /items/available` | 92.6 ms | 199.5 ms | 307.4 ms |

A search matched 56.5 items in the median case and 303 at most. The slowest page took 0.31 s,
far below the 2 s target.

The page shows 50 items per page. Q-03 returns the total number of matches with
`COUNT(*) OVER ()` in the same query, so the page can print "N item(s) found" and the page
links without a second query; `LIMIT`/`OFFSET` then pick the requested page. Because the window
aggregate has to see every match, the first page costs about as much as fetching all rows.

In the plan, PostgreSQL answers the
`EXISTS` window check with a hash semi join and the `NOT EXISTS` loan check with a hash anti
join, so each table is read once per search (about 5 ms server time).
For a search over all items, sequential scans are cheaper than the indexes at this size. The
indexes serve the single-item lookups (checked with `EXPLAIN`): submitting and accepting a
request finds the covering window with an index-only scan on
`availability_period_item_id_dates_idx` and overlapping requests with
`borrow_request_item_id_dates_idx`. The outgoing request list uses `borrow_request_borrower_id_idx`.

## Reproduce

```bash
python -m seeds.availability_and_requests --reference-date 2026-12-03   # on an empty schema
python -m benchmarks.nfr04_search
```
