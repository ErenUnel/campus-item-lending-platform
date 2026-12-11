from psycopg.rows import dict_row


_OPEN_LOAN_STATUSES = ["awaiting_pickup", "active", "return_reported"]


class BorrowRequestRepository:
    def __init__(self, connection):
        self.connection = connection

    # ------------------------------------------------------------------ submit (create)
    def lock_borrower(self, borrower_id):
        """Lock the borrower's account row for the rest of the transaction, or return None.

        Closing an account locks the row FOR NO KEY UPDATE before it withdraws the account's
        pending requests. FOR SHARE conflicts with that lock, so a request is either committed
        before the closing starts (and then withdrawn by it) or sees the closed account."""
        return self._fetchone(
            """
            SELECT account_id, is_active
            FROM public.account
            WHERE account_id = %s
            FOR SHARE
            """,
            (borrower_id,),
        )

    def get_requestable_item(self, item_id):
        """Lock the item and return what a new request needs to check, or None.

        FOR UPDATE is the item lock that acceptance, loan changes and account closing take
        too. Two requests for the same item are checked and inserted one after the other,
        so the duplicate and booking checks below always see the other request or loan."""
        return self._fetchone(
            """
            SELECT i.item_id, i.title, i.owner_id, i.is_listed,
                   owner.is_active AS owner_active,
                   c.is_active AS category_active,
                   statement_timestamp() AS now
            FROM public.item AS i
            JOIN public.account AS owner ON owner.account_id = i.owner_id
            JOIN public.category AS c ON c.category_id = i.category_id
            WHERE i.item_id = %s
            FOR UPDATE OF i
            """,
            (item_id,),
        )

    def find_booking_conflict(self, item_id, start_at, end_at):
        """Whether an open loan of the item overlaps [start_at, end_at), and whether the item
        has an overdue loan (not returned after its due time). Same rules as Q-03 and acceptance."""
        return self._fetchone(
            """
            SELECT
                EXISTS (
                    SELECT 1
                    FROM public.borrow_request AS booked
                    JOIN public.loan AS l ON l.request_id = booked.request_id
                    WHERE booked.item_id = %(item_id)s
                        AND l.status = ANY(%(open_statuses)s)
                        AND booked.start_at < %(end_at)s
                        AND booked.end_at > %(start_at)s
                ) AS overlaps_booking,
                EXISTS (
                    SELECT 1
                    FROM public.borrow_request AS booked
                    JOIN public.loan AS l ON l.request_id = booked.request_id
                    WHERE booked.item_id = %(item_id)s
                        AND l.status IN ('active', 'return_reported')
                        AND booked.end_at < statement_timestamp()
                ) AS has_overdue_loan
            """,
            {
                "item_id": item_id,
                "start_at": start_at,
                "end_at": end_at,
                "open_statuses": _OPEN_LOAN_STATUSES,
            },
        )

    def window_covers(self, item_id, start_at, end_at):
        """Whether the item's windows cover all of [start_at, end_at). Touching windows such as
        [09:00, 12:00) and [12:00, 15:00) are separate rows, but range_agg joins them into one
        continuous range, so a request may span both. Windows never overlap (exclusion
        constraint), so the union has no double counting."""
        return self._fetchone(
            """
            SELECT COALESCE(
                tstzrange(%(start_at)s::timestamptz, %(end_at)s::timestamptz, '[)') <@ (
                    SELECT range_agg(tstzrange(ap.start_at, ap.end_at, '[)'))
                    FROM public.availability_period AS ap
                    WHERE ap.item_id = %(item_id)s
                        AND ap.start_at < %(end_at)s
                        AND ap.end_at > %(start_at)s
                ),
                FALSE
            ) AS covered
            """,
            {"item_id": item_id, "start_at": start_at, "end_at": end_at},
        )["covered"]

    def has_overlapping_pending_request(self, item_id, borrower_id, start_at, end_at):
        return self._fetchone(
            """
            SELECT EXISTS (
                SELECT 1
                FROM public.borrow_request
                WHERE item_id = %s AND borrower_id = %s AND status = 'pending'
                    AND start_at < %s AND end_at > %s
            ) AS has_pending
            """,
            (item_id, borrower_id, end_at, start_at),
        )["has_pending"]

    def insert_request(self, item_id, borrower_id, start_at, end_at):
        return self._fetchone(
            """
            INSERT INTO public.borrow_request (item_id, borrower_id, start_at, end_at)
            VALUES (%s, %s, %s, %s)
            RETURNING request_id, status, created_at, total_price
            """,
            (item_id, borrower_id, start_at, end_at),
        )

    # ------------------------------------------------------------------ lists (read)
    def list_outgoing(self, borrower_id, limit, offset):
        """Requests the account sent as a borrower: pending first, then newest."""
        return self._fetchall(
            """
            SELECT br.request_id, br.item_id, i.title AS item_title,
                   owner.account_id AS other_party_id, owner.full_name AS other_party_name,
                   br.start_at, br.end_at, br.status, br.created_at, br.decided_at,
                   br.total_price, l.loan_id,
                   (br.status = 'pending'
                    AND br.end_at <= statement_timestamp()
                   ) AS is_expired,
                   FALSE AS has_conflict
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS owner ON owner.account_id = i.owner_id
            LEFT JOIN public.loan AS l ON l.request_id = br.request_id
            WHERE br.borrower_id = %s
            ORDER BY (br.status = 'pending') DESC, br.created_at DESC, br.request_id DESC
            LIMIT %s OFFSET %s
            """,
            (borrower_id, limit, offset),
        )

    def list_incoming(self, owner_id, limit, offset):
        """Requests for the account's items. has_conflict marks pending requests whose time
        period overlaps an open loan of the same item, so they cannot be accepted."""
        return self._fetchall(
            """
            SELECT br.request_id, br.item_id, i.title AS item_title,
                   borrower.account_id AS other_party_id,
                   borrower.full_name AS other_party_name,
                   br.start_at, br.end_at, br.status, br.created_at, br.decided_at,
                   br.total_price, l.loan_id,
                   (br.status = 'pending'
                    AND br.end_at <= statement_timestamp()
                   ) AS is_expired,
                   (br.status = 'pending' AND EXISTS (
                       SELECT 1
                       FROM public.borrow_request AS booked
                       JOIN public.loan AS open_loan ON open_loan.request_id = booked.request_id
                       WHERE booked.item_id = br.item_id
                           AND open_loan.status = ANY(%s)
                           AND booked.start_at < br.end_at
                           AND booked.end_at > br.start_at
                   )) AS has_conflict
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
            LEFT JOIN public.loan AS l ON l.request_id = br.request_id
            WHERE i.owner_id = %s
            ORDER BY (br.status = 'pending') DESC, br.created_at DESC, br.request_id DESC
            LIMIT %s OFFSET %s
            """,
            (_OPEN_LOAN_STATUSES, owner_id, limit, offset),
        )

    # ------------------------------------------------------------------ decisions (update)
    def lock_request(self, request_id):
        """Lock the request row and return everything a decision needs to re-check."""
        return self._fetchone(
            """
            SELECT br.request_id, br.item_id, br.borrower_id, br.start_at, br.end_at,
                   br.status, i.owner_id, i.is_listed,
                   owner.is_active AS owner_active,
                   borrower.is_active AS borrower_active,
                   -- Same rule as window_covers: touching windows count as one range.
                   COALESCE(
                       tstzrange(br.start_at, br.end_at, '[)') <@ (
                           SELECT range_agg(tstzrange(ap.start_at, ap.end_at, '[)'))
                           FROM public.availability_period AS ap
                           WHERE ap.item_id = br.item_id
                               AND ap.start_at < br.end_at
                               AND ap.end_at > br.start_at
                       ),
                       FALSE
                   ) AS is_covered,
                   statement_timestamp() AS now
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS owner ON owner.account_id = i.owner_id
            JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
            WHERE br.request_id = %s
            FOR UPDATE OF br
            """,
            (request_id,),
        )

    def lock_category_for_item(self, item_id):
        """Read the category under a lock that conflicts with deactivation until commit."""
        return self._fetchone(
            """
            SELECT c.is_active
            FROM public.item AS i
            JOIN public.category AS c ON c.category_id = i.category_id
            WHERE i.item_id = %s
            FOR SHARE OF c
            """,
            (item_id,),
        )

    def set_decision(self, request_id, status, decided_at):
        return self._fetchone(
            """
            UPDATE public.borrow_request
            SET status = %s, decided_at = %s
            WHERE request_id = %s AND status = 'pending'
            RETURNING request_id, status, decided_at
            """,
            (status, decided_at, request_id),
        )

    def withdraw(self, request_id, borrower_id):
        return self._fetchone(
            """
            UPDATE public.borrow_request
            SET status = 'withdrawn'
            WHERE request_id = %s AND borrower_id = %s AND status = 'pending'
            RETURNING request_id, status
            """,
            (request_id, borrower_id),
        )

    def reject_competing_requests(self, item_id, accepted_request_id, start_at, end_at, decided_at):
        """Reject the other pending requests for the item whose time range overlaps the accepted
        one. Rows are locked in request_id order first, the same order used when an account is
        closed, so the two transactions cannot deadlock."""
        params = {
            "item_id": item_id,
            "request_id": accepted_request_id,
            "start_at": start_at,
            "end_at": end_at,
            "decided_at": decided_at,
        }
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT request_id
                FROM public.borrow_request
                WHERE item_id = %(item_id)s AND request_id <> %(request_id)s
                    AND status = 'pending'
                    AND start_at < %(end_at)s AND end_at > %(start_at)s
                ORDER BY request_id
                FOR UPDATE
                """,
                params,
            )
            competing = [row["request_id"] for row in cursor.fetchall()]
            if not competing:
                return []
            cursor.execute(
                """
                UPDATE public.borrow_request
                SET status = 'rejected', decided_at = %(decided_at)s
                WHERE request_id = ANY(%(competing)s) AND status = 'pending'
                RETURNING request_id, borrower_id
                """,
                {**params, "competing": competing},
            )
            return cursor.fetchall()

    # ------------------------------------------------------------------ helpers
    def _fetchone(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()

    def _fetchall(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchall()
