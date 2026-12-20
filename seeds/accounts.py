"""Populate an empty account table with sample students and administrators.

Run first, on an empty schema, before the other seed scripts:

    python -m seeds.accounts [--accounts 200] [--seed 302]
    python -m seeds.catalog
    python -m seeds.availability_and_requests
    python -m seeds.reviews

Every account gets its contact_preference row in the same transaction (the deferred trigger
requires it). Names come from fixed Turkish name lists, student numbers follow the ITU format
(150 + entry year + 4 digits) and e-mail addresses are lowercase @itu.edu.tr. A few accounts
are administrators and a few are closed, as planned in Milestone 2 (Section 7).

Sign-in: set SEED_PASSWORD to give every sample account that password. Without it, each run
uses a random password that is never printed, so the sample accounts cannot be signed in to.
Use seeds/demo_data.py for accounts to present with.
"""

import argparse
import os
import random
import secrets

import psycopg
from werkzeug.security import generate_password_hash


FIRST_NAMES = (
    "Ahmet", "Ayşe", "Mehmet", "Elif", "Mustafa", "Zeynep", "Emre", "Merve", "Burak", "Selin",
    "Can", "Ece", "Deniz", "İrem", "Kaan", "Buse", "Oğuz", "Gizem", "Barış", "Ceren",
    "Yusuf", "Defne", "Arda", "Nehir", "Kerem", "Duru", "Alp", "İpek", "Tuna", "Sude",
    "Furkan", "Esra", "Onur", "Melis", "Serkan", "Hazal", "Berk", "Aslı", "Umut", "Dilara",
)
LAST_NAMES = (
    "Yılmaz", "Kaya", "Demir", "Şahin", "Çelik", "Yıldız", "Yıldırım", "Öztürk", "Aydın",
    "Özdemir", "Arslan", "Doğan", "Kılıç", "Aslan", "Çetin", "Kara", "Koç", "Kurt", "Özkan",
    "Şimşek", "Polat", "Korkmaz", "Erdoğan", "Güneş", "Aksoy", "Bulut", "Tekin", "Ünal",
    "Keskin", "Taş", "Erdem", "Güler", "Karaca", "Sarı", "Avcı", "Uçar", "Bozkurt", "Coşkun",
)
ENTRY_YEARS = (20, 21, 22, 23, 24, 25)
ADMIN_COUNT = 3
CLOSED_EVERY = 25  # every 25th student account is closed (8 of 200)
CONTACT_METHODS = ("campus_email", "at_pickup")
PHONE_EVERY = 4  # every 4th account shares a phone number instead (no extra random draws)


def sample_phone_number(student_no):
    """A fictional Turkish mobile number (+90 500 …) derived from the student number."""
    return f"+90500{student_no[-7:]}"
_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def email_local_part(last_name, entry_year, taken):
    """ITU style: surname + entry year (e.g. yilmaz23); a number is added when it is taken."""
    base = f"{last_name.translate(_ASCII).lower()}{entry_year}"
    local, suffix = base, 1
    while local in taken:
        suffix += 1
        local = f"{base}{suffix}"
    taken.add(local)
    return local


def build_accounts(count, rng):
    names, numbers, emails, rows = set(), set(), set(), []
    for index in range(count):
        while True:
            full_name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
            if full_name not in names:
                names.add(full_name)
                break
        entry_year = rng.choice(ENTRY_YEARS)
        while True:
            student_no = f"150{entry_year}{rng.randrange(10_000):04d}"
            if student_no not in numbers:
                numbers.add(student_no)
                break
        last_name = full_name.split(" ", 1)[1]
        email = f"{email_local_part(last_name, entry_year, emails)}@itu.edu.tr"
        role = "admin" if index < ADMIN_COUNT else "student"
        is_active = role == "admin" or (index + 1) % CLOSED_EVERY != 0
        # The random draw is kept for every account, so the generated data (names, numbers,
        # e-mails) stays the same as before the phone option was added.
        contact_method = rng.choice(CONTACT_METHODS)
        phone_number = None
        # Closed accounts have no number: closing an account removes it.
        if is_active and (index + 1) % PHONE_EVERY == 0:
            contact_method, phone_number = "phone", sample_phone_number(student_no)
        rows.append((student_no, email, full_name, role, is_active, contact_method, phone_number))
    return rows


def seed_accounts(connection, rows, password):
    password_hash = generate_password_hash(password)
    with connection.cursor() as cursor:
        cursor.execute("LOCK TABLE public.account IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute("SELECT EXISTS (SELECT 1 FROM public.account)")
        if cursor.fetchone()[0]:
            raise ValueError("The account table already has rows. Use an empty schema.")
        for student_no, email, full_name, role, is_active, contact_method, phone_number in rows:
            cursor.execute(
                """
                INSERT INTO public.account
                    (student_no, email, full_name, password_hash, role, is_active)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING account_id
                """,
                (student_no, email, full_name, password_hash, role, is_active),
            )
            account_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO public.contact_preference (account_id, contact_method, phone_number)
                VALUES (%s, %s, %s)
                """,
                (account_id, contact_method, phone_number),
            )
        cursor.execute(
            """
            SELECT count(*) FILTER (WHERE role = 'admin'),
                   count(*) FILTER (WHERE role = 'student' AND is_active),
                   count(*) FILTER (WHERE NOT is_active)
            FROM public.account
            """
        )
        return cursor.fetchone()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--accounts", type=int, default=200, help="number of sample accounts")
    parser.add_argument("--seed", type=int, default=302, help="random seed")
    args = parser.parse_args(argv)
    if not ADMIN_COUNT + 2 <= args.accounts <= 1_000:
        parser.error(f"--accounts must be between {ADMIN_COUNT + 2} and 1000")

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.exit(1, "Set DATABASE_URL to an empty schema first.\n")
    password = os.getenv("SEED_PASSWORD") or secrets.token_urlsafe(24)
    rows = build_accounts(args.accounts, random.Random(args.seed))
    try:
        with psycopg.connect(database_url) as connection:
            admins, students, closed = seed_accounts(connection, rows, password)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(
        f"Seeded {len(rows)} accounts (seed {args.seed}): {admins} administrators, "
        f"{students} active students, {closed} closed accounts."
    )
    if not os.getenv("SEED_PASSWORD"):
        print("SEED_PASSWORD was not set, so the sample accounts cannot be signed in to.")


if __name__ == "__main__":
    main()
