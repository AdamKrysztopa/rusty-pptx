"""scripts/check_bindings.py fails on each hand-rolled equivalent of the binding kit, and the
repository's bindings contain none. The script is an early lint and has no waiver list; the
guarantee is the sealed kit traits, clippy's disallowed methods, the registry test and the
compile-fail test (tests/test_compile_fail.py), which take the same spellings."""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import check_bindings

REPO = pathlib.Path(__file__).resolve().parent.parent
ROWS = {
    "pptx.parts.image.Image.from_blob": "classmethod",
    "pptx.parts.image.Image.blob": "property-ro",
    "pptx.parts.image.Image": "class",
}


def tree(tmp_path, rust: dict[str, str], python: dict[str, str] | None = None):
    root = pathlib.Path(tempfile.mkdtemp(dir=tmp_path))
    src = root / "src"
    package = root / "python" / "rusty_pptx"
    src.mkdir()
    package.mkdir(parents=True)
    (src / "kit").mkdir()
    for name, text in rust.items():
        target = src / name
        target.parent.mkdir(exist_ok=True)
        target.write_text(text, "utf-8")
    for name, text in (python or {}).items():
        (package / name).write_text(text, "utf-8")
    return src, package


def found(tmp_path, rust, python=None):
    src, package = tree(tmp_path, rust, python)
    return check_bindings.violations(src, package, ROWS)


def test_the_repository_has_no_hand_rolled_equivalent_of_the_kit():
    assert check_bindings.violations() == []


