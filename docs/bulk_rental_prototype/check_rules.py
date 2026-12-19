"""Check the bulk rental prototype (docs/bulk_rental.md, Sections 3 and 4.1).

Run it only against a scratch database, never against the shared one:

    1. Create an empty database and apply every file of supabase/migrations/ in order.
    2. DATABASE_URL=<scratch URL> DEMO_PASSWORD=<any 8+ characters> python -m seeds.demo_data
    3. psql <scratch URL> -f docs/bulk_rental_prototype/prototype.sql
    4. python docs/bulk_rental_prototype/check_rules.py <scratch URL>

Part 1 tries valid and invalid groups directly in SQL; the deferred trigger must accept or
refuse each one at commit. Part 2 runs two acceptances at the same time whose competing
requests are in one group: locking per listing deadlocks, the lock set of Section 4.1 does not.
The script adds rows dated in 2027 and leaves them in the scratch database.
"""

import sys
import threading

import psycopg
from psycopg.errors import DeadlockDetected

URL = sys.argv[1]
failures = 0


def report(name, passed, detail):
    global failures
    failures += not passed
    print(("PASS" if passed else "FAIL"), name, "->", detail)


def expect(name, action, should_commit):
    try:
        with psycopg.connect(URL) as conn:
            action(conn)
        committed, detail = True, "committed"
    except psycopg.Error as error:
        committed, detail = False, "refused: " + str(error).splitlines()[0]
    report(name, committed == should_commit, detail)


def insert_request(conn, item_id, borrower_id, start_at, end_at, extra=None):
    columns, values = ["item_id", "borrower_id", "start_at", "end_at"], [item_id, borrower_id, start_at, end_at]
    for column, value in (extra or {}).items():
        columns.append(column)
        values.append(value)
    query = (
        f"INSERT INTO public.borrow_request ({', '.join(columns)}) "
        f"VALUES ({', '.join(['%s'] * len(values))}) RETURNING request_id"
    )
    return conn.execute(query, values).fetchone()[0]


def insert_group(conn, items, borrower_id, start_at, end_at, extra=None):
    group_id = conn.execute(
        "INSERT INTO public.request_group DEFAULT VALUES RETURNING group_id"
    ).fetchone()[0]
    request_ids = []
    for item_id in items:
        request_id = insert_request(conn, item_id, borrower_id, start_at, end_at, extra)
        conn.execute("INSERT INTO public.request_group_member VALUES (%s, %s)", (request_id, group_id))
        request_ids.append(request_id)
    return request_ids


with psycopg.connect(URL) as conn:
    owner, item_a, item_b = conn.execute(
        """
        SELECT owner_id, (array_agg(item_id ORDER BY item_id))[1], (array_agg(item_id ORDER BY item_id))[2]
        FROM public.item GROUP BY owner_id HAVING count(*) >= 2 ORDER BY owner_id LIMIT 1
        """
    ).fetchone()
    other_owner_item = conn.execute(
        "SELECT item_id FROM public.item WHERE owner_id <> %s ORDER BY item_id LIMIT 1", (owner,)
    ).fetchone()[0]
    borrowers = [row[0] for row in conn.execute(
        "SELECT account_id FROM public.account WHERE account_id <> %s AND is_active ORDER BY account_id LIMIT 3",
        (owner,),
    )]
borrower, second_borrower, third_borrower = borrowers

# ------------------------------------------------------------------ part 1: group rules
print("Part 1: group rules (Section 3)")
state = {}


def valid_group(conn):
    state["members"] = insert_group(conn, [item_a, item_b], borrower, "2027-03-01 10:00+03", "2027-03-01 12:00+03")


expect("A  valid group of two listings", valid_group, True)
expect("B  withdraw one member alone", lambda conn: conn.execute(
    "UPDATE public.borrow_request SET status = 'withdrawn' WHERE request_id = %s", (state["members"][0],)
), False)
expect("C  group of one request", lambda conn: insert_group(
    conn, [item_a], borrower, "2027-03-02 10:00+03", "2027-03-02 11:00+03"
), False)
expect("D  listings of two owners", lambda conn: insert_group(
    conn, [item_a, other_owner_item], borrower, "2027-03-03 10:00+03", "2027-03-03 11:00+03"
), False)


