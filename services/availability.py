from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


ISTANBUL = ZoneInfo("Europe/Istanbul")

# Windows and requests are planned at most this far ahead.
MAX_DAYS_AHEAD = 730
MAX_BULK_DAYS = 60
KEYWORD_MAX_LENGTH = 100
# Search results are shown in pages of this many matching windows.
SEARCH_RESULT_LIMIT = 50
MAX_SEARCH_PAGE = 10_000
MY_ITEMS_PAGE_SIZE = 25
_MAX_ID = 2**63 - 1

# Quick 30-minute suggestions for <datalist> while allowing any free HH:MM entry.
TIME_PRESETS = tuple(f"{hour:02d}:{minute:02d}" for hour in range(24) for minute in (0, 30))


class AvailabilityError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class AvailabilityValidationError(Exception):
    """Invalid window form. Carries the field errors and the values to show again.

    period_id is None for the single "add window" form, "bulk" for the daily bulk form,
    and the edited window's integer ID otherwise."""

    def __init__(self, item_id, period_id, errors, values):
        super().__init__("Invalid availability window.")
        self.item_id = item_id
        self.period_id = period_id
        self.errors = errors
        self.values = values


# ---------------------------------------------------------------------- formatting
def to_istanbul(value):
    return value.astimezone(ISTANBUL)


def to_istanbul_date(value):
    return to_istanbul(value).date().isoformat()


def to_istanbul_time(value):
    return to_istanbul(value).strftime("%H:%M")


def format_dt(value):
    return to_istanbul(value).strftime("%d.%m.%Y %H:%M")


def format_dt_range(start_at, end_at):
    start_local = to_istanbul(start_at)
    end_local = to_istanbul(end_at)
    if start_local.date() == end_local.date():
        return f"{start_local.strftime('%d.%m.%Y %H:%M')} – {end_local.strftime('%H:%M')}"
    return f"{start_local.strftime('%d.%m.%Y %H:%M')} – {end_local.strftime('%d.%m.%Y %H:%M')}"


def format_overdue_minutes(minutes):
    total = max(1, int(minutes))
    days, rem = divmod(total, 1440)
    hours, mins = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins and not days:
        parts.append(f"{mins}m")
    return " ".join(parts) or "1m"


# ---------------------------------------------------------------------- form parsing
def _parse_date(raw, field, label, errors):
    if not raw:
        errors[field] = f"Enter the {label}."
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        errors[field] = f"Enter the {label} as a valid date (YYYY-MM-DD)."
        return None


def _parse_time(raw, field, label, errors):
    if not raw:
        errors[field] = f"Enter the {label}."
        return None
    parts = raw.split(":")
    if len(parts) not in (2, 3):
        errors[field] = f"Enter the {label} as a valid time (HH:MM)."
        return None
    try:
        parsed = time.fromisoformat(raw)
    except ValueError:
        errors[field] = f"Enter the {label} as a valid time (HH:MM)."
        return None
    if parsed.second != 0 or parsed.microsecond != 0:
        errors[field] = f"Enter the {label} in minutes without seconds (HH:MM)."
        return None
    return time(parsed.hour, parsed.minute)


def parse_datetime_range(source, errors):
    """Read start_date, start_time, end_date, end_time into Europe/Istanbul datetimes."""
    values = {
        "start_date": source.get("start_date", "").strip(),
        "start_time": source.get("start_time", "").strip(),
        "end_date": source.get("end_date", "").strip(),
        "end_time": source.get("end_time", "").strip(),
    }
    start_date = _parse_date(values["start_date"], "start_date", "start date", errors)
    start_time = _parse_time(values["start_time"], "start_time", "start time", errors)
    end_date = _parse_date(values["end_date"], "end_date", "end date", errors)
    end_time = _parse_time(values["end_time"], "end_time", "end time", errors)

    if start_time is not None:
        values["start_time"] = start_time.strftime("%H:%M")
    if end_time is not None:
        values["end_time"] = end_time.strftime("%H:%M")

    start_at = (
        datetime.combine(start_date, start_time, tzinfo=ISTANBUL)
        if start_date is not None and start_time is not None
        else None
    )
    end_at = (
        datetime.combine(end_date, end_time, tzinfo=ISTANBUL)
        if end_date is not None and end_time is not None
        else None
    )

    if start_date and end_date and end_date < start_date:
        errors["end_date"] = "The end date must be on or after the start date."
    elif start_at and end_at and end_at <= start_at:
        errors["end_time"] = "The end time must be after the start time."

    return start_at, end_at, values


