"""Small, hand-written data set for the demonstration.

Run on an empty database after all migrations:

    python -m seeds.demo_data

DEMO_PASSWORD (at least 8 characters) becomes the password of every demo account, so no
password is stored in the repository. The script refuses to run if an account, category or item
exists. Dates are relative to today in Europe/Istanbul, and everything is inserted with
parameterized raw SQL in one transaction.

Scenarios (the script prints the accounts to sign in with):

    inactive category     Board Games is deactivated after its game was lent. The listing is
                          hidden and its pending request cannot be accepted, but the open loan
                          can still be returned.
    competing requests    Two pending requests for the graphing calculator overlap. Accepting
                          one rejects the other.
    overdue return        The digital multimeter is four days late.
    pickup today          The tennis racket can be handed over today.
    return to confirm     The camera tripod was reported as returned.
    reviews               One completed loan has both reviews, another has none yet.
    category demand       Book stand in Study Supplies has no requests (Q-02).
    empty category        Musical Instruments is active and has 0 listings.
    paid rentals          Some listings have an hourly and a daily price, others are free. Each
                          request stores its total (e.g. the tripod: 7 days x ₺60 = ₺420).
    hourly requests       A 2-hour exam slot for the graphing calculator, a 4-hour projector
                          booking for a club event and two more requests within one day.
    most requested        The graphing calculator has the most requests (sort: Most requested).
    contact methods       Ada and Ceren share their campus e-mail, Deniz a (fictional) phone
                          number, the others meet at the pickup location; the loan page shows
                          the other participant's choice while the loan is open.
"""

import os
import sys
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import psycopg
from werkzeug.security import generate_password_hash

from seeds.availability_and_requests import validate
from services.accounts import PASSWORD_MAX_LENGTH, PASSWORD_MIN_LENGTH


ISTANBUL = ZoneInfo("Europe/Istanbul")
WINDOW_DAYS = 60  # every item is available this many days before and after today

# key: (student number, full name, role, contact method, phone number)
ACCOUNTS = {
    "admin": ("900000001", "Demo Admin", "admin", "at_pickup", None),
    "ada": ("900000002", "Ada Demo", "student", "campus_email", None),
    "baris": ("900000003", "Barış Demo", "student", "at_pickup", None),
    "ceren": ("900000004", "Ceren Demo", "student", "campus_email", None),
    "deniz": ("900000005", "Deniz Demo", "student", "phone", "+905000000005"),
}

INACTIVE_CATEGORY = "Board Games"
CATEGORIES = (
    "Calculators",
    "Textbooks",
    "Lab Equipment",
    "Computer Accessories",
    "Photography",
    "Sports Equipment",
    "Study Supplies",
    "Musical Instruments",  # active, but nobody lists anything in it
    INACTIVE_CATEGORY,
)

