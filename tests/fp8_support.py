"""Shared by the FP8 tests: the private rewrite entry, what a ZIP holds member by member, and the
compatible and oracle saves it is compared with."""

from __future__ import annotations

import pathlib
import struct
import sys
import tempfile
import zipfile

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import oracle_envs

from tests import child_watch

DECK300 = REPO / "bench" / "fixtures" / "deck300.pptx"
UPSTREAM = REPO / "tests" / "corpus" / "upstream"
ORACLE_SAVE = REPO / "tests" / "fp8_oracle_save.py"
TITLE = 'Δ <&> "t" é'
CORE = "docProps/core.xml"
FIXED_DATE = (1980, 1, 1, 0, 0, 0)


def native():
    from rusty_pptx import _native

    return _native


def rewrite(src, dst, **kwargs):
    return native()._fast_zip_rewrite(str(src), str(dst), **kwargs)


def names(path) -> list[str]:
    with zipfile.ZipFile(path) as z:
        return z.namelist()


def member_bytes(path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as z:
        return {i.filename: z.read(i) for i in z.infolist()}


def raw_payload(path, info: zipfile.ZipInfo) -> bytes:
    """The bytes a member occupies in the file: what a raw copy must leave alone."""
    with open(path, "rb") as f:
        f.seek(info.header_offset)
        header = f.read(30)
        assert header[:4] == b"PK\x03\x04"
        name_len, extra_len = struct.unpack("<HH", header[26:30])
        f.seek(info.header_offset + 30 + name_len + extra_len)
        return f.read(info.compress_size)


def raw_members(path) -> dict[str, tuple]:
    """Per member: method, CRC, sizes, and the compressed bytes."""
    with zipfile.ZipFile(path) as z:
        return {
            i.filename: (
                i.compress_type,
                i.CRC,
                i.file_size,
                i.compress_size,
                raw_payload(path, i),
            )
            for i in z.infolist()
        }


def run_oracle_save(src, dst, title: str | None) -> None:
    args = [oracle_envs.venv_python(oracle_envs.ORACLE_VENV), "-I", str(ORACLE_SAVE)]
    args += [str(src), str(dst)] + ([title] if title is not None else [])
    verdict = child_watch.run([str(a) for a in args], 300)
    assert verdict.kind == "ok", verdict.stderr[-2000:]


def compatible_save(src, dst, title: str | None) -> None:
    import rusty_pptx

    prs = rusty_pptx.Presentation(str(src))
    if title is not None:
        prs.core_properties.title = title
    prs.save(str(dst))


def normalised(src, directory: pathlib.Path) -> pathlib.Path:
    """`src` after one compatible save: what a deck looks like once its XML and relationship
    parts have been written the way a save writes them."""
    out = directory / f"normalised-{pathlib.Path(src).name}"
    compatible_save(src, out, None)
    return out


def scratch() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="fp8-")
