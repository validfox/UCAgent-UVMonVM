"""Atomic JSON storage and process leases for single-writer runtime directories.

POSIX uses ``fcntl.flock`` on directory inodes (workspace gates) and lease
files.  Windows has no ``fcntl``/``O_DIRECTORY``: it falls back to ``msvcrt``
byte-range locks on a per-directory lock file under the temp directory and a
lease lock on the lease file itself.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

try:  # POSIX only
    import fcntl
except ImportError:  # pragma: no cover - exercised on Windows
    fcntl = None

try:  # Windows only
    import msvcrt
except ImportError:  # pragma: no cover - exercised on POSIX
    msvcrt = None


def _fsync_directory(directory):
    """Best-effort directory fsync; unavailable on Windows."""
    if fcntl is None:
        return
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def atomic_json(path, value, *, private=False):
    """Replace a JSON document only after its contents have reached stable storage."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if not private and path.exists():
            try:
                os.chmod(temporary, path.stat().st_mode & 0o777)
            except OSError:  # pragma: no cover - Windows ACL restrictions
                pass
        os.replace(temporary, path)
        _fsync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _windows_lock_file(directory: Path) -> Path:
    """Per-directory lock file under the system temp directory (Windows fallback)."""
    root = Path(tempfile.gettempdir()) / "ucagent_locks"
    root.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(str(directory).lower().encode("utf-8")).hexdigest()
    return root / f"{digest}.lock"


def _acquire_msvcrt(stream, *, blocking: bool = False) -> None:
    """Lock the first byte of ``stream``; raise BlockingIOError when already held."""
    stream.seek(0)
    mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
    msvcrt.locking(stream.fileno(), mode, 1)


def _release_msvcrt(stream) -> None:
    try:
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


@contextmanager
def directory_scope(path, *, exclusive=False, create=True):
    """Protect a directory from deletion while any cooperating descendant is in use.

    Shared ancestor locks admit independent siblings. Cleanup takes an exclusive
    lock on its root. Directory inodes keep this gate outside the files being
    deleted, without leaving lock files outside a project.
    """
    path = Path(path).resolve()
    if fcntl is None:  # Windows fallback: exclusive gates via temp lock files; shared is a no-op
        handles = []
        try:
            if exclusive:
                for directory in (*reversed(path.parents), path):
                    if create:
                        directory.mkdir(exist_ok=True)
                    lock_path = _windows_lock_file(directory)
                    stream = open(lock_path, "a+b")
                    handles.append(stream)
                    try:
                        _acquire_msvcrt(stream)
                    except OSError as error:
                        raise RuntimeError(
                            f"Workspace is in use: {directory}; stop its controllers and tasks before cleaning or retry after cleanup"
                        ) from error
            elif create:
                path.mkdir(exist_ok=True)
            yield path
        finally:
            for stream in reversed(handles):
                _release_msvcrt(stream)
                stream.close()
        return

    descriptors = []
    try:
        for directory in (*reversed(path.parents), path):
            if create:
                directory.mkdir(exist_ok=True)
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            descriptors.append(fd)
            mode = fcntl.LOCK_EX if exclusive and directory == path else fcntl.LOCK_SH
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError(
                    f"Workspace is in use: {directory}; stop its controllers and tasks before cleaning or retry after cleanup"
                ) from error
            # An open directory may have been removed/replaced before flock.
            if not os.path.samestat(os.fstat(fd), directory.stat()):
                raise RuntimeError(f"Workspace changed during access: {directory}; retry the operation")
        yield path
    finally:
        for fd in reversed(descriptors):
            os.close(fd)


class DirectoryLease:
    """Hold an OS lock until all writers owned by this process have drained."""

    def __init__(self, path, *, timeout=0):
        """Fail fast for controllers, waiting only for explicitly short-lived writer leases."""
        path = Path(path)
        self._scope = directory_scope(path.parent)
        self._scope.__enter__()
        try:
            self.stream = path.open("a+")
            deadline = time.monotonic() + timeout
            while True:
                try:
                    if fcntl is not None:
                        fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    else:  # Windows
                        _acquire_msvcrt(self.stream)
                    break
                except (BlockingIOError, OSError) as error:
                    if not timeout:
                        raise RuntimeError(f"Directory already has an active controller: {path.parent}") from error
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for writer lock: {path}") from error
                    time.sleep(.01)
        except BaseException:
            if hasattr(self, "stream"):
                self.stream.close()
            self._scope.__exit__(None, None, None)
            raise

    def close(self):
        """Release the lease without unlinking an inode another process may be locking."""
        if not self.stream.closed:
            if fcntl is not None:
                fcntl.flock(self.stream, fcntl.LOCK_UN)
            else:  # Windows
                _release_msvcrt(self.stream)
            self.stream.close()
            self._scope.__exit__(None, None, None)