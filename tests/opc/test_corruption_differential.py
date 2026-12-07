"""Damaged Zstandard and LZMA members: native and python-pptx agree on the verdict, the
exception and its text, for frames mutated at random and at every byte of their headers.

Zstandard needs `compression.zstd` (CPython 3.14+) to decode anything; elsewhere both sides
raise the same `NotImplementedError`, so the comparison still holds but proves little.
"""

from __future__ import annotations

import io
import json
import pathlib
import random

import pytest

from . import test_open_errors as cases
from .opcsupport import REPO, entries_of, native, outcome, raw_zip, upstream_open

BASE = entries_of((REPO / "tests/corpus/upstream/minimal.pptx").read_bytes())
FRAMES = json.loads(
    (pathlib.Path(__file__).parent / "data/zstd_frames.json").read_text()
)


def verdict(data: bytes):
    want = outcome(lambda: (upstream_open(data).save(io.BytesIO()), "saved")[1])
    got = outcome(lambda: (native()._pkg_roundtrip(data), "saved")[1])
    return want, got


def member(method: int, payload: bytes, data: bytes) -> bytes:
    return raw_zip(
        [
            *BASE,
            {"name": "sample.bin", "data": data, "method": method, "payload": payload},
        ]
    )


def mutations(payload: bytes, rng: random.Random, count: int, head: int):
    for i in range(count):
        b = bytearray(payload)
        kind = i % 5
        if kind in (0, 1):
            at = rng.randrange(len(b)) if i % 2 else rng.randrange(min(len(b), head))
            b[at] ^= 1 << rng.randrange(8)
        elif kind == 2:
            at = rng.randrange(len(b)) if i % 3 else rng.randrange(min(len(b), head))
            b[at] = rng.randrange(256)
        elif kind == 3:
            del b[rng.randrange(len(b) + 1) :]
        else:
            b += bytes(rng.randrange(256) for _ in range(rng.randrange(1, 20)))
        yield bytes(b)


def zstd_frames():
    frames = {
        name: (bytes.fromhex(v["frame"]), bytes.fromhex(v["data"]))
        for name, v in FRAMES.items()
    }
    try:
        from compression import zstd
    except ImportError:
        return frames
    rng = random.Random(7)
    words = [
        bytes(rng.choices(b"abcdefghij", k=rng.randrange(2, 9))) for _ in range(300)
    ]
    checksum = {zstd.CompressionParameter.checksum_flag: 1}
    text = b" ".join(rng.choice(words) for _ in range(40000))
    frames["streamed_blocks"] = (zstd.compress(text, options=checksum), text)
    noise = bytes(rng.randrange(256) for _ in range(150000))
    frames["raw_and_literal_blocks"] = (
        zstd.compress(noise[:70000] + text[:90000]),
        noise[:70000] + text[:90000],
    )
    return frames


FRAME_SET = zstd_frames()


@pytest.mark.parametrize("name", sorted(FRAME_SET))
def test_valid_zstd_frames_open(name):
    frame, data = FRAME_SET[name]
    want, got = verdict(member(93, frame, data))
    assert got == want


@pytest.mark.parametrize("name", sorted(FRAME_SET))
def test_damaged_zstd_frames_like_upstream(name):
    frame, data = FRAME_SET[name]
    rng = random.Random(name)
    count = 150 if len(frame) > 50_000 else 600
    subset = [0x00, 0x01, 0x08, 0x20, 0x24, 0x60, 0x64, 0x80, 0xA4, 0xE0, 0xFF]
    damaged = list(mutations(frame, rng, count, head=24))
    damaged += [
        frame[:at] + bytes([v]) + frame[at + 1 :]
        for at in range(5, min(len(frame), 16))
        for v in subset
    ]
    for payload in damaged:
        want, got = verdict(member(93, payload, data))
        assert got == want, payload[:40].hex()


def lzma_payloads():
    out = {}
    rng = random.Random(11)
    words = [
        bytes(rng.choices(b"klmnopqrstu", k=rng.randrange(2, 8))) for _ in range(100)
    ]
    for label, data in {
        "xml": cases.PAYLOAD,
        "words": b" ".join(rng.choice(words) for _ in range(400)),
        "noise": bytes(rng.randrange(256) for _ in range(120)),
        "run": b"z" * 4000,
    }.items():
        _, payload = cases.payload_of(cases.single(14, data))
        out[label] = (payload, data)
    return out


LZMA = lzma_payloads()


@pytest.mark.parametrize("label", sorted(LZMA))
def test_every_cut_of_an_lzma_member_like_upstream(label):
    payload, data = LZMA[label]
    for cut in range(len(payload) + 1):
        want, got = verdict(member(14, payload[:cut], data))
        assert got == want, cut


@pytest.mark.parametrize("label", sorted(LZMA))
def test_damaged_lzma_members_like_upstream(label):
    payload, data = LZMA[label]
    for damaged in mutations(payload, random.Random(label), 500, head=24):
        want, got = verdict(member(14, damaged, data))
        assert got == want, damaged[:40].hex()
