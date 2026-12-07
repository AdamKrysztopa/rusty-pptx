"""How the parity scenarios describe what a call gave, alike for both libraries."""

import re


def said(m, call):
    """The outcome of `call()` as text that names both libraries alike."""
    try:
        return f"value {call()}".replace(m.name, "pptx")
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}".replace(m.name, "pptx")


def tree(e):
    """An element as its tags, attributes, text and children: no serializer is involved."""
    return [
        e.tag,
        sorted(e.attrib.items()),
        [str(t) for t in e.xpath("text()")],
        [tree(c) for c in e],
    ]


def shown(value):
    if isinstance(value, list):
        return [shown(v) for v in value]
    if hasattr(value, "xpath"):
        return tree(value)
    return f"{type(value).__name__} {value!r}"


def outcome(m, call):
    try:
        return shown(call())
    except Exception as exc:  # noqa: BLE001
        text = str(exc).replace(m.name, "pptx")
        return f"{type(exc).__name__}: {re.sub(' at 0x[0-9a-f]+', '', text)}"
