import re

from psycopg.errors import UniqueViolation
from werkzeug.security import check_password_hash, generate_password_hash


CONTACT_METHODS = {
    "at_pickup": "Meet at the item's pickup location",
    "campus_email": "Share my campus e-mail with the other participant",
}
ACCOUNT_STATUSES = ("active", "inactive", "all")

FULL_NAME_MAX_LENGTH = 120
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
_STUDENT_NO = re.compile(r"^[0-9]{1,16}$")
_ITU_EMAIL = re.compile(r"^[a-z0-9._%+-]+@itu\.edu\.tr$")
# Compared against when the e-mail is unknown, so a wrong e-mail takes as long as a wrong password.
_DUMMY_HASH = generate_password_hash("not-a-real-password")


class AccountError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class AccountValidationError(Exception):
    """Invalid form input. Carries the field errors and the values to show again."""

    def __init__(self, form_name, errors, values):
        super().__init__("Invalid form.")
        self.form_name = form_name
        self.errors = errors
        self.values = values


# ---------------------------------------------------------------------- form parsing
def _clean_name(form, errors):
    full_name = " ".join(form.get("full_name", "").split())
    if not full_name:
        errors["full_name"] = "Enter your full name."
    elif len(full_name) > FULL_NAME_MAX_LENGTH:
        errors["full_name"] = f"The name can be at most {FULL_NAME_MAX_LENGTH} characters."
    return full_name


def _clean_contact_method(form, errors):
    contact_method = form.get("contact_method", "")
    if contact_method not in CONTACT_METHODS:
        errors["contact_method"] = "Choose how the other participant can reach you."
    return contact_method


def parse_registration_form(form):
    errors = {}
    values = {
        "student_no": form.get("student_no", "").strip(),
        "email": form.get("email", "").strip().lower(),
        "full_name": _clean_name(form, errors),
        "contact_method": _clean_contact_method(form, errors),
    }
    password = form.get("password", "")
    if not _STUDENT_NO.match(values["student_no"]):
        errors["student_no"] = "Enter your student number (digits only, up to 16)."
    if not _ITU_EMAIL.match(values["email"]) or len(values["email"]) > 254:
        errors["email"] = "Use your campus e-mail address ending in @itu.edu.tr."
    if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
        errors["password"] = (
            f"The password must be {PASSWORD_MIN_LENGTH}–{PASSWORD_MAX_LENGTH} characters long."
        )
    elif password != form.get("password_confirm", ""):
        errors["password_confirm"] = "The passwords do not match."
    return values, password, errors


def parse_profile_form(form):
    errors = {}
    values = {
        "full_name": _clean_name(form, errors),
        "contact_method": _clean_contact_method(form, errors),
    }
    return values, errors


