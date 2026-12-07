"""Seeded Zstandard mutation differential: frames of random data at several levels, damaged
at random, must decode to the bytes libzstd decodes (or fail with its text) on this CPU.

CI runs it on x86-64 runners with BMI2 (`RUSTY_PPTX_EXPECT_BMI2=1`), where libzstd takes the
assembly fast loop. The decoding test needs `compression.zstd` (CPython 3.14+) and skips without it; it stays
collectible everywhere because the divergence register names it.
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import platform
import random

import pytest

from . import test_open_errors as cases
from .opcsupport import REPO, entries_of, native, outcome, raw_zip, upstream_open


@pytest.fixture
def zstd():
    try:
        import compression.zstd as module
    except ImportError:
        return None
    return module


BASE = entries_of((REPO / "tests/corpus/upstream/minimal.pptx").read_bytes())
FRAMES = pathlib.Path(__file__).parent / "data/zstd_frames.json"
STORED = list(json.loads(FRAMES.read_text()).values())


def frames(rng: random.Random, zstd):
    out = []
    for _ in range(10):
        alpha = bytes(range(97, 97 + rng.choice([4, 8, 16, 40, 90])))
        weights = [rng.random() ** rng.choice([1, 3, 6]) + 0.001 for _ in alpha]
        data = bytes(
            rng.choices(alpha, weights, k=rng.choice([700, 3000, 9000, 40000, 140000]))
        )
        for level in rng.sample([1, 3, 5, 9, 15, 19, 22], 2):
            out.append(zstd.compress(data, level=level))
    return out


def decoded_or_default(payload: bytes, zstd):
    try:
        return zstd.ZstdDecompressor().decompress(payload)
    except Exception:  # noqa: BLE001 - the undecodable frame is the case
        return cases.PAYLOAD


def verdict(pkg: bytes):
    want = outcome(lambda: (upstream_open(pkg).save(io.BytesIO()), "saved")[1])
    got = outcome(lambda: (native()._pkg_roundtrip(pkg), "saved")[1])
    return want, got


@pytest.mark.parametrize("seed", [101, 102, 103])
def test_damaged_frames_decode_like_libzstd(seed, zstd):
    rng = random.Random(seed)
    pool = frames(rng, zstd) if zstd else [bytes.fromhex(f["frame"]) for f in STORED]
    accepted = 0
    for _ in range(1200 if zstd else 150):
        f = bytearray(rng.choice(pool))
        for _ in range(rng.choice([1, 1, 2, 3])):
            limit = min(len(f), rng.choice([40, 200, 800, 3000, 20000]))
            at = rng.randrange(5 if limit > 5 else 0, limit)
            if rng.random() < 0.7:
                f[at] ^= 1 << rng.randrange(8)
            else:
                f[at] = rng.randrange(256)
        payload = bytes(f)
        data = decoded_or_default(payload, zstd) if zstd else cases.PAYLOAD
        pkg = raw_zip(
            [
                *BASE,
                {"name": "sample.bin", "data": data, "method": 93, "payload": payload},
            ]
        )
        want, got = verdict(pkg)
        accepted += want[0] == "ok"
        assert got == want, payload.hex()
        if not zstd:
            assert want[:2] == ("raised", "NotImplementedError")
    assert accepted > 100 or not zstd


def test_this_runner_has_bmi2():
    if os.environ.get("RUSTY_PPTX_EXPECT_BMI2"):
        assert platform.machine().lower() in ("x86_64", "amd64")
        flags = pathlib.Path("/proc/cpuinfo").read_text()
        assert " bmi2" in flags
        return
    for mode in ("fast", "strict", "auto"):
        native()._zstd_huffman_dispatch(mode)
    with pytest.raises(ValueError):
        native()._zstd_huffman_dispatch("bogus")
