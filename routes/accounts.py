from functools import wraps

from flask import (
    Blueprint,
    abort,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from psycopg import Error as DatabaseError
from psycopg.errors import DeadlockDetected, SerializationFailure

from csrf import validate_csrf_token
from db import DatabaseNotConfigured
from routes.loans import read_session_account_id
from services.accounts import (
    CONTACT_METHODS,
    PASSWORD_MIN_LENGTH,
    AccountError,
    AccountValidationError,
)


_MAX_ID = 2**63 - 1
_ACCOUNT_PATH = f"/admin/accounts/<int(min=1,max={_MAX_ID}):account_id>"
_ERRORS = {
    "not_found": (404, "Not found"),
    "forbidden": (403, "Forbidden"),
    "conflict": (409, "Conflict"),
}


def _valid_account_id(account_id):
    return type(account_id) is int and 1 <= account_id <= _MAX_ID


def sign_in(account_id):
    """Start a fresh session (new CSRF token) for the authenticated account."""
    session.clear()
    session["account_id"] = account_id


def create_account_blueprint(service, account_id_reader=read_session_account_id):
    blueprint = Blueprint("accounts", __name__)

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if g.get("current_account") is None:
                flash("Sign in to continue.")
                return redirect(url_for("accounts.login"), code=303)
            return view(*args, **kwargs)

        return wrapper

    def render_profile(values=None, errors=None, status=200):
        account = service.get_profile(g.current_account["account_id"])
        values = values or {
            "full_name": account["full_name"],
            "contact_method": account["contact_method"],
        }
        return render_template(
            "accounts/profile.html",
            account=account,
            values=values,
            errors=errors or {},
            contact_methods=CONTACT_METHODS,
        ), status

    # ------------------------------------------------------------------ every request
    @blueprint.before_app_request
    def load_current_account():
        """Load the signed-in account once per request. A session whose account was closed or
        deleted is cleared, so every blueprint treats it as signed out."""
        g.current_account = None
        if request.endpoint == "static":
            return
        account_id = account_id_reader()
        if not _valid_account_id(account_id):
            return
        try:
            g.current_account = service.current_account(account_id)
        except (DatabaseNotConfigured, DatabaseError):
            return  # The page itself reports the database error.
        if g.current_account is None:
            session.clear()

    @blueprint.app_context_processor
    def inject_current_account():
        return {"current_account": g.get("current_account")}

    @blueprint.before_request
    def check_csrf():
        if request.method == "POST":
            validate_csrf_token()

    @blueprint.after_request
    def protect_private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(AccountError)
    def account_error(error):
        status, title = _ERRORS[error.code]
        return render_template("error.html", title=title, message=str(error)), status

    @blueprint.errorhandler(DeadlockDetected)
    @blueprint.errorhandler(SerializationFailure)
    def concurrent_change(error):
        message = "Another change to the same data happened at the same moment. Please try again."
        return render_template("error.html", title="Conflict", message=message), 409

    @blueprint.errorhandler(AccountValidationError)
    def invalid_form(error):
        if error.form_name == "register":
            return render_template(
                "accounts/register.html",
                values=error.values,
                errors=error.errors,
                contact_methods=CONTACT_METHODS,
                password_min_length=PASSWORD_MIN_LENGTH,
            ), 400
        if error.form_name == "login":
            return render_template("accounts/login.html", values=error.values, errors=error.errors), 400
        if error.form_name == "profile":
            return render_profile(error.values, error.errors, 400)
        return render_profile(errors=error.errors, status=400)  # close account

    # ------------------------------------------------------------------ FR-01
    @blueprint.get("/")
    def home():
        target = "accounts.profile" if g.current_account else "accounts.login"
        return redirect(url_for(target))

    @blueprint.get("/auth/register")
    def register():
        if g.current_account:
            return redirect(url_for("accounts.profile"))
        return render_template(
            "accounts/register.html",
            values={"contact_method": "at_pickup"},
            errors={},
            contact_methods=CONTACT_METHODS,
            password_min_length=PASSWORD_MIN_LENGTH,
        )

    @blueprint.post("/auth/register")
    def register_submit():
        account_id = service.register(request.form)
        sign_in(account_id)
        flash("Welcome! Your account has been created.")
        return redirect(url_for("accounts.profile"), code=303)

    @blueprint.get("/auth/login")
    def login():
        if g.current_account:
            return redirect(url_for("accounts.profile"))
        return render_template("accounts/login.html", values={}, errors={})

    @blueprint.post("/auth/login")
    def login_submit():
        account_id = service.authenticate(request.form)
        sign_in(account_id)
        flash("You are signed in.")
        return redirect(url_for("accounts.profile"), code=303)

    @blueprint.post("/auth/logout")
    def logout():
        session.clear()
        flash("You are signed out.")
        return redirect(url_for("accounts.login"), code=303)

    # ------------------------------------------------------------------ FR-02 (own account)
    @blueprint.get("/account")
    @login_required
    def profile():
        return render_profile()

    @blueprint.post("/account/edit")
    @login_required
    def edit_profile():
        service.update_profile(g.current_account["account_id"], request.form)
        flash("Your profile has been updated.")
        return redirect(url_for("accounts.profile"), code=303)

    @blueprint.post("/account/close")
    @login_required
    def close_account():
        service.close_account(g.current_account["account_id"], request.form)
        session.clear()
        flash("Your account has been closed. Your lending history is kept.")
        return redirect(url_for("accounts.login"), code=303)

    @blueprint.get("/account/history")
    @login_required
    def history():
        loans = service.get_loan_history(g.current_account["account_id"])
        return render_template("accounts/history.html", loans=loans)

    # ------------------------------------------------------------------ FR-02 (admin)
    @blueprint.get("/admin/accounts")
    @login_required
    def admin_accounts():
        status, accounts = service.list_accounts(
            g.current_account["account_id"], request.args.get("status", "all")
        )
        return render_template("accounts/admin_accounts.html", accounts=accounts, status=status)

    @blueprint.post(_ACCOUNT_PATH + "/status")
    @login_required
    def admin_set_status(account_id):
        action = request.form.get("action")
        if action not in ("activate", "deactivate"):
            abort(400, description="Unknown action.")
        name = service.set_account_status(
            g.current_account["account_id"], account_id, action == "activate"
        )
        flash(f"{name}'s account has been {action}d.")
        return redirect(url_for("accounts.admin_accounts", status=request.form.get("status")), code=303)

    @blueprint.post(_ACCOUNT_PATH + "/delete")
    @login_required
    def admin_delete(account_id):
        name = service.delete_account(g.current_account["account_id"], account_id)
        flash(f"{name}'s account has been deleted.")
        return redirect(url_for("accounts.admin_accounts", status=request.form.get("status")), code=303)

    return blueprint
