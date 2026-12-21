import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from psycopg.errors import ForeignKeyViolation, UniqueViolation


MAX_ID = 2**63 - 1
CONDITIONS = ("new", "good", "fair", "worn")
ITEM_FIELDS = {"title": 120, "description": 10000, "pickup_location": 160}
PAGE_SIZE = 24
# Browse sort keys and their labels; the first one is the default.
SORT_OPTIONS = {
    "newest": "Newest first",
    "oldest": "Oldest first",
    "title": "Title (A–Z)",
    "condition": "Best condition first",
    "popular": "Most requested",
}
MAX_HOURLY_PRICE = Decimal("10000")
_PRICE = re.compile(r"^[0-9]{1,6}([.,][0-9]{1,2})?$")
PRICE_FILTERS = {"": "Any price", "free": "Free only", "paid": "Paid only"}


class CatalogError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class InvalidItem(Exception):
    def __init__(self, errors):
        self.errors = errors


def parse_id(value):
    if value and value.isascii() and value.isdecimal() and len(value) <= 19:
        number = int(value)
        if 1 <= number <= MAX_ID:
            return number
    raise CatalogError(400, "Choose a valid category.")


# Example rental periods shown on a listing, in hours.
PRICE_EXAMPLES = (("2 hours", 2), ("1 day", 24), ("3 days", 72), ("1 week", 168))


def _optional_date(value):
    """An optional YYYY-MM-DD filter value: None when empty, CatalogError(400) when invalid."""
    if value is None or value == "":
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        parsed = None
    # fromisoformat also accepts forms like 20261221; only the date input's format is allowed.
    if parsed is None or value != parsed.isoformat():
        raise CatalogError(400, "Enter dates as YYYY-MM-DD.")
    return parsed


