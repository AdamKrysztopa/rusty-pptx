"""A writer that fails during `save`: `zipfile` warns "Duplicate name" before the failing
write, so the warning is delivered even though the save raises."""

from __future__ import annotations

import ast
import errno
import io
import os
import struct
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile

import pytest

from . import test_open_errors as cases
from .opcsupport import native, outcome, upstream_open


class FailingOnce:
    """A non-seekable writer (zipfile then writes each header in one call) failing with
    ENOSPC on the nth local header of `name`, or on the first non-empty write after it."""

    def __init__(self, name: str, nth: int, after_header: bool):
        self.name = name.encode()
        self.nth, self.after_header = nth, after_header
        self.seen, self.armed, self.fault = 0, False, None

    def write(self, buf):
        buf = bytes(buf)
        fail = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        if self.armed and buf:
            self.armed = False
            self.fault = "payload"
            raise fail
        if buf.startswith(b"PK\x03\x04") and len(buf) >= 30:
            (length,) = struct.unpack("<H", buf[26:28])
            if length == len(self.name) and buf[30:].startswith(self.name):
                if self.seen + 1 == self.nth:
                    if self.after_header:
                        self.armed = True
                    else:
                        self.fault = "header"
                        raise fail
                self.seen += 1
        return len(buf)

    def flush(self):
        pass


def upstream_run(data: bytes, name: str, nth: int, after_header: bool):
    writer = FailingOnce(name, nth, after_header)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        prs = upstream_open(data)
        with pytest.raises(OSError) as exc_info:
            prs.save(writer)
    exc = exc_info.value
    assert exc.errno == errno.ENOSPC
    result = ("raised", type(exc).__name__, str(exc))
    texts = [str(w.message) for w in caught if w.category is UserWarning]
    return texts, result, (writer.seen, writer.fault)


def native_run(data: bytes, name: str, nth: int, after_header: bool):
    texts, exc, headers, fault = native()._pkg_save_failing(
        data, name, nth, after_header
    )
    result = ("ok", None) if exc is None else ("raised", type(exc).__name__, str(exc))
    return texts, result, (headers, fault)


def duplicate_cases():
    found = []
    for label, data in sorted(cases.CASES.items()):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            outcome(lambda d=data: upstream_open(d).save(io.BytesIO()))
        for w in caught:
            text = str(w.message)
            if text.startswith("Duplicate name: "):
                name = ast.literal_eval(text.removeprefix("Duplicate name: "))
                found.append(pytest.param(data, name, id=f"{label}|{name}"))
    return found


DUPLICATES = duplicate_cases()


def test_there_are_duplicate_name_cases():
    assert DUPLICATES


def test_oracle_save_check_fails_if_the_injected_error_does_not_fire():
    data, _ = DUPLICATES[0].values
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        upstream_run(data, "missing.zip-member", 1, False)


@pytest.mark.parametrize("data, name", DUPLICATES)
@pytest.mark.parametrize(
    "after_header", [False, True], ids=["on-header", "after-header"]
)
def test_failing_on_the_duplicate_member_like_upstream(data, name, after_header):
    want = upstream_run(data, name, 2, after_header)
    assert want[0].count(f"Duplicate name: {name!r}") == 1
    assert want[2] == ((2, "payload") if after_header else (1, "header"))
    assert native_run(data, name, 2, after_header) == want


def test_duplicate_failure_evidence_distinguishes_the_failed_write():
    data, name = DUPLICATES[0].values
    after_header = upstream_run(data, name, 2, True)
    planted_on_header = native_run(data, name, 2, False)
    assert planted_on_header[:2] == after_header[:2]
    assert planted_on_header[2] == (1, "header")
    assert after_header[2] == (2, "payload")


@pytest.mark.parametrize("data, name", DUPLICATES)
def test_failing_before_the_duplicate_like_upstream(data, name):
    want = upstream_run(data, name, 1, False)
    assert f"Duplicate name: {name!r}" not in want[0]
    assert native_run(data, name, 1, False) == want


@pytest.mark.parametrize("data, name", DUPLICATES)
def test_failing_on_a_later_member_like_upstream(data, name):
    import zipfile

    saved = io.BytesIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        upstream_open(data).save(saved)

    names = zipfile.ZipFile(saved).namelist()
    later = [n for n in names[names.index(name) + 1 :] if n != name]
    assert later, "the duplicate is the last member"
    want = upstream_run(data, later[-1], 1, False)
    assert f"Duplicate name: {name!r}" in want[0]
    assert native_run(data, later[-1], 1, False) == want


@pytest.mark.parametrize(
    ("error", "at_header"),
    [
        (None, False),
        (OSError, True),
        (KeyboardInterrupt, True),
        (OSError, False),
    ],
    ids=["success", "header-failure", "header-interrupt", "payload-failure"],
)
def test_overlapping_saves_release_the_deflate_entry(error, at_header):
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    blob = b"x" * (16 << 20)
    package = OpcPackage("unused")
    part = Part(PackURI("/media.bin"), "application/octet-stream", package, blob)
    package.relate_to(part, "urn:media")
    entries = native()._pkg_deflate_entries

    class Paused(io.BytesIO):
        def __init__(self, fail):
            super().__init__()
            self.fail = fail
            self.header = threading.Event()
            self.resume = threading.Event()
            self.payload = False

        def write(self, data):
            if self.payload:
                self.payload = False
                if self.fail and not at_header:
                    raise self.fail("payload write")
            elif data.startswith(b"PK\x03\x04") and b"media.bin" in data:
                self.header.set()
                assert self.resume.wait(15)
                if self.fail and at_header:
                    raise self.fail("header write")
                self.payload = True
            return super().write(data)

    first, last = Paused(None), Paused(error)
    assert entries(package) == 0
    with ThreadPoolExecutor(2) as pool:
        saves = [pool.submit(package.save, target) for target in (first, last)]
        try:
            assert first.header.wait(15) and last.header.wait(15)
            assert entries(package) == 1
            first.resume.set()
            saves[0].result(timeout=15)
            assert entries(package) == 1
            last.resume.set()
            if error is None:
                saves[1].result(timeout=15)
            else:
                with pytest.raises(error, match="write"):
                    saves[1].result(timeout=15)
        finally:
            first.resume.set()
            last.resume.set()
    assert entries(package) == 0
    for target in (first, last) if error is None else (first,):
        with ZipFile(target) as archive:
            assert archive.read("media.bin") == blob
