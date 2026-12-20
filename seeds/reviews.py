"""Sample reviews for the completed loans of the benchmark data (FR-09, Q-05).

Run last, after the other seed scripts:

    python -m seeds.accounts
    python -m seeds.catalog
    python -m seeds.availability_and_requests
    python -m seeds.reviews [--reviews 6000] [--seed 302]

The benchmark workload has about 3,500 completed loans, so up to about 7,000 reviews fit: each
participant (owner and borrower) can review a completed loan once. The script picks the requested
number of (loan, author) pairs at random, so some loans get two reviews, some one and some none.

Ratings lean positive, as on most rating pages, but every reviewed account gets a fixed standing
(good, mixed or poor), so profile averages differ (Q-05). An owner whose item came back after
the end of the booking rates the borrower lower. About three in five reviews have a short comment.
Each review is written after its loan was completed, at most a week later and never in the future.

The script is repeatable (fixed random seed), refuses to run when review already has rows, and
inserts every row with parameterized raw SQL in one transaction. The database triggers still check
each review (completed loan, author is a participant) and the checks at the end must pass, or
nothing is committed.
"""

import argparse
import os
import random
import sys
from datetime import timedelta

import psycopg

# Rating weights for 1..5 stars by the reviewed account's standing.
RATING_WEIGHTS = {
    "good": (2, 3, 10, 30, 55),
    "mixed": (8, 12, 25, 30, 25),
    "poor": (25, 25, 25, 15, 10),
}
STANDING_WEIGHTS = {"good": 80, "mixed": 15, "poor": 5}
COMMENT_SHARE = 0.6
MAX_DELAY_MINUTES = 7 * 24 * 60

# Comments by the reviewed person's role and the rating band.
COMMENTS = {
    ("lender", "positive"): (
        "Item was exactly as described. Easy pickup.",
        "Very helpful and on time. Would borrow again.",
        "Clean and in great condition, thanks!",
        "Quick replies and a smooth handover.",
        "Everything worked perfectly.",
    ),
    ("lender", "neutral"): (
        "Item worked, but the pickup took a while to arrange.",
        "Okay overall. The condition was a bit worse than listed.",
        "Fine, though replies were slow.",
    ),
    ("lender", "negative"): (
        "The item did not match the description.",
        "Hard to reach and late for the pickup.",
        "Parts were missing when I picked it up.",
    ),
    ("borrower", "positive"): (
        "Returned on time and in the same condition.",
        "Careful and friendly borrower. Recommended.",
        "Easy to arrange, no problems at all.",
        "Took good care of the item.",
        "On time for both pickup and return.",
    ),
    ("borrower", "neutral"): (
        "Returned fine, but a little late.",
        "Okay, communication could be better.",
        "No real problems, just slow to confirm.",
    ),
    ("borrower", "negative"): (
        "Returned late without telling me.",
        "The item came back dirty.",
        "Missed the pickup time twice.",
    ),
}


def band(rating):
    return "positive" if rating >= 4 else "neutral" if rating == 3 else "negative"


def load_completed_loans(cursor):
    """Completed loans in a fixed order, with both participants and whether it came back late."""
    cursor.execute(
        """
        SELECT l.loan_id, i.owner_id, br.borrower_id, l.completed_at,
               l.return_reported_at > br.end_at AS returned_late
        FROM public.loan AS l
        JOIN public.borrow_request AS br ON br.request_id = l.request_id
        JOIN public.item AS i ON i.item_id = br.item_id
        WHERE l.status = 'completed'
        ORDER BY l.loan_id
        """
    )
    return cursor.fetchall()


def build_reviews(loans, target, rng, now):
    slots = [(index, author) for index in range(len(loans)) for author in ("owner", "borrower")]
    if target > len(slots):
        raise ValueError(
            f"Only {len(slots)} reviews fit ({len(loans)} completed loans); use --reviews {len(slots)} or fewer."
        )
    chosen = sorted(rng.sample(slots, target))

    participants = sorted({account for loan in loans for account in loan[1:3]})
    standing = dict(zip(participants, rng.choices(
        list(STANDING_WEIGHTS), weights=list(STANDING_WEIGHTS.values()), k=len(participants)
    )))

    rows = []
    for index, author in chosen:
        loan_id, owner_id, borrower_id, completed_at, returned_late = loans[index]
        author_id, reviewed_id = (owner_id, borrower_id) if author == "owner" else (borrower_id, owner_id)
        reviewed_role = "borrower" if author == "owner" else "lender"

        rating = rng.choices(range(1, 6), weights=RATING_WEIGHTS[standing[reviewed_id]])[0]
        if reviewed_role == "borrower" and returned_late and rng.random() < 0.5:
            rating = max(1, rating - 1)

        comment = None
        if rng.random() < COMMENT_SHARE:
            comment = rng.choice(COMMENTS[(reviewed_role, band(rating))])

        # Most reviews follow within a day; the delay is skewed towards short waits.
        delay = timedelta(minutes=int(MAX_DELAY_MINUTES * rng.random() ** 3) + 5)
        created_at = min(completed_at + delay, now)
        rows.append((loan_id, author_id, rating, comment, created_at))
    return rows


