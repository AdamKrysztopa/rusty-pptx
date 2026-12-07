"""Run by `python -I` inside a clean environment: `extras_check.py MODE DECK`. MODE says which of
the optional extras the environment holds: base, pydantic, msgspec or both."""

from __future__ import annotations

import importlib
import sys

mode, deck_path = sys.argv[1:3]
extras = ("pydantic", "msgspec")
held = extras if mode == "both" else () if mode == "base" else (mode,)

import rusty_pptx

assert not {"rusty_pptx.fast", "pydantic", "msgspec"} & set(sys.modules), (
    "import is lazy"
)
from rusty_pptx import fast

assert not {"pydantic", "msgspec"} & set(sys.modules), "fast imports no extra"
deck = fast.parse(deck_path)
for extra in extras:
    try:
        mirror_module = importlib.import_module(f"rusty_pptx.fast.{extra}")
    except ModuleNotFoundError as error:
        assert extra not in held, f"{extra} is installed but its mirror did not import"
        assert error.name == extra, f"the error names {error.name!r}, not {extra!r}"
        print(f"missing: {extra}")
        continue
    assert extra in held, f"{extra} is not installed but its mirror imported"
    mirror = mirror_module.from_native(deck)
    assert type(mirror).__name__ == "Deck"
    assert type(mirror).__module__ == f"rusty_pptx.fast.{extra}"
    assert len(mirror.slides) == len(deck.slides)
    assert mirror.schema_version == 1
    print(f"mirror: {extra}")
print(f"ok: {rusty_pptx.__name__}")
