"""Mobile API. Uses the same signed session and service transactions as the Jinja UI."""
import re
from datetime import date, datetime

from flask import Blueprint, abort, g, request, session
from psycopg import Error as DatabaseError
from psycopg.errors import DeadlockDetected, SerializationFailure
from werkzeug.exceptions import HTTPException

from csrf import csrf_token, validate_csrf_token
from db import DatabaseNotConfigured
from routes.accounts import sign_in, remember_pending_registration, _pending_registration_id
from services.accounts import AccountError, AccountValidationError, RegistrationNotFound
from services.availability import AvailabilityError, AvailabilityValidationError, ISTANBUL
from services.catalog import CatalogError, InvalidItem, PRICE_EXAMPLES, rental_price
from services.loans import LoanError, available_loan_actions
from services.notifications import NotificationError
from services.reviews import ReviewError, ReviewValidationError
from services.availability import to_istanbul_date, to_istanbul_time
from services.borrow_requests import RequestError, RequestValidationError


def _period(start, end):
    return {
        "start_date": to_istanbul_date(start), "start_time": to_istanbul_time(start),
        "end_date": to_istanbul_date(end), "end_time": to_istanbul_time(end),
    }


def _fields(*names):
    body = _form()
    if any(k not in body for k in names):
        abort(400, description="Eksik veya hatalı alan.")
    return {k: body[k] for k in names}


_ID = "int(min=1,max=9223372036854775807)"


def _json(value):
    # JavaScript cannot exactly represent all BIGINTs. Flask handles Decimal as strings.
    if isinstance(value, dict):
        return {key: str(v) if key.endswith("_id") and v is not None else _json(v)
                for key, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(v) for v in value]
    if isinstance(value, datetime) and value.tzinfo:
        value = value.astimezone(ISTANBUL)
    return value.isoformat() if isinstance(value, date) else value


def _actor():
    return g.current_account["account_id"]


def _page():
    return request.args.get("page", 1, type=int)


def _form():
    data = request.get_json()
    if not isinstance(data, dict) or any(not isinstance(v, str) or "\x00" in v for v in data.values()):
        abort(400, description="Geçersiz form.")
    return data


