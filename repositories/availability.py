from pathlib import Path

from psycopg.rows import dict_row


_AVAILABLE_ITEMS_QUERY = (
    Path(__file__).resolve().parents[1] / "sql" / "queries" / "q03_available_items.sql"
).read_text(encoding="utf-8")

# Loans that still hold their booked dates (Milestone 2, Section 6).
_OPEN_LOAN_STATUSES = ["awaiting_pickup", "active", "return_reported"]


class AvailabilityRepository:
    def __init__(self, connection):
        self.connection = connection

    def today(self):
        return self._fetchone(
            "SELECT (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date AS today"
        )["today"]

    # ------------------------------------------------------------------ owner's item
    def get_owned_item(self, item_id, owner_id):
        return self._fetchone(
            """
            SELECT i.item_id, i.title, i.is_listed
            FROM public.item AS i
            JOIN public.account AS owner ON owner.account_id = i.owner_id AND owner.is_active
            WHERE i.item_id = %s AND i.owner_id = %s
            """,
            (item_id, owner_id),
        )

    def lock_owned_item(self, item_id, owner_id):
        # Request acceptance and loan transitions take the same item lock first (NFR-03).
        return self._fetchone(
            """
            SELECT i.item_id, i.title, i.is_listed
            FROM public.item AS i
            JOIN public.account AS owner ON owner.account_id = i.owner_id AND owner.is_active
            WHERE i.item_id = %s AND i.owner_id = %s
            FOR UPDATE OF i
            """,
            (item_id, owner_id),
        )

    def list_owned_items(self, owner_id, limit, offset):
        """The owner's items with their next window and open requests, listed items first.

        This is the way to an item's availability page before anybody has requested it."""
        return self._fetchall(
            """
            WITH today AS (
                SELECT (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date AS d
            )
            SELECT i.item_id, i.title, i.is_listed, c.name AS category_name,
                   next_window.start_date AS next_start, next_window.end_date AS next_end,
                   (SELECT count(*)
                    FROM public.availability_period AS ap
                    WHERE ap.item_id = i.item_id AND ap.end_date >= today.d) AS upcoming_windows,
                   (SELECT count(*)
                    FROM public.borrow_request AS br
                    WHERE br.item_id = i.item_id AND br.status = 'pending'
                        AND br.end_date >= today.d) AS pending_requests
            FROM public.item AS i
            JOIN public.account AS owner ON owner.account_id = i.owner_id AND owner.is_active
            JOIN public.category AS c ON c.category_id = i.category_id
            CROSS JOIN today
            LEFT JOIN LATERAL (
                SELECT ap.start_date, ap.end_date
                FROM public.availability_period AS ap
                WHERE ap.item_id = i.item_id AND ap.end_date >= today.d
                ORDER BY ap.start_date
                LIMIT 1
            ) AS next_window ON TRUE
            WHERE i.owner_id = %s
            ORDER BY i.is_listed DESC, lower(i.title), i.item_id
            LIMIT %s OFFSET %s
            """,
            (owner_id, limit, offset),
        )

    # ------------------------------------------------------------------ availability_period CRUD
    def list_periods(self, item_id):
        return self._fetchall(
            """
            SELECT period_id, start_date, end_date,
                   end_date < (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date
                       AS is_past
            FROM public.availability_period
            WHERE item_id = %s
            ORDER BY start_date, period_id
            """,
            (item_id,),
        )

    def get_period(self, period_id, item_id):
        return self._fetchone(
            """
            SELECT period_id, item_id, start_date, end_date
            FROM public.availability_period
            WHERE period_id = %s AND item_id = %s
            """,
            (period_id, item_id),
        )

    def find_overlapping_period(self, item_id, start_date, end_date, exclude_period_id=None):
        return self._fetchone(
            """
            SELECT period_id, start_date, end_date
            FROM public.availability_period
            WHERE item_id = %(item_id)s
                AND period_id IS DISTINCT FROM %(exclude_period_id)s::bigint
                AND start_date <= %(end_date)s AND end_date >= %(start_date)s
            ORDER BY start_date
            LIMIT 1
            """,
            {
                "item_id": item_id,
                "start_date": start_date,
                "end_date": end_date,
                "exclude_period_id": exclude_period_id,
            },
        )

    def remove_touching_periods(self, item_id, start_date, end_date, exclude_period_id=None):
        """Delete the windows that end the day before or start the day after the new window and
        return them, so the caller can merge them into one window."""
        return self._fetchall(
            """
            DELETE FROM public.availability_period
            WHERE item_id = %(item_id)s
                AND period_id IS DISTINCT FROM %(exclude_period_id)s::bigint
                AND (end_date = %(start_date)s::date - 1 OR start_date = %(end_date)s::date + 1)
            RETURNING period_id, start_date, end_date
            """,
            {
                "item_id": item_id,
                "start_date": start_date,
                "end_date": end_date,
                "exclude_period_id": exclude_period_id,
            },
        )

    def insert_period(self, item_id, start_date, end_date):
        return self._fetchone(
            """
            INSERT INTO public.availability_period (item_id, start_date, end_date)
            VALUES (%s, %s, %s)
            RETURNING period_id, start_date, end_date
            """,
            (item_id, start_date, end_date),
        )

    def update_period(self, period_id, item_id, start_date, end_date):
        return self._fetchone(
            """
            UPDATE public.availability_period
            SET start_date = %s, end_date = %s
            WHERE period_id = %s AND item_id = %s
            RETURNING period_id, start_date, end_date
            """,
            (start_date, end_date, period_id, item_id),
        )

    def delete_period(self, period_id, item_id):
        return self._fetchone(
            """
            DELETE FROM public.availability_period
            WHERE period_id = %s AND item_id = %s
            RETURNING period_id, start_date, end_date
            """,
            (period_id, item_id),
        )

    # ------------------------------------------------------------------ bookings
    def list_open_bookings(self, item_id):
        return self._fetchall(
            """
            SELECT l.loan_id, l.status, br.start_date, br.end_date,
                   borrower.full_name AS borrower_name
            FROM public.loan AS l
            JOIN public.borrow_request AS br ON br.request_id = l.request_id
            JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
            WHERE br.item_id = %s AND l.status = ANY(%s)
            ORDER BY br.start_date, l.loan_id
            """,
            (item_id, _OPEN_LOAN_STATUSES),
        )

    def find_uncovered_open_loan(self, item_id):
        """An open loan of the item that no single window covers any more, or None."""
        return self._fetchone(
            """
            SELECT l.loan_id, br.start_date, br.end_date
            FROM public.loan AS l
            JOIN public.borrow_request AS br ON br.request_id = l.request_id
            WHERE br.item_id = %s
                AND l.status = ANY(%s)
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.availability_period AS ap
                    WHERE ap.item_id = br.item_id
                        AND ap.start_date <= br.start_date
                        AND ap.end_date >= br.end_date
                )
            ORDER BY br.start_date
            LIMIT 1
            """,
            (item_id, _OPEN_LOAN_STATUSES),
        )

    # ------------------------------------------------------------------ search (Q-03)
    def list_active_categories(self):
        return self._fetchall(
            """
            SELECT category_id, name
            FROM public.category
            WHERE is_active
            ORDER BY lower(name), category_id
            """
        )

    def search_available_items(
        self, viewer_id, start_date, end_date, category_id, keyword_pattern, row_limit, row_offset=0,
        *, item_id=None,
    ):
        """One page of Q-03. Every row carries match_count, the number of matches in total."""
        return self._fetchall(
            _AVAILABLE_ITEMS_QUERY,
            {
                "viewer_id": viewer_id,
                "start_date": start_date,
                "end_date": end_date,
                "category_id": category_id,
                "item_id": item_id,
                "keyword_pattern": keyword_pattern,
                "row_limit": row_limit,
                "row_offset": row_offset,
            },
        )

    # ------------------------------------------------------------------ helpers
    def _fetchone(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()

    def _fetchall(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchall()
