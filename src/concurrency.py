# -*- coding: utf-8 -*-
"""Cross-process concurrency primitives for the OpenMC Smart Simulator.

The web frontend (Flask, ``threaded=True``) spawns one ``pipeline.py``
subprocess per ``/api/run`` request, so in-process locks
(``threading.Lock``) cannot coordinate them.  This module provides OS-level
file locks that work across independent processes, plus atomic-write and
DB-connection helpers.

Two logical locks guard the two shared resources that are singletons:

  * ``openmc_lock`` - serializes real OpenMC VM runs.  There is only one VM /
    one OpenMC instance; concurrent heavy Monte-Carlo runs would oversubscribe
    CPU and, worse, clobber each other's output files in the shared remote
    work directory.  Held for the whole VM run (minutes).

  * ``write_lock``  - serializes short writes to shared mutable state
    (case_library.db INSERTs, *.jsonl appends).  Held for milliseconds, so it
    never blocks an OpenMC run.

The GP pickle cache is protected lock-free by ``atomic_write_bytes`` (temp
file + ``os.replace``): a reader always sees either the previous complete
file or the new one, never a partial.  SQLite is opened in WAL mode with a
busy_timeout so readers never block writers and a would-be-locked writer
retries instead of failing.

All locks auto-release when the owning process exits or crashes (the OS
reclaims the file descriptor), so a crashed pipeline never leaves a stale
lock.
"""
import os
import sys
import time
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent        # src/
ROOT = HERE.parent                             # project root
LOCK_DIR = ROOT / "work" / "locks"

_OPENMC_LOCK = LOCK_DIR / "openmc.run.lock"
_WRITE_LOCK = LOCK_DIR / "writeback.lock"


def _ensure_lock_dir():
    try:
        LOCK_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Cross-platform file lock
# --------------------------------------------------------------------------- #
if sys.platform == "win32":
    import msvcrt

    class FileLock:
        """Exclusive cross-process lock (Windows: msvcrt.locking).

        Locks 1 byte at offset 0 of a shared lock file.  The lock is released
        when the fd is closed (including on process crash), so crashed
        pipelines never leave a stale lock.
        """

        def __init__(self, path, timeout=None):
            self.path = str(path)
            self.timeout = timeout
            self._fd = None

        def acquire(self, blocking=True):
            if self._fd is not None:
                return True  # already holding this lock; do not open a 2nd fd
            _ensure_lock_dir()
            self._fd = os.open(self.path, os.O_CREAT | os.O_RDWR)
            # Ensure the file has >=1 byte; locking an empty file is
            # unreliable on some Windows builds.  Only written when the file
            # is empty, which implies no one holds the lock yet.
            try:
                if os.fstat(self._fd).st_size == 0:
                    os.write(self._fd, b"1")
            except OSError:
                pass
            deadline = None if self.timeout is None else time.monotonic() + self.timeout
            while True:
                os.lseek(self._fd, 0, os.SEEK_SET)
                try:
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                    return True
                except OSError:
                    if not blocking:
                        os.close(self._fd)
                        self._fd = None
                        return False
                    if deadline is not None and time.monotonic() >= deadline:
                        os.close(self._fd)
                        self._fd = None
                        return False
                    time.sleep(0.2)

        def release(self):
            if self._fd is not None:
                try:
                    os.lseek(self._fd, 0, os.SEEK_SET)
                    msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
                os.close(self._fd)
                self._fd = None

        def __enter__(self):
            self.acquire()
            return self

        def __exit__(self, *a):
            self.release()
else:
    import fcntl

    class FileLock:
        """Exclusive cross-process lock (POSIX: fcntl.flock)."""

        def __init__(self, path, timeout=None):
            self.path = str(path)
            self.timeout = timeout
            self._fd = None

        def acquire(self, blocking=True):
            if self._fd is not None:
                return True  # already holding this lock; do not open a 2nd fd
            _ensure_lock_dir()
            self._fd = os.open(self.path, os.O_CREAT | os.O_RDWR)
            if blocking and self.timeout is None:
                fcntl.flock(self._fd, fcntl.LOCK_EX)
                return True
            deadline = None if self.timeout is None else time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except OSError:
                    if not blocking:
                        os.close(self._fd)
                        self._fd = None
                        return False
                    if deadline is not None and time.monotonic() >= deadline:
                        os.close(self._fd)
                        self._fd = None
                        return False
                    time.sleep(0.2)

        def release(self):
            if self._fd is not None:
                try:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                os.close(self._fd)
                self._fd = None

        def __enter__(self):
            self.acquire()
            return self

        def __exit__(self, *a):
            self.release()


# --------------------------------------------------------------------------- #
# Logical lock helpers
# --------------------------------------------------------------------------- #
def openmc_lock(timeout=None):
    """Serialize OpenMC VM execution across processes.

    Only one pipeline may drive the single OpenMC VM at a time.  Callers
    should emit a 'queued' notice when they have to wait (see
    pipeline.run_on_vm_v2).
    """
    return FileLock(_OPENMC_LOCK, timeout=timeout)


def write_lock(timeout=120):
    """Serialize short writes to shared mutable state (DB, jsonl, pickle).

    Held for milliseconds; never wraps an OpenMC run.
    """
    return FileLock(_WRITE_LOCK, timeout=timeout)


# --------------------------------------------------------------------------- #
# Atomic write + DB connection
# --------------------------------------------------------------------------- #
def atomic_write_bytes(path, data):
    """Write *data* to *path* atomically (temp file + os.replace).

    A concurrent reader sees either the previous complete file or the new one,
    never a partial write.  Used for the GP pickle cache so a retrain by one
    process cannot corrupt the model another process is loading.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, str(path))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def db_connect(db_path):
    """Open a SQLite connection tuned for safe concurrent access.

    WAL mode lets readers proceed while a writer holds the database, and
    ``busy_timeout`` makes a would-be-locked writer retry for 30s instead of
    failing immediately.  WAL is a persistent DB property, so once any
    connection sets it every subsequent connection (even a bare
    ``sqlite3.connect``) benefits.  Combined with ``write_lock()`` this is
    robust against the 'database is locked' error under concurrent pipeline
    subprocesses.
    """
    import sqlite3
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.DatabaseError:
        pass
    return conn
