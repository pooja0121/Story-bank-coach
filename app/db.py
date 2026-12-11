"""SQLite schema and helpers, including request-scoped tenant isolation."""
import hashlib
import os
import re
import secrets
import sqlite3
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime, timezone

DEFAULT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "app.db")
_user_id = ContextVar("story_bank_user_id", default=1)
OWNED_TABLES = {
    "user_profile", "sessions", "stages", "stories", "feedback",
    "learned_rules", "audit_log", "messages", "prep",
}
TABLES = ["user_profile", "sessions", "stages", "stories", "feedback", "learned_rules",
          "audit_log", "messages", "prep"]


def path():
    return os.getenv("STORY_DB", DEFAULT)


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="microseconds")


def current_user_id():
    return _user_id.get()


def set_user_id(uid):
    return _user_id.set(uid)


def reset_user_id(token):
    _user_id.reset(token)


SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL, salt TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS auth_sessions(token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_profile(id INTEGER PRIMARY KEY, user_id INTEGER UNIQUE, name TEXT, target_role TEXT, seniority TEXT, deadline TEXT,
  time_per_day TEXT, style_pref TEXT, cv_text TEXT, strengths TEXT, gaps TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, started_at TEXT, ended_at TEXT,
  summary TEXT, avg_rating REAL, clarifying_questions INTEGER DEFAULT 0, avg_response_len REAL);
CREATE TABLE IF NOT EXISTS stages(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, session_id INTEGER, idx INTEGER, name TEXT, status TEXT, output_json TEXT);
CREATE TABLE IF NOT EXISTS stories(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, session_id INTEGER, title TEXT, hook TEXT,
  situation TEXT, task TEXT, action TEXT, result TEXT, lesson TEXT, raw_text TEXT, competencies_json TEXT, score REAL, retired INTEGER DEFAULT 0, polished TEXT);
CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, session_id INTEGER, stage_id INTEGER, rating INTEGER, tag TEXT, text TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS learned_rules(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, rule TEXT, evidence_count INTEGER, confidence REAL,
  source_feedback_ids TEXT, active INTEGER DEFAULT 1, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, ts TEXT, tool TEXT, args_json TEXT, result_summary TEXT, confirmed INTEGER);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, session_id INTEGER, stage_idx INTEGER, role TEXT, content TEXT, meta TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS prep(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, payload TEXT, created_at TEXT);
"""


def _c():
    p = path()
    os.makedirs(os.path.dirname(os.path.abspath(p)), exist_ok=True)
    c = sqlite3.connect(p)
    c.row_factory = sqlite3.Row
    return c


def _columns(c, table):
    return {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}


def init():
    with closing(_c()) as c:
        c.executescript(SCHEMA)
        additions = {
            "user_profile": {"user_id": "INTEGER"},
            "sessions": {"user_id": "INTEGER"},
            "stages": {"user_id": "INTEGER"},
            "stories": {"user_id": "INTEGER", "polished": "TEXT"},
            "feedback": {"user_id": "INTEGER"},
            "learned_rules": {"user_id": "INTEGER"},
            "audit_log": {"user_id": "INTEGER"},
            "messages": {"user_id": "INTEGER"},
            "prep": {"user_id": "INTEGER"},
        }
        for table, cols in additions.items():
            present = _columns(c, table)
            for name, kind in cols.items():
                if name not in present:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")

        # Older databases had a singleton profile and no account table. Keep that
        # data under a non-login demo account rather than exposing it to registrants.
        if not c.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            salt = secrets.token_bytes(32)
            digest = hashlib.pbkdf2_hmac("sha256", secrets.token_bytes(32), salt, 200_000).hex()
            c.execute("INSERT INTO users(id,name,email,password_hash,salt,created_at) VALUES(1,'Demo','demo@example.com',?,?,?)",
                      (digest, salt.hex(), now()))
        demo_id = c.execute("SELECT id FROM users WHERE email=? COLLATE NOCASE", ("demo@example.com",)).fetchone()
        if demo_id:
            demo_id = demo_id["id"]
        else:
            demo_id = c.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()["id"]

        if not c.execute("SELECT 1 FROM user_profile WHERE id=1").fetchone():
            c.execute("INSERT INTO user_profile(id,user_id,name,updated_at) VALUES(1,?,'Demo',?)", (demo_id, now()))
        for table in TABLES:
            c.execute(f"UPDATE {table} SET user_id=? WHERE user_id IS NULL", (demo_id,))
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_profile_user ON user_profile(user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_stories_user ON stories(user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_rules_user ON learned_rules(user_id)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_auth_sessions_expiry ON auth_sessions(expires_at)")
        c.commit()


def _scope_sql(sql, args, is_insert=False):
    uid = current_user_id()
    if uid is None:
        return sql, tuple(args)
    match = re.search(r"\b(?:FROM|UPDATE|INTO|DELETE\s+FROM)\s+([a-z_]+)\b", sql, re.I)
    if not match:
        return sql, tuple(args)
    table = match.group(1).lower()
    if table not in OWNED_TABLES:
        return sql, tuple(args)
    if is_insert:
        cols = re.search(r"\bINSERT\s+INTO\s+[a-z_]+\s*\(([^)]*)\)\s*VALUES\s*\(", sql, re.I)
        if cols and re.search(r"\buser_id\b", cols.group(1), re.I):
            names = [name.strip().lower() for name in cols.group(1).split(",")]
            index = names.index("user_id")
            values = re.search(r"\bVALUES\s*\(([^)]*)\)", sql, re.I)
            expressions = [value.strip() for value in values.group(1).split(",")]
            if expressions[index] != "?" or len(args) <= index or args[index] != uid:
                raise PermissionError("Cannot write data for another user")
            return sql, tuple(args)
        if cols:
            start = cols.end(1)
            sql = sql[:start] + ", user_id" + sql[start:]
            values = re.search(r"\bVALUES\s*\(", sql, re.I)
            close = sql.find(")", values.end())
            sql = sql[:close] + ",?" + sql[close:]
            return sql, tuple(args) + (uid,)
        return sql, tuple(args)

    if re.match(r"\s*SELECT\b", sql, re.I):
        end = re.search(r"\b(ORDER\s+BY|GROUP\s+BY|LIMIT|OFFSET)\b", sql, re.I)
        pos = end.start() if end else len(sql)
        where = re.search(r"\bWHERE\b", sql[:pos], re.I)
        clause = " AND user_id=?" if where else " WHERE user_id=?"
        sql = sql[:pos].rstrip() + clause + " " + sql[pos:].lstrip()
        return sql, tuple(args) + (uid,)
    if re.match(r"\s*(UPDATE|DELETE)\b", sql, re.I):
        sql = sql.rstrip().rstrip(";")
        sql += " AND user_id=?" if re.search(r"\bWHERE\b", sql, re.I) else " WHERE user_id=?"
        return sql, tuple(args) + (uid,)
    return sql, tuple(args)


def q(sql, a=()):
    sql, a = _scope_sql(sql, a)
    with closing(_c()) as c:
        return [dict(r) for r in c.execute(sql, a).fetchall()]


def one(sql, a=()):
    rows = q(sql, a)
    return rows[0] if rows else None


def ex(sql, a=()):
    sql, a = _scope_sql(sql, a, is_insert=bool(re.match(r"\s*INSERT\b", sql, re.I)))
    with closing(_c()) as c:
        cur = c.execute(sql, a)
        c.commit()
        return cur.lastrowid


def create_account(name, email, password_hash, salt):
    """Create auth identity and profile in one transaction, outside request scoping."""
    with closing(_c()) as c:
        cur = c.execute("INSERT INTO users(name,email,password_hash,salt,created_at) VALUES(?,?,?,?,?)",
                        (name, email, password_hash, salt, now()))
        uid = cur.lastrowid
        c.execute("INSERT INTO user_profile(id,user_id,name,updated_at) VALUES(?,?,?,?)", (uid, uid, name, now()))
        c.commit()
        return uid


def reset_user_data(uid):
    with closing(_c()) as c:
        for table in reversed(TABLES):
            c.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
        c.execute("INSERT INTO user_profile(id,user_id,name,updated_at) VALUES(?,?,(SELECT name FROM users WHERE id=?),?)",
                  (uid, uid, uid, now()))
        c.commit()


def delete_account(uid):
    with closing(_c()) as c:
        c.execute("DELETE FROM auth_sessions WHERE user_id=?", (uid,))
        for table in reversed(TABLES):
            c.execute(f"DELETE FROM {table} WHERE user_id=?", (uid,))
        c.execute("DELETE FROM users WHERE id=?", (uid,))
        c.commit()


def reset_all():
    with closing(_c()) as c:
        for t in TABLES:
            c.execute(f"DELETE FROM {t}")
        c.commit()
    init()
