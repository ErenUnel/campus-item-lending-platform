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
                   FALSE AS has_conflict,
                   gm.group_id, grp.group_size, grp.group_total, FALSE AS group_has_conflict
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS owner ON owner.account_id = i.owner_id
            LEFT JOIN public.loan AS l ON l.request_id = br.request_id
            LEFT JOIN public.request_group_member AS gm ON gm.request_id = br.request_id
            LEFT JOIN LATERAL (
                SELECT COUNT(*) AS group_size, SUM(member.total_price) AS group_total
                FROM public.request_group_member AS gm2
                JOIN public.borrow_request AS member ON member.request_id = gm2.request_id
                WHERE gm2.group_id = gm.group_id
            ) AS grp ON gm.group_id IS NOT NULL
            WHERE br.borrower_id = %s
            -- The members of a group share status and creation time, so they stay together.
            ORDER BY (br.status = 'pending') DESC, br.created_at DESC, gm.group_id DESC NULLS LAST,
                     br.request_id DESC
            LIMIT %s OFFSET %s
            """,
            (borrower_id, limit, offset),
        )

    def list_incoming(self, owner_id, limit, offset):
        """Requests for the account's items. has_conflict marks pending requests whose time
        period overlaps an open loan of the same item, so they cannot be accepted;
        group_has_conflict marks a group with such a member."""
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
                   )) AS has_conflict,
                   gm.group_id, grp.group_size, grp.group_total,
                   (br.status = 'pending' AND COALESCE(grp.group_has_conflict, FALSE))
                       AS group_has_conflict
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
            LEFT JOIN public.loan AS l ON l.request_id = br.request_id
            LEFT JOIN public.request_group_member AS gm ON gm.request_id = br.request_id
            LEFT JOIN LATERAL (
                SELECT COUNT(*) AS group_size, SUM(member.total_price) AS group_total,
                       bool_or(EXISTS (
                           SELECT 1
                           FROM public.borrow_request AS booked
                           JOIN public.loan AS open_loan
                               ON open_loan.request_id = booked.request_id
                           WHERE booked.item_id = member.item_id
                               AND open_loan.status = ANY(%s)
                               AND booked.start_at < member.end_at
                               AND booked.end_at > member.start_at
                       )) AS group_has_conflict
                FROM public.request_group_member AS gm2
                JOIN public.borrow_request AS member ON member.request_id = gm2.request_id
                WHERE gm2.group_id = gm.group_id
            ) AS grp ON gm.group_id IS NOT NULL
            WHERE i.owner_id = %s
            -- The members of a group share status and creation time, so they stay together.
            ORDER BY (br.status = 'pending') DESC, br.created_at DESC, gm.group_id DESC NULLS LAST,
                     br.request_id DESC
            LIMIT %s OFFSET %s
            """,
            (_OPEN_LOAN_STATUSES, _OPEN_LOAN_STATUSES, owner_id, limit, offset),
        )

    # ------------------------------------------------------------------ decisions (update)
    def lock_request(self, request_id):
        """Lock the request row and return everything a decision needs to re-check."""
        rows = self.lock_requests([request_id])
        return rows[0] if rows else None

    def lock_requests(self, request_ids):
        """Return what a decision needs to re-check for each request, in item_id order.

        The rows are already locked by lock_request_set (decisions) or are a single request
        (withdrawal); FOR UPDATE here only keeps that lock."""
        return self._fetchall(
            """
            SELECT br.request_id, br.item_id, br.borrower_id, br.start_at, br.end_at,
                   br.status, i.owner_id, i.is_listed, i.title AS item_title,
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
                   gm.group_id,
                   statement_timestamp() AS now
            FROM public.borrow_request AS br
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS owner ON owner.account_id = i.owner_id
            JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
            LEFT JOIN public.request_group_member AS gm ON gm.request_id = br.request_id
            WHERE br.request_id = ANY(%s)
            ORDER BY br.item_id
            FOR UPDATE OF br
            """,
            (request_ids,),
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

    def lock_request_set(self, decided_ids, is_acceptance):
        """Lock every request a decision can change, in one request_id-ordered statement.

        The set is the decided requests; for an acceptance also every pending request of the
        same listings that overlaps a decided one (it will be rejected), and all members of
        every group such a request belongs to (a group is rejected as a whole). Locking the
        whole set in one ordered statement keeps two concurrent decisions from deadlocking
        (docs/bulk_rental.md, Section 4.1). The caller holds the listings' locks, so no new
        competing request can appear, and group membership never changes.

        Returns request_id, borrower_id, status (after the lock) and group_id of each row."""
        return self._fetchall(
            """
            WITH decided AS (
                SELECT unnest(%(decided_ids)s::bigint[]) AS request_id
            ), competing AS (
                SELECT other.request_id
                FROM public.borrow_request AS accepted
                JOIN public.borrow_request AS other
                    ON other.item_id = accepted.item_id
                    AND other.start_at < accepted.end_at AND other.end_at > accepted.start_at
                WHERE accepted.request_id IN (SELECT request_id FROM decided)
                    AND %(is_acceptance)s
                    AND other.status = 'pending'
                    AND other.request_id NOT IN (SELECT request_id FROM decided)
            ), lock_set AS (
                SELECT request_id FROM decided
                UNION
                SELECT request_id FROM competing
                UNION
                SELECT partner.request_id
                FROM competing AS c
                JOIN public.request_group_member AS m ON m.request_id = c.request_id
                JOIN public.request_group_member AS partner ON partner.group_id = m.group_id
            )
            SELECT br.request_id, br.borrower_id, br.status, gm.group_id
            FROM public.borrow_request AS br
            LEFT JOIN public.request_group_member AS gm ON gm.request_id = br.request_id
            WHERE br.request_id IN (SELECT request_id FROM lock_set)
            ORDER BY br.request_id
            FOR UPDATE OF br
            """,
            {"decided_ids": list(decided_ids), "is_acceptance": is_acceptance},
        )

    def set_decisions(self, request_ids, status, decided_at):
        return self._fetchall(
            """
            UPDATE public.borrow_request
            SET status = %s, decided_at = %s
            WHERE request_id = ANY(%s) AND status = 'pending'
            RETURNING request_id
            """,
            (status, decided_at, list(request_ids)),
        )

    def reject_requests(self, request_ids, decided_at):
        """Reject already locked pending requests; return them with their group for notices."""
        return self._fetchall(
            """
            UPDATE public.borrow_request AS br
            SET status = 'rejected', decided_at = %s
            WHERE br.request_id = ANY(%s) AND br.status = 'pending'
            RETURNING br.request_id, br.borrower_id,
                (SELECT gm.group_id FROM public.request_group_member AS gm
                 WHERE gm.request_id = br.request_id) AS group_id
            """,
            (decided_at, list(request_ids)),
        )

    # ------------------------------------------------------------------ groups (bulk rental)
    def insert_group(self, request_ids):
        """Create a group for requests inserted in this transaction. The deferred trigger
        checks rules 1-4 (docs/bulk_rental.md, Section 3) at commit."""
        group_id = self._fetchone(
            "INSERT INTO public.request_group DEFAULT VALUES RETURNING group_id"
        )["group_id"]
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO public.request_group_member (request_id, group_id)
                SELECT unnest(%s::bigint[]), %s
                """,
                (list(request_ids), group_id),
            )
        return group_id

    def group_member_ids(self, group_id):
        """The group's request IDs (membership never changes, so no lock is needed)."""
        rows = self._fetchall(
            """
            SELECT request_id
            FROM public.request_group_member
            WHERE group_id = %s
            ORDER BY request_id
            """,
            (group_id,),
        )
        return [row["request_id"] for row in rows]

    def lock_group_items(self, group_id, owner_id):
        """Lock the listings of the owner's group in item_id order (the item lock of every
        decision). Returns their IDs; an empty list when the group is not the owner's."""
        rows = self._fetchall(
            """
            SELECT i.item_id
            FROM public.item AS i
            WHERE i.owner_id = %s
                AND i.item_id IN (
                    SELECT br.item_id
                    FROM public.request_group_member AS m
                    JOIN public.borrow_request AS br ON br.request_id = m.request_id
                    WHERE m.group_id = %s
                )
            ORDER BY i.item_id
            FOR UPDATE OF i
            """,
            (owner_id, group_id),
        )
        return [row["item_id"] for row in rows]

    def lock_group_members(self, group_id):
        """Lock the members of a group in one request_id-ordered statement (withdrawal)."""
        return self._fetchall(
            """
            SELECT br.request_id, br.borrower_id, br.status,
                   borrower.is_active AS borrower_active
            FROM public.request_group_member AS m
            JOIN public.borrow_request AS br ON br.request_id = m.request_id
            JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
            WHERE m.group_id = %s
            ORDER BY br.request_id
            FOR UPDATE OF br
            """,
            (group_id,),
        )

    def withdraw_group(self, group_id, borrower_id):
        return self._fetchall(
            """
            UPDATE public.borrow_request AS br
            SET status = 'withdrawn'
            FROM public.request_group_member AS m
            WHERE m.group_id = %s AND br.request_id = m.request_id
                AND br.borrower_id = %s AND br.status = 'pending'
            RETURNING br.request_id
            """,
            (group_id, borrower_id),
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
