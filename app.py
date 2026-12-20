import os
from contextlib import contextmanager
from functools import partial

from flask import Flask, render_template
from psycopg import OperationalError
from werkzeug.exceptions import HTTPException

from csrf import csrf_token
from db import DatabaseNotConfigured, transaction
from repositories.availability import AvailabilityRepository
from repositories.borrow_requests import BorrowRequestRepository
from repositories.loan_notifications import write_loan_notification
from repositories.accounts import AccountRepository
from repositories.loans import LoanRepository
from repositories.notifications import NotificationRepository
from repositories.reviews import ReviewRepository
from routes.mobile import create_mobile_blueprint
from routes.accounts import create_account_blueprint
from routes.loans import create_loan_blueprint, read_session_account_id
from routes.availability import create_availability_blueprint
from routes.borrow_requests import create_borrow_request_blueprint
from routes.notifications import create_notification_blueprint, create_unread_count_reader
from routes.reviews import create_review_blueprint
from services.accounts import AccountService
from services.loans import LoanService
from services.mailer import create_code_sender
from services.availability import (
    AvailabilityService,
    format_dt,
    format_dt_range,
    format_overdue_minutes,
    to_istanbul_date,
    to_istanbul_time,
)
from services.borrow_requests import BorrowRequestService
from services.notifications import NotificationService
from services.reviews import ReviewService

from repositories.catalog import CatalogRepository
from routes.catalog import create_catalog_blueprint
from services.catalog import CatalogService


def create_app(
    config=None,
    *,
    account_id_reader=read_session_account_id,
    notification_writer=write_loan_notification,
    open_transaction=transaction,
):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE_URL=os.getenv("DATABASE_URL"),
        SECRET_KEY=os.getenv("SECRET_KEY"),
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_HTTPONLY=True,
        # NFR-02: larger bodies are refused with 413. The largest form is a listing with a
        # 10,000-character description; URL-encoded, one character can take up to 12 bytes.
        MAX_CONTENT_LENGTH=256 * 1024,
        # Registration codes (services/mailer.py); without SMTP_HOST they are printed instead.
        SMTP_HOST=os.getenv("SMTP_HOST"),
        SMTP_PORT=os.getenv("SMTP_PORT"),
        SMTP_USE_SSL=os.getenv("SMTP_USE_SSL"),
        SMTP_USERNAME=os.getenv("SMTP_USERNAME"),
        SMTP_PASSWORD=os.getenv("SMTP_PASSWORD"),
        MAIL_FROM=os.getenv("MAIL_FROM"),
    )
    if config is not None:
        app.config.update(config)
    app.add_template_global(csrf_token)

    # NFR-02: browser-side protection on every response. The pages use no inline scripts or
    # styles and load nothing from other sites, so the policy only allows this origin.
    @app.after_request
    def security_headers(response):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
        )
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        return response
    app.add_template_filter(format_dt, "format_dt")
    app.add_template_global(format_dt_range, "format_dt_range")
    app.add_template_filter(format_overdue_minutes, "format_overdue_minutes")
    app.add_template_filter(to_istanbul_date, "to_istanbul_date")
    app.add_template_filter(to_istanbul_time, "to_istanbul_time")

    @contextmanager
    def loan_transaction():
        with open_transaction(app.config["DATABASE_URL"]) as connection:
            yield LoanRepository(connection), partial(notification_writer, connection)

    @contextmanager
    def account_transaction():
        with open_transaction(app.config["DATABASE_URL"]) as connection:
            yield AccountRepository(connection), NotificationRepository(connection)

    # Registered first: it loads the signed-in account before every request.
    account_service = AccountService(account_transaction, create_code_sender(app.config))
    app.register_blueprint(create_account_blueprint(account_service, account_id_reader))

    service = LoanService(loan_transaction)
    app.register_blueprint(create_loan_blueprint(service, account_id_reader))

    def repository_transaction(repository_class):
        @contextmanager
        def open_repository():
            with open_transaction(app.config["DATABASE_URL"]) as connection:
                yield repository_class(connection)

        return open_repository

    review_service = ReviewService(repository_transaction(ReviewRepository))
    app.register_blueprint(create_review_blueprint(review_service, account_id_reader))

    notification_service = NotificationService(repository_transaction(NotificationRepository))
    app.register_blueprint(create_notification_blueprint(notification_service, account_id_reader))
    app.add_template_global(
        create_unread_count_reader(notification_service, account_id_reader),
        "unread_notification_count",
    )

    # Availability windows and the date search (FR-05, Q-03).
    availability_service = AvailabilityService(repository_transaction(AvailabilityRepository))
    app.register_blueprint(create_availability_blueprint(availability_service, account_id_reader))

    # Borrow requests (FR-06). Accepting a request opens the loan and notifies the borrower in
    # the same transaction, so the three repositories share one connection.
    @contextmanager
    def request_transaction():
        with open_transaction(app.config["DATABASE_URL"]) as connection:
            yield (
                BorrowRequestRepository(connection),
                LoanRepository(connection),
                NotificationRepository(connection),
            )

    catalog_service = CatalogService(repository_transaction(CatalogRepository))
    request_service = BorrowRequestService(request_transaction)
    app.register_blueprint(
        create_borrow_request_blueprint(request_service, availability_service, account_id_reader)
    )
    app.register_blueprint(
        create_mobile_blueprint(
            account_service, availability_service, request_service, catalog_service,
            service, review_service, notification_service,
        )
    )

    @app.errorhandler(DatabaseNotConfigured)
    @app.errorhandler(OperationalError)
    def database_unavailable(_error):
        return render_template(
            "error.html", title="Service unavailable", message="Database is unavailable."
        ), 503

    @app.errorhandler(HTTPException)
    def http_error(error):
        response = error.get_response()
        response.set_data(render_template("error.html", title=error.name, message=error.description))
        return response

    app.register_blueprint(create_catalog_blueprint(catalog_service, account_id_reader))
    app.add_template_global(app.view_functions.__contains__, "catalog_has_endpoint")

    return app
