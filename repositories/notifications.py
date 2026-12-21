from psycopg.rows import dict_row


class NotificationRepository:
    def __init__(self, connection):
        self.connection = connection

    def create(self, recipient_id, request_id, kind, created_at=None):
        """Insert a notification inside the caller's transaction (e.g. request accept/reject)."""
        return self._fetchone(
            """
            INSERT INTO public.notification (recipient_id, request_id, kind, created_at)
            VALUES (%s, %s, %s, COALESCE(%s, statement_timestamp()))
            RETURNING notification_id
            """,
            (recipient_id, request_id, kind, created_at),
        )

    def count_unread(self, recipient_id):
        return self._fetchone(
            """
            SELECT COUNT(*) AS unread
            FROM public.notification AS n
            JOIN public.account AS a ON a.account_id = n.recipient_id AND a.is_active
            WHERE n.recipient_id = %s AND n.read_at IS NULL
            """,
            (recipient_id,),
        )["unread"]

    def list_for_recipient(self, recipient_id, limit, offset):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT n.notification_id, n.kind, n.read_at IS NOT NULL AS is_read,
                       to_char(n.created_at AT TIME ZONE 'Europe/Istanbul', 'YYYY-MM-DD HH24:MI')
                           AS created_local,
                       n.created_at, i.title AS item_title, l.loan_id,
                       -- A request decision of a group is one notification for the whole group.
                       (SELECT COUNT(*) FROM public.request_group_member AS partner
                        WHERE partner.group_id = gm.group_id) AS group_size
                FROM public.notification AS n
                JOIN public.account AS a ON a.account_id = n.recipient_id AND a.is_active
                JOIN public.borrow_request AS br ON br.request_id = n.request_id
                JOIN public.item AS i ON i.item_id = br.item_id
                LEFT JOIN public.loan AS l ON l.request_id = n.request_id
                LEFT JOIN public.request_group_member AS gm
                    ON gm.request_id = n.request_id AND n.kind IN ('accepted', 'rejected', 'listing_removed')
                WHERE n.recipient_id = %s
                ORDER BY n.created_at DESC, n.notification_id DESC
                LIMIT %s OFFSET %s
                """,
                (recipient_id, limit, offset),
            )
            return cursor.fetchall()

    def mark_read(self, notification_id, recipient_id):
        """Mark one of the recipient's notifications as read and return its loan, if any."""
        return self._fetchone(
            """
            UPDATE public.notification AS n
            SET read_at = COALESCE(n.read_at, GREATEST(statement_timestamp(), n.created_at))
            FROM public.account AS a,
                 public.borrow_request AS br
                 LEFT JOIN public.loan AS l ON l.request_id = br.request_id
            WHERE n.notification_id = %s AND n.recipient_id = %s
                AND a.account_id = n.recipient_id AND a.is_active
                AND br.request_id = n.request_id
            RETURNING n.notification_id, l.loan_id
            """,
            (notification_id, recipient_id),
        )

    def mark_all_read(self, recipient_id):
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                UPDATE public.notification AS n
                SET read_at = GREATEST(statement_timestamp(), n.created_at)
                FROM public.account AS a
                WHERE n.recipient_id = %s AND n.read_at IS NULL
                    AND a.account_id = n.recipient_id AND a.is_active
                """,
                (recipient_id,),
            )
            return cursor.rowcount

    def delete(self, notification_id, recipient_id):
        return self._fetchone(
            """
            DELETE FROM public.notification AS n
            USING public.account AS a
            WHERE n.notification_id = %s AND n.recipient_id = %s
                AND a.account_id = n.recipient_id AND a.is_active
            RETURNING n.notification_id
            """,
            (notification_id, recipient_id),
        )

    def _fetchone(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()
