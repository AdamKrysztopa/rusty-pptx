#!/usr/bin/env python3
"""Extract the static parts of python-pptx chart workbooks from real XlsxWriter output.

    gen_xlsx_templates.py           write crates/rusty-pptx-core/templates/xlsx/*
    gen_xlsx_templates.py --check   exit 1 if any template differs from fresh output

Every member that does not depend on cell data is taken verbatim from a workbook built the
way python-pptx builds one (`Workbook(f, {"in_memory": True})`, one `add_worksheet()`).
Members that vary only by whether shared strings or dynamic-array metadata exist are
extracted once per variant. The core.xml timestamp becomes the `@CREATED@` marker.
XlsxWriter's BSD-2-Clause licence travels with the templates as LICENSES/XlsxWriter.txt.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.metadata
import io
import pathlib
import sys
import zipfile

import xlsxwriter

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = REPO / "crates" / "rusty-pptx-core" / "templates" / "xlsx"
LICENCE = REPO / "LICENSES" / "XlsxWriter.txt"
PINNED = "3.3.1"
STAMP = datetime.datetime(2001, 2, 3, 4, 5, 6)
MARKER = "@CREATED@"


def build(strings: bool, dynamic: bool) -> dict[str, bytes]:
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True})
    wb.set_properties({"created": STAMP})
    ws = wb.add_worksheet()
    ws.write(0, 0, 1)
    if strings:
        ws.write(1, 0, "s")
    if dynamic:
        ws.write(2, 0, "=SEQUENCE(2)")
    wb.close()
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as z:
        return {name: z.read(name) for name in z.namelist()}


def templates() -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    variants = {
        "": (False, False),
        "_ss": (True, False),
        "_md": (False, True),
        "_ss_md": (True, True),
    }
    for suffix, (strings, dynamic) in variants.items():
        members = build(strings, dynamic)
        out[f"content_types{suffix}.xml"] = members["[Content_Types].xml"]
        out[f"workbook{suffix}.xml.rels"] = members["xl/_rels/workbook.xml.rels"]
        if suffix == "_md":
            out["metadata.xml"] = members["xl/metadata.xml"]
        if suffix == "":
            out["theme1.xml"] = members["xl/theme/theme1.xml"]
            out["app.xml"] = members["docProps/app.xml"]
            out["workbook.xml"] = members["xl/workbook.xml"]
            out["root.rels"] = members["_rels/.rels"]
            core = members["docProps/core.xml"]
            stamp = STAMP.strftime("%Y-%m-%dT%H:%M:%SZ").encode()
            if core.count(stamp) != 2:
                raise SystemExit("core.xml no longer carries two timestamps")
            out["core.xml"] = core.replace(stamp, MARKER.encode())
    return out


def licence() -> bytes:
    dist = importlib.metadata.distribution("XlsxWriter")
    (path,) = [f for f in dist.files or () if f.name == "LICENSE.txt"]
    return path.read_binary()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if xlsxwriter.__version__ != PINNED:
        print(
            f"XlsxWriter is {xlsxwriter.__version__}, expected {PINNED}",
            file=sys.stderr,
        )
        return 2
    fresh = templates()
    if args.check:
        stale = sorted(
            name
            for name, data in fresh.items()
            if not (OUT / name).is_file() or (OUT / name).read_bytes() != data
        )
        extra = sorted(p.name for p in OUT.glob("*") if p.name not in fresh)
        if not LICENCE.is_file() or LICENCE.read_bytes() != licence():
            stale.append(str(LICENCE.relative_to(REPO)))
        for name in stale:
            print(f"stale: {name}", file=sys.stderr)
        for name in extra:
            print(f"unexpected: {name}", file=sys.stderr)
        return 1 if stale or extra else 0
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in fresh.items():
        (OUT / name).write_bytes(data)
    LICENCE.write_bytes(licence())
    print(f"wrote {len(fresh)} templates to {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
