"""Huffman table logs 1-12 against libzstd, single and four streams, single- and
double-symbol decoders, new and repeated tables (round 5, finding N1).

Every case needs `compression.zstd` (CPython 3.14+); elsewhere the cases skip.
"""

from __future__ import annotations

import io
import pathlib
import random

import pytest

from .opcsupport import REPO, entries_of, native, outcome, raw_zip, upstream_open

zstd = pytest.importorskip("compression.zstd")

BASE = entries_of((REPO / "tests/corpus/upstream/minimal.pptx").read_bytes())
DATA = pathlib.Path(__file__).parent / "data"


def compare(payload: bytes):
    try:
        decoded = zstd.ZstdDecompressor().decompress(payload)
    except Exception:  # noqa: BLE001 - the undecodable frame is the case
        decoded = b"x"
    pkg = raw_zip(
        [
            *BASE,
            {"name": "sample.bin", "method": 93, "payload": payload, "data": decoded},
        ]
    )
    want = outcome(lambda: (upstream_open(pkg).save(io.BytesIO()), "saved")[1])
    got = outcome(lambda: (native()._pkg_roundtrip(pkg), "saved")[1])
    return want, got


def test_log12_repeated_x2_single_stream():
    frame = (DATA / "log12-32.zst").read_bytes()
    expected = bytes([12]) * 1024 + bytes(16) + bytes([12]) + bytes(15)
    assert zstd.ZstdDecompressor().decompress(frame) == expected
    want, got = compare(frame)
    assert want == ("ok", "saved")
    assert got == want


def frames_for(log: int):
    from .zstdframes import Table, draw, flat, frame, skewed

    rng = random.Random(log)
    table = Table(log)
    out = {}
    for profile, make in (("x2", skewed), ("x1", flat)):
        first = make(table, 900, rng)
        seconds = {
            "mixed": draw(table, 600, 0.5, rng),
        }
        for size in range(596, 600):
            seconds[f"long{size}"] = bytes(
                rng.choice(table.longest) for _ in range(size)
            )
        out[f"single-{profile}"] = frame([(table, first, 1, False)])
        out[f"four-{profile}"] = frame([(table, first, 4, False)])
        for kind, second in seconds.items():
            for count in (1, 4):
                out[f"four-{profile}-repeat-{kind}-{count}"] = frame(
                    [(table, first, 4, False), (table, second, count, True)]
                )
                out[f"single-{profile}-repeat-{kind}-{count}"] = frame(
                    [(table, first, 1, False), (table, second, count, True)]
                )
    return out


def flips(frame: bytes, rng: random.Random, count: int):
    for _ in range(count):
        b = bytearray(frame)
        for _ in range(rng.choice([1, 1, 2])):
            at = rng.randrange(8, len(b))
            b[at] ^= 1 << rng.randrange(8)
        yield bytes(b)


@pytest.mark.parametrize("log", range(1, 13))
def test_huffman_table_logs_match_libzstd(log):
    accepted = 0
    for name, frame in frames_for(log).items():
        want, got = compare(frame)
        assert want == ("ok", "saved"), name
        assert got == want, name
        for damaged in flips(frame, random.Random(f"{log}{name}"), 12):
            want, got = compare(damaged)
            accepted += want[0] == "ok"
            assert got == want, (name, damaged.hex())
    assert accepted > 0
