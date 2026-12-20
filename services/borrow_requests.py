from decimal import Decimal, InvalidOperation

from services.availability import check_times_not_past, parse_datetime_range, parse_positive_id
from services.loans import LoanError, open_accepted_loan
from services.notifications import notify_request_decisions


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
# Bulk rental (docs/bulk_rental.md): a group has 2 to 10 listings; the database checks it too.
MIN_GROUP_SIZE = 2
MAX_GROUP_SIZE = 10
GROUP_MEMBER_MESSAGE = "This request belongs to a group; decide the group."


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
            self._lock_active_borrower(requests, borrower_id)
            item = requests.get_requestable_item(item_id)
            if item is None:
                raise RequestError("not_found", "Item not found.")
            if item["owner_id"] == borrower_id:
                raise RequestValidationError("You cannot request your own item.", values)
            self._check_requestable(requests, item, borrower_id, start_at, end_at, values)
            self._insert_checked_request(
                requests, item, borrower_id, start_at, end_at, form.get("expected_price"), values
            )
            return item["title"]

    def submit_group(self, borrower_id, form):
        """Send 2-10 listings of one owner for one time period as one request group
        (bulk rental). Every listing passes the checks of submit, or nothing is saved.

        Returns the listing titles in item_id order."""
        errors = {}
        start_at, end_at, values = parse_datetime_range(form, errors)
        raw_ids = [value.strip() for value in form.getlist("item_id")]
        item_ids = [parse_positive_id(value) for value in raw_ids]
        if any(item_id is None for item_id in item_ids):
            raise RequestError("not_found", "Item not found.")
        if len(item_ids) < MIN_GROUP_SIZE:
            raise RequestValidationError(
                "Select at least two full-match listings to request them together.", values
            )
        if len(item_ids) > MAX_GROUP_SIZE:
            raise RequestValidationError(
                f"You can request at most {MAX_GROUP_SIZE} listings together.", values
            )
        if len(set(item_ids)) != len(item_ids):
            raise RequestValidationError("The same listing was selected more than once.", values)
        if errors:
            raise RequestValidationError(next(iter(errors.values())), values)

        with self.request_transaction() as (requests, _loans, _notifications):
            self._lock_active_borrower(requests, borrower_id)
            # Several items are always locked in item_id order, like every other path.
            items = []
            for item_id in sorted(item_ids):
                item = requests.get_requestable_item(item_id)
                if item is None:
                    raise RequestError("not_found", "Item not found.")
                items.append(item)
            if len({item["owner_id"] for item in items}) != 1:
                raise RequestValidationError(
                    "Listings requested together must belong to the same owner.", values
                )
            if items[0]["owner_id"] == borrower_id:
                raise RequestValidationError("You cannot request your own item.", values)
            for item in items:
                self._check_requestable(requests, item, borrower_id, start_at, end_at, values)
            request_ids = []
            for item in items:
                inserted = self._insert_checked_request(
                    requests, item, borrower_id, start_at, end_at,
                    form.get(f"expected_price_{item['item_id']}"), values,
                )
                request_ids.append(inserted["request_id"])
            requests.insert_group(request_ids)
            return [item["title"] for item in items]

    @staticmethod
    def _lock_active_borrower(requests, borrower_id):
        borrower = requests.lock_borrower(borrower_id)
        if borrower is None or not borrower["is_active"]:
            raise RequestError("forbidden", "Your account is not active.")

    @staticmethod
    def _check_requestable(requests, item, borrower_id, start_at, end_at, values):
        """The checks of one listing for a new request; the item is locked by the caller."""
        errors = {}
        if not (item["is_listed"] and item["owner_active"] and item["category_active"]):
            raise RequestValidationError(
                f"“{item['title']}” is not accepting requests at the moment.", values
            )
        check_times_not_past(start_at, end_at, item["now"], errors)
        if errors:
            raise RequestValidationError(next(iter(errors.values())), values)
        item_id = item["item_id"]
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

    @staticmethod
    def _insert_checked_request(requests, item, borrower_id, start_at, end_at, shown_price, values):
        inserted = requests.insert_request(item["item_id"], borrower_id, start_at, end_at)
        # The database trigger sets the total from the listing's current prices. If the
        # owner changed them after the borrower saw the price, nothing is saved.
        expected = parse_expected_price(shown_price)
        if expected is not _NOT_SENT and expected != inserted["total_price"]:
            now = "free" if inserted["total_price"] is None else f"₺{inserted['total_price']:,.2f}"
            raise RequestValidationError(
                f"The price of “{item['title']}” has changed: this time period is now {now}. "
                "Check the new price and send the request again.",
                values,
            )
        return inserted

    # -------------------------------------------------------------- FR-06 (read)
    def list_page(self, account_id, direction, page):
        if direction not in DIRECTIONS:
            direction = "incoming"
        page = min(max(page, 1), MAX_PAGE)
        with self.request_transaction() as (requests, _loans, _notifications):
            list_rows = requests.list_incoming if direction == "incoming" else requests.list_outgoing
            # Fetch one extra row to know whether a next page exists.
            rows = list_rows(account_id, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE)
        seen_groups = set()
        for row in rows:
            # The group's buttons are shown once, on its first row of the page.
            row["is_group_start"] = row["group_id"] is not None and row["group_id"] not in seen_groups
            seen_groups.add(row["group_id"])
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
            if request["group_id"] is not None:
                raise RequestError("conflict", GROUP_MEMBER_MESSAGE)
            if request["status"] != "pending":
                raise RequestError(
                    "conflict", f"Only pending requests can be withdrawn; this one is {request['status']}."
                )
            requests.withdraw(request_id, borrower_id)

    def withdraw_group(self, group_id, borrower_id):
        """The borrower withdraws all requests of a group together. Returns the group size."""
        with self.request_transaction() as (requests, _loans, _notifications):
            members = requests.lock_group_members(group_id)
            if not members or members[0]["borrower_id"] != borrower_id:
                raise RequestError("not_found", "Request group not found.")
            if not members[0]["borrower_active"]:
                raise RequestError("forbidden", "Your account is not active.")
            # Rule 3: the members share their status.
            if members[0]["status"] != "pending":
                raise RequestError(
                    "conflict",
                    f"Only pending requests can be withdrawn; this group is {members[0]['status']}.",
                )
            requests.withdraw_group(group_id, borrower_id)
            return len(members)

    # -------------------------------------------------------------- FR-06/FR-07 (update: owner)
    def accept(self, request_id, owner_id):
        """Accept the request and open its loan in one transaction (Milestone 2, NFR-03).

        Returns the new loan ID and how many competing requests were rejected."""
        with self.request_transaction() as (requests, loans, notifications):
            # Same lock order as loan transitions and account closing: the item first.
            if loans.lock_item_for_request(request_id, owner_id) is None:
                raise RequestError("not_found", "Request not found.")
            locked = requests.lock_request_set([request_id], True)
            rows = self._decision_rows(requests, [request_id], owner_id, "Request not found.")
            if rows[0]["group_id"] is not None:
                raise RequestError("conflict", GROUP_MEMBER_MESSAGE)
            loan_ids, rejected = self._accept_rows(
                requests, loans, notifications, rows, locked, owner_id
            )
            return loan_ids[0], rejected

    def accept_group(self, group_id, owner_id):
        """Accept every request of a group and open one loan per listing, all or nothing.

        Returns the new loan IDs and how many competing requests were rejected."""
        with self.request_transaction() as (requests, loans, notifications):
            member_ids = self._lock_group_for_owner(requests, group_id, owner_id)
            locked = requests.lock_request_set(member_ids, True)
            rows = self._decision_rows(requests, member_ids, owner_id, "Request group not found.")
            return self._accept_rows(requests, loans, notifications, rows, locked, owner_id)

    def reject(self, request_id, owner_id):
        with self.request_transaction() as (requests, loans, notifications):
            if loans.lock_item_for_request(request_id, owner_id) is None:
                raise RequestError("not_found", "Request not found.")
            rows = self._decision_rows(requests, [request_id], owner_id, "Request not found.")
            if rows[0]["group_id"] is not None:
                raise RequestError("conflict", GROUP_MEMBER_MESSAGE)
            self._reject_rows(requests, loans, notifications, rows)

    def reject_group(self, group_id, owner_id):
        """Reject every request of a group with one decision time and one notification."""
        with self.request_transaction() as (requests, loans, notifications):
            member_ids = self._lock_group_for_owner(requests, group_id, owner_id)
            requests.lock_request_set(member_ids, False)
            rows = self._decision_rows(requests, member_ids, owner_id, "Request group not found.")
            self._reject_rows(requests, loans, notifications, rows)
            return len(rows)

    # -------------------------------------------------------------- shared rules
    @staticmethod
    def _lock_group_for_owner(requests, group_id, owner_id):
        # The listings first (item_id order), then the requests: the usual lock order.
        if not requests.lock_group_items(group_id, owner_id):
            raise RequestError("not_found", "Request group not found.")
        return requests.group_member_ids(group_id)

    @staticmethod
    def _decision_rows(requests, request_ids, owner_id, not_found_message):
        """Re-read the locked requests and check what every decision needs."""
        rows = requests.lock_requests(request_ids)
        if len(rows) != len(request_ids) or any(row["owner_id"] != owner_id for row in rows):
            raise RequestError("not_found", not_found_message)
        if not rows[0]["owner_active"]:
            raise RequestError("forbidden", "Your account is not active.")
        for row in rows:
            # A group's members share their status (rule 3), so this names the whole group.
            if row["status"] != "pending":
                subject = "This request" if len(rows) == 1 else "This group"
                raise RequestError("conflict", f"{subject} has already been {row['status']}.")
        return rows

    @staticmethod
    def _accept_rows(requests, loans, notifications, rows, locked, owner_id):
        """Accept the locked pending requests (one request or one whole group)."""
        many = len(rows) > 1

        def refuse(row, message):
            raise RequestError("conflict", f"“{row['item_title']}”: {message}" if many else message)

        # A group shares its time period and borrower, so these hold for all members or none.
        if rows[0]["end_at"] <= rows[0]["now"]:
            raise RequestError("conflict", "The requested time period has passed.")
        if not rows[0]["borrower_active"]:
            raise RequestError("conflict", "The borrower's account is closed.")
        for row in rows:
            if not row["is_listed"]:
                refuse(row, "The item is unlisted. List it again first.")
            if not row["is_covered"]:
                refuse(row, "No availability window covers the requested time period any more.")
        for row in rows:
            category = requests.lock_category_for_item(row["item_id"])
            if category is None or not category["is_active"]:
                refuse(row, "The item's category is no longer active.")

        decided_ids = [row["request_id"] for row in rows]
        decided_at = loans.transition_time()["occurred_at"]
        requests.set_decisions(decided_ids, "accepted", decided_at)
        loan_ids = []
        for row in rows:  # item_id order
            try:
                # Checks overlapping open loans and overdue loans of the item, and inserts the
                # loan and its first event. A LoanError rolls back the whole decision.
                loan = open_accepted_loan(loans, row["request_id"], owner_id, decided_at)
            except LoanError as error:
                raise RequestError(
                    error.code, f"“{row['item_title']}”: {error}" if many else str(error)
                ) from None
            loan_ids.append(loan["loan_id"])
        notify_request_decisions(notifications, rows, "accepted", decided_at)

        # Competing requests are already locked by the lock set. One that was withdrawn in
        # the meantime is skipped; a group is skipped or rejected as a whole (rule 3).
        competing = [
            row["request_id"]
            for row in locked
            if row["request_id"] not in decided_ids and row["status"] == "pending"
        ]
        rejected = requests.reject_requests(competing, decided_at) if competing else []
        notify_request_decisions(notifications, rejected, "rejected", decided_at)
        return loan_ids, len(rejected)

    @staticmethod
    def _reject_rows(requests, loans, notifications, rows):
        decided_at = loans.transition_time()["occurred_at"]
        requests.set_decisions([row["request_id"] for row in rows], "rejected", decided_at)
        notify_request_decisions(notifications, rows, "rejected", decided_at)
