"""Shared config, database, login tokens and rate limiting."""
import hashlib
import hmac
import os
import threading
import time
from functools import wraps

import psycopg2
from flask import g, jsonify, request
from itsdangerous import BadSignature, URLSafeTimedSerializer

ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if os.path.exists(ENV_FILE):
    with open(ENV_FILE, encoding="utf-8-sig") as f:
        for line in f:
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if len(SECRET_KEY) < 32:
    raise RuntimeError("Set SECRET_KEY (32+ random characters) in backend/.env, see .env.example")

TOKEN_MAX_AGE = 7 * 24 * 3600
_serializer = URLSafeTimedSerializer(SECRET_KEY, salt="login")


def connect_db():
    return psycopg2.connect(
        dbname=os.environ.get("DB_NAME", "projectH"),
        user=os.environ.get("DB_USER", "postgres"),
        password=os.environ.get("DB_PASSWORD", ""),
        host=os.environ.get("DB_HOST", "localhost"),
        port=os.environ.get("DB_PORT", "5432"),
    )


def _fingerprint(password_hash):
    # Ties a token to the current password, so a password reset logs out old tokens.
    return hmac.new(SECRET_KEY.encode(), password_hash.encode(), hashlib.sha256).hexdigest()[:16]


def make_token(account_id, password_hash):
    return _serializer.dumps([account_id, _fingerprint(password_hash)])


def _account_from_token():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        account_id, fingerprint = _serializer.loads(header[7:], max_age=TOKEN_MAX_AGE)
    except BadSignature:  # also covers expired tokens
        return None
    conn = connect_db()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT password_hash FROM account_tbl WHERE account_id = %s", (account_id,))
            row = cursor.fetchone()
    finally:
        conn.close()
    if not row or not hmac.compare_digest(fingerprint, _fingerprint(row[0])):
        return None
    return account_id


def require_auth(view):
    """Sets g.account_id from the token. Never trust an account_id sent in the body."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        g.account_id = _account_from_token()
        if g.account_id is None:
            return jsonify({"success": False, "message": "Please log in again"}), 401
        return view(*args, **kwargs)
    return wrapper


# shortcut: in-memory, so per process and reset on restart; use Redis if you run several workers.
_hits = {}
_lock = threading.Lock()


def allow(key, limit, window):
    now = time.monotonic()
    with _lock:
        recent = [t for t in _hits.get(key, []) if now - t < window]
        ok = len(recent) < limit
        if ok:
            recent.append(now)
        _hits[key] = recent
    return ok


def rate_limit(limit, window):
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not allow((view.__name__, request.remote_addr), limit, window):
                return jsonify({"success": False, "message": "Too many requests, try again later",
                                "error": "Too many requests, try again later"}), 429
            return view(*args, **kwargs)
        return wrapper
    return decorator


def json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}
