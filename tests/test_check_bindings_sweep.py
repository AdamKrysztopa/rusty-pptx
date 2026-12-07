"""Every spelling of every construct scripts/check_bindings.py is responsible for, generated, not
listed: construct x spelling, seed 1313, shuffled. Budget (declared in the round-2 report before the
first run): at most 200 cases, at most 120 seconds, zero accepted violations.

Two constructs are not the script's: the core's `PyInt` under an alias or a type alias and a
`add_class` method called through its trait are resolved by clippy (crates/rusty-pptx-py/clippy.toml,
checked in `test_clippy_resolves_the_names_a_spelling_can_hide`), and a hand-written `NoRefs` impl
under any name does not compile (the trait is sealed)."""

from __future__ import annotations

import pathlib
import random
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import check_bindings

PATHS = {
    "bare": "{w}",
    "qualified": "pyo3::{w}",
    "absolute": "::pyo3::{w}",
    "alias": "py::{w}",
    "spaced path": "pyo3 :: {w}",
    "raw ident": "r#{w}",
    "alias, raw": "py::r#{w}",
    "alias toolkit": "toolkit::{w}",
    "alias notkit": "notkit::{w}",
    "path ending in kit": "a::kit::{w}",
    "spaced kit": "toolkit :: {w}",
}
ATTRIBUTES = {
    "pyclass": "#[{p}(frozen)]\nstruct X {{ held: Py<PyAny> }}\n",
    "pymethods": "#[{p}]\nimpl X {{}}\n",
    "pyfunction": "#[{p}]\nfn f() {{}}\n",
}
CFG_ATTR = "#[cfg_attr(all(), {p})]\nstruct X;\n"
SLOTS = {
    "fn __next__": "impl X {{ fn {n}(&self) {{}} }}\n",
    "name = __next__": '#[pyo3(name = "__next__")]\nfn step(&self) {{}}\n',
    "name = __traverse__": '#[pyo3(name = "__traverse__")]\nfn visit(&self) {{}}\n',
    "name = __clear__": '#[pyo3(signature = (), name = "__clear__")]\nfn wipe(&self) {{}}\n',
}
ADD_CLASS = {
    "method": "fn r(m: &M) {{ m.add_class::<X>()?; }}\n",
    "trait path": "fn r(m: &M) {{ PyModuleMethods::add_class::<X>(m)?; }}\n",
    "spaced": "fn r(m: &M) {{ M :: add_class :: <X>(m)?; }}\n",
    "type put by hand": 'fn r(m: &M, py: P) {{ m.add("Y", py.get_type::<Y>())?; }}\n',
}
ALLOWS = {
    "type": "#[allow(clippy::disallowed_types)]\nfn f() {}\n",
    "method": "#![allow(clippy::disallowed_methods)]\n",
    "group": "#![allow(clippy::style)]\n",
    "warnings": "#![allow(warnings)]\n",
    "expect": "#![expect(clippy::all)]\n",
    "cfg_attr": "#![cfg_attr(all(), allow(clippy::disallowed_types))]\n",
}


def cases():
    for word, template in ATTRIBUTES.items():
        for path_name, path in PATHS.items():
            p = path.format(w=word)
            yield f"{word} {path_name}", template.format(p=p), word
            yield (
                f"{word} {path_name} spaced hash",
                template.format(p=p).replace("#[", "# ["),
                word,
            )
            yield f"{word} {path_name} cfg_attr", CFG_ATTR.format(p=p), word
    for name, text in SLOTS.items():
        for spelling in ("{n}", "r#{n}"):
            yield (
                f"{name} {spelling}",
                text.format(n=spelling.format(n="__next__")),
                "__",
            )
    for name, text in ADD_CLASS.items():
        yield f"add_class {name}", text.format(), "add_class|kit::add_class"
    for name, text in ALLOWS.items():
        yield f"allow {name}", text, "clippy allow"


def test_no_spelling_of_a_forbidden_construct_is_accepted():
    items = list(cases())
    random.Random(1313).shuffle(items)
    assert len(items) <= 200
    started = time.monotonic()
    accepted = []
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        src, package = root / "src", root / "python" / "rusty_pptx"
        src.mkdir()
        package.mkdir(parents=True)
        (src / "lib.rs").write_text("")
        for name, text, _ in items:
            (src / "bad.rs").write_text(text, "utf-8")
            if not check_bindings.violations(src, package, {}):
                accepted.append(name)
    assert time.monotonic() - started <= 120
    assert accepted == []
