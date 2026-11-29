import secrets

from flask import Blueprint, g, jsonify, request, session

from services.loans import LoanError


_MAX_ID = 2**63 - 1
_LOAN_PATH = f"/<int(min=1,max={_MAX_ID}):loan_id>"
_CSRF_SESSION_KEY = "loan_csrf_token"
_ERROR_STATUS = {"not_found": 404, "forbidden": 403, "conflict": 409}


def read_session_account_id():
    return session.get("account_id")


def create_loan_blueprint(service, account_id_reader=read_session_account_id):
    blueprint = Blueprint("loans", __name__, url_prefix="/loans")

    @blueprint.before_request
    def authenticate():
        account_id = account_id_reader()
        if type(account_id) is not int or not 1 <= account_id <= _MAX_ID:
            return jsonify(error="unauthenticated", message="Sign in to continue."), 401
        g.loan_actor_id = account_id

        if request.method == "POST":
            expected = session.get(_CSRF_SESSION_KEY)
            received = request.headers.get("X-CSRF-Token", "")
            if not expected or not secrets.compare_digest(expected.encode(), received.encode()):
                return jsonify(error="invalid_csrf_token", message="Invalid CSRF token."), 403

    @blueprint.after_request
    def protect_private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(LoanError)
    def loan_error(error):
        return jsonify(error=error.code, message=str(error)), _ERROR_STATUS[error.code]

    @blueprint.get("/csrf-token")
    def csrf_token():
        token = session.get(_CSRF_SESSION_KEY)
        if token is None:
            token = secrets.token_urlsafe(32)
            session[_CSRF_SESSION_KEY] = token
        return jsonify(csrf_token=token)

    @blueprint.get("/overdue")
    def overdue():
        return jsonify(loans=service.list_overdue(g.loan_actor_id))

    @blueprint.get(_LOAN_PATH)
    def timeline(loan_id):
        return jsonify(loan=service.get_timeline(loan_id, g.loan_actor_id))

    @blueprint.post(_LOAN_PATH + "/pickup")
    def pickup(loan_id):
        return jsonify(loan=service.transition(loan_id, g.loan_actor_id, "pickup"))

    @blueprint.post(_LOAN_PATH + "/cancel")
    def cancel(loan_id):
        return jsonify(loan=service.transition(loan_id, g.loan_actor_id, "cancel"))

    @blueprint.post(_LOAN_PATH + "/report-return")
    def report_return(loan_id):
        return jsonify(loan=service.transition(loan_id, g.loan_actor_id, "report-return"))

    @blueprint.post(_LOAN_PATH + "/confirm-return")
    def confirm_return(loan_id):
        return jsonify(loan=service.transition(loan_id, g.loan_actor_id, "confirm-return"))

    return blueprint
