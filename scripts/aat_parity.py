#!/usr/bin/env python3
"""Compare the autohinter's port of HarfBuzz's `morx`/`mort` sanitizer with HarfBuzz.

    aat_parity.py --probe PATH [--fonts DIR ...] [--cases N] [--seed S]

Takes the `morx` and `mort` tables of the first face of every font under the macOS font
directories (or --fonts), damages copies of them (byte edits, cut-offs, header fields set
to 0 or 0xFFFFFFFF) and asks both sides whether the table is kept:
`hb_aat_layout_has_substitution` of Pillow 13.0.0's own libharfbuzz (through ctypes, on a
font made of `maxp` and the table) and the `aat_presence` example of rusty-pptx-core
(`cargo build --release -p rusty-pptx-core --example aat_presence`). Prints the cases
where they differ and exits 1 if there are any. Needs Pillow 13.0.0.
"""

from __future__ import annotations

import argparse
import ctypes as C
import glob
import os
import pathlib
import random
import struct
import subprocess
import sys
import tempfile

import PIL

ROOTS = ["/System/Library/Fonts", "/Library/Fonts", "~/Library/Fonts"]
EXTS = ("ttf", "otf", "ttc", "otc")
FIELDS = (0, 0xFFFFFFFF, 1, 0x7FFFFFFF, 0x10000)


def face_tables(data: bytes) -> dict[bytes, bytes]:
    start = struct.unpack_from(">I", data, 12)[0] if data[:4] == b"ttcf" else 0
    count = struct.unpack_from(">H", data, start + 4)[0]
    found = {}
    for i in range(count):
        tag, _, off, length = struct.unpack_from(">4sIII", data, start + 12 + 16 * i)
        found.setdefault(tag, data[off : off + length])
    return found


def sfnt(tables: dict[bytes, bytes]) -> bytes:
    count = len(tables)
    head = struct.pack(">I4H", 0x10000, count, 0, 0, 0)
    offset = 12 + 16 * count
    directory, body = b"", b""
    for tag, data in sorted(tables.items()):
        directory += struct.pack(">4sIII", tag, 0, offset, len(data))
        body += data + bytes(-len(data) % 4)
        offset += (len(data) + 3) & ~3
    return head + directory + body


def damage(rng: random.Random, table: bytes) -> bytes:
    data = bytearray(table)
    kind = rng.randrange(4)
    if kind == 0:
        for _ in range(rng.choice((1, 1, 2, 4, 16))):
            at = rng.randrange(min(len(data), 96 if rng.random() < 0.7 else len(data)))
            data[at] = rng.choice((0, 0xFF, rng.randrange(256)))
    elif kind == 1:
        del data[rng.randrange(len(data)) :]
    elif kind == 2:
        for _ in range(rng.choice((1, 2))):
            at = rng.randrange(0, max(1, min(len(data), 400) - 4)) & ~1
            size = rng.choice((2, 4))
            value = rng.choice(FIELDS) & ((1 << (8 * size)) - 1)
            data[at : at + size] = value.to_bytes(size, "big")
    else:
        at = rng.randrange(len(data))
        data[at : at + rng.randrange(1, 64)] = bytes(
            rng.randrange(256) for _ in range(rng.randrange(1, 64))
        )
    return bytes(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", required=True)
    parser.add_argument("--fonts", nargs="*")
    parser.add_argument("--cases", type=int, default=20000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    hb = C.CDLL(str(pathlib.Path(PIL.__file__).parent / ".dylibs/libharfbuzz.0.dylib"))
    hb.hb_blob_create.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_void_p, C.c_void_p]
    hb.hb_blob_create.restype = C.c_void_p
    hb.hb_face_create.argtypes = [C.c_void_p, C.c_uint]
    hb.hb_face_create.restype = C.c_void_p
    hb.hb_aat_layout_has_substitution.argtypes = [C.c_void_p]
    hb.hb_aat_layout_has_substitution.restype = C.c_int
    hb.hb_face_destroy.argtypes = [C.c_void_p]
    hb.hb_blob_destroy.argtypes = [C.c_void_p]

    def oracle(font: bytes) -> bool:
        blob = hb.hb_blob_create(font, len(font), 0, None, None)
        face = hb.hb_face_create(blob, 0)
        kept = bool(hb.hb_aat_layout_has_substitution(face))
        hb.hb_face_destroy(face)
        hb.hb_blob_destroy(blob)
        return kept

    paths: set[str] = set()
    for root in args.fonts or ROOTS:
        for ext in EXTS:
            paths |= set(
                glob.glob(f"{os.path.expanduser(root)}/**/*.{ext}", recursive=True)
            )
    sources = []
    for path in sorted(paths):
        data = pathlib.Path(path).read_bytes()
        try:
            tables = face_tables(data)
        except struct.error:
            continue
        glyphs = (
            struct.unpack_from(">H", tables[b"maxp"], 4)[0] if b"maxp" in tables else 0
        )
        for tag, kind in ((b"morx", 0), (b"mort", 1)):
            if tag in tables and tables[b"maxp"][:4] in (
                b"\x00\x01\x00\x00",
                b"\x00\x00\x50\x00",
            ):
                sources.append((path, tag, kind, glyphs, tables[tag], tables[b"maxp"]))
    hb.hb_version_string.restype = C.c_char_p
    print(
        f"{len(sources)} tables of {len(paths)} fonts, HarfBuzz {hb.hb_version_string().decode()}"
    )
    rng = random.Random(args.seed)
    with tempfile.TemporaryDirectory() as tmp:
        cases = []
        for n in range(args.cases):
            path, tag, kind, glyphs, table, maxp = sources[n % len(sources)]
            table = table if n < len(sources) else damage(rng, table)
            expected = oracle(sfnt({b"maxp": maxp, tag: table}))
            name = f"c{n:06d}"
            (pathlib.Path(tmp) / name).write_bytes(
                struct.pack(">IB", glyphs, kind) + table
            )
            cases.append((name, path, tag, expected))
        run = subprocess.run(
            [args.probe, tmp], capture_output=True, text=True, check=True
        )
    got = {line.split()[0]: line.split()[1] == "1" for line in run.stdout.splitlines()}
    different = [(n, p, t, e) for n, p, t, e in cases if got[n] != e]
    kept = sum(e for *_, e in cases)
    print(f"{len(cases)} cases, HarfBuzz keeps {kept}, differing {len(different)}")
    for name, path, tag, expected in different[:20]:
        print(
            f"  {name} {tag.decode()} of {path}: HarfBuzz {expected}, ported {not expected}"
        )
    return 1 if different else 0


if __name__ == "__main__":
    sys.exit(main())
