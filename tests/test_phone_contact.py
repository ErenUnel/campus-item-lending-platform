"""Phone number as a contact method (FR-02, migration 20261221120000_add_phone_contact_preference).

Run with DATABASE_URL pointing to a migrated test database. Every test rolls back.

    DATABASE_URL=... python -m unittest tests.test_phone_contact
"""
import os
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch

import psycopg
from psycopg.errors import CheckViolation
from werkzeug.security import generate_password_hash

from app import create_app
from services.accounts import normalize_phone_number
from services.availability import ISTANBUL

PASSWORD = "phone-test-pass"
OWNER_PHONE = "+905321234567"


class NormalizePhoneNumberTests(unittest.TestCase):
    def test_accepted_forms_become_e164(self):
        for raw in ("0532 123 45 67", "532 123 45 67", "+90 532 123 45 67", "0090 532 123 45 67",
                    "(0532) 123-45-67", "0532.123.45.67", "+905321234567"):
            with self.subTest(raw=raw):
                self.assertEqual(normalize_phone_number(raw), OWNER_PHONE)
        self.assertEqual(normalize_phone_number("+44 20 7946 0958"), "+442079460958")

    def test_invalid_numbers(self):
        for raw in ("", "abc", "12345", "0532 123 45", "+0532123456", "905321234567",
                    "+90532123456789012", "0532-123-45-67 ext 2", "<script>"):
            with self.subTest(raw=raw):
                self.assertIsNone(normalize_phone_number(raw))


