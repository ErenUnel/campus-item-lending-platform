from datetime import date, timedelta


# Windows and requests are planned at most this far ahead.
MAX_DAYS_AHEAD = 730
KEYWORD_MAX_LENGTH = 100
# Search results are shown in pages of this many items.
SEARCH_RESULT_LIMIT = 50
MAX_SEARCH_PAGE = 10_000
MY_ITEMS_PAGE_SIZE = 25
_MAX_ID = 2**63 - 1


class AvailabilityError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class AvailabilityValidationError(Exception):
    """Invalid window form. Carries the field errors and the values to show again.

    period_id is None for the "add window" form and the edited window's ID otherwise."""

    def __init__(self, item_id, period_id, errors, values):
        super().__init__("Invalid availability window.")
        self.item_id = item_id
        self.period_id = period_id
        self.errors = errors
        self.values = values


# ---------------------------------------------------------------------- form parsing
def parse_date_range(source, errors):
    """Read start_date and end_date (YYYY-MM-DD, as sent by <input type="date">)."""
    values = {
        "start_date": source.get("start_date", "").strip(),
        "end_date": source.get("end_date", "").strip(),
    }
    labels = {"start_date": "first day", "end_date": "last day"}
    parsed = {}
    for field, label in labels.items():
        if not values[field]:
            errors[field] = f"Enter the {label}."
            continue
        try:
            parsed[field] = date.fromisoformat(values[field])
        except ValueError:
            errors[field] = f"Enter the {label} as a valid date (YYYY-MM-DD)."
    start_date, end_date = parsed.get("start_date"), parsed.get("end_date")
    if start_date and end_date and end_date < start_date:
        errors["end_date"] = "The last day must be on or after the first day."
    return start_date, end_date, values


def check_dates_not_past(start_date, end_date, today, errors, check_start=True):
    if check_start and start_date and start_date < today:
        errors["start_date"] = "The first day cannot be in the past."
    if end_date and end_date < today:
        errors["end_date"] = "The last day cannot be in the past."
    if end_date and end_date > today + timedelta(days=MAX_DAYS_AHEAD):
        errors["end_date"] = f"Choose a last day within {MAX_DAYS_AHEAD} days from today."


def parse_positive_id(value):
    """A database ID from a form or query string, or None if it is not one."""
    value = (value or "").strip()
    if not value.isascii() or not value.isdigit():
        return None
    value = value.lstrip("0")
    if not value or len(value) > len(str(_MAX_ID)):
        return None
    number = int(value)
    return number if 1 <= number <= _MAX_ID else None


def keyword_pattern(keyword):
    """An ILIKE pattern that matches the keyword literally anywhere in the text."""
    if not keyword:
        return None
    escaped = keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _format_range(start_date, end_date):
    return f"{start_date.isoformat()} – {end_date.isoformat()}"


