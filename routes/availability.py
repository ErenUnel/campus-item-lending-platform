from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from psycopg.errors import DeadlockDetected

from csrf import validate_csrf_token
from routes.loans import read_session_account_id
from services.availability import (
    AvailabilityError,
    AvailabilityValidationError,
    format_dt_range,
)


_MAX_ID = 2**63 - 1
_ID = f"int(min=1,max={_MAX_ID})"
_ITEM_PATH = f"/items/<{_ID}:item_id>/availability"
_PERIOD_PATH = _ITEM_PATH + f"/<{_ID}:period_id>"
_ERRORS = {
    "not_found": (404, "Not found"),
    "forbidden": (403, "Forbidden"),
    "conflict": (409, "Conflict"),
}


def create_availability_blueprint(service, account_id_reader=read_session_account_id):
    blueprint = Blueprint("availability", __name__)

    def render_manage(item_id, form_period_id=None, values=None, errors=None, status=200):
        page = service.get_item_availability(item_id, g.availability_viewer_id)
        return render_template(
            "availability/manage.html",
            **page,
            form_period_id=form_period_id,
            values=values or {},
            errors=errors or {},
        ), status

    @blueprint.before_request
    def authenticate():
        account_id = account_id_reader()
        if type(account_id) is not int or not 1 <= account_id <= _MAX_ID:
            abort(401, description="Sign in to continue.")
        g.availability_viewer_id = account_id

        if request.method == "POST":
            validate_csrf_token()

    @blueprint.after_request
    def protect_private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(AvailabilityError)
    def availability_error(error):
        status, title = _ERRORS[error.code]
        return render_template("error.html", title=title, message=str(error)), status

    @blueprint.errorhandler(AvailabilityValidationError)
    def invalid_window(error):
        return render_manage(error.item_id, error.period_id, error.values, error.errors, 400)

    @blueprint.errorhandler(DeadlockDetected)
    def concurrent_change(_error):
        message = "Another change to the same item happened at the same moment. Please try again."
        return render_template("error.html", title="Conflict", message=message), 409

    # ------------------------------------------------------------------ FR-05: owner's windows
    @blueprint.get("/availability")
    def my_items():
        page = service.list_my_items(
            g.availability_viewer_id, request.args.get("page", 1, type=int)
        )
        return render_template("availability/my_items.html", **page)

    @blueprint.get(_ITEM_PATH)
    def manage(item_id):
        return render_manage(item_id)

    @blueprint.post(_ITEM_PATH)
    def add_period(item_id):
        period = service.add_period(item_id, g.availability_viewer_id, request.form)
        flash(f"Available: {format_dt_range(period['start_at'], period['end_at'])}.")
        return redirect(url_for("availability.manage", item_id=item_id), code=303)

    @blueprint.post(_ITEM_PATH + "/bulk")
    def add_daily_periods(item_id):
        periods = service.add_daily_periods(item_id, g.availability_viewer_id, request.form)
        count = len(periods)
        flash(f"Added {count} daily availability window{'s' if count != 1 else ''}.")
        return redirect(url_for("availability.manage", item_id=item_id), code=303)

    @blueprint.post(_PERIOD_PATH + "/edit")
    def edit_period(item_id, period_id):
        period = service.update_period(item_id, period_id, g.availability_viewer_id, request.form)
        flash(f"Window changed to {format_dt_range(period['start_at'], period['end_at'])}.")
        return redirect(url_for("availability.manage", item_id=item_id), code=303)

    @blueprint.post(_PERIOD_PATH + "/delete")
    def delete_period(item_id, period_id):
        period = service.delete_period(item_id, period_id, g.availability_viewer_id)
        flash(f"Window {format_dt_range(period['start_at'], period['end_at'])} removed.")
        return redirect(url_for("availability.manage", item_id=item_id), code=303)

    # ------------------------------------------------------------------ FR-05: time search (Q-03)
    @blueprint.get("/items/available")
    def search():
        page = service.search(g.availability_viewer_id, request.args)
        status = 400 if page["errors"] else 200
        return render_template("availability/search.html", **page), status

    return blueprint
