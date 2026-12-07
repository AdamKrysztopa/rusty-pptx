#!/usr/bin/env python3
"""contracts/private-signatures.json: the python-pptx 1.0.2 signature of every member that
contracts/public.json and contracts/oxml.json do not list, in the form public.json uses.

The walk is python-pptx's own: every module of the `pptx` package except `pptx.oxml` (oxml.json owns
those classes; `OXML_HELPER_CLASSES` names the classes of it that are not element classes), every function defined in the module (a module-level factory), every class defined in it, every
entry of the class's `vars()` that is a function, classmethod, staticmethod, property or lazyproperty; a classmethod's signature is the bound method's, as
the rows the binding already uses are. A class that public.json lacks gets a `class` row
with its `mro`, which the kit's macros use to find the row of a member a class inherits. The file
changes only when python-pptx does; the one Pillow class the binding stands in for is listed by hand.
`--check` fails when the committed file differs from what python-pptx reports.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from contracts_gen.public import signature_of

OUT = REPO / "contracts" / "private-signatures.json"

EXTRA_MEMBERS = ("PIL.TiffImagePlugin.IFDRational",)

# The classes of `pptx.oxml` that oxml.json does not list because they are not element classes.
OXML_HELPER_CLASSES = ("pptx.oxml.table.TcRange",)
OXML_HELPER_MODULES = ("pptx.oxml.table",)


def resolve(dotted: str):
    parts = dotted.split(".")
    for stop in range(len(parts) - 1, 0, -1):
        try:
            owner = importlib.import_module(".".join(parts[:stop]))
        except ImportError:
            continue
        for name in parts[stop:-1]:
            owner = getattr(owner, name)
        return owner, parts[-1]
    raise LookupError(dotted)


def kind_of(owner, name: str) -> str:
    static = inspect.getattr_static(owner, name)
    if inspect.isclass(static):
        return "class"
    if isinstance(static, classmethod):
        return "classmethod"
    if isinstance(static, staticmethod):
        return "staticmethod"
    return "method"


def qualified(cls) -> str:
    return f"{cls.__module__}.{cls.__qualname__}"


def member_row(dotted: str, value, owner) -> dict | None:
    from pptx.util import lazyproperty

    if isinstance(value, classmethod):
        # The bound method's signature, `cls` dropped: the form the rows the binding already uses
        # have (public.json keeps `cls`); the macros take both.
        return {
            "id": dotted,
            "kind": "classmethod",
            "signature": signature_of(value.__get__(None, owner)),
        }
    if isinstance(value, staticmethod):
        return {
            "id": dotted,
            "kind": "staticmethod",
            "signature": signature_of(value.__func__),
        }
    if isinstance(value, property):
        row = {
            "id": dotted,
            "kind": "property-rw" if value.fset else "property-ro",
            "signature": signature_of(value.fget),
        }
        if value.fset:
            row["setter"] = signature_of(value.fset)
        return row
    if isinstance(value, lazyproperty):
        return {
            "id": dotted,
            "kind": "lazyproperty",
            "signature": signature_of(value._fget),
        }
    if inspect.isfunction(value):
        return {"id": dotted, "kind": "method", "signature": signature_of(value)}
    return None


def known_ids() -> set[str]:
    ids: set[str] = set()
    for name in ("public.json", "oxml.json"):
        doc = json.loads((REPO / "contracts" / name).read_text("utf-8"))
        ids |= {row["id"] for row in doc["rows"]}
    return ids


def discover() -> list[dict]:
    import pkgutil

    import pptx

    known = known_ids()
    rows: dict[str, dict] = {}
    for info in pkgutil.walk_packages(pptx.__path__, "pptx.", onerror=lambda _: None):
        if info.name.startswith("pptx.oxml") and info.name not in OXML_HELPER_MODULES:
            continue
        module = importlib.import_module(info.name)
        for name, value in vars(module).items():
            function_id = f"{info.name}.{name}"
            if (
                info.name not in OXML_HELPER_MODULES
                and inspect.isfunction(value)
                and value.__module__ == info.name
                and function_id not in known
            ):
                rows[function_id] = {
                    "id": function_id,
                    "kind": "function",
                    "signature": signature_of(value),
                }
        for cls in vars(module).values():
            if not inspect.isclass(cls) or cls.__module__ != info.name:
                continue
            class_id = f"{info.name}.{cls.__qualname__}"
            if info.name in OXML_HELPER_MODULES and class_id not in OXML_HELPER_CLASSES:
                continue
            if class_id not in known:
                rows[class_id] = {
                    "id": class_id,
                    "kind": "class",
                    "bases": [qualified(b) for b in cls.__bases__],
                    "mro": [qualified(c) for c in cls.__mro__],
                    "signature": signature_of(cls),
                }
            for name, value in vars(cls).items():
                member_id = f"{class_id}.{name}"
                if member_id in known:
                    continue
                row = member_row(member_id, value, cls)
                if row is not None:
                    rows[member_id] = row
    return list(rows.values())


def build() -> dict:
    rows = discover()
    for dotted in EXTRA_MEMBERS:
        owner, name = resolve(dotted)
        rows.append(
            {
                "id": dotted,
                "kind": kind_of(owner, name),
                "signature": signature_of(getattr(owner, name)),
            }
        )
    rows.sort(key=lambda row: row["id"])
    return {"rows": rows}


# `enum` puts these into the namespace of every enum class and which of them it puts there, and
# whether as a function or a staticmethod, depends on the interpreter's version, not on python-pptx.
ENUM_INTERNALS = ("._generate_next_value_", "._new_member_")


def without_enum_internals(text: str) -> list[dict]:
    rows = json.loads(text)["rows"]
    return [r for r in rows if not r["id"].endswith(ENUM_INTERNALS)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    text = json.dumps(build(), indent=2, sort_keys=True) + "\n"
    if args.check:
        if not OUT.exists() or without_enum_internals(OUT.read_text("utf-8")) != (
            without_enum_internals(text)
        ):
            print(
                f"{OUT} is stale; run scripts/gen_private_signatures.py",
                file=sys.stderr,
            )
            return 1
        return 0
    OUT.write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
