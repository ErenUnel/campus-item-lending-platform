"""Sample data for availability_period and borrow_request (Milestone 2, Section 7).

Run after account, category and item rows exist:

    python -m seeds.availability_and_requests [--requests 10000] [--seed 302]

The script is repeatable: the random seed is fixed and every timestamp is relative to the
reference date (today in Europe/Istanbul unless --reference-date is given). It refuses to run
when borrow_request or availability_period already has rows. All rows are inserted with
parameterized raw SQL in one transaction.

Requests are replayed in the order they were sent, with the same rules as the application:
the borrower is never the owner, the time range lies inside one availability window, and a
request is accepted only if its half-open interval [start_at, end_at) does not overlap another
accepted booking of the item and the item has no overdue loan at decision time. Accepting a
request opens its loan, so accepted requests also get the rows that the acceptance and the
later handovers write (loan, loan_event and notification), with statuses and timestamps that
match the request window.
"""

import argparse
import os
import random
import sys
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row


ISTANBUL = ZoneInfo("Europe/Istanbul")
WINDOW_HORIZON_PAST = 120   # windows start at most this many days before the reference date
WINDOW_HORIZON_FUTURE = 150  # ... and end at most this many days after it


def local_dt(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), tzinfo=ISTANBUL)


class Seeder:
    def __init__(self, connection, rng, today, now):
        self.connection = connection
        self.rng = rng
        self.today = today
        self.now = now
        self.loans = []          # dicts: request index, status and timestamps
        self.events = []         # (request index, actor_id, to_status, occurred_at)
        self.notifications = []  # (recipient_id, request index, kind, created_at)

    # ------------------------------------------------------------------ input rows
    def load_items_and_borrowers(self):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT i.item_id, i.owner_id, i.is_listed AND owner.is_active AND c.is_active
                           AS requestable
                FROM public.item AS i
                JOIN public.account AS owner ON owner.account_id = i.owner_id
                JOIN public.category AS c ON c.category_id = i.category_id
                ORDER BY i.item_id
                """
            )
            items = cursor.fetchall()
            cursor.execute(
                """
                SELECT account_id
                FROM public.account
                WHERE is_active AND role = 'student'
                ORDER BY account_id
                """
            )
            borrowers = [row["account_id"] for row in cursor.fetchall()]
        return items, borrowers

    # ------------------------------------------------------------------ availability_period
    def make_windows(self, items):
        """Non-overlapping TIMESTAMPTZ windows per item (multi-day + split daily hours)."""
        windows = {}
        first_day = self.today - timedelta(days=WINDOW_HORIZON_PAST)
        last_day = self.today + timedelta(days=WINDOW_HORIZON_FUTURE)
        for item in items:
            if self.rng.random() < 0.08:
                continue  # listed without availability yet
            item_windows = []
            cursor = first_day + timedelta(days=self.rng.randint(0, 40))
            for _ in range(self.rng.choice((1, 2, 2, 3, 3))):
                start_day = cursor
                end_day = start_day + timedelta(days=self.rng.randint(20, 75))
                if end_day > last_day:
                    break
                start_hour = self.rng.choice((8, 9, 10))
                end_hour = self.rng.choice((17, 18, 20))
                item_windows.append((
                    local_dt(start_day, start_hour, 0),
                    local_dt(end_day, end_hour, 0),
                ))
                cursor = end_day + timedelta(days=self.rng.randint(3, 30))

            # Add two separate same-day slots on a later free day for ~25% of items.
            if cursor + timedelta(days=2) <= last_day and self.rng.random() < 0.25:
                slot_day = cursor
                item_windows.append((local_dt(slot_day, 9, 0), local_dt(slot_day, 12, 0)))
                item_windows.append((local_dt(slot_day, 14, 0), local_dt(slot_day, 17, 30)))

            if item_windows:
                windows[item["item_id"]] = item_windows
        return windows

    # ------------------------------------------------------------------ borrow_request
    def make_requests(self, items, borrowers, windows, count):
        requestable = [i for i in items if i["requestable"] and i["item_id"] in windows]
        if not requestable or len(borrowers) < 2:
            raise SystemExit("Need listed items with active owners and at least two active students.")

        requests = []
        while len(requests) < count:
            item = self.rng.choice(requestable)
            win_start, win_end = self.rng.choice(windows[item["item_id"]])
            total_minutes = int((win_end - win_start).total_seconds() // 60)
            if total_minutes < 60:
                continue

            if total_minutes <= 12 * 60:
                # Short same-day window: pick a 1-3 hour slot aligned to 15-minute steps.
                max_dur = min(180, total_minutes)
                dur_mins = self.rng.choice([m for m in (60, 90, 120, 180) if m <= max_dur])
                offset_steps = (total_minutes - dur_mins) // 15
                start_at = win_start + timedelta(minutes=15 * self.rng.randint(0, offset_steps))
                end_at = start_at + timedelta(minutes=dur_mins)
            elif self.rng.random() < 0.35:
                # Hourly same-day request inside a wider window.
                max_day_offset = max(0, (win_end.date() - win_start.date()).days - 1)
                day = win_start.date() + timedelta(days=self.rng.randint(0, max_day_offset))
                start_hour = self.rng.randint(9, 15)
                start_min = self.rng.choice((0, 15, 30, 45))
                dur_hours = self.rng.randint(1, 4)
                start_at = local_dt(day, start_hour, start_min)
                end_at = start_at + timedelta(hours=dur_hours)
                if start_at < win_start or end_at > win_end:
                    continue
            else:
                # Multi-day request inside the window.
                win_days = max(1, (win_end.date() - win_start.date()).days)
                length_days = self.rng.randint(1, min(9, win_days))
                day_offset = self.rng.randint(0, max(0, win_days - length_days))
                start_day = win_start.date() + timedelta(days=day_offset)
                end_day = start_day + timedelta(days=length_days)
                start_at = max(win_start, local_dt(start_day, self.rng.choice((9, 10, 11)), 0))
                end_at = min(win_end, local_dt(end_day, self.rng.choice((16, 17, 18)), 0))
                if end_at <= start_at:
                    continue

            borrower_id = self.rng.choice(borrowers)
            if borrower_id == item["owner_id"]:
                continue

            # Sent 1-21 days before start_at, never in the future.
            created_at = start_at - timedelta(
                days=self.rng.randint(1, 21), minutes=self.rng.randint(0, 12 * 60)
            )
            if created_at >= self.now:
                created_at = self.now - timedelta(minutes=self.rng.randint(5, 7 * 24 * 60))
                if created_at >= start_at:
                    continue
            requests.append({
                "item_id": item["item_id"],
                "owner_id": item["owner_id"],
                "borrower_id": borrower_id,
                "start_at": start_at,
                "end_at": end_at,
                "created_at": created_at,
                "status": "pending",
                "decided_at": None,
            })
        requests.sort(key=lambda r: r["created_at"])
        return requests

    def decide_requests(self, requests):
        """Replay the owners' decisions in decision-time order with the acceptance rules."""
        decisions = []
        by_item = {}
        for index, req in enumerate(requests):
            by_item.setdefault(req["item_id"], []).append(index)
            roll = self.rng.random()
            if roll < 0.08:
                req["status"] = "withdrawn"
                continue
            latest = min(req["start_at"], self.now)
            decided_at = req["created_at"] + timedelta(minutes=self.rng.randint(10, 36 * 60))
            if decided_at > latest:
                continue  # the owner has not answered (yet): stays pending
            decisions.append((decided_at, index, "reject" if roll < 0.18 else "accept"))

        booked = {}  # item_id -> list of (start_at, end_at) of accepted bookings
        for decided_at, index, decision in sorted(decisions):
            req = requests[index]
            if req["status"] != "pending":
                continue  # already rejected together with a competing acceptance
            req["decided_at"] = decided_at
            item_bookings = booked.setdefault(req["item_id"], [])
            if decision == "reject" or any(
                s < req["end_at"] and e > req["start_at"] for s, e in item_bookings
            ):
                req["status"] = "rejected"
                continue

            req["status"] = "accepted"
            item_bookings.append((req["start_at"], req["end_at"]))
            # The acceptance rejects the other pending requests of the item that overlap it.
            for other in by_item[req["item_id"]]:
                competing = requests[other]
                if (other != index and competing["status"] == "pending"
                        and competing["created_at"] < decided_at
                        and competing["start_at"] < req["end_at"]
                        and competing["end_at"] > req["start_at"]):
                    competing["status"] = "rejected"
                    competing["decided_at"] = decided_at
            self.replay_loan(index, req)

    def make_overdue(self, requests, share=0.15):
        """Turn some recently finished loans into overdue ones (not returned or not confirmed).

        Only the item's last picked-up loan qualifies, and only if no request of the item was
        accepted after its due time: an overdue loan blocks later pickups and acceptances."""
        loans_by_item = {}
        for loan in self.loans:
            loans_by_item.setdefault(requests[loan["index"]]["item_id"], []).append(loan)
        for item_loans in loans_by_item.values():
            picked = [l for l in item_loans if l["picked_up_at"]]
            if not picked:
                continue
            last = max(picked, key=lambda l: requests[l["index"]]["start_at"])
            req = requests[last["index"]]
            if (last["status"] != "completed"
                    or not (self.now - timedelta(days=30) <= req["end_at"] < self.now)
                    or any(
                        requests[l["index"]]["decided_at"] > req["end_at"]
                        or (l["picked_up_at"] and l["picked_up_at"] > req["end_at"])
                        for l in item_loans if l is not last
                    )
                    or self.rng.random() >= share):
                continue

            index = last["index"]
            self.events = [e for e in self.events
                           if not (e[0] == index and e[2] in ("return_reported", "completed"))]
            self.notifications = [n for n in self.notifications
                                  if not (n[1] == index and n[2] in ("return_reported", "returned"))]
            last.update(status="active", return_reported_at=None, completed_at=None)
            if self.rng.random() < 0.3:
                reported_at = min(
                    self.now - timedelta(minutes=5),
                    max(req["end_at"] - timedelta(minutes=15), last["picked_up_at"] + timedelta(minutes=15)),
                )
                if reported_at >= last["picked_up_at"]:
                    self.transition(last, index, req["borrower_id"], req["owner_id"],
                                    "return_reported", "return_reported", reported_at)

    # ------------------------------------------------------------------ loan replay
    def replay_loan(self, index, req):
        """Add the loan with its events and notifications, following the request time range."""
        owner, borrower = req["owner_id"], req["borrower_id"]
        accepted_at = req["decided_at"]
        loan = {"index": index, "status": "awaiting_pickup", "picked_up_at": None,
                "return_reported_at": None, "completed_at": None}
        self.loans.append(loan)
        self.event(index, owner, "awaiting_pickup", accepted_at)
        self.notify(borrower, index, "accepted", accepted_at)

        roll = self.rng.random()
        start_at, end_at = req["start_at"], req["end_at"]
        if roll < 0.06:
            latest = min(start_at, self.now)
            if latest > accepted_at:
                actor = self.rng.choice((owner, borrower))
                cancelled_at = accepted_at + (latest - accepted_at) * self.rng.random()
                self.transition(loan, index, actor, owner if actor == borrower else borrower,
                                "cancelled", "cancelled", cancelled_at)
            return
        if start_at > self.now:
            return  # booked for the future: awaiting pickup

        window_span = end_at - start_at
        pickup_delay = min(timedelta(minutes=self.rng.randint(5, 90)), window_span / 3)
        picked_up_at = max(start_at + pickup_delay, accepted_at + timedelta(minutes=5))
        if roll < 0.08 and end_at <= self.now:
            return  # never picked up: shown as expired
        if picked_up_at >= end_at or picked_up_at >= self.now:
            return  # pickup not done yet
        self.transition(loan, index, owner, borrower, "active", "pickup", picked_up_at)

        if end_at >= self.now:
            if self.rng.random() < 0.25:
                reported_at = picked_up_at + (self.now - picked_up_at) * self.rng.random()
                self.transition(loan, index, borrower, owner, "return_reported",
                                "return_reported", reported_at)
            return

        # Finished: returned before or around due time and confirmed shortly after.
        remaining = max(timedelta(minutes=10), end_at - picked_up_at)
        reported_at = picked_up_at + remaining * self.rng.uniform(0.5, 0.95)
        completed_at = min(
            self.now - timedelta(minutes=1),
            reported_at + timedelta(minutes=self.rng.randint(5, 120)),
        )
        if completed_at < reported_at:
            completed_at = reported_at
        if self.rng.random() < 0.2:
            self.transition(loan, index, owner, borrower, "completed", "returned", completed_at)
        else:
            self.transition(loan, index, borrower, owner, "return_reported", "return_reported",
                            reported_at)
            self.transition(loan, index, owner, borrower, "completed", "returned", completed_at)

    def transition(self, loan, index, actor, recipient, status, kind, occurred_at):
        loan["status"] = status
        if status == "active":
            loan["picked_up_at"] = occurred_at
        elif status == "return_reported":
            loan["return_reported_at"] = occurred_at
        elif status == "completed":
            loan["completed_at"] = occurred_at
            loan["return_reported_at"] = loan["return_reported_at"] or occurred_at
        self.event(index, actor, status, occurred_at)
        self.notify(recipient, index, kind, occurred_at)

    def event(self, index, actor, status, occurred_at):
        self.events.append((index, actor, status, occurred_at))

    def notify(self, recipient, index, kind, created_at):
        self.notifications.append((recipient, index, kind, created_at))

    def add_rejection_notifications(self, requests):
        for index, req in enumerate(requests):
            if req["status"] == "rejected":
                self.notify(req["borrower_id"], index, "rejected", req["decided_at"])

    # ------------------------------------------------------------------ insert
    def insert(self, windows, requests):
        with self.connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO public.availability_period (item_id, start_at, end_at)
                VALUES (%s, %s, %s)
                """,
                [(item_id, s, e) for item_id, item_windows in windows.items() for s, e in item_windows],
            )

            cursor.executemany(
                """
                INSERT INTO public.borrow_request
                    (item_id, borrower_id, start_at, end_at, status, created_at, decided_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING request_id
                """,
                [(r["item_id"], r["borrower_id"], r["start_at"], r["end_at"], r["status"],
                  r["created_at"], r["decided_at"]) for r in requests],
                returning=True,
            )
            request_ids = self._returned_ids(cursor)

            cursor.executemany(
                """
                INSERT INTO public.loan (request_id, status, picked_up_at, return_reported_at, completed_at)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING loan_id
                """,
                [(request_ids[l["index"]], l["status"], l["picked_up_at"],
                  l["return_reported_at"], l["completed_at"]) for l in self.loans],
                returning=True,
            )
            loan_ids = dict(zip((l["index"] for l in self.loans), self._returned_ids(cursor)))

            cursor.executemany(
                """
                INSERT INTO public.loan_event (loan_id, actor_id, to_status, occurred_at)
                VALUES (%s, %s, %s, %s)
                """,
                [(loan_ids[index], actor, status, at)
                 for index, actor, status, at in sorted(self.events, key=lambda e: e[3])],
            )

            cursor.executemany(
                """
                INSERT INTO public.notification (recipient_id, request_id, kind, created_at, read_at)
                VALUES (%s, %s, %s, %s, %s)
                """,
                [(recipient, request_ids[index], kind, at, self._read_at(at))
                 for recipient, index, kind, at in sorted(self.notifications, key=lambda n: n[3])],
            )

    def _read_at(self, created_at):
        """Older notifications are mostly read; recent ones are mostly unread."""
        age = self.now - created_at
        if age < timedelta(days=2) or self.rng.random() < 0.2:
            return None
        return created_at + min(age, timedelta(days=2)) * self.rng.random()

    @staticmethod
    def _returned_ids(cursor):
        ids = []
        while True:
            ids.append(cursor.fetchone()[0])
            if not cursor.nextset():
                return ids


# ---------------------------------------------------------------------- checks
_VALIDATION_QUERIES = {
    "requests by the item's owner": """
        SELECT COUNT(*) FROM public.borrow_request AS br
        JOIN public.item AS i ON i.item_id = br.item_id
        WHERE br.borrower_id = i.owner_id
    """,
    "accepted requests without exactly one loan": """
        SELECT COUNT(*) FROM public.borrow_request AS br
        LEFT JOIN public.loan AS l ON l.request_id = br.request_id
        WHERE (br.status = 'accepted') <> (l.loan_id IS NOT NULL)
    """,
    "loans outside every availability window": """
        SELECT COUNT(*) FROM public.loan AS l
        JOIN public.borrow_request AS br ON br.request_id = l.request_id
        WHERE NOT EXISTS (
            SELECT 1 FROM public.availability_period AS ap
            WHERE ap.item_id = br.item_id
                AND ap.start_at <= br.start_at AND ap.end_at >= br.end_at
        )
    """,
    "overlapping accepted bookings of one item": """
        SELECT COUNT(*) FROM public.borrow_request AS a
        JOIN public.borrow_request AS b
            ON b.item_id = a.item_id AND b.request_id > a.request_id
        WHERE a.status = 'accepted' AND b.status = 'accepted'
            AND a.start_at < b.end_at AND a.end_at > b.start_at
    """,
    # Sent before the acceptance, so the acceptance should have rejected it.
    "pending requests left behind by an overlapping acceptance": """
        SELECT COUNT(*) FROM public.borrow_request AS p
        JOIN public.borrow_request AS a
            ON a.item_id = p.item_id AND a.status = 'accepted'
        WHERE p.status = 'pending' AND p.created_at < a.decided_at
            AND a.start_at < p.end_at AND a.end_at > p.start_at
    """,
    "overdue items with a later pickup or acceptance": """
        SELECT COUNT(*) FROM public.loan AS overdue
        JOIN public.borrow_request AS o ON o.request_id = overdue.request_id
        JOIN public.borrow_request AS later ON later.item_id = o.item_id
            AND later.request_id <> o.request_id AND later.status = 'accepted'
        JOIN public.loan AS l ON l.request_id = later.request_id
        WHERE overdue.status IN ('active', 'return_reported')
            AND o.end_at < statement_timestamp()
            AND (later.decided_at > o.end_at OR l.picked_up_at > o.end_at)
    """,
    "loans without a first event": """
        SELECT COUNT(*) FROM public.loan AS l
        WHERE NOT EXISTS (
            SELECT 1 FROM public.loan_event AS e
            WHERE e.loan_id = l.loan_id AND e.to_status = 'awaiting_pickup'
        )
    """,
}


def validate(connection):
    problems = 0
    with connection.cursor() as cursor:
        for label, query in _VALIDATION_QUERIES.items():
            cursor.execute(query)
            count = cursor.fetchone()[0]
            problems += count
            print(f"  check {'OK  ' if count == 0 else 'FAIL'} {label}: {count}")
    return problems


def print_counts(connection):
    with connection.cursor() as cursor:
        for table in ("availability_period", "borrow_request", "loan", "loan_event", "notification"):
            cursor.execute(f"SELECT COUNT(*) FROM public.{table}")  # fixed table names
            print(f"  {table}: {cursor.fetchone()[0]}")
        cursor.execute(
            "SELECT status, COUNT(*) FROM public.borrow_request GROUP BY status ORDER BY status"
        )
        print("  requests by status:", dict(cursor.fetchall()))
        cursor.execute("SELECT status, COUNT(*) FROM public.loan GROUP BY status ORDER BY status")
        print("  loans by status:", dict(cursor.fetchall()))


# ---------------------------------------------------------------------- main
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--requests", type=int, default=10_000, help="number of borrow requests")
    parser.add_argument("--seed", type=int, default=302, help="random seed")
    parser.add_argument("--reference-date", type=date.fromisoformat,
                        help="day treated as today (YYYY-MM-DD); default: today in Istanbul")
    args = parser.parse_args(argv)

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        sys.exit("Set DATABASE_URL first (see .env.example).")

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT (SELECT COUNT(*) FROM public.borrow_request)
                     + (SELECT COUNT(*) FROM public.availability_period),
                       statement_timestamp()
                """
            )
            existing, now = cursor.fetchone()
        if existing:
            sys.exit("borrow_request or availability_period already has rows; seed an empty database.")

        now = now.astimezone(ISTANBUL)
        today = args.reference_date or now.date()
        if args.reference_date:
            now = local_dt(today, 12)
        seeder = Seeder(connection, random.Random(args.seed), today, now)

        items, borrowers = seeder.load_items_and_borrowers()
        windows = seeder.make_windows(items)
        requests = seeder.make_requests(items, borrowers, windows, args.requests)
        seeder.decide_requests(requests)
        seeder.make_overdue(requests)
        seeder.add_rejection_notifications(requests)
        seeder.insert(windows, requests)

        print(f"Seeded with reference date {today} and seed {args.seed}:")
        print_counts(connection)
        if validate(connection):
            connection.rollback()
            sys.exit("Validation failed; nothing was committed.")
    print("Committed.")


if __name__ == "__main__":
    main()
