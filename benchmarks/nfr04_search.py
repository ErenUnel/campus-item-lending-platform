"""NFR-04: measure the date-range search (Q-03) on the benchmark workload.

Run on a database seeded with the Milestone 1 workload (about 1,000 items, 10,000 requests and
5,000 loans; see seeds/availability_and_requests.py):

    python -m benchmarks.nfr04_search [--searches 200] [--seed 4]

For random searches by one signed-in user (random dates in the next 120 days, 1-10 days long,
sometimes with a category or keyword) it measures
  * the query alone: Q-03 executed and fetched through psycopg, as the application runs it
    (first page of 50 rows) and without the row limit (every matching item), and
  * the whole page: GET /items/available through the Flask app (connection, query, template).
It prints the timing summary and one EXPLAIN ANALYZE plan. Target: every search under 2 s.
"""

import argparse
import os
import platform
import random
import statistics
import sys
import time
from datetime import timedelta

import psycopg
from psycopg.rows import dict_row

from app import create_app
from repositories.availability import _AVAILABLE_ITEMS_QUERY
from services.availability import SEARCH_RESULT_LIMIT, keyword_pattern

TARGET_SECONDS = 2.0
KEYWORDS = ["calculator", "racket", "textbook", "tent", "kit", "camera"]


def summary(label, seconds):
    ordered = sorted(seconds)
    p95 = ordered[max(0, round(0.95 * len(ordered)) - 1)]
    print(
        f"  {label:<38} n={len(ordered):<4} median={statistics.median(ordered) * 1000:7.1f} ms"
        f"  p95={p95 * 1000:7.1f} ms  max={ordered[-1] * 1000:7.1f} ms"
        f"  {'OK' if ordered[-1] < TARGET_SECONDS else 'ABOVE 2 s'}"
    )


def make_searches(cursor, rng, count):
    cursor.execute("SELECT (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date AS today")
    today = cursor.fetchone()["today"]
    cursor.execute("SELECT account_id FROM public.account WHERE is_active AND role = 'student'")
    viewers = [row["account_id"] for row in cursor.fetchall()]
    cursor.execute("SELECT category_id FROM public.category WHERE is_active")
    categories = [row["category_id"] for row in cursor.fetchall()]
    searches = []
    for _ in range(count):
        start = today + timedelta(days=rng.randint(0, 120))
        searches.append({
            "viewer_id": rng.choice(viewers),
            "start_date": start,
            "end_date": start + timedelta(days=rng.randint(0, 9)),
            "category_id": rng.choice(categories) if rng.random() < 0.25 else None,
            "keyword": rng.choice(KEYWORDS) if rng.random() < 0.2 else None,
        })
    return searches


def run_query(cursor, search, row_limit):
    params = {
        "viewer_id": search["viewer_id"],
        "start_date": search["start_date"],
        "end_date": search["end_date"],
        "category_id": search["category_id"],
        "item_id": None,
        "keyword_pattern": keyword_pattern(search["keyword"]),
        "row_limit": row_limit,
        "row_offset": 0,
    }
    started = time.perf_counter()
    cursor.execute(_AVAILABLE_ITEMS_QUERY, params)
    rows = cursor.fetchall()
    return time.perf_counter() - started, len(rows), params


def main(argv=None):
    parser = argparse.ArgumentParser(description="NFR-04 date-range search benchmark")
    parser.add_argument("--searches", type=int, default=200)
    parser.add_argument("--seed", type=int, default=4)
    args = parser.parse_args(argv)

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        sys.exit("Set DATABASE_URL first (see .env.example).")

    rng = random.Random(args.seed)
    with psycopg.connect(database_url) as connection, connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute("SELECT version() AS version")
        print("Machine:", platform.platform(), "|", platform.processor() or platform.machine(),
              "| Python", platform.python_version())
        print("Database:", cursor.fetchone()["version"])
        for table in ("item", "availability_period", "borrow_request", "loan"):
            cursor.execute(f"SELECT COUNT(*) AS n FROM public.{table}")  # fixed table names
            print(f"  {table}: {cursor.fetchone()['n']} rows")

        searches = make_searches(cursor, rng, args.searches)
        for search in searches[:5]:  # warm-up (connection, plan and buffer caches)
            run_query(cursor, search, SEARCH_RESULT_LIMIT)

        print(f"Q-03 timings over {len(searches)} random searches:")
        limited, full, matches = [], [], []
        for search in searches:
            seconds, _, _ = run_query(cursor, search, SEARCH_RESULT_LIMIT)
            limited.append(seconds)
            seconds, count, _ = run_query(cursor, search, 1_000_000)
            full.append(seconds)
            matches.append(count)
        summary(f"query, first {SEARCH_RESULT_LIMIT} rows (as the app)", limited)
        summary("query, all matching rows", full)
        print(f"  matching items per search: median {statistics.median(matches)}, max {max(matches)}")

        _, _, params = run_query(cursor, searches[0], SEARCH_RESULT_LIMIT)
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS) " + _AVAILABLE_ITEMS_QUERY, params)
        plan = [row["QUERY PLAN"] for row in cursor.fetchall()]

    app = create_app({"DATABASE_URL": database_url, "SECRET_KEY": "benchmark", "TESTING": True})
    page_times = []
    for search in searches:
        client = app.test_client()
        with client.session_transaction() as session:
            session["account_id"] = search["viewer_id"]
        query = {
            "start_date": search["start_date"].isoformat(),
            "end_date": search["end_date"].isoformat(),
            "category_id": search["category_id"] or "",
            "q": search["keyword"] or "",
        }
        started = time.perf_counter()
        response = client.get("/items/available", query_string=query)
        page_times.append(time.perf_counter() - started)
        if response.status_code != 200:
            sys.exit(f"Search page returned {response.status_code} for {query}")
    summary("whole page GET /items/available", page_times)

    print("EXPLAIN ANALYZE of the first search:")
    for line in plan:
        print("   ", line)


if __name__ == "__main__":
    main()
