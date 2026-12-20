import re
import secrets

from psycopg.errors import UniqueViolation
from werkzeug.security import check_password_hash, generate_password_hash

from services.mailer import MailDeliveryError
from services.notifications import notify_request_decisions


CONTACT_METHODS = {
    "at_pickup": "Meet at the item's pickup location",
    "campus_email": "Share my campus e-mail with the other participant",
    "phone": "Share my phone number with the other participant",
}
ACCOUNT_STATUSES = ("active", "inactive", "all")

FULL_NAME_MAX_LENGTH = 120
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
_STUDENT_NO = re.compile(r"^[0-9]{1,16}$")
_ITU_EMAIL = re.compile(r"^[a-z0-9._%+-]+@itu\.edu\.tr$")
# E.164: + country code + number, at most 15 digits. Also a CHECK constraint of
# public.contact_preference and public.pending_registration.
_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")
_PHONE_SEPARATORS = re.compile(r"[\s().-]")
PHONE_INPUT_MAX_LENGTH = 32
# Compared against when the e-mail is unknown, so a wrong e-mail takes as long as a wrong password.
_DUMMY_HASH = generate_password_hash("not-a-real-password")

# E-mail verification (TA feedback on FR-01). The two limits are also CHECK constraints of
# public.pending_registration.
CODE_LENGTH = 6
CODE_VALID_MINUTES = 15
MAX_FAILED_ATTEMPTS = 5  # wrong codes before a new code is needed
MAX_CODES_PER_DAY = 5  # codes sent to one address in 24 hours
RESEND_COOLDOWN_SECONDS = 60
_CODE = re.compile(rf"^[0-9]{{{CODE_LENGTH}}}$")


class AccountError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class RegistrationNotFound(Exception):
    """The waiting registration in the session no longer exists (confirmed, replaced or
    cleaned up after it expired)."""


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


def normalize_phone_number(raw):
    """Return the number in E.164 form (+905321234567), or None if it is not a phone number.

    Accepts spaces, dashes, dots and brackets, an international prefix (+ or 00) and the Turkish
    national forms 0532 123 45 67 and 532 123 45 67."""
    number = _PHONE_SEPARATORS.sub("", raw)
    if number.startswith("00"):
        number = "+" + number[2:]
    elif number.startswith("0") and len(number) == 11:
        number = "+90" + number[1:]
    elif number.startswith("5") and len(number) == 10:
        number = "+90" + number
    return number if _E164.match(number) else None


def _clean_contact(form, errors, values):
    """Set contact_method and phone_number in values. The number is kept only when the method is
    "phone", so choosing another method removes a stored number."""
    contact_method = form.get("contact_method", "")
    values["contact_method"] = contact_method
    values["phone_number"] = None
    if contact_method not in CONTACT_METHODS:
        errors["contact_method"] = "Choose how the other participant can reach you."
        return
    if contact_method != "phone":
        return
    raw = form.get("phone_number", "").strip()
    number = normalize_phone_number(raw) if len(raw) <= PHONE_INPUT_MAX_LENGTH else None
    # A valid number is shown back in its stored form, an invalid one as typed.
    values["phone_number"] = number or raw
    if not raw:
        errors["phone_number"] = "Enter the phone number to share, or choose another contact method."
    elif number is None:
        errors["phone_number"] = (
            "Enter a valid phone number, for example 0532 123 45 67 or +90 532 123 45 67."
        )


def parse_registration_form(form):
    errors = {}
    values = {
        "student_no": form.get("student_no", "").strip(),
        "email": form.get("email", "").strip().lower(),
        "full_name": _clean_name(form, errors),
    }
    _clean_contact(form, errors, values)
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
    values = {"full_name": _clean_name(form, errors)}
    _clean_contact(form, errors, values)
    return values, errors


