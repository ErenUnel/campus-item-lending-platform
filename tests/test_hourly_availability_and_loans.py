import os
import pathlib
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta

import psycopg
from psycopg.errors import CheckViolation, ExclusionViolation
from werkzeug.security import generate_password_hash

from app import create_app
from repositories.availability import AvailabilityRepository
from repositories.loans import LoanRepository
from services.availability import (
    ISTANBUL,
    format_dt_range,
    format_overdue_minutes,
    parse_bulk_daily_range,
    parse_datetime_range,
)


def _load_env():
    env_path = pathlib.Path(__file__).resolve().parents[1] / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()
DATABASE_URL = os.getenv("DATABASE_URL")


class HourlyParsingAndFormattingTests(unittest.TestCase):
    def test_parse_free_minutes_valid(self):
        errors = {}
        start_at, end_at, values = parse_datetime_range(
            {
                "start_date": "2026-12-20",
                "start_time": "09:15",
                "end_date": "2026-12-20",
                "end_time": "14:40",
            },
            errors,
        )
        self.assertEqual(errors, {})
        self.assertEqual(start_at, datetime(2026, 12, 20, 9, 15, tzinfo=ISTANBUL))
        self.assertEqual(end_at, datetime(2026, 12, 20, 14, 40, tzinfo=ISTANBUL))
        self.assertEqual(values["start_time"], "09:15")
        self.assertEqual(values["end_time"], "14:40")

    def test_parse_rejects_seconds_and_inverted_times(self):
        errors = {}
        parse_datetime_range(
            {
                "start_date": "2026-12-20",
                "start_time": "09:15:30",
                "end_date": "2026-12-20",
                "end_time": "10:00",
            },
            errors,
        )
        self.assertIn("start_time", errors)

        errors = {}
        parse_datetime_range(
            {
                "start_date": "2026-12-20",
                "start_time": "12:00",
                "end_date": "2026-12-20",
                "end_time": "12:00",
            },
            errors,
        )
        self.assertIn("end_time", errors)

    def test_parse_bulk_daily_range(self):
        errors = {}
        windows, _ = parse_bulk_daily_range(
            {
                "bulk_start_date": "2026-12-20",
                "bulk_end_date": "2026-12-22",
                "bulk_start_time": "09:15",
                "bulk_end_time": "11:45",
            },
            errors,
        )
        self.assertEqual(errors, {})
        self.assertEqual(len(windows), 3)
        self.assertEqual(windows[0], (
            datetime(2026, 12, 20, 9, 15, tzinfo=ISTANBUL),
            datetime(2026, 12, 20, 11, 45, tzinfo=ISTANBUL),
        ))
        self.assertEqual(windows[2], (
            datetime(2026, 12, 22, 9, 15, tzinfo=ISTANBUL),
            datetime(2026, 12, 22, 11, 45, tzinfo=ISTANBUL),
        ))

        errors = {}
        parse_bulk_daily_range(
            {
                "bulk_start_date": "2026-12-20",
                "bulk_end_date": "2027-03-01",
                "bulk_start_time": "09:00",
                "bulk_end_time": "10:00",
            },
            errors,
        )
        self.assertIn("bulk_end_date", errors)

    def test_formatting_helpers(self):
        s = datetime(2026, 12, 20, 9, 15, tzinfo=ISTANBUL)
        e_same = datetime(2026, 12, 20, 14, 40, tzinfo=ISTANBUL)
        e_next = datetime(2026, 12, 21, 18, 0, tzinfo=ISTANBUL)
        self.assertEqual(format_dt_range(s, e_same), "20.12.2026 09:15 – 14:40")
        self.assertEqual(format_dt_range(s, e_next), "20.12.2026 09:15 – 21.12.2026 18:00")
        self.assertEqual(format_overdue_minutes(45), "45m")
        self.assertEqual(format_overdue_minutes(200), "3h 20m")
        self.assertEqual(format_overdue_minutes(3120), "2d 4h")


