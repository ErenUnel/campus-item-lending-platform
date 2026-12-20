# Time-Range Search Performance (NFR-04)

Responsible member: İsmail Köylü

**Requirement.** With a benchmark workload of 1,000 items, 10,000 requests and 5,000 loans,
the availability search returns in under 2 seconds for a single user on a development machine.

Since `20261210120000_hourly_availability_and_requests.sql`, windows and requests are half-open
`[start_at, end_at)` `TIMESTAMPTZ` ranges with minute precision, and the search takes a start
and end date and time. These results were measured after that change, and measured again on
21 December 2026 on the code of the Milestone 4 code freeze (with the mobile API, the review
seed and the bulk rental request groups).

## Workload

The database was built from all migrations and filled with
[`seeds/accounts.py`](../seeds/accounts.py) (200 student accounts),
[`seeds/catalog.py`](../seeds/catalog.py),
[`seeds/availability_and_requests.py`](../seeds/availability_and_requests.py) and, for the
21 December run, [`seeds/reviews.py`](../seeds/reviews.py) (all seed 302):

| Table | Rows (11 December, reference date 2026-12-11) | Rows (21 December, reference date 2026-12-21) |
|---|---|---|
| item | 1,000 | 1,000 |
| availability_period | 2,413 | 2,413 |
| borrow_request | 10,000 | 10,000 |
| loan | 5,285 | 5,289 |
| review | 0 | 6,000 |
| notification | not counted | 19,255 |

## Method

`python -m benchmarks.nfr04_search` ([source](../benchmarks/nfr04_search.py)) runs 200 random
searches (seed 4) as a signed-in student, starting in the next 120 days: half are same-day
ranges of 1–6 hours, half are ranges of 1–5 days. 25 % of the searches also filter by a
category and 20 % by a keyword. After five warm-up searches it measures with
`time.perf_counter()`:

1. Q-03 executed and fetched through psycopg as the application runs it for the first result
   page (50 rows, offset 0),
2. the same query without a row limit (every matching window), and
3. the whole page, `GET /items/available`, through the Flask app (new database connection,
   query, Jinja rendering).

It also prints `EXPLAIN (ANALYZE, BUFFERS)` for the first search.

## Results (21 December 2026, final code)

Machine: Intel Core i5-12500H, 16 GB RAM, Windows 11, PostgreSQL 16.15 on the same machine,
Python 3.14.6, psycopg 3.3.9, Flask 3.1.3. Code: `main` at `6a1af98` with the bulk rental
request groups (migration `20261221090000_add_request_groups.sql`); Q-03 itself is unchanged.

| Measurement (200 searches) | Median | 95th percentile | Maximum |
|---|---|---|---|
| Q-03, first page of 50 rows (as the app) | 5.2 ms | 16.0 ms | 19.3 ms |
| Q-03, all matching windows (up to 287) | 5.7 ms | 19.2 ms | 22.0 ms |
| Whole page `GET /items/available` | 143.5 ms | 168.8 ms | 254.5 ms |

A search matched 48 windows in the median case and 287 at most. The slowest page took 0.25 s,
far below the 2 s target. A second run gave the same picture (query median 4.9 ms, slowest
page 0.25 s). The page now also renders the **Together** column of bulk rental; the page
times include it.

### Earlier results (11 December 2026)

| Measurement (200 searches) | Median | 95th percentile | Maximum |
|---|---|---|---|
| Q-03, first page of 50 rows (as the app) | 3.2 ms | 8.6 ms | 16.5 ms |
| Q-03, all matching windows (up to 316) | 3.2 ms | 9.7 ms | 19.4 ms |
| Whole page `GET /items/available` | 96.8 ms | 202.0 ms | 237.6 ms |

A search matched 65 windows in the median case and 316 at most. The slowest page took 0.24 s. The seed script creates no touching windows, so the benchmark was
repeated on a copy in which 300 windows were split into touching pairs (2,713 windows). The
results were similar: the median query took 2.4 ms and the slowest page 0.21 s.

The page shows 50 matching windows per page. Q-03 returns the total number of matches with
`COUNT(*) OVER ()` in the same query, so the page can print "N available windows found" and the
page links without a second query; `LIMIT`/`OFFSET` then pick the requested page. Because the
window aggregate has to see every match, the first page costs about as much as fetching all
rows.

In the plan, PostgreSQL answers the `NOT EXISTS` loan check with a hash anti join, so each
table is read once per search (about 3 ms server time). `range_agg` then joins the touching
windows of each item, which takes well under a millisecond. For a search over all items,
sequential scans are cheaper than the indexes at this size. The indexes serve the single-item
checks (checked with `EXPLAIN`): sending and accepting a request read the item's windows with
an index-only scan on `availability_period_item_id_times_idx` and overlapping requests with
`borrow_request_item_id_times_idx`. The outgoing request list uses
`borrow_request_borrower_id_idx`.

## Reproduce

```bash
# On an empty schema with all migrations:
python -m seeds.accounts
python -m seeds.catalog
python -m seeds.availability_and_requests --reference-date 2026-12-21
python -m seeds.reviews
python -m benchmarks.nfr04_search
```
