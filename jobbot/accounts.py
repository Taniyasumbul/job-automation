"""Visitor accounts backed by local SQLite or hosted PostgreSQL."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from .resume_parser import SHARED_DATA_DIR

ACCOUNTS = Path(os.environ.get("JOBBOT_ACCOUNTS_DB", SHARED_DATA_DIR / "visitor_accounts.db"))
SESSION_SECONDS = 7 * 24 * 60 * 60
EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
DATABASE_URL = os.getenv("JOBBOT_ACCOUNTS_DATABASE_URL", "").strip()
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS accounts (email TEXT PRIMARY KEY, salt {binary} NOT NULL, digest {binary} NOT NULL)",
    "CREATE TABLE IF NOT EXISTS sessions (token_hash {binary} PRIMARY KEY, email TEXT NOT NULL, expires BIGINT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS attempts (email TEXT PRIMARY KEY, window_started BIGINT NOT NULL, count INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS profiles (email TEXT PRIMARY KEY, profile TEXT NOT NULL)",
)


class PostgresAccounts:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, statement, parameters=()):
        return self.connection.execute(statement.replace("?", "%s"), parameters)

    def transaction(self):
        return self.connection.transaction()

    def close(self):
        self.connection.close()


def connect():
    if DATABASE_URL:
        import psycopg

        connection = psycopg.connect(DATABASE_URL, connect_timeout=8, autocommit=True, prepare_threshold=None)
        try:
            if connection.execute("SELECT to_regclass('profiles')").fetchone()[0] is None:
                with connection.transaction():
                    connection.execute("SELECT pg_advisory_xact_lock(719842013)")
                    for statement in SCHEMA:
                        connection.execute(statement.format(binary="BYTEA"))
        except BaseException:
            connection.close()
            raise
        return PostgresAccounts(connection)
    ACCOUNTS.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(ACCOUNTS, timeout=5)
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS accounts (email TEXT PRIMARY KEY, salt BLOB NOT NULL, digest BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (token_hash BLOB PRIMARY KEY, email TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts (email TEXT PRIMARY KEY, window INTEGER NOT NULL, count INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS profiles (email TEXT PRIMARY KEY, profile TEXT NOT NULL);
    """)
    return connection


def transaction(connection):
    return connection.transaction() if isinstance(connection, PostgresAccounts) else connection


def derive(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)


def token_hash(token):
    return hashlib.sha256(token.encode()).digest()


def authenticate(action, data):
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        raise ValueError("Enter an email and password.")
    email = email.strip().casefold()
    if not EMAIL.fullmatch(email) or len(email) > 254 or not 1 <= len(password) <= 256:
        raise ValueError("Enter a valid email and password.")
    if action == "register" and len(password) < 10:
        raise ValueError("Use at least 10 characters for your password.")
    now = int(time.time())
    with closing(connect()) as connection:
        window = "window_started" if isinstance(connection, PostgresAccounts) else "window"
        with transaction(connection):
            count = connection.execute(
                f"""INSERT INTO attempts (email, {window}, count) VALUES (?, ?, 1)
                ON CONFLICT(email) DO UPDATE SET
                  {window} = CASE WHEN attempts.{window} < ? THEN excluded.{window} ELSE attempts.{window} END,
                  count = CASE WHEN attempts.{window} < ? THEN 1 ELSE attempts.count + 1 END
                RETURNING count""",
                (email, now, now - 900, now - 900),
            ).fetchone()[0]
        if count > 8:
            raise ValueError("Too many attempts. Please try again in 15 minutes.")
        row = connection.execute("SELECT salt, digest FROM accounts WHERE email=?", (email,)).fetchone()
        if action == "register":
            salt = secrets.token_bytes(16)
            digest = derive(password, salt)
        else:
            salt, expected = row or (b"\0" * 16, b"\0" * 64)
            matches = hmac.compare_digest(derive(password, salt), expected)
            if not row or not matches:
                raise ValueError("Email or password is incorrect.")
        token = secrets.token_urlsafe(32)
        with transaction(connection):
            if action == "register" and not connection.execute(
                "INSERT INTO accounts VALUES (?, ?, ?) ON CONFLICT(email) DO NOTHING", (email, salt, digest)
            ).rowcount:
                raise ValueError("This account already exists. Try signing in.")
            connection.execute(f"DELETE FROM attempts WHERE email=? OR {window} < ?", (email, now - 900))
            connection.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            connection.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), email, now + SESSION_SECONDS))
    return {"token": token, "maxAge": SESSION_SECONDS}


def session(action, data):
    token = data.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token) or (not DATABASE_URL and not ACCOUNTS.is_file()):
        return {"authenticated": False}
    with closing(connect()) as connection:
        if action == "logout":
            with transaction(connection):
                connection.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
            return {"authenticated": False}
        digest = token_hash(token)
        now = int(time.time())
        if action == "save-profile":
            profile = data.get("profile")
            if not isinstance(profile, dict):
                raise ValueError("No profile summary to save.")
            summary = {key: str(profile.get(key) or "")[:120] for key in ("candidateName", "graduation", "resumeFile")}
            for key in ("skills", "roles", "locations"):
                values = profile.get(key)
                summary[key] = [value[:120] for value in values[:24] if isinstance(value, str)] if isinstance(values, list) else []
            if isinstance(profile.get("jobs"), list) and isinstance(profile.get("related"), list):
                for key, limit in (("jobs", 20), ("related", 12)):
                    postings = []
                    for item in profile[key][:limit]:
                        if not isinstance(item, dict):
                            continue
                        url = str(item.get("url") or "")[:1200]
                        parsed = urlsplit(url)
                        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                            continue
                        posting = {name: str(item.get(name) or "")[:220] for name in ("title", "company", "location", "reason")}
                        posting["url"] = url
                        terms = item.get("matched")
                        posting["matched"] = [term[:100] for term in terms[:8] if isinstance(term, str)] if isinstance(terms, list) else []
                        if key == "jobs" and type(item.get("score")) is int:
                            posting["score"] = min(100, max(0, item["score"]))
                        postings.append(posting)
                    summary[key] = postings
                for key in ("count", "relatedCount"):
                    value = profile.get(key)
                    summary[key] = max(0, value) if type(value) is int else 0
                for key in ("catalogSize", "catalogLocationCount"):
                    if type(profile.get(key)) is int:
                        summary[key] = max(0, profile[key])
            with transaction(connection):
                saved = connection.execute(
                    "INSERT INTO profiles (email, profile) "
                    "SELECT email, ? FROM sessions WHERE token_hash=? AND expires > ? "
                    "ON CONFLICT(email) DO UPDATE SET profile=excluded.profile",
                    (json.dumps(summary, ensure_ascii=False), digest, now),
                ).rowcount == 1
            return {"authenticated": saved, "saved": saved}
        row = connection.execute(
            "SELECT sessions.email, profiles.profile FROM sessions LEFT JOIN profiles ON sessions.email=profiles.email "
            "WHERE sessions.token_hash=? AND sessions.expires > ?",
            (digest, now),
        ).fetchone()
    if not row:
        return {"authenticated": False}
    return {"authenticated": True, "email": row[0], "profile": json.loads(row[1]) if row[1] else None}



if __name__ == "__main__":
    os.umask(0o077)
    try:
        action = sys.argv[1]
        data = json.loads(sys.stdin.read(131072))
        result = authenticate(action, data) if action in {"register", "login"} else session(action, data)
    except (ValueError, TypeError) as exc:
        result = {"error": str(exc)}
    except Exception:
        result = {"error": "Account service is temporarily unavailable."}
    print(json.dumps(result))
