"""Touching availability windows count as one continuous period (FR-05, FR-06, Q-03).

Touching windows such as [09:00, 12:00) and [12:00, 15:00) are stored as separate rows. Sending,
accepting, searching and changing windows must still treat them as one continuous period,
while a gap between windows keeps them apart. Each test runs in a transaction that is rolled back.

    DATABASE_URL=... python -m unittest tests.test_availability_coverage
"""

import os
import pathlib
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta

import psycopg
from werkzeug.security import generate_password_hash

from app import create_app
from services.availability import ISTANBUL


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


@unittest.skipUnless(DATABASE_URL, "DATABASE_URL must be set for PostgreSQL integration tests")
class TouchingWindowCoverageTests(unittest.TestCase):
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
            now = cur.fetchone()[0].astimezone(ISTANBUL)
            self.day1 = now.date() + timedelta(days=1)
            self.day2 = self.day1 + timedelta(days=1)

            self.owner_id = self._create_account(cur, "870000001", "coverage.owner@itu.edu.tr", "Coverage Owner")
            self.borrower_id = self._create_account(cur, "870000002", "coverage.b1@itu.edu.tr", "Coverage Borrower")
            self.other_id = self._create_account(cur, "870000003", "coverage.b2@itu.edu.tr", "Coverage Other")

            cur.execute(
                "INSERT INTO public.category (name) VALUES (%s) RETURNING category_id",
                ("Coverage Test Category",),
            )
            category_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO public.item
                    (owner_id, category_id, title, description, condition, pickup_location, is_listed)
                VALUES (%s, %s, %s, %s, 'good', 'Library Entrance', TRUE)
                RETURNING item_id
                """,
                (self.owner_id, category_id, "Coverage Tripod", "Coverage test item"),
            )
            self.item_id = cur.fetchone()[0]

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    # ------------------------------------------------------------------ helpers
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

    def _post(self, path, data):
        return self.client.post(path, data={"csrf_token": "test-csrf", **data})

    @staticmethod
    def _fields(start_day, start_time, end_day, end_time):
        return {
            "start_date": start_day.isoformat(),
            "start_time": start_time,
            "end_date": end_day.isoformat(),
            "end_time": end_time,
        }

    def _add_window(self, *bounds):
        self._login(self.owner_id)
        response = self._post(f"/items/{self.item_id}/availability", self._fields(*bounds))
        self.assertEqual(response.status_code, 303, response.get_data(as_text=True))

    def _send_request(self, borrower_id, *bounds):
        self._login(borrower_id)
        return self._post("/requests", {"item_id": str(self.item_id), **self._fields(*bounds)})

    def _search(self, viewer_id, *bounds):
        self._login(viewer_id)
        response = self.client.get(
            "/items/available",
            query_string={"item_id": str(self.item_id), **self._fields(*bounds)},
        )
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def _scalar(self, sql, params):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
            return None if row is None else row[0]

    def _request_id(self, borrower_id):
        return self._scalar(
            "SELECT request_id FROM public.borrow_request WHERE item_id = %s AND borrower_id = %s",
            (self.item_id, borrower_id),
        )

    def _period_id(self, start_at):
        return self._scalar(
            "SELECT period_id FROM public.availability_period WHERE item_id = %s AND start_at = %s",
            (self.item_id, start_at),
        )

    def _at(self, day, hour, minute=0):
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ISTANBUL)

    def _add_overnight_windows(self):
        """[day1 09:00, day2 00:00) and [day2 00:00, day2 18:00): continuous, two rows."""
        self._add_window(self.day1, "09:00", self.day2, "00:00")
        self._add_window(self.day2, "00:00", self.day2, "18:00")
        rows = self._scalar(
            "SELECT count(*) FROM public.availability_period WHERE item_id = %s", (self.item_id,)
        )
        self.assertEqual(rows, 2)

    # ------------------------------------------------------------------ FR-06: send and accept
    def test_request_across_touching_windows_is_sent_and_accepted(self):
        self._add_overnight_windows()

        sent = self._send_request(self.borrower_id, self.day1, "10:00", self.day2, "12:00")
        self.assertEqual(sent.status_code, 303, sent.get_data(as_text=True))
        request_id = self._request_id(self.borrower_id)
        self.assertIsNotNone(request_id)

        self._login(self.owner_id)
        accepted = self._post(f"/requests/{request_id}/accept", {})
        self.assertEqual(accepted.status_code, 303, accepted.get_data(as_text=True))
        self.assertEqual(
            self._scalar("SELECT status FROM public.borrow_request WHERE request_id = %s", (request_id,)),
            "accepted",
        )
        self.assertEqual(
            self._scalar("SELECT count(*) FROM public.loan WHERE request_id = %s", (request_id,)), 1
        )

    def test_request_across_a_gap_is_refused(self):
        self._add_window(self.day1, "09:00", self.day1, "12:00")
        self._add_window(self.day1, "12:30", self.day1, "15:00")

        refused = self._send_request(self.borrower_id, self.day1, "10:00", self.day1, "14:00")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("is not offered for all of this time period", refused.get_data(as_text=True))
        self.assertIsNone(self._request_id(self.borrower_id))

    def test_accept_rechecks_coverage_after_a_window_is_removed(self):
        self._add_overnight_windows()
        sent = self._send_request(self.borrower_id, self.day1, "10:00", self.day2, "12:00")
        self.assertEqual(sent.status_code, 303)
        request_id = self._request_id(self.borrower_id)

        # No loan holds the second window yet, so the owner may remove it.
        self._login(self.owner_id)
        second = self._period_id(self._at(self.day2, 0))
        removed = self._post(f"/items/{self.item_id}/availability/{second}/delete", {})
        self.assertEqual(removed.status_code, 303)

        refused = self._post(f"/requests/{request_id}/accept", {})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(
            self._scalar("SELECT status FROM public.borrow_request WHERE request_id = %s", (request_id,)),
            "pending",
        )

    # ------------------------------------------------------------------ FR-05: window changes
    def test_window_changes_keep_a_loan_across_touching_windows_covered(self):
        self._add_overnight_windows()
        self._send_request(self.borrower_id, self.day1, "10:00", self.day2, "12:00")
        self._login(self.owner_id)
        accepted = self._post(f"/requests/{self._request_id(self.borrower_id)}/accept", {})
        self.assertEqual(accepted.status_code, 303)

        first = self._period_id(self._at(self.day1, 9))
        second = self._period_id(self._at(self.day2, 0))

        removed = self._post(f"/items/{self.item_id}/availability/{second}/delete", {})
        self.assertEqual(removed.status_code, 409)

        # Moving the end of the first window to 22:00 opens a gap inside the loan.
        shrunk = self._post(
            f"/items/{self.item_id}/availability/{first}/edit",
            self._fields(self.day1, "09:00", self.day1, "22:00"),
        )
        self.assertEqual(shrunk.status_code, 409)

        # Moving the end of the second window to 15:00 keeps the loan covered.
        kept = self._post(
            f"/items/{self.item_id}/availability/{second}/edit",
            self._fields(self.day2, "00:00", self.day2, "15:00"),
        )
        self.assertEqual(kept.status_code, 303)
        self.assertEqual(
            self._scalar(
                "SELECT count(*) FROM public.availability_period WHERE item_id = %s", (self.item_id,)
            ),
            2,
        )

    # ------------------------------------------------------------------ Q-03: search
    def test_search_lists_touching_windows_as_one_full_match(self):
        self._add_overnight_windows()

        body = self._search(self.borrower_id, self.day1, "10:00", self.day2, "12:00")
        self.assertIn("1 available window found", body)
        self.assertIn("Full match", body)
        slot = f"{self.day1:%d.%m.%Y} 10:00 – {self.day2:%d.%m.%Y} 12:00"
        self.assertIn(slot, body)

        # The Request button sends exactly that slot, and it is accepted as covered.
        sent = self._send_request(self.borrower_id, self.day1, "10:00", self.day2, "12:00")
        self.assertEqual(sent.status_code, 303)

    def test_search_shows_the_continuous_window_around_a_partial_slot(self):
        self._add_overnight_windows()

        body = self._search(self.borrower_id, self.day1, "08:00", self.day2, "20:00")
        self.assertIn("1 available window found", body)
        self.assertIn(f"{self.day1:%d.%m.%Y} 09:00 – {self.day2:%d.%m.%Y} 18:00", body)
        self.assertNotIn("Full match", body)

    def test_search_keeps_windows_with_a_gap_separate(self):
        self._add_window(self.day1, "09:00", self.day1, "12:00")
        self._add_window(self.day1, "12:30", self.day1, "15:00")

        body = self._search(self.borrower_id, self.day1, "08:00", self.day1, "16:00")
        self.assertIn("2 available windows found", body)
        self.assertIn("09:00 – 12:00", body)
        self.assertIn("12:30 – 15:00", body)

    def test_booked_window_is_hidden_but_its_free_neighbour_is_listed(self):
        self._add_window(self.day1, "09:00", self.day1, "12:00")
        self._add_window(self.day1, "12:00", self.day1, "15:00")
        sent = self._send_request(self.borrower_id, self.day1, "10:00", self.day1, "11:00")
        self.assertEqual(sent.status_code, 303)
        self._login(self.owner_id)
        accepted = self._post(f"/requests/{self._request_id(self.borrower_id)}/accept", {})
        self.assertEqual(accepted.status_code, 303)

        # As before: a window with a booking inside the searched range is not listed.
        body = self._search(self.other_id, self.day1, "08:00", self.day1, "16:00")
        self.assertIn("1 available window found", body)
        self.assertIn(f"{self.day1:%d.%m.%Y} 12:00 – 15:00", body)
        self.assertNotIn("09:00 – 12:00", body)
        self.assertNotIn("09:00 – 15:00", body)


if __name__ == "__main__":
    unittest.main()