RUST_FAULTS = {
    "raw pyclass": ('#[pyclass(name = "X")]\npub struct X;\n', "#[pyclass]"),
    "raw pymethods": ("#[pymethods]\nimpl X {}\n", "#[pymethods]"),
    "manual traverse": (
        "impl X {\n    fn __traverse__(&self) {}\n}\n",
        "__traverse__",
    ),
    "manual clear": (
        "impl X {\n    fn __clear__(&self) {}\n}\n",
        "__traverse__/__clear__",
    ),
    "hand-written text_signature": (
        '#[pyo3(text_signature = "(self, a)")]\nfn f() {}\n',
        "text_signature",
    ),
    "manual __next__": ("impl X {\n    fn __next__(&self) {}\n}\n", "__next__"),
    "a second generator reentry rule": (
        'fn f() { err("generator already executing"); }\n',
        "generator reentry",
    ),
    "recursion accounting by hand": (
        'fn f() { unsafe { ffi::Py_EnterRecursiveCall(c"".as_ptr()); } }\n',
        "RecursionScope",
    ),
    "leave without scope": (
        "fn f() { unsafe { ffi::Py_LeaveRecursiveCall(); } }\n",
        "RecursionScope",
    ),
    "add_class": ("fn r(m: &M) { m.add_class::<X>()?; }\n", "kit::register"),
    "a __signature__ getter on a hand descriptor class": (
        "#[pymethods]\nimpl NativeMethod {\n    #[getter]\n    fn __signature__(&self) {}\n}\n",
        "__signature__",
    ),
    "a __signature__ attribute name": (
        'fn f(c: &C) { c.setattr("__signature__", s)?; }\n',
        "__signature__",
    ),
    "a function built with py.run": (
        'fn f(py: Python<\'_>) { py.run(c"def f(): pass", None, None)?; }\n',
        "built from source",
    ),
    "a function built with Python::run": (
        "fn f(py: Python<'_>) { Python::run(py, code, Some(&g), None)?; }\n",
        "built from source",
    ),
    "a function built with exec": (
        'fn f(b: &B) { b.getattr("exec")?.call1((src,))?; }\n',
        "built from source",
    ),
    "a function built with compile": (
        'fn f(b: &B) { b.getattr("compile")?.call1((src, "f", "exec"))?; }\n',
        "built from source",
    ),
    "PyModule::from_code": (
        'fn f(py: Python<\'_>) { PyModule::from_code(py, code, c"m.py", c"m")?; }\n',
        "built from source",
    ),
    "PyModule::from_code through a path": (
        "fn f(py: Python<'_>) { pyo3::types::PyModule::from_code(py, c, f, n)?; }\n",
        "built from source",
    ),
    "py.eval": (
        'fn f(py: Python<\'_>) { py.eval(c"(x for x in y)", None, None)?; }\n',
        "built from source",
    ),
    "Python::eval": (
        "fn f(py: Python<'_>) { Python::eval(py, code, Some(&g), None)?; }\n",
        "built from source",
    ),
    "a recursion counter of its own": (
        (
            "thread_local! { static DEPTH: Cell<usize> = const { Cell::new(0) }; }\n"
            'fn f() -> PyErr { PyRecursionError::new_err("deep") }\n'
        ),
        "recursion counter of its own",
    ),
    "add_function": (
        "fn r(m: &M) { m.add_function(wrap_pyfunction!(f, m)?)?; }\n",
        "kit::register",
    ),
    "add_wrapped": ("fn r(m: &M) { m.add_wrapped(w)?; }\n", "kit::register"),
    "add_submodule": ("fn r(m: &M) { m.add_submodule(&s)?; }\n", "kit::register"),
    "wrap_pyfunction alone": (
        "fn r(py: P, m: &M) { let f = wrap_pyfunction!(g, m)?; }\n",
        "kit::register",
    ),
    "an alias of pyo3 named toolkit": (
        "use pyo3 as toolkit;\n#[toolkit::pyclass(frozen)]\nstruct X { held: pyo3::Py<pyo3::PyAny> }\n",
        "#[kit::pyclass]",
    ),
    "toolkit pymethods": (
        "use pyo3 as toolkit;\n#[toolkit::pymethods]\nimpl X {}\n",
        "#[kit::pymethods]",
    ),
    "toolkit pyfunction": (
        "use pyo3 as toolkit;\n#[toolkit::pyfunction]\nfn f() {}\n",
        "#[kit::pyfunction]",
    ),
    "notkit pyclass": (
        "use pyo3 as notkit;\n#[notkit::pyclass]\nstruct X;\n",
        "#[kit::pyclass]",
    ),
    "a path ending in kit": (
        "#[a::kit::pyclass]\nstruct X;\n",
        "#[kit::pyclass]",
    ),
    "pyo3 aliased as kit": (
        "use pyo3 as kit;\n#[kit::pyclass]\nstruct X;\n",
        "an alias named kit",
    ),
    "kit as a grouped alias": (
        "use pyo3::{self as kit};\n",
        "an alias named kit",
    ),
    "raw pyfunction in a hook module": (
        "#[pyfunction]\npub fn _anything() {}\n",
        "raw #[pyfunction]",
    ),
    "a core int built by hand": (
        "fn f() { let n = PyInt::Big(digits); }\n",
        "kit::text",
    ),
    "a core int formatted by hand": (
        "fn f(v: PyInt) -> String { match v { PyInt::Small(i) => i.to_string(), _ => todo!() } }\n",
        "kit::text",
    ),
    "raw pyfunction": (
        "#[pyfunction]\npub(crate) fn thing() {}\n",
        "raw #[pyfunction]",
    ),
    "literal binder for a ledger row": (
        'fn f() { bind_required("Image.from_blob", &["blob"], a, k); }\n',
        "kit::bind!",
    ),
    "skipped field that holds Python": (
        "struct S {\n    #[gc(skip)]\n    held: Mutex<Option<Py<PyAny>>>,\n}\n",
        "#[gc(skip)]",
    ),
    "qualified pyclass": (
        "#[pyo3::pyclass(frozen)]\nstruct X { held: pyo3::Py<pyo3::PyAny> }\n",
        "#[kit::pyclass]",
    ),
    "absolute pyclass": ("#[::pyo3::pyclass]\nstruct X;\n", "#[kit::pyclass]"),
    "qualified pymethods": ("#[pyo3::pymethods]\nimpl X {}\n", "#[kit::pymethods]"),
    "pyclass under cfg_attr": (
        "#[cfg_attr(not(Py_LIMITED_API), pyclass)]\nstruct X;\n",
        "#[kit::pyclass]",
    ),
    "pymethods imported under another name": (
        "use pyo3::pymethods as methods;\n",
        "another name",
    ),
    "a slot renamed to __next__": (
        '#[kit::pymethods(gc)]\nimpl X {\n    #[pyo3(name = "__next__")]\n    fn step(&self) -> Option<usize> { Some(1) }\n}\n',
        "__next__",
    ),
    "a slot renamed to __traverse__": (
        '#[pymethods]\nimpl X {\n    #[pyo3(name = "__traverse__")]\n    fn walk(&self) {}\n}\n',
        "__traverse__",
    ),
    "a slot renamed to __clear__": (
        '#[kit::pymethods]\nimpl X {\n    #[pyo3(signature = (), name = "__clear__")]\n    fn wipe(&self) {}\n}\n',
        "__clear__",
    ),
    "add_class through its trait": (
        "fn r(m: &M) { PyModuleMethods::add_class::<X>(m)?; }\n",
        "kit::register",
    ),
    "add_class imported bare": (
        "use pyo3::types::PyModuleMethods;\nfn r(m: &M) { add_class::<X>(m)?; }\n",
        "kit::register",
    ),
    "a class put on the module by hand": (
        'fn r(m: &M, py: P) { m.add("Y", py.get_type::<Y>())?; }\n',
        "kit::register",
    ),
    "a class set on the module by hand": (
        'fn r(m: &M, py: P) { m.setattr("Y", py.get_type::<Y>())?; }\n',
        "kit::register",
    ),
    "the core int under another name": (
        "use rusty_pptx_core::py::PyInt as CoreInt;\nfn f(d: String) { let n = CoreInt::Big(d); }\n",
        "kit::text",
    ),
    "the core int imported in a group": (
        "use rusty_pptx_core::py::{PyInt, set_int_digit_limit};\n",
        "kit::text",
    ),
    "the core int by its path": (
        "fn f() -> rusty_pptx_core::py::PyInt { todo!() }\n",
        "kit::text",
    ),
    "the whole core py module": ("use rusty_pptx_core::py::*;\n", "kit::text"),
    "raw pyfunction by path": (
        "#[pyo3::pyfunction]\npub(crate) fn thing() {}\n",
        "raw #[pyfunction]",
    ),
    "raw pyfunction named for a test": (
        "#[pyfunction]\npub fn shapes_for_test() {}\n",
        "raw #[pyfunction]",
    ),
    "NoRefs written by hand": (
        "struct W { held: Py<PyAny> }\nimpl kit::gc::NoRefs for W {}\n",
        "NoRefs",
    ),
    "NoRefs written by hand with a path": (
        "impl crate::kit::gc::NoRefs for W {}\n",
        "NoRefs",
    ),
    "a module alias for pyo3": (
        "use pyo3 as py;\n#[py::pyclass(frozen)]\nstruct X { held: py::Py<py::PyAny> }\n",
        "#[kit::pyclass]",
    ),
    "a module alias for pymethods": (
        "use pyo3 as py;\n#[py::pymethods]\nimpl X {}\n",
        "#[kit::pymethods]",
    ),
    "a grouped module alias": (
        "use pyo3::{self as py};\n#[py::pyclass(frozen)]\nstruct X;\n",
        "#[kit::pyclass]",
    ),
    "a spaced attribute": (
        "# [pyo3::pyclass(frozen)]\nstruct X;\n",
        "#[kit::pyclass]",
    ),
    "a spaced path": ("#[pyo3 :: pymethods]\nimpl X {}\n", "#[kit::pymethods]"),
    "a raw identifier attribute": ("#[r#pyclass]\nstruct X;\n", "#[kit::pyclass]"),
    "a raw identifier slot": (
        "#[kit::pymethods(gc)]\nimpl X {\n    fn r#__next__(&self) -> Option<usize> { Some(1) }\n}\n",
        "__next__",
    ),
    "pyclass imported and applied bare": (
        "use pyo3::pyclass as c;\n#[c]\nstruct X;\n",
        "another name",
    ),
    "NoRefs under another name": (
        "use crate::kit::gc::NoRefs as Empty;\nstruct X { held: Py<PyAny> }\nimpl crate::kit::gc::private::Sealed for X {}\nimpl Empty for X {}\n",
        "the seal of NoRefs",
    ),
    "NoRefs imported under another name, impl unsealed": (
        "use crate::kit::gc::NoRefs as Empty;\nstruct X { held: Py<PyAny> }\nimpl Empty for X {}\n",
        "NoRefs imported under another name",
    ),
    "the seal of NoRefs": (
        "impl crate::kit::gc::private::Sealed for X {}\n",
        "the seal of NoRefs",
    ),
    "a clippy allow of the type rule": (
        "#[allow(clippy::disallowed_types)]\nfn f() {}\n",
        "clippy allow",
    ),
    "a clippy allow of the method rule": (
        "#![allow(clippy::disallowed_methods)]\n",
        "clippy allow",
    ),
    "a clippy allow of a whole group": (
        "#![allow(clippy::style)]\n",
        "clippy allow",
    ),
    "a blanket allow": ("#![allow(warnings)]\n", "clippy allow"),
    "an allow under cfg_attr": (
        "#![cfg_attr(all(), allow(clippy::disallowed_types))]\n",
        "clippy allow",
    ),
}


