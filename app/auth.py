"""Email + password accounts with a signed session cookie."""
import re
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
from flask import current_app, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db

COOKIE_NAME = "rankseo_session"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_DUMMY_HASH = generate_password_hash("not-a-real-password")

_failures = defaultdict(list)
_lock = threading.Lock()
LIMIT, WINDOW = 8, 15 * 60


def client_ip():
    if current_app.config.get("TRUST_CF_HEADER"):
        cf = request.headers.get("CF-Connecting-IP")
        if cf:
            return cf
    return request.remote_addr or "unknown"


def too_many_attempts(key):
    now = time.time()
    with _lock:
        _failures[key] = [t for t in _failures[key] if now - t < WINDOW]
        return len(_failures[key]) >= LIMIT


def record_failure(key):
    with _lock:
        _failures[key].append(time.time())


def clear_failures(key):
    with _lock:
        _failures.pop(key, None)


def reset_rate_limits():  # used by tests
    with _lock:
        _failures.clear()


def validate_credentials(email, password, name=None):
    errors = {}
    if not isinstance(email, str) or not EMAIL_RE.match(email.strip()) or len(email) > 254:
        errors["email"] = "Enter a valid email address."
    if not isinstance(password, str) or not (8 <= len(password) <= 128):
        errors["password"] = "Use a password between 8 and 128 characters."
    if name is not None and (not isinstance(name, str) or len(name.strip()) > 80):
        errors["name"] = "Keep your name under 80 characters."
    return errors


def hash_password(password):
    return generate_password_hash(password)


def verify_password(stored_hash, password):
    return check_password_hash(stored_hash or _DUMMY_HASH, password)


def issue_cookie(response, user_id):
    cfg = current_app.config
    days = cfg["SESSION_DAYS"]
    now = datetime.now(timezone.utc)
    token = jwt.encode({"sub": str(user_id), "iat": now, "exp": now + timedelta(days=days)},
                       cfg["SECRET_KEY"], algorithm="HS256")
    response.set_cookie(COOKIE_NAME, token, max_age=days * 86400, httponly=True,
                        secure=cfg["COOKIE_SECURE"], samesite="Lax", path="/")
    return response


def clear_cookie(response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


def current_user():
    if "user" in g:
        return g.user
    g.user = None
    token = request.cookies.get(COOKIE_NAME)
    if token:
        try:
            payload = jwt.decode(token, current_app.config["SECRET_KEY"], algorithms=["HS256"])
            row = get_db().execute("SELECT id, email, name FROM users WHERE id = ?", (int(payload["sub"]),)).fetchone()
            g.user = dict(row) if row else None
        except (jwt.PyJWTError, ValueError, KeyError):
            g.user = None
    return g.user


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            return jsonify(error="Sign in to continue."), 401
        return view(*args, **kwargs)
    return wrapper
