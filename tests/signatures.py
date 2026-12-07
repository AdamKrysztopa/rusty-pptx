"""Compare the signature a ledger row records for python-pptx with the one inspect finds on
rusty_pptx: parameter names, kinds and which parameters have a default (annotations are not
carried by native text signatures)."""

from __future__ import annotations

import importlib
import inspect
import json
import pathlib

REPO = pathlib.Path(__file__).resolve().parent.parent
KINDS = {
    "POSITIONAL_OR_KEYWORD": inspect.Parameter.POSITIONAL_OR_KEYWORD,
    "POSITIONAL_ONLY": inspect.Parameter.POSITIONAL_ONLY,
    "KEYWORD_ONLY": inspect.Parameter.KEYWORD_ONLY,
    "VAR_POSITIONAL": inspect.Parameter.VAR_POSITIONAL,
    "VAR_KEYWORD": inspect.Parameter.VAR_KEYWORD,
}


def rows():
    return {
        r["id"]: r
        for r in json.loads((REPO / "contracts/public.json").read_text())["rows"]
    }


def resolve(row_id: str):
    parts = row_id.split(".")
    for cut in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(
                "rusty_pptx." + ".".join(parts[1:cut]) if cut > 1 else "rusty_pptx"
            )
        except ImportError:
            continue
        for name in parts[cut:]:
            obj = getattr(obj, name)
        return obj
    raise LookupError(row_id)


def expected(row: dict):
    params = row["signature"]["params"]
    if row["kind"] == "classmethod":
        params = params[1:]
    return [(p["name"], KINDS[p["kind"]], "default" in p) for p in params]


def found(obj):
    return [
        (p.name, p.kind, p.default is not inspect.Parameter.empty)
        for p in inspect.signature(obj).parameters.values()
    ]


def gaps(row_ids):
    """Rows whose candidate signature differs from the ledger: {row id: (expected, found)}."""
    table = rows()
    out = {}
    for row_id in row_ids:
        row = table[row_id]
        if row.get("signature") is None or row["kind"] not in (
            "class",
            "method",
            "classmethod",
        ):
            continue
        try:
            got = found(resolve(row_id))
        except (LookupError, AttributeError, ValueError, TypeError) as exc:
            out[row_id] = (expected(row), repr(exc))
            continue
        want = expected(row)
        if row["kind"] == "method":
            # A native method's receiver is `$self`: positional-only, and dropped from the bound
            # form, as it is for a Python method (tests/test_surface_parity.py skips it too).
            want, got = want[1:], got[1:]
        if got != want:
            out[row_id] = (want, got)
    return out
