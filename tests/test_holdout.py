"""Holdout scripts: contract, oracle self-equality, perturbation detection, freeze."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import io
import os
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
HOLDOUT = REPO / "bench" / "holdout"
MANIFEST = HOLDOUT / "MANIFEST.sha256"
CANDIDATE_VENV = REPO / ".venv-candidate"
THEMES = ("template_population", "chart_data_report", "external_deck_edit")
STDLIB_ONLY = {
    "__future__",
    "copy",
    "datetime",
    "importlib",
    "io",
    "struct",
    "zlib",
}


def scripts() -> list[Path]:
    found = [HOLDOUT / f"{name}.py" for name in THEMES]
    found += sorted((HOLDOUT / "docs_examples").glob("*.py"))
    return [p for p in found if p.name != "__init__.py"]


def _run_module():
    sys.path.insert(0, str(REPO))
    from bench.holdout import runner

    return runner


def test_scripts_exist():
    missing = [n for n in THEMES if not (HOLDOUT / f"{n}.py").is_file()]
    assert not missing
    assert list((HOLDOUT / "docs_examples").glob("*.py"))


@pytest.mark.parametrize("path", scripts(), ids=lambda p: p.stem)
def test_contract(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= STDLIB_ONLY, imported - STDLIB_ONLY
    mains = [
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"
    ]
    assert len(mains) == 1
    args = mains[0].args
    names = [a.arg for a in args.posonlyargs + args.args]
    assert names == ["pptx", "out_dir", "fixtures"]
    assert not (args.vararg or args.kwarg or args.kwonlyargs or args.defaults)


def test_contract_discovery_is_not_vacuous():
    assert len(scripts()) >= len(THEMES) + 1


@pytest.fixture(scope="module")
def two_runs(tmp_path_factory):
    runner = _run_module()
    root = tmp_path_factory.mktemp("holdout")
    out = {}
    for path in scripts():
        runs = [
            runner.run_script(path, "pptx", root / f"{path.stem}-{i}") for i in (1, 2)
        ]
        out[path.stem] = runs
    return out


@pytest.mark.parametrize("path", scripts(), ids=lambda p: p.stem)
def test_deterministic_and_saves_a_deck(two_runs, path):
    runner = _run_module()
    first, second = two_runs[path.stem]
    assert any(p.suffix in (".pptx", ".pptm") for p in first.outputs)
    assert runner.compare_runs(first, second) == {}


@pytest.mark.parametrize("path", scripts(), ids=lambda p: p.stem)
def test_oracle_self(two_runs, path):
    runner = _run_module()
    first, second = two_runs[path.stem]
    assert [p.name for p in first.outputs] == [p.name for p in second.outputs]
    assert first.seconds > 0 and second.seconds > 0
    assert runner.compare_runs(first, second) == {}


def _flip_text_byte(deck: Path) -> None:
    with zipfile.ZipFile(deck) as z:
        members = [(i, z.read(i.filename)) for i in z.infolist()]
    buf = io.BytesIO()
    flipped = False
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in members:
            if not flipped and info.filename.startswith("ppt/slides/slide"):
                at = data.find(b"<a:t>")
                if at >= 0 and data[at + 5 : at + 6].isalpha():
                    pos = at + 5
                    data = data[:pos] + bytes([data[pos] ^ 0x01]) + data[pos + 1 :]
                    flipped = True
            z.writestr(info, data)
    assert flipped
    deck.write_bytes(buf.getvalue())


def test_perturbation_detected(two_runs):
    runner = _run_module()
    first, second = two_runs["template_population"]
    deck = next(p for p in second.outputs if p.suffix == ".pptx")
    _flip_text_byte(deck)
    diffs = runner.compare_runs(first, second)
    assert diffs.get(deck.name)


def test_missing_output_detected(two_runs):
    runner = _run_module()
    first, second = two_runs["template_population"]
    victim = second.outputs[-1]
    victim.rename(victim.with_suffix(victim.suffix + ".gone"))
    try:
        diffs = runner.compare_runs(first, second)
    finally:
        victim.with_suffix(victim.suffix + ".gone").rename(victim)
    assert victim.name in diffs


def manifest_lines() -> dict[str, str]:
    lines = {}
    for row in MANIFEST.read_text(encoding="utf-8").splitlines():
        digest, _, rel = row.partition("  ")
        lines[rel] = digest
    return lines


def holdout_files() -> list[str]:
    found = []
    for p in sorted(HOLDOUT.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts and p != MANIFEST:
            found.append(p.relative_to(HOLDOUT).as_posix())
    return found


def test_frozen():
    assert manifest_lines().keys() == set(holdout_files())
    for rel, digest in manifest_lines().items():
        actual = hashlib.sha256((HOLDOUT / rel).read_bytes()).hexdigest()
        assert actual == digest, rel


def candidate_python() -> str | None:
    override = os.environ.get("RUSTY_PPTX_CANDIDATE_PYTHON")
    if override:
        return override
    if importlib.util.find_spec("rusty_pptx") is not None:
        return sys.executable
    bin_dir = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    env_python = CANDIDATE_VENV / bin_dir
    return str(env_python) if env_python.is_file() else None


def candidate_equality(path: Path, work: Path, python: str) -> dict:
    runner = _run_module()
    oracle = runner.run_script(path, "pptx", work / "oracle")
    cand = runner.run_script(path, "rusty_pptx", work / "cand", python=python)
    return runner.compare_runs(oracle, cand)


@pytest.mark.parametrize("path", scripts(), ids=lambda path: path.stem)
def test_strict_equality(tmp_path, path):
    python = candidate_python()
    if python is None:
        pytest.skip("no rusty_pptx importable and no .venv-candidate")
    assert candidate_equality(path, tmp_path, python) == {}


def test_candidate_override_wins(monkeypatch):
    monkeypatch.setenv("RUSTY_PPTX_CANDIDATE_PYTHON", "/some/python")
    assert candidate_python() == "/some/python"


def test_candidate_selected_whenever_rusty_pptx_is_importable(monkeypatch):
    monkeypatch.delenv("RUSTY_PPTX_CANDIDATE_PYTHON", raising=False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    assert candidate_python() == sys.executable


def test_candidate_falls_back_to_the_candidate_env(monkeypatch, tmp_path):
    monkeypatch.delenv("RUSTY_PPTX_CANDIDATE_PYTHON", raising=False)
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(sys.modules[__name__], "CANDIDATE_VENV", tmp_path)
    assert candidate_python() is None
    bin_dir = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    python = tmp_path / bin_dir
    python.parent.mkdir(parents=True)
    python.write_text("")
    assert candidate_python() == str(python)


def test_broken_candidate_override_fails_instead_of_skipping(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSTY_PPTX_CANDIDATE_PYTHON", str(tmp_path / "no-such-python"))
    python = candidate_python()
    assert python is not None
    with pytest.raises(FileNotFoundError):
        candidate_equality(
            HOLDOUT / "docs_examples" / "quickstart_hello.py", tmp_path, python
        )


FAKE_CANDIDATE = """\
import os
import sys