def parse_bulk_daily_range(source, errors):
    """Read bulk daily fields and generate one (start_at, end_at) pair per calendar day."""
    values = {
        "bulk_start_date": source.get("bulk_start_date", "").strip(),
        "bulk_end_date": source.get("bulk_end_date", "").strip(),
        "bulk_start_time": source.get("bulk_start_time", "").strip(),
        "bulk_end_time": source.get("bulk_end_time", "").strip(),
    }
    first_date = _parse_date(values["bulk_start_date"], "bulk_start_date", "first day", errors)
    last_date = _parse_date(values["bulk_end_date"], "bulk_end_date", "last day", errors)
    start_time = _parse_time(values["bulk_start_time"], "bulk_start_time", "daily start time", errors)
    end_time = _parse_time(values["bulk_end_time"], "bulk_end_time", "daily end time", errors)

    if start_time is not None:
        values["bulk_start_time"] = start_time.strftime("%H:%M")
    if end_time is not None:
        values["bulk_end_time"] = end_time.strftime("%H:%M")

    if first_date and last_date:
        if last_date < first_date:
            errors["bulk_end_date"] = "The last day must be on or after the first day."
        elif (last_date - first_date).days + 1 > MAX_BULK_DAYS:
            errors["bulk_end_date"] = (
                f"You can add at most {MAX_BULK_DAYS} daily windows at once."
            )
    if start_time and end_time and end_time <= start_time:
        errors["bulk_end_time"] = "The daily end time must be after the daily start time."

    windows = []
    if not errors and first_date and last_date and start_time and end_time:
        day = first_date
        while day <= last_date:
            windows.append((
                datetime.combine(day, start_time, tzinfo=ISTANBUL),
                datetime.combine(day, end_time, tzinfo=ISTANBUL),
            ))
            day += timedelta(days=1)
    return windows, values


