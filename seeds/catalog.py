"""Populate an empty demo catalog using existing active student accounts."""

import argparse
import os
import random

import psycopg


CATEGORIES = {
    "Calculators": ("Scientific calculator", "Graphing calculator", "Financial calculator"),
    "Textbooks": ("Database systems textbook", "Discrete mathematics textbook", "Physics textbook"),
    "Lab tools": ("Digital multimeter", "Digital caliper", "Soldering iron"),
    "Electronics kits": ("Breadboard kit", "Arduino starter kit", "Logic analyzer"),
    "Sports gear": ("Tennis racket", "Basketball", "Badminton set"),
    "Computer accessories": ("USB-C hub", "Wireless mouse", "Portable keyboard"),
    "Audio equipment": ("Headphones", "USB microphone", "Portable speaker"),
    "Photography": ("Camera tripod", "Ring light", "Reflector kit"),
    "Art supplies": ("Watercolor set", "Cutting mat", "Drawing board"),
    "Drafting supplies": ("Technical ruler set", "Drawing compass", "Drafting triangle"),
    "Study aids": ("Desk whiteboard", "Flashcard set", "Book stand"),
    "Board games": ("Chess set", "Backgammon set", "Checkers set"),
}
INACTIVE_CATEGORY = "Board games"
PICKUP_LOCATIONS = ("Central Library entrance", "Faculty lobby", "Student Center")
# Two in five items are paid. The price follows from the item's position, not from rng, so the
# titles and conditions of a given --seed stay the same as before prices existed.
HOURLY_PRICES = (2, 3, 5, 8, 10, 15)


def price_of(index):
    """(hourly price, daily price or None) for the index-th item; (None, None) when free."""
    if index % 5 not in (1, 2):
        return None, None
    hourly = HOURLY_PRICES[index % len(HOURLY_PRICES)]
    return hourly, (hourly * 8 if index % 2 else None)


CONDITIONS = {
    "new": "Unused and complete.",
    "good": "Fully functional with light signs of use.",
    "fair": "Functional with visible signs of regular use.",
    "worn": "Well used but still functional.",
}


def seed_catalog(connection, item_count, rng):
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT account_id FROM public.account
            WHERE role = 'student' AND is_active
            ORDER BY account_id
            FOR SHARE
            """
        )
        owner_ids = [row[0] for row in cursor.fetchall()]
        if len(owner_ids) < 2:
            raise ValueError("Create at least two active student accounts before seeding the catalog.")

        cursor.execute("LOCK TABLE public.item, public.category IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM public.category) OR EXISTS (SELECT 1 FROM public.item)"
        )
        if cursor.fetchone()[0]:
            raise ValueError("Category or item already has rows. Use an empty demo catalog.")

        categories = []
        for name, titles in CATEGORIES.items():
            active = name != INACTIVE_CATEGORY
            cursor.execute(
                "INSERT INTO public.category (name, is_active) VALUES (%s, %s) RETURNING category_id",
                (name, active),
            )
            categories.append((cursor.fetchone()[0], titles, active))

        items = []
        for index in range(item_count):
            category_id, titles, active = categories[index % len(categories)]
            title = rng.choice(titles)
            condition = rng.choice(tuple(CONDITIONS))
            items.append((
                owner_ids[index % len(owner_ids)],
                category_id,
                title,
                f"{title} for campus use. {CONDITIONS[condition]}",
                condition,
                rng.choice(PICKUP_LOCATIONS),
                active and index % 10 != 0,
                *price_of(index),
            ))
        cursor.executemany(
            """
            INSERT INTO public.item
                (owner_id, category_id, title, description, condition, pickup_location, is_listed,
                 hourly_price, daily_price)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            items,
        )
        return len(categories), len(items)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--items", type=int, default=1_000, help="number of sample items")
    parser.add_argument("--seed", type=int, default=302, help="random seed")
    args = parser.parse_args(argv)
    if args.items < 2:
        parser.error("--items must be at least 2")

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.exit(1, "Set DATABASE_URL to an empty demo catalog first.\n")
    try:
        with psycopg.connect(database_url) as connection:
            categories, items = seed_catalog(connection, args.items, random.Random(args.seed))
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(f"Seeded {categories} categories and {items} items (seed {args.seed}).")


if __name__ == "__main__":
    main()