def create_mobile_blueprint(accounts, availability, requests, catalog, loans, reviews, notifications):
    api = Blueprint("mobile", __name__, url_prefix="/api/v1")

    @api.before_request
    def authorize():
        public = {"mobile.login", "mobile.state", "mobile.register", "mobile.verify",
                  "mobile.resend", "mobile.pending_email", "mobile.logout"}
        if request.endpoint not in public and not g.current_account:
            abort(401, description="Lütfen tekrar giriş yap.")
        if request.method == "POST":
            validate_csrf_token(request.headers.get("X-CSRF-Token", ""))

    @api.after_request
    def private(response):
        response.cache_control.no_store = True
        return response

    @api.errorhandler(HTTPException)
    def http_error(error):
        return {"error": error.description}, error.code

    @api.errorhandler(DatabaseNotConfigured)
    @api.errorhandler(DatabaseError)
    def database_error(error):
        if isinstance(error, (DeadlockDetected, SerializationFailure)):
            return {"error": "Başka bir işlem gerçekleşti. Tekrar dene."}, 409
        return {"error": "Veritabanına ulaşılamıyor."}, 503

    @api.errorhandler(RequestValidationError)
    def invalid_request(error):
        return {"error": str(error)}, 400

    @api.errorhandler(InvalidItem)
    @api.errorhandler(ReviewValidationError)
    @api.errorhandler(AvailabilityValidationError)
    @api.errorhandler(AccountValidationError)
    def validation(error):
        return {"error": " ".join(error.errors.values()), "fields": error.errors}, 400

    @api.errorhandler(CatalogError)
    def catalog_error(error):
        return {"error": str(error)}, error.status

    @api.errorhandler(RegistrationNotFound)
    def expired(_error):
        session.pop("pending_registration_id", None)
        return {"error": "Kayıt bulunamadı. Yeniden kayıt ol."}, 410

    @api.errorhandler(AccountError)
    @api.errorhandler(AvailabilityError)
    @api.errorhandler(LoanError)
    @api.errorhandler(ReviewError)
    @api.errorhandler(NotificationError)
    @api.errorhandler(RequestError)
    def request_error(error):
        return {"error": str(error)}, {"not_found": 404, "forbidden": 403, "conflict": 409}[error.code]

    @api.get("/session")
    def state():
        user = g.current_account
        return _json({"csrf": csrf_token(), "name": user["full_name"] if user else None,
                      "account_id": _actor() if user else None,
                      "role": user["role"] if user else None,
                      "pending": _pending_registration_id() is not None})

    def pending():
        pending_id = _pending_registration_id()
        if not pending_id or g.current_account:
            raise RegistrationNotFound()
        return pending_id

    @api.post("/register")
    def register():
        if g.current_account:
            abort(409)
        remember_pending_registration(accounts.start_registration(_form()))
        return state()

    @api.get("/verify")
    def pending_email():
        return {"email": accounts.get_pending_email(pending())}

    @api.post("/verify")
    def verify():
        return signed_in(accounts.confirm_registration(pending(), _fields("code")))

    @api.post("/verify/resend")
    def resend():
        accounts.resend_code(pending())
        return state()

    @api.post("/login")
    def login():
        try:
            kind, account_id = accounts.authenticate(_fields("email", "password"))
        except AccountValidationError:
            return {"error": "E-posta veya şifre hatalı."}, 401
        if kind != "account":
            remember_pending_registration(account_id)
            g.current_account = None
            return state()

        return signed_in(account_id)

    def signed_in(account_id):
        user = accounts.current_account(account_id)
        if not user:
            abort(401)
        sign_in(account_id)
        g.current_account = user
        return state()

    @api.post("/logout")
    def logout():
        session.clear()
        g.current_account = None
        return state()

    @api.get("/availability")
    def search():
        result = availability.search(g.current_account["account_id"], request.args)
        if result["errors"] or result["results"] is None:
            return {"error": next(iter(result["errors"].values()), "Tarih ve saat seç.")}, 400
        return {
            "categories": _json(result["categories"]),
            "items": [
                {
                    "item_id": str(row["item_id"]), "title": row["title"],
                    "owner": row["owner_name"], "owner_id": str(row["owner_id"]), "category": row["category_name"],
                    "location": row["pickup_location"], "condition": row["condition"],
                    "price": row["slot_price"], "full": row["is_full_match"],
                    "window": _period(row["window_start_at"], row["window_end_at"]),
                    **_period(row["slot_start_at"], row["slot_end_at"]),
                }
                for row in result["results"]
            ],
            "total": result["match_count"],
            "page": result["page"],
            "has_next": result["page"] < result["page_count"],
        }

    @api.post("/requests")
    def submit():
        form = _fields("item_id", "start_date", "start_time", "end_date", "end_time", "expected_price")
        if not re.fullmatch(r"free|[0-9]{1,18}(\.[0-9]{1,2})?", form["expected_price"]):
            abort(400, description="Geçersiz fiyat.")
        return {"title": requests.submit(g.current_account["account_id"], form)}, 201

    @api.get("/requests")
    def request_list():
        page = requests.list_page(
            _actor(), request.args.get("direction", "outgoing"), _page()
        )
        return {
            "items": [
                {
                    "request_id": str(row["request_id"]), "title": row["item_title"],
                    "party_id": str(row["other_party_id"]), "conflict": row["has_conflict"],
                    "loan_id": str(row["loan_id"]) if row["loan_id"] else None,
                    "item_id": str(row["item_id"]), "created_at": _json(row["created_at"]),
                    "owner": row["other_party_name"], "price": row["total_price"],
                    "status": row["status"], "expired": row["is_expired"],
                    # Bulk rental: members of a request group are decided or withdrawn together.
                    "group_id": str(row["group_id"]) if row["group_id"] is not None else None,
                    "group_size": row["group_size"], "group_total": row["group_total"],
                    "group_conflict": row["group_has_conflict"], "group_start": row["is_group_start"],
                    **_period(row["start_at"], row["end_at"]),
                }
                for row in page["items"]
            ],
            "page": page["page"], "has_next": page["has_next"],
        }

    @api.post("/requests/<int(min=1,max=9223372036854775807):request_id>/withdraw")
    def withdraw(request_id):
        requests.withdraw(request_id, g.current_account["account_id"])
        return {"withdrawn": True}

    _account_routes(api, accounts)
    _catalog_routes(api, catalog, availability)
    _loan_routes(api, requests, loans, reviews, notifications)
    return api


