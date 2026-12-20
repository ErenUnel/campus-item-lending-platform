from pathlib import Path

from psycopg.rows import dict_row


_LOAN_HISTORY_QUERY = (
    Path(__file__).resolve().parents[1] / "sql" / "queries" / "q01_account_loan_history.sql"
).read_text(encoding="utf-8")

# Loans that still need both participants: an account in one of them cannot be closed.
_OPEN_LOAN_STATUSES = ("awaiting_pickup", "active", "return_reported")


# Locks one waiting registration and evaluates its time limits with the database clock.
# {column} is filled in by the repository with pending_id or email, never with user input.
_LOCK_PENDING_QUERY = """
    SELECT pending_id, student_no, email, full_name, password_hash, contact_method, phone_number,
           code_hash, failed_attempts, codes_sent, window_started_at,
           expires_at <= statement_timestamp() AS is_expired,
           code_sent_at > statement_timestamp() - make_interval(secs => %s) AS in_cooldown,
           window_started_at > statement_timestamp() - interval '24 hours' AS window_open
    FROM public.pending_registration
    WHERE {column} = %s
    FOR UPDATE
"""


class AccountRepository:
    def __init__(self, connection):
        self.connection = connection

    # ------------------------------------------------------------------ sign-in
    def find_for_login(self, email):
        """The active account with this e-mail or, if there is none, the most recently created
        closed one (several closed accounts can share an e-mail after re-registration)."""
        return self._fetchone(
            """
            SELECT account_id, password_hash, is_active
            FROM public.account
            WHERE email = %s
            ORDER BY is_active DESC, account_id DESC
            LIMIT 1
            """,
            (email,),
        )

    def find_pending_for_login(self, email):
        return self._fetchone(
            "SELECT pending_id, password_hash FROM public.pending_registration WHERE email = %s",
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
        """Return which of the two values an active account already uses. Closed accounts do
        not count: registering again with their values creates a new account."""
        row = self._fetchone(
            """
            SELECT EXISTS (
                       SELECT 1 FROM public.account WHERE student_no = %s AND is_active
                   ) AS student_no,
                   EXISTS (
                       SELECT 1 FROM public.account WHERE email = %s AND is_active
                   ) AS email
            """,
            (student_no, email),
        )
        return {field for field, taken in row.items() if taken}

    def insert_account(
        self, student_no, email, full_name, password_hash, contact_method, phone_number=None
    ):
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
            INSERT INTO public.contact_preference (account_id, contact_method, phone_number)
            VALUES (%s, %s, %s)
            """,
            (account["account_id"], contact_method, phone_number),
        )
        return account["account_id"]

    # ------------------------------------------------------------------ e-mail verification
    def delete_stale_pending_registrations(self):
        """Remove registrations whose code expired and whose 24-hour sending window is over.
        SKIP LOCKED: rows another transaction is using are left for a later clean-up, so two
        registrations cleaning up at the same moment never wait for each other."""
        self._execute(
            """
            DELETE FROM public.pending_registration
            WHERE pending_id IN (
                SELECT pending_id
                FROM public.pending_registration
                WHERE expires_at <= statement_timestamp()
                    AND window_started_at <= statement_timestamp() - interval '24 hours'
                FOR UPDATE SKIP LOCKED
            )
            """
        )

    def lock_pending_by_id(self, pending_id, cooldown_seconds):
        return self._fetchone(
            _LOCK_PENDING_QUERY.format(column="pending_id"), (cooldown_seconds, pending_id)
        )

    def lock_pending_by_email(self, email, cooldown_seconds):
        return self._fetchone(
            _LOCK_PENDING_QUERY.format(column="email"), (cooldown_seconds, email)
        )

    def get_pending_email(self, pending_id):
        row = self._fetchone(
            "SELECT email FROM public.pending_registration WHERE pending_id = %s",
            (pending_id,),
        )
        return None if row is None else row["email"]

    def insert_pending_registration(
        self, values, password_hash, code_hash, valid_minutes, codes_sent, window_started_at
    ):
        """window_started_at None starts a new 24-hour sending window now."""
        return self._fetchone(
            """
            INSERT INTO public.pending_registration
                (student_no, email, full_name, password_hash, contact_method, phone_number,
                 code_hash, expires_at, codes_sent, window_started_at)
            VALUES (%(student_no)s, %(email)s, %(full_name)s, %(password_hash)s,
                    %(contact_method)s, %(phone_number)s, %(code_hash)s,
                    statement_timestamp() + make_interval(mins => %(valid_minutes)s),
                    %(codes_sent)s, COALESCE(%(window_started_at)s, statement_timestamp()))
            RETURNING pending_id
            """,
            {
                **values,
                "password_hash": password_hash,
                "code_hash": code_hash,
                "valid_minutes": valid_minutes,
                "codes_sent": codes_sent,
                "window_started_at": window_started_at,
            },
        )["pending_id"]

    def replace_pending_code(self, pending_id, code_hash, valid_minutes):
        """New code for the same registration: wrong attempts start again from zero, and the
        24-hour sending window starts again if the previous one is over."""
        self._execute(
            """
            UPDATE public.pending_registration
            SET code_hash = %(code_hash)s,
                failed_attempts = 0,
                code_sent_at = statement_timestamp(),
                expires_at = statement_timestamp() + make_interval(mins => %(valid_minutes)s),
                codes_sent = CASE
                    WHEN window_started_at > statement_timestamp() - interval '24 hours'
                        THEN codes_sent + 1
                    ELSE 1
                END,
                window_started_at = CASE
                    WHEN window_started_at > statement_timestamp() - interval '24 hours'
                        THEN window_started_at
                    ELSE statement_timestamp()
                END
            WHERE pending_id = %(pending_id)s
            """,
            {"pending_id": pending_id, "code_hash": code_hash, "valid_minutes": valid_minutes},
        )

    def record_failed_attempt(self, pending_id):
        self._execute(
            """
            UPDATE public.pending_registration
            SET failed_attempts = failed_attempts + 1
            WHERE pending_id = %s
            """,
            (pending_id,),
        )

    def delete_pending_registration(self, pending_id):
        self._execute(
            "DELETE FROM public.pending_registration WHERE pending_id = %s", (pending_id,)
        )

    # ------------------------------------------------------------------ profile
    def get_active_account(self, account_id):
        return self._fetchone(
            """
            SELECT a.account_id, a.student_no, a.email, a.full_name, a.role, a.is_active,
                   cp.contact_method, cp.phone_number
            FROM public.account AS a
            JOIN public.contact_preference AS cp ON cp.account_id = a.account_id
            WHERE a.account_id = %s AND a.is_active
            """,
            (account_id,),
        )

    def update_profile(self, account_id, full_name, contact_method, phone_number=None):
        self._execute(
            "UPDATE public.account SET full_name = %s WHERE account_id = %s",
            (full_name, account_id),
        )
        # One statement, so the method and the number change together (the CHECK constraint
        # requires a number exactly when the method is "phone").
        self._execute(
            """
            UPDATE public.contact_preference
            SET contact_method = %s, phone_number = %s
            WHERE account_id = %s
            """,
            (contact_method, phone_number, account_id),
        )

    def forget_phone_number(self, account_id):
        """Remove a shared phone number when the account is closed; the method falls back to
        meeting at the pickup location."""
        self._execute(
            """
            UPDATE public.contact_preference
            SET contact_method = 'at_pickup', phone_number = NULL
            WHERE account_id = %s AND contact_method = 'phone'
            """,
            (account_id,),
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
        """Reject pending requests for the account's items; return them (with their group) for
        notifications."""
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                UPDATE public.borrow_request AS br
                SET status = 'rejected', decided_at = statement_timestamp()
                FROM public.item AS i
                WHERE i.item_id = br.item_id AND i.owner_id = %s AND br.status = 'pending'
                RETURNING br.request_id, br.borrower_id,
                    (SELECT gm.group_id FROM public.request_group_member AS gm
                     WHERE gm.request_id = br.request_id) AS group_id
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

    def active_duplicate_exists(self, account_id):
        """True if another active account uses this account's e-mail or student number, so it
        cannot be reactivated (its owner registered again after it was closed)."""
        return self._fetchone(
            """
            SELECT EXISTS (
                SELECT 1
                FROM public.account AS target
                JOIN public.account AS other
                    ON other.account_id <> target.account_id
                    AND other.is_active
                    AND (other.email = target.email OR other.student_no = target.student_no)
                WHERE target.account_id = %s
            ) AS duplicate
            """,
            (account_id,),
        )["duplicate"]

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
