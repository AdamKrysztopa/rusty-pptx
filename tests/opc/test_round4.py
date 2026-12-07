"""Zstandard four-stream Huffman literals: the bytes libzstd's fast loop leaves behind in a
damaged section, and which loop the running libzstd uses (round 4, findings H1 and H2).

Every zstd case needs `compression.zstd` (CPython 3.14+); elsewhere the cases skip.
"""

from __future__ import annotations

import io
import json
import pathlib
import random

import pytest

from . import test_open_errors as cases
from .opcsupport import REPO, entries_of, native, outcome, raw_zip, upstream_open

zstd = pytest.importorskip("compression.zstd")

BASE = entries_of((REPO / "tests/corpus/upstream/minimal.pptx").read_bytes())
FRAMES = json.loads(
    (pathlib.Path(__file__).parent / "data/zstd_frames.json").read_text()
)


def compare(payload: bytes):
    try:
        data = zstd.ZstdDecompressor().decompress(payload)
    except Exception:  # noqa: BLE001 - the unpackable frame is the case
        data = cases.PAYLOAD
    pkg = raw_zip(
        [*BASE, {"name": "sample.bin", "method": 93, "payload": payload, "data": data}]
    )
    want = outcome(lambda: (upstream_open(pkg).save(io.BytesIO()), "saved")[1])
    got = outcome(lambda: (native()._pkg_roundtrip(pkg), "saved")[1])
    return want, got


def damaged_level19() -> bytes:
    payload = bytearray.fromhex(FRAMES["level19_no_checksum"]["frame"])
    payload[15] ^= 0x20
    return bytes(payload)


@pytest.fixture
def dispatch():
    hook = native()._zstd_huffman_dispatch
    yield hook
    hook("auto")


def test_huffman_accepted_stream_output():
    want, got = compare(damaged_level19())
    assert got == want


def test_huffman_dispatch_matches_running_libzstd(dispatch):
    payload = damaged_level19()
    want, got = compare(payload)
    assert got == want
    fast = want[0] == "ok"
    dispatch("fast")
    forced_fast = compare(payload)[1]
    dispatch("strict")
    forced_strict = compare(payload)[1]
    assert (forced_fast == want) is fast
    assert (forced_strict == want) is (not fast)
    assert "raised" in (forced_fast[0], forced_strict[0])


def mutated(name: str, count: int, seed: int):
    frame = bytes.fromhex(FRAMES[name]["frame"])
    rng = random.Random(seed)
    for _ in range(count):
        b = bytearray(frame)
        for _ in range(rng.choice([1, 1, 2])):
            at = rng.randrange(8, min(len(b), 900))
            b[at] ^= 1 << rng.randrange(8)
        yield bytes(b)


@pytest.mark.parametrize(
    "name", ["level19_no_checksum", "checksum_huffman_4stream", "no_content_size"]
)
def test_decoded_bytes_of_damaged_huffman_frames_match(name):
    accepted = 0
    for payload in mutated(name, 600, 4):
        want, got = compare(payload)
        accepted += want[0] == "ok"
        assert got == want, payload.hex()
    assert accepted > 0
