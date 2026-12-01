from pathlib import Path

from psycopg.rows import dict_row


_PROFILE_RATINGS_QUERY = (
    Path(__file__).resolve().parents[1] / "sql" / "queries" / "q05_profile_ratings_by_role.sql"
).read_text(encoding="utf-8")

_RECEIVED_REVIEWS_LIMIT = 50


class ReviewRepository:
    def __init__(self, connection):
        self.connection = connection

    def get_active_viewer(self, account_id):
        return self._fetchone(
            """
            SELECT account_id, role
            FROM public.account
            WHERE account_id = %s AND is_active
            """,
            (account_id,),
        )

    def get_loan_reviews(self, loan_id, account_id):
        """Return the loan, its participants and both reviews, or None for non-participants."""
        return self._fetchone(
            """
            SELECT l.loan_id, l.status, i.title AS item_title,
                   i.owner_id, owner.full_name AS owner_name,
                   br.borrower_id, borrower.full_name AS borrower_name,
                   COALESCE(
                       (
                           SELECT jsonb_agg(
                                      jsonb_build_object(
                                          'review_id', r.review_id,
                                          'author_id', r.author_id,
                                          'rating', r.rating,
                                          'comment', r.comment,
                                          'created_on',
                                          to_char(r.created_at AT TIME ZONE 'Europe/Istanbul',
                                                  'YYYY-MM-DD')
                                      )
                                      ORDER BY r.created_at, r.review_id
                                  )
                           FROM public.review AS r
                           WHERE r.loan_id = l.loan_id
                       ),
                       '[]'::jsonb
                   ) AS reviews
            FROM public.loan AS l
            JOIN public.borrow_request AS br ON br.request_id = l.request_id
            JOIN public.item AS i ON i.item_id = br.item_id
            JOIN public.account AS owner ON owner.account_id = i.owner_id
            JOIN public.account AS borrower ON borrower.account_id = br.borrower_id
            JOIN public.account AS viewer ON viewer.account_id = %s AND viewer.is_active
            WHERE l.loan_id = %s AND viewer.account_id IN (i.owner_id, br.borrower_id)
            """,
            (account_id, loan_id),
        )

    def insert_review(self, loan_id, author_id, rating, comment):
        """Insert the author's review; return None if the author already reviewed this loan."""
        return self._fetchone(
            """
            INSERT INTO public.review (loan_id, author_id, rating, comment)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (loan_id, author_id) DO NOTHING
            RETURNING review_id, loan_id
            """,
            (loan_id, author_id, rating, comment),
        )

    def lock_review(self, review_id):
        return self._fetchone(
            """
            SELECT review_id, loan_id, author_id
            FROM public.review
            WHERE review_id = %s
            FOR UPDATE
            """,
            (review_id,),
        )

    def update_review(self, review_id, rating, comment):
        return self._fetchone(
            """
            UPDATE public.review
            SET rating = %s, comment = %s
            WHERE review_id = %s
            RETURNING review_id, loan_id
            """,
            (rating, comment, review_id),
        )

    def delete_review(self, review_id):
        """Delete the review and return the person it was about."""
        return self._fetchone(
            """
            DELETE FROM public.review AS r
            USING public.loan AS l, public.borrow_request AS br, public.item AS i
            WHERE r.review_id = %s
                AND l.loan_id = r.loan_id
                AND br.request_id = l.request_id
                AND i.item_id = br.item_id
            RETURNING r.review_id, r.loan_id,
                      CASE WHEN r.author_id = i.owner_id THEN br.borrower_id
                           ELSE i.owner_id END AS reviewed_id
            """,
            (review_id,),
        )

    def get_profile_ratings(self, account_id):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(_PROFILE_RATINGS_QUERY, {"account_id": account_id})
            return cursor.fetchall()

    def list_received_reviews(self, account_id):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """
                SELECT r.review_id, r.rating, r.comment,
                       to_char(r.created_at AT TIME ZONE 'Europe/Istanbul', 'YYYY-MM-DD')
                           AS created_on,
                       author.full_name AS author_name, i.title AS item_title,
                       CASE WHEN r.author_id = i.owner_id THEN 'borrower' ELSE 'lender' END
                           AS reviewed_role
                FROM public.review AS r
                JOIN public.loan AS l ON l.loan_id = r.loan_id
                JOIN public.borrow_request AS br ON br.request_id = l.request_id
                JOIN public.item AS i ON i.item_id = br.item_id
                JOIN public.account AS author ON author.account_id = r.author_id
                WHERE %(account_id)s IN (i.owner_id, br.borrower_id)
                    AND r.author_id <> %(account_id)s
                ORDER BY r.created_at DESC, r.review_id DESC
                LIMIT %(limit)s
                """,
                {"account_id": account_id, "limit": _RECEIVED_REVIEWS_LIMIT},
            )
            return cursor.fetchall()

    def _fetchone(self, query, params=()):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()
