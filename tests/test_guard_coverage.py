"""Every Python entry of rusty-pptx-py takes the recursion guard first, checked syntactically.

`#[guarded_methods]` above each `#[pymethods]`, `#[kit::pymethods]` and `#[kit::mixin]`,
`#[guarded]` above each `#[pyfunction]` and `#[kit::pyfunction]`, and `guarded_closure` around each
closure handed to Python (crate `guard-macros`) put the guard in front
of every body, and `crates/guard-check` fails when one is missing. It asks nothing about whether an
entry reaches Python, so the checker cannot be fooled by how the entry reaches it. The allow list is
empty by default; every line added is a visible diff, with its reason.
"""

from __future__ import annotations

import pathlib
import subprocess
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "crates" / "rusty-pptx-py" / "src"
ALLOW = ROOT / "crates" / "guard-check" / "allow.txt"


def check(src: pathlib.Path, allow: pathlib.Path | None = None):
    command = [
        "cargo",
        "run",
        "--quiet",
        "--locked",
        "-p",
        "guard-check",
        "--",
        str(src),
    ]
    if allow is not None:
        command.append(str(allow))
    return subprocess.run(
        command, cwd=ROOT, capture_output=True, text=True, timeout=900, check=False
    )


def test_every_entry_takes_the_guard():
    done = check(SRC, ALLOW)
    assert done.returncode == 0, done.stdout + done.stderr


