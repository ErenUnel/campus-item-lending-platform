"""Numeric IDs in URLs cannot be used to reach other people's records.

Every route that takes a request, loan, review, notification, item, availability window,
category or account ID is called by accounts that must not use it (another student, the
other party in the wrong role, an administrator where only the owner may act) and by a visitor
who is not signed in. Each call must be refused (401, 403, 404 or 409, or a redirect to the
sign-in page) and must leave every table unchanged. Positive controls show that the same
calls by the right account do change the data, so the check cannot pass by accident.

Each test runs in a transaction that is rolled back.

    DATABASE_URL=... python -m unittest tests.test_url_authorization
"""

import os
import pathlib
import unittest
from contextlib import contextmanager
from datetime import timedelta

import psycopg
from werkzeug.security import generate_password_hash

from app import create_app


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

_TABLES = (
    "account", "contact_preference", "category", "item", "availability_period",
    "borrow_request", "loan", "loan_event", "review", "notification",
)
_REFUSED = {401, 403, 404, 409}
_ANONYMOUS = None


@unittest.skipUnless(DATABASE_URL, "DATABASE_URL must be set for PostgreSQL integration tests")
class UrlAuthorizationTests(unittest.TestCase):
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
        self._build_fixture()

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    # ------------------------------------------------------------------ fixture
    def _build_fixture(self):
        cur = self.conn.cursor()
        self.owner = self._account(cur, "860000001", "authz.owner@itu.edu.tr", "Authz Owner")
        self.borrower = self._account(cur, "860000002", "authz.borrower@itu.edu.tr", "Authz Borrower")
        self.stranger = self._account(cur, "860000003", "authz.stranger@itu.edu.tr", "Authz Stranger")
        self.admin = self._account(cur, "860000004", "authz.admin@itu.edu.tr", "Authz Admin", "admin")

        cur.execute("INSERT INTO public.category (name) VALUES ('Authz Category') RETURNING category_id")
        self.category = cur.fetchone()[0]
        self.item = self._item(cur, self.owner, "Authz Microscope", True)
        self.hidden_item = self._item(cur, self.owner, "Authz Hidden Lamp", False)
        self.stranger_item = self._item(cur, self.stranger, "Authz Stranger Kettle", True)

        cur.execute("SELECT statement_timestamp()")
        now = cur.fetchone()[0].replace(second=0, microsecond=0)
        self.now = now
        # The window starts in the past (only possible directly in SQL) so that a loan can be
        # picked up now and completed within the test.
        cur.execute(
            """
            INSERT INTO public.availability_period (item_id, start_at, end_at)
            VALUES (%s, %s, %s) RETURNING period_id
            """,
            (self.item, now - timedelta(hours=2), now + timedelta(days=30)),
        )
        self.period = cur.fetchone()[0]

        current = (now - timedelta(hours=1), now + timedelta(hours=2))
        # A completed loan with the borrower's review.
        self.completed_loan = self._accepted_loan(cur, *current)
        self._as(self.owner)
        self._ok("POST", f"/loans/{self.completed_loan}/pickup")
        self._as(self.borrower)
        self._ok("POST", f"/loans/{self.completed_loan}/report-return")
        self._as(self.owner)
        self._ok("POST", f"/loans/{self.completed_loan}/confirm-return")
        self._as(self.borrower)
        self._ok("POST", f"/loans/{self.completed_loan}/reviews", {"rating": "5", "comment": "Fine."})
        cur.execute("SELECT review_id FROM public.review WHERE loan_id = %s", (self.completed_loan,))
        self.review = cur.fetchone()[0]

        # An active loan for the same hours (the first one is closed now).
        self.active_loan = self._accepted_loan(cur, *current)
        self._as(self.owner)
        self._ok("POST", f"/loans/{self.active_loan}/pickup")

        # A loan waiting for pickup and a pending request later on.
        self.waiting_loan = self._accepted_loan(cur, now + timedelta(days=3), now + timedelta(days=4))
        self.pending_request = self._request(cur, now + timedelta(days=5), now + timedelta(days=6))

        cur.execute(
            "SELECT notification_id FROM public.notification WHERE recipient_id = %s ORDER BY 1 LIMIT 1",
            (self.borrower,),
        )
        self.borrower_notification = cur.fetchone()[0]

    def _account(self, cur, student_no, email, name, role="student"):
        cur.execute(
            """
            INSERT INTO public.account (student_no, email, full_name, password_hash, role)
            VALUES (%s, %s, %s, %s, %s) RETURNING account_id
            """,
            (student_no, email, name, generate_password_hash("testpass123"), role),
        )
        account_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO public.contact_preference (account_id, contact_method) VALUES (%s, 'at_pickup')",
            (account_id,),
        )
        return account_id

    def _item(self, cur, owner_id, title, listed):
        cur.execute(
            """
            INSERT INTO public.item
                (owner_id, category_id, title, description, condition, pickup_location, is_listed)
            VALUES (%s, %s, %s, 'Authorization test item', 'good', 'Library', %s)
            RETURNING item_id
            """,
            (owner_id, self.category, title, listed),
        )
        return cur.fetchone()[0]

    def _request(self, cur, start_at, end_at):
        cur.execute(
            """
            INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at)
            VALUES (%s, %s, %s, %s) RETURNING request_id
            """,
            (self.item, self.borrower, start_at, end_at),
        )
        return cur.fetchone()[0]

    def _accepted_loan(self, cur, start_at, end_at):
        request_id = self._request(cur, start_at, end_at)
        self._as(self.owner)
        self._ok("POST", f"/requests/{request_id}/accept")
        cur.execute("SELECT loan_id FROM public.loan WHERE request_id = %s", (request_id,))
        return cur.fetchone()[0]

    # ------------------------------------------------------------------ helpers
    def _as(self, account_id):
        with self.client.session_transaction() as sess:
            sess.clear()
            if account_id is not None:
                sess["account_id"] = account_id
            sess["csrf_token"] = "test-csrf"

    def _call(self, method, path, data=None):
        if method == "GET":
            return self.client.get(path)
        return self.client.post(path, data={"csrf_token": "test-csrf", **(data or {})})

    def _ok(self, method, path, data=None):
        response = self._call(method, path, data)
        self.assertIn(response.status_code, (200, 303), f"{method} {path}: {response.status_code}")
        return response

    def _digest(self):
        with self.conn.cursor() as cur:
            parts = []
            for table in _TABLES:
                cur.execute(
                    f"SELECT md5(coalesce(string_agg(t::text, '|' ORDER BY t::text), '')) "
                    f"FROM public.{table} AS t"
                )
                parts.append(cur.fetchone()[0])
        return tuple(parts)

    def _assert_refused(self, actors, method, path, data=None):
        for actor in actors:
            with self.subTest(actor=actor, call=f"{method} {path}"):
                before = self._digest()
                self._as(actor)
                response = self._call(method, path, data)
                redirected_to_login = (
                    response.status_code in (302, 303)
                    and "/auth/login" in response.headers.get("Location", "")
                )
                self.assertTrue(
                    response.status_code in _REFUSED or redirected_to_login,
                    f"{method} {path} as {actor}: {response.status_code}",
                )
                self.assertEqual(self._digest(), before, f"{method} {path} as {actor} changed data")

    def _window_fields(self):
        start = self.now + timedelta(days=40)
        return {
            "start_date": start.date().isoformat(), "start_time": "09:00",
            "end_date": start.date().isoformat(), "end_time": "10:00",
        }

    # ------------------------------------------------------------------ requests and loans
    def test_requests_cannot_be_decided_or_withdrawn_by_others(self):
        request_id = self.pending_request
        self._assert_refused(
            [self.owner, self.stranger, self.admin, _ANONYMOUS], "POST", f"/requests/{request_id}/withdraw"
        )
        for action in ("accept", "reject"):
            self._assert_refused(
                [self.borrower, self.stranger, self.admin, _ANONYMOUS],
                "POST", f"/requests/{request_id}/{action}",
            )

    def test_loans_are_private_to_their_two_parties(self):
        outsiders = [self.stranger, self.admin, _ANONYMOUS]
        for loan_id in (self.completed_loan, self.active_loan, self.waiting_loan):
            self._assert_refused(outsiders, "GET", f"/loans/{loan_id}")
            self._assert_refused(outsiders, "GET", f"/loans/{loan_id}/reviews")
        self._assert_refused(outsiders + [self.borrower], "POST", f"/loans/{self.waiting_loan}/pickup")
        self._assert_refused(outsiders, "POST", f"/loans/{self.waiting_loan}/cancel")
        self._assert_refused(outsiders + [self.owner], "POST", f"/loans/{self.active_loan}/report-return")
        self._assert_refused(outsiders + [self.borrower], "POST", f"/loans/{self.active_loan}/confirm-return")
        self._assert_refused(
            outsiders, "POST", f"/loans/{self.completed_loan}/reviews", {"rating": "1", "comment": "x"}
        )

    # ------------------------------------------------------------------ reviews and notifications
    def test_reviews_can_be_changed_only_by_their_author_or_removed_by_an_admin(self):
        others = [self.owner, self.stranger, self.admin, _ANONYMOUS]
        self._assert_refused(others, "POST", f"/reviews/{self.review}/edit", {"rating": "1", "comment": "x"})
        self._assert_refused(others, "POST", f"/reviews/{self.review}/delete")
        self._assert_refused(
            [self.owner, self.borrower, self.stranger, _ANONYMOUS], "POST", f"/admin/reviews/{self.review}/delete"
        )

    def test_notifications_belong_to_their_recipient(self):
        for action in ("read", "open", "delete"):
            self._assert_refused(
                [self.owner, self.stranger, self.admin, _ANONYMOUS],
                "POST", f"/notifications/{self.borrower_notification}/{action}",
            )

    # ------------------------------------------------------------------ items and windows
    def test_items_and_windows_can_be_changed_only_by_their_owner(self):
        others = [self.borrower, self.stranger, self.admin, _ANONYMOUS]
        item_form = {
            "title": "Changed", "description": "Changed", "pickup_location": "Elsewhere",
            "condition": "good", "category_id": str(self.category),
        }
        self._assert_refused(others, "GET", f"/items/{self.item}/edit")
        self._assert_refused(others, "GET", f"/items/{self.item}/availability")
        self._assert_refused(others, "POST", f"/items/{self.item}/edit", item_form)
        for action in ("unlist", "list", "delete"):
            self._assert_refused(others, "POST", f"/items/{self.hidden_item if action == 'list' else self.item}/{action}")
        self._assert_refused(others, "POST", f"/items/{self.item}/availability", self._window_fields())
        bulk = self._window_fields()
        self._assert_refused(others, "POST", f"/items/{self.item}/availability/bulk", {
            "bulk_start_date": bulk["start_date"], "bulk_end_date": bulk["end_date"],
            "bulk_start_time": "09:00", "bulk_end_time": "10:00",
        })
        window = f"/items/{self.item}/availability/{self.period}"
        self._assert_refused(others, "POST", window + "/edit", self._window_fields())
        self._assert_refused(others, "POST", window + "/delete")
        # Someone else's window under one's own item ID.
        own_item_window = f"/items/{self.stranger_item}/availability/{self.period}"
        self._assert_refused([self.stranger], "POST", own_item_window + "/edit", self._window_fields())
        self._assert_refused([self.stranger], "POST", own_item_window + "/delete")
        self._assert_refused(
            [self.owner, self.borrower, self.stranger, _ANONYMOUS], "POST", f"/admin/items/{self.item}/unlist"
        )

    def test_hidden_listing_is_not_shown_to_other_students(self):
        self._assert_refused([self.borrower, self.stranger, _ANONYMOUS], "GET", f"/items/{self.hidden_item}")
        self._as(self.owner)
        self.assertEqual(self.client.get(f"/items/{self.hidden_item}").status_code, 200)

    # ------------------------------------------------------------------ admin routes
    def test_admin_routes_refuse_students_and_visitors(self):
        students = [self.owner, self.borrower, self.stranger, _ANONYMOUS]
        for path in ("/admin/accounts", "/admin/categories", "/admin/category-demand"):
            self._assert_refused(students, "GET", path)
        self._assert_refused(
            students, "POST", f"/admin/categories/{self.category}/edit", {"name": "Changed", "is_active": "on"}
        )
        self._assert_refused(students, "POST", f"/admin/categories/{self.category}/delete")
        self._assert_refused(students, "POST", f"/admin/accounts/{self.stranger}/status", {"action": "deactivate"})
        self._assert_refused(students, "POST", f"/admin/accounts/{self.stranger}/delete")

    # ------------------------------------------------------------------ positive controls
    def test_the_right_accounts_can_use_the_same_routes(self):
        calls = [
            (self.borrower, f"/requests/{self.pending_request}/withdraw", None),
            (self.owner, f"/loans/{self.waiting_loan}/cancel", None),
            (self.borrower, f"/reviews/{self.review}/edit", {"rating": "4", "comment": "Good."}),
            (self.borrower, f"/notifications/{self.borrower_notification}/delete", None),
            (self.owner, f"/items/{self.item}/availability", self._window_fields()),
            (self.admin, f"/admin/items/{self.item}/unlist", None),
            (self.admin, f"/admin/accounts/{self.stranger}/status", {"action": "deactivate"}),
        ]
        for actor, path, data in calls:
            with self.subTest(actor=actor, path=path):
                before = self._digest()
                self._as(actor)
                response = self._call("POST", path, data)
                self.assertEqual(response.status_code, 303, f"POST {path}: {response.status_code}")
                self.assertNotEqual(self._digest(), before, f"POST {path} did not change data")


if __name__ == "__main__":
    unittest.main()
