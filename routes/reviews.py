from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from csrf import validate_csrf_token
from routes.loans import read_session_account_id
from services.reviews import (
    COMMENT_MAX_LENGTH,
    ReviewError,
    ReviewValidationError,
    split_loan_reviews,
)


_MAX_ID = 2**63 - 1
_ID = f"int(min=1,max={_MAX_ID})"
_ERRORS = {
    "not_found": (404, "Not found"),
    "forbidden": (403, "Forbidden"),
    "conflict": (409, "Conflict"),
}


def create_review_blueprint(service, account_id_reader=read_session_account_id):
    blueprint = Blueprint("reviews", __name__)

    def render_loan_reviews(loan_id, values=None, errors=None):
        loan = service.get_loan_reviews(loan_id, g.review_viewer_id)
        own_review, other_review = split_loan_reviews(loan, g.review_viewer_id)
        if values is None and own_review is not None:
            values = {"rating": str(own_review["rating"]), "comment": own_review["comment"] or ""}
        is_owner = g.review_viewer_id == loan["owner_id"]
        return render_template(
            "reviews/loan_reviews.html",
            loan=loan,
            own_review=own_review,
            other_review=other_review,
            other_party_id=loan["borrower_id"] if is_owner else loan["owner_id"],
            other_party_name=loan["borrower_name"] if is_owner else loan["owner_name"],
            other_party_role="borrower" if is_owner else "lender",
            values=values or {"rating": "", "comment": ""},
            errors=errors or {},
            comment_max_length=COMMENT_MAX_LENGTH,
        )

    @blueprint.before_request
    def authenticate():
        account_id = account_id_reader()
        if type(account_id) is not int or not 1 <= account_id <= _MAX_ID:
            abort(401, description="Sign in to continue.")
        g.review_viewer_id = account_id

        if request.method == "POST":
            validate_csrf_token()

    @blueprint.after_request
    def protect_private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(ReviewError)
    def review_error(error):
        status, title = _ERRORS[error.code]
        return render_template("error.html", title=title, message=str(error)), status

    @blueprint.errorhandler(ReviewValidationError)
    def invalid_review(error):
        return render_loan_reviews(error.loan_id, error.values, error.errors), 400

    @blueprint.get(f"/loans/<{_ID}:loan_id>/reviews")
    def loan_reviews(loan_id):
        return render_loan_reviews(loan_id)

    @blueprint.post(f"/loans/<{_ID}:loan_id>/reviews")
    def create_review(loan_id):
        service.create_review(loan_id, g.review_viewer_id, request.form)
        flash("Your review has been saved.", "success")
        return redirect(url_for("reviews.loan_reviews", loan_id=loan_id), code=303)

    @blueprint.post(f"/reviews/<{_ID}:review_id>/edit")
    def edit_review(review_id):
        loan_id = service.update_review(review_id, g.review_viewer_id, request.form)
        flash("Your review has been updated.", "success")
        return redirect(url_for("reviews.loan_reviews", loan_id=loan_id), code=303)

    @blueprint.post(f"/reviews/<{_ID}:review_id>/delete")
    def delete_review(review_id):
        loan_id = service.delete_own_review(review_id, g.review_viewer_id)
        flash("Your review has been removed.", "success")
        return redirect(url_for("reviews.loan_reviews", loan_id=loan_id), code=303)

    @blueprint.get(f"/accounts/<{_ID}:account_id>/ratings")
    def profile_ratings(account_id):
        return render_template(
            "reviews/profile.html", profile=service.get_profile(account_id, g.review_viewer_id)
        )

    @blueprint.post(f"/admin/reviews/<{_ID}:review_id>/delete")
    def admin_delete_review(review_id):
        reviewed_id = service.admin_delete_review(review_id, g.review_viewer_id)
        flash("The review has been removed.", "success")
        return redirect(url_for("reviews.profile_ratings", account_id=reviewed_id), code=303)

    return blueprint
