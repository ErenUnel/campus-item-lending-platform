import os
from contextlib import contextmanager
from functools import partial

from flask import Flask, render_template
from psycopg import OperationalError
from werkzeug.exceptions import HTTPException

from csrf import csrf_token
from db import DatabaseNotConfigured, transaction
from repositories.loan_notifications import write_loan_notification
from repositories.loans import LoanRepository
from routes.loans import create_loan_blueprint, read_session_account_id
from services.loans import LoanService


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
    )
    if config is not None:
        app.config.update(config)
    app.add_template_global(csrf_token)

    @contextmanager
    def loan_transaction():
        with open_transaction(app.config["DATABASE_URL"]) as connection:
            yield LoanRepository(connection), partial(notification_writer, connection)

    service = LoanService(loan_transaction)
    app.register_blueprint(create_loan_blueprint(service, account_id_reader))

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

    return app
