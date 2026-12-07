"""Build the seed corpora under fuzz/corpus/ (gitignored) from tests/corpus, the XML parser's
fuzz-smoke seeds and the generated images.

    uv run python fuzz/seeds.py [TARGET ...]
"""

from __future__ import annotations

import ast
import hashlib
import pathlib
import sys
import zipfile

FUZZ = pathlib.Path(__file__).resolve().parent
REPO = FUZZ.parent
sys.path.append(str(REPO))

from tests.oracle import images

MAX_LEN = {
    "xml_parse": 65536,
    "package_open": 262144,
    "fast_parse": 262144,
    "fast_lean": 262144,
    "image_probe": 65536,
    "xpath": 4096,
}
SEPARATOR = b"\x00PK\x00"
DECKS = sorted((REPO / "tests" / "corpus" / "upstream").glob("*.ppt*"))
MEDIA = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".wmf", ".emf")

EXPRESSIONS = (
    "//a:t",
    ".//p:cNvPr/@id",
    "p:cSld/p:spTree/*",
    "//p:sp[1] | //p:pic[last()]",
    "count(//*[@id > 1])",
    "string(.//a:t)",
    "//*[local-name()='t'][position() mod 2 = 1]/text()",
    "./ancestor-or-self::*/following-sibling::node()",
    "sum(//@id) div count(//@id)",
    "concat(name(.), substring-before('a-b', '-'), translate('abc','abc','AB'))",
    "id('x')/..",
    "boolean(//comment() | //processing-instruction('pi'))",
    "(//a:r)[last()]/preceding::a:t[1]",
    "normalize-space(//a:t) = ' x ' and not(false())",
    "number('0x1') + ceiling(1.5) * -floor(-2.5) - round(-0.5)",
    "//namespace::*",
    "$v",
    "key('a')",
)
DOCUMENT = (
    b"<p:sld xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' "
    b"xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'>"
    b"<p:cSld><p:spTree><!--c--><?pi d?><p:sp><p:cNvPr id='2' name='x'/><a:p><a:r>"
    b"<a:t> x </a:t></a:r></a:p></p:sp>tail<p:pic><p:cNvPr id='3'/></p:pic>"
    b"</p:spTree></p:cSld></p:sld>"
)


def smoke_seeds() -> list:
    """`SEEDS` of tests/xml/test_fuzz_smoke.py, read without importing the hooks-lane module."""
    path = REPO / "tests" / "xml" / "test_fuzz_smoke.py"
    for node in ast.parse(path.read_text("utf-8")).body:
        if isinstance(node, ast.Assign) and node.targets[0].id == "SEEDS":
            return [
                eval(compile(ast.Expression(e), str(path), "eval"), {})
                for e in node.value.elts
            ]
    raise SystemExit(f"no SEEDS in {path}")


def members(deck: pathlib.Path) -> list:
    with zipfile.ZipFile(deck) as z:
        return [(n, z.read(n)) for n in z.namelist()]


def xml_parse():
    yield from smoke_seeds()
    for deck in DECKS:
        for name, data in members(deck):
            if name.endswith((".xml", ".rels")):
                yield data


def package_open():
    for deck in DECKS:
        yield b"\x00" + deck.read_bytes()
        found = members(deck)
        parts = [name.encode() + b"\n" + data for name, data in found]
        yield b"\x01" + SEPARATOR.join(parts)
        # Only what the loader needs to reach a few parts: small enough to mutate.
        core = [
            p
            for p in parts
            if p.startswith((b"[Content", b"_rels/", b"ppt/presentation", b"ppt/_rels"))
        ]
        yield b"\x01" + SEPARATOR.join(core)


def fast_parse():
    yield from package_open()


def fast_lean():
    yield from package_open()


def image_probe():
    for name in dir(images):
        build = getattr(images, name)
        if callable(build) and getattr(build, "__module__", "") == images.__name__:
            try:
                data = build()
            except TypeError:
                continue
            if isinstance(data, bytes):
                yield data
    for deck in DECKS:
        for name, data in members(deck):
            if name.lower().endswith(MEDIA):
                yield data
    for folder in ("features/steps/test_files", "tests/test_files"):
        for path in sorted((REPO / folder).rglob("*")):
            if path.suffix.lower() in MEDIA:
                yield path.read_bytes()


def xpath():
    for expression in EXPRESSIONS:
        yield expression.encode() + b"\n" + DOCUMENT
    for data in smoke_seeds():
        yield b"//*|//@*|//text()\n" + data


def build(target: str, out: pathlib.Path | None = None) -> int:
    """Write the seeds that fit the target's `-max_len`; the count of distinct files."""
    if out is None:
        out = FUZZ / "corpus" / target
    out.mkdir(parents=True, exist_ok=True)
    written = set()
    for data in globals()[target]():
        if len(data) <= MAX_LEN[target]:
            name = "seed-" + hashlib.sha256(data).hexdigest()[:20]
            (out / name).write_bytes(data)
            written.add(name)
    return len(written)


if __name__ == "__main__":
    for target in sys.argv[1:] or MAX_LEN:
        print(f"{target}: {build(target)} seeds")
