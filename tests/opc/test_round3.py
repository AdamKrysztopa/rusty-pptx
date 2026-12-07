"""Zstandard frame validation and error texts, short LZMA range headers, and the
`%`-format size limits, each compared with python-pptx on the running interpreter."""

from __future__ import annotations

import io
import os
import random

import pytest

from . import test_open_errors as cases
from .opcsupport import REPO, entries_of, native, outcome, raw_zip, upstream_open

MINIMAL = (REPO / "tests/corpus/upstream/minimal.pptx").read_bytes()
BASE = entries_of(MINIMAL)


def archive(payload: str | bytes, method: int = 93, declared: bytes | None = None):
    body = bytes.fromhex(payload) if isinstance(payload, str) else payload
    data = cases.PAYLOAD if declared is None else declared
    member = {"name": "sample.bin", "data": data, "method": method, "payload": body}
    return raw_zip([*BASE, member])


ZSTD_BAD_SIZE = archive(
    "28b52ffd60dbf785010074023c703a736c6420786d6c6e733a703d2778273e68656c6c6f20776f726c64"
    "203c2f703a736c643e0100c7cafbe204"
)
ZSTD_ERROR = archive(
    "28b52ffd60db1185010074823c703a736c6420786d6c6e733a703d2778273e68656c6c6f20776f726c64"
    "203c2f703a736c643e0100c7cafbe204"
)
LZMA_SHORT_RANGE = archive("090405005d00008000001e1c", 14)
LZMA_EMPTY_SIZE = archive("090405005d0000800000", 14, b"")


def oracle(data: bytes):
    return outcome(lambda: (upstream_open(data).save(io.BytesIO()), "saved")[1])


def candidate(data: bytes):
    return outcome(lambda: (native()._pkg_roundtrip(data), "saved")[1])


def test_zstd_content_size_validation():
    assert candidate(ZSTD_BAD_SIZE) == oracle(ZSTD_BAD_SIZE)


def test_zstd_corruption_message():
    assert candidate(ZSTD_ERROR) == oracle(ZSTD_ERROR)


@pytest.mark.parametrize(
    "data", [LZMA_SHORT_RANGE, LZMA_EMPTY_SIZE], ids=["short-range", "empty-size"]
)
def test_lzma_short_range(data):
    assert candidate(data) == oracle(data)


def test_next_partname_precision_overflow():
    template = "/ppt/x%.2147483648s.xml"
    want = outcome(lambda: str(upstream_open(MINIMAL).next_partname(template)))
    got = outcome(native()._pkg_op, MINIMAL, "next_partname", template, None)
    assert got == want


@pytest.mark.parametrize(
    "template",
    [
        "/ppt/x%.2147483648g.xml",
        "/ppt/é%%%%%.2147483648s.xml",
        "/ppt/x%.2147483647g.xml",
        "/ppt/x%.2147482624g.xml",
        "/ppt/x%.2147482623g.xml",
        "/ppt/x%9223372036854775808s.xml",
        "/ppt/é%q.xml",
        "/ppt/x%*.*d.xml",
        "/ppt/x%#  *.2147483648d.xml",
        "/ppt/x%*",
        "/ppt/x%.*",
        "/ppt/x%(key)d.xml",
    ],
)
def test_native_partname_formatting_matches_interpreter_diagnostics(template):
    want = outcome(lambda: str(upstream_open(MINIMAL).next_partname(template)))
    got = outcome(native()._pkg_op, MINIMAL, "next_partname", template, None)
    assert got == want


OVERFLOW_TEMPLATES = [
    "/ppt/x%.2147483648s.xml",
    "/ppt/x%.2147483647s.xml",
    "/ppt/x%.2147483648d.xml",
    "/ppt/x%.2147483648e.xml",
    "/ppt/x%.2147483645d.xml",
    "/ppt/x%.2147483644d.xml.%.2147483648s",
    "/ppt/x%#.2147483647o.xml",
    "/ppt/x%#.2147483645x.xml",
    "/ppt/x%.2147483647c.xml",
    "/ppt/x%.2147483647e.xml",
    "/ppt/x%#.2147483647e.xml",
    "/ppt/x%.2147483647g.xml",
    "/ppt/x%.2147483647E.xml",
    "/ppt/x%18446744073709551616q.xml",
    "/ppt/x%.9223372036854775808s.xml",
    "/ppt/x%9223372036854775808s.xml",
    "/ppt/x%9223372036854775807s.xml",
    "/ppt/x%99999999999999999999d.xml",
    "/ppt/x%.99999999999999999999f.xml",
    "/ppt/x%*.*d.xml",
    "/ppt/x%.*d.xml",
    "/ppt/x%.70000f.xml",
    "/ppt/x%.70000e.xml",
    "/ppt/x%#.70000g.xml",
    "/ppt/x%.70000g.xml",
    "/ppt/x%+.70000d.xml",
    "/ppt/x%070000d.xml",
    "/ppt/x%-70000x.xml",
]


# python-pptx formats the first field in full, about 4.4 GB, before the second overflows:
# over the memory ceiling of a lane, so only a run that raised it asks for this one.
LARGE = "/ppt/x%.2147483644d.xml.%.2147483648s"


@pytest.mark.parametrize(
    "template",
    [
        t
        for t in OVERFLOW_TEMPLATES
        if t != LARGE or "RUSTY_PPTX_LARGE_MEMORY" in os.environ
    ],
)
def test_format_size_limits_like_upstream(template):
    want = outcome(lambda: str(upstream_open(MINIMAL).next_partname(template)))
    got = outcome(native()._pkg_op, MINIMAL, "next_partname", template, None)
    assert got == want


def test_format_differential_on_random_templates():
    rng = random.Random(1202)
    pkg = upstream_open(MINIMAL)
    n = native()
    for _ in range(1500):
        flags = "".join(rng.choices("-+ #0", k=rng.randrange(6)))
        width = rng.choice(
            ["", "1", "8", "31", "*", "9223372036854775807", "9223372036854775808"]
        )
        prec = rng.choice(
            ["", ".0", ".1", ".8", ".20", ".*", ".2147483648", ".99999999999"]
        )
        conv = rng.choice("diuoxXeEfFgGcsra%q")
        template = f"/ppt/x%{flags}{width}{prec}{conv}.xml"
        want = outcome(lambda t=template: str(pkg.next_partname(t)))
        got = outcome(n._pkg_op, MINIMAL, "next_partname", template, None)
        assert got == want, template