# ---------------------------------------------------------------------- service
class AvailabilityService:
    def __init__(self, availability_transaction):
        self.availability_transaction = availability_transaction

    # -------------------------------------------------------------- FR-05 (read)
    def list_my_items(self, owner_id, page):
        """One page of the owner's items, each with a link to its availability windows."""
        page = min(max(page, 1), MAX_SEARCH_PAGE)
        with self.availability_transaction() as availability:
            # Fetch one extra row to know whether a next page exists.
            rows = availability.list_owned_items(
                owner_id, MY_ITEMS_PAGE_SIZE + 1, (page - 1) * MY_ITEMS_PAGE_SIZE
            )
        return {
            "items": rows[:MY_ITEMS_PAGE_SIZE],
            "page": page,
            "has_next": len(rows) > MY_ITEMS_PAGE_SIZE,
        }

    def get_item_availability(self, item_id, owner_id):
        with self.availability_transaction() as availability:
            item = availability.get_owned_item(item_id, owner_id)
            if item is None:
                raise AvailabilityError("not_found", "Item not found.")
            return {
                "item": item,
                "periods": availability.list_periods(item_id),
                "bookings": availability.list_open_bookings(item_id),
                "today": availability.today(),
            }

    # -------------------------------------------------------------- FR-05 (create)
    def add_period(self, item_id, owner_id, form):
        errors = {}
        start_date, end_date, values = parse_date_range(form, errors)
        with self.availability_transaction() as availability:
            self._lock_item(availability, item_id, owner_id)
            check_dates_not_past(start_date, end_date, availability.today(), errors)
            if not errors:
                self._check_no_overlap(availability, item_id, start_date, end_date, None, errors)
            if errors:
                raise AvailabilityValidationError(item_id, None, errors, values)

            start_date, end_date = self._merge_touching(
                availability, item_id, start_date, end_date, None
            )
            return availability.insert_period(item_id, start_date, end_date)

    # -------------------------------------------------------------- FR-05 (update)
    def update_period(self, item_id, period_id, owner_id, form):
        errors = {}
        start_date, end_date, values = parse_date_range(form, errors)
        with self.availability_transaction() as availability:
            self._lock_item(availability, item_id, owner_id)
            period = availability.get_period(period_id, item_id)
            if period is None:
                raise AvailabilityError("not_found", "Availability window not found.")
            # A window that has already started may keep its first day.
            check_dates_not_past(
                start_date,
                end_date,
                availability.today(),
                errors,
                check_start=start_date != period["start_date"],
            )
            if not errors:
                self._check_no_overlap(
                    availability, item_id, start_date, end_date, period_id, errors
                )
            if errors:
                raise AvailabilityValidationError(item_id, period_id, errors, values)

            start_date, end_date = self._merge_touching(
                availability, item_id, start_date, end_date, period_id
            )
            updated = availability.update_period(period_id, item_id, start_date, end_date)
            self._check_open_loans_covered(availability, item_id)
            return updated

    # -------------------------------------------------------------- FR-05 (delete)
    def delete_period(self, item_id, period_id, owner_id):
        with self.availability_transaction() as availability:
            self._lock_item(availability, item_id, owner_id)
            deleted = availability.delete_period(period_id, item_id)
            if deleted is None:
                raise AvailabilityError("not_found", "Availability window not found.")
            self._check_open_loans_covered(availability, item_id)
            return deleted

    # -------------------------------------------------------------- FR-05 search (Q-03)
    def search(self, viewer_id, args):
        """Return the form values, field errors, categories and one page of matching items.

        results is None until both dates are given. match_count counts the matches on all
        pages; a page past the last one shows the last page."""
        errors = {}
        values = {
            "start_date": args.get("start_date", "").strip(),
            "end_date": args.get("end_date", "").strip(),
            "category_id": args.get("category_id", "").strip(),
            "item_id": args.get("item_id", "").strip(),
            "q": " ".join(args.get("q", "").split()),
        }
        page = parse_positive_id(args.get("page", "")) or 1
        page = min(page, MAX_SEARCH_PAGE)
        searching = bool(values["start_date"] or values["end_date"])
        start_date, end_date, _ = parse_date_range(values, errors) if searching else (None, None, None)

        item_id = parse_positive_id(values["item_id"])
        if values["item_id"] and item_id is None:
            errors["item_id"] = "The listing link is invalid."
        category_id = None
        if values["category_id"]:
            category_id = parse_positive_id(values["category_id"])
            if category_id is None:
                errors["category_id"] = "Choose a category from the list."
        if len(values["q"]) > KEYWORD_MAX_LENGTH:
            errors["q"] = f"The keyword can be at most {KEYWORD_MAX_LENGTH} characters."

        with self.availability_transaction() as availability:
            categories = availability.list_active_categories()
            if category_id is not None and category_id not in {
                c["category_id"] for c in categories
            }:
                errors["category_id"] = "Choose a category from the list."
            if searching:
                check_dates_not_past(start_date, end_date, availability.today(), errors)

            results = None
            match_count = 0
            if searching and not errors:
                criteria = (
                    viewer_id, start_date, end_date, category_id, keyword_pattern(values["q"])
                )
                results = availability.search_available_items(
                    *criteria, SEARCH_RESULT_LIMIT, (page - 1) * SEARCH_RESULT_LIMIT, item_id=item_id
                )
                if not results and page > 1:
                    # An old link to a page that no longer exists: show the last page instead.
                    first = availability.search_available_items(*criteria, 1, 0, item_id=item_id)
                    match_count = first[0]["match_count"] if first else 0
                    page = max(1, -(-match_count // SEARCH_RESULT_LIMIT))
                    results = availability.search_available_items(
                        *criteria, SEARCH_RESULT_LIMIT, (page - 1) * SEARCH_RESULT_LIMIT, item_id=item_id
                    )
                match_count = results[0]["match_count"] if results else 0
        if not results:
            page = 1
        return {
            "values": values,
            "errors": errors,
            "categories": categories,
            "results": results,
            "result_limit": SEARCH_RESULT_LIMIT,
            "match_count": match_count,
            "page": page,
            "page_count": max(1, -(-match_count // SEARCH_RESULT_LIMIT)),
            "first_number": (page - 1) * SEARCH_RESULT_LIMIT + 1,
        }

    # -------------------------------------------------------------- shared rules
    @staticmethod
    def _lock_item(availability, item_id, owner_id):
        item = availability.lock_owned_item(item_id, owner_id)
        if item is None:
            raise AvailabilityError("not_found", "Item not found.")
        return item

    @staticmethod
    def _check_no_overlap(availability, item_id, start_date, end_date, period_id, errors):
        other = availability.find_overlapping_period(item_id, start_date, end_date, period_id)
        if other is not None:
            errors["start_date"] = (
                "These dates overlap another window of this item ("
                f"{_format_range(other['start_date'], other['end_date'])}). "
                "Edit that window instead."
            )

    @staticmethod
    def _merge_touching(availability, item_id, start_date, end_date, period_id):
        """Windows that end the day before or start the day after become part of this one."""
        for neighbour in availability.remove_touching_periods(
            item_id, start_date, end_date, period_id
        ):
            start_date = min(start_date, neighbour["start_date"])
            end_date = max(end_date, neighbour["end_date"])
        return start_date, end_date

    @staticmethod
    def _check_open_loans_covered(availability, item_id):
        """Raised inside the transaction, so the change is rolled back (FR-05)."""
        loan = availability.find_uncovered_open_loan(item_id)
        if loan is not None:
            raise AvailabilityError(
                "conflict",
                "This change would leave the accepted loan for "
                f"{_format_range(loan['start_date'], loan['end_date'])} outside every "
                "availability window. Keep those dates inside one window.",
            )