@unittest.skipUnless(DATABASE_URL, "DATABASE_URL must be set for PostgreSQL integration tests")
class HourlyIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(DATABASE_URL)
        self.conn.autocommit = False

        @contextmanager
        def savepoint_transaction(_dsn):
            with self.conn.transaction():
                yield self.conn

        self.app = create_app(
            {"DATABASE_URL": DATABASE_URL, "SECRET_KEY": "test-secret", "TESTING": True},
            open_transaction=savepoint_transaction,
        )
        self.client = self.app.test_client()

        with self.conn.cursor() as cur:
            cur.execute("SELECT statement_timestamp()")
            self.now = cur.fetchone()[0].astimezone(ISTANBUL)
            self.tomorrow = self.now.date() + timedelta(days=1)

            self.owner_id = self._create_account(cur, "880000001", "hourly.owner@itu.edu.tr", "Test Owner")
            self.b1_id = self._create_account(cur, "880000002", "hourly.b1@itu.edu.tr", "Borrower One")
            self.b2_id = self._create_account(cur, "880000003", "hourly.b2@itu.edu.tr", "Borrower Two")
            self.b3_id = self._create_account(cur, "880000004", "hourly.b3@itu.edu.tr", "Borrower Three")

            cur.execute(
                "INSERT INTO public.category (name) VALUES (%s) RETURNING category_id",
                ("Hourly Test Category",),
            )
            self.category_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO public.item
                    (owner_id, category_id, title, description, condition, pickup_location, is_listed)
                VALUES (%s, %s, %s, %s, 'good', 'Library Entrance', TRUE)
                RETURNING item_id
                """,
                (self.owner_id, self.category_id, "Oscilloscope Probe Kit", "Hourly test item"),
            )
            self.item_id = cur.fetchone()[0]

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    @staticmethod
    def _create_account(cur, student_no, email, name):
        cur.execute(
            """
            INSERT INTO public.account (student_no, email, full_name, password_hash, is_active)
            VALUES (%s, %s, %s, %s, TRUE)
            RETURNING account_id
            """,
            (student_no, email, name, generate_password_hash("testpass123")),
        )
        account_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO public.contact_preference (account_id, contact_method) VALUES (%s, 'at_pickup')",
            (account_id,),
        )
        return account_id

    def _login(self, account_id):
        with self.client.session_transaction() as sess:
            sess.clear()
            sess["account_id"] = account_id
            sess["csrf_token"] = "test-csrf"

    def _post(self, path, data=None):
        payload = {"csrf_token": "test-csrf"}
        if data:
            payload.update(data)
        return self.client.post(path, data=payload)

    # ------------------------------------------------------------------ DB constraints
    def test_db_constraints_half_open_and_minute_precision(self):
        day = self.tomorrow
        # Touching windows [09:00, 12:00) and [12:00, 15:00) are allowed separately.
        with self.conn.transaction():
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s, %s, %s)",
                    (self.item_id, datetime(day.year, day.month, day.day, 9, 0, tzinfo=ISTANBUL),
                     datetime(day.year, day.month, day.day, 12, 0, tzinfo=ISTANBUL)),
                )
                cur.execute(
                    "INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s, %s, %s)",
                    (self.item_id, datetime(day.year, day.month, day.day, 12, 0, tzinfo=ISTANBUL),
                     datetime(day.year, day.month, day.day, 15, 0, tzinfo=ISTANBUL)),
                )

        # Overlapping by 1 minute is rejected by GiST exclusion constraint.
        with self.assertRaises(ExclusionViolation):
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s, %s, %s)",
                        (self.item_id, datetime(day.year, day.month, day.day, 11, 59, tzinfo=ISTANBUL),
                         datetime(day.year, day.month, day.day, 13, 0, tzinfo=ISTANBUL)),
                    )

        # Non-zero seconds rejected by CHECK constraint.
        with self.assertRaises(CheckViolation):
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s, %s, %s)",
                        (self.item_id, datetime(day.year, day.month, day.day, 16, 0, 30, tzinfo=ISTANBUL),
                         datetime(day.year, day.month, day.day, 17, 0, 0, tzinfo=ISTANBUL)),
                    )

    # ------------------------------------------------------------------ Availability UI & bulk
    def test_touching_windows_not_merged_and_bulk_daily_atomic(self):
        self._login(self.owner_id)
        d = self.tomorrow.isoformat()

        r1 = self._post(
            f"/items/{self.item_id}/availability",
            {"start_date": d, "start_time": "09:15", "end_date": d, "end_time": "12:00"},
        )
        self.assertEqual(r1.status_code, 303)

        # Touching at 12:00 stays as a separate row (not merged).
        r2 = self._post(
            f"/items/{self.item_id}/availability",
            {"start_date": d, "start_time": "12:00", "end_date": d, "end_time": "14:40"},
        )
        self.assertEqual(r2.status_code, 303)

        periods = AvailabilityRepository(self.conn).list_periods(self.item_id)
        self.assertEqual(len(periods), 2)

        # Both management and my_items pages render with formatted times.
        manage_page = self.client.get(f"/items/{self.item_id}/availability")
        self.assertEqual(manage_page.status_code, 200)
        manage_html = manage_page.get_data(as_text=True)
        self.assertIn("09:15", manage_html)
        self.assertIn("14:40", manage_html)

        my_items_page = self.client.get("/availability")
        self.assertEqual(my_items_page.status_code, 200)
        self.assertIn("Oscilloscope Probe Kit", my_items_page.get_data(as_text=True))

        # Overlapping 11:30-12:30 fails with 400.
        r3 = self._post(
            f"/items/{self.item_id}/availability",
            {"start_date": d, "start_time": "11:30", "end_date": d, "end_time": "12:30"},
        )
        self.assertEqual(r3.status_code, 400)

        # Bulk daily creation: 3 future days 15:00-18:00 succeeds.
        d2 = (self.tomorrow + timedelta(days=2)).isoformat()
        d4 = (self.tomorrow + timedelta(days=4)).isoformat()
        r_bulk = self._post(
            f"/items/{self.item_id}/availability/bulk",
            {
                "bulk_start_date": d2,
                "bulk_end_date": d4,
                "bulk_start_time": "15:00",
                "bulk_end_time": "18:00",
            },
        )
        self.assertEqual(r_bulk.status_code, 303)
        self.assertEqual(len(AvailabilityRepository(self.conn).list_periods(self.item_id)), 5)

        # Bulk overlapping day 3 fails atomically (no new rows added).
        d1 = (self.tomorrow + timedelta(days=1)).isoformat()
        r_bulk_conflict = self._post(
            f"/items/{self.item_id}/availability/bulk",
            {
                "bulk_start_date": d1,
                "bulk_end_date": d2,
                "bulk_start_time": "16:00",
                "bulk_end_time": "19:00",
            },
        )
        self.assertEqual(r_bulk_conflict.status_code, 400)
        self.assertEqual(len(AvailabilityRepository(self.conn).list_periods(self.item_id)), 5)

    # ------------------------------------------------------------------ Search Q-03 & back-to-back loans
    def test_search_lists_windows_separately_and_back_to_back_bookings(self):
        self._login(self.owner_id)
        d = self.tomorrow.isoformat()
        # Add two separate windows on the same day: 09:00-14:00 and 15:00-18:00.
        self._post(
            f"/items/{self.item_id}/availability",
            {"start_date": d, "start_time": "09:00", "end_date": d, "end_time": "14:00"},
        )
        self._post(
            f"/items/{self.item_id}/availability",
            {"start_date": d, "start_time": "15:00", "end_date": d, "end_time": "18:00"},
        )

        # Borrower 1 searches broad range 08:00-19:00 -> both windows appear separately.
        self._login(self.b1_id)
        res = self.client.get(
            "/items/available",
            query_string={
                "item_id": str(self.item_id),
                "start_date": d,
                "start_time": "08:00",
                "end_date": d,
                "end_time": "19:00",
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.get_data(as_text=True)
        self.assertIn("2 available windows found", body)
        self.assertIn("09:00 – 14:00", body)
        self.assertIn("15:00 – 18:00", body)

        # Borrower 1 requests 10:00-12:00.
        r_b1 = self._post(
            "/requests",
            {
                "item_id": str(self.item_id),
                "start_date": d, "start_time": "10:00",
                "end_date": d, "end_time": "12:00",
            },
        )
        self.assertEqual(r_b1.status_code, 303)

        # Borrower 2 sends competing request 11:00-13:00.
        self._login(self.b2_id)
        r_b2 = self._post(
            "/requests",
            {
                "item_id": str(self.item_id),
                "start_date": d, "start_time": "11:00",
                "end_date": d, "end_time": "13:00",
            },
        )
        self.assertEqual(r_b2.status_code, 303)

        # Borrower 3 sends back-to-back request 12:00-14:00 (does NOT overlap 10:00-12:00).
        self._login(self.b3_id)
        r_b3 = self._post(
            "/requests",
            {
                "item_id": str(self.item_id),
                "start_date": d, "start_time": "12:00",
                "end_date": d, "end_time": "14:00",
            },
        )
        self.assertEqual(r_b3.status_code, 303)

        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT borrower_id, request_id FROM public.borrow_request WHERE item_id = %s",
                (self.item_id,),
            )
            req_by_borrower = dict(cur.fetchall())

        # Owner accepts Borrower 1 (10:00-12:00).
        self._login(self.owner_id)
        inc_page = self.client.get("/requests?direction=incoming")
        self.assertEqual(inc_page.status_code, 200)
        self.assertIn("10:00", inc_page.get_data(as_text=True))

        acc1 = self._post(f"/requests/{req_by_borrower[self.b1_id]}/accept")
        self.assertEqual(acc1.status_code, 303)
        timeline_page = self.client.get(acc1.headers["Location"])
        self.assertEqual(timeline_page.status_code, 200)
        self.assertIn("10:00", timeline_page.get_data(as_text=True))

        # Competing Borrower 2 rejected; back-to-back Borrower 3 still pending.
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT borrower_id, status FROM public.borrow_request WHERE item_id = %s",
                (self.item_id,),
            )
            statuses = dict(cur.fetchall())
        self.assertEqual(statuses[self.b1_id], "accepted")
        self.assertEqual(statuses[self.b2_id], "rejected")
        self.assertEqual(statuses[self.b3_id], "pending")

        # Owner also accepts Borrower 3 (12:00-14:00) without conflict!
        acc3 = self._post(f"/requests/{req_by_borrower[self.b3_id]}/accept")
        self.assertEqual(acc3.status_code, 303)

        # Search 08:00-19:00 now hides the booked 09:00-14:00 window and still shows 15:00-18:00!
        self._login(self.b2_id)
        res_after = self.client.get(
            "/items/available",
            query_string={
                "item_id": str(self.item_id),
                "start_date": d,
                "start_time": "08:00",
                "end_date": d,
                "end_time": "19:00",
            },
        )
        body_after = res_after.get_data(as_text=True)
        self.assertIn("1 available window found", body_after)
        self.assertNotIn("09:00 – 14:00", body_after)
        self.assertIn("15:00 – 18:00", body_after)

    # ------------------------------------------------------------------ Pickup window & Overdue (Q-04/Q-01)
    def test_pickup_window_and_minute_level_overdue(self):
        now_min = self.now.replace(second=0, microsecond=0)
        past_start = now_min - timedelta(hours=3)
        past_end = now_min - timedelta(minutes=75)
        future_start = now_min + timedelta(hours=2)
        future_end = now_min + timedelta(hours=4)

        with self.conn.cursor() as cur:
            # Create wide window covering past to future.
            cur.execute(
                "INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s, %s, %s)",
                (self.item_id, now_min - timedelta(days=1), now_min + timedelta(days=1)),
            )

            # Future awaiting_pickup loan: pickup must fail with 409.
            cur.execute(
                """
                INSERT INTO public.borrow_request
                    (item_id, borrower_id, start_at, end_at, status, created_at, decided_at)
                VALUES (%s, %s, %s, %s, 'accepted', %s, %s)
                RETURNING request_id
                """,
                (self.item_id, self.b1_id, future_start, future_end,
                 now_min - timedelta(hours=5), now_min - timedelta(hours=4)),
            )
            future_req_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO public.loan (request_id, status) VALUES (%s, 'awaiting_pickup') RETURNING loan_id",
                (future_req_id,),
            )
            future_loan_id = cur.fetchone()[0]

        self._login(self.owner_id)
        early_pickup = self._post(f"/loans/{future_loan_id}/pickup")
        self.assertEqual(early_pickup.status_code, 409)

        # In-window awaiting_pickup loan (now - 15m .. now + 45m): pickup must succeed (303).
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.borrow_request
                    (item_id, borrower_id, start_at, end_at, status, created_at, decided_at)
                VALUES (%s, %s, %s, %s, 'accepted', %s, %s)
                RETURNING request_id
                """,
                (self.item_id, self.b3_id, now_min - timedelta(minutes=15),
                 now_min + timedelta(minutes=45), now_min - timedelta(hours=3),
                 now_min - timedelta(hours=2)),
            )
            current_req_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO public.loan (request_id, status) VALUES (%s, 'awaiting_pickup') RETURNING loan_id",
                (current_req_id,),
            )
            current_loan_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO public.loan_event (loan_id, actor_id, to_status, occurred_at) VALUES (%s, %s, 'awaiting_pickup', %s)",
                (current_loan_id, self.owner_id, now_min - timedelta(hours=2)),
            )

        ok_pickup = self._post(f"/loans/{current_loan_id}/pickup")
        self.assertEqual(ok_pickup.status_code, 303)
        # Complete the active loan before testing the overdue scenario on the same item.
        ok_return = self._post(f"/loans/{current_loan_id}/confirm-return")
        self.assertEqual(ok_return.status_code, 303)

        # Create an overdue active loan that ended 75 minutes ago.
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.borrow_request
                    (item_id, borrower_id, start_at, end_at, status, created_at, decided_at)
                VALUES (%s, %s, %s, %s, 'accepted', %s, %s)
                RETURNING request_id
                """,
                (self.item_id, self.b2_id, past_start, past_end,
                 past_start - timedelta(hours=2), past_start - timedelta(hours=1)),
            )
            overdue_req_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO public.loan (request_id, status, picked_up_at)
                VALUES (%s, 'active', %s)
                RETURNING loan_id
                """,
                (overdue_req_id, past_start + timedelta(minutes=10)),
            )
            overdue_loan_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO public.loan_event (loan_id, actor_id, to_status, occurred_at) VALUES (%s, %s, 'active', %s)",
                (overdue_loan_id, self.owner_id, past_start + timedelta(minutes=10)),
            )

        # Q-04 Overdue loans page lists it with hour+minute overdue duration.
        overdue_rows = LoanRepository(self.conn).list_overdue(self.owner_id)
        matching = [r for r in overdue_rows if r["loan_id"] == overdue_loan_id]
        self.assertEqual(len(matching), 1)
        self.assertGreaterEqual(matching[0]["overdue_minutes"], 75)

        overdue_page = self.client.get("/loans/overdue")
        self.assertEqual(overdue_page.status_code, 200)
        self.assertIn("Oscilloscope Probe Kit", overdue_page.get_data(as_text=True))

        # Q-01 History page renders timestamps and Overdue badge cleanly.
        history_page = self.client.get("/account/history")
        self.assertEqual(history_page.status_code, 200)
        history_html = history_page.get_data(as_text=True)
        self.assertIn("Oscilloscope Probe Kit", history_html)
        self.assertIn("Overdue", history_html)

        # Overdue loan also hides the item from Q-03 search for future slots.
        self._login(self.b3_id)
        d = self.tomorrow.isoformat()
        search_res = self.client.get(
            "/items/available",
            query_string={
                "item_id": str(self.item_id),
                "start_date": d, "start_time": "09:00",
                "end_date": d, "end_time": "10:00",
            },
        )
        self.assertEqual(search_res.status_code, 200)
        self.assertNotIn("Oscilloscope Probe Kit", search_res.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
