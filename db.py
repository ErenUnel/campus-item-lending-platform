from contextlib import contextmanager

import psycopg
from psycopg import IsolationLevel


class DatabaseNotConfigured(RuntimeError):
    pass


@contextmanager
def transaction(database_url):
    if not database_url:
        raise DatabaseNotConfigured("Set DATABASE_URL before connecting to PostgreSQL.")

    with psycopg.connect(database_url, connect_timeout=5) as connection:
        connection.isolation_level = IsolationLevel.READ_COMMITTED
        yield connection
