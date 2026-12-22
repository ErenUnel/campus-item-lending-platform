from pathlib import Path

from psycopg.rows import dict_row


_DEMAND_SQL = (
    Path(__file__).resolve().parents[1] / "sql" / "queries" / "q02_category_demand.sql"
).read_text(encoding="utf-8")

_ITEM_COLUMNS = """
    i.*, c.name AS category_name, c.is_active AS category_active,
    a.is_active AS owner_active, a.full_name AS owner_name
"""
_ITEM_FROM = """
    FROM public.item AS i
    JOIN public.category AS c USING (category_id)
    JOIN public.account AS a ON a.account_id = i.owner_id
"""
_ITEM_SELECT = "SELECT " + _ITEM_COLUMNS + _ITEM_FROM


# Browse sort options. Keys must match services.catalog.SORT_OPTIONS.
_BROWSE_ORDER = {
    "newest": "item_id DESC",
    "oldest": "item_id ASC",
    "title": "lower(title), item_id DESC",
    "condition": "array_position(ARRAY['new', 'good', 'fair', 'worn']::text[], condition::text), item_id DESC",
    "popular": "request_count DESC, item_id DESC",
}


class CatalogRepository:
    def __init__(self, connection):
        self.connection = connection

    def _fetch(self, sql, params=(), *, many=False):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall() if many else cursor.fetchone()

    def account(self, account_id, *, lock=False):
        query = "SELECT role, is_active FROM public.account WHERE account_id = %s"
        if lock:
            query += " FOR SHARE"
        return self._fetch(query, (account_id,))

    def categories(self, *, include_inactive=False):
        return self._fetch(
            """
            SELECT category_id, name, is_active FROM public.category
            WHERE is_active OR %s
            ORDER BY lower(name), category_id
            """,
            (include_inactive,), many=True,
        )

    def categories_with_counts(self):
        # Active categories with the number of listings a student can see in each one.
        return self._fetch(
            """
            SELECT c.category_id, c.name,
                   COUNT(i.item_id) FILTER (WHERE i.is_listed AND a.is_active) AS item_count
            FROM public.category AS c
            LEFT JOIN public.item AS i ON i.category_id = c.category_id
            LEFT JOIN public.account AS a ON a.account_id = i.owner_id
            WHERE c.is_active
            GROUP BY c.category_id, c.name
            ORDER BY lower(c.name), c.category_id
            """,
            many=True,
        )

    def active_category(self, category_id):
        return self._fetch(
            "SELECT category_id FROM public.category WHERE category_id = %s AND is_active FOR SHARE",
            (category_id,),
        )

    def save_category(self, category_id, name, is_active):
        params = {"category_id": category_id, "name": name, "is_active": is_active}
        if category_id is None:
            return self._fetch(
                "INSERT INTO public.category (name) VALUES (%(name)s) RETURNING category_id",
                params,
            )
        return self._fetch(
            """
            UPDATE public.category SET name = %(name)s, is_active = %(is_active)s
            WHERE category_id = %(category_id)s RETURNING category_id
            """,
            params,
        )

    def delete_category(self, category_id):
        return self._fetch(
            "DELETE FROM public.category WHERE category_id = %s RETURNING category_id",
            (category_id,),
        )

    def browse(self, category_id, keyword, condition, sort, limit, offset, *, price=None,
               max_hourly=None):
        # The ORDER BY clause comes only from the fixed _BROWSE_ORDER mapping; user input never
        # reaches the SQL text (NFR-02). An unknown sort key raises KeyError.
        # total_count is the number of matching listings before LIMIT/OFFSET (window function),
        # so the page can show how many results the filters found. request_count (all requests
        # ever sent for the listing) drives the "Most requested" sort.
        return self._fetch(
            "SELECT COUNT(*) OVER () AS total_count, listing.* FROM (SELECT " + _ITEM_COLUMNS + """,
                (SELECT COUNT(*) FROM public.borrow_request AS br
                 WHERE br.item_id = i.item_id) AS request_count
            """ + _ITEM_FROM + """
                WHERE i.is_listed AND c.is_active AND a.is_active
                  AND (%(category_id)s::bigint IS NULL OR i.category_id = %(category_id)s)
                  AND (%(condition)s::text IS NULL OR i.condition = %(condition)s)
                  AND (%(price)s::text IS NULL
                       OR (%(price)s = 'free' AND i.hourly_price IS NULL)
                       OR (%(price)s = 'paid' AND i.hourly_price IS NOT NULL))
                  -- Free listings are always within a maximum price.
                  AND (%(max_hourly)s::numeric IS NULL OR i.hourly_price IS NULL
                       OR i.hourly_price <= %(max_hourly)s)
                  AND (strpos(lower(i.title), lower(%(keyword)s)) > 0
                       OR strpos(lower(i.description), lower(%(keyword)s)) > 0)
            ) AS listing
            ORDER BY """ + _BROWSE_ORDER[sort] + """
            LIMIT %(limit)s OFFSET %(offset)s
            """,
            {"category_id": category_id, "keyword": keyword, "condition": condition,
             "price": price, "max_hourly": max_hourly, "limit": limit, "offset": offset},
            many=True,
        )

    def my_items(self, owner_id, limit, offset):
        # pending_count: requests the owner can still decide (pending, period not over) on
        # each listing, served by borrow_request_item_id_times_idx (item_id comes first).
        return self._fetch(
            "SELECT " + _ITEM_COLUMNS + """,
                (SELECT COUNT(*) FROM public.borrow_request AS br
                 WHERE br.item_id = i.item_id AND br.status = 'pending'
                   AND br.end_at > statement_timestamp()) AS pending_count
            """ + _ITEM_FROM + " WHERE i.owner_id = %s ORDER BY i.item_id DESC LIMIT %s OFFSET %s",
            (owner_id, limit, offset), many=True,
        )

    def item(self, item_id, *, lock=False):
        query = _ITEM_SELECT + " WHERE i.item_id = %s"
        if lock:
            query += " FOR UPDATE OF i"
        return self._fetch(query, (item_id,))

    def create_item(self, owner_id, fields):
        return self._fetch(
            """
            INSERT INTO public.item (owner_id, category_id, title, description, condition,
                                     pickup_location, hourly_price, daily_price)
            VALUES (%(owner_id)s, %(category_id)s, %(title)s, %(description)s, %(condition)s,
                    %(pickup_location)s, %(hourly_price)s, %(daily_price)s)
            RETURNING item_id
            """,
            {**fields, "owner_id": owner_id},
        )["item_id"]

    def update_item(self, item_id, fields):
        self.connection.execute(
            """
            UPDATE public.item SET category_id = %(category_id)s, title = %(title)s,
                description = %(description)s, condition = %(condition)s,
                pickup_location = %(pickup_location)s, hourly_price = %(hourly_price)s,
                daily_price = %(daily_price)s
            WHERE item_id = %(item_id)s
            """,
            {**fields, "item_id": item_id},
        )

    def set_item_listed(self, item_id, listed):
        self.connection.execute(
            "UPDATE public.item SET is_listed = %s WHERE item_id = %s", (listed, item_id)
        )

    def unlist_item_as_admin(self, item_id):
        self.connection.execute(
            "UPDATE public.item SET is_listed = FALSE, unlisted_by_admin = TRUE WHERE item_id = %s",
            (item_id,),
        )

    def reject_pending_requests(self, item_id):
        """Reject the pending requests of a removed listing and notify the borrowers.

        A request group is decided as a whole (docs/bulk_rental.md), so the pending partners of
        the listing's group requests are rejected too, even though they belong to other
        listings. Runs while the caller holds the item lock. The requests are locked in
        request_id order first, like every other decision, so this cannot deadlock with an
        acceptance. One notification is sent per group and one per single request, attached
        to the lowest request_id (as services.notifications.notify_request_decisions does).
        The notification kind is 'listing_removed', so borrowers see that the listing is gone
        rather than that the owner turned them down. Requests whose period has already ended
        are rejected too, so no request of a removed listing stays pending.
        Returns the number of rejected requests."""
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT br.request_id
                FROM public.borrow_request AS br
                WHERE br.status = 'pending'
                    AND (br.item_id = %(item_id)s
                         OR br.request_id IN (
                             SELECT partner.request_id
                             FROM public.borrow_request AS own
                             JOIN public.request_group_member AS gm ON gm.request_id = own.request_id
                             JOIN public.request_group_member AS partner ON partner.group_id = gm.group_id
                             WHERE own.item_id = %(item_id)s AND own.status = 'pending'))
                ORDER BY br.request_id
                FOR UPDATE OF br
                """,
                {"item_id": item_id},
            )
            request_ids = [row[0] for row in cursor.fetchall()]
        if not request_ids:
            return 0
        # One statement, so every member of a group gets the same decision time (group rule 3).
        return self._fetch(
            """
            WITH rejected AS (
                UPDATE public.borrow_request AS br
                SET status = 'rejected', decided_at = statement_timestamp()
                WHERE br.request_id = ANY(%(request_ids)s) AND br.status = 'pending'
                RETURNING br.request_id, br.borrower_id, br.decided_at,
                    (SELECT gm.group_id FROM public.request_group_member AS gm
                     WHERE gm.request_id = br.request_id) AS group_id
            ), notified AS (
                INSERT INTO public.notification (recipient_id, request_id, kind, created_at)
                SELECT DISTINCT ON (group_id IS NULL, COALESCE(group_id, request_id))
                    borrower_id, request_id, 'listing_removed', decided_at
                FROM rejected
                ORDER BY group_id IS NULL, COALESCE(group_id, request_id), request_id
                RETURNING 1
            )
            SELECT (SELECT COUNT(*) FROM rejected) AS rejected_count,
                   (SELECT COUNT(*) FROM notified) AS notified_count
            """,
            {"request_ids": request_ids},
        )["rejected_count"]

    def pending_request_count(self, item_id):
        return self._fetch(
            # Only requests the owner can still accept (their period has not ended), as on
            # My listings.
            """
            SELECT COUNT(*) AS pending FROM public.borrow_request
            WHERE item_id = %s AND status = 'pending' AND end_at > statement_timestamp()
            """,
            (item_id,),
        )["pending"]

    def has_open_loans(self, item_id):
        """Loans of the listing that are not over yet: awaiting pickup, out, or returned but
        not confirmed (the same statuses that block closing an account)."""
        return self._fetch(
            """
            SELECT EXISTS (
                SELECT 1 FROM public.loan AS l
                JOIN public.borrow_request AS br ON br.request_id = l.request_id
                WHERE br.item_id = %s
                  AND l.status IN ('awaiting_pickup', 'active', 'return_reported')
            ) AS has_open
            """,
            (item_id,),
        )["has_open"]

    def has_request_history(self, item_id):
        return self._fetch(
            "SELECT EXISTS (SELECT 1 FROM public.borrow_request WHERE item_id = %s) AS has_history",
            (item_id,),
        )["has_history"]

    def delete_item(self, item_id):
        self.connection.execute("DELETE FROM public.item WHERE item_id = %s", (item_id,))

    def earnings(self, owner_id, start_date=None, end_date=None, item_id=None):
        """Paid requests for the owner's listings, in one aggregate with three grouping sets:
        one row per listing (is_item), one row per month (is_month) and the total row.

        Payment is settled at pickup, so a request counts as earned once its loan is picked up
        (active, return reported or completed), as booked while its loan awaits pickup, and as
        pending while the owner can still decide it. Requests and loans whose period has ended
        before that step happened can no longer be accepted or picked up
        (services.borrow_requests, services.loans), so they are left out, like rejected and
        withdrawn requests, cancelled loans and free requests (total_price NULL).

        A month is the Istanbul calendar month in which the rental starts. start_date and
        end_date (inclusive Istanbul dates, each optional) keep only rentals that start in that
        range, and item_id keeps one listing. Rows come in the order: listings (highest
        earnings first), months (oldest first), and always the total row last, also when
        nothing matches.
        """
        return self._fetch(
            """
            WITH paid AS (
                SELECT
                    i.item_id,
                    i.title,
                    date_trunc('month', br.start_at AT TIME ZONE 'Europe/Istanbul')::date AS month,
                    br.total_price,
                    CASE
                        WHEN l.status IN ('active', 'return_reported', 'completed') THEN 'earned'
                        WHEN l.status = 'awaiting_pickup'
                             AND br.end_at > statement_timestamp() THEN 'booked'
                        WHEN br.status = 'pending'
                             AND br.end_at > statement_timestamp() THEN 'pending'
                    END AS state
                FROM public.item AS i
                JOIN public.borrow_request AS br ON br.item_id = i.item_id
                LEFT JOIN public.loan AS l ON l.request_id = br.request_id
                WHERE i.owner_id = %(owner_id)s
                    AND br.total_price IS NOT NULL
                    AND (%(item_id)s::bigint IS NULL OR i.item_id = %(item_id)s)
                    AND (%(start_date)s::date IS NULL
                         OR br.start_at >= (%(start_date)s::date::timestamp AT TIME ZONE 'Europe/Istanbul'))
                    AND (%(end_date)s::date IS NULL
                         OR br.start_at < ((%(end_date)s::date + 1)::timestamp AT TIME ZONE 'Europe/Istanbul'))
            )
            SELECT
                GROUPING(item_id) = 0 AS is_item,
                GROUPING(month) = 0 AS is_month,
                item_id,
                title,
                month,
                COUNT(*) FILTER (WHERE state = 'earned') AS earned_count,
                COALESCE(SUM(total_price) FILTER (WHERE state = 'earned'), 0) AS earned,
                COUNT(*) FILTER (WHERE state = 'booked') AS booked_count,
                COALESCE(SUM(total_price) FILTER (WHERE state = 'booked'), 0) AS booked,
                COUNT(*) FILTER (WHERE state = 'pending') AS pending_count,
                COALESCE(SUM(total_price) FILTER (WHERE state = 'pending'), 0) AS pending
            FROM paid
            WHERE state IS NOT NULL
            GROUP BY GROUPING SETS ((item_id, title), (month), ())
            ORDER BY GROUPING(item_id), GROUPING(month), month,
                     earned DESC, booked DESC, pending DESC, item_id DESC
            """,
            {"owner_id": owner_id, "start_date": start_date, "end_date": end_date,
             "item_id": item_id},
            many=True,
        )

    def demand(self, start_date, end_date):
        return self._fetch(_DEMAND_SQL, {"start_date": start_date, "end_date": end_date}, many=True)
