"""Simple SQLite database helper with safe transactions."""
import functools
import os
import sqlite3
import threading

DB_FILE = os.environ.get("DB_FILE", os.path.join(os.path.dirname(__file__), "campus.db"))

# Open one SQLite connection (safe with our lock below)
_conn = sqlite3.connect(DB_FILE, check_same_thread=False, isolation_level=None)
_conn.row_factory = sqlite3.Row          # Lets us access columns by name, like row["name"]
_conn.execute("PRAGMA foreign_keys = ON")
_lock = threading.RLock()
_depth = 0

# Create tables from schema.sql on startup
with open(os.path.join(os.path.dirname(__file__), "schema.sql"), encoding="utf-8") as f:
    _conn.executescript(f.read())


def one(sql, *args):
    """Run a SELECT query and return 1 row as a dict (or None)."""
    with _lock:
        row = _conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def all_(sql, *args):
    """Run a SELECT query and return a list of dicts."""
    with _lock:
        return [dict(r) for r in _conn.execute(sql, args).fetchall()]


def run(sql, *args):
    """Run INSERT, UPDATE, or DELETE. Use .lastrowid or .rowcount on the result."""
    with _lock:
        return _conn.execute(sql, args)


def transaction(fn):
    """Decorator: runs a function inside a database transaction (all-or-nothing)."""
    @functools.wraps(fn)
    def wrapper(*a, **k):
        global _depth
        with _lock:
            outer = _depth == 0
            if outer:
                _conn.execute("BEGIN IMMEDIATE")
            _depth += 1
            try:
                result = fn(*a, **k)
            except BaseException:
                _depth -= 1
                if outer:
                    _conn.execute("ROLLBACK")
                raise
            _depth -= 1
            if outer:
                _conn.execute("COMMIT")
            return result
    return wrapper


# Seed starter campus resources the first time the database is created
if not one("SELECT 1 AS x FROM Resources"):
    aud = run(
        "INSERT INTO Resources(name, type, capacity, location) VALUES(?, ?, ?, ?)",
        "Main Auditorium", "Auditorium", 300, "Building A - Ground Floor",
    ).lastrowid
    run(
        "INSERT INTO Resources(name, type, capacity, location) VALUES(?, ?, ?, ?)",
        "Hall A", "Hall", 80, "Building B - 1st Floor",
    )
    run(
        "INSERT INTO Resources(name, type, capacity, location) VALUES(?, ?, ?, ?)",
        "Hall B", "Hall", 50, "Building B - 2nd Floor",
    )
    for i in range(1, 7):
        run(
            "INSERT INTO Resources(name, type, capacity, location, parent_id) VALUES(?, ?, ?, ?, ?)",
            f"Table {i}", "Table", 4, f"Main Auditorium - Zone {(i - 1) // 2 + 1}", aud,
        )
