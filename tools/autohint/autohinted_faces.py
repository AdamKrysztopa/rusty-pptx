#!/usr/bin/env python3
"""List the faces under the macOS font directories that FreeType hints with its automatic
hinter: TrueType outlines (glyph locations), no `fpgm` and a `prep` of at most 7 bytes.
Face 0 of each file, as Pillow opens it by default."""

import glob
import os
import struct

ROOTS = ["/System/Library/Fonts", "/Library/Fonts", "~/Library/Fonts"]
EXTS = ("ttf", "otf", "ttc", "otc")


def tables(data):
    start = 0
    if data[:4] == b"ttcf":
        start = struct.unpack(">I", data[12:16])[0]
    count = struct.unpack(">H", data[start + 4 : start + 6])[0]
    out = {}
    for i in range(count):
        tag, _, offset, length = struct.unpack(
            ">4sIII", data[start + 12 + 16 * i : start + 28 + 16 * i]
        )
        out.setdefault(tag, (offset, length))
    return out


def main():
    found = set()
    for root in ROOTS:
        for ext in EXTS:
            for variant in (ext, ext.upper()):
                found |= set(
                    glob.glob(
                        os.path.expanduser(f"{root}/**/*.{variant}"), recursive=True
                    )
                )
    for path in sorted(found):
        try:
            with open(path, "rb") as handle:
                data = handle.read()
            t = tables(data)
        except (OSError, struct.error):
            continue
        if (
            b"glyf" in t
            and b"loca" in t
            and b"fpgm" not in t
            and t.get(b"prep", (0, 0))[1] <= 7
        ):
            print(path)


if __name__ == "__main__":
    main()