def _account_routes(api, accounts):
    @api.get("/account")
    def account():
        return _json(accounts.get_profile(_actor()))

    @api.post("/account/edit")
    def profile():
        accounts.update_profile(_actor(), _form())
        return {"ok": True}

    @api.post("/account/close")
    def close():
        accounts.close_account(_actor(), _fields("password"))
        session.clear()
        return {"ok": True}

    @api.get("/account/history")
    def history():
        return _json({"items": accounts.get_loan_history(_actor())})

    @api.get("/admin/accounts")
    def users():
        status, rows = accounts.list_accounts(_actor(), request.args.get("status"))
        return _json({"status": status, "items": rows})

    @api.post(f"/admin/accounts/<{_ID}:uid>/status")
    def change_status(uid):
        action = _fields("action")["action"]
        if action not in ("activate", "deactivate"):
            abort(400)
        accounts.set_account_status(_actor(), uid, action == "activate")
        return {"ok": True}

    @api.post(f"/admin/accounts/<{_ID}:uid>/delete")
    def delete_user(uid):
        accounts.delete_account(_actor(), uid)
        return {"ok": True}


def _catalog_routes(api, catalog, availability):
    item_path = f"/items/<{_ID}:item_id>"
    windows = item_path + "/availability"
    period_path = windows + f"/<{_ID}:period_id>"

    @api.get("/categories")
    def categories():
        return _json({"items": catalog.category_overview(_actor())})

    @api.get("/items")
    @api.get("/items/mine")
    def items():
        args = request.args
        page = _page()
        if not 1 <= page <= 2**31 - 1:
            abort(400)
        rows, more, total, options, _role = catalog.browse(
            _actor(), args.get("category", ""), args.get("q", ""), page,
            condition=args.get("condition", ""), sort=args.get("sort", ""),
            price=args.get("price", ""), max_price=args.get("max_price", ""),
            own=request.path.endswith("/mine"),
        )
        return _json({"items": rows, "has_next": more, "page": page,
                      "total": total, "categories": options})

    @api.get(item_path)
    def detail(item_id):
        item, owner, admin, visible = catalog.item_detail(_actor(), item_id)
        examples = [rental_price(item["hourly_price"], item["daily_price"], hours)
                    for _, hours in PRICE_EXAMPLES]
        return _json(dict(item, owner=owner, admin=admin, visible=visible, examples=examples))

    @api.get("/items/new")
    @api.get(item_path + "/edit")
    def item_form(item_id=None):
        item, categories = catalog.item_form(_actor(), item_id)
        return _json({"item": item, "categories": categories})

    @api.post("/items")
    @api.post(item_path + "/edit")
    def save_item(item_id=None):
        return _json({"item_id": catalog.save_item(_actor(), item_id, _form())})

    @api.post(item_path + "/list")
    def publish(item_id):
        catalog.relist_item(_actor(), item_id)
        return {"ok": True}

    @api.post(item_path + "/unlist")
    @api.post("/admin" + item_path + "/unlist")
    def unlist(item_id):
        catalog.unlist_item(_actor(), item_id, admin=request.path.startswith("/api/v1/admin/"))
        return {"ok": True}

    @api.post(item_path + "/delete")
    def remove(item_id):
        deleted, _rejected = catalog.remove_item(_actor(), item_id)
        return {"deleted": deleted}

    @api.get("/availability/mine")
    def my_windows():
        return _json(availability.list_my_items(_actor(), _page()))

    @api.get(windows)
    def window_list(item_id):
        data = availability.get_item_availability(item_id, _actor())
        return _json({k: data[k] for k in ("item", "periods", "bookings", "today")})

    @api.post(windows)
    def add_window(item_id):
        availability.add_period(item_id, _actor(), _form())
        return {"ok": True}

    @api.post(windows + "/bulk")
    def add_daily(item_id):
        return {"count": len(availability.add_daily_periods(item_id, _actor(), _form()))}

    @api.post(period_path + "/edit")
    def edit_window(item_id, period_id):
        availability.update_period(item_id, period_id, _actor(), _form())
        return {"ok": True}

    @api.post(period_path + "/delete")
    def remove_window(item_id, period_id):
        availability.delete_period(item_id, period_id, _actor())
        return {"ok": True}

    @api.get("/admin/categories")
    def admin_categories():
        return _json({"items": catalog.category_list(_actor(), admin=True)})

    @api.post("/admin/categories")
    @api.post(f"/admin/categories/<{_ID}:cid>/edit")
    def save_category(cid=None):
        catalog.save_category(_actor(), cid, _fields("name", "is_active"))
        return {"ok": True}

    @api.post(f"/admin/categories/<{_ID}:cid>/delete")
    def delete_category(cid):
        catalog.delete_category(_actor(), cid)
        return {"ok": True}

    @api.get("/admin/category-demand")
    def demand():
        rows = catalog.demand(_actor(), request.args.get("start_date"), request.args.get("end_date"))
        return _json({"items": rows or []})