# ---------------------------------------------------------------------- service
class AccountService:
    def __init__(self, account_transaction, send_code):
        """account_transaction() yields (AccountRepository, NotificationRepository) that share
        one database transaction. send_code(email, code, full_name, student_no, valid_minutes)
        delivers a verification code (services/mailer.py)."""
        self.account_transaction = account_transaction
        self.send_code = send_code

    # -------------------------------------------------------------- FR-01 registration
    def start_registration(self, form):
        """Validate the form, store it as a waiting registration and e-mail a code. Returns the
        pending_id the session keeps until the code is confirmed. No account is created yet."""
        values, password, errors = parse_registration_form(form)
        if errors:
            raise AccountValidationError("register", errors, values)
        password_hash = generate_password_hash(password)
        code = _new_code()
        code_hash = generate_password_hash(code)
        try:
            with self.account_transaction() as (accounts, _notifications):
                taken = accounts.find_taken_identifiers(values["student_no"], values["email"])
                if taken:
                    raise AccountValidationError("register", _taken_errors(taken), values)
                accounts.delete_stale_pending_registrations()
                codes_sent, window_started_at = 1, None
                previous = accounts.lock_pending_by_email(values["email"], RESEND_COOLDOWN_SECONDS)
                if previous is not None:
                    if previous["in_cooldown"]:
                        raise AccountValidationError("register", _cooldown_error(), values)
                    if previous["window_open"]:
                        if previous["codes_sent"] >= MAX_CODES_PER_DAY:
                            raise AccountValidationError("register", _daily_limit_error(), values)
                        codes_sent = previous["codes_sent"] + 1
                        window_started_at = previous["window_started_at"]
                    # Registering again replaces the earlier registration with a NEW pending_id,
                    # so a browser still holding the old id cannot confirm these new details.
                    accounts.delete_pending_registration(previous["pending_id"])
                pending_id = accounts.insert_pending_registration(
                    values, password_hash, code_hash, CODE_VALID_MINUTES,
                    codes_sent, window_started_at,
                )
                # Sent last, inside the transaction: if sending fails, nothing is stored and
                # the attempt does not count towards the daily limit.
                self.send_code(
                    values["email"], code, values["full_name"], values["student_no"],
                    CODE_VALID_MINUTES,
                )
                return pending_id
        except UniqueViolation:
            # Another registration for the same address committed first; it has just sent a code.
            raise AccountValidationError("register", _cooldown_error(), values) from None
        except MailDeliveryError:
            raise AccountValidationError("register", _mail_error(), values) from None

    def get_pending_email(self, pending_id):
        with self.account_transaction() as (accounts, _notifications):
            email = accounts.get_pending_email(pending_id)
        if email is None:
            raise RegistrationNotFound()
        return email

    def confirm_registration(self, pending_id, form):
        """Check the code. A correct code creates the account (new account_id) and returns it."""
        code = "".join(form.get("code", "").split())
        try:
            with self.account_transaction() as (accounts, _notifications):
                # FOR UPDATE: two submissions for the same registration run one after the
                # other, so the wrong-attempt limit cannot be bypassed by parallel requests.
                pending = accounts.lock_pending_by_id(pending_id, RESEND_COOLDOWN_SECONDS)
                outcome, result = self._check_code(accounts, pending, code)
        except UniqueViolation as error:
            # An account with the same value became active between the check and the insert.
            field = "email" if "email" in (error.diag.constraint_name or "") else "student_no"
            message = _taken_errors({field})[field] + " Register again with different details."
            raise AccountValidationError(
                "verify", {"form": message}, {"email": pending["email"]}
            ) from None
        # Raised only after the transaction has committed, so a wrong attempt is counted and a
        # registration that can no longer succeed is removed.
        if outcome == "gone":
            raise RegistrationNotFound()
        if outcome != "created":
            raise AccountValidationError("verify", {outcome: result}, {"email": pending["email"]})
        return result

    @staticmethod
    def _check_code(accounts, pending, code):
        """Return (outcome, account_id or error message). Runs inside the locking transaction."""
        if pending is None:
            return "gone", None
        if pending["is_expired"]:
            return "form", "This code has expired. Send a new code."
        if pending["failed_attempts"] >= MAX_FAILED_ATTEMPTS:
            return "form", "Too many wrong codes. Send a new code."
        if not _CODE.match(code):
            return "code", f"Enter the {CODE_LENGTH}-digit code from the e-mail."
        if not check_password_hash(pending["code_hash"], code):
            accounts.record_failed_attempt(pending["pending_id"])
            left = MAX_FAILED_ATTEMPTS - pending["failed_attempts"] - 1
            if left == 0:
                return "form", "Too many wrong codes. Send a new code."
            return "code", f"The code is incorrect. {left} attempt(s) left."
        taken = accounts.find_taken_identifiers(pending["student_no"], pending["email"])
        if taken:
            # Possible only if an administrator reactivated a closed account with the same value
            # meanwhile. The registration can never succeed, so it is removed.
            accounts.delete_pending_registration(pending["pending_id"])
            field = sorted(taken)[0]
            return "form", _taken_errors(taken)[field] + " Register again with different details."
        account_id = accounts.insert_account(
            pending["student_no"],
            pending["email"],
            pending["full_name"],
            pending["password_hash"],
            pending["contact_method"],
            pending["phone_number"],
        )
        accounts.delete_pending_registration(pending["pending_id"])
        return "created", account_id

    def resend_code(self, pending_id):
        code = _new_code()
        code_hash = generate_password_hash(code)
        email = None
        try:
            with self.account_transaction() as (accounts, _notifications):
                pending = accounts.lock_pending_by_id(pending_id, RESEND_COOLDOWN_SECONDS)
                if pending is None:
                    raise RegistrationNotFound()
                email = pending["email"]
                if pending["in_cooldown"]:
                    raise AccountValidationError("verify", _cooldown_error(), {"email": email})
                if pending["window_open"] and pending["codes_sent"] >= MAX_CODES_PER_DAY:
                    raise AccountValidationError("verify", _daily_limit_error(), {"email": email})
                accounts.replace_pending_code(pending_id, code_hash, CODE_VALID_MINUTES)
                self.send_code(
                    email, code, pending["full_name"], pending["student_no"], CODE_VALID_MINUTES
                )
        except MailDeliveryError:
            raise AccountValidationError("verify", _mail_error(), {"email": email}) from None

    # -------------------------------------------------------------- FR-01 sign-in
    def authenticate(self, form):
        """Return ("account", account_id) to sign in, or ("pending", pending_id) when the
        password belongs to a registration whose e-mail is not confirmed yet."""
        email = form.get("email", "").strip().lower()
        password = form.get("password", "")
        values = {"email": email}
        pending = None
        with self.account_transaction() as (accounts, _notifications):
            account = accounts.find_for_login(email) if email else None
            if email and (account is None or not account["is_active"]):
                pending = accounts.find_pending_for_login(email)
        if account is not None and account["is_active"]:
            if check_password_hash(account["password_hash"], password):
                return "account", account["account_id"]
        else:
            if pending is not None and check_password_hash(pending["password_hash"], password):
                return "pending", pending["pending_id"]
            # A closed account is reported only to someone who knows its password.
            closed_ok = check_password_hash(
                account["password_hash"] if account else _DUMMY_HASH, password
            )
            if account is not None and closed_ok:
                raise AccountValidationError(
                    "login",
                    {
                        "form": "This account is closed. Contact an administrator, or register "
                        "again to open a new account."
                    },
                    values,
                )
        raise AccountValidationError("login", {"form": "The e-mail or password is incorrect."}, values)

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
            accounts.update_profile(
                account_id, values["full_name"], values["contact_method"], values["phone_number"]
            )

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
                if not target["is_active"]:
                    self._reactivate(accounts, target_id)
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
        # A request group has one owner, so it is rejected as a whole: one notification each.
        notify_request_decisions(
            notifications, accounts.reject_incoming_pending_requests(account_id), "rejected"
        )
        accounts.unlist_owned_items(account_id)
        # The phone number is no longer needed once the account is closed (personal data).
        accounts.forget_phone_number(account_id)
        accounts.set_active(account_id, False)

    @staticmethod
    def _reactivate(accounts, account_id):
        """A closed account can come back only if its owner has not registered again."""
        if accounts.active_duplicate_exists(account_id):
            raise AccountError("conflict", _DUPLICATE_MESSAGE)
        try:
            accounts.set_active(account_id, True)
        except UniqueViolation:
            # A registration with the same value was confirmed at this moment.
            raise AccountError("conflict", _DUPLICATE_MESSAGE) from None

    @staticmethod
    def _require_admin(accounts, admin_id):
        admin = accounts.get_active_account(admin_id)
        if admin is None or admin["role"] != "admin":
            raise AccountError("forbidden", "Only administrators can manage accounts.")


_DUPLICATE_MESSAGE = (
    "Another active account uses this e-mail address or student number "
    "(its owner registered again), so this account cannot be reactivated."
)


def _new_code():
    return f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"


def _cooldown_error():
    return {
        "form": "A code was sent to this address less than a minute ago. Check your inbox "
        "(and spam folder), or wait a minute and try again."
    }


def _daily_limit_error():
    return {
        "form": f"{MAX_CODES_PER_DAY} codes have already been sent to this address in the last "
        "24 hours. Try again tomorrow."
    }


def _mail_error():
    return {"form": "The verification e-mail could not be sent. Try again later."}


def _taken_errors(fields):
    messages = {
        "student_no": "An account with this student number already exists.",
        "email": "An account with this e-mail address already exists.",
    }
    return {field: messages[field] for field in fields}