# key: (owner, category, title, description, condition, pickup location, listed)
ITEMS = {
    "graphing": ("ada", "Calculators", "Graphing calculator",
                 "Graphing calculator with a protective cover and new batteries.",
                 "good", "Central Library entrance", True),
    "scientific": ("baris", "Calculators", "Scientific calculator",
                   "Non-programmable scientific calculator, suitable for exams.",
                   "fair", "Faculty lobby", True),
    "database_book": ("ada", "Textbooks", "Database systems textbook",
                      "Covers SQL, normalization and transactions. Some pages are highlighted.",
                      "good", "Central Library entrance", True),
    "physics_book": ("ceren", "Textbooks", "Physics textbook",
                     "First-year physics textbook with solved examples.",
                     "worn", "Student Center", True),
    "multimeter": ("baris", "Lab Equipment", "Digital multimeter",
                   "Digital multimeter with test leads and a carrying case.",
                   "good", "Faculty lobby", True),
    "usb_hub": ("deniz", "Computer Accessories", "USB-C hub",
                "USB-C hub with HDMI, two USB-A ports and a card reader.",
                "new", "Student Center", True),
    "keyboard": ("deniz", "Computer Accessories", "Portable keyboard",
                 "Foldable wireless keyboard. Unlisted by its owner.",
                 "fair", "Student Center", False),
    "tripod": ("ceren", "Photography", "Camera tripod",
               "Aluminium tripod, 150 cm, with a phone adapter.",
               "good", "Student Center", True),
    "racket": ("ada", "Sports Equipment", "Tennis racket",
               "Tennis racket with a cover and three balls.",
               "good", "Central Library entrance", True),
    "book_stand": ("baris", "Study Supplies", "Book stand",
                   "Adjustable wooden book stand.",
                   "new", "Faculty lobby", True),
    "chess": ("ceren", INACTIVE_CATEGORY, "Chess set",
              "Wooden chess set with a folding board.",
              "good", "Student Center", True),
    "arduino": ("deniz", "Lab Equipment", "Arduino starter kit",
                "Arduino Uno with a breadboard, jumper wires and a box of sensors.",
                "new", "Faculty lobby", True),
    "projector": ("ada", "Computer Accessories", "Mini projector",
                  "Portable HD projector with an HDMI cable. Good for club events.",
                  "good", "Student Center", True),
    "bicycle": ("baris", "Sports Equipment", "City bicycle",
                "Seven-speed city bicycle with a lock and a helmet.",
                "good", "Central Library entrance", True),
    "lab_coat": ("ceren", "Lab Equipment", "Lab coat (size M)",
                 "Clean cotton lab coat, size M.",
                 "good", "Faculty lobby", True),
    "headphones": ("ceren", "Computer Accessories", "Noise-cancelling headphones",
                   "Over-ear headphones with a carrying case and a spare cable.",
                   "good", "Student Center", True),
}

# key: (hourly price, daily price or None). Listings that are not named here are free.
PRICES = {
    "graphing": (5, 25),
    "multimeter": (6, 30),
    "usb_hub": (2.5, None),  # a day costs 24 hours: ₺60
    "tripod": (15, 60),
    "racket": (4, 20),
    "arduino": (8, 40),
    "projector": (20, 120),
    "bicycle": (10, 60),
    "headphones": (3, None),
}

# (item, borrower, sent, first day, due day, outcome, reviews). Days are relative to today.
# The outcome is the request status, or the loan status if the request was accepted.
# reviews: (rating, comment) by the borrower, then by the owner.
REQUESTS = (
    # Reviews: one completed loan with both reviews, one without any.
    ("database_book", "baris", -32, -30, -24, "completed",
     ((5, "The book was clean and the handover was quick."), (5, "Returned on time."))),
    ("physics_book", "deniz", -22, -20, -15, "completed", ()),
    ("graphing", "ceren", -18, -16, -12, "completed",
     ((4, "Works well, the cover is a little loose."),)),
    # Overdue return.
    ("multimeter", "ada", -13, -11, -4, "active", ()),
    # Handover today, return waiting for confirmation, future booking, cancellation.
    ("racket", "deniz", -3, 0, 3, "awaiting_pickup", ()),
    ("tripod", "baris", -8, -5, 1, "return_reported", ()),
    ("usb_hub", "ada", -2, 7, 10, "awaiting_pickup", ()),
    ("scientific", "ceren", -9, -6, -3, "cancelled", ()),
    # Competing pending requests with overlapping dates.
    ("graphing", "baris", -2, 5, 9, "pending", ()),
    ("graphing", "deniz", -1, 7, 12, "pending", ()),
    # Other decisions.
    ("scientific", "deniz", -5, 4, 6, "rejected", ()),
    ("database_book", "ceren", -4, 10, 14, "withdrawn", ()),
    # Open loan and pending request in the category that is deactivated below.
    ("chess", "ada", -6, -4, 4, "active", ()),
    ("chess", "baris", -1, 10, 12, "pending", ()),
)

# Requests within one day: (item, borrower, sent, day, from hour, to hour, outcome).
HOURLY_REQUESTS = (
    ("graphing", "ceren", -1, 1, 9, 11, "pending"),            # exam slot: 2 h x ₺5 = ₺10
    ("projector", "baris", -1, 2, 18, 22, "awaiting_pickup"),  # club event: 4 h x ₺20 = ₺80
    ("bicycle", "ceren", -2, 3, 10, 16, "pending"),            # 6 h x ₺10 = ₺60 (one day)
    ("arduino", "ceren", 0, 4, 14, 18, "pending"),             # 4 h x ₺8 = ₺32
)



