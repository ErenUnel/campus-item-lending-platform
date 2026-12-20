from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from psycopg.errors import DeadlockDetected

from csrf import validate_csrf_token
from routes.loans import read_session_account_id
from services.borrow_requests import RequestError, RequestValidationError


_MAX_ID = 2**63 - 1
_REQUEST_PATH = f"/<int(min=1,max={_MAX_ID}):request_id>"
_GROUP_PATH = f"/groups/<int(min=1,max={_MAX_ID}):group_id>"
_ERRORS = {
    "not_found": (404, "Not found"),
    "forbidden": (403, "Forbidden"),
    "conflict": (409, "Conflict"),
}


def create_borrow_request_blueprint(
    service, availability_service, account_id_reader=read_session_account_id
):
    blueprint = Blueprint("requests", __name__, url_prefix="/requests")

    def back_to_list(direction):
        page = request.form.get("page", 1, type=int)
        return redirect(
            url_for("requests.index", direction=direction, page=page if page > 1 else None),
            code=303,
        )

    @blueprint.before_request
    def authenticate():
        account_id = account_id_reader()
        if type(account_id) is not int or not 1 <= account_id <= _MAX_ID:
            abort(401, description="Sign in to continue.")
        g.request_actor_id = account_id

        if request.method == "POST":
            validate_csrf_token()

    @blueprint.after_request
    def protect_private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(RequestError)
    def request_error(error):
        status, title = _ERRORS[error.code]
        return render_template("error.html", title=title, message=str(error)), status

    @blueprint.errorhandler(RequestValidationError)
    def invalid_request(error):
        # Show the search for the same time range again, with the reason above the results.
        search_args = {
            "start_date": request.form.get("search_start_date") or request.form.get("start_date", ""),
            "start_time": request.form.get("search_start_time") or request.form.get("start_time", ""),
            "end_date": request.form.get("search_end_date") or request.form.get("end_date", ""),
            "end_time": request.form.get("search_end_time") or request.form.get("end_time", ""),
            "category_id": request.form.get("category_id", ""),
            "q": request.form.get("q", ""),
            "page": request.form.get("page", ""),
            "item_id": request.form.get("search_item_id", ""),
        }
        page = availability_service.search(g.request_actor_id, search_args)
        return render_template(
            "availability/search.html", **page, request_error=str(error)
        ), 400

    @blueprint.errorhandler(DeadlockDetected)
    def concurrent_change(_error):
        message = "Another change to the same item happened at the same moment. Please try again."
        return render_template("error.html", title="Conflict", message=message), 409

    # ------------------------------------------------------------------ FR-06
    @blueprint.get("")
    def index():
        page = service.list_page(
            g.request_actor_id,
            request.args.get("direction", "incoming"),
            request.args.get("page", 1, type=int),
        )
        return render_template("requests/index.html", **page)

    @blueprint.post("")
    def submit():
        title = service.submit(g.request_actor_id, request.form)
        flash(f"Your request for “{title}” has been sent to the owner.")
        return redirect(url_for("requests.index", direction="outgoing"), code=303)

    @blueprint.post("/groups")
    def submit_group():
        titles = service.submit_group(g.request_actor_id, request.form)
        flash(f"Your request for {len(titles)} listings ({', '.join(titles)}) has been sent to the owner.")
        return redirect(url_for("requests.index", direction="outgoing"), code=303)

    @blueprint.post(_REQUEST_PATH + "/withdraw")
    def withdraw(request_id):
        service.withdraw(request_id, g.request_actor_id)
        flash("Your request has been withdrawn.")
        return back_to_list("outgoing")

    @blueprint.post(_REQUEST_PATH + "/accept")
    def accept(request_id):
        loan_id, rejected = service.accept(request_id, g.request_actor_id)
        message = "Request accepted. The loan is awaiting pickup."
        if rejected:
            message += f" {rejected} overlapping pending request(s) were rejected automatically."
        flash(message)
        return redirect(url_for("loans.timeline", loan_id=loan_id), code=303)

    @blueprint.post(_REQUEST_PATH + "/reject")
    def reject(request_id):
        service.reject(request_id, g.request_actor_id)
        flash("Request rejected. The borrower has been notified.")
        return back_to_list("incoming")

    # ------------------------------------------------------------------ bulk rental groups
    @blueprint.post(_GROUP_PATH + "/withdraw")
    def withdraw_group(group_id):
        count = service.withdraw_group(group_id, g.request_actor_id)
        flash(f"Your request for {count} listings has been withdrawn.")
        return back_to_list("outgoing")

    @blueprint.post(_GROUP_PATH + "/accept")
    def accept_group(group_id):
        loan_ids, rejected = service.accept_group(group_id, g.request_actor_id)
        message = f"Group accepted. {len(loan_ids)} loans are awaiting pickup."
        if rejected:
            message += f" {rejected} overlapping pending request(s) were rejected automatically."
        flash(message)
        return back_to_list("incoming")

    @blueprint.post(_GROUP_PATH + "/reject")
    def reject_group(group_id):
        count = service.reject_group(group_id, g.request_actor_id)
        flash(f"The request for {count} listings was rejected. The borrower has been notified.")
        return back_to_list("incoming")

    return blueprint
