"""PyO3 finds the base of a class's `tp_traverse` and `tp_clear` by comparing function
addresses, and the linker folds identical functions into one address, which sends the walk
round in circles (a segmentation fault in the release wheel only). Every class of an
`extends` chain therefore defines its own `__traverse__` and `__clear__`, and no two bodies in
a chain are the same.

The kit generates both from the fields (`#[kit::pymethods(.., gc)]`), mixing a hash of the class
name into each body, and `#[kit::pyclass]` refuses at compile time a class whose base is not
tracked; this test pins that every class of a chain asks for the generated pair.
"""

from __future__ import annotations

import pathlib
import re

SRC = (
    pathlib.Path(__file__).resolve().parent.parent / "crates" / "rusty-pptx-py" / "src"
)
CLASS = re.compile(
    r"#\[kit::pyclass\((?P<args>[^\]]*?)\)\]\s*(?:#\[[^\]]*\]\s*)*pub struct (?P<rust>\w+)",
    re.DOTALL,
)
IMPL = re.compile(r"#\[kit::pymethods\((?P<args>[^\]]*?)\)\]\s*impl (?P<rust>\w+) ")


def classes():
    found = {}
    for path in sorted(SRC.glob("*.rs")):
        text = path.read_text("utf-8")
        generated = {m["rust"]: m["args"] for m in IMPL.finditer(text)}
        for match in CLASS.finditer(text):
            base = re.search(r"extends\s*=\s*(\w+)", match["args"])
            found[match["rust"]] = (
                base.group(1) if base else None,
                generated.get(match["rust"]),
            )
    return found


def chain(found, rust):
    out = [rust]
    while found[out[-1]][0] in found:
        out.append(found[out[-1]][0])
    return out


def test_every_class_of_an_extends_chain_asks_for_the_generated_traverse_and_clear():
    found = classes()
    assert any(base for base, _ in found.values()), "the class scan found no `extends`"
    for rust, (base, _) in found.items():
        if base is None:
            continue
        for cls in chain(found, rust):
            args = found[cls][1]
            assert args is not None, (
                f"{cls} has no #[kit::pymethods] but is in the chain of {rust}"
            )
            assert re.search(r"\bgc\b", args), (
                f"{cls} lacks `gc` but is in the chain of {rust}"
            )


def test_no_class_spells_out_its_own_traverse_or_clear():
    for path in sorted(SRC.glob("*.rs")):
        if path.parent.name == "kit":
            continue
        text = path.read_text("utf-8")
        assert "fn __traverse__" not in text and "fn __clear__" not in text, path.name
