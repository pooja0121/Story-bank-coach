"""Authentication helpers: PBKDF2 passwords and opaque, hashed sessions."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from datetime import datetime, timedelta, timezone

from . import db

ITERATIONS = 310_000
SESSION_DAYS = 7
_attempts = {}
_attempt_lock = threading.Lock()
_dummy_salt = secrets.token_bytes(32)
_dummy_hash = hashlib.pbkdf2_hmac("sha256", b"not-a-password", _dummy_salt, ITERATIONS)


def validate_registration(name, email, password, confirm_password):
    name = (name or "").strip()
    email = (email or "").strip()
    if not name:
        raise ValueError("Please enter your name.")
    if len(name) > 120:
        raise ValueError("Name must be 120 characters or fewer.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("Enter a valid email address.")
    if len(email) > 254:
        raise ValueError("Email address is too long.")
    if len(password or "") < 8 or not re.search(r"[A-Za-z]", password or "") or not re.search(r"\d", password or ""):
        raise ValueError("Password must be at least 8 characters and include a letter and a number.")
    if password != confirm_password:
        raise ValueError("Passwords do not match.")
    return name, email.lower()


def _password(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS).hex()


def register(name, email, password, confirm_password):
    name, email = validate_registration(name, email, password, confirm_password)
    salt = secrets.token_bytes(32).hex()
    digest = _password(password, salt)
    try:
        uid = db.create_account(name, email, digest, salt)
    except sqlite3.IntegrityError:
        raise ValueError("An account with that email already exists.") from None
    return _new_session(uid, name, email)


def _new_session(uid, name, email):
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires = (datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=SESSION_DAYS)).isoformat(timespec="microseconds")
    with closing(db._c()) as c:
        c.execute("DELETE FROM auth_sessions WHERE expires_at<=?", (db.now(),))
        c.execute("INSERT INTO auth_sessions(token_hash,user_id,expires_at) VALUES(?,?,?)", (token_hash, uid, expires))
        c.commit()
    return {"token": token, "user": {"id": uid, "name": name, "email": email}}


def login(email, password):
    email = (email or "").strip().lower()
    now = time.monotonic()
    with _attempt_lock:
        recent = deque(t for t in _attempts.get(email, ()) if now - t < 600)
        if len(recent) >= 5:
            _attempts[email] = recent
            raise PermissionError("Too many failed attempts. Please wait 10 minutes and try again.")
        _attempts[email] = recent
    with closing(db._c()) as c:
        row = c.execute("SELECT id,name,email,password_hash,salt FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
    if row:
        expected = _password(password or "", row["salt"])
        valid = hmac.compare_digest(expected, row["password_hash"])
    else:
        actual = hashlib.pbkdf2_hmac("sha256", (password or "").encode("utf-8"), _dummy_salt, ITERATIONS)
        valid = hmac.compare_digest(actual, _dummy_hash)
    if not row or not valid:
        with _attempt_lock:
            recent = deque(t for t in _attempts.get(email, ()) if now - t < 600)
            recent.append(now)
            _attempts[email] = recent
        raise ValueError("Incorrect email or password.")
    with _attempt_lock:
        _attempts.pop(email, None)
    return _new_session(row["id"], row["name"], row["email"])


def user_from_token(token):
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with closing(db._c()) as c:
        row = c.execute(
            "SELECT u.id,u.name,u.email FROM auth_sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=? AND s.expires_at>?",
            (token_hash, db.now()),
        ).fetchone()
        if not row:
            c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash,))
            c.commit()
    return dict(row) if row else None


def logout(token):
    if token:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with closing(db._c()) as c:
            c.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash,))
            c.commit()