def test_the_allow_list_is_empty():
    lines = [
        line
        for line in ALLOW.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert lines == []


# The 17 shapes the round-2 reviewer planted (probes/plant_zz.rs) that the round-2 checker missed,
# written without the guard attributes: each must be reported, whatever the body does.
PLANTED = r"""

use pyo3::prelude::*;
fn hop1(o: &Bound<'_, PyAny>) -> PyResult<()> { hop2(o) }
fn hop2(o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
fn ab(o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
fn new(o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
struct Hx;
impl Hx { fn fwd_m(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) } }
#[pyclass] struct Plant;
#[pymethods]
impl Plant {
    fn p_two_level(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { hop1(o) }
    fn p_short_name(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { ab(o) }
    fn p_colliding_name(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { new(o) }
    fn p_method_helper(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { Hx.fwd_m(o) }
    fn p_guard_after(&self, py: Python<'_>, o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; let _g = crate::kit::recursion::Reentry::enter(py)?; Ok(()) }
    fn p_in_macro(&self, o: &Bound<'_, PyAny>) -> PyResult<String> { Ok(format!("{}", o.getattr("x")?)) }
    fn p_display(&self, o: &Bound<'_, PyAny>) -> PyResult<String> { Ok(format!("{o}")) }
    fn p_hash(&self, o: &Bound<'_, PyAny>) -> PyResult<isize> { o.hash() }
    fn p_len(&self, o: &Bound<'_, PyAny>) -> PyResult<usize> { o.len() }
    fn p_contains(&self, o: &Bound<'_, PyAny>) -> PyResult<bool> { o.contains(1) }
    fn p_richcmp(&self, o: &Bound<'_, PyAny>) -> PyResult<bool> { o.rich_compare(1, pyo3::basic::CompareOp::Eq)?.is_truthy() }
    fn p_float_arg(&self, x: f64) -> f64 { x }
    #[setter] fn set_p_field(&self, _v: Py<PyAny>) {}
}
#[cfg_attr(all(), pymethods)]
impl Plant { fn p_cfg_attr(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) } }
macro_rules! gen { ($n:ident) => { #[pymethods] impl Plant { fn $n(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) } } } }
gen!(p_macro_generated);
#[kit::pyclass(name = "KitPlant", module = "plant", frozen)] struct KitPlant;
#[kit::pymethods("pptx.plant.KitPlant", gc)]
impl KitPlant {
    fn k_entry(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
}
#[kit::mixin("pptx.plant.KitMixin", export = "_KitMixin")]
impl KitMixin {
    fn k_mixed(slf: &Bound<'_, PyAny>) -> PyResult<()> { slf.getattr("x")?; Ok(()) }
}
#[kit::pyfunction("pptx.plant.k_function")]
fn k_function(o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
fn closure_entry(py: Python<'_>) -> PyResult<Bound<'_, pyo3::types::PyCFunction>> {
    pyo3::types::PyCFunction::new_closure(py, None, None, |args, _| -> PyResult<Py<PyAny>> { Ok(args.get_item(0)?.getattr("x")?.unbind()) })
}

"""

EXPECTED = [
    "Plant::p_two_level",
    "Plant::p_short_name",
    "Plant::p_colliding_name",
    "Plant::p_method_helper",
    "Plant::p_guard_after",
    "Plant::p_in_macro",
    "Plant::p_display",
    "Plant::p_hash",
    "Plant::p_len",
    "Plant::p_contains",
    "Plant::p_richcmp",
    "Plant::p_float_arg",
    "Plant::set_p_field",
    "KitPlant::k_entry",
    "KitMixin::k_mixed",
]


def lines_of(done):
    return [line.split("\t") for line in done.stdout.splitlines() if "\t" in line]


def test_every_planted_shape_is_reported(tmp_path):
    (tmp_path / "plant.rs").write_text(PLANTED)
    sub = tmp_path / "nested" / "deeper"
    sub.mkdir(parents=True)
    (sub / "inner.rs").write_text(
        '#[pyfunction]\nfn in_a_subdirectory(o: &Bound<\'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }\n'
    )
    done = check(tmp_path)
    assert done.returncode == 1, done.stdout + done.stderr
    reported = {(row[1], row[2]) for row in lines_of(done)}
    names = {name for _, name in reported}
    for name in EXPECTED:
        assert ("G001", name) in reported, (name, done.stdout)
    assert ("G003", "Plant") in reported  # cfg_attr(.., pymethods)
    assert any(
        code == "G004" for code, _ in reported
    )  # macro_rules! generated pymethods
    assert ("G005", "new_closure") in reported  # PyCFunction::new_closure
    assert ("G002", "in_a_subdirectory") in reported  # a file in a subdirectory
    assert ("G002", "k_function") in reported  # #[kit::pyfunction]
    assert (
        "closure_entry" not in names
    )  # a plain fn that builds the closure is not an entry


GUARDED = r"""
use pyo3::prelude::*;
#[pyclass] struct Ok1;
#[guard_macros::guarded_methods]
#[pymethods]
impl Ok1 {
    fn forwards(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
    fn native(&self) -> usize { 1 }
    fn __traverse__(&self) {}
}
#[guard_macros::guarded]
#[pyfunction]
fn guarded_fn(o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.plant.KitOk", gc)]
impl KitOk { fn k_entry(&self, o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) } }
#[guard_macros::guarded_methods]
#[kit::mixin("pptx.plant.KitOkMixin", export = "_KitOkMixin")]
impl KitOkMixin { fn k_mixed(slf: &Bound<'_, PyAny>) -> PyResult<()> { slf.getattr("x")?; Ok(()) } }
#[guard_macros::guarded]
#[kit::pyfunction("pptx.plant.k_ok")]
fn k_ok(o: &Bound<'_, PyAny>) -> PyResult<()> { o.getattr("x")?; Ok(()) }
macro_rules! gen_ok {
    ($n:ident) => {
        #[guard_macros::guarded_methods]
        #[pymethods]
        impl Ok1 { fn $n(&self) {} }
    };
}
gen_ok!(from_macro);
fn closure_entry(py: Python<'_>) -> PyResult<Bound<'_, pyo3::types::PyCFunction>> {
    pyo3::types::PyCFunction::new_closure(py, None, None, crate::kit::recursion::guarded_closure(|args, _| {
        args.get_item(0)?.getattr("x")?.extract::<i64>()
    }))
}
"""


def test_the_guarded_shapes_pass(tmp_path):
    (tmp_path / "ok.rs").write_text(GUARDED)
    done = check(tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (
            "#[guard_macros::guarded_methods]\n#[pymethods]\nimpl P { fn f(&self, x: f64) {} }",
            "G006",
        ),
        (
            "#[guard_macros::guarded_methods]\n#[pymethods]\nimpl P { fn f(&self, v: Option<Vec<String>>) {} }",
            "G006",
        ),
        (
            "#[pymethods]\n#[guard_macros::guarded_methods]\nimpl P { fn f(&self) {} }",
            "G001",
        ),
        ("#[guard_macros::guarded]\n#[pyfunction]\nfn f(n: usize) {}", "G006"),
        ("#[pyfunction]\n#[guard_macros::guarded]\nfn f() {}", "G002"),
        ("#[cfg_attr(all(), guard_macros::guarded)]\n#[pyfunction]\nfn f() {}", "G003"),
        ("pyo3::types::PyCFunction::new(1);", "G005"),
        ("mystery_macro!(entries);", "G007"),
        ('include!("entries.rs");', "G007"),
    ],
)
def test_each_rule_fires(tmp_path, body, code):
    (tmp_path / "p.rs").write_text(
        "use pyo3::prelude::*;\n"
        + (
            body
            if not body.endswith(";") or code in ("G007",)
            else f"fn wrap() {{ {body} }}"
        )
        + "\n"
    )
    done = check(tmp_path)
    assert done.returncode == 1, done.stdout + done.stderr
    assert code in done.stdout, done.stdout


def test_a_test_hooks_module_may_take_numbers(tmp_path):
    (tmp_path / "hook.rs").write_text(
        textwrap.dedent(
            """
            #[cfg(feature = "test-hooks")]
            mod hooks {
                #[guard_macros::guarded]
                #[pyfunction]
                fn _for_test(n: usize) -> usize { n }
            }
            """
        )
    )
    assert check(tmp_path).returncode == 0


def test_an_allow_list_line_needs_a_reason_and_a_live_target(tmp_path):
    (tmp_path / "p.rs").write_text("#[pyfunction]\nfn f() {}\n")
    allow = tmp_path / "allow.txt"
    allow.write_text("p.rs::f  # fixture\n")
    assert check(tmp_path, allow).returncode == 0
    allow.write_text("p.rs::f  # fixture\np.rs::gone  # nothing\n")
    done = check(tmp_path, allow)
    assert done.returncode == 1 and "stale allow-list entry" in done.stdout
    allow.write_text("p.rs::f\n")
    assert check(tmp_path, allow).returncode == 1
