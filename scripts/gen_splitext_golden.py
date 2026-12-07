"""Write the golden table of `os.path.splitext(name)[1].lstrip(".")` for posixpath and ntpath
that `rusty-pptx-core`'s `media::splitext_ext` is tested against."""

import json
import ntpath
import pathlib
import posixpath

OUT = (
    pathlib.Path(__file__).resolve().parents[1]
    / "crates/rusty-pptx-core/src/media/splitext.json"
)
PREFIXES = ["", "d/", "d.e/", "d\\", "d.e\\", ".d/", "C:\\", "C:"]
BASES = [
    "",
    "a",
    ".a",
    "..a",
    "a.",
    "a..",
    ".",
    "..",
    "...",
    "a.b",
    "a.b.c",
    ".a.b",
    "a. b",
    "\u00e9.\u00fc",
]
SUFFIXES = ["", "/", "\\"]


def main() -> None:
    names = [p + b + s for p in PREFIXES for b in BASES for s in SUFFIXES]
    rows = [
        {
            "name": n,
            "posix": posixpath.splitext(n)[1].lstrip("."),
            "nt": ntpath.splitext(n)[1].lstrip("."),
        }
        for n in names
    ]
    OUT.write_text(
        json.dumps(rows, indent=0, ensure_ascii=True) + "\n", encoding="ascii"
    )
    print(f"{len(rows)} names -> {OUT}")


if __name__ == "__main__":
    main()
