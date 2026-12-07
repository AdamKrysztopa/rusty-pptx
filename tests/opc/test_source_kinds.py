"""The same archives opened from a path, an open file and a BytesIO: zipfile's seek errors
depend on the object (`OSError(22)` / `ValueError` from a file, `ValueError` /
`OverflowError` from BytesIO)."""

from __future__ import annotations

import io

import pytest

from tests.oracle.canon import compare

from . import test_open_errors as cases
from .opcsupport import native, outcome


def upstream(kind: str, path, data: bytes):
    from pptx.package import Package

    def run():
        src = {
            "path": lambda: str(path),
            "file": lambda: open(path, "rb"),  # noqa: SIM115 - closed below
            "bytesio": lambda: io.BytesIO(data),
        }[kind]()
        out = io.BytesIO()
        try:
            Package.open(src).save(out)
        finally:
            if hasattr(src, "close"):
                src.close()
        return out.getvalue()

    return outcome(run)


def native_outcome(kind: str, path, data: bytes):
    n = native()
    if kind == "path":
        return outcome(n._pkg_roundtrip_path, str(path))
    return outcome(n._pkg_roundtrip, data, kind == "file")


@pytest.mark.parametrize("kind", ["path", "file", "bytesio"])
@pytest.mark.parametrize("label", sorted(cases.CASES))
def test_source_kinds_like_upstream(tmp_path, label, kind):
    data = cases.CASES[label]
    path = tmp_path / "deck.pptx"
    path.write_bytes(data)
    want = upstream(kind, path, data)
    got = native_outcome(kind, path, data)
    if want[0] == "ok":
        assert got[0] == "ok", got
        assert compare(want[1], got[1]) == []
    else:
        assert got == want


def test_negative_and_huge_seeks_differ_by_kind(tmp_path):
    path = tmp_path / "deck.pptx"
    for label, by_kind in {
        "central directory offset past its start": {
            "path": "OSError",
            "file": "OSError",
            "bytesio": "ValueError",
        },
        "zip64 header offset near u64 max": {
            "path": "ValueError",
            "file": "ValueError",
            "bytesio": "OverflowError",
        },
    }.items():
        data = cases.CASES[label]
        path.write_bytes(data)
        for kind, cls in by_kind.items():
            got = native_outcome(kind, path, data)
            assert got[:2] == ("raised", cls), (label, kind, got)
