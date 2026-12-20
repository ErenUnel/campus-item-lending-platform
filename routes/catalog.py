from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from psycopg.errors import DeadlockDetected, LockNotAvailable

from csrf import validate_csrf_token
from services.catalog import (
    CONDITIONS, ITEM_FIELDS, MAX_ID, PRICE_EXAMPLES, PRICE_FILTERS, SORT_OPTIONS,
    CatalogError, InvalidItem, rental_price,
)


_ID = f"int(min=1,max={MAX_ID})"
_ITEM = f"/items/<{_ID}:item_id>"
_CATEGORY = f"/admin/categories/<{_ID}:category_id>"


def create_catalog_blueprint(service, account_id_reader):
    blueprint = Blueprint("catalog", __name__)

    @blueprint.before_request
    def authenticate():
        account_id = account_id_reader()
        if type(account_id) is not int or not 1 <= account_id <= MAX_ID:
            abort(401, description="Sign in to continue.")
        g.catalog_actor_id = account_id
        if request.method == "POST":
            validate_csrf_token()

    # Used by every template that shows a price (listings, requests, loans).
    @blueprint.app_template_filter("format_price")
    def format_price(amount, per_hour=False):
        if amount is None:
            return "Free"
        return f"₺{amount:,.2f}" + ("/hour" if per_hour else "")

    @blueprint.app_template_global("price_rates")
    def price_rates(hourly_price, daily_price=None):
        """Hourly and daily rate of a listing, e.g. ₺15.00/hour · ₺120.00/day, or Free."""
        if hourly_price is None:
            return "Free"
        daily = daily_price if daily_price is not None else hourly_price * 24
        return f"₺{hourly_price:,.2f}/hour · ₺{daily:,.2f}/day"

    @blueprint.app_template_global("price_examples")
    def price_examples(hourly_price, daily_price=None):
        return [(label, rental_price(hourly_price, daily_price, hours))
                for label, hours in PRICE_EXAMPLES]

    @blueprint.after_request
    def private_response(response):
        response.cache_control.no_store = True
        return response

    @blueprint.errorhandler(CatalogError)
    def catalog_error(error):
        return render_template("error.html", title="Catalog", message=str(error)), error.status

    @blueprint.errorhandler(DeadlockDetected)
    @blueprint.errorhandler(LockNotAvailable)
    def concurrent_change(_error):
        return render_template(
            "error.html", title="Conflict", message="A concurrent change occurred. Please try again."
        ), 409

    @blueprint.get("/categories")
    def categories():
        categories = service.category_overview(g.catalog_actor_id)
        return render_template("catalog/categories.html", categories=categories)

    def render_items(*, own=False):
        page = request.args.get("page", 1, type=int)
        if not 1 <= page <= 2**31 - 1:
            abort(400, description="Invalid page number.")
        category = request.args.get("category", "") if not own else ""
        keyword = request.args.get("q", "") if not own else ""
        condition = request.args.get("condition", "") if not own else ""
        sort = request.args.get("sort", "") if not own else ""
        price = request.args.get("price", "") if not own else ""
        max_price = request.args.get("max_price", "") if not own else ""
        items, has_next, total, categories, role = service.browse(
            g.catalog_actor_id, category, keyword, page, condition=condition, sort=sort,
            price=price, max_price=max_price, own=own,
        )
        return render_template(
            "catalog/items.html", items=items, categories=categories, role=role,
            page=page, has_next=has_next, total=total, own=own, category=category, keyword=keyword,
            condition=condition, sort=sort, conditions=CONDITIONS, sort_options=SORT_OPTIONS,
            price=price, max_price=max_price, price_filters=PRICE_FILTERS,
        )

    @blueprint.get("/items")
    def items():
        return render_items()

    @blueprint.get("/items/mine")
    def my_items():
        return render_items(own=True)

    @blueprint.get("/items/earnings")
    def earnings():
        start = request.args.get("start_date", "")
        end = request.args.get("end_date", "")
        try:
            rows, months, total = service.earnings(g.catalog_actor_id, start, end)
            error, status = None, 200
        except CatalogError as invalid:
            if invalid.status != 400:
                raise
            # Show the message next to the date fields, with the totals for all dates.
            rows, months, total = service.earnings(g.catalog_actor_id)
            error, status = str(invalid), 400
        return render_template(
            "catalog/earnings.html", rows=rows, months=months, total=total,
            start=start, end=end, error=error,
        ), status

    @blueprint.get(_ITEM)
    def item(item_id):
        item, owner, admin, visible = service.item_detail(g.catalog_actor_id, item_id)
        earnings = service.item_earnings(g.catalog_actor_id, item_id) if owner else None
        return render_template(
            "catalog/item.html", item=item, owner=owner, admin=admin, visible=visible,
            earnings=earnings,
        )

    def render_form(item_id, values=None, errors=None):
        item, categories = service.item_form(g.catalog_actor_id, item_id)
        return render_template(
            "catalog/item_form.html", item_id=item_id, categories=categories,
            conditions=CONDITIONS, fields=ITEM_FIELDS,
            values=item if values is None else values, errors=errors or {},
        ), 400 if errors else 200

    @blueprint.get("/items/new")
    def new_item():
        return render_form(None)

    @blueprint.get(_ITEM + "/edit")
    def edit_item(item_id):
        return render_form(item_id)

    def save_item(item_id):
        try:
            saved_id = service.save_item(g.catalog_actor_id, item_id, request.form)
        except InvalidItem as error:
            return render_form(item_id, request.form, error.errors)
        flash("Listing saved.", "success")
        return redirect(url_for("catalog.item", item_id=saved_id), code=303)

    @blueprint.post("/items")
    def create_item():
        return save_item(None)

    @blueprint.post(_ITEM + "/edit")
    def update_item(item_id):
        return save_item(item_id)

    @blueprint.post(_ITEM + "/unlist")
    def unlist_item(item_id):
        pending = service.unlist_item(g.catalog_actor_id, item_id)
        if pending:
            flash(
                f"Listing unlisted. {pending} pending {'request is' if pending == 1 else 'requests are'} "
                "still waiting: reject them, or list the item again to accept them.",
                "success",
            )
        else:
            flash("Listing unlisted.", "success")
        return redirect(url_for("catalog.item", item_id=item_id), code=303)

    @blueprint.post(_ITEM + "/list")
    def relist_item(item_id):
        published = service.relist_item(g.catalog_actor_id, item_id)
        flash("Listing published again." if published else "Listing is already published.", "success")
        return redirect(url_for("catalog.item", item_id=item_id), code=303)

    @blueprint.post(_ITEM + "/delete")
    def delete_item(item_id):
        deleted, rejected = service.remove_item(g.catalog_actor_id, item_id)
        if deleted:
            message = "Listing deleted."
        elif rejected:
            message = (f"Listing removed. Its request history was kept and {rejected} pending "
                       f"{'request was' if rejected == 1 else 'requests were'} rejected.")
        else:
            message = "Listing removed. Its request history was kept."
        flash(message, "success")
        return redirect(url_for("catalog.my_items"), code=303)

    @blueprint.get("/admin/categories")
    def admin_categories():
        categories = service.category_list(g.catalog_actor_id, admin=True)
        return render_template("catalog/admin_categories.html", categories=categories)

    def save_category(category_id):
        service.save_category(g.catalog_actor_id, category_id, request.form)
        flash("Category saved.", "success")
        return redirect(url_for("catalog.admin_categories"), code=303)

    @blueprint.post("/admin/categories")
    def create_category():
        return save_category(None)

    @blueprint.post(_CATEGORY + "/edit")
    def edit_category(category_id):
        return save_category(category_id)

    @blueprint.post(_CATEGORY + "/delete")
    def delete_category(category_id):
        service.delete_category(g.catalog_actor_id, category_id)
        flash("Category deleted.", "success")
        return redirect(url_for("catalog.admin_categories"), code=303)

    @blueprint.post(f"/admin/items/<{_ID}:item_id>/unlist")
    def admin_unlist(item_id):
        rejected = service.unlist_item(g.catalog_actor_id, item_id, admin=True)
        flash(
            f"Listing unlisted. {rejected} pending {'request was' if rejected == 1 else 'requests were'} rejected."
            if rejected else "Listing unlisted.",
            "success",
        )
        return redirect(url_for("catalog.item", item_id=item_id), code=303)

    @blueprint.get("/admin/category-demand")
    def demand():
        start = request.args.get("start_date")
        end = request.args.get("end_date")
        try:
            rows = service.demand(g.catalog_actor_id, start, end)
        except CatalogError as invalid:
            if invalid.status != 400:
                raise
            # Show the message next to the date fields instead of a separate error page.
            return render_template(
                "catalog/demand.html", rows=None, start=start, end=end, error=str(invalid)
            ), 400
        return render_template("catalog/demand.html", rows=rows, start=start, end=end)

    return blueprint
