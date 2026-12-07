"""Markers that lanes or the task gate are running in this checkout.

scripts/test.py and scripts/check_task.py hold one for their whole run.
Sources must not change while any is held, because a lane's
candidate wheel is hashed against `crates/`, `python/` and `vendor/` and an edit during the
run fails every differential case (about 15 minutes lost once).

Each holder owns a file under `target/lanes/` and an exclusive OS lock on it (`flock`, or
`msvcrt.locking` on one byte far past the record so readers are not blocked). The OS drops the
lock when the process dies, so a recycled pid or a crashed lane cannot block edits, and
overlapping lanes each keep their own marker. A holder creates and locks its marker, and an
observer scans for stale ones, only while holding `lanes/.guard`, so no observer ever sees a
marker that is live but not yet locked.
"""

from __future__ import annotations

import contextlib
import json
import os
import pathlib
import time
import uuid
from collections.abc import Iterator

if os.name == "nt":
    import msvcrt
else:
    import fcntl

REPO = pathlib.Path(__file__).resolve().parent.parent
SOURCE_TREES = ("crates", "python", "vendor")
LOCK_OFFSET = 1 << 30
BINARY = getattr(os, "O_BINARY", 0)


def lanes_dir(root: pathlib.Path = REPO) -> pathlib.Path:
    return root / "target" / "lanes"


def _try_lock(fd: int) -> bool:
    if os.name == "nt":
        os.lseek(fd, LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


@contextlib.contextmanager
def _guard(root: pathlib.Path) -> Iterator[None]:
    directory = lanes_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(directory / ".guard", os.O_CREAT | os.O_RDWR | BINARY, 0o644)
    try:
        if os.name == "nt":
            while not _try_lock(fd):
                time.sleep(0.01)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def holders(root: pathlib.Path = REPO) -> list[dict]:
    """Records of the lanes alive now; a marker nobody holds is deleted."""
    if not lanes_dir(root).is_dir():
        return []
    found = []
    with _guard(root):
        for path in sorted(lanes_dir(root).glob("*.lock")):
            try:
                fd = os.open(path, os.O_RDWR | BINARY)
            except OSError:
                continue
            stale = _try_lock(fd)
            record = None
            if not stale:
                try:
                    record = json.loads(path.read_text("utf-8"))
                except (OSError, ValueError):
                    record = {"label": "a lane", "pid": "?"}
            os.close(fd)
            if stale:
                with contextlib.suppress(OSError):
                    path.unlink()
            else:
                found.append(record)
    return found


@contextlib.contextmanager
def held(label: str, root: pathlib.Path = REPO) -> Iterator[None]:
    path = lanes_dir(root) / f"{os.getpid()}-{uuid.uuid4().hex[:8]}.lock"
    with _guard(root):
        fd = os.open(path, os.O_CREAT | os.O_RDWR | BINARY, 0o644)
        _try_lock(fd)
        record = {"pid": os.getpid(), "label": label, "started": time.time()}
        os.write(fd, json.dumps(record).encode())
    try:
        yield
    finally:
        os.close(fd)
        with contextlib.suppress(OSError):
            path.unlink()
