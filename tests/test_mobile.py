"""Run with DATABASE_URL pointing to a migrated test database. Fixtures roll back."""
import os
import unittest
from unittest.mock import patch
from contextlib import contextmanager
from datetime import datetime, timedelta

import psycopg
from werkzeug.security import generate_password_hash

from app import create_app
from services.availability import ISTANBUL


@unittest.skipUnless(os.getenv("DATABASE_URL"), "PostgreSQL integration tests require DATABASE_URL")
class MobileTests(unittest.TestCase):
    def setUp(self):
        db = psycopg.connect(os.environ["DATABASE_URL"])
        self.addCleanup(db.close)
        self.addCleanup(db.rollback)
        db.execute("SELECT 1")  # Keep an outer transaction around all service savepoints.

        @contextmanager
        def transaction(_url):
            with db.transaction():
                yield db

        self.db = db
        with patch("app.create_code_sender") as sender:
            self.mail = sender.return_value
            app = create_app({"TESTING": True, "SECRET_KEY": "test-only"}, open_transaction=transaction)
        self.client = app.test_client()
        password = generate_password_hash("mobile-test")
        for num, name in enumerate(("owner", "borrower", "admin")):
            account_id = db.execute(
                """INSERT INTO public.account (student_no, email, full_name, password_hash)
                   VALUES (%s, %s, %s, %s) RETURNING account_id""",
                (str(876540000 + num), f"mobile.{name}@itu.edu.tr", name, password),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO public.contact_preference VALUES (%s, 'at_pickup')", (account_id,)
            )
            if name == "admin":
                db.execute("UPDATE public.account SET role = 'admin' WHERE account_id = %s", (account_id,))
            if name == "owner":
                owner = account_id
        category = db.execute(
            "INSERT INTO public.category (name) VALUES ('Mobile test') RETURNING category_id"
        ).fetchone()[0]
        item = db.execute(
            """INSERT INTO public.item (owner_id, category_id, title, description, condition,
                                        pickup_location, is_listed, hourly_price)
               VALUES (%s, %s, 'Mobile test book', 'A book', 'good', 'ITÜ', TRUE, 3.50)
               RETURNING item_id""", (owner, category)
        ).fetchone()[0]
        start = (datetime.now(ISTANBUL) + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
        db.execute(
            "INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s,%s,%s)",
            (item, start, start + timedelta(hours=2)),
        )
        day = start.date().isoformat()
        self.category = str(category)
        self.period = dict(start_date=day, end_date=day, start_time="10:00", end_time="12:00")
        self.search = dict(self.period, item_id=str(item))

    def login(self, name="borrower"):
        initial = self.client.get("/api/v1/session").json["csrf"]
        result = self.client.post("/api/v1/login", headers={"X-CSRF-Token": initial},
                                  json={"email": f"mobile.{name}@itu.edu.tr", "password": "mobile-test"})
        self.assertEqual(result.status_code, 200)
        self.assertNotEqual(initial, result.json["csrf"])
        self.headers = {"X-CSRF-Token": result.json["csrf"]}

    def test_login_and_csrf(self):
        self.assertEqual(self.client.get("/api/v1/requests").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/login", json={}).status_code, 403)
        self.login()
        self.assertEqual(self.client.post("/api/v1/requests", json={}).status_code, 403)
        response = self.client.post("/api/v1/logout", headers=self.headers)
        self.assertIsNone(response.json["name"])
        self.assertEqual(self.client.get("/api/v1/requests").status_code, 401)

    def test_borrow_and_withdraw(self):
        self.login()
        data = self.client.get("/api/v1/availability", query_string=self.search).json
        self.assertEqual(data["items"][0]["price"], "7.00")
        self.assertEqual(data["items"][0]["window"], self.period)
        path = "/api/v1/requests"

        def send(price):
            return self.client.post(path, headers=self.headers, json=dict(self.search, expected_price=price))

        self.assertEqual(send("free").status_code, 400)
        self.assertEqual(self.client.get(path).json["items"], [])
        self.assertEqual(send("7.00").status_code, 201)
        self.assertEqual(send("7.00").status_code, 400)
        row, = self.client.get(path).json["items"]
        self.assertEqual(row["status"], "pending")
        withdraw = f"{path}/{row['request_id']}/withdraw"
        self.login("owner")
        self.assertEqual(self.client.post(withdraw, headers=self.headers).status_code, 404)
        self.login()
        self.assertEqual(self.client.post(withdraw, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(path).json["items"][0]["status"], "withdrawn")

    def get(self, path):
        result = self.client.get("/api/v1" + path)
        self.assertEqual(result.status_code, 200, (path, result.json))
        return result.json

    def post(self, path, status=200, **body):
        result = self.client.post("/api/v1" + path, headers=self.headers, json=body)
        self.assertEqual(result.status_code, status, (path, result.json))
        if "csrf" in result.json:
            self.headers = {"X-CSRF-Token": result.json["csrf"]}
        return result.json

    def test_registration_profile_and_admin(self):
        self.headers = {"X-CSRF-Token": self.get("/session")["csrf"]}
        data = dict(full_name="Mobile Registration", student_no="876540004",
                    email="mobile.registration@itu.edu.tr", password="mobile-test",
                    password_confirm="mobile-test", contact_method="at_pickup")
        self.assertTrue(self.post("/register", **data)["pending"])
        self.assertEqual(self.get("/verify")["email"], data["email"])
        self.post("/verify/resend", 400)
        self.post("/verify", 400, code="oops")
        uid = self.post("/verify", code=self.mail.call_args.args[1])["account_id"]
        self.post("/account/edit", full_name="Test User", contact_method="campus_email")
        self.assertEqual(self.get("/account")["full_name"], "Test User")
        self.assertEqual(self.client.get("/api/v1/admin/accounts").status_code, 403)
        self.post("/admin/categories", 403, name="Denied", is_active="on")
        self.post("/account/close", password="mobile-test")
        self.assertIsNone(self.get("/session")["name"])
        self.login("admin")
        self.assertIn(uid, [a["account_id"] for a in self.get("/admin/accounts?status=inactive")["items"]])
        self.post(f"/admin/accounts/{uid}/status", action="activate")
        self.post(f"/admin/accounts/{uid}/delete")
        self.post("/admin/categories", name="New mobile category", is_active="on")
        cat = next(r for r in self.get("/admin/categories")["items"] if r["name"] == "New mobile category")
        path = "/admin/categories/" + cat["category_id"]
        self.post(path + "/edit", name="Rename", is_active="off")
        self.post(path + "/delete")
        self.get("/admin/category-demand?start_date=2026-01-01&end_date=2026-12-31")

    def test_listing_windows_and_moderation(self):
        self.login("owner")
        self.get("/items/new")
        data = dict(title="Mobile listing", description="Test", category_id=self.category,
                    condition="new", pickup_location="Library", hourly_price="2", daily_price="20")
        item = self.post("/items", **data)["item_id"]
        path = "/items/" + item
        self.assertEqual(self.get(path)["examples"][1], "20.00")
        self.get(path + "/edit")
        self.post(path + "/edit", **dict(data, condition="good"))
        self.assertEqual(self.get("/items?q=Mobile+listing&price=paid")["items"][0]["item_id"], item)
        self.assertTrue(self.get("/items/mine")["items"])
        self.get("/categories")
        self.post(path + "/unlist")
        self.post(path + "/list")
        windows = path + "/availability"
        self.post(windows, **self.period)
        self.assertTrue(self.get("/availability/mine")["items"])
        pid = self.get(windows)["periods"][0]["period_id"]
        self.post(windows + "/" + pid + "/edit", **dict(self.period, end_time="13:00"))
        self.post(windows + "/" + pid + "/delete")
        self.post(windows + "/bulk", **{"bulk_" + k: v for k, v in self.period.items()})
        self.login("borrower")
        self.post(path + "/delete", 404)
        self.login("admin")
        self.post("/admin" + path + "/unlist")
        self.login("owner")
        self.post(path + "/list", 403)
        self.assertTrue(self.post(path + "/delete")["deleted"])

    def test_loan_review_notification(self):
        self.login()
        uid = self.get("/account")["account_id"]
        start = datetime.now(ISTANBUL).replace(second=0, microsecond=0) - timedelta(minutes=5)
        end = start + timedelta(hours=2)
        params = (int(self.search["item_id"]), start, end)
        self.db.execute("INSERT INTO public.availability_period(item_id,start_at,end_at) VALUES (%s,%s,%s)", params)
        rid = self.db.execute(
            "INSERT INTO public.borrow_request(item_id,start_at,end_at,borrower_id) VALUES (%s,%s,%s,%s) RETURNING request_id",
            (*params, int(uid)),
        ).fetchone()[0]
        self.login("owner")
        self.assertTrue(self.get("/requests?direction=incoming")["items"])
        lid = self.post(f"/requests/{rid}/accept")["loan_id"]
        path = "/loans/" + lid
        self.assertIn("pickup", self.get(path)["actions"])
        self.post(path + "/pickup")
        self.login()
        self.assertTrue(self.get("/notifications/count")["unread"])
        nid = self.get("/notifications")["items"][0]["notification_id"]
        notice = "/notifications/" + nid
        self.post(notice + "/read")
        self.assertEqual(self.post(notice + "/open")["loan_id"], lid)
        self.post(notice + "/delete")
        self.post("/notifications/read-all")
        self.post(path + "/confirm-return", 403)
        self.post(path + "/report-return")
        self.login("owner")
        self.post(path + "/confirm-return")
        self.assertEqual(self.get(path)["status"], "completed")
        self.assertTrue(self.get("/account/history")["items"])
        self.get("/loans/overdue")
        self.post(path + "/reviews", rating="4", comment="OK")
        review = self.get(path + "/reviews")["reviews"][0]["review_id"]
        self.post(f"/reviews/{review}/edit", rating="5", comment="Updated")
        self.assertEqual(self.get(f"/accounts/{uid}/ratings")["overall_rating"], 5)
        self.post(f"/reviews/{review}/delete")
        self.post(path + "/reviews", rating="4", comment="OK")
        review = self.get(path + "/reviews")["reviews"][0]["review_id"]
        self.login("admin")
        self.post(f"/admin/reviews/{review}/delete")

    def test_request_group_actions(self):
        """Bulk rental: a group sent from the web is shown, withdrawn, accepted and rejected as
        a whole through the API; single-request actions refuse its members."""
        item = int(self.search["item_id"])
        free_item = self.db.execute(
            """INSERT INTO public.item (owner_id, category_id, title, description, condition,
                                        pickup_location, is_listed)
               SELECT owner_id, category_id, 'Mobile test lamp', 'A lamp', 'good', 'ITÜ', TRUE
               FROM public.item WHERE item_id = %s RETURNING item_id""", (item,)
        ).fetchone()[0]
        start, end = self.db.execute(
            "SELECT start_at, end_at FROM public.availability_period WHERE item_id = %s", (item,)
        ).fetchone()
        # Both listings: the fixture's 10:00-12:00, and a touching 12:00-14:00 for the third group.
        self.db.execute("INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s,%s,%s)",
                        (free_item, start, end))
        for item_id in (item, free_item):
            self.db.execute("INSERT INTO public.availability_period (item_id, start_at, end_at) VALUES (%s,%s,%s)",
                            (item_id, end, end + timedelta(hours=2)))

        def send_group(start_time="10:00", end_time="12:00"):
            self.login()
            form = dict(self.period, start_time=start_time, end_time=end_time,
                        csrf_token=self.headers["X-CSRF-Token"])
            form["item_id"] = [str(item), str(free_item)]
            result = self.client.post("/requests/groups", data=form)
            self.assertEqual(result.status_code, 303)
            rows = [r for r in self.get("/requests")["items"] if r["group_id"] and r["status"] == "pending"]
            self.assertEqual(len(rows), 2)
            return rows

        # The list marks the group, its size, total and the row that carries its buttons.
        rows = send_group()
        self.assertEqual({r["group_id"] for r in rows}, {rows[0]["group_id"]})
        self.assertEqual([r["group_size"] for r in rows], [2, 2])
        self.assertEqual(rows[0]["group_total"], "7.00")
        self.assertEqual(sorted(r["group_start"] for r in rows), [False, True])
        group = "/requests/groups/" + rows[0]["group_id"]
        member = "/requests/" + rows[0]["request_id"]

        # Single actions refuse a member; other accounts cannot reach the group.
        self.post(member + "/withdraw", 409)
        self.login("owner")
        self.post(member + "/accept", 409)
        self.post(member + "/reject", 409)
        self.post(group + "/withdraw", 404)
        self.login("admin")
        self.post(group + "/accept", 404)
        self.login()
        self.post(group + "/accept", 404)
        self.assertEqual(self.post(group + "/withdraw")["members"], 2)
        self.post(group + "/withdraw", 409)
        self.assertEqual({r["status"] for r in self.get("/requests")["items"]}, {"withdrawn"})

        # Accept all: one loan per listing and one notification for the group.
        rows = send_group()
        self.login("owner")
        incoming = [r for r in self.get("/requests?direction=incoming")["items"] if r["status"] == "pending"]
        self.assertEqual(len(incoming), 2)
        self.assertFalse(any(r["group_conflict"] for r in incoming))
        result = self.post("/requests/groups/" + rows[0]["group_id"] + "/accept")
        self.assertEqual(result["members"], 2)
        self.assertEqual(len(result["loan_ids"]), 2)
        self.assertTrue(all(isinstance(loan_id, str) for loan_id in result["loan_ids"]))
        for loan_id in result["loan_ids"]:
            self.assertEqual(self.get("/loans/" + loan_id)["status"], "awaiting_pickup")
        self.login()
        notices = self.get("/notifications")["items"]
        self.assertEqual([(n["kind"], n["group_size"]) for n in notices], [("accepted", 2)])

        # Reject all, for a later period of the same two listings.
        rows = send_group("12:00", "14:00")
        self.login("owner")
        self.assertEqual(self.post("/requests/groups/" + rows[0]["group_id"] + "/reject")["members"], 2)
        self.login()
        statuses = {r["request_id"]: r["status"] for r in self.get("/requests")["items"]}
        self.assertEqual({statuses[r["request_id"]] for r in rows}, {"rejected"})
        self.assertEqual([(n["kind"], n["group_size"]) for n in self.get("/notifications")["items"]][0],
                         ("rejected", 2))

    def test_reject_and_cancel(self):
        for decision in ("reject", "accept"):
            self.login()
            self.post("/requests", 201, **self.search, expected_price="7.00")
            rid = self.get("/requests")["items"][0]["request_id"]
            self.login("owner")
            result = self.post(f"/requests/{rid}/{decision}")
            if decision == "accept":
                path = "/loans/" + result["loan_id"]
                self.post(path + "/cancel")
                self.assertEqual(self.get(path)["status"], "cancelled")