def insert_reviews(cursor, rows):
    cursor.executemany(
        """
        INSERT INTO public.review (loan_id, author_id, rating, comment, created_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        rows,
    )


# ---------------------------------------------------------------------- checks
_VALIDATION_QUERIES = {
    # The trigger already refuses these; the checks confirm it for the committed data.
    "reviews of loans that are not completed": """
        SELECT COUNT(*) FROM public.review AS r
        JOIN public.loan AS l ON l.loan_id = r.loan_id
        WHERE l.status <> 'completed'
    """,
    "reviews by someone outside the loan": """
        SELECT COUNT(*) FROM public.review AS r
        JOIN public.loan AS l ON l.loan_id = r.loan_id
        JOIN public.borrow_request AS br ON br.request_id = l.request_id
        JOIN public.item AS i ON i.item_id = br.item_id
        WHERE r.author_id NOT IN (i.owner_id, br.borrower_id)
    """,
    "reviews written before the loan was completed": """
        SELECT COUNT(*) FROM public.review AS r
        JOIN public.loan AS l ON l.loan_id = r.loan_id
        WHERE r.created_at < l.completed_at
    """,
    "reviews dated in the future": """
        SELECT COUNT(*) FROM public.review WHERE created_at > statement_timestamp()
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
        cursor.execute(
            "SELECT COUNT(*), COUNT(comment), ROUND(AVG(rating), 2) FROM public.review"
        )
        total, commented, average = cursor.fetchone()
        print(f"  review: {total} ({commented} with a comment), average rating {average}")
        cursor.execute("SELECT rating, COUNT(*) FROM public.review GROUP BY rating ORDER BY rating")
        print("  reviews by rating:", dict(cursor.fetchall()))
        cursor.execute(
            """
            SELECT reviews, COUNT(*) FROM (
                SELECT COUNT(r.review_id) AS reviews
                FROM public.loan AS l
                LEFT JOIN public.review AS r ON r.loan_id = l.loan_id
                WHERE l.status = 'completed'
                GROUP BY l.loan_id
            ) AS per_loan
            GROUP BY reviews ORDER BY reviews
            """
        )
        print("  completed loans by number of reviews:", dict(cursor.fetchall()))


# ---------------------------------------------------------------------- main
def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reviews", type=int, default=6_000, help="number of reviews")
    parser.add_argument("--seed", type=int, default=302, help="random seed")
    args = parser.parse_args(argv)
    if args.reviews < 1:
        sys.exit("--reviews must be at least 1.")

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        sys.exit("Set DATABASE_URL first (see .env.example).")

    with psycopg.connect(database_url) as connection:
        with connection.cursor() as cursor:
            cursor.execute("LOCK TABLE public.review IN SHARE ROW EXCLUSIVE MODE")
            cursor.execute("SELECT EXISTS (SELECT 1 FROM public.review), statement_timestamp()")
            existing, now = cursor.fetchone()
            if existing:
                sys.exit("review already has rows; run on the benchmark data before any reviews.")
            loans = load_completed_loans(cursor)
            if not loans:
                sys.exit("No completed loans; run python -m seeds.availability_and_requests first.")
            try:
                rows = build_reviews(loans, args.reviews, random.Random(args.seed), now)
            except ValueError as error:
                sys.exit(str(error))
            insert_reviews(cursor, rows)

        print(f"Seeded reviews for {len(loans)} completed loans with seed {args.seed}:")
        print_counts(connection)
        if validate(connection):
            connection.rollback()
            sys.exit("Validation failed; nothing was committed.")
    print("Committed.")


if __name__ == "__main__":
    main()
