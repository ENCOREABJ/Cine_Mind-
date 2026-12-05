"""User accounts for CineMind: username + password, and each user's lists (watched, wishlist, likes, ratings).

Stored in a SEPARATE SQLite file (data/users.db, or the path in CINEMIND_USERS_DB), never in cinemind.db,
because cinemind.db is rebuilt from the CSV files and would wipe the accounts.

IMPORTANT: on Render's free tier the disk is erased on every restart/redeploy, so accounts are erased too.
Point CINEMIND_USERS_DB at a Render persistent disk (for example /var/data/users.db) or move this module to a hosted database.
"""
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

PATH = os.environ.get("CINEMIND_USERS_DB", str(Path(__file__).parent / "data" / "users.db"))
MEMORY_URI = "file:cinemind_users_mem?mode=memory&cache=shared"
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")
SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    username   TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash    TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_login REAL
);
CREATE TABLE IF NOT EXISTS user_state (
    user_id    INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    state      TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
_lock = threading.Lock()
_state = {"uri": None, "keeper": None, "persistent": True}
_fails = {}                     # username -> (count, first_failure_time)  (per worker process)
_DUMMY = generate_password_hash("not-a-real-password")


def _open(uri):
    con = sqlite3.connect(uri, uri=uri.startswith("file:"), timeout=10)
    con.execute("PRAGMA foreign_keys = ON")
    return con


def connect():
    with _lock:
        if _state["uri"] is None:
            try:
                Path(PATH).parent.mkdir(parents=True, exist_ok=True)
                con = _open(PATH)
                con.executescript(SCHEMA)
                con.close()
                _state["uri"] = PATH
            except (OSError, sqlite3.OperationalError):          # read-only disk: keep accounts in memory only
                _state["keeper"] = _open(MEMORY_URI)
                _state["keeper"].executescript(SCHEMA)
                _state.update(uri=MEMORY_URI, persistent=False)
    return _open(_state["uri"])


def is_persistent():
    connect()
    on_render_free = bool(os.environ.get("RENDER")) and not os.environ.get("CINEMIND_USERS_DB")   # no disk path configured: file is erased on restart
    return _state["persistent"] and not on_render_free


def secret_key():
    """A signing key shared by all gunicorn workers: SECRET_KEY if set, else one stored in the users database."""
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    con = connect()
    with con:
        con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('secret', ?)", (secrets.token_hex(32),))
    key = con.execute("SELECT value FROM settings WHERE key='secret'").fetchone()[0]
    con.close()
    return key


def _check_credentials(username, password):
    if not isinstance(username, str) or not USERNAME_RE.match(username):
        raise ValueError("Username must be 3-30 characters: letters, numbers, dot, dash or underscore.")
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise ValueError("Password must be 8 to 128 characters.")


def create_user(username, password):
    _check_credentials(username, password)
    con = connect()
    try:
        with con:
            cur = con.execute("INSERT INTO accounts(username, pw_hash, created_at, last_login) VALUES (?,?,?,?)",
                              (username, generate_password_hash(password), time.time(), time.time()))
        return cur.lastrowid, username
    except sqlite3.IntegrityError:
        raise ValueError("That username is taken.")
    finally:
        con.close()


def locked(username, limit=5, window=900):
    n, first = _fails.get(username.lower(), (0, 0))
    if n and time.time() - first > window:
        _fails.pop(username.lower(), None)
        return False
    return n >= limit


def verify(username, password):
    """Return (id, username) or None. Same work for unknown users, and 5 failures lock a username for 15 minutes."""
    if not isinstance(username, str) or not isinstance(password, str) or locked(username):
        return None
    con = connect()
    row = con.execute("SELECT id, username, pw_hash FROM accounts WHERE username = ?", (username,)).fetchone()
    ok = check_password_hash(row[2] if row else _DUMMY, password) and row is not None
    if ok:
        with con:
            con.execute("UPDATE accounts SET last_login = ? WHERE id = ?", (time.time(), row[0]))
        _fails.pop(username.lower(), None)
    else:
        n, first = _fails.get(username.lower(), (0, time.time()))
        _fails[username.lower()] = (n + 1, first)
    con.close()
    return (row[0], row[1]) if ok else None


def get_user(uid):
    con = connect()
    row = con.execute("SELECT id, username FROM accounts WHERE id = ?", (uid,)).fetchone()
    con.close()
    return row


def get_state(uid):
    con = connect()
    row = con.execute("SELECT state FROM user_state WHERE user_id = ?", (uid,)).fetchone()
    con.close()
    return json.loads(row[0]) if row else None


def save_state(uid, state):
    con = connect()
    with con:
        con.execute("INSERT INTO user_state(user_id, state, updated_at) VALUES (?,?,?) "
                    "ON CONFLICT(user_id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at",
                    (uid, json.dumps(state, separators=(",", ":")), time.time()))
    con.close()


def delete_user(uid):
    con = connect()
    with con:
        con.execute("DELETE FROM accounts WHERE id = ?", (uid,))
    con.close()


def check_password(uid, password):
    con = connect()
    row = con.execute("SELECT pw_hash FROM accounts WHERE id = ?", (uid,)).fetchone()
    con.close()
    return bool(row) and isinstance(password, str) and check_password_hash(row[0], password)
