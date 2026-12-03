from pathlib import Path

from psycopg.rows import dict_row


_LOAN_HISTORY_QUERY = (
    Path(__file__).resolve().parents[1] / "sql" / "queries" / "q01_account_loan_history.sql"
).read_text(encoding="utf-8")

# Loans that still need both participants: an account in one of them cannot be closed.
_OPEN_LOAN_STATUSES = ("awaiting_pickup", "active", "return_reported")


class AccountRepository:
    def __init__(self, connection):
        self.connection = connection

    # ------------------------------------------------------------------ sign-in
    def find_for_login(self, email):
        return self._fetchone(
            """
            SELECT account_id, password_hash, is_active
            FROM public.account
            WHERE email = %s
            """,
            (email,),
        )

    def get_password_hash(self, account_id):
        row = self._fetchone(
            "SELECT password_hash FROM public.account WHERE account_id = %s AND is_active",
            (account_id,),
        )
        return None if row is None else row["password_hash"]

    # ------------------------------------------------------------------ registration
    def find_taken_identifiers(self, student_no, email):
        """Return which of the two unique values are already used."""
        row = self._fetchone(
            """
            SELECT EXISTS (SELECT 1 FROM public.account WHERE student_no = %s) AS student_no,
                   EXISTS (SELECT 1 FROM public.account WHERE email = %s) AS email
            """,
            (student_no, email),
        )
        return {field for field, taken in row.items() if taken}

    def insert_account(self, student_no, email, full_name, password_hash, contact_method):
        """Insert the account and its contact preference; the deferred trigger checks the pair."""
        account = self._fetchone(
            """
            INSERT INTO public.account (student_no, email, full_name, password_hash)
            VALUES (%s, %s, %s, %s)
            RETURNING account_id
            """,
            (student_no, email, full_name, password_hash),
        )
        self._execute(
            """
            INSERT INTO public.contact_preference (account_id, contact_method)
            VALUES (%s, %s)
            """,
            (account["account_id"], contact_method),
        )
        return account["account_id"]

    # ------------------------------------------------------------------ profile
    def get_active_account(self, account_id):
        return self._fetchone(
            """
            SELECT a.account_id, a.student_no, a.email, a.full_name, a.role, a.is_active,
                   cp.contact_method
            FROM public.account AS a
            JOIN public.contact_preference AS cp ON cp.account_id = a.account_id
            WHERE a.account_id = %s AND a.is_active
            """,
            (account_id,),
        )

    def update_profile(self, account_id, full_name, contact_method):
        self._execute(
            "UPDATE public.account SET full_name = %s WHERE account_id = %s",
            (full_name, account_id),
        )
        self._execute(
            "UPDATE public.contact_preference SET contact_method = %s WHERE account_id = %s",
            (contact_method, account_id),
        )

    def get_loan_history(self, account_id):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(_LOAN_HISTORY_QUERY, {"account_id": account_id})
            return cursor.fetchall()

    # ------------------------------------------------------------------ closing / deactivating
    def lock_account(self, account_id):
        # NO KEY UPDATE: only non-key columns change. Unlike FOR UPDATE, it does not block other
        # transactions that insert rows referencing this account (e.g. a notification for it),
        # which would otherwise deadlock two accounts closing at the same time.
        return self._fetchone(
            """
            SELECT account_id, full_name, role, is_active
            FROM public.account
            WHERE account_id = %s
            FOR NO KEY UPDATE
            """,
            (account_id,),
        )

    def lock_owned_items(self, account_id):
        """Take the same item locks as request acceptance, so the two cannot interleave."""
        self._execute(
            """
            SELECT item_id FROM public.item
            WHERE owner_id = %s
            ORDER BY item_id
            FOR UPDATE
            """,
            (account_id,),
        )

    def lock_pending_requests(self, account_id):
        """Lock the account's own pending requests and the pending requests for its items in
        request_id order. Two accounts closing at the same time, each with a request for the
        other's item, then lock the same rows in the same order and cannot deadlock."""
        self._execute(
            """
            SELECT br.request_id
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            WHERE br.status = 'pending' AND (br.borrower_id = %s OR i.owner_id = %s)
            ORDER BY br.request_id
            FOR UPDATE OF br
            """,
            (account_id, account_id),
        )

    def withdraw_own_pending_requests(self, account_id):
        return self._execute(
            """
            UPDATE public.borrow_request
            SET status = 'withdrawn'
            WHERE borrower_id = %s AND status = 'pending'
            """,
            (account_id,),
        )

    def reject_incoming_pending_requests(self, account_id):
        """Reject pending requests for the account's items; return them for notifications."""
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                UPDATE public.borrow_request AS br
                SET status = 'rejected', decided_at = statement_timestamp()
                FROM public.item AS i
                WHERE i.item_id = br.item_id AND i.owner_id = %s AND br.status = 'pending'
                RETURNING br.request_id, br.borrower_id
                """,
                (account_id,),
            )
            return cursor.fetchall()

    def has_open_loans(self, account_id):
        return self._fetchone(
            """
            SELECT EXISTS (
                SELECT 1
                FROM public.loan AS l
                JOIN public.borrow_request AS br ON br.request_id = l.request_id
                JOIN public.item AS i ON i.item_id = br.item_id
                WHERE l.status = ANY(%s)
                    AND %s IN (i.owner_id, br.borrower_id)
            ) AS has_open
            """,
            (list(_OPEN_LOAN_STATUSES), account_id),
        )["has_open"]

    def unlist_owned_items(self, account_id):
        return self._execute(
            "UPDATE public.item SET is_listed = FALSE WHERE owner_id = %s AND is_listed",
            (account_id,),
        )

    def set_active(self, account_id, is_active):
        self._execute(
            "UPDATE public.account SET is_active = %s WHERE account_id = %s",
            (is_active, account_id),
        )

    # ------------------------------------------------------------------ admin
    def list_accounts(self, status):
        """status: 'active', 'inactive' or 'all'."""
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT a.account_id, a.student_no, a.email, a.full_name, a.role, a.is_active,
                       EXISTS (
                           SELECT 1 FROM public.borrow_request AS br
                           JOIN public.item AS i ON i.item_id = br.item_id
                           WHERE br.borrower_id = a.account_id OR i.owner_id = a.account_id
                       ) AS has_history
                FROM public.account AS a
                WHERE %(status)s = 'all'
                    OR a.is_active = (%(status)s = 'active')
                ORDER BY a.full_name, a.account_id
                """,
                {"status": status},
            )
            return cursor.fetchall()

    def has_history(self, account_id):
        """True if the account ever submitted a request or any of its items was requested."""
        return self._fetchone(
            """
            SELECT EXISTS (
                SELECT 1 FROM public.borrow_request AS br
                JOIN public.item AS i ON i.item_id = br.item_id
                WHERE br.borrower_id = %s OR i.owner_id = %s
            ) AS has_history
            """,
            (account_id, account_id),
        )["has_history"]

    def delete_account(self, account_id):
        """Delete an account without history. Unrequested items go first (their availability
        windows cascade); the contact preference and notifications cascade from account."""
        self._execute("DELETE FROM public.item WHERE owner_id = %s", (account_id,))
        return self._execute("DELETE FROM public.account WHERE account_id = %s", (account_id,))

    # ------------------------------------------------------------------ helpers
    def _fetchone(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()

    def _execute(self, query, params=()):
        with self.connection.cursor() as cursor:
            cursor.execute(query, params)
            return cursor.rowcount
