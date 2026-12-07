"""Shared helpers for the XML-layer differential tests: lxml as configured by python-pptx
versus the native parser's test hooks."""

from __future__ import annotations

import functools
import importlib.util
import io
import pathlib
import re
import sys
import tarfile
import zipfile
from dataclasses import dataclass
from urllib.parse import unquote

from lxml import etree

TESTS = pathlib.Path(__file__).resolve().parents[1]
REPO = TESTS.parent
CORPUS = TESTS / "corpus" / "upstream"

XMLTS_URL = "https://www.w3.org/XML/Test/xmlts20130923.tar.gz"
XMLTS_SHA256 = "9b61db9f5dbffa545f4b8d78422167083a8568c59bd1129f94138f936cf6fc1f"

CT_NS = "{http://schemas.openxmlformats.org/package/2006/content-types}"
_POSITION = re.compile(r", line \d+, column \d+$")


def native():
    from rusty_pptx import _native

    if not hasattr(_native, "_xml_check"):
        raise RuntimeError(
            "rusty_pptx._native lacks the XML test hooks: "
            "build with `maturin develop --release --features test-hooks`"
        )
    return _native


def oxml_parser() -> etree.XMLParser:
    """`pptx.oxml.oxml_parser` without the element class lookup."""
    return etree.XMLParser(remove_blank_text=True, resolve_entities=False)


@dataclass(frozen=True)
class Outcome:
    """Accepted with serialized bytes, or rejected with (message, line, column)."""

    output: bytes | None = None
    error: tuple[str, int, int] | None = None


def lxml_outcome(data: bytes) -> Outcome:
    try:
        root = etree.fromstring(data, oxml_parser())
    except etree.XMLSyntaxError as e:
        line, col = e.position
        return Outcome(error=(_POSITION.sub("", e.msg), line, col))
    return Outcome(output=etree.tostring(root, encoding="UTF-8", standalone=True))


def native_outcome(data: bytes) -> Outcome:
    try:
        out = native()._xml_roundtrip(data)
    except SyntaxError as e:
        return Outcome(error=(e.args[0], e.lineno, e.offset))
    return Outcome(output=out)


def _vendor():
    spec = importlib.util.spec_from_file_location(
        "vendor_upstream", REPO / "scripts" / "vendor_upstream.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("vendor_upstream", module)
    spec.loader.exec_module(module)
    return module


@functools.cache
def xmlts_root() -> pathlib.Path:
    """The pinned W3C XML Test Suite, unpacked once next to the vendor cache."""
    vendor = _vendor()
    archive = vendor.fetch(vendor.Download("xmlts20130923", XMLTS_URL, XMLTS_SHA256))
    dest = vendor.cache_dir() / f"xmlts-{XMLTS_SHA256[:16]}"
    root = dest / "xmlconf"
    if not (root / "xmlconf.xml").is_file():
        dest.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive) as tar:
            tar.extractall(dest, filter="data")
    return root


@dataclass(frozen=True)
class W3CCase:
    id: str
    type: str
    path: pathlib.Path


@functools.cache
def xmlts_cases() -> tuple[W3CCase, ...]:
    """Well-formedness cases: every not-wf test and every standalone valid test."""
    root = xmlts_root()
    parser = etree.XMLParser(load_dtd=True, resolve_entities=True, no_network=True)
    catalog = etree.parse(str(root / "xmlconf.xml"), parser)
    cases = []
    for test in catalog.iter("TEST"):
        kind = test.get("TYPE")
        if not (
            kind == "not-wf"
            or (kind == "valid" and test.get("ENTITIES", "none") == "none")
        ):
            continue
        base = "".join(
            a.get("{http://www.w3.org/XML/1998/namespace}base") or ""
            for a in reversed(list(test.iterancestors()))
        )
        path = root / base / test.get("URI")
        if not path.exists():
            # the catalog files eduni/misc under a base that does not exist
            path = (
                root
                / base.replace("eduni/namespaces/misc/", "eduni/misc/")
                / test.get("URI")
            )
        cases.append(W3CCase(test.get("ID"), kind, path))
    return tuple(cases)


def content_types(z: zipfile.ZipFile) -> tuple[dict[str, str], dict[str, str]]:
    root = etree.fromstring(z.read("[Content_Types].xml"))
    defaults = {
        d.get("Extension").lower(): d.get("ContentType")
        for d in root.iter(f"{CT_NS}Default")
    }
    overrides = {
        unquote(o.get("PartName")).lower(): o.get("ContentType")
        for o in root.iter(f"{CT_NS}Override")
    }
    return defaults, overrides


def member_content_type(name: str, defaults: dict, overrides: dict) -> str | None:
    override = overrides.get("/" + name.lower())
    if override:
        return override
    return defaults.get(name.rsplit(".", 1)[-1].lower())


def corpus_decks() -> list[pathlib.Path]:
    return sorted(
        p for p in CORPUS.iterdir() if p.suffix in {".pptx", ".pptm", ".potx", ".ppsx"}
    )


def read_zip(path: pathlib.Path) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(path.read_bytes()))
