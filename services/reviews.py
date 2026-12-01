COMMENT_MAX_LENGTH = 1000


class ReviewError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ReviewValidationError(Exception):
    """Invalid form input. Carries the field errors and the values to show again."""

    def __init__(self, loan_id, errors, values):
        super().__init__("Invalid review.")
        self.loan_id = loan_id
        self.errors = errors
        self.values = values


def parse_review_form(form):
    values = {
        "rating": form.get("rating", "").strip(),
        "comment": form.get("comment", "").strip(),
    }
    errors = {}

    rating = None
    if not values["rating"]:
        errors["rating"] = "Choose a rating from 1 to 5."
    elif values["rating"] not in {"1", "2", "3", "4", "5"}:
        errors["rating"] = "The rating must be a whole number from 1 to 5."
    else:
        rating = int(values["rating"])

    if len(values["comment"]) > COMMENT_MAX_LENGTH:
        errors["comment"] = f"The comment can be at most {COMMENT_MAX_LENGTH} characters."

    return rating, values["comment"] or None, values, errors


def split_loan_reviews(loan, viewer_id):
    """Separate the viewer's own review from the one written about them."""
    own = next((r for r in loan["reviews"] if r["author_id"] == viewer_id), None)
    other = next((r for r in loan["reviews"] if r["author_id"] != viewer_id), None)
    return own, other


class ReviewService:
    def __init__(self, review_transaction):
        self.review_transaction = review_transaction

    def get_loan_reviews(self, loan_id, viewer_id):
        with self.review_transaction() as reviews:
            loan = reviews.get_loan_reviews(loan_id, viewer_id)
            if loan is None:
                raise ReviewError("not_found", "Loan not found.")
            return loan

    def create_review(self, loan_id, viewer_id, form):
        rating, comment, values, errors = parse_review_form(form)
        with self.review_transaction() as reviews:
            loan = reviews.get_loan_reviews(loan_id, viewer_id)
            if loan is None:
                raise ReviewError("not_found", "Loan not found.")
            if loan["status"] != "completed":
                raise ReviewError("conflict", "You can review only after the loan is completed.")
            if errors:
                raise ReviewValidationError(loan_id, errors, values)
            if reviews.insert_review(loan_id, viewer_id, rating, comment) is None:
                raise ReviewError("conflict", "You have already reviewed this loan.")

    def update_review(self, review_id, viewer_id, form):
        rating, comment, values, errors = parse_review_form(form)
        with self.review_transaction() as reviews:
            review = self._lock_own_review(reviews, review_id, viewer_id)
            if errors:
                raise ReviewValidationError(review["loan_id"], errors, values)
            reviews.update_review(review_id, rating, comment)
            return review["loan_id"]

    def delete_own_review(self, review_id, viewer_id):
        with self.review_transaction() as reviews:
            review = self._lock_own_review(reviews, review_id, viewer_id)
            reviews.delete_review(review_id)
            return review["loan_id"]

    def admin_delete_review(self, review_id, viewer_id):
        with self.review_transaction() as reviews:
            viewer = reviews.get_active_viewer(viewer_id)
            if viewer is None or viewer["role"] != "admin":
                raise ReviewError("forbidden", "Only administrators can remove other users' reviews.")
            deleted = reviews.delete_review(review_id)
            if deleted is None:
                raise ReviewError("not_found", "Review not found.")
            return deleted["reviewed_id"]

    def get_profile(self, account_id, viewer_id):
        with self.review_transaction() as reviews:
            viewer = reviews.get_active_viewer(viewer_id)
            if viewer is None:
                raise ReviewError("forbidden", "Your account is not active.")
            ratings = reviews.get_profile_ratings(account_id)
            if not ratings:
                raise ReviewError("not_found", "Account not found.")

            total = sum(row["review_count"] for row in ratings)
            rating_sum = sum(row["rating_sum"] for row in ratings)
            overall = round(rating_sum / total, 2) if total else None
            return {
                "account_id": account_id,
                "full_name": ratings[0]["full_name"],
                "ratings": ratings,
                "review_count": total,
                "overall_rating": overall,
                "received_reviews": reviews.list_received_reviews(account_id),
                "viewer_is_admin": viewer["role"] == "admin",
            }

    def _lock_own_review(self, reviews, review_id, viewer_id):
        viewer = reviews.get_active_viewer(viewer_id)
        review = reviews.lock_review(review_id)
        if review is None or viewer is None:
            raise ReviewError("not_found", "Review not found.")
        if review["author_id"] != viewer_id:
            raise ReviewError("forbidden", "You can change only your own review.")
        return review
