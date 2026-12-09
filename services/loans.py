from dataclasses import dataclass


class LoanError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LoanTransition:
    allowed_statuses: tuple[str, ...]
    actor_role: str | None
    next_status: str
    notification_kind: str

    def allows_role(self, actor_role):
        return self.actor_role is None or self.actor_role == actor_role


_TRANSITIONS = {
    "pickup": LoanTransition(("awaiting_pickup",), "owner", "active", "pickup"),
    "cancel": LoanTransition(("awaiting_pickup",), None, "cancelled", "cancelled"),
    "report-return": LoanTransition(("active",), "borrower", "return_reported", "return_reported"),
    "confirm-return": LoanTransition(("active", "return_reported"), "owner", "completed", "returned"),
}


def available_loan_actions(loan, actor_id):
    if actor_id not in (loan["owner_id"], loan["borrower_id"]):
        return []
    actor_role = "owner" if actor_id == loan["owner_id"] else "borrower"
    return [
        action
        for action, transition in _TRANSITIONS.items()
        if transition.allows_role(actor_role)
        and loan["status"] in transition.allowed_statuses
        and (action != "pickup" or loan["pickup_in_window"])
    ]


def open_accepted_loan(loans, request_id, owner_id, occurred_at):
    """Create the loan inside the caller's acceptance transaction and item lock."""
    item = loans.lock_item_for_request(request_id, owner_id)
    if item is None:
        raise LoanError("not_found", "Request not found.")

    loan = loans.insert_accepted_loan(request_id, item["item_id"])
    if loan is None:
        raise LoanError(
            "conflict", "The request cannot be opened as a loan or the item is already booked."
        )

    loans.append_event(loan["loan_id"], owner_id, loan["status"], occurred_at)
    return loan


class LoanService:
    def __init__(self, loan_transaction):
        self.loan_transaction = loan_transaction

    def get_timeline(self, loan_id, actor_id):
        with self.loan_transaction() as (loans, _notify):
            timeline = loans.get_timeline(loan_id, actor_id)
            if timeline is None:
                raise LoanError("not_found", "Loan not found.")
            return timeline

    def list_overdue(self, actor_id):
        with self.loan_transaction() as (loans, _notify):
            return loans.list_overdue(actor_id)

    def transition(self, loan_id, actor_id, action):
        transition = _TRANSITIONS[action]
        with self.loan_transaction() as (loans, notify):
            loan = loans.lock_for_transition(loan_id, actor_id)
            if loan is None:
                raise LoanError("not_found", "Loan not found.")

            is_owner = actor_id == loan["owner_id"]
            actor_role = "owner" if is_owner else "borrower"
            if not transition.allows_role(actor_role):
                raise LoanError("forbidden", "You cannot perform this action.")
            if loan["status"] not in transition.allowed_statuses:
                raise LoanError("conflict", "The loan cannot change from its current status.")

            clock = loans.transition_time()
            occurred_at = clock["occurred_at"]
            if action == "pickup":
                self._validate_pickup(loans, loan_id, loan, occurred_at)

            updated = loans.update_status(loan_id, transition.next_status, occurred_at)
            loans.append_event(loan_id, actor_id, transition.next_status, occurred_at)

            recipient_id = loan["borrower_id"] if is_owner else loan["owner_id"]
            notify(recipient_id, loan["request_id"], transition.notification_kind, occurred_at)
            return updated

    def _validate_pickup(self, loans, loan_id, loan, occurred_at):
        if not loan["start_at"] <= occurred_at < loan["end_at"]:
            raise LoanError("conflict", "Pickup is outside the booked time window.")
        if loans.has_other_checked_out_loan(loan["item_id"], loan_id):
            raise LoanError("conflict", "The item is still checked out on another loan.")
