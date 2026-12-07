#!/usr/bin/env python3
"""Generate crates/rusty-pptx-core/src/py_printable.rs: the code points `str.isprintable()`
rejects, per CPython minor 3.9-3.15, so `repr()` text built natively matches the running
interpreter (its Unicode database is fixed per minor).

    gen_printable.py               write the file; needs every minor (maintainers)
    gen_printable.py --check       compare the committed tables with the interpreters found here
                                   (at least the running one); CI runs this
    gen_printable.py --check --all the same, but every minor 3.9-3.15 must be present
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = REPO / "crates" / "rusty-pptx-core" / "src" / "py_printable.rs"
MINORS = range(9, 16)
PROBE = r"""
import json, sys, unicodedata
ranges, start = [], None
nd_ranges, nd_start = [], None
alpha_ranges, alpha_start = [], None
num_ranges, num_start = [], None
dec_zeros = []
for c in range(sys.maxunicode + 2):
    if c >= 0x7F:
        bad = c <= sys.maxunicode and not chr(c).isprintable()
        if bad and start is None:
            start = c
        if not bad and start is not None:
            ranges.append((start, c - 1))
            start = None
    if c <= sys.maxunicode:
        ch = chr(c)
        is_dec = ch.isdecimal()
        if is_dec and unicodedata.decimal(ch) == 0:
            dec_zeros.append(c)
        nd = ch.isdigit() and not is_dec
        is_a = ch.isalpha()
        is_n = ch.isnumeric()
    else:
        nd = False
        is_a = False
        is_n = False
    if nd and nd_start is None:
        nd_start = c
    if not nd and nd_start is not None:
        nd_ranges.append((nd_start, c - 1))
        nd_start = None
    if is_a and alpha_start is None:
        alpha_start = c
    if not is_a and alpha_start is not None:
        alpha_ranges.append((alpha_start, c - 1))
        alpha_start = None
    if is_n and num_start is None:
        num_start = c
    if not is_n and num_start is not None:
        num_ranges.append((num_start, c - 1))
        num_start = None
