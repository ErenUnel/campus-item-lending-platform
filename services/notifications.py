PAGE_SIZE = 20
MAX_PAGE = 10_000


def notify_request_decisions(notifications, rows, kind, created_at=None):
    """Notify the borrowers of decided requests: one notification per request group and one per
    single request (docs/bulk_rental.md, Section 7).

    rows have request_id, borrower_id and group_id (None for a single request). A group's
    notification is attached to its lowest request_id. Returns how many were created."""
    first_rows = {}
    for row in sorted(rows, key=lambda row: row["request_id"]):
        key = ("request", row["request_id"]) if row["group_id"] is None else ("group", row["group_id"])
        first_rows.setdefault(key, row)
    for row in first_rows.values():
        notifications.create(row["borrower_id"], row["request_id"], kind, created_at)
    return len(first_rows)


class NotificationError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class NotificationService:
    def __init__(self, notification_transaction):
        self.notification_transaction = notification_transaction

    def unread_count(self, recipient_id):
        with self.notification_transaction() as notifications:
            return notifications.count_unread(recipient_id)

    def list_page(self, recipient_id, page):
        page = min(max(page, 1), MAX_PAGE)
        with self.notification_transaction() as notifications:
            # Fetch one extra row to know whether a next page exists.
            rows = notifications.list_for_recipient(
                recipient_id, PAGE_SIZE + 1, (page - 1) * PAGE_SIZE
            )
        return {"items": rows[:PAGE_SIZE], "page": page, "has_next": len(rows) > PAGE_SIZE}

    def mark_read(self, notification_id, recipient_id):
        """Return the related loan ID (or None) so the caller can open it."""
        with self.notification_transaction() as notifications:
            updated = notifications.mark_read(notification_id, recipient_id)
            if updated is None:
                raise NotificationError("not_found", "Notification not found.")
            return updated["loan_id"]

    def mark_all_read(self, recipient_id):
        with self.notification_transaction() as notifications:
            return notifications.mark_all_read(recipient_id)

    def delete(self, notification_id, recipient_id):
        with self.notification_transaction() as notifications:
            if notifications.delete(notification_id, recipient_id) is None:
                raise NotificationError("not_found", "Notification not found.")