def check_times_not_past(start_at, end_at, now, errors, check_start=True):
    now_minute = to_istanbul(now).replace(second=0, microsecond=0)
    max_end = now_minute + timedelta(days=MAX_DAYS_AHEAD)

    if check_start and start_at is not None and start_at < now_minute:
        start_local = to_istanbul(start_at)
        if start_local.date() < now_minute.date():
            errors["start_date"] = "The start date cannot be in the past."
        else:
            errors["start_time"] = "The start time cannot be in the past."
    if end_at is not None and end_at <= now_minute:
        end_local = to_istanbul(end_at)
        if end_local.date() < now_minute.date():
            errors["end_date"] = "The end date cannot be in the past."
        else:
            errors["end_time"] = "The end time must be in the future."
    if end_at is not None and end_at > max_end:
        errors["end_date"] = f"Choose an end date within {MAX_DAYS_AHEAD} days from today."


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
                "time_presets": TIME_PRESETS,
            }

    # -------------------------------------------------------------- FR-05 (create)
    def add_period(self, item_id, owner_id, form):
        errors = {}
        start_at, end_at, values = parse_datetime_range(form, errors)
        with self.availability_transaction() as availability:
            self._lock_item(availability, item_id, owner_id)
            check_times_not_past(start_at, end_at, availability.now(), errors)
            if not errors:
                self._check_no_overlap(availability, item_id, start_at, end_at, None, errors)
            if errors:
                raise AvailabilityValidationError(item_id, None, errors, values)
            return availability.insert_period(item_id, start_at, end_at)

    def add_daily_periods(self, item_id, owner_id, form):
        """Create one separate availability window per day over a date range with fixed hours."""
        errors = {}
        windows, values = parse_bulk_daily_range(form, errors)
        with self.availability_transaction() as availability:
            self._lock_item(availability, item_id, owner_id)
            now_minute = to_istanbul(availability.now()).replace(second=0, microsecond=0)
            max_end = now_minute + timedelta(days=MAX_DAYS_AHEAD)

            if not errors and windows:
                first_start, _ = windows[0]
                _, last_end = windows[-1]
                if first_start < now_minute:
                    if to_istanbul(first_start).date() < now_minute.date():
                        errors["bulk_start_date"] = "The first day cannot be in the past."
                    else:
                        errors["bulk_start_time"] = (
                            "The first day's start time cannot be in the past."
                        )
                if last_end > max_end:
                    errors["bulk_end_date"] = (
                        f"Choose a last day within {MAX_DAYS_AHEAD} days from today."
                    )

            if not errors:
                for start_at, end_at in windows:
                    other = availability.find_overlapping_period(item_id, start_at, end_at, None)
                    if other is not None:
                        errors["bulk_start_date"] = (
                            f"Window {format_dt_range(start_at, end_at)} overlaps an existing "
                            f"window ({format_dt_range(other['start_at'], other['end_at'])}). "
                            "No windows were added."
                        )
                        break

            if errors:
                raise AvailabilityValidationError(item_id, "bulk", errors, values)
            return availability.insert_periods(item_id, windows)

    # -------------------------------------------------------------- FR-05 (update)
    def update_period(self, item_id, period_id, owner_id, form):
        errors = {}
        start_at, end_at, values = parse_datetime_range(form, errors)
        with self.availability_transaction() as availability:
            self._lock_item(availability, item_id, owner_id)
            period = availability.get_period(period_id, item_id)
            if period is None:
                raise AvailabilityError("not_found", "Availability window not found.")
            # A window that has already started may keep its original start time.
            check_times_not_past(
                start_at,
                end_at,
                availability.now(),
                errors,
                check_start=start_at != period["start_at"],
            )
            if not errors:
                self._check_no_overlap(
                    availability, item_id, start_at, end_at, period_id, errors
                )
            if errors:
                raise AvailabilityValidationError(item_id, period_id, errors, values)

            updated = availability.update_period(period_id, item_id, start_at, end_at)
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
        """Return the form values, field errors, categories and one page of matching windows.

        results is None until a time range is submitted. match_count counts matching windows
        on all pages; a page past the last one shows the last page."""
        errors = {}
        values = {
            "start_date": args.get("start_date", "").strip(),
            "start_time": args.get("start_time", "").strip(),
            "end_date": args.get("end_date", "").strip(),
            "end_time": args.get("end_time", "").strip(),
            "category_id": args.get("category_id", "").strip(),
            "item_id": args.get("item_id", "").strip(),
            "q": " ".join(args.get("q", "").split()),
        }
        page = parse_positive_id(args.get("page", "")) or 1
        page = min(page, MAX_SEARCH_PAGE)
        searching = any(
            values[k] for k in ("start_date", "start_time", "end_date", "end_time")
        )
        start_at, end_at, parsed_values = (
            parse_datetime_range(values, errors) if searching else (None, None, None)
        )
        if parsed_values is not None:
            values.update(parsed_values)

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
            today = availability.today()
            if category_id is not None and category_id not in {
                c["category_id"] for c in categories
            }:
                errors["category_id"] = "Choose a category from the list."
            if searching:
                check_times_not_past(start_at, end_at, availability.now(), errors)

            results = None
            match_count = 0
            if searching and not errors:
                criteria = (
                    viewer_id, start_at, end_at, category_id, keyword_pattern(values["q"])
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
            "today": today,
            "time_presets": TIME_PRESETS,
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
    def _check_no_overlap(availability, item_id, start_at, end_at, period_id, errors):
        other = availability.find_overlapping_period(item_id, start_at, end_at, period_id)
        if other is not None:
            errors["start_date"] = (
                "This time period overlaps another window of this item ("
                f"{format_dt_range(other['start_at'], other['end_at'])}). "
                "Choose a non-overlapping range or edit that window instead."
            )

    @staticmethod
    def _check_open_loans_covered(availability, item_id):
        """Raised inside the transaction, so the change is rolled back (FR-05)."""
        loan = availability.find_uncovered_open_loan(item_id)
        if loan is not None:
            raise AvailabilityError(
                "conflict",
                "This change would leave the accepted loan for "
                f"{format_dt_range(loan['start_at'], loan['end_at'])} outside the "
                "availability windows. Keep that time period covered by a window or by "
                "touching windows.",
            )
