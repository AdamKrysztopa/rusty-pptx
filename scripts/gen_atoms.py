"""Generate crates/rusty-pptx-core/src/xml/atoms.rs: the static name table behind `Atom`.

The vocabulary is every element, attribute and prefix name in contracts/oxml.json, the
upstream namespace table, and every name and namespace URI in the public decks (the upstream
corpus, python-pptx's own templates, the bench fixtures). Lookup is a two-level perfect hash
whose hash function is mirrored by `name::hash` in Rust.

    uv run python scripts/gen_atoms.py           # regenerate
    uv run python scripts/gen_atoms.py --check   # fail if the committed file is stale
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import re
import sys
import zipfile

REPO = pathlib.Path(__file__).resolve().parents[1]
OUT = REPO / "crates" / "rusty-pptx-core" / "src" / "xml" / "atoms.rs"
NS_RS = REPO / "crates" / "rusty-pptx-core" / "src" / "xml" / "ns.rs"

MASK = (1 << 64) - 1
K0 = 0x9E3779B97F4A7C15
K1 = 0x517CC1B727220A95
K2 = 0xC2B2AE3D27D4EB4F
K3 = 0xFF51AFD7ED558CCD

XML_NS = "http://www.w3.org/XML/1998/namespace"
XMLNS_NS = "http://www.w3.org/2000/xmlns/"
# names the parsers and tree code ask for by value
FIXED = ["", "comment", "xml", "xmlns", XML_NS, XMLNS_NS, "_"]
DECK_SUFFIXES = {".pptx", ".pptm", ".potx", ".ppsx", ".xlsx", ".docx"}
XML_SUFFIXES = (".xml", ".rels", ".vml")


def rotl(x: int, r: int) -> int:
    return ((x << r) | (x >> (64 - r))) & MASK


def name_hash(b: bytes) -> int:
    h = (len(b) * K0) & MASK
    for i in range(0, len(b), 8):
        w = int.from_bytes(b[i : i + 8].ljust(8, b"\0"), "little")
        h = ((rotl(h, 5) ^ w) * K1) & MASK
    h ^= h >> 32
    h = (h * K0) & MASK
    h ^= h >> 29
    return h


def slot_of(h: int, disp: int, m: int) -> int:
    s = ((h ^ ((disp * K2) & MASK)) * K3) & MASK
    s ^= s >> 33
    return s % m


def build_phf(names: list[str]) -> tuple[list[int], list[int]]:
    n = len(names)
    buckets_n = max(1, n // 3)
    m = n + n // 4 + 1
    hashes = [name_hash(s.encode()) for s in names]
    buckets: list[list[int]] = [[] for _ in range(buckets_n)]
    for i, h in enumerate(hashes):
        buckets[(h >> 40) % buckets_n].append(i)
    disp = [0] * buckets_n
    slots = [None] * m
    order = sorted(range(buckets_n), key=lambda b: -len(buckets[b]))
    for b in order:
        keys = buckets[b]
        if not keys:
            continue
        for d in range(1 << 16):
            taken = [slot_of(hashes[k], d, m) for k in keys]
            if len(set(taken)) == len(taken) and all(slots[t] is None for t in taken):
                for k, t in zip(keys, taken):
                    slots[t] = k
                disp[b] = d
                break
        else:
            raise SystemExit(f"no displacement for bucket {b}")
    return disp, [0xFFFF if s is None else s for s in slots]


def split_tag(tag: str) -> list[str]:
    return tag.split(":") if ":" in tag else [tag]


def oxml_names() -> set[str]:
    rows = json.loads((REPO / "contracts" / "oxml.json").read_text())["rows"]
    out: set[str] = set()
    for r in rows:
        for t in r.get("tags", []):
            out.update(split_tag(t))
        if r.get("tag"):
            out.update(split_tag(r["tag"]))
        for t in r.get("successors", []):
            out.update(split_tag(t))
        if r.get("attribute"):
            out.update(split_tag(r["attribute"]))
    return out


def upstream_ns() -> set[str]:
    out: set[str] = set()
    for pfx, uri in re.findall(r'\("([^"]+)",\s*"([^"]+)"\)', NS_RS.read_text()):
        out.add(pfx)
        out.add(uri)
    return out


def public_decks() -> list[pathlib.Path]:
    import pptx

    dirs = [
        REPO / "tests" / "corpus" / "upstream",
        REPO / "bench" / "fixtures",
        pathlib.Path(pptx.__file__).parent / "templates",
    ]
    return sorted(
        p for d in dirs if d.is_dir() for p in d.iterdir() if p.suffix in DECK_SUFFIXES
    )


def public_xml() -> list[bytes]:
    import pptx

    out = []
    for deck in public_decks():
        with zipfile.ZipFile(io.BytesIO(deck.read_bytes())) as z:
            out.extend(z.read(n) for n in z.namelist() if n.endswith(XML_SUFFIXES))
    tdir = pathlib.Path(pptx.__file__).parent / "templates"
    out.extend(p.read_bytes() for p in sorted(tdir.glob("*.xml")))
    return out


def document_names(data: bytes) -> set[str]:
    from lxml import etree

    out: set[str] = set()
    try:
        root = etree.fromstring(data, etree.XMLParser(resolve_entities=False))
    except etree.XMLSyntaxError:
        return out
    for el in root.iter():
        if isinstance(el.tag, str):
            q = etree.QName(el)
            out.add(q.localname)
            if q.namespace:
                out.add(q.namespace)
            if el.prefix:
                out.add(el.prefix)
            for pfx, uri in el.nsmap.items():
                if pfx:
                    out.add(pfx)
                out.add(uri)
            for k in el.attrib:
                q = etree.QName(k)
                out.add(q.localname)
                if q.namespace:
                    out.add(q.namespace)
        elif el.tag is etree.PI:
            out.add(el.target)
    return out


def ascii_name(s: str) -> bool:
    return s.isascii() and len(s) <= 256


def vocabulary() -> list[str]:
    names = set(FIXED) | oxml_names() | upstream_ns()
    for data in public_xml():
        names |= document_names(data)
    return sorted(n for n in names if ascii_name(n))


def rust_str(s: str) -> str:
    return json.dumps(s)


def render(names: list[str]) -> str:
    disp, slots = build_phf(names)
    index = {s: i for i, s in enumerate(names)}
    lines = [
        "// @generated by scripts/gen_atoms.py; do not edit.",
        "//! Static names behind `Atom`: element, attribute and prefix names and namespace",
        "//! URIs of the OOXML vocabulary python-pptx touches, with a perfect hash over them.",
        "",
        f"pub(super) const N: usize = {len(names)};",
        f"pub(super) const BUCKETS: usize = {len(disp)};",
        f"pub(super) const SLOTS_N: usize = {len(slots)};",
    ]
    for label, s in [
        ("EMPTY", ""),
        ("COMMENT", "comment"),
        ("XML", "xml"),
        ("XML_NS", XML_NS),
    ]:
        lines.append(f"pub(super) const ID_{label}: u32 = {index[s]};")
    lines.append("")
    lines.append("pub(super) static NAMES: [&str; N] = [")
    lines.extend(f"    {rust_str(s)}," for s in names)
    lines.append("];")
    lines.append("")
    lines.append("pub(super) static DISP: [u16; BUCKETS] = [")
    lines.extend(
        "    " + ", ".join(str(d) for d in disp[i : i + 16]) + ","
        for i in range(0, len(disp), 16)
    )
    lines.append("];")
    lines.append("")
    lines.append("pub(super) static SLOTS: [u16; SLOTS_N] = [")
    lines.extend(
        "    " + ", ".join(str(s) for s in slots[i : i + 16]) + ","
        for i in range(0, len(slots), 16)
    )
    lines.append("];")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    names = vocabulary()
    if len(names) >= 0xFFFF:
        raise SystemExit("too many names for u16 slots")
    text = render(names)
    if args.check:
        if not OUT.exists() or OUT.read_text() != text:
            print(
                f"{OUT.relative_to(REPO)} is stale: run scripts/gen_atoms.py",
                file=sys.stderr,
            )
            return 1
        print(f"{OUT.relative_to(REPO)}: current ({len(names)} names)")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(REPO)} ({len(names)} names)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