@pytest.mark.parametrize("case", sorted(RUST_FAULTS))
def test_a_rust_fault_is_found(tmp_path, case):
    text, needle = RUST_FAULTS[case]
    out = found(tmp_path, {"bad.rs": text, "lib.rs": ""})
    assert any(needle in line for line in out), (case, out)


def test_the_kit_files_may_use_all_of_them(tmp_path):
    every = "".join(text for text, _ in RUST_FAULTS.values())
    assert found(tmp_path, {"kit/surface.rs": every, "lib.rs": ""}) == []


@pytest.mark.parametrize("name", ["kit/rogue.rs", "kit/rogue/binding.rs"])
def test_a_file_the_kit_does_not_have_is_checked_even_under_kit(tmp_path, name):
    out = found(tmp_path, {name: "#[pyclass]\nstruct X;\n", "lib.rs": ""})
    assert any("#[kit::pyclass]" in line for line in out), out


def test_qualified_attributes_and_renamed_slots_are_rejected(tmp_path):
    for text in (
        "#[pyo3::pyclass(frozen)]\nstruct X { held: pyo3::Py<pyo3::PyAny> }\n",
        "#[::pyo3::pymethods]\nimpl X {}\n",
        '#[kit::pymethods(gc)]\nimpl X {\n    #[pyo3(name = "__next__")]\n    fn advance(&self) {}\n}\n',
        '#[kit::pymethods(gc)]\nimpl X {\n    #[pyo3(name = "__traverse__")]\n    fn visit(&self) {}\n}\n',
    ):
        assert found(tmp_path, {"lib.rs": "", "bad.rs": text}), text


