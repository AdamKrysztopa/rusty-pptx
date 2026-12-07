#!/usr/bin/env python3
"""Recheck T33b Rust table expectations against python-pptx 1.0.2 and CPython.

Run with `.venv-oracle/bin/python scripts/probe_t33b_provenance.py` after oracle_envs.py.
The Rust table is the input corpus and expectation, so all rows (including failures) are checked.
"""

from __future__ import annotations

import ast
import pathlib
import re
import sys

import pptx
from pptx.oxml import simpletypes
from pptx.oxml.coreprops import CT_CoreProperties

ROOT = pathlib.Path(__file__).resolve().parents[1]
STRING = r'"(?:\\.|[^"\\])*"'


def table(path, function, fields):
    source = (ROOT / path).read_text()
    body = source.split(f"fn {function}()", 1)[1].split("];", 1)[0]
    pattern = r"\(\s*" + r"\s*,\s*".join(fields) + r"\s*,?\s*\)"
    return re.findall(pattern, body)


def text(value):
    return ast.literal_eval(value)


def outcome(fn, value, render):
    try:
        return render(fn(value))
    except Exception as exc:  # noqa: BLE001 - exception is the observed result
        return f"{type(exc).__name__}: {exc}"


def main():
    assert pptx.__version__ == "1.0.2", pptx.__version__
    assert sys.version_info[:2] == (3, 13), sys.version
    source = "crates/rusty-pptx-core/src/oxml/simpletype_table_tests.rs"
    rows = table(
        source,
        "to_xml_matches_python_pptx_at_every_boundary",
        [f"({STRING})", r"V::([IFS])\(([^)]*)\)", f"({STRING})"],
    )
    assert len(rows) == 194, len(rows)
    for name, kind, value, expected in rows:
        value = {"f64::NAN": "nan", "f64::INFINITY": "inf"}.get(value, value)
        value = {"I": int, "F": float, "S": text}[kind](value)
        got = outcome(
            getattr(simpletypes, text(name)).to_xml, value, lambda x: f"ok:{x}"
        )
        assert got == text(expected), (name, value, got, text(expected))
    print(f"to_xml: {len(rows)} rows agree")
    rows = table(source, "from_xml_matches_python_pptx", [f"({STRING})"] * 3)
    assert len(rows) == 70, len(rows)
    for name, value, expected in rows:
        got = outcome(
            getattr(simpletypes, text(name)).convert_from_xml,
            text(value),
            lambda x: f"ok:{type(x).__name__}:{x!r}",
        )
        assert got == text(expected), (name, value, got, text(expected))
    print(f"convert_from_xml: {len(rows)} rows agree")
    rows = table(
        "crates/rusty-pptx-core/src/coreprops/tests.rs",
        "t33b_w3cdtf_calendar_edges_match_python_pptx",
        [f"({STRING})"] * 2,
    )
    assert rows
    for value, expected in rows:
        got = outcome(
            CT_CoreProperties._parse_W3CDTF_to_datetime,
            text(value),
            lambda x: f"ok:{x.isoformat()}",
        )
        assert got == text(expected), (value, got, text(expected))
    print(f"W3CDTF: {len(rows)} rows agree")
    inputs = [
        "it's",
        'say "hi"',
        "both ' and \"",
        "a\\b",
        "line\nbreak\r\t",
        "\x01\x7f",
        "\x1fx ",
        "é",
    ]
    expected = [
        '"it\'s"',
        "'say \"hi\"'",
        "'both \\' and \"'",
        "'a\\\\b'",
        "'line\\nbreak\\r\\t'",
        "'\\x01\\x7f'",
        "'\\x1fx '",
        "'é'",
    ]
    assert list(map(repr, inputs)) == expected
    print(f"CPython repr: {len(inputs)} cases agree")


if __name__ == "__main__":
    main()
