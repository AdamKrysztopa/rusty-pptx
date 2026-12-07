"""scripts/release_check.py on a complete synthetic release, clean and with planted faults, and
what release.yml promises. Nothing here builds, uploads or runs a workflow."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import pathlib
import re
import sys
import tarfile
import zipfile

import pytest

from tests.dist import artifacts, doctor
from tests.test_wheels_workflow import PLATFORMS

REPO = pathlib.Path(__file__).resolve().parent.parent
DESCRIPTION = "# rusty-pptx\n\n[docs](https://example.org/docs) and [below](#below)\n"
VERSION = artifacts.version()


def _load():
    spec = importlib.util.spec_from_file_location(
        "release_check", REPO / "scripts" / "release_check.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release_check = _load()
REAL_TWINE_PROBLEMS = release_check.twine_problems


def metadata(description: str = DESCRIPTION) -> bytes:
    project = artifacts.project()
    lines = [
        "Metadata-Version: 2.4",
        "Name: rusty-pptx",
        f"Version: {VERSION}",
        f"Summary: {project['description']}",
        "Requires-Python: >=3.9",
        "License-Expression: MIT",
        "Description-Content-Type: text/markdown; charset=UTF-8; variant=GFM",
    ]
    lines += [f"Classifier: {c}" for c in project["classifiers"]]
    lines += [f"License-File: {name}" for name in artifacts.licence_files()]
    lines += [f"Project-URL: {k}, {v}" for k, v in project["urls"].items()]
    for extra, requirements in project["optional-dependencies"].items():
        lines.append(f"Provides-Extra: {extra}")
        lines += [f"Requires-Dist: {r} ; extra == '{extra}'" for r in requirements]
    return ("\n".join(lines) + "\n\n" + description).encode()


def make_wheel(directory: pathlib.Path, tag: str) -> pathlib.Path:
    info = f"rusty_pptx-{VERSION}.dist-info"
    path = directory / f"rusty_pptx-{VERSION}-cp39-abi3-{tag}.whl"
    extension = "_native.pyd" if tag.startswith("win_") else "_native.abi3.so"
    compiled = b"".join(
        p.read_bytes()
        for p in sorted(artifacts.CORE_TEMPLATES.rglob("*"))
        if p.is_file()
    )
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in artifacts.python_files().items():
            archive.writestr(name, data)
        archive.writestr(f"rusty_pptx/{extension}", compiled)
        archive.writestr(f"{info}/METADATA", metadata())
        tags = "".join(f"Tag: cp39-abi3-{t}\n" for t in tag.split("."))
        archive.writestr(f"{info}/WHEEL", f"Root-Is-Purelib: false\n{tags}")
        archive.writestr(f"{info}/RECORD", "")
        for name in artifacts.licence_files():
            archive.writestr(f"{info}/licenses/{name}", (REPO / name).read_bytes())
    return path


def make_sdist(directory: pathlib.Path) -> pathlib.Path:
    root = f"rusty_pptx-{VERSION}"
    names = {
        "pyproject.toml",
        "Cargo.toml",
        "Cargo.lock",
        "contracts/public.json",
        "contracts/private-signatures.json",
        "contracts/oxml.json",
        "crates/rusty-pptx-py/Cargo.toml",
        "crates/rusty-pptx-core/Cargo.toml",
        "vendor/skrifa/Cargo.toml",
        "vendor/skrifa-freetype-2.14.3.patch",
        *artifacts.licence_files(),
        *(f"python/{n}" for n in artifacts.python_files()),
    }
    for tree in ("vendor/skrifa/src", "crates/rusty-pptx-core/templates"):
        names |= {
            p.relative_to(REPO).as_posix()
            for p in (REPO / tree).rglob("*")
            if p.is_file()
        }
    path = directory / f"{root}.tar.gz"
    with tarfile.open(path, "w:gz", compresslevel=1) as archive:
        for name, data in [("PKG-INFO", metadata()), *((n, b"") for n in names)]:
            info = tarfile.TarInfo(f"{root}/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def write_manifest(directory: pathlib.Path, into: pathlib.Path) -> pathlib.Path:
    into.write_text(
        "".join(
            f"{hashlib.sha256(p.read_bytes()).hexdigest()}  dist/{p.name}\n"
            for p in sorted(directory.iterdir())
        ),
        "utf-8",
    )
    return into


@pytest.fixture(autouse=True)
def finished_readme(tmp_path, monkeypatch):
    readme = tmp_path / "README.md"
    readme.write_text(DESCRIPTION, "utf-8")
    monkeypatch.setattr(release_check, "README", readme)
    monkeypatch.setattr(release_check, "twine_problems", lambda files: [])


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> pathlib.Path:
    directory = tmp_path_factory.mktemp("dist")
    for tag in PLATFORMS.values():
        make_wheel(directory, tag)
    make_sdist(directory)
    return directory


@pytest.fixture
def release(built, tmp_path) -> pathlib.Path:
    directory = tmp_path / "dist"
    directory.mkdir()
    for path in built.iterdir():
        (directory / path.name).write_bytes(path.read_bytes())
    return directory


def found(directory, **options) -> str:
    return "\n".join(release_check.problems(directory, **options))


def one(directory, pattern) -> pathlib.Path:
    (path,) = directory.glob(pattern)
    return path


def plant(path: pathlib.Path, into: pathlib.Path, doctored, **faults) -> None:
    into.mkdir()
    doctored(path, into, **faults).replace(path)


def test_the_release_tags_are_the_ones_wheels_yml_builds():
    assert sorted(release_check.RELEASE_TAGS) == sorted(PLATFORMS.values())


def test_a_complete_release_has_no_problem(release, tmp_path):
    manifest = write_manifest(release, tmp_path / "sha256.txt")
    assert found(release, release=True, manifest=manifest) == ""
    assert release_check.main([str(release), "--release"]) == 0


def test_a_missing_wheel_fails_only_a_release(release):
    one(release, "*win_arm64.whl").unlink()
    assert found(release) == ""
    assert "missing wheel: win_arm64" in found(release, release=True)
    assert release_check.main([str(release), "--release"]) == 1


def test_a_missing_sdist_fails_a_release(release):
    one(release, "*.tar.gz").unlink()
    assert "0 sdists" in found(release, release=True)


@pytest.mark.parametrize("directory", ["nothing", "empty"])
def test_nothing_to_check_is_a_failure(tmp_path, directory):
    (tmp_path / "empty").mkdir()
    assert release_check.main([str(tmp_path / directory)]) == 1


def test_a_stray_file_and_a_second_version_are_caught(release):
    (release / "notes.txt").write_text("x")
    wheel = one(release, "*win_amd64.whl")
    wheel.rename(release / wheel.name.replace(f"-{VERSION}-", "-9.9.9-"))
    text = found(release)
    assert "notes.txt: not a rusty-pptx distribution" in text
    assert "version 9.9.9" in text


def test_a_truncated_wheel_and_sdist_are_caught(release):
    for pattern in ("*win_amd64.whl", "*.tar.gz"):
        path = one(release, pattern)
        path.write_bytes(path.read_bytes()[:64])
    text = found(release)
    assert "unreadable wheel" in text and "unreadable sdist" in text


@pytest.mark.parametrize(
    "name",
    [
        ".superpowers/sdd/report.md",
        "docs/lessons.md",
        "docs/LESSONS-ARCHIVE.jsonl",
        "crates/CLAUDE.md",
        "llms.txt",
        "docs/agents/rusty-pptx/SKILL.md",
        "tests/corpus/external/deck.pptx",
    ],
)
def test_a_private_file_in_the_sdist_is_caught(release, tmp_path, name):
    sdist = one(release, "*.tar.gz")
    plant(sdist, tmp_path / "bad", doctor.sdist_with, add={name: b"secret"})
    assert name in found(release)


@pytest.mark.parametrize(
    "old, new, message",
    [
        (b"Requires-Python: >=3.9", b"Requires-Python: >=3.8", "Requires-Python"),
        (b"Name: rusty-pptx", b"Name: rusty-pptx2", "Name is"),
        (b"text/markdown", b"text/plain", "not text/markdown"),
        (b"# rusty-pptx", b"# other", "is not README.md"),
        (b"Project-URL: Issues", b"Project-URL: Else", "Project-URL"),
        (b"License-File: LICENSE\n", b"", "License-File"),
    ],
)
def test_wrong_wheel_metadata_is_caught(release, tmp_path, old, new, message):
    assert old in metadata()
    wheel = one(release, "*win_amd64.whl")
    plant(
        wheel,
        tmp_path / "bad",
        doctor.wheel_with,
        replace={"METADATA": lambda d: d.replace(old, new)},
    )
    assert message in found(release)


@pytest.mark.parametrize(
    "tail, message",
    [
        ("{{FP14:3.13/parse/deck300:C}}", "'{{FP14:'"),
        ("<!-- TODO(docs): wording -->", "'TODO('"),
        ("[x](docs/compatibility.md)", "relative link docs/compatibility.md"),
    ],
)
def test_an_unfinished_long_description_is_caught(tail, message):
    problems = release_check.description_problems(
        metadata(DESCRIPTION + tail), "METADATA"
    )
    assert any(message in p for p in problems), problems


def test_a_wrong_platform_tag_is_caught(release):
    wheel = one(release, "*win_amd64.whl")
    wheel.rename(wheel.with_name(wheel.name.replace("cp39-abi3", "cp313-cp313")))
    assert "tagged cp313-cp313" in found(release)


def test_a_digest_that_differs_from_the_manifest_is_caught(release, tmp_path):
    manifest = write_manifest(release, tmp_path / "sha256.txt")
    wheel = one(release, "*win_amd64.whl")
    wheel.write_bytes(wheel.read_bytes() + b"\0")
    assert "digest differs" in found(release, manifest=manifest)
    wheel.unlink()
    assert "in the manifest, not here" in found(release, manifest=manifest)
    assert "no digest manifest" in found(release, manifest=tmp_path / "absent")


@pytest.mark.parametrize(
    "command, message",
    [
        (None, "did not run"),
        ([sys.executable, "-c", "raise SystemExit('bad markup')"], "bad markup"),
    ],
)
def test_twine_failing_or_absent_is_a_problem(monkeypatch, command, message):
    monkeypatch.setattr(release_check, "twine_command", lambda: command)
    (problem,) = REAL_TWINE_PROBLEMS([pathlib.Path("x.whl")])
    assert message in problem


def release_yml() -> str:
    return (REPO / ".github" / "workflows" / "release.yml").read_text("utf-8")


def test_the_release_runs_on_demand_only_and_stores_no_credential():
    text = release_yml()
    trigger = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.findall(r"^  (\w+):", trigger, re.MULTILINE) == ["workflow_dispatch"]
    assert re.findall(r"^          - (\S+)$", trigger, re.MULTILINE) == [
        "testpypi",
        "pypi",
    ]
    for word in ("secrets.", "password", "api-token", "pypi-token", "twine upload"):
        assert word not in text.lower(), word


def test_only_the_publish_job_may_mint_an_identity_token():
    verify, publish = release_yml().split("\n  publish:\n")
    assert "id-token" not in verify
    assert "    permissions:\n      id-token: write\n" in publish
    assert "    environment: ${{ inputs.target }}\n" in publish
    assert "    needs: verify\n" in publish
    assert "--release --manifest audit/sha256.txt" in verify


def test_every_action_of_the_release_is_pinned_to_a_commit_with_its_version():
    lines = re.findall(r"uses: (.+)$", release_yml(), re.MULTILINE)
    assert lines
    for line in lines:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40} # v\d+\.\d+\.\d+", line), line