def email_of(key):
    return f"demo.{key}@itu.edu.tr"


class DemoSeeder:
    def __init__(self, connection, today):
        self.connection = connection
        self.today = today
        self.accounts = {}
        self.categories = {}
        self.items = {}

    def day(self, offset):
        return self.today + timedelta(days=offset)

    def at(self, offset, hour):
        return datetime.combine(self.day(offset), time(hour), tzinfo=ISTANBUL)

    def insert(self, query, params):
        return self.connection.execute(query, params).fetchone()[0]

    def add_accounts(self, password):
        for key, (student_no, full_name, role, contact_method, phone_number) in ACCOUNTS.items():
            self.accounts[key] = self.insert(
                """
                INSERT INTO public.account (student_no, email, full_name, password_hash, role)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING account_id
                """,
                (student_no, email_of(key), full_name, generate_password_hash(password), role),
            )
            self.connection.execute(
                """
                INSERT INTO public.contact_preference (account_id, contact_method, phone_number)
                VALUES (%s, %s, %s)
                """,
                (self.accounts[key], contact_method, phone_number),
            )

    def add_catalog(self):
        for name in CATEGORIES:
            self.categories[name] = self.insert(
                "INSERT INTO public.category (name) VALUES (%s) RETURNING category_id", (name,)
            )
        for key, (owner, category, *fields) in ITEMS.items():
            self.items[key] = self.insert(
                """
                INSERT INTO public.item (owner_id, category_id, title, description, condition,
                                         pickup_location, is_listed, hourly_price, daily_price)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING item_id
                """,
                (self.accounts[owner], self.categories[category], *fields,
                 *PRICES.get(key, (None, None))),
            )
            self.connection.execute(
                """
                INSERT INTO public.availability_period (item_id, start_at, end_at)
                VALUES (%s, %s, %s)
                """,
                (self.items[key], self.at(-WINDOW_DAYS, 0), self.at(WINDOW_DAYS + 1, 0)),
            )

    def add_request(self, item, borrower, sent, first, due, outcome, reviews):
        """A request for whole days: from 00:00 on the first day to 00:00 after the due day."""
        self.insert_request(item, borrower, sent, self.at(first, 0), self.at(due + 1, 0),
                            outcome, (first, due, reviews))

    def add_hourly_request(self, item, borrower, sent, day, from_hour, to_hour, outcome):
        """A request within one day. Only pending requests and loans awaiting pickup."""
        assert outcome in ("pending", "awaiting_pickup")
        self.insert_request(item, borrower, sent, self.at(day, from_hour), self.at(day, to_hour),
                            outcome, (day, day, ()))

    def insert_request(self, item, borrower, sent, start_at, end_at, outcome, loan_days):
        owner_id = self.accounts[ITEMS[item][0]]
        borrower_id = self.accounts[borrower]
        is_loan = outcome not in ("pending", "withdrawn", "rejected")
        # Sent at 10:00 and decided at 15:00 the same day. The total price is set by the
        # database trigger from the listing's prices.
        decided_at = self.at(sent, 15) if is_loan or outcome == "rejected" else None
        request_id = self.insert(
            """
            INSERT INTO public.borrow_request
                (item_id, borrower_id, start_at, end_at, status, created_at, decided_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING request_id
            """,
            (self.items[item], borrower_id, start_at, end_at,
             "accepted" if is_loan else outcome, self.at(sent, 10), decided_at),
        )
        if outcome == "rejected":
            self.notify(borrower_id, request_id, "rejected", decided_at)
        if is_loan:
            first, due, reviews = loan_days
            self.add_loan(request_id, owner_id, borrower_id, sent, first, due, outcome, reviews)

    def add_loan(self, request_id, owner_id, borrower_id, sent, first, due, status, reviews):
        # (status, actor, recipient, notification kind, time), as the application writes them.
        steps = [("awaiting_pickup", owner_id, borrower_id, "accepted", self.at(sent, 15))]
        if status == "cancelled":
            steps.append(("cancelled", borrower_id, owner_id, "cancelled", self.at(sent + 1, 9)))
        elif status != "awaiting_pickup":
            steps.append(("active", owner_id, borrower_id, "pickup", self.at(first, 12)))
            # An early return is reported yesterday, never in the future.
            returned = min(due, -1)
            if status in ("return_reported", "completed"):
                steps.append(("return_reported", borrower_id, owner_id, "return_reported",
                              self.at(returned, 14)))
            if status == "completed":
                steps.append(("completed", owner_id, borrower_id, "returned", self.at(returned, 17)))

        times = {step[0]: step[4] for step in steps}
        loan_id = self.insert(
            """
            INSERT INTO public.loan (request_id, status, picked_up_at, return_reported_at, completed_at)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING loan_id
            """,
            (request_id, status, times.get("active"), times.get("return_reported"),
             times.get("completed")),
        )
        for to_status, actor_id, recipient_id, kind, occurred_at in steps:
            self.connection.execute(
                """
                INSERT INTO public.loan_event (loan_id, actor_id, to_status, occurred_at)
                VALUES (%s, %s, %s, %s)
                """,
                (loan_id, actor_id, to_status, occurred_at),
            )
            self.notify(recipient_id, request_id, kind, occurred_at)
        for author_id, (rating, comment) in zip((borrower_id, owner_id), reviews):
            self.connection.execute(
                """
                INSERT INTO public.review (loan_id, author_id, rating, comment, created_at)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (loan_id, author_id, rating, comment, self.at(due + 1, 11)),
            )

    def notify(self, recipient_id, request_id, kind, created_at):
        # Notifications older than a week have been read.
        read_at = created_at + timedelta(hours=1) if created_at < self.at(-7, 0) else None
        self.connection.execute(
            """
            INSERT INTO public.notification (recipient_id, request_id, kind, created_at, read_at)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (recipient_id, request_id, kind, created_at, read_at),
        )

    def deactivate_category(self):
        # The trigger on category unlists its items, as in the application.
        self.connection.execute(
            "UPDATE public.category SET is_active = FALSE WHERE category_id = %s",
            (self.categories[INACTIVE_CATEGORY],),
        )


