"""SQLite-backed single-flight read locks (leases) for concurrent thread inspection.

When Agent A begins a full read (`query_chat.py -t <tid>`) of an un-audited thread,
it acquires a short-lived lease in `thread_read_locks`. Concurrent Agent B requesting
the same thread waits briefly until Agent A records its findings (which releases the
lock) or the TTL expires, then re-checks SQLite so Agent B receives a verified CACHE
HIT instead of duplicating a full transcript read.
"""

import os
import sqlite3
import time
from typing import Optional

DEFAULT_LOCK_TTL = 45.0
DEFAULT_WAIT_TIMEOUT = 45.0
DEFAULT_POLL_INTERVAL = 0.5


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return max(0.05, float(raw))
    except ValueError:
        return default


def ensure_thread_locks_table(conn: sqlite3.Connection) -> None:
    """Create the `thread_read_locks` lease table if it does not exist."""
    conn.execute("""
    CREATE TABLE IF NOT EXISTS thread_read_locks (
        chat_id TEXT NOT NULL,
        thread_id TEXT NOT NULL,
        holder TEXT NOT NULL,
        locked_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        PRIMARY KEY (chat_id, thread_id)
    );
    """)
    conn.commit()


def try_acquire_lock(
    db_path: str,
    chat_id: str,
    thread_id: str,
    holder: str = "query_reader",
    ttl_seconds: Optional[float] = None,
) -> bool:
    """Atomically acquire a TTL lease for `(chat_id, thread_id)`.

    Returns True if this caller acquired the lease, False if another live holder owns it.
    """
    ttl = _env_float("AGY_THREAD_LOCK_TTL", DEFAULT_LOCK_TTL) if ttl_seconds is None else ttl_seconds
    conn = sqlite3.connect(db_path, timeout=15.0)
    try:
        ensure_thread_locks_table(conn)
        now = time.time()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM thread_read_locks WHERE chat_id = ? AND thread_id = ? AND expires_at <= ?",
            (chat_id, thread_id, now),
        )
        cur = conn.execute(
            "INSERT OR IGNORE INTO thread_read_locks (chat_id, thread_id, holder, locked_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (chat_id, thread_id, holder, now, now + ttl),
        )
        acquired = cur.rowcount == 1
        conn.commit()
        return acquired
    except sqlite3.Error:
        try:
            conn.rollback()
        except sqlite3.Error:
            pass
        return True
    finally:
        conn.close()


def wait_for_thread_lock(
    db_path: str,
    chat_id: str,
    thread_id: str,
    wait_timeout: Optional[float] = None,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
) -> bool:
    """Poll until the active lease on `(chat_id, thread_id)` is released or expires.

    Returns True if we observed and waited for an active lock, False otherwise.
    """
    timeout = _env_float("AGY_THREAD_LOCK_WAIT", DEFAULT_WAIT_TIMEOUT) if wait_timeout is None else wait_timeout
    deadline = time.monotonic() + timeout
    waited = False
    while time.monotonic() < deadline:
        conn = sqlite3.connect(db_path, timeout=15.0)
        try:
            cur = conn.execute(
                "SELECT expires_at FROM thread_read_locks WHERE chat_id = ? AND thread_id = ?",
                (chat_id, thread_id),
            )
            row = cur.fetchone()
        except sqlite3.Error:
            return waited
        finally:
            conn.close()

        if not row or row[0] <= time.time():
            return waited
        waited = True
        sleep_for = min(poll_interval, max(0.05, deadline - time.monotonic()))
        time.sleep(sleep_for)
    return waited


def release_thread_read_lock(conn: sqlite3.Connection, chat_id: str, thread_id: str) -> None:
    """Release any active read lease for `(chat_id, thread_id)` (no-op if table absent)."""
    if not chat_id or not thread_id:
        return
    try:
        conn.execute(
            "DELETE FROM thread_read_locks WHERE chat_id = ? AND thread_id = ?",
            (chat_id, thread_id),
        )
    except sqlite3.OperationalError:
        pass
