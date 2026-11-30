from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from csrf import validate_csrf_token
from services.loans import LoanError, available_loan_actions


_MAX_ID = 2**63 - 1
_LOAN_PATH = f"/<int(min=1,max={_MAX_ID}):loan_id>"
_ERRORS = {
    "not_found": (404, "Not found"),
    "forbidden": (403, "Forbidden"),
    "conflict": (409, "Conflict"),
}


def read_session_account_id():
    return session.get("account_id")


def create_loan_blueprint(service, account_id_reader=read_session_account_id):
    blueprint = Blueprint("loans", __name__, url_prefix="/loans")

    def update_loan(loan_id, action, message):
        service.transition(loan_id, g.loan_actor_id, action)
        flash(message, "success")
        return redirect(url_for("loans.timeline", loan_id=loan_id), code=303)

    @blueprint.before_request
    def authenticate():
        account_id = account_id_reader()
        if type(account_id) is not int or not 1 <= account_id <= _MAX_ID:
            abort(401, description="Sign in to continue.")
        g.loan_actor_id = account_id

        if request.method == "POST":
            validate_csrf_token()

    @blueprint.after_request
    def protect_private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(LoanError)
    def loan_error(error):
        status, title = _ERRORS[error.code]
        return render_template("error.html", title=title, message=str(error)), status

    @blueprint.get("/overdue")
    def overdue():
        return render_template(
            "loans/overdue.html", loans=service.list_overdue(g.loan_actor_id), viewer_id=g.loan_actor_id
        )

    @blueprint.get(_LOAN_PATH)
    def timeline(loan_id):
        loan = service.get_timeline(loan_id, g.loan_actor_id)
        return render_template(
            "loans/timeline.html", loan=loan, actions=available_loan_actions(loan, g.loan_actor_id)
        )

    @blueprint.post(_LOAN_PATH + "/pickup")
    def pickup(loan_id):
        return update_loan(loan_id, "pickup", "Pickup confirmed.")

    @blueprint.post(_LOAN_PATH + "/cancel")
    def cancel(loan_id):
        return update_loan(loan_id, "cancel", "Loan cancelled.")

    @blueprint.post(_LOAN_PATH + "/report-return")
    def report_return(loan_id):
        return update_loan(loan_id, "report-return", "Return reported.")

    @blueprint.post(_LOAN_PATH + "/confirm-return")
    def confirm_return(loan_id):
        return update_loan(loan_id, "confirm-return", "Return confirmed.")

    return blueprint
