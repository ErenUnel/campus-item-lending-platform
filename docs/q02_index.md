# Q-02 index on `borrow_request.created_at`

Q-02 (`sql/queries/q02_category_demand.sql`) counts the requests sent between two Istanbul
dates. Its filter is a range on `borrow_request.created_at`:

```sql
WHERE created_at >= (%(start_date)s::date::timestamp AT TIME ZONE 'Europe/Istanbul')
  AND created_at <  ((%(end_date)s::date + 1)::timestamp AT TIME ZONE 'Europe/Istanbul')
```

No index covered `created_at`, so PostgreSQL read the whole table for every report.
Migration `20261221130000_add_borrow_request_created_at_index.sql` adds a B-tree index on it.

## Measurement

A copy of the test database with all migrations, extended with 200 accounts, 2,000 listed
items in 8 categories and 200,000 requests spread over about 18 months (one every 4 minutes).
Each range ran 7 times with `EXPLAIN ANALYZE`; the table shows the median execution time.

| Date range | Without index | With index | Plan for `borrow_request` with index |
|---|---|---|---|
| 1 week | 25.6 ms | 2.1 ms | Index Scan using `borrow_request_created_at_idx` |
| 1 month | 13.4 ms | 3.8 ms | Index Scan using `borrow_request_created_at_idx` |
| All requests (2 years) | 32.6 ms | 33.0 ms | Parallel Seq Scan |

For short ranges, which is how the admin report is normally used, the query is about 4 to 12
times faster. When the range covers almost every request, PostgreSQL still chooses the
sequential scan: reading the whole table is cheaper than following the index for every row,
so the index does not make that case slower.

A covering index `(created_at) INCLUDE (item_id, status)` was also tried. It saved only a
fraction of a millisecond more (1 week 2.0 ms, 1 month 3.1 ms), so the plain index was kept:
it is smaller and every insert into `borrow_request` has to maintain it.