def _loan_routes(api, requests, loans, reviews, notifications):
    loan_path = f"/loans/<{_ID}:loan_id>"
    notice_path = f"/notifications/<{_ID}:nid>"

    @api.post(f"/requests/<{_ID}:rid>/accept")
    def accept(rid):
        loan_id, rejected = requests.accept(rid, _actor())
        return _json({"loan_id": loan_id, "rejected": rejected})

    @api.post(f"/requests/<{_ID}:rid>/reject")
    def reject(rid):
        requests.reject(rid, _actor())
        return {"ok": True}

    # Bulk rental: the same group transactions as the web routes /requests/groups/<id>/...
    group_path = f"/requests/groups/<{_ID}:gid>"

    @api.post(group_path + "/accept")
    def accept_group(gid):
        loan_ids, rejected = requests.accept_group(gid, _actor())
        return {"loan_ids": [str(loan_id) for loan_id in loan_ids], "members": len(loan_ids),
                "rejected": rejected}

    @api.post(group_path + "/reject")
    def reject_group(gid):
        return {"members": requests.reject_group(gid, _actor())}

    @api.post(group_path + "/withdraw")
    def withdraw_group(gid):
        return {"members": requests.withdraw_group(gid, _actor())}

    @api.get("/loans/overdue")
    def overdue():
        return _json({"items": loans.list_overdue(_actor())})

    @api.get(loan_path)
    def timeline(loan_id):
        loan = loans.get_timeline(loan_id, _actor())
        return _json(dict(loan, actions=available_loan_actions(loan, _actor())))

    @api.post(loan_path + '/<any(pickup,cancel,"report-return","confirm-return"):action>')
    def transition(loan_id, action):
        loans.transition(loan_id, _actor(), action)
        return {"ok": True}

    @api.get(loan_path + "/reviews")
    def loan_reviews(loan_id):
        return _json(reviews.get_loan_reviews(loan_id, _actor()))

    @api.post(loan_path + "/reviews")
    def add_review(loan_id):
        reviews.create_review(loan_id, _actor(), _form())
        return {"ok": True}

    @api.post(f"/reviews/<{_ID}:rid>/edit")
    def edit_review(rid):
        reviews.update_review(rid, _actor(), _form())
        return {"ok": True}

    @api.post(f"/reviews/<{_ID}:rid>/delete")
    def remove_review(rid):
        reviews.delete_own_review(rid, _actor())
        return {"ok": True}

    @api.post(f"/admin/reviews/<{_ID}:rid>/delete")
    def moderate(rid):
        reviews.admin_delete_review(rid, _actor())
        return {"ok": True}

    @api.get(f"/accounts/<{_ID}:uid>/ratings")
    def ratings(uid):
        return _json(reviews.get_profile(uid, _actor()))

    @api.get("/notifications")
    def inbox():
        return _json(notifications.list_page(_actor(), _page()))

    @api.get("/notifications/count")
    def count():
        return {"unread": notifications.unread_count(_actor())}

    @api.post(notice_path + "/read")
    @api.post(notice_path + "/open")
    def mark_read(nid):
        return _json({"loan_id": notifications.mark_read(nid, _actor())})

    @api.post("/notifications/read-all")
    def mark_all():
        notifications.mark_all_read(_actor())
        return {"ok": True}

    @api.post(notice_path + "/delete")
    def delete_notice(nid):
        notifications.delete(nid, _actor())
        return {"ok": True}
