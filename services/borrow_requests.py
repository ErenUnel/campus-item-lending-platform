from decimal import Decimal, InvalidOperation

from services.availability import check_times_not_past, parse_datetime_range, parse_positive_id
from services.loans import LoanError, open_accepted_loan


_NOT_SENT = object()


def parse_expected_price(value):
    """The total the borrower saw: a Decimal, None for "free", or _NOT_SENT without a value.

    A value that is not a price never matches, so the request is refused."""
    if value is None or value == "":
        return _NOT_SENT
    if value == "free":
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return Decimal("-1")


PAGE_SIZE = 25
MAX_PAGE = 10_000
DIRECTIONS = ("incoming", "outgoing")


class RequestError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class RequestValidationError(Exception):
    """A request that cannot be submitted. The search page is shown again with the message."""

    def __init__(self, message, values):
        super().__init__(message)
        self.values = values


class BorrowRequestService:
    def __init__(self, request_transaction):
        """request_transaction() yields (BorrowRequestRepository, LoanRepository,
        NotificationRepository) that share one database transaction."""
        self.request_transaction = request_transaction

    # -------------------------------------------------------------- FR-06 (create)
    def submit(self, borrower_id, form):
        errors = {}
        start_at, end_at, values = parse_datetime_range(form, errors)
        values["item_id"] = form.get("item_id", "").strip()
        item_id = parse_positive_id(values["item_id"])
        if item_id is None:
            raise RequestError("not_found", "Item not found.")
        if errors:
            raise RequestValidationError(next(iter(errors.values())), values)

        with self.request_transaction() as (requests, _loans, _notifications):
            # Lock order as in account closing: the account first, then the item. Holding
            # both until the commit keeps the checks below true when the request is inserted.
            borrower = requests.lock_borrower(borrower_id)
            if borrower is None or not borrower["is_active"]:
                raise RequestError("forbidden", "Your account is not active.")
            item = requests.get_requestable_item(item_id)
            if item is None:
                raise RequestError("not_found", "Item not found.")
            if item["owner_id"] == borrower_id:
                raise RequestValidationError("You cannot request your own item.", values)
            if not (item["is_listed"] and item["owner_active"] and item["category_active"]):
                raise RequestValidationError(
                    f"“{item['title']}” is not accepting requests at the moment.", values
                )
            check_times_not_past(start_at, end_at, item["now"], errors)
            if errors:
                raise RequestValidationError(next(iter(errors.values())), values)
            if not requests.window_covers(item_id, start_at, end_at):
                raise RequestValidationError(
                    f"“{item['title']}” is not offered for all of this time period.", values
                )
            # The search page may be older than a loan accepted since then. Such a request
            # could never be accepted, so it is refused now.
            booking = requests.find_booking_conflict(item_id, start_at, end_at)
            if booking["has_overdue_loan"]:
                raise RequestValidationError(
                    f"“{item['title']}” has not been returned by its last borrower yet, so it "
                    "cannot be requested at the moment.",
                    values,
                )
            if booking["overlaps_booking"]:
                raise RequestValidationError(
                    f"“{item['title']}” is already booked during part of this time period. "
                    "Choose another time range.",
                    values,
                )
            if requests.has_overlapping_pending_request(item_id, borrower_id, start_at, end_at):
                raise RequestValidationError(
                    f"You already have a pending request for “{item['title']}” during an "
                    "overlapping time period.",
                    values,
                )
            inserted = requests.insert_request(item_id, borrower_id, start_at, end_at)
            # The database trigger sets the total from the listing's current prices. If the
            # owner changed them after the borrower saw the price, nothing is saved.
            expected = parse_expected_price(form.get("expected_price"))
            if expected is not _NOT_SENT and expected != inserted["total_price"]:
                now = "free" if inserted["total_price"] is None else f"₺{inserted['total_price']:,.2f}"
                raise RequestValidationError(
                    f"The price of “{item['title']}” has changed: this time period is now {now}. "
                    "Check the new price and send the request again.",
                    values,
                )
            return item["title"]

    # -------------------------------------------------------------- FR-06 (read)
    def list_page(self, account_id, direction, page):
        if direction not in DIRECTIONS:
            direction = "incoming"
        page = min(max(page, 1), MAX_PAGE)
        with self.request_transaction() as (requests, _loans, _notifications):
            list_rows = requests.list_incoming if direction == "incoming" else requests.list_outgoing
            # Fetch one extra row to know whether a next page exists.
            rows = list_rows(account_id, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)
        return {
            "direction": direction,
            "items": rows[:PAGE_SIZE],
            "page": page,
            "has_next": len(rows) > PAGE_SIZE,
        }

    # -------------------------------------------------------------- FR-06 (update: borrower)
    def withdraw(self, request_id, borrower_id):
        with self.request_transaction() as (requests, _loans, _notifications):
            request = requests.lock_request(request_id)
            if request is None or request["borrower_id"] != borrower_id:
                raise RequestError("not_found", "Request not found.")
            if not request["borrower_active"]:
                raise RequestError("forbidden", "Your account is not active.")
            if request["status"] != "pending":
                raise RequestError(
                    "conflict", f"Only pending requests can be withdrawn; this one is {request['status']}."
                )
            requests.withdraw(request_id, borrower_id)

    # -------------------------------------------------------------- FR-06/FR-07 (update: owner)
    def accept(self, request_id, owner_id):
        """Accept the request and open its loan in one transaction (Milestone 2, NFR-03).

        Returns the new loan ID and how many competing requests were rejected."""
        with self.request_transaction() as (requests, loans, notifications):
            request = self._lock_for_owner(requests, loans, request_id, owner_id)
            if request["end_at"] <= request["now"]:
                raise RequestError("conflict", "The requested time period has passed.")
            if not request["is_listed"]:
                raise RequestError("conflict", "The item is unlisted. List it again first.")
            if not request["borrower_active"]:
                raise RequestError("conflict", "The borrower's account is closed.")
            if not request["is_covered"]:
                raise RequestError(
                    "conflict", "No availability window covers the requested time period any more."
                )

            category = requests.lock_category_for_item(request["item_id"])
            if category is None or not category["is_active"]:
                raise RequestError("conflict", "The item's category is no longer active.")

            decided_at = loans.transition_time()["occurred_at"]
            requests.set_decision(request_id, "accepted", decided_at)
            try:
                # Checks overlapping open loans and overdue loans of the item, and inserts the
                # loan and its first event. A LoanError rolls back the whole decision.
                loan = open_accepted_loan(loans, request_id, owner_id, decided_at)
            except LoanError as error:
                raise RequestError(error.code, str(error)) from None
            notifications.create(request["borrower_id"], request_id, "accepted", decided_at)

            rejected = requests.reject_competing_requests(
                request["item_id"], request_id, request["start_at"], request["end_at"], decided_at
            )
            for competing in rejected:
                notifications.create(
                    competing["borrower_id"], competing["request_id"], "rejected", decided_at
                )
            return loan["loan_id"], len(rejected)

    def reject(self, request_id, owner_id):
        with self.request_transaction() as (requests, loans, notifications):
            request = self._lock_for_owner(requests, loans, request_id, owner_id)
            decided_at = loans.transition_time()["occurred_at"]
            requests.set_decision(request_id, "rejected", decided_at)
            notifications.create(request["borrower_id"], request_id, "rejected", decided_at)

    # -------------------------------------------------------------- shared rules
    @staticmethod
    def _lock_for_owner(requests, loans, request_id, owner_id):
        # Same lock order as loan transitions and account closing: the item first.
        if loans.lock_item_for_request(request_id, owner_id) is None:
            raise RequestError("not_found", "Request not found.")
        request = requests.lock_request(request_id)
        if request is None or request["owner_id"] != owner_id:
            raise RequestError("not_found", "Request not found.")
        if not request["owner_active"]:
            raise RequestError("forbidden", "Your account is not active.")
        if request["status"] != "pending":
            raise RequestError("conflict", f"This request has already been {request['status']}.")
        return request