# ---------------------------------------------------------------------- service
class AccountService:
    def __init__(self, account_transaction):
        """account_transaction() yields (AccountRepository, NotificationRepository) that share
        one database transaction."""
        self.account_transaction = account_transaction

    # -------------------------------------------------------------- FR-01
    def register(self, form):
        values, password, errors = parse_registration_form(form)
        if errors:
            raise AccountValidationError("register", errors, values)
        try:
            with self.account_transaction() as (accounts, _notifications):
                taken = accounts.find_taken_identifiers(values["student_no"], values["email"])
                if taken:
                    raise AccountValidationError("register", _taken_errors(taken), values)
                return accounts.insert_account(
                    values["student_no"],
                    values["email"],
                    values["full_name"],
                    generate_password_hash(password),
                    values["contact_method"],
                )
        except UniqueViolation as error:
            # Two registrations with the same number or e-mail at the same moment.
            field = "email" if "email" in (error.diag.constraint_name or "") else "student_no"
            raise AccountValidationError("register", _taken_errors({field}), values) from None

    def authenticate(self, form):
        email = form.get("email", "").strip().lower()
        password = form.get("password", "")
        values = {"email": email}
        with self.account_transaction() as (accounts, _notifications):
            account = accounts.find_for_login(email) if email else None
        password_ok = check_password_hash(
            account["password_hash"] if account else _DUMMY_HASH, password
        )
        if account is None or not password_ok:
            raise AccountValidationError(
                "login", {"form": "The e-mail or password is incorrect."}, values
            )
        if not account["is_active"]:
            raise AccountValidationError(
                "login", {"form": "This account is closed. Contact an administrator."}, values
            )
        return account["account_id"]

    def current_account(self, account_id):
        """The signed-in account for the navigation bar, or None if it is closed or deleted."""
        with self.account_transaction() as (accounts, _notifications):
            return accounts.get_active_account(account_id)

    # -------------------------------------------------------------- FR-02 (own account)
    def get_profile(self, account_id):
        with self.account_transaction() as (accounts, _notifications):
            account = accounts.get_active_account(account_id)
        if account is None:
            raise AccountError("not_found", "Account not found.")
        return account

    def update_profile(self, account_id, form):
        values, errors = parse_profile_form(form)
        if errors:
            raise AccountValidationError("profile", errors, values)
        with self.account_transaction() as (accounts, _notifications):
            account = accounts.lock_account(account_id)
            if account is None or not account["is_active"]:
                raise AccountError("not_found", "Account not found.")
            accounts.update_profile(account_id, values["full_name"], values["contact_method"])

    def close_account(self, account_id, form):
        password = form.get("password", "")
        with self.account_transaction() as (accounts, notifications):
            password_hash = accounts.get_password_hash(account_id)
            if password_hash is None:
                raise AccountError("not_found", "Account not found.")
            if not check_password_hash(password_hash, password):
                raise AccountValidationError(
                    "close", {"close_password": "The password is incorrect."}, {}
                )
            self._deactivate(accounts, notifications, account_id)

    def get_loan_history(self, account_id):
        with self.account_transaction() as (accounts, _notifications):
            return accounts.get_loan_history(account_id)

    # -------------------------------------------------------------- FR-02 (admin)
    def list_accounts(self, admin_id, status):
        if status not in ACCOUNT_STATUSES:
            status = "all"
        with self.account_transaction() as (accounts, _notifications):
            self._require_admin(accounts, admin_id)
            return status, accounts.list_accounts(status)

    def set_account_status(self, admin_id, target_id, activate):
        with self.account_transaction() as (accounts, notifications):
            self._require_admin(accounts, admin_id)
            if target_id == admin_id:
                raise AccountError("conflict", "You cannot change the status of your own account.")
            target = accounts.lock_account(target_id)
            if target is None:
                raise AccountError("not_found", "Account not found.")
            if activate:
                accounts.set_active(target_id, True)
            elif target["is_active"]:
                self._deactivate(accounts, notifications, target_id)
            return target["full_name"]

    def delete_account(self, admin_id, target_id):
        with self.account_transaction() as (accounts, _notifications):
            self._require_admin(accounts, admin_id)
            if target_id == admin_id:
                raise AccountError("conflict", "You cannot delete your own account.")
            target = accounts.lock_account(target_id)
            if target is None:
                raise AccountError("not_found", "Account not found.")
            accounts.lock_owned_items(target_id)
            if accounts.has_history(target_id):
                raise AccountError(
                    "conflict",
                    "This account has request or loan history, so it can only be deactivated.",
                )
            accounts.delete_account(target_id)
            return target["full_name"]

    # -------------------------------------------------------------- shared rules
    @staticmethod
    def _deactivate(accounts, notifications, account_id):
        """Close an account without losing history (Milestone 2, Section 6 integrity rules)."""
        account = accounts.lock_account(account_id)
        if account is None or not account["is_active"]:
            raise AccountError("not_found", "Account not found.")
        # Same lock order as request acceptance: the account's items first, then requests.
        accounts.lock_owned_items(account_id)
        accounts.lock_pending_requests(account_id)
        accounts.withdraw_own_pending_requests(account_id)
        # Checked after the requests are withdrawn, so a request accepted at the same moment
        # is seen here as an open loan and the closing is refused.
        if accounts.has_open_loans(account_id):
            raise AccountError(
                "conflict",
                "This account still has loans that are awaiting pickup or not yet returned. "
                "Finish or cancel them first.",
            )
        for request in accounts.reject_incoming_pending_requests(account_id):
            notifications.create(request["borrower_id"], request["request_id"], "rejected")
        accounts.unlist_owned_items(account_id)
        accounts.set_active(account_id, False)

    @staticmethod
    def _require_admin(accounts, admin_id):
        admin = accounts.get_active_account(admin_id)
        if admin is None or admin["role"] != "admin":
            raise AccountError("forbidden", "Only administrators can manage accounts.")


def _taken_errors(fields):
    messages = {
        "student_no": "An account with this student number already exists.",
        "email": "An account with this e-mail address already exists.",
    }
    return {field: messages[field] for field in fields}