def seed_demo(connection, password):
    """Insert the demo data in the caller's transaction."""
    has_rows, today = connection.execute(
        """
        SELECT EXISTS (SELECT 1 FROM public.account) OR EXISTS (SELECT 1 FROM public.category)
                   OR EXISTS (SELECT 1 FROM public.item),
               (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date
        """
    ).fetchone()
    if has_rows:
        raise ValueError("The database already has rows. Use an empty database.")

    seeder = DemoSeeder(connection, today)
    seeder.add_accounts(password)
    seeder.add_catalog()
    for request in REQUESTS:
        seeder.add_request(*request)
    for request in HOURLY_REQUESTS:
        seeder.add_hourly_request(*request)
    seeder.deactivate_category()
    if validate(connection):
        raise ValueError("Validation failed; nothing was committed.")


def main():
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        sys.exit("Set DATABASE_URL to an empty database first (see .env.example).")
    password = os.getenv("DEMO_PASSWORD", "")
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        sys.exit(f"Set DEMO_PASSWORD to {PASSWORD_MIN_LENGTH}-{PASSWORD_MAX_LENGTH} characters first.")

    try:
        with psycopg.connect(database_url) as connection:
            seed_demo(connection, password)
    except ValueError as error:
        sys.exit(str(error))
    print(
        f"Seeded {len(CATEGORIES)} categories, {len(ITEMS)} items "
        f"({len(PRICES)} paid) and {len(REQUESTS) + len(HOURLY_REQUESTS)} requests."
    )
    print("Sign in with DEMO_PASSWORD as:")
    for key, (_, _, role, _, _) in ACCOUNTS.items():
        print(f"  {email_of(key)} ({role})")


if __name__ == "__main__":
    main()