def different_periods(conn):
    group_id = conn.execute("INSERT INTO public.request_group DEFAULT VALUES RETURNING group_id").fetchone()[0]
    for item_id, start_at in ((item_a, "2027-03-04 10:00+03"), (item_b, "2027-03-04 11:00+03")):
        request_id = insert_request(conn, item_id, borrower, start_at, "2027-03-04 13:00+03")
        conn.execute("INSERT INTO public.request_group_member VALUES (%s, %s)", (request_id, group_id))


expect("E  different time periods", different_periods, False)
expect("F  empty group", lambda conn: conn.execute("INSERT INTO public.request_group DEFAULT VALUES"), False)
expect("G  delete a membership row", lambda conn: conn.execute(
    "DELETE FROM public.request_group_member WHERE request_id = %s", (state["members"][0],)
), False)


def add_later(conn):
    request_id = insert_request(conn, item_a, second_borrower, "2027-03-01 10:00+03", "2027-03-01 12:00+03")
    group_id = conn.execute(
        "SELECT group_id FROM public.request_group_member WHERE request_id = %s", (state["members"][0],)
    ).fetchone()[0]
    conn.execute("INSERT INTO public.request_group_member VALUES (%s, %s)", (request_id, group_id))


expect("H  add another borrower's request later", add_later, False)
expect("I  same listing twice", lambda conn: insert_group(
    conn, [item_a, item_a], borrower, "2027-03-06 10:00+03", "2027-03-06 12:00+03"
), False)
expect("J  reject both members together", lambda conn: conn.execute(
    "UPDATE public.borrow_request SET status = 'rejected', decided_at = statement_timestamp() "
    "WHERE request_id = ANY(%s)", (state["members"],)
), True)
expect("K  second group", lambda conn: insert_group(
    conn, [item_a, item_b], borrower, "2027-03-05 10:00+03", "2027-03-05 12:00+03"
), True)
expect("L  account-closing style withdrawal of all own pending requests", lambda conn: conn.execute(
    "UPDATE public.borrow_request SET status = 'withdrawn' WHERE borrower_id = %s AND status = 'pending'",
    (borrower,),
), True)
expect("M  seed-style historical group", lambda conn: insert_group(
    conn, [item_a, item_b], borrower, "2026-11-01 10:00+03", "2026-11-01 12:00+03",
    {"status": "rejected", "created_at": "2026-10-30 09:00+03", "decided_at": "2026-10-30 09:15+03"},
), True)

# ------------------------------------------------------------------ part 2: locking
print("Part 2: two acceptances at the same time (Section 4.1)")

LOCK_SET = """
WITH decided AS (
    SELECT unnest(%(decided_ids)s::bigint[]) AS request_id
), competing AS (
    SELECT other.request_id
    FROM public.borrow_request AS accepted
    JOIN public.borrow_request AS other
        ON other.item_id = accepted.item_id
        AND other.start_at < accepted.end_at AND other.end_at > accepted.start_at
    WHERE accepted.request_id IN (SELECT request_id FROM decided)
        AND %(is_acceptance)s
        AND other.status = 'pending'
        AND other.request_id NOT IN (SELECT request_id FROM decided)
), lock_set AS (
    SELECT request_id FROM decided
    UNION
    SELECT request_id FROM competing
    UNION
    SELECT partner.request_id
    FROM competing AS c
    JOIN public.request_group_member AS m ON m.request_id = c.request_id
    JOIN public.request_group_member AS partner ON partner.group_id = m.group_id
)
SELECT br.request_id, br.borrower_id, br.status, gm.group_id
FROM public.borrow_request AS br
LEFT JOIN public.request_group_member AS gm ON gm.request_id = br.request_id
WHERE br.request_id IN (SELECT request_id FROM lock_set)
ORDER BY br.request_id
FOR UPDATE OF br
"""


def setup_race(day):
    """A pending group for listings A and B, and one single request for each listing that
    overlaps the group's period, sent by two other borrowers."""
    start_at, end_at = f"2027-04-{day:02d} 10:00+03", f"2027-04-{day:02d} 12:00+03"
    with psycopg.connect(URL) as conn:
        group = insert_group(conn, [item_a, item_b], third_borrower, start_at, end_at)
        single_a = insert_request(conn, item_a, borrower, start_at, end_at)
        single_b = insert_request(conn, item_b, second_borrower, start_at, end_at)
    return group, single_a, single_b


