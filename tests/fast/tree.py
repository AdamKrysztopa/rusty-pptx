"""Turn a FAST object into plain dicts, lists and scalars over `FIELDS`.

The public collections are tuples. They are checked as such before they are normalised to lists,
because the two read the same afterwards, and a diff's keys must be hashable.
"""

from __future__ import annotations

import datetime

from tests.fast.fields import DIFF_FIELDS, EXPORT_FIELDS, FIELDS

SCHEMA = {**FIELDS, **EXPORT_FIELDS, **DIFF_FIELDS}


def to_tree(obj):
    if isinstance(obj, list):
        raise TypeError(f"a public collection is a list, not a tuple: {obj!r}")
    if isinstance(obj, tuple):
        return [to_tree(x) for x in obj]
    if isinstance(obj, datetime.datetime):
        return obj.isoformat()
    name = type(obj).__name__
    if name not in SCHEMA:
        return obj
    out = {"_": name}
    for field in SCHEMA[name]:
        out[field] = to_tree(getattr(obj, field))
    if name == "DeckDiff":
        dict(obj.shape_changes)
    return out
