"""Walks over the native FAST objects, shared by the value-protocol and mirror tests."""

from __future__ import annotations

import json
import math
import zipfile

from tests.fast import support
from tests.fast.fields import (
    DIFF_FIELDS,
    EDIT_FIELDS,
    EXPORT_FIELDS,
    FIELDS,
    RESULT_CLASSES,
)
from tests.fast.slide_fields import REPORT_TYPES

SCHEMA = {
    **FIELDS,
    **EXPORT_FIELDS,
    **DIFF_FIELDS,
    **EDIT_FIELDS,
    **{name: fields for name, (fields, _) in RESULT_CLASSES.items()},
    **{name: tuple(types) for name, types in REPORT_TYPES.items()},
}
LEDGER = json.loads((support.REPO / "contracts" / "fast.json").read_text("utf-8"))
TYPES = {
    c["name"]: {f["name"]: f["type"] for f in c["fields"]} for c in LEDGER["classes"]
}
ALIASES = LEDGER["aliases"]


def is_fast(value, module: str = "rusty_pptx.fast") -> bool:
    return type(value).__name__ in SCHEMA and type(value).__module__ == module


def children(value, module: str = "rusty_pptx.fast"):
    """`value` and every FAST object under it, through tuples and fields."""
    if isinstance(value, tuple):
        for item in value:
            yield from children(item, module)
    elif is_fast(value, module):
        yield value
        for field in SCHEMA[type(value).__name__]:
            yield from children(getattr(value, field), module)


def state_of(obj) -> dict:
    return {f: getattr(obj, f) for f in SCHEMA[type(obj).__name__]}


def same_scalar(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return a == b and math.copysign(1, a) == math.copysign(1, b)
    return type(a) is type(b) and a == b


def same_fields(a, b) -> bool:
    """Every field of `a` and `b` agrees, floats by sign and NaN-ness, not by `==`."""
    if type(a) is not type(b):
        return False
    if isinstance(a, tuple):
        return len(a) == len(b) and all(same_fields(x, y) for x, y in zip(a, b))
    if is_fast(a):
        return all(
            same_fields(getattr(a, f), getattr(b, f)) for f in SCHEMA[type(a).__name__]
        )
    return same_scalar(a, b)


def deck_with_changed_text(path, tmp_path):
    out = tmp_path / "changed.pptx"
    with (
        zipfile.ZipFile(path) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        done = False
        for item in src.infolist():
            data = src.read(item.filename)
            if (
                not done
                and item.filename.startswith("ppt/slides/slide")
                and b"<a:t>" in data
            ):
                data = data.replace(b"<a:t>", b"<a:t>edited ", 1)
                data = data.replace(b'<a:off x="', b'<a:off x="1', 1)
                done = True
            dst.writestr(item, data)
    assert done
    return out
