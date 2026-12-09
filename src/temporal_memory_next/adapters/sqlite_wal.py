"""Configure WAL when several connections open the same new SQLite database."""

import sqlite3
import time


def enable_wal(connection: sqlite3.Connection) -> bool:
    # Concurrent journal-mode changes can return SQLITE_BUSY without invoking SQLite's busy handler.
    deadline = time.monotonic() + 5.0
    while True:
        try:
            return connection.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
        except sqlite3.OperationalError as error:
            remaining = deadline - time.monotonic()
            if (getattr(error, "sqlite_errorcode", 0) & 0xFF) != sqlite3.SQLITE_BUSY or remaining <= 0:
                raise
            time.sleep(min(0.01, remaining))
