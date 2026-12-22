"""Catalog and hourly/daily prices (FR-03, FR-04, NFR-02, remaining item 6).

Covers the categories page, browse filters and sorting (including "Most requested" and the
price filter), the hourly and daily price of a listing, the total price stored on each
request and the owner's earnings page, and input security: invalid filters, SQL text in parameters, script tags in listing
text, forms without a CSRF token, security headers and the request size limit.

Each test runs in a transaction that is rolled back.

    DATABASE_URL=... python -m unittest tests.test_catalog
"""

import os
import pathlib
import unittest
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import psycopg
from psycopg.errors import CheckViolation
from werkzeug.security import generate_password_hash

from app import create_app
from services.catalog import rental_price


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
class CatalogTests(unittest.TestCase):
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
        self.cur = self.conn.cursor()
        self._build_fixture()

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    # ------------------------------------------------------------------ fixture
    def _build_fixture(self):
        self.owner = self._account("870000001", "cat.owner@itu.edu.tr", "Catalog Owner")
        self.borrower = self._account("870000002", "cat.borrower@itu.edu.tr", "Catalog Borrower")
        self.other = self._account("870000003", "cat.other@itu.edu.tr", "Catalog Other")
        self.admin = self._account("870000004", "cat.admin@itu.edu.tr", "Catalog Admin", "admin")

        self.cur.execute(
            "INSERT INTO public.category (name) VALUES ('Zz Catalog Test') RETURNING category_id"
        )
        self.category = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO public.category (name) VALUES ('Zz Empty Category') RETURNING category_id"
        )
        self.empty_category = self.cur.fetchone()[0]

        self.priced = self._item("Zz Priced Microscope", "good", price=Decimal("10.00"))
        self.free = self._item("Zz Free Ruler", "new")
        self.hidden = self._item("Zz Hidden Lamp", "fair", listed=False)

        self.cur.execute("SELECT statement_timestamp()")
        self.now = self.cur.fetchone()[0].replace(second=0, microsecond=0)

    def _account(self, student_no, email, name, role="student"):
        self.cur.execute(
            """
            INSERT INTO public.account (student_no, email, full_name, password_hash, role)
            VALUES (%s, %s, %s, %s, %s) RETURNING account_id
            """,
            (student_no, email, name, generate_password_hash("testpass123"), role),
        )
        account_id = self.cur.fetchone()[0]
        self.cur.execute(
            "INSERT INTO public.contact_preference (account_id, contact_method) VALUES (%s, 'at_pickup')",
            (account_id,),
        )
        return account_id

    def _item(self, title, condition, *, price=None, listed=True, owner=None):
        self.cur.execute(
            """
            INSERT INTO public.item (owner_id, category_id, title, description, condition,
                                     pickup_location, is_listed, hourly_price)
            VALUES (%s, %s, %s, 'Catalog test item', %s, 'Library', %s, %s)
            RETURNING item_id
            """,
            (owner or self.owner, self.category, title, condition, listed, price),
        )
        return self.cur.fetchone()[0]

    def _request(self, item_id, hours, *, start_in_days=2):
        start_at = self.now + timedelta(days=start_in_days)
        self.cur.execute(
            """
            INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at)
            VALUES (%s, %s, %s, %s) RETURNING request_id, total_price
            """,
            (item_id, self.borrower, start_at, start_at + timedelta(hours=hours)),
        )
        return self.cur.fetchone()

    def _past_request(self, item_id, hours, *, ended_days_ago=2):
        """A request whose period is over: it can no longer be accepted or picked up."""
        start_at = self.now - timedelta(days=ended_days_ago)
        self.cur.execute(
            """
            INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at, created_at)
            VALUES (%s, %s, %s, %s, %s) RETURNING request_id
            """,
            (item_id, self.borrower, start_at, start_at + timedelta(hours=hours),
             start_at - timedelta(days=1)),
        )
        return self.cur.fetchone()[0]

    def _scalar(self, query, params=()):
        self.cur.execute(query, params)
        return self.cur.fetchone()[0]

    # ------------------------------------------------------------------ HTTP helpers
    def _as(self, account_id):
        with self.client.session_transaction() as sess:
            sess.clear()
            if account_id is not None:
                sess["account_id"] = account_id
            sess["csrf_token"] = "test-csrf"

    def _get(self, path):
        return self.client.get(path)

    def _post(self, path, data=None, *, csrf=True):
        form = {"csrf_token": "test-csrf"} if csrf else {}
        return self.client.post(path, data={**form, **(data or {})})

    def _item_form(self, **overrides):
        form = {
            "category_id": str(self.category), "title": "Zz New Listing",
            "description": "A listing from the form", "pickup_location": "Library",
            "condition": "good", "hourly_price": "",
        }
        form.update(overrides)
        return form

    # ------------------------------------------------------------------ categories (FR-03)
    def test_categories_page_counts_only_visible_listings(self):
        self._as(self.borrower)
        page = self._get("/categories").get_data(as_text=True)
        # Two listed items count; the unlisted one does not. Empty categories show 0.
        self.assertIn("Zz Catalog Test</a>", page)
        self.assertRegex(page, r"Zz Catalog Test</a>\s*<span class=\"muted\">\(2 listings\)")
        self.assertRegex(page, r"Zz Empty Category</a>\s*<span class=\"muted\">\(0 listings\)")

    # ------------------------------------------------------------------ browse (FR-04)
    def test_condition_filter_and_result_summary(self):
        self._as(self.borrower)
        page = self._get("/items?q=Zz&condition=new").get_data(as_text=True)
        self.assertIn("Zz Free Ruler", page)
        self.assertNotIn("Zz Priced Microscope", page)
        self.assertIn("1 listing found", page)
        self.assertIn("Clear filters", page)

    def test_most_requested_sort_orders_by_request_count(self):
        for days in (2, 3, 4):
            self._request(self.free, 1, start_in_days=days)
        self._request(self.priced, 1)
        self._as(self.other)
        page = self._get("/items?q=Zz&sort=popular").get_data(as_text=True)
        self.assertLess(page.index("Zz Free Ruler"), page.index("Zz Priced Microscope"))
        self.assertIn("3 requests", page)

    def test_invalid_filters_are_rejected(self):
        self._as(self.borrower)
        for query in ("sort=title;DROP TABLE item", "sort=item_id", "condition=broken",
                      "category=1 OR 1=1"):
            with self.subTest(query=query):
                self.assertEqual(self._get(f"/items?{query}").status_code, 400)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM public.item WHERE item_id = %s",
                                      (self.free,)), 1)

    def test_listing_text_is_escaped(self):
        self._item("<script>alert(1)</script>", "good")
        self._as(self.borrower)
        page = self._get("/items?q=alert").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_owner_name_is_shown_to_other_students(self):
        self._as(self.borrower)
        self.assertIn("Catalog Owner", self._get(f"/items/{self.priced}").get_data(as_text=True))
        self._as(self.owner)
        self.assertNotIn("<dt>Owner</dt>", self._get(f"/items/{self.priced}").get_data(as_text=True))

    # ------------------------------------------------------------------ hourly price (item 6)
    def test_listing_form_saves_hourly_price(self):
        self._as(self.owner)
        cases = {"12,5": Decimal("12.50"), "3.75": Decimal("3.75"), "": None, "0": None}
        for value, expected in cases.items():
            with self.subTest(price=value):
                response = self._post("/items", self._item_form(title=f"Zz Price {value!r}",
                                                                hourly_price=value))
                self.assertEqual(response.status_code, 303)
                stored = self._scalar(
                    "SELECT hourly_price FROM public.item WHERE title = %s", (f"Zz Price {value!r}",)
                )
                self.assertEqual(stored, expected)

    def test_listing_form_rejects_invalid_price(self):
        self._as(self.owner)
        for value in ("abc", "-5", "10001", "1.234", "1e3"):
            with self.subTest(price=value):
                response = self._post("/items", self._item_form(title="Zz Bad Price", hourly_price=value))
                self.assertEqual(response.status_code, 400)
                self.assertIn("per hour", response.get_data(as_text=True))
        self.assertEqual(
            self._scalar("SELECT COUNT(*) FROM public.item WHERE title = 'Zz Bad Price'"), 0
        )

    def test_request_stores_total_price_from_trigger(self):
        _request_id, total = self._request(self.priced, 2.5)
        self.assertEqual(total, Decimal("25.00"))
        _request_id, total = self._request(self.free, 3, start_in_days=5)
        self.assertIsNone(total)

    def test_request_price_ignores_client_value_and_later_price_changes(self):
        start_at = self.now + timedelta(days=2)
        self.cur.execute(
            """
            INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at, total_price)
            VALUES (%s, %s, %s, %s, 0.01) RETURNING request_id, total_price
            """,
            (self.priced, self.borrower, start_at, start_at + timedelta(hours=1)),
        )
        request_id, total = self.cur.fetchone()
        self.assertEqual(total, Decimal("10.00"))

        self.cur.execute("UPDATE public.item SET hourly_price = 99 WHERE item_id = %s", (self.priced,))
        self.assertEqual(
            self._scalar("SELECT total_price FROM public.borrow_request WHERE request_id = %s",
                         (request_id,)),
            Decimal("10.00"),
        )
        with self.assertRaises(CheckViolation), self.conn.transaction():
            self.cur.execute(
                "UPDATE public.borrow_request SET total_price = 1 WHERE request_id = %s", (request_id,)
            )

    def test_daily_price_caps_whole_days_and_extra_hours(self):
        self.cur.execute(
            "UPDATE public.item SET daily_price = 60 WHERE item_id = %s", (self.priced,)
        )  # ₺10/hour, ₺60/day
        cases = {2: "20.00", 7: "60.00", 24: "60.00", 26: "80.00", 72: "180.00", 79: "240.00"}
        for index, (hours, expected) in enumerate(cases.items()):
            with self.subTest(hours=hours):
                _request_id, total = self._request(self.priced, hours, start_in_days=2 + 4 * index)
                self.assertEqual(total, Decimal(expected))

    def test_python_price_matches_database_function(self):
        for hourly, daily in ((Decimal("2.50"), None), (Decimal("10"), Decimal("60")),
                              (Decimal("7.35"), Decimal("100"))):
            for hours in (1, 2.5, 23, 24, 25, 49.75, 168):
                with self.subTest(hourly=hourly, daily=daily, hours=hours):
                    database = self._scalar(
                        "SELECT public.rental_price(%s, %s, %s, %s)",
                        (hourly, daily, self.now, self.now + timedelta(hours=hours)),
                    )
                    self.assertEqual(rental_price(hourly, daily, Decimal(str(hours))), database)

    def test_listing_form_validates_daily_price(self):
        self._as(self.owner)
        ok = self._post("/items", self._item_form(title="Zz Daily", hourly_price="5", daily_price="30"))
        self.assertEqual(ok.status_code, 303)
        self.cur.execute("SELECT hourly_price, daily_price FROM public.item WHERE title = 'Zz Daily'")
        self.assertEqual(self.cur.fetchone(), (Decimal("5.00"), Decimal("30.00")))
        for hourly, daily in (("", "30"), ("5", "121"), ("5", "abc")):
            with self.subTest(hourly=hourly, daily=daily):
                response = self._post("/items", self._item_form(
                    title="Zz Bad Daily", hourly_price=hourly, daily_price=daily))
                self.assertEqual(response.status_code, 400)
                self.assertIn('id="error-daily_price"', response.get_data(as_text=True))
        with self.assertRaises(CheckViolation), self.conn.transaction():
            self.cur.execute("UPDATE public.item SET daily_price = 999 WHERE item_id = %s", (self.priced,))

    def test_price_filter(self):
        self._item("Zz Cheap Pencil", "good", price=Decimal("2.00"))
        self._as(self.borrower)
        cases = {
            "price=free": {"Zz Free Ruler"},
            "price=paid": {"Zz Priced Microscope", "Zz Cheap Pencil"},
            "max_price=5": {"Zz Free Ruler", "Zz Cheap Pencil"},
            "price=paid&max_price=5": {"Zz Cheap Pencil"},
        }
        titles = {"Zz Free Ruler", "Zz Priced Microscope", "Zz Cheap Pencil"}
        for query, expected in cases.items():
            with self.subTest(query=query):
                page = self._get(f"/items?q=Zz&{query}").get_data(as_text=True)
                self.assertEqual({title for title in titles if title in page}, expected)
        page = self._get("/items?q=Zz&max_price=0").get_data(as_text=True)
        self.assertEqual({title for title in titles if title in page}, {"Zz Free Ruler"})
        for query in ("price=cheap", "max_price=-1", "max_price=abc"):
            with self.subTest(query=query):
                self.assertEqual(self._get(f"/items?{query}").status_code, 400)

    def test_listing_page_shows_hourly_and_daily_rates(self):
        self.cur.execute("UPDATE public.item SET daily_price = 60 WHERE item_id = %s", (self.priced,))
        self._as(self.borrower)
        page = self._get(f"/items/{self.priced}").get_data(as_text=True)
        self.assertIn("₺10.00/hour · ₺60.00/day", page)
        self.assertIn("₺180.00", page)  # 3 days
        self.assertIn("Free to borrow", self._get(f"/items/{self.free}").get_data(as_text=True))

    # ------------------------------------------------------------------ NFR-02 headers
    def test_security_headers_and_request_size_limit(self):
        self._as(self.borrower)
        response = self._get("/items")
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response.headers["X-Frame-Options"], "DENY")
        self._as(self.owner)
        too_big = self._post("/items", self._item_form(title="Zz Too Big", description="x" * (300 * 1024)))
        self.assertEqual(too_big.status_code, 413)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM public.item WHERE title = 'Zz Too Big'"), 0)

    def test_longest_valid_description_fits_the_request_limit(self):
        self._as(self.owner)
        description = ("Çok güzel ğüşıöç 🎉\n" * 500)[:10000]
        response = self._post("/items", self._item_form(title="Zz Long", description=description))
        self.assertEqual(response.status_code, 303)

    def test_forms_without_csrf_token_change_nothing(self):
        self._as(self.owner)
        response = self._post("/items", self._item_form(title="Zz No Token"), csrf=False)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self._scalar("SELECT COUNT(*) FROM public.item WHERE title = 'Zz No Token'"), 0)

    def _submit_request(self, item_id, expected_price):
        start_at = self.now + timedelta(days=3)
        end_at = start_at + timedelta(hours=2)
        self.cur.execute(
            """
            INSERT INTO public.availability_period (item_id, start_at, end_at)
            SELECT %s, %s, %s
            WHERE NOT EXISTS (SELECT 1 FROM public.availability_period WHERE item_id = %s)
            """,
            (item_id, self.now + timedelta(days=1), self.now + timedelta(days=10), item_id),
        )
        local = lambda moment: moment.astimezone(ZoneInfo("Europe/Istanbul"))
        form = {
            "item_id": str(item_id),
            "start_date": local(start_at).strftime("%Y-%m-%d"), "start_time": local(start_at).strftime("%H:%M"),
            "end_date": local(end_at).strftime("%Y-%m-%d"), "end_time": local(end_at).strftime("%H:%M"),
            "expected_price": expected_price,
        }
        return self._post("/requests", form)

    def test_request_is_refused_when_the_price_changed(self):
        self._as(self.borrower)
        # ₺10/hour for 2 hours is ₺20; the owner raised the price after the page was shown.
        self.cur.execute("UPDATE public.item SET hourly_price = 50 WHERE item_id = %s", (self.priced,))
        response = self._submit_request(self.priced, "20.00")
        self.assertEqual(response.status_code, 400)
        self.assertIn("now ₺100.00", response.get_data(as_text=True))
        count = "SELECT COUNT(*) FROM public.borrow_request WHERE item_id = %s"
        self.assertEqual(self._scalar(count, (self.priced,)), 0)
        self.assertEqual(self._submit_request(self.priced, "100.00").status_code, 303)
        self.assertEqual(self._scalar(count, (self.priced,)), 1)
        self.assertEqual(self._submit_request(self.free, "free").status_code, 303)

    def test_prices_are_shown_on_listing_and_requests(self):
        self._request(self.priced, 2)
        self._as(self.borrower)
        self.assertIn("₺10.00/hour", self._get(f"/items/{self.priced}").get_data(as_text=True))
        self.assertIn("Free", self._get(f"/items/{self.free}").get_data(as_text=True))
        self.assertIn("₺20.00", self._get("/requests?direction=outgoing").get_data(as_text=True))

    # ------------------------------------------------------------------ owner earnings
    def _decided(self, request_id, status, loan_status=None):
        """Mark a request decided and, for an accepted one, open its loan in loan_status."""
        self.cur.execute(
            "UPDATE public.borrow_request SET status = %s, decided_at = now() WHERE request_id = %s",
            (status, request_id),
        )
        if loan_status is None:
            return
        picked = loan_status in ("active", "return_reported", "completed")
        returned = loan_status in ("return_reported", "completed")
        self.cur.execute(
            """
            INSERT INTO public.loan (request_id, status, picked_up_at, return_reported_at, completed_at)
            VALUES (%s, %s,
                    CASE WHEN %s THEN now() END,
                    CASE WHEN %s THEN now() END,
                    CASE WHEN %s THEN now() END)
            """,
            (request_id, loan_status, picked, returned, loan_status == "completed"),
        )

    def test_earnings_sum_paid_requests_by_state(self):
        # ₺10/hour. Payment is settled at pickup, so picked-up loans are earned: completed 2 h
        # and active 3 h (₺50). Awaiting pickup 6 h is booked (₺60), pending 1 h is pending
        # (₺10). Rejected (4 h), cancelled (7 h), an expired pending request (8 h), free and
        # other owners' requests are not counted.
        completed, _ = self._request(self.priced, 2, start_in_days=2)
        active, _ = self._request(self.priced, 3, start_in_days=3)
        awaiting, _ = self._request(self.priced, 6, start_in_days=7)
        self._request(self.priced, 1, start_in_days=4)
        rejected, _ = self._request(self.priced, 4, start_in_days=5)
        cancelled, _ = self._request(self.priced, 7, start_in_days=6)
        # Pending 8 h whose period is over, and an accepted 9 h loan never picked up in time.
        self._past_request(self.priced, 8)
        self._decided(self._past_request(self.priced, 9, ended_days_ago=3), "accepted", "awaiting_pickup")
        self._decided(completed, "accepted", "completed")
        self._decided(active, "accepted", "active")
        self._decided(awaiting, "accepted", "awaiting_pickup")
        self._decided(rejected, "rejected")
        self._decided(cancelled, "accepted", "cancelled")
        self._request(self.free, 2)
        others = self._item("Zz Other Owner Tent", "good", price=Decimal("7.00"), owner=self.other)
        self._request(others, 2)

        self._as(self.owner)
        response = self._get("/items/earnings")
        self.assertEqual(response.status_code, 200)
        page = response.get_data(as_text=True)
        for text in ("₺50.00", "₺60.00", "₺10.00", "2 picked-up loans", "1 loan awaiting pickup",
                     "1 request to decide", "Zz Priced Microscope"):
            self.assertIn(text, page)
        for text in ("₺40.00", "₺70.00", "₺80.00", "₺90.00", "₺150.00", "Zz Free Ruler",
                     "Zz Other Owner Tent"):
            self.assertNotIn(text, page)

        # My listings counts only the requests the owner can still decide.
        listings = self._get("/items/mine").get_data(as_text=True)
        self.assertIn("1 pending request</a> waiting for your decision", listings)

    def test_earnings_date_range_keeps_rentals_starting_in_it(self):
        # ₺10/hour: completed in 2 days (2 h), active in 3 days (3 h), pending in 4 days (1 h).
        completed, _ = self._request(self.priced, 2, start_in_days=2)
        active, _ = self._request(self.priced, 3, start_in_days=3)
        self._request(self.priced, 1, start_in_days=4)
        self._decided(completed, "accepted", "completed")
        self._decided(active, "accepted", "active")
        istanbul = ZoneInfo("Europe/Istanbul")
        day = lambda days: (self.now + timedelta(days=days)).astimezone(istanbul).date().isoformat()

        self._as(self.owner)
        # Only the rental that starts on day 3 (Istanbul date).
        page = self._get(f"/items/earnings?start_date={day(3)}&end_date={day(3)}").get_data(as_text=True)
        self.assertIn("₺30.00", page)
        self.assertIn("1 picked-up loan", page)
        self.assertIn("0 loans awaiting pickup", page)
        self.assertIn("0 requests to decide", page)
        self.assertNotIn("₺20.00", page)
        # An open start keeps everything up to the end date.
        page = self._get(f"/items/earnings?end_date={day(3)}").get_data(as_text=True)
        self.assertIn("₺50.00", page)
        self.assertIn("2 picked-up loans", page)
        self.assertIn("0 requests to decide", page)
        # A range without rentals.
        page = self._get(f"/items/earnings?start_date={day(30)}").get_data(as_text=True)
        self.assertIn("No paid rentals of your listings start in this date range", page)

    def test_earnings_date_range_rejects_bad_input(self):
        self._as(self.owner)
        for query in ("start_date=2026-13-01", "start_date=20261221", "end_date=x' OR 1=1--",
                      "start_date=2026-12-10&end_date=2026-12-01"):
            response = self._get("/items/earnings?" + query)
            self.assertEqual(response.status_code, 400, query)
            # The message is shown next to the date fields, on the earnings page itself.
            page = response.get_data(as_text=True)
            self.assertIn('id="error-dates"', page)
            self.assertIn("Showing all dates.", page)
            self.assertIn("<dt>Earned</dt>", page)

    def test_category_demand_shows_date_errors_on_its_form(self):
        self._as(self.admin)
        response = self._get("/admin/category-demand?start_date=2026-12-10&end_date=2026-12-01")
        self.assertEqual(response.status_code, 400)
        page = response.get_data(as_text=True)
        self.assertIn("The end date must be on or after the start date.", page)
        self.assertIn('name="start_date" value="2026-12-10"', page)

    def test_earnings_by_month(self):
        # ₺10/hour: picked-up loans starting in two different months, pending in the second.
        first, _ = self._request(self.priced, 2, start_in_days=2)
        second, _ = self._request(self.priced, 3, start_in_days=40)
        self._request(self.priced, 1, start_in_days=41)
        self._decided(first, "accepted", "completed")
        self._decided(second, "accepted", "active")
        istanbul = ZoneInfo("Europe/Istanbul")
        month = lambda days: (self.now + timedelta(days=days)).astimezone(istanbul).strftime("%B %Y")

        self._as(self.owner)
        page = self._get("/items/earnings").get_data(as_text=True)
        months = page[page.index("By month"):]
        self.assertLess(months.index(month(2)), months.index(month(40)))
        self.assertIn(f"{month(2)}</th>\n            <td>₺20.00", months)
        self.assertIn(f"{month(40)}</th>\n            <td>₺30.00", months)
        # The listing row and the total still sum both months.
        self.assertIn("₺50.00", page)

    def test_listing_page_shows_its_earnings_to_the_owner_only(self):
        loan, _ = self._request(self.priced, 2, start_in_days=2)
        self._decided(loan, "accepted", "completed")
        self._request(self.priced, 1, start_in_days=3)
        self._as(self.owner)
        page = self._get(f"/items/{self.priced}").get_data(as_text=True)
        self.assertIn("Earnings from this listing", page)
        self.assertIn("₺20.00", page)
        self.assertIn("1 request to decide", page)
        self._as(self.borrower)
        self.assertNotIn("Earnings from this listing", self._get(f"/items/{self.priced}").get_data(as_text=True))
        self._as(self.admin)
        self.assertNotIn("Earnings from this listing", self._get(f"/items/{self.priced}").get_data(as_text=True))

    def test_my_listings_show_pending_request_count(self):
        self._request(self.priced, 2, start_in_days=2)
        self._request(self.priced, 3, start_in_days=3)
        decided, _ = self._request(self.priced, 1, start_in_days=4)
        self._decided(decided, "rejected")
        self._as(self.owner)
        page = self._get("/items/mine").get_data(as_text=True)
        self.assertIn("2 pending requests</a> waiting for your decision", page)
        self.assertNotIn("3 pending requests", page)

    def test_earnings_page_without_paid_requests(self):
        self._as(self.other)
        page = self._get("/items/earnings").get_data(as_text=True)
        self.assertIn("No paid requests for your listings yet", page)
        self.assertIn("₺0.00", page)

    def test_earnings_page_requires_sign_in(self):
        self._as(None)
        self.assertIn(self._get("/items/earnings").status_code, (302, 303, 401))

    # ------------------------------------------------------------------ removing a listing
    def _statuses(self, item_id):
        self.cur.execute(
            "SELECT status FROM public.borrow_request WHERE item_id = %s ORDER BY request_id", (item_id,)
        )
        return [row[0] for row in self.cur.fetchall()]

    def _rejection_notices(self, item_id):
        return self._scalar(
            """
            SELECT COUNT(*) FROM public.notification AS n
            JOIN public.borrow_request AS br USING (request_id)
            WHERE br.item_id = %s AND n.kind = 'listing_removed' AND n.recipient_id = br.borrower_id
            """,
            (item_id,),
        )

    def test_removing_a_listing_rejects_its_pending_requests(self):
        accepted, _ = self._request(self.priced, 2, start_in_days=2)
        self._decided(accepted, "accepted", "completed")
        self._request(self.priced, 1, start_in_days=3)
        self._request(self.priced, 3, start_in_days=4)

        self._as(self.owner)
        response = self._post(f"/items/{self.priced}/delete")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self._statuses(self.priced), ["accepted", "rejected", "rejected"])
        self.assertEqual(self._rejection_notices(self.priced), 2)
        self.assertFalse(self._scalar("SELECT is_listed FROM public.item WHERE item_id = %s", (self.priced,)))
        page = self.client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("2 pending requests were rejected", page)

    def test_removing_a_listing_closes_every_pending_request_with_a_removal_notice(self):
        # A request whose period is over is rejected too, so none of them stays pending.
        self._past_request(self.priced, 2)
        self._request(self.priced, 1, start_in_days=3)
        self._as(self.owner)
        response = self._post(f"/items/{self.priced}/delete")
        self.assertEqual(self._statuses(self.priced), ["rejected", "rejected"])
        self.assertEqual(self._rejection_notices(self.priced), 2)
        page = self.client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("2 pending requests were rejected", page)
        # The borrower is told that the listing was removed, not that the owner said no.
        self._as(self.borrower)
        inbox = self._get("/notifications").get_data(as_text=True)
        self.assertIn("was rejected because the listing was removed.", inbox)
        self.assertNotIn("Zz Priced Microscope</strong> was rejected.", inbox)

    def test_a_listing_with_an_open_loan_cannot_be_removed(self):
        for loan_status in ("awaiting_pickup", "active", "return_reported"):
            with self.subTest(loan_status=loan_status):
                item = self._item(f"Zz Open Loan {loan_status}", "good", price=Decimal("3.00"))
                accepted, _ = self._request(item, 2, start_in_days=2)
                self._decided(accepted, "accepted", loan_status)
                pending, _ = self._request(item, 1, start_in_days=5)
                self._as(self.owner)
                response = self._post(f"/items/{item}/delete")
                self.assertEqual(response.status_code, 409)
                self.assertIn("Cancel the loans awaiting pickup", response.get_data(as_text=True))
                # Nothing changed: still listed, the other request still pending.
                self.assertTrue(self._scalar("SELECT is_listed FROM public.item WHERE item_id = %s", (item,)))
                self.assertEqual(
                    self._scalar("SELECT status FROM public.borrow_request WHERE request_id = %s", (pending,)),
                    "pending",
                )

    def test_a_listing_whose_loans_are_over_can_be_removed(self):
        for loan_status in ("completed", "cancelled"):
            with self.subTest(loan_status=loan_status):
                item = self._item(f"Zz Closed Loan {loan_status}", "good")
                accepted, _ = self._request(item, 2, start_in_days=2)
                self._decided(accepted, "accepted", loan_status)
                self._as(self.owner)
                self.assertEqual(self._post(f"/items/{item}/delete").status_code, 303)
                self.assertFalse(self._scalar("SELECT is_listed FROM public.item WHERE item_id = %s", (item,)))

    def test_removing_a_listing_without_pending_requests_says_nothing_was_rejected(self):
        loan, _ = self._request(self.priced, 2, start_in_days=2)
        self._decided(loan, "accepted", "completed")
        self._as(self.owner)
        response = self._post(f"/items/{self.priced}/delete")
        page = self.client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("Listing removed. Its request history was kept.", page)
        self.assertNotIn("rejected", page)

    def test_admin_removal_rejects_pending_requests(self):
        self._request(self.priced, 1)
        self._as(self.admin)
        response = self._post(f"/admin/items/{self.priced}/unlist")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self._statuses(self.priced), ["rejected"])
        self.assertEqual(self._rejection_notices(self.priced), 1)
        page = self.client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("1 pending request was rejected", page)

    def test_removing_a_listing_rejects_its_whole_request_group(self):
        # A pending group of two listings of the owner, plus a single request for the first.
        partner_item = self._item("Zz Group Partner Lamp", "good", price=Decimal("4.00"))
        start_at = self.now + timedelta(days=3)
        members = []
        for item_id in (self.priced, partner_item):
            self.cur.execute(
                """
                INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at)
                VALUES (%s, %s, %s, %s) RETURNING request_id
                """,
                (item_id, self.borrower, start_at, start_at + timedelta(hours=2)),
            )
            members.append(self.cur.fetchone()[0])
        self.cur.execute("INSERT INTO public.request_group DEFAULT VALUES RETURNING group_id")
        group_id = self.cur.fetchone()[0]
        for request_id in members:
            self.cur.execute(
                "INSERT INTO public.request_group_member (group_id, request_id) VALUES (%s, %s)",
                (group_id, request_id),
            )
        single, _ = self._request(self.priced, 1, start_in_days=5)

        self._as(self.owner)
        self.assertEqual(self._post(f"/items/{self.priced}/delete").status_code, 303)
        # The group rules are deferred to commit; check them now.
        self.cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
        self.cur.execute(
            "SELECT request_id, status FROM public.borrow_request WHERE request_id = ANY(%s)",
            (members + [single],),
        )
        self.assertEqual({status for _, status in self.cur.fetchall()}, {"rejected"})
        # One notification for the group (on its first request) and one for the single request.
        self.cur.execute(
            "SELECT request_id FROM public.notification WHERE kind = 'listing_removed' AND request_id = ANY(%s)",
            (members + [single],),
        )
        self.assertEqual(sorted(row[0] for row in self.cur.fetchall()), sorted([min(members), single]))
        self._as(self.borrower)
        inbox = self._get("/notifications").get_data(as_text=True)
        self.assertIn("and 1 other listing was rejected because one of these listings was removed.", inbox)

    def test_owner_unlist_keeps_pending_requests_and_says_so(self):
        self._request(self.priced, 1, start_in_days=2)
        self._request(self.priced, 2, start_in_days=3)
        self._as(self.owner)
        response = self._post(f"/items/{self.priced}/unlist")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self._statuses(self.priced), ["pending", "pending"])
        self.assertEqual(self._rejection_notices(self.priced), 0)
        page = self.client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("2 pending requests are still waiting", page)

    def test_owner_unlist_does_not_count_requests_whose_period_is_over(self):
        self._request(self.priced, 1, start_in_days=2)
        self._past_request(self.priced, 2)
        self._as(self.owner)
        response = self._post(f"/items/{self.priced}/unlist")
        page = self.client.get(response.headers["Location"]).get_data(as_text=True)
        self.assertIn("1 pending request is still waiting", page)


if __name__ == "__main__":
    unittest.main()