@unittest.skipUnless(os.getenv("DATABASE_URL"), "PostgreSQL integration tests require DATABASE_URL")
class PhoneContactTests(unittest.TestCase):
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

        self.owner = self._account("875550001", "phone.owner@itu.edu.tr", "Phone Owner",
                                   "phone", OWNER_PHONE)
        self.borrower = self._account("875550002", "phone.borrower@itu.edu.tr", "Phone Borrower",
                                      "at_pickup", None)
        category = db.execute(
            "INSERT INTO public.category (name) VALUES ('Phone test') RETURNING category_id"
        ).fetchone()[0]
        item = db.execute(
            """INSERT INTO public.item (owner_id, category_id, title, description, condition,
                                        pickup_location, is_listed)
               VALUES (%s, %s, 'Phone test calculator', 'A calculator', 'good', 'Library', TRUE)
               RETURNING item_id""",
            (self.owner, category),
        ).fetchone()[0]
        start = (datetime.now(ISTANBUL) + timedelta(days=2)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        request_id = db.execute(
            """INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at)
               VALUES (%s, %s, %s, %s) RETURNING request_id""",
            (item, self.borrower, start, start + timedelta(hours=2)),
        ).fetchone()[0]
        db.execute(
            "UPDATE public.borrow_request SET status = 'accepted', decided_at = now() WHERE request_id = %s",
            (request_id,),
        )
        self.loan = db.execute(
            "INSERT INTO public.loan (request_id) VALUES (%s) RETURNING loan_id", (request_id,)
        ).fetchone()[0]

    # ------------------------------------------------------------------ helpers
    def _account(self, student_no, email, name, method, phone):
        account_id = self.db.execute(
            """INSERT INTO public.account (student_no, email, full_name, password_hash)
               VALUES (%s, %s, %s, %s) RETURNING account_id""",
            (student_no, email, name, generate_password_hash(PASSWORD)),
        ).fetchone()[0]
        self.db.execute(
            "INSERT INTO public.contact_preference (account_id, contact_method, phone_number) VALUES (%s, %s, %s)",
            (account_id, method, phone),
        )
        return account_id

    def _session(self, account_id=None):
        with self.client.session_transaction() as session:
            if account_id is not None:
                session.clear()
                session["account_id"] = account_id
            session["csrf_token"] = "test-csrf"

    def _post(self, path, data):
        return self.client.post(path, data={"csrf_token": "test-csrf", **data})

    def _preference(self, account_id):
        return self.db.execute(
            "SELECT contact_method, phone_number FROM public.contact_preference WHERE account_id = %s",
            (account_id,),
        ).fetchone()

    def _registration(self, **overrides):
        data = {
            "full_name": "Phone Newcomer", "student_no": "875550009",
            "email": "phone.newcomer@itu.edu.tr", "password": PASSWORD,
            "password_confirm": PASSWORD, "contact_method": "phone",
            "phone_number": "0532 765 43 21",
        }
        data.update(overrides)
        self._session()
        return self._post("/auth/register", data)

    # ------------------------------------------------------------------ database
    def test_database_requires_a_number_exactly_for_phone(self):
        bad = {
            "phone without a number": ("phone", None),
            "number with another method": ("campus_email", "+905321234567"),
            "number not in E.164 form": ("phone", "0532 123 45 67"),
            "unknown method": ("sms", None),
        }
        for label, (method, phone) in bad.items():
            for table in ("contact_preference", "pending_registration"):
                with self.subTest(label=label, table=table), self.assertRaises(CheckViolation):
                    with self.db.transaction():
                        if table == "contact_preference":
                            self.db.execute(
                                "UPDATE public.contact_preference SET contact_method = %s, phone_number = %s WHERE account_id = %s",
                                (method, phone, self.borrower),
                            )
                        else:
                            self.db.execute(
                                """INSERT INTO public.pending_registration
                                       (student_no, email, full_name, password_hash, contact_method,
                                        phone_number, code_hash, expires_at)
                                   VALUES ('875550010', 'phone.pending@itu.edu.tr', 'Pending',
                                           'hash', %s, %s, 'hash', now() + interval '15 minutes')""",
                                (method, phone),
                            )

    # ------------------------------------------------------------------ registration
    def test_register_with_a_phone_number(self):
        response = self._registration()
        self.assertEqual(response.status_code, 303)
        pending = self.db.execute(
            "SELECT contact_method, phone_number FROM public.pending_registration WHERE email = %s",
            ("phone.newcomer@itu.edu.tr",),
        ).fetchone()
        self.assertEqual(pending, ("phone", "+905327654321"))

        code = self.mail.call_args.args[1]
        self._session()
        self.assertEqual(self._post("/auth/verify", {"code": code}).status_code, 303)
        account_id = self.db.execute(
            "SELECT account_id FROM public.account WHERE email = %s AND is_active",
            ("phone.newcomer@itu.edu.tr",),
        ).fetchone()[0]
        self.assertEqual(self._preference(account_id), ("phone", "+905327654321"))

    def test_registration_refuses_a_missing_or_invalid_number(self):
        for phone, message in (("", "Enter the phone number to share"),
                               ("12345", "Enter a valid phone number")):
            with self.subTest(phone=phone):
                response = self._registration(phone_number=phone)
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.get_data(as_text=True))
        self.assertIsNone(self.db.execute(
            "SELECT 1 FROM public.pending_registration WHERE email = 'phone.newcomer@itu.edu.tr'"
        ).fetchone())
        self.mail.assert_not_called()

    def test_registration_without_phone_ignores_a_typed_number(self):
        self._registration(contact_method="at_pickup")
        pending = self.db.execute(
            "SELECT contact_method, phone_number FROM public.pending_registration WHERE email = %s",
            ("phone.newcomer@itu.edu.tr",),
        ).fetchone()
        self.assertEqual(pending, ("at_pickup", None))

    # ------------------------------------------------------------------ profile
    def test_profile_sets_and_removes_the_number(self):
        self._session(self.borrower)
        response = self._post("/account/edit", {"full_name": "Phone Borrower",
                                                "contact_method": "phone",
                                                "phone_number": "+90 (533) 111 22 33"})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self._preference(self.borrower), ("phone", "+905331112233"))
        self.assertIn("+905331112233", self.client.get("/account").get_data(as_text=True))

        self._post("/account/edit", {"full_name": "Phone Borrower", "contact_method": "campus_email",
                                     "phone_number": "+905331112233"})
        self.assertEqual(self._preference(self.borrower), ("campus_email", None))

    def test_profile_keeps_the_old_number_when_the_new_one_is_invalid(self):
        self._session(self.owner)
        response = self._post("/account/edit", {"full_name": "Phone Owner",
                                                "contact_method": "phone", "phone_number": "abc"})
        self.assertEqual(response.status_code, 400)
        self.assertIn('value="abc"', response.get_data(as_text=True))
        self.assertEqual(self._preference(self.owner), ("phone", OWNER_PHONE))

    # ------------------------------------------------------------------ loan page
    def test_loan_page_shows_the_number_only_while_the_loan_is_open(self):
        self._session(self.borrower)
        page = self.client.get(f"/loans/{self.loan}").get_data(as_text=True)
        self.assertIn(f'href="tel:{OWNER_PHONE}"', page)

        # The owner sees no number: the borrower meets at the pickup location.
        self._session(self.owner)
        page = self.client.get(f"/loans/{self.loan}").get_data(as_text=True)
        self.assertNotIn("tel:", page)
        self.assertIn("prefers to meet at the item", page)

        self.db.execute(
            """UPDATE public.loan SET status = 'completed', picked_up_at = now(),
                   return_reported_at = now(), completed_at = now() WHERE loan_id = %s""",
            (self.loan,),
        )
        self._session(self.borrower)
        page = self.client.get(f"/loans/{self.loan}").get_data(as_text=True)
        self.assertNotIn(OWNER_PHONE, page)

    def test_other_accounts_never_see_the_number(self):
        stranger = self._account("875550003", "phone.stranger@itu.edu.tr", "Stranger", "at_pickup", None)
        self._session(stranger)
        response = self.client.get(f"/loans/{self.loan}")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn(OWNER_PHONE, response.get_data(as_text=True))

    # ------------------------------------------------------------------ closing
    def test_closing_the_account_removes_the_number(self):
        self.db.execute(
            "UPDATE public.loan SET status = 'cancelled' WHERE loan_id = %s", (self.loan,)
        )
        self._session(self.owner)
        response = self._post("/account/close", {"password": PASSWORD})
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self._preference(self.owner), ("at_pickup", None))

    # ------------------------------------------------------------------ mobile API
    def test_mobile_profile_and_loan_screen(self):
        csrf = self.client.get("/api/v1/session").json["csrf"]
        login = self.client.post("/api/v1/login", headers={"X-CSRF-Token": csrf},
                                 json={"email": "phone.borrower@itu.edu.tr", "password": PASSWORD})
        self.assertEqual(login.status_code, 200)
        headers = {"X-CSRF-Token": login.json["csrf"]}

        self.assertEqual(self.client.get(f"/api/v1/loans/{self.loan}").json["other_party_phone"],
                         OWNER_PHONE)
        edit = self.client.post("/api/v1/account/edit", headers=headers,
                                json={"full_name": "Phone Borrower", "contact_method": "phone",
                                      "phone_number": "0544 000 11 22"})
        self.assertEqual(edit.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/account").json["phone_number"], "+905440001122")

        invalid = self.client.post("/api/v1/account/edit", headers=headers,
                                   json={"full_name": "Phone Borrower", "contact_method": "phone",
                                         "phone_number": ""})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("phone_number", invalid.json["fields"])


if __name__ == "__main__":
    unittest.main()