print(json.dumps({
    "version": sys.version.split()[0],
    "unicode": unicodedata.unidata_version,
    "ranges": ranges,
    "decimal_zeros": dec_zeros,
    "non_decimal_digits": nd_ranges,
    "alpha": alpha_ranges,
    "numeric": num_ranges,
}))
"""


def probe(minor: int, required: bool = True) -> dict | None:
    if minor == sys.version_info.minor and sys.version_info.major == 3:
        cmd = [sys.executable, "-c", PROBE]
    else:
        cmd = [
            "uv",
            "run",
            "--no-project",
            "--no-python-downloads",
            "--python",
            f"3.{minor}",
            "python",
            "-c",
            PROBE,
        ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        if required:
            raise SystemExit(
                f"gen_printable: no CPython 3.{minor}: {proc.stderr[-500:]}"
            )
        return None
    return json.loads(proc.stdout.strip().splitlines()[-1])


def committed() -> tuple[dict[str, dict], dict[int, str]]:
    """Tables and the minor -> Unicode version key in the committed file."""
    src = OUT.read_text("utf-8")
    tables: dict[str, dict] = {}
    for name, body in re.findall(
        r"static NON_PRINTABLE_(\w+): &\[\(u32, u32\)\] = &\[(.*?)\];", src, re.DOTALL
    ):
        tables.setdefault(name, {})["ranges"] = [
            [int(a, 16), int(b, 16)]
            for a, b in re.findall(r"\(0x([0-9a-f]+), 0x([0-9a-f]+)\)", body)
        ]
    for name, body in re.findall(
        r"static DECIMAL_ZEROS_(\w+): &\[u32\] = &\[(.*?)\];", src, re.DOTALL
    ):
        tables.setdefault(name, {})["decimal_zeros"] = [
            int(a, 16) for a in re.findall(r"0x([0-9a-f]+)", body)
        ]
    for name, body in re.findall(
        r"static NON_DECIMAL_DIGITS_(\w+): &\[\(u32, u32\)\] = &\[(.*?)\];",
        src,
        re.DOTALL,
    ):
        tables.setdefault(name, {})["non_decimal_digits"] = [
            [int(a, 16), int(b, 16)]
            for a, b in re.findall(r"\(0x([0-9a-f]+), 0x([0-9a-f]+)\)", body)
        ]
    for name, body in re.findall(
        r"static PY_ALPHA_(\w+): &\[\(u32, u32\)\] = &\[(.*?)\];",
        src,
        re.DOTALL,
    ):
        tables.setdefault(name, {})["alpha"] = [
            [int(a, 16), int(b, 16)]
            for a, b in re.findall(r"\(0x([0-9a-f]+), 0x([0-9a-f]+)\)", body)
        ]
    for name, body in re.findall(
        r"static PY_NUMERIC_(\w+): &\[\(u32, u32\)\] = &\[(.*?)\];",
        src,
        re.DOTALL,
    ):
        tables.setdefault(name, {})["numeric"] = [
            [int(a, 16), int(b, 16)]
            for a, b in re.findall(r"\(0x([0-9a-f]+), 0x([0-9a-f]+)\)", body)
        ]
    minors = {int(m): n for m, n in re.findall(r"(\d+) => NON_PRINTABLE_(\w+),", src)}
    return tables, minors


def check(require_all: bool) -> int:
    tables, minors = committed()
    src = OUT.read_text("utf-8")
    dispatchers = {
        "for_minor": "NON_PRINTABLE_",
        "decimal_zeros_for_minor": "DECIMAL_ZEROS_",
        "non_decimal_digits_for_minor": "NON_DECIMAL_DIGITS_",
        "alpha_for_minor": "PY_ALPHA_",
        "numeric_for_minor": "PY_NUMERIC_",
    }
    expected = {str(m): name for m, name in minors.items()}
    if not expected or "15" not in expected:
        print("gen_printable: missing printable dispatcher arms", file=sys.stderr)
        return 1
    expected["_"] = expected["15"]
    for function, prefix in dispatchers.items():
        match = re.search(
            rf"fn {function}\(minor: u8\)[^{{]*\{{\s*match minor\s*\{{(.*?)\}}\s*\}}",
            src,
            re.DOTALL,
        )
        if match is None:
            print(f"gen_printable: missing dispatcher {function}", file=sys.stderr)
            return 1
        arms = re.findall(rf"(\d+|_)\s*=>\s*{prefix}(\w+)\s*,", match.group(1))
        if len(arms) != len(expected) or dict(arms) != expected:
            print(f"gen_printable: stale dispatcher {function}", file=sys.stderr)
            return 1
    checked = []
    for m in MINORS:
        p = probe(m, required=require_all or m == sys.version_info.minor)
        if p is None:
            continue
        entry = tables.get(minors.get(m, ""), {})
        if (
            minors.get(m) != p["unicode"].replace(".", "_")
            or entry.get("ranges") != p["ranges"]
            or entry.get("decimal_zeros") != p["decimal_zeros"]
            or entry.get("non_decimal_digits") != p["non_decimal_digits"]
            or entry.get("alpha") != p["alpha"]
            or entry.get("numeric") != p["numeric"]
        ):
            print(f"gen_printable: table for 3.{m} is stale", file=sys.stderr)
            return 1
        checked.append(f"3.{m}")
    print("gen_printable: tables match for", ", ".join(checked))
    return 0


def generate() -> str:
    tables: dict[str, dict] = {}
    minors: list[tuple[int, str]] = []
    for m in MINORS:
        p = probe(m)
        payload = {
            "ranges": p["ranges"],
            "decimal_zeros": p["decimal_zeros"],
            "non_decimal_digits": p["non_decimal_digits"],
            "alpha": p["alpha"],
            "numeric": p["numeric"],
        }
        tables.setdefault(p["unicode"], payload)
        if tables[p["unicode"]] != payload:
            raise SystemExit(
                f"gen_printable: Unicode {p['unicode']} tables differ between minors"
            )
        minors.append((m, p["unicode"]))
    out = [
        "// @generated by scripts/gen_printable.py; do not edit.",
        "//! Code points for `str.isprintable()`, `str.isdecimal()`, `str.isdigit()`, `str.isalpha()` and `str.isnumeric()` per Unicode database.",
        "",
    ]
    suffixes = {}
    for u, payload in tables.items():
        suf = u.replace(".", "_")
        suffixes[u] = suf
        out.append(f"/// Unicode {u} non-printable ranges from U+007F.")
        out.append(f"pub(crate) static NON_PRINTABLE_{suf}: &[(u32, u32)] = &[")
        out += [f"    (0x{a:x}, 0x{b:x})," for a, b in payload["ranges"]]
        out.append("];")
        out.append("")
        out.append(f"/// Unicode {u} decimal-digit run starts (`str.isdecimal()`).")
        out.append(f"pub(crate) static DECIMAL_ZEROS_{suf}: &[u32] = &[")
        out += [f"    0x{a:x}," for a in payload["decimal_zeros"]]
        out.append("];")
        out.append("")
        out.append(
            f"/// Unicode {u} non-decimal digit ranges (`str.isdigit() && !str.isdecimal()`)."
        )
        out.append(f"pub(crate) static NON_DECIMAL_DIGITS_{suf}: &[(u32, u32)] = &[")
        out += [f"    (0x{a:x}, 0x{b:x})," for a, b in payload["non_decimal_digits"]]
        out.append("];")
        out.append("")
        out.append(f"/// Unicode {u} `str.isalpha()` ranges.")
        out.append(f"pub(crate) static PY_ALPHA_{suf}: &[(u32, u32)] = &[")
        out += [f"    (0x{a:x}, 0x{b:x})," for a, b in payload["alpha"]]
        out.append("];")
        out.append("")
        out.append(f"/// Unicode {u} `str.isnumeric()` ranges.")
        out.append(f"pub(crate) static PY_NUMERIC_{suf}: &[(u32, u32)] = &[")
        out += [f"    (0x{a:x}, 0x{b:x})," for a, b in payload["numeric"]]
        out.append("];")
        out.append("")
    out.append("/// Non-printable ranges for CPython `3.<minor>`.")
    out.append("pub(crate) fn for_minor(minor: u8) -> &'static [(u32, u32)] {")
    out.append("    match minor {")
    for m, u in minors:
        out.append(f"        {m} => NON_PRINTABLE_{suffixes[u]},")
    last = suffixes[minors[-1][1]]
    out.append(f"        _ => NON_PRINTABLE_{last},")
    out.append("    }")
    out.append("}")
    out.append("")
    out.append("/// Decimal-digit run starts for CPython `3.<minor>`.")
    out.append("pub(crate) fn decimal_zeros_for_minor(minor: u8) -> &'static [u32] {")
    out.append("    match minor {")
    for m, u in minors:
        out.append(f"        {m} => DECIMAL_ZEROS_{suffixes[u]},")
    out.append(f"        _ => DECIMAL_ZEROS_{last},")
    out.append("    }")
    out.append("}")
    out.append("")
    out.append("/// Non-decimal digit ranges for CPython `3.<minor>`.")
    out.append(
        "pub(crate) fn non_decimal_digits_for_minor(minor: u8) -> &'static [(u32, u32)] {"
    )
    out.append("    match minor {")
    for m, u in minors:
        out.append(f"        {m} => NON_DECIMAL_DIGITS_{suffixes[u]},")
    out.append(f"        _ => NON_DECIMAL_DIGITS_{last},")
    out.append("    }")
    out.append("}")
    out.append("")
    out.append("/// `str.isalpha()` ranges for CPython `3.<minor>`.")
    out.append("pub(crate) fn alpha_for_minor(minor: u8) -> &'static [(u32, u32)] {")
    out.append("    match minor {")
    for m, u in minors:
        out.append(f"        {m} => PY_ALPHA_{suffixes[u]},")
    out.append(f"        _ => PY_ALPHA_{last},")
    out.append("    }")
    out.append("}")
    out.append("")
    out.append("/// `str.isnumeric()` ranges for CPython `3.<minor>`.")
    out.append("pub(crate) fn numeric_for_minor(minor: u8) -> &'static [(u32, u32)] {")
    out.append("    match minor {")
    for m, u in minors:
        out.append(f"        {m} => PY_NUMERIC_{suffixes[u]},")
    out.append(f"        _ => PY_NUMERIC_{last},")
    out.append("    }")
    out.append("}")
    return rustfmt("\n".join(out) + "\n")


def rustfmt(src: str) -> str:
    proc = subprocess.run(
        ["rustfmt", "--edition", "2024", "--emit", "stdout"],
        input=src,
        capture_output=True,
        text=True,
        cwd=REPO,
        check=False,
    )
    if proc.returncode != 0:
        raise SystemExit(f"gen_printable: rustfmt failed: {proc.stderr[:500]}")
    return proc.stdout


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    ap.add_argument(
        "--all", action="store_true", help="with --check: require every minor"
    )
    args = ap.parse_args(argv)
    if args.check:
        return check(args.all)
    OUT.write_text(generate(), "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
