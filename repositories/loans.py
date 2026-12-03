from pathlib import Path

from psycopg.rows import dict_row


_OVERDUE_QUERY = (
    Path(__file__).resolve().parents[1] / "sql" / "queries" / "q04_overdue_loans.sql"
).read_text(encoding="utf-8")


class LoanRepository:
    def __init__(self, connection):
        self.connection = connection

    def get_timeline(self, loan_id, account_id):
        return self._fetchone(
            """
            SELECT l.loan_id, l.status, l.picked_up_at, l.return_reported_at,
                   l.completed_at, br.item_id, i.title AS item_title,
                   i.owner_id, br.borrower_id, br.start_date, br.end_date,
                   (l.status = 'awaiting_pickup' AND
                    br.end_date < (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date
                   ) AS is_expired,
                   ((statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date
                    BETWEEN br.start_date AND br.end_date) AS pickup_in_window,
                   other.account_id AS other_party_id,
                   other.full_name AS other_party_name,
                   cp.contact_method AS other_party_contact_method,
                   -- The e-mail is shared only if the other participant chose it (FR-02),
                   -- and only while the handover or return is still pending.
                   CASE WHEN cp.contact_method = 'campus_email'
                             AND l.status IN ('awaiting_pickup', 'active', 'return_reported')
                        THEN other.email END AS other_party_email,
                   COALESCE(
                       (
                           SELECT jsonb_agg(to_jsonb(e) ORDER BY e.occurred_at, e.event_id)
                           FROM public.loan_event AS e
                           WHERE e.loan_id = l.loan_id
                       ),
                       '[]'::jsonb
                   ) AS events
            FROM public.loan AS l
            JOIN public.borrow_request AS br ON br.request_id = l.request_id
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS viewer ON viewer.account_id = %s AND viewer.is_active
            JOIN public.account AS other ON other.account_id =
                CASE WHEN viewer.account_id = i.owner_id THEN br.borrower_id ELSE i.owner_id END
            JOIN public.contact_preference AS cp ON cp.account_id = other.account_id
            WHERE l.loan_id = %s AND viewer.account_id IN (i.owner_id, br.borrower_id)
            """,
            (account_id, loan_id),
        )

    def list_overdue(self, account_id):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(_OVERDUE_QUERY, {"viewer_id": account_id})
            return cursor.fetchall()

    def lock_for_transition(self, loan_id, account_id):
        # Acceptance and availability changes use the same item lock first.
        item = self._fetchone(
            """
            SELECT i.item_id
            FROM public.loan AS l
            JOIN public.borrow_request AS br ON br.request_id = l.request_id
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS viewer ON viewer.account_id = %s AND viewer.is_active
            WHERE l.loan_id = %s AND viewer.account_id IN (i.owner_id, br.borrower_id)
            FOR UPDATE OF i
            """,
            (account_id, loan_id),
        )
        if item is None:
            return None

        # Read the state again after acquiring the common lock.
        return self._fetchone(
            """
            SELECT l.status, l.request_id, br.item_id, i.owner_id, br.borrower_id,
                   br.start_date, br.end_date
            FROM public.loan AS l
            JOIN public.borrow_request AS br ON br.request_id = l.request_id
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS viewer ON viewer.account_id = %s AND viewer.is_active
            WHERE l.loan_id = %s AND viewer.account_id IN (i.owner_id, br.borrower_id)
            FOR UPDATE OF l
            """,
            (account_id, loan_id),
        )

    def transition_time(self):
        # The transaction may have started before a competing transaction released its locks.
        return self._fetchone(
            """
            SELECT statement_timestamp() AS occurred_at,
                   (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date AS today
            """
        )

    def has_other_checked_out_loan(self, item_id, loan_id):
        return self._fetchone(
            """
            SELECT EXISTS (
                SELECT 1
                FROM public.loan AS l
                JOIN public.borrow_request AS br ON br.request_id = l.request_id
                WHERE br.item_id = %s AND l.loan_id <> %s
                    AND l.status IN ('active', 'return_reported')
            ) AS has_conflict
            """,
            (item_id, loan_id),
        )["has_conflict"]

    def update_status(self, loan_id, status, occurred_at):
        return self._fetchone(
            """
            WITH change AS (
                SELECT %(status)s::varchar AS next_status, %(occurred_at)s::timestamptz AS occurred_at
            )
            UPDATE public.loan AS l
            SET status = change.next_status,
                picked_up_at = CASE WHEN change.next_status = 'active' THEN change.occurred_at
                                    ELSE l.picked_up_at END,
                return_reported_at = CASE
                    WHEN change.next_status = 'return_reported' THEN change.occurred_at
                    WHEN change.next_status = 'completed'
                        THEN COALESCE(l.return_reported_at, change.occurred_at)
                    ELSE l.return_reported_at
                END,
                completed_at = CASE WHEN change.next_status = 'completed' THEN change.occurred_at
                                    ELSE l.completed_at END
            FROM change
            WHERE l.loan_id = %(loan_id)s
            RETURNING l.loan_id, l.status, l.picked_up_at, l.return_reported_at, l.completed_at
            """,
            {"loan_id": loan_id, "status": status, "occurred_at": occurred_at},
        )

    def lock_item_for_request(self, request_id, owner_id):
        return self._fetchone(
            """
            SELECT i.item_id
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            WHERE br.request_id = %s AND i.owner_id = %s
            FOR UPDATE OF i
            """,
            (request_id, owner_id),
        )

    def insert_accepted_loan(self, request_id, item_id):
        return self._fetchone(
            """
            INSERT INTO public.loan (request_id)
            SELECT requested.request_id
            FROM public.borrow_request AS requested
            WHERE requested.request_id = %s AND requested.item_id = %s
                AND requested.status = 'accepted'
                AND NOT EXISTS (
                    SELECT 1
                    FROM public.loan AS l
                    JOIN public.borrow_request AS booked ON booked.request_id = l.request_id
                    WHERE booked.item_id = requested.item_id
                        AND l.status IN ('awaiting_pickup', 'active', 'return_reported')
                        AND (
                            (booked.start_date <= requested.end_date
                             AND booked.end_date >= requested.start_date)
                            OR (l.status IN ('active', 'return_reported')
                                AND booked.end_date <
                                    (statement_timestamp() AT TIME ZONE 'Europe/Istanbul')::date)
                        )
                )
            ON CONFLICT (request_id) DO NOTHING
            RETURNING loan_id, request_id, status
            """,
            (request_id, item_id),
        )

    def append_event(self, loan_id, actor_id, status, occurred_at):
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO public.loan_event (loan_id, actor_id, to_status, occurred_at)
                VALUES (%s, %s, %s, %s)
                """,
                (loan_id, actor_id, status, occurred_at),
            )

    def _fetchone(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()