def rental_price(hourly_price, daily_price, hours):
    """Same rule as public.rental_price() in the database, used to show example prices.

    Full days cost the daily price; the remaining hours cost the hourly price but never more
    than one day. Without a daily price a day costs 24 hours. None means free."""
    if hourly_price is None:
        return None
    daily = daily_price if daily_price is not None else hourly_price * 24
    days, rest = divmod(Decimal(hours), 24)
    # ROUND_HALF_UP matches PostgreSQL round() on NUMERIC.
    return (days * daily + min(rest * hourly_price, daily)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def parse_price(value, maximum):
    """Return a price as a Decimal, None when it is empty or 0, or raise ValueError.

    Accepts up to 6 digits and 2 decimals with a dot or a comma (e.g. 12,50)."""
    value = (value or "").strip()
    if not value:
        return None
    if not _PRICE.match(value):
        raise ValueError
    price = Decimal(value.replace(",", "."))
    if price == 0:
        return None
    if price > maximum:
        raise ValueError
    return price


def clean_text(value, length):
    value = value.strip()
    if not value or len(value) > length or "\x00" in value:
        return None
    return value


class CatalogService:
    def __init__(self, transaction):
        self.transaction = transaction

    @staticmethod
    def _actor(repo, account_id, *, role=None, lock=False):
        account = repo.account(account_id, lock=lock)
        if account is None or not account["is_active"]:
            raise CatalogError(403, "Your account is not active.")
        if role and account["role"] != role:
            raise CatalogError(403, "Your account cannot perform this action.")
        return account

    @staticmethod
    def _owned_item(repo, item_id, owner_id, *, lock=False):
        item = repo.item(item_id, lock=lock)
        if item is None or item["owner_id"] != owner_id:
            raise CatalogError(404, "Listing not found.")
        return item

    def category_list(self, account_id, *, admin=False):
        with self.transaction() as repo:
            self._actor(repo, account_id, role="admin" if admin else None)
            return repo.categories(include_inactive=admin)

    def category_overview(self, account_id):
        with self.transaction() as repo:
            self._actor(repo, account_id)
            return repo.categories_with_counts()

    def browse(self, account_id, category, keyword, page, *, condition="", sort="", price="",
               max_price="", own=False):
        category_id = parse_id(category) if category else None
        if len(keyword) > 120 or "\x00" in keyword:
            raise CatalogError(400, "Enter a keyword of at most 120 characters.")
        if condition and condition not in CONDITIONS:
            raise CatalogError(400, "Choose a valid condition.")
        sort = sort or next(iter(SORT_OPTIONS))
        if sort not in SORT_OPTIONS:
            raise CatalogError(400, "Choose a valid sort order.")
        if price not in PRICE_FILTERS:
            raise CatalogError(400, "Choose a valid price filter.")
        max_price = (max_price or "").strip()
        max_hourly = None
        if max_price:
            # Unlike the listing form, 0 is kept here: a limit of ₺0 leaves only free listings.
            if not _PRICE.match(max_price):
                raise CatalogError(400, "Enter a valid maximum price per hour.")
            max_hourly = Decimal(max_price.replace(",", "."))
        price_filter = {"price": price or None, "max_hourly": max_hourly}
        offset = (page - 1) * PAGE_SIZE
        with self.transaction() as repo:
            actor = self._actor(repo, account_id)
            if own:
                items = repo.my_items(account_id, PAGE_SIZE + 1, offset)
            else:
                items = repo.browse(
                    category_id, keyword.strip(), condition or None, sort, PAGE_SIZE + 1, offset,
                    **price_filter,
                )
            total = items[0]["total_count"] if items and not own else None
            return (
                items[:PAGE_SIZE], len(items) > PAGE_SIZE, total, repo.categories(), actor["role"]
            )

    def item_detail(self, account_id, item_id):
        with self.transaction() as repo:
            actor = self._actor(repo, account_id)
            item = repo.item(item_id)
            if item is None:
                raise CatalogError(404, "Listing not found.")
            owner = item["owner_id"] == account_id
            admin = actor["role"] == "admin"
            visible = item["is_listed"] and item["category_active"] and item["owner_active"]
            if not (visible or owner or admin):
                raise CatalogError(404, "Listing not found.")
            return item, owner, admin, visible

    def item_form(self, account_id, item_id):
        with self.transaction() as repo:
            self._actor(repo, account_id, role="student")
            item = self._owned_item(repo, item_id, account_id) if item_id is not None else {}
            return item, repo.categories()

    def save_item(self, account_id, item_id, form):
        with self.transaction() as repo:
            self._actor(repo, account_id, role="student", lock=True)
            if item_id is not None:
                self._owned_item(repo, item_id, account_id, lock=True)

            errors = {}
            fields = {}
            for name, limit in ITEM_FIELDS.items():
                value = clean_text(form.get(name, ""), limit)
                if value is None:
                    errors[name] = f"Enter between 1 and {limit} characters."
                fields[name] = value

            condition = form.get("condition")
            if condition not in CONDITIONS:
                errors["condition"] = "Choose a condition."
            fields["condition"] = condition

            fields["hourly_price"] = fields["daily_price"] = None
            try:
                fields["hourly_price"] = parse_price(form.get("hourly_price"), MAX_HOURLY_PRICE)
            except ValueError:
                errors["hourly_price"] = (
                    f"Enter a price between 0.01 and {MAX_HOURLY_PRICE:,.0f} per hour, "
                    "or leave it empty for a free listing."
                )
            hourly = fields["hourly_price"]
            try:
                daily = parse_price(form.get("daily_price"), MAX_HOURLY_PRICE * 24)
                if daily is not None and "hourly_price" not in errors:
                    if hourly is None:
                        errors["daily_price"] = "Set a price per hour before a daily price."
                    elif daily > hourly * 24:
                        errors["daily_price"] = (
                            f"A day can cost at most 24 hours: ₺{hourly * 24:,.2f}. "
                            "Leave it empty to charge 24 hours."
                        )
                fields["daily_price"] = daily
            except ValueError:
                errors["daily_price"] = "Enter a valid daily price, or leave it empty."

            try:
                category_id = parse_id(form.get("category_id", ""))
                if repo.active_category(category_id) is None:
                    errors["category_id"] = "Choose an active category."
                fields["category_id"] = category_id
            except CatalogError as error:
                errors["category_id"] = str(error)

            if errors:
                raise InvalidItem(errors)
            if item_id is None:
                return repo.create_item(account_id, fields)
            repo.update_item(item_id, fields)
            return item_id

    def unlist_item(self, account_id, item_id, *, admin=False):
        """Unlist a listing. Returns the number of its pending requests.

        An administrator's removal is permanent, so its pending requests are rejected (and the
        borrowers notified); the returned number is how many were rejected. An owner can list
        the item again, so their pending requests stay; the number is how many still wait."""
        with self.transaction() as repo:
            self._actor(repo, account_id, role="admin" if admin else "student", lock=True)
            if admin:
                if repo.item(item_id, lock=True) is None:
                    raise CatalogError(404, "Listing not found.")
                repo.unlist_item_as_admin(item_id)
                return repo.reject_pending_requests(item_id)
            self._owned_item(repo, item_id, account_id, lock=True)
            repo.set_item_listed(item_id, False)
            return repo.pending_request_count(item_id)

    def relist_item(self, account_id, item_id):
        with self.transaction() as repo:
            self._actor(repo, account_id, role="student", lock=True)
            item = self._owned_item(repo, item_id, account_id, lock=True)
            if item["unlisted_by_admin"]:
                raise CatalogError(403, "An administrator removed this listing. It cannot be published again.")
            if repo.active_category(item["category_id"]) is None:
                raise CatalogError(409, "Move the listing to an active category before listing it again.")
            if item["is_listed"]:
                return False
            repo.set_item_listed(item_id, True)
            return True

    def remove_item(self, account_id, item_id):
        """Remove a listing: (deleted, rejected).

        A listing without requests is deleted. One with request history is kept (unlisted) for
        that history, and its pending requests are rejected; rejected is how many. A listing
        with an open loan cannot be removed, like an account with open loans cannot be closed:
        the borrower still expects the item, so the owner cancels or finishes the loan first."""
        with self.transaction() as repo:
            self._actor(repo, account_id, role="student", lock=True)
            # The item lock comes first, as in every request decision, so a request cannot be
            # accepted between this check and the removal.
            self._owned_item(repo, item_id, account_id, lock=True)
            if repo.has_open_loans(item_id):
                raise CatalogError(
                    409,
                    "This listing has loans that are awaiting pickup or not yet returned. "
                    "Cancel the loans awaiting pickup and finish the others before removing it.",
                )
            if repo.has_request_history(item_id):
                repo.set_item_listed(item_id, False)
                return False, repo.reject_pending_requests(item_id)
            repo.delete_item(item_id)
            return True, 0

    def save_category(self, account_id, category_id, form):
        with self.transaction() as repo:
            self._actor(repo, account_id, role="admin", lock=True)
            name = clean_text(form.get("name", ""), 80)
            if name is None:
                raise CatalogError(400, "Enter a category name of 1 to 80 characters.")
            active = form.get("is_active") == "on"
            try:
                if repo.save_category(category_id, name, active) is None:
                    raise CatalogError(404, "Category not found.")
            except UniqueViolation as error:
                raise CatalogError(409, "A category already has that name.") from error

    def delete_category(self, account_id, category_id):
        with self.transaction() as repo:
            self._actor(repo, account_id, role="admin", lock=True)
            try:
                if repo.delete_category(category_id) is None:
                    raise CatalogError(404, "Category not found.")
            except ForeignKeyViolation as error:
                raise CatalogError(409, "This category is used by listings. You can deactivate it.") from error

    def earnings(self, account_id, start=None, end=None):
        """Earnings of the owner's paid listings: (rows per listing, rows per month, total row).

        start and end are optional YYYY-MM-DD dates; only rentals starting in that range count.
        Invalid dates raise CatalogError(400) before the database is used."""
        start_date = _optional_date(start)
        end_date = _optional_date(end)
        if start_date and end_date and end_date < start_date:
            raise CatalogError(400, "The end date must be on or after the start date.")
        with self.transaction() as repo:
            self._actor(repo, account_id)
            rows = repo.earnings(account_id, start_date, end_date)
        # GROUPING SETS always returns the total row last, also when there are no requests.
        return ([row for row in rows if row["is_item"]],
                [row for row in rows if row["is_month"]],
                rows[-1])

    def item_earnings(self, account_id, item_id):
        """Totals of one listing for its owner (the total row of earnings), or None for anyone
        else. Used on the listing page."""
        with self.transaction() as repo:
            self._actor(repo, account_id)
            item = repo.item(item_id)
            if item is None or item["owner_id"] != account_id:
                return None
            return repo.earnings(account_id, item_id=item_id)[-1]

    def demand(self, account_id, start, end):
        with self.transaction() as repo:
            self._actor(repo, account_id, role="admin")
            if start is None and end is None:
                return None
            try:
                start_date = date.fromisoformat(start or "")
                end_date = date.fromisoformat(end or "")
                if start != start_date.isoformat() or end != end_date.isoformat():
                    raise ValueError
            except ValueError as error:
                raise CatalogError(400, "Select a start and end date.") from error
            if end_date < start_date:
                raise CatalogError(400, "The end date must be on or after the start date.")
            return repo.demand(start_date, end_date)
