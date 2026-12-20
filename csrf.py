import secrets

from flask import abort, request, session


_SESSION_KEY = "csrf_token"


def csrf_token():
    token = session.get(_SESSION_KEY)
    if token is None:
        token = secrets.token_urlsafe(32)
        session[_SESSION_KEY] = token
    return token


def validate_csrf_token(received=None):
    expected = session.get(_SESSION_KEY)
    if received is None:
        received = request.form.get("csrf_token", "")
    if not expected or not secrets.compare_digest(expected.encode(), received.encode()):
        abort(403, description="This form could not be verified. Reopen the page and try again.")