def test_clippy_resolves_the_names_a_spelling_can_hide(tmp_path):
    config = (REPO / "crates" / "rusty-pptx-py" / "clippy.toml").read_text("utf-8")
    assert "rusty_pptx_core::py::PyInt" in config
    assert "pyo3::types::PyModuleMethods::add_class" in config


def test_the_kit_spellings_that_look_like_the_forbidden_ones_pass(tmp_path):
    text = (
        "#[kit :: pyclass(frozen)]\nstruct X;\n"
        "#[crate::kit::pymethods(gc)]\nimpl X {}\n"
        "#[derive(kit::NoRefs)]\nstruct Y;\n"
        "fn f(m: &M) { kit::register::<X>(m)?; kit::register_function(m, g_kit)?; }\n"
        "#[crate::kit::pyfunction]\nfn g() {}\n"
    )
    assert found(tmp_path, {"lib.rs": "", "ok.rs": text}) == []


PLAIN_RE_COMPILE = (
    'fn f(py: Python<\'_>) { py.import("re")?.call_method1("compile", ("x",))?; }\n'
)


SPELLINGS = [
    PLAIN_RE_COMPILE,
    'fn f(py: Python<\'_>) -> Option<()> { py.import("re").ok()?.call_method1("compile", ("x",)).ok()?; None }\n',
]


@pytest.mark.parametrize("text", SPELLINGS)
def test_a_plain_re_compile_is_not_a_function_built_from_source(tmp_path, text):
    assert found(tmp_path, {"lib.rs": "", "re.rs": text}) == []


@pytest.mark.parametrize(
    "text",
    [
        'fn f(py: Python<\'_>) { py.import("builtins")?.call_method1("compile", (src, "f", "exec"))?; }\n',
        'fn f(py: Python<\'_>) { py.import("re")?.call_method1("compile", (src, "f", "exec"))?; }\n',
        'fn f(b: &B) { b.getattr("compile")?.call1((src,))?; }\n',
        'fn f(py: Python<\'_>) { py.import("regex")?.call_method1("compile", ("x",))?; }\n',
    ],
)
def test_the_builtin_compile_stays_refused_beside_a_plain_re_compile(tmp_path, text):
    out = found(tmp_path, {"lib.rs": "", "bad.rs": text})
    assert any("built from source" in line for line in out), out


