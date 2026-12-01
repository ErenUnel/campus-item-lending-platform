from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from psycopg import Error as DatabaseError

from csrf import validate_csrf_token
from db import DatabaseNotConfigured
from routes.loans import read_session_account_id
from services.notifications import NotificationError


_MAX_ID = 2**63 - 1
_NOTIFICATION_PATH = f"/<int(min=1,max={_MAX_ID}):notification_id>"


def _valid_account_id(account_id):
    return type(account_id) is int and 1 <= account_id <= _MAX_ID


def create_unread_count_reader(service, account_id_reader=read_session_account_id):
    """Template global for the navigation badge. Returns None when nobody is signed in."""

    def unread_notification_count():
        account_id = account_id_reader()
        if not _valid_account_id(account_id):
            return None
        if "unread_notification_count" not in g:
            try:
                g.unread_notification_count = service.unread_count(account_id)
            except (DatabaseNotConfigured, DatabaseError):
                # The badge must not break the page (for example the database error page).
                g.unread_notification_count = None
        return g.unread_notification_count

    return unread_notification_count


def create_notification_blueprint(service, account_id_reader=read_session_account_id):
    blueprint = Blueprint("notifications", __name__, url_prefix="/notifications")

    def back_to_list():
        page = request.form.get("page", 1, type=int)
        return redirect(url_for("notifications.index", page=page if page > 1 else None), code=303)

    @blueprint.before_request
    def authenticate():
        account_id = account_id_reader()
        if not _valid_account_id(account_id):
            abort(401, description="Sign in to continue.")
        g.notification_recipient_id = account_id

        if request.method == "POST":
            validate_csrf_token()

    @blueprint.after_request
    def protect_private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(NotificationError)
    def notification_error(error):
        return render_template("error.html", title="Not found", message=str(error)), 404

    @blueprint.get("")
    def index():
        result = service.list_page(
            g.notification_recipient_id, request.args.get("page", 1, type=int)
        )
        return render_template("notifications/index.html", **result)

    @blueprint.post(_NOTIFICATION_PATH + "/read")
    def mark_read(notification_id):
        service.mark_read(notification_id, g.notification_recipient_id)
        return back_to_list()

    @blueprint.post(_NOTIFICATION_PATH + "/open")
    def open_notification(notification_id):
        loan_id = service.mark_read(notification_id, g.notification_recipient_id)
        if loan_id is None:
            return back_to_list()
        return redirect(url_for("loans.timeline", loan_id=loan_id), code=303)

    @blueprint.post("/read-all")
    def mark_all_read():
        service.mark_all_read(g.notification_recipient_id)
        flash("All notifications are marked as read.", "success")
        return back_to_list()

    @blueprint.post(_NOTIFICATION_PATH + "/delete")
    def delete(notification_id):
        service.delete(notification_id, g.notification_recipient_id)
        flash("Notification removed.", "success")
        return back_to_list()

    return blueprint