import pptx

if os.environ.get("HOLDOUT_PLANT"):
    from pptx.text.text import TextFrame

    original = TextFrame.text
    TextFrame.text = property(original.fget, lambda self, v: original.fset(self, "MUTANT " + v))
sys.modules[__name__] = pptx
"""

STAND_IN = """\
#!/bin/sh
shift
exec "{python}" -c "import runpy, sys; sys.path.insert(0, '{fake}'); sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')" "$@"
"""


@pytest.fixture
def stand_in_candidate(tmp_path):
    if sys.platform == "win32":
        pytest.skip("the stand-in interpreter is a shell script")
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "rusty_pptx.py").write_text(FAKE_CANDIDATE)
    wrapper = tmp_path / "stand-in-python"
    wrapper.write_text(STAND_IN.format(python=sys.executable, fake=fake))
    wrapper.chmod(0o755)
    return str(wrapper)


def test_stand_in_candidate_passes_equality(tmp_path, stand_in_candidate):
    script = HOLDOUT / "docs_examples" / "quickstart_hello.py"
    assert candidate_equality(script, tmp_path, stand_in_candidate) == {}


def test_planted_difference_fails_equality(tmp_path, stand_in_candidate, monkeypatch):
    monkeypatch.setenv("HOLDOUT_PLANT", "1")
    script = HOLDOUT / "docs_examples" / "quickstart_hello.py"
    diffs = candidate_equality(script, tmp_path, stand_in_candidate)
    assert diffs.get("quickstart_hello.pptx")