def test_a_test_hook_module_gets_no_exemption(tmp_path):
    lib = '#[cfg(feature = "test-hooks")]\nmod probe_hooks;\n'
    hook = "#[pyfunction]\npub fn _anything() {}\n"
    assert found(tmp_path, {"lib.rs": lib, "probe_hooks.rs": hook})


def test_a_binder_call_for_a_member_without_a_row_is_allowed(tmp_path):
    text = 'fn f() { bind_required("_Private.thing", &["a"], a, k); }\n'
    assert found(tmp_path, {"lib.rs": "", "p.rs": text}) == []


def test_a_comment_is_not_a_violation(tmp_path):
    text = "// the old fn __traverse__ and text_signature are gone\n"
    assert found(tmp_path, {"lib.rs": "", "c.rs": text}) == []


PYTHON_FAULTS = {
    "signature hack": "Image.__signature__ = sig\n",
    "inspect": "import inspect\nsig = inspect.signature(Image)\n",
    "init alias": "Image.__init__ = Image._init\n",
    "property over a ledger property": "Image.blob = property(Image.blob)\n",
    "an indented init alias": "if True:\n    Image.__init__ = Image._init\n",
    "an indented property": "def f():\n    Image.blob = property(Image.blob)\n",
    "an annotated init": "Image.__init__: object = Image._init\n",
    "setattr of init": 'setattr(Image, "__init__", Image._init)\n',
    "setattr of a signature": 'setattr(Image, "__signature__", sig)\n',
    "setattr of a ledger property": 'setattr(Image, "blob", property(Image.blob))\n',
    "setattr of a property by a computed name": (
        'for name in ("a",):\n    setattr(Image, name, property(getattr(Image, name)))\n'
    ),
    "signature imported by name": "from inspect import signature\n",
    "a property in the class body of a mixin-form class": (
        "class Image:\n    blob = property(_native._blob)\n"
    ),
    "an indented class-body property": (
        "if True:\n    class Image:\n        blob = property(_native._blob)\n"
    ),
    "inspect imported under another name": (
        "import inspect as i\nsig = i.signature(Image)\n"
    ),
}


@pytest.mark.parametrize("case", sorted(PYTHON_FAULTS))
def test_a_python_fault_is_found(tmp_path, case):
    out = found(tmp_path, {"lib.rs": ""}, {"m.py": PYTHON_FAULTS[case]})
    assert out, case


def test_a_python_file_that_does_not_parse_is_a_fault(tmp_path):
    assert found(tmp_path, {"lib.rs": ""}, {"m.py": "def (:\n"})


def test_a_property_without_a_ledger_row_is_allowed_in_python(tmp_path):
    out = found(
        tmp_path, {"lib.rs": ""}, {"m.py": "Image._format = property(Image._format)\n"}
    )
    assert out == []


def test_there_is_no_waiver_mechanism():
    source = (REPO / "scripts" / "check_bindings.py").read_text("utf-8").lower()
    assert "waive" not in source.replace("there is no waiver list", "")
    assert "allowlist" not in source and "exempt" not in source
    run = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "check_bindings.py"), "--waive", "x"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode != 0


def test_the_script_exits_one_on_a_fault(tmp_path):
    src, package = tree(tmp_path, {"lib.rs": "", "bad.rs": "#[pymethods]\nimpl X {}\n"})
    run = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts" / "check_bindings.py"),
            "--src",
            str(src),
            "--package",
            str(package),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1 and "#[pymethods]" in run.stderr


def test_source_constructors_outside_kit_are_refused(tmp_path):
    for text in (
        "fn f(py: Python<'_>) { PyModule::from_code(py, a, b, c)?; }\n",
        'fn f(py: Python<\'_>) { py.eval(c"1", None, None)?; }\n',
        'fn f(py: Python<\'_>) { py.run(c"x = 1", None, None)?; }\n',
    ):
        assert found(tmp_path, {"lib.rs": "", "bad.rs": text}), text
        assert found(tmp_path, {"lib.rs": "", "kit/source.rs": text}) == [], text


def test_only_the_exact_hook_fixture_is_listed_with_the_kit(tmp_path):
    text = "impl X {\n    fn __next__(&self) {}\n}\n"
    assert found(tmp_path, {"lib.rs": "", "kit_hooks.rs": text}) == []
    assert found(tmp_path, {"lib.rs": "", "sub/kit_hooks.rs": text})
    assert found(tmp_path, {"lib.rs": "", "kit_hooks_more.rs": text})
