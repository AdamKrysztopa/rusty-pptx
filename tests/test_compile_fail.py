"""A raw spelling cannot reach Python: the compiler or clippy refuses it.

Each case enables one `plant-*` feature of rusty-pptx-py, whose file under crates/rusty-pptx-py/plant
holds a planted violation, and runs cargo on the crate. The control case is the same code written
through the kit; it has to pass clippy -D warnings, which shows the others fail for their own
reason. This is the guarantee behind scripts/check_bindings.py (an early lint): the sealed kit
traits, clippy's disallowed-methods (crates/rusty-pptx-py/clippy.toml) and pyo3's single
#[pymethods] block per class."""

from __future__ import annotations

import os
import pathlib
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent

# feature -> (tool, text the failure has to show)
FAILING = {
    "second-pymethods": ("check", "E0119"),
    "raw-pyclass-register": ("check", "KitClass"),
    "alias-register": ("check", "KitClass"),
    "raw-pyfunction-register": ("check", "raw_kit"),
    "hand-norefs": ("check", "Sealed"),
    "raw-pyclass-return": ("check", "RawPyclassMustBeAKitClass"),
    "raw-pyclass-return-nested": ("check", "RawPyclassMustBeAKitClass"),
    "raw-pyclass-erased": ("clippy", "disallowed method `pyo3::Py::new`"),
    "raw-pyclass-into-pyobject": ("clippy", "disallowed method `pyo3::Bound::new`"),
    "raw-recursion-unit": (
        "clippy",
        "disallowed method `pyo3::ffi::Py_EnterRecursiveCall`",
    ),
    "raw-from-code": ("clippy", "disallowed method `pyo3::types::PyModule::from_code`"),
    "raw-py-eval": ("clippy", "disallowed method `pyo3::Python::eval`"),
    "raw-py-run": ("clippy", "disallowed method `pyo3::Python::run`"),
    "raw-pin-node": (
        "clippy",
        "disallowed method `rusty_pptx_core::xml::PinGuard::node`",
    ),
    "raw-pin-node-and-keep": (
        "clippy",
        "disallowed method `rusty_pptx_core::xml::PinGuard::node_and_keep`",
    ),
    "scope-in-body": ("check", "cannot be sent between threads safely"),
    "raw-add-class": (
        "clippy",
        "disallowed method `pyo3::types::PyModuleMethods::add_class`",
    ),
    "alias-add-class": (
        "clippy",
        "disallowed method `pyo3::types::PyModuleMethods::add_class`",
    ),
    "raw-add-function": (
        "clippy",
        "disallowed method `pyo3::types::PyModuleMethods::add_function`",
    ),
    "raw-add-attr": ("clippy", "disallowed method `pyo3::types::PyModuleMethods::add`"),
    "stored-part-id": ("check", "PartId: NoRefs"),
    "stored-owner": ("check", "Owner: NoRefs"),
    "captured-part-id": ("check", "PlainFn"),
    "returned-part-id": ("check", "`PartId` cannot be converted to a Python object"),
    "raw-loc-part": ("check", "field `part` of struct `Loc` is private"),
    "raw-part-key": ("check", "field `0` of struct `PartKey` is private"),
    "detached-stream-owners": ("check", "cannot be sent between threads safely"),
}
# One case recompiles rusty-pptx-py: about 20 s on a 2-core x86-64 machine, 74 s for the first on a cold
# target. The 25 cases took 425 s on CI and the sum grows with the plant list, so only one case's time
# says whether it hung.
CARGO_TIMEOUT_SECONDS = 300


def cargo(tool: str, feature: str) -> subprocess.CompletedProcess[str]:
    command = ["cargo", tool, "-p", "rusty-pptx-py", "--features", f"plant-{feature}"]
    command += ["--message-format", "short"]
    if tool == "clippy":
        command += ["--", "-D", "warnings"]
    env = {**os.environ, "CARGO_TERM_COLOR": "never"}
    return subprocess.run(
        command,
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=CARGO_TIMEOUT_SECONDS,
    )


def test_the_control_written_through_the_kit_passes_clippy():
    done = cargo("clippy", "control")
    assert done.returncode == 0, done.stderr[-1500:]


def test_a_class_with_parent_relative_paths_and_visibility_passes_clippy():
    done = cargo("clippy", "control-paths")
    assert done.returncode == 0, done.stderr[-1500:]


def test_every_planted_violation_is_refused():
    accepted, wrong = [], {}
    for feature, (tool, needle) in FAILING.items():
        done = cargo(tool, feature)
        if done.returncode == 0:
            accepted.append(feature)
        elif needle not in done.stderr:
            wrong[feature] = done.stderr[-600:]
    assert accepted == [], accepted
    assert wrong == {}, wrong


def test_every_plant_has_a_feature_a_file_and_a_case():
    cargo_toml = (REPO / "crates" / "rusty-pptx-py" / "Cargo.toml").read_text("utf-8")
    plants = {
        p.stem.replace("_", "-")
        for p in (REPO / "crates/rusty-pptx-py/plant").glob("*.rs")
    }
    assert plants == set(FAILING) | {"control", "control-paths", "unregistered-export"}
    for name in plants:
        assert f"plant-{name} = []" in cargo_toml


@pytest.mark.parametrize("name", sorted(FAILING))
def test_a_failing_plant_names_its_violation_in_its_file(name):
    text = (
        REPO / "crates/rusty-pptx-py/plant" / f"{name.replace('-', '_')}.rs"
    ).read_text("utf-8")
    assert text.startswith("//!")


def test_pyo3_allows_one_pymethods_block_per_class():
    done = subprocess.run(
        ["cargo", "tree", "-p", "rusty-pptx-py", "-e", "features", "-i", "pyo3"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "multiple-pymethods" not in done.stdout
