"""Members whose declared size is tiny but whose stream inflates to hundreds of MB: native
memory stays bounded while the whole stream is still decoded (errors anywhere surface)."""

from __future__ import annotations

import subprocess
import sys

import pytest

CHILD = r"""
import bz2, io, lzma, resource, struct, sys, zipfile, zlib
from opcsupport import raw_zip, entries_of, REPO
from rusty_pptx import _native

method = int(sys.argv[1])
N = 256 << 20
chunk = b"\0" * (1 << 20)
if method == 12:
    c = bz2.BZ2Compressor(9)
    comp = b"".join(c.compress(chunk) for _ in range(N >> 20)) + c.flush()
elif method == 14:
    props = lzma._encode_filter_properties({"id": lzma.FILTER_LZMA1})
    c = lzma.LZMACompressor(lzma.FORMAT_RAW, filters=[lzma._decode_filter_properties(lzma.FILTER_LZMA1, props)])
    comp = struct.pack("<BBH", 9, 4, len(props)) + props + b"".join(c.compress(chunk) for _ in range(N >> 20)) + c.flush()
else:
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    comp = b"".join(c.compress(chunk) for _ in range(N >> 20)) + c.flush()
deck = (REPO / "tests" / "corpus" / "upstream" / "minimal.pptx").read_bytes()
data = raw_zip(entries_of(deck) + [{"name": "bomb.bin", "data": b"\0" * 5, "method": method, "payload": comp}])
del comp, c
def peak():
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    scale = 1 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
before = peak()
_native._pkg_roundtrip(data)
print(peak() - before)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="resource module")
@pytest.mark.parametrize("method", [8, 12, 14], ids=["deflate", "bzip2", "lzma"])
def test_bomb_member_memory_is_bounded(method):
    import pathlib

    here = pathlib.Path(__file__).parent
    done = subprocess.run(
        [sys.executable, "-c", CHILD, str(method)],
        capture_output=True,
        text=True,
        cwd=here,
        env={"PYTHONPATH": f"{here}:{here.parent}", **__import__("os").environ},
        check=True,
    )
    grown = int(done.stdout.strip())
    assert grown < 64 << 20, (
        f"peak RSS grew by {grown / 2**20:.0f} MiB for a 256 MiB stream"
    )
