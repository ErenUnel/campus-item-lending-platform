from datetime import date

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
}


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

    def browse(self, account_id, category, keyword, page, *, condition="", sort="", own=False):
        category_id = parse_id(category) if category else None
        if len(keyword) > 120 or "\x00" in keyword:
            raise CatalogError(400, "Enter a keyword of at most 120 characters.")
        if condition and condition not in CONDITIONS:
            raise CatalogError(400, "Choose a valid condition.")
        sort = sort or next(iter(SORT_OPTIONS))
        if sort not in SORT_OPTIONS:
            raise CatalogError(400, "Choose a valid sort order.")
        offset = (page - 1) * PAGE_SIZE
        with self.transaction() as repo:
            actor = self._actor(repo, account_id)
            if own:
                items = repo.my_items(account_id, PAGE_SIZE + 1, offset)
            else:
                items = repo.browse(
                    category_id, keyword.strip(), condition or None, sort, PAGE_SIZE + 1, offset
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
        with self.transaction() as repo:
            self._actor(repo, account_id, role="admin" if admin else "student", lock=True)
            if admin:
                if repo.item(item_id, lock=True) is None:
                    raise CatalogError(404, "Listing not found.")
                repo.unlist_item_as_admin(item_id)
            else:
                self._owned_item(repo, item_id, account_id, lock=True)
                repo.set_item_listed(item_id, False)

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
        with self.transaction() as repo:
            self._actor(repo, account_id, role="student", lock=True)
            self._owned_item(repo, item_id, account_id, lock=True)
            if repo.has_request_history(item_id):
                repo.set_item_listed(item_id, False)
                return False
            repo.delete_item(item_id)
            return True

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
