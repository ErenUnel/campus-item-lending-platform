"""Bulk rental, request side (docs/bulk_rental.md): request groups.

Run with DATABASE_URL pointing to a migrated test database. Every test rolls back.

    DATABASE_URL=... python -m unittest tests.test_request_groups

The group rules are a deferred constraint trigger. The fixture never commits, so _check_rules()
runs the pending checks with SET CONSTRAINTS ALL IMMEDIATE, as a commit would.
"""
import os
import pathlib
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta

import psycopg
from psycopg.errors import CheckViolation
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
PASSWORD = "testpass123"


@unittest.skipUnless(DATABASE_URL, "DATABASE_URL must be set for PostgreSQL integration tests")
class RequestGroupTests(unittest.TestCase):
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
            day = (cur.fetchone()[0].astimezone(ISTANBUL) + timedelta(days=2)).date()
            self.day = day
            self.at = lambda hour: datetime(day.year, day.month, day.day, hour, tzinfo=ISTANBUL)

            self.owner = self._account(cur, "870000001", "group.owner@itu.edu.tr", "Group Owner")
            self.other_owner = self._account(cur, "870000002", "group.other@itu.edu.tr", "Other Owner")
            self.b1 = self._account(cur, "870000003", "group.b1@itu.edu.tr", "Borrower One")
            self.b2 = self._account(cur, "870000004", "group.b2@itu.edu.tr", "Borrower Two")
            self.b3 = self._account(cur, "870000005", "group.b3@itu.edu.tr", "Borrower Three")

            cur.execute(
                "INSERT INTO public.category (name) VALUES ('Group Test Category') RETURNING category_id"
            )
            self.category_id = cur.fetchone()[0]
            self.a = self._item(cur, self.owner, "Group Item A")
            self.b = self._item(cur, self.owner, "Group Item B")
            self.c = self._item(cur, self.owner, "Group Item C")
            self.d = self._item(cur, self.other_owner, "Other Owner Item D")
            for item_id in (self.a, self.b, self.c, self.d):
                cur.execute(
                    "INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s, %s, %s)",
                    (item_id, self.at(8), self.at(20)),
                )

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    # ------------------------------------------------------------------ fixture helpers
    @staticmethod
    def _account(cur, student_no, email, name):
        cur.execute(
            """
            INSERT INTO public.account (student_no, email, full_name, password_hash, is_active)
            VALUES (%s, %s, %s, %s, TRUE)
            RETURNING account_id
            """,
            (student_no, email, name, generate_password_hash(PASSWORD)),
        )
        account_id = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO public.contact_preference (account_id, contact_method) VALUES (%s, 'at_pickup')",
            (account_id,),
        )
        return account_id

    def _item(self, cur, owner_id, title):
        cur.execute(
            """
            INSERT INTO public.item
                (owner_id, category_id, title, description, condition, pickup_location, is_listed)
            VALUES (%s, %s, %s, 'Bulk rental test item', 'good', 'Library Entrance', TRUE)
            RETURNING item_id
            """,
            (owner_id, self.category_id, title),
        )
        return cur.fetchone()[0]

    def _login(self, account_id):
        with self.client.session_transaction() as sess:
            sess.clear()
            sess["account_id"] = account_id
            sess["csrf_token"] = "test-csrf"

    def _post(self, path, data=None):
        payload = {"csrf_token": "test-csrf"}
        payload.update(data or {})
        return self.client.post(path, data=payload)

    def _period(self, start_hour=10, end_hour=12):
        return {
            "start_date": self.day.isoformat(),
            "start_time": f"{start_hour:02d}:00",
            "end_date": self.day.isoformat(),
            "end_time": f"{end_hour:02d}:00",
        }

    def _send_group(self, borrower_id, item_ids, start_hour=10, end_hour=12, **extra):
        self._login(borrower_id)
        data = {**self._period(start_hour, end_hour), "item_id": list(item_ids), **extra}
        return self._post("/requests/groups", data)

    def _send_single(self, borrower_id, item_id, start_hour=10, end_hour=12):
        self._login(borrower_id)
        return self._post("/requests", {**self._period(start_hour, end_hour), "item_id": item_id})

    def _rows(self, query, params=()):
        with self.conn.cursor() as cur:
            cur.execute(query, params)
            return cur.fetchall()

    def _requests_of(self, borrower_id):
        """(item_id, status, group_id) of the borrower's requests in item_id order."""
        return self._rows(
            """
            SELECT br.item_id, br.status, gm.group_id
            FROM public.borrow_request AS br
            LEFT JOIN public.request_group_member AS gm ON gm.request_id = br.request_id
            WHERE br.borrower_id = %s
            ORDER BY br.item_id
            """,
            (borrower_id,),
        )

    def _group_of(self, borrower_id):
        groups = {row[2] for row in self._requests_of(borrower_id)}
        self.assertEqual(len(groups), 1)
        return groups.pop()

    def _request_id(self, borrower_id, item_id):
        return self._rows(
            "SELECT request_id FROM public.borrow_request WHERE borrower_id = %s AND item_id = %s",
            (borrower_id, item_id),
        )[0][0]

    def _notifications(self, recipient_id):
        return self._rows(
            "SELECT kind, request_id FROM public.notification WHERE recipient_id = %s ORDER BY notification_id",
            (recipient_id,),
        )

    def _check_rules(self):
        """Run the deferred group checks now, as the commit would."""
        with self.conn.cursor() as cur:
            cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            cur.execute("SET CONSTRAINTS ALL DEFERRED")

    # ------------------------------------------------------------------ send
    def test_search_offers_group_and_sends_one_group_per_owner(self):
        self._login(self.b1)
        page = self.client.get("/items/available", query_string=self._period())
        html = page.get_data(as_text=True)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Request selected together", html)
        self.assertIn(f'name="expected_price_{self.a}"', html)

        response = self._send_group(self.b1, [self.b, self.a])
        self.assertEqual(response.status_code, 303)
        self._check_rules()
        rows = self._requests_of(self.b1)
        self.assertEqual([(item, status) for item, status, _ in rows],
                         [(self.a, "pending"), (self.b, "pending")])
        self.assertIsNotNone(rows[0][2])
        self.assertEqual(rows[0][2], rows[1][2])

        outgoing = self.client.get("/requests?direction=outgoing").get_data(as_text=True)
        self.assertIn("Group of 2", outgoing)
        self.assertEqual(outgoing.count("Withdraw all 2"), 1)
        self.assertNotIn(f"/requests/{rows[0][0]}/withdraw", outgoing)

        self._login(self.owner)
        incoming = self.client.get("/requests?direction=incoming").get_data(as_text=True)
        self.assertEqual(incoming.count("Accept all 2"), 1)
        self.assertEqual(incoming.count("Reject all 2"), 1)

    def test_send_refuses_invalid_groups_and_saves_nothing(self):
        cases = [
            ([self.a], "at least two"),
            ([self.a, self.a], "more than once"),
            ([self.a, self.d], "same owner"),
            (list(range(1, 12)), "at most 10"),
        ]
        for item_ids, message in cases:
            response = self._send_group(self.b1, item_ids)
            self.assertEqual(response.status_code, 400, message)
            self.assertIn(message, response.get_data(as_text=True))

        response = self._send_group(self.owner, [self.a, self.b])
        self.assertEqual(response.status_code, 400)
        self.assertIn("your own item", response.get_data(as_text=True))

        # One listing is not offered for the whole period: the message names it.
        with self.conn.cursor() as cur:
            cur.execute("UPDATE public.availability_period SET start_at = %s WHERE item_id = %s",
                        (self.at(11), self.c))
        response = self._send_group(self.b1, [self.a, self.b, self.c])
        self.assertEqual(response.status_code, 400)
        self.assertIn("Group Item C", response.get_data(as_text=True))

        # The price one row showed has changed.
        with self.conn.cursor() as cur:
            cur.execute("UPDATE public.item SET hourly_price = 5 WHERE item_id = %s", (self.b,))
        response = self._send_group(
            self.b1, [self.a, self.b], **{f"expected_price_{self.a}": "free", f"expected_price_{self.b}": "free"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("The price of “Group Item B” has changed", response.get_data(as_text=True))

        self.assertEqual(self._requests_of(self.b1), [])
        self.assertEqual(self._rows("SELECT COUNT(*) FROM public.request_group")[0][0],
                         self._rows("SELECT COUNT(DISTINCT group_id) FROM public.request_group_member")[0][0])

    # ------------------------------------------------------------------ decisions
    def test_accept_group_opens_loans_and_rejects_competing_groups_whole(self):
        self.assertEqual(self._send_group(self.b1, [self.a, self.b]).status_code, 303)
        # A competing group: C does not overlap anything, but the group is rejected as a whole.
        self.assertEqual(self._send_group(self.b2, [self.b, self.c], 11, 13).status_code, 303)
        self.assertEqual(self._send_single(self.b3, self.a, 9, 11).status_code, 303)
        group_id = self._group_of(self.b1)

        self._login(self.owner)
        response = self._post(f"/requests/groups/{group_id}/accept")
        self.assertEqual(response.status_code, 303)
        self._check_rules()

        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"accepted"})
        self.assertEqual({status for _, status, _ in self._requests_of(self.b2)}, {"rejected"})
        self.assertEqual({status for _, status, _ in self._requests_of(self.b3)}, {"rejected"})
        loans = self._rows(
            """
            SELECT l.status FROM public.loan AS l
            JOIN public.borrow_request AS br ON br.request_id = l.request_id
            WHERE br.borrower_id = %s
            """,
            (self.b1,),
        )
        self.assertEqual(sorted(loans), [("awaiting_pickup",), ("awaiting_pickup",)])
        decided = self._rows(
            "SELECT COUNT(DISTINCT decided_at) FROM public.borrow_request WHERE borrower_id = ANY(%s)",
            ([self.b1, self.b2, self.b3],),
        )
        self.assertEqual(decided, [(1,)])
        # One notification per group and one per single request.
        self.assertEqual(self._notifications(self.b1), [("accepted", self._request_id(self.b1, self.a))])
        self.assertEqual(self._notifications(self.b2), [("rejected", self._request_id(self.b2, self.b))])
        self.assertEqual([kind for kind, _ in self._notifications(self.b3)], ["rejected"])

        self._login(self.b1)
        inbox = self.client.get("/notifications").get_data(as_text=True)
        self.assertIn("and 1 other listing was accepted", inbox)

    def test_single_acceptance_rejects_a_competing_group_whole(self):
        self.assertEqual(self._send_group(self.b1, [self.a, self.b]).status_code, 303)
        self.assertEqual(self._send_single(self.b2, self.a, 11, 13).status_code, 303)

        self._login(self.owner)
        response = self._post(f"/requests/{self._request_id(self.b2, self.a)}/accept")
        self.assertEqual(response.status_code, 303)
        self._check_rules()
        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"rejected"})
        self.assertEqual(len(self._notifications(self.b1)), 1)

    def test_accept_group_is_all_or_nothing(self):
        self.assertEqual(self._send_group(self.b1, [self.a, self.b]).status_code, 303)
        group_id = self._group_of(self.b1)
        with self.conn.cursor() as cur:
            cur.execute("UPDATE public.item SET is_listed = FALSE WHERE item_id = %s", (self.b,))

        self._login(self.owner)
        response = self._post(f"/requests/groups/{group_id}/accept")
        self.assertEqual(response.status_code, 409)
        self.assertIn("Group Item B", response.get_data(as_text=True))
        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"pending"})
        self.assertEqual(self._rows("SELECT COUNT(*) FROM public.loan AS l JOIN public.borrow_request AS br "
                                    "ON br.request_id = l.request_id WHERE br.borrower_id = %s", (self.b1,)),
                         [(0,)])

        # The owner can still reject the whole group, with one notification.
        self.assertEqual(self._post(f"/requests/groups/{group_id}/reject").status_code, 303)
        self._check_rules()
        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"rejected"})
        self.assertEqual(len(self._notifications(self.b1)), 1)

    def test_withdraw_group_and_single_routes_refuse_members(self):
        self.assertEqual(self._send_group(self.b1, [self.a, self.b]).status_code, 303)
        group_id = self._group_of(self.b1)
        member = self._request_id(self.b1, self.a)

        self._login(self.owner)
        for action in ("accept", "reject"):
            response = self._post(f"/requests/{member}/{action}")
            self.assertEqual(response.status_code, 409)
            self.assertIn("belongs to a group", response.get_data(as_text=True))
        self._login(self.b1)
        self.assertEqual(self._post(f"/requests/{member}/withdraw").status_code, 409)
        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"pending"})

        self.assertEqual(self._post(f"/requests/groups/{group_id}/withdraw").status_code, 303)
        self._check_rules()
        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"withdrawn"})
        self.assertEqual(self._post(f"/requests/groups/{group_id}/withdraw").status_code, 409)

    def test_group_routes_refuse_other_accounts(self):
        self.assertEqual(self._send_group(self.b1, [self.a, self.b]).status_code, 303)
        group_id = self._group_of(self.b1)
        refused = [
            (self.b2, "accept"), (self.b2, "reject"), (self.b2, "withdraw"),
            (self.other_owner, "accept"), (self.owner, "withdraw"),
            (self.b1, "accept"), (self.b1, "reject"),
        ]
        for account_id, action in refused:
            self._login(account_id)
            self.assertEqual(self._post(f"/requests/groups/{group_id}/{action}").status_code, 404,
                             (account_id, action))
        self._login(self.owner)
        self.assertEqual(self._post(f"/requests/groups/{group_id + 1000}/accept").status_code, 404)
        self.client.post("/auth/logout", data={"csrf_token": "test-csrf"})
        with self.client.session_transaction() as sess:
            sess.clear()
        self.assertEqual(self.client.post(f"/requests/groups/{group_id}/accept").status_code, 401)
        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"pending"})

    def test_account_closing_rejects_a_group_with_one_notification(self):
        self.assertEqual(self._send_group(self.b1, [self.a, self.b, self.c]).status_code, 303)
        self._login(self.owner)
        response = self._post("/account/close", {"password": PASSWORD})
        self.assertEqual(response.status_code, 303)
        self._check_rules()
        self.assertEqual({status for _, status, _ in self._requests_of(self.b1)}, {"rejected"})
        self.assertEqual(len(self._notifications(self.b1)), 1)

    # ------------------------------------------------------------------ database rules
    def test_database_refuses_groups_that_break_the_rules(self):
        def insert_request(cur, item_id, borrower_id, start_hour=10):
            cur.execute(
                """
                INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at)
                VALUES (%s, %s, %s, %s) RETURNING request_id
                """,
                (item_id, borrower_id, self.at(start_hour), self.at(start_hour + 2)),
            )
            return cur.fetchone()[0]

        def group(cur, request_ids):
            cur.execute("INSERT INTO public.request_group DEFAULT VALUES RETURNING group_id")
            group_id = cur.fetchone()[0]
            for request_id in request_ids:
                cur.execute(
                    "INSERT INTO public.request_group_member (request_id, group_id) VALUES (%s, %s)",
                    (request_id, group_id),
                )
            return group_id

        broken = {
            "one member": lambda cur: [insert_request(cur, self.a, self.b1)],
            "two owners": lambda cur: [insert_request(cur, self.a, self.b1), insert_request(cur, self.d, self.b1)],
            "two periods": lambda cur: [insert_request(cur, self.a, self.b1), insert_request(cur, self.b, self.b1, 14)],
            "two borrowers": lambda cur: [insert_request(cur, self.a, self.b1), insert_request(cur, self.b, self.b2)],
            "same listing": lambda cur: [insert_request(cur, self.a, self.b1), insert_request(cur, self.a, self.b1)],
        }
        for label, make in broken.items():
            with self.subTest(label), self.assertRaises(CheckViolation):
                with self.conn.transaction(), self.conn.cursor() as cur:
                    group(cur, make(cur))
                    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            with self.conn.cursor() as cur:
                cur.execute("SET CONSTRAINTS ALL DEFERRED")

        with self.conn.transaction(), self.conn.cursor() as cur:
            first, second = insert_request(cur, self.a, self.b1), insert_request(cur, self.b, self.b1)
            group(cur, [first, second])
        self._check_rules()

        for label, statement in {
            "one member decided": "UPDATE public.borrow_request SET status = 'withdrawn' WHERE request_id = %s",
            "membership deleted": "DELETE FROM public.request_group_member WHERE request_id = %s",
        }.items():
            with self.subTest(label), self.assertRaises(CheckViolation):
                with self.conn.transaction(), self.conn.cursor() as cur:
                    cur.execute(statement, (first,))
                    cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            with self.conn.cursor() as cur:
                cur.execute("SET CONSTRAINTS ALL DEFERRED")


if __name__ == "__main__":
    unittest.main()