def accept_per_listing(item_id, request_id, barrier, outcome):
    """The rejected design: lock the listing's competing requests, then their group partners."""
    try:
        with psycopg.connect(URL) as conn:
            conn.execute("SET lock_timeout = '10s'")
            conn.execute("SELECT 1 FROM public.item WHERE item_id = %s FOR UPDATE", (item_id,))
            competing = [row[0] for row in conn.execute(
                """
                SELECT request_id FROM public.borrow_request
                WHERE item_id = %s AND request_id <> %s AND status = 'pending'
                    AND start_at < (SELECT end_at FROM public.borrow_request WHERE request_id = %s)
                    AND end_at > (SELECT start_at FROM public.borrow_request WHERE request_id = %s)
                ORDER BY request_id FOR UPDATE
                """,
                (item_id, request_id, request_id, request_id),
            )]
            barrier.wait(timeout=10)
            partners = [row[0] for row in conn.execute(
                """
                SELECT br.request_id FROM public.borrow_request AS br
                JOIN public.request_group_member AS partner ON partner.request_id = br.request_id
                JOIN public.request_group_member AS m ON m.group_id = partner.group_id
                WHERE m.request_id = ANY(%s)
                ORDER BY br.request_id FOR UPDATE OF br
                """,
                (competing,),
            )]
            conn.execute(
                "UPDATE public.borrow_request SET status = 'accepted', decided_at = statement_timestamp() "
                "WHERE request_id = %s", (request_id,),
            )
            conn.execute(
                "UPDATE public.borrow_request SET status = 'rejected', decided_at = statement_timestamp() "
                "WHERE request_id = ANY(%s) AND status = 'pending'", (sorted(set(competing + partners)),),
            )
        outcome[request_id] = "committed"
    except DeadlockDetected:
        outcome[request_id] = "deadlock"
    except Exception as error:  # noqa: BLE001 - reported below
        outcome[request_id] = f"error: {error}"


def accept_with_lock_set(item_id, request_id, barrier, outcome):
    """The proposed design: one lock set, locked in one request_id-ordered statement."""
    try:
        with psycopg.connect(URL) as conn:
            conn.execute("SET lock_timeout = '10s'")
            conn.execute("SELECT 1 FROM public.item WHERE item_id = %s FOR UPDATE", (item_id,))
            barrier.wait(timeout=10)
            rows = conn.execute(LOCK_SET, {"decided_ids": [request_id], "is_acceptance": True}).fetchall()
            statuses = {row[0]: row[2] for row in rows}
            if statuses[request_id] != "pending":
                raise RuntimeError("the accepted request is no longer pending")
            still_pending = [rid for rid, status in statuses.items() if rid != request_id and status == "pending"]
            decided_at = conn.execute("SELECT statement_timestamp()").fetchone()[0]
            conn.execute(
                "UPDATE public.borrow_request SET status = 'accepted', decided_at = %s WHERE request_id = %s",
                (decided_at, request_id),
            )
            conn.execute(
                "UPDATE public.borrow_request SET status = 'rejected', decided_at = %s "
                "WHERE request_id = ANY(%s)", (decided_at, still_pending),
            )
        outcome[request_id] = "committed"
    except DeadlockDetected:
        outcome[request_id] = "deadlock"
    except Exception as error:  # noqa: BLE001 - reported below
        outcome[request_id] = f"error: {error}"


def race(worker, day):
    group, single_a, single_b = setup_race(day)
    barrier, outcome = threading.Barrier(2), {}
    threads = [
        threading.Thread(target=worker, args=(item_a, single_a, barrier, outcome)),
        threading.Thread(target=worker, args=(item_b, single_b, barrier, outcome)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    with psycopg.connect(URL) as conn:
        final = dict(conn.execute(
            "SELECT request_id, status FROM public.borrow_request WHERE request_id = ANY(%s)",
            (group + [single_a, single_b],),
        ).fetchall())
    return group, single_a, single_b, outcome, final


group, single_a, single_b, outcome, final = race(accept_per_listing, 1)
report(
    "N  locking per listing (rejected design) deadlocks",
    "deadlock" in outcome.values(),
    f"transactions: {sorted(outcome.values())}",
)

group, single_a, single_b, outcome, final = race(accept_with_lock_set, 2)
report(
    "O  one lock set (proposed design) finishes without a deadlock",
    sorted(outcome.values()) == ["committed", "committed"]
    and final[single_a] == final[single_b] == "accepted"
    and all(final[request_id] == "rejected" for request_id in group),
    f"transactions: {sorted(outcome.values())}; group: {[final[r] for r in group]}; "
    f"single requests: {final[single_a]}, {final[single_b]}",
)

print(f"{failures} failure(s)")
sys.exit(1 if failures else 0)
