"""Check built distributions before they go to a package index.

    python scripts/release_check.py DIST [--release] [--manifest sha256.txt]

DIST holds wheels and sdists built from this checkout. `--release` also requires the complete
set: eight wheels and one sdist. `--manifest` compares every file with the digests wheels.yml
recorded (`audit/sha256.txt`). Exit 0 only with no problem.
"""

from __future__ import annotations

import argparse
import email
import hashlib
import importlib.util
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tests.dist import artifacts

README = REPO / "README.md"
TWINE = "6.2.0"
RELEASE_TAGS = (
    "macosx_11_0_arm64",
    "macosx_10_12_x86_64",
    "manylinux2014_x86_64.manylinux_2_17_x86_64",
    "manylinux2014_aarch64.manylinux_2_17_aarch64",
    "musllinux_1_2_x86_64",
    "musllinux_1_2_aarch64",
    "win_amd64",
    "win_arm64",
)
PRIVATE_DIRS = (".superpowers", ".claude", ".github", ".arch-crew", "docs", "corpus")
PRIVATE_NAMES = re.compile(
    r"(?i)^(lessons.*|claude\.md|agents\.md|skill\.md|llms(-full)?\.txt|\.env.*|handover.*)$"
)
UNFINISHED = ("{{FP14:", "TODO(")


def _private(name: str) -> bool:
    *directories, file = name.split("/")
    return bool(PRIVATE_NAMES.match(file)) or any(
        d in PRIVATE_DIRS for d in directories
    )


def description_problems(metadata: bytes, where: str) -> list[str]:
    message = email.message_from_bytes(metadata)
    found = []
    kind = message["Description-Content-Type"] or ""
    if not kind.startswith("text/markdown"):
        found.append(
            f"{where}: Description-Content-Type is {kind!r}, not text/markdown"
        )
    body = message.get_payload(decode=True).decode("utf-8", "replace")
    if body.strip() != README.read_text("utf-8").strip():
        found.append(f"{where}: the long description is not README.md")
    for marker in UNFINISHED:
        if marker in body:
            found.append(f"{where}: the long description still holds {marker!r}")
    # PyPI renders the description on its own page, where a repository path leads nowhere.
    for target in re.findall(r"\]\(([^)\s]+)", body):
        if not target.startswith(("https://", "http://", "#", "mailto:")):
            found.append(f"{where}: the long description has a relative link {target}")
    return found


def wheel_problems(wheel: pathlib.Path) -> list[str]:
    try:
        found = artifacts.metadata_problems(wheel) + artifacts.content_problems(wheel)
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
            (metadata,) = [n for n in names if n.endswith(".dist-info/METADATA")]
            found += description_problems(archive.read(metadata), "METADATA")
    except (zipfile.BadZipFile, AssertionError, ValueError, KeyError) as error:
        return [f"{wheel.name}: unreadable wheel ({error})"]
    sidecar = wheel.with_name(wheel.name + ".sha256")
    if sidecar.is_file() and sidecar.read_text("ascii").strip() != _sha256(wheel):
        found.append(f"differs from {sidecar.name}")
    return [f"{wheel.name}: {problem}" for problem in found]


def sdist_problems(sdist: pathlib.Path) -> list[str]:
    root = sdist.name[: -len(".tar.gz")]
    try:
        found = artifacts.sdist_problems(sdist)
        with tarfile.open(sdist) as archive:
            names = [m.name for m in archive.getmembers()]
            metadata = archive.extractfile(f"{root}/PKG-INFO").read()
    except (tarfile.TarError, OSError, EOFError, KeyError) as error:
        return [f"{sdist.name}: unreadable sdist ({error})"]
    found += [
        f"{name}: private, never published"
        for name in names
        if _private(name.removeprefix(root + "/"))
    ]
    message = email.message_from_bytes(metadata)
    project = artifacts.project()
    for field, want in (
        ("Name", "rusty-pptx"),
        ("Version", artifacts.version()),
        ("Requires-Python", project["requires-python"]),
        ("License-Expression", project["license"]),
    ):
        if message[field] != want:
            found.append(f"PKG-INFO {field} is {message[field]!r}, expected {want!r}")
    urls = sorted(f"{k}, {v}" for k, v in project.get("urls", {}).items())
    if sorted(message.get_all("Project-URL", [])) != urls:
        found.append("PKG-INFO Project-URL differs from pyproject.toml")
    if sorted(message.get_all("License-File", [])) != artifacts.licence_files():
        found.append("PKG-INFO License-File differs from pyproject.toml")
    found += description_problems(metadata, "PKG-INFO")
    return [f"{sdist.name}: {problem}" for problem in found]


def set_problems(directory: pathlib.Path, release: bool) -> list[str]:
    wheels = artifacts.wheels(directory)
    sdists = artifacts.sdists(directory)
    if not wheels and not sdists:
        return [f"no distribution in {directory}"]
    known = {p.name for p in (*wheels, *sdists)}
    known |= {f"{p.name}.sha256" for p in wheels}
    found = [
        f"{path.name}: not a rusty-pptx distribution"
        for path in sorted(directory.iterdir())
        if path.name not in known
    ]
    version = artifacts.version()
    for path in (*wheels, *sdists):
        named = path.name.removesuffix(".tar.gz").split("-")[1]
        if named != version:
            found.append(f"{path.name}: version {named}, the checkout is {version}")
    if release:
        tags = sorted(w.stem.split("-")[-1] for w in wheels)
        found += [
            f"missing wheel: {tag}" for tag in sorted(set(RELEASE_TAGS) - set(tags))
        ]
        found += [
            f"unexpected wheel: {tag}" for tag in sorted(set(tags) - set(RELEASE_TAGS))
        ]
        if len(wheels) != len(RELEASE_TAGS):
            found.append(f"{len(wheels)} wheels, a release has {len(RELEASE_TAGS)}")
        if len(sdists) != 1:
            found.append(f"{len(sdists)} sdists, a release has 1")
    return found


def _sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest_problems(directory: pathlib.Path, manifest: pathlib.Path) -> list[str]:
    if not manifest.is_file():
        return [f"no digest manifest at {manifest}"]
    recorded = {}
    for line in manifest.read_text("utf-8").splitlines():
        digest, _, name = line.partition("  ")
        recorded[pathlib.PurePosixPath(name.lstrip("*")).name] = digest
    present = {
        p.name: p for p in (*artifacts.wheels(directory), *artifacts.sdists(directory))
    }
    found = [
        f"{name}: in the manifest, not here" for name in recorded if name not in present
    ]
    for name, path in sorted(present.items()):
        if name not in recorded:
            found.append(f"{name}: not in the manifest")
        elif recorded[name] != _sha256(path):
            found.append(f"{name}: digest differs from the manifest")
    return found


def twine_command() -> list[str] | None:
    if importlib.util.find_spec("twine"):
        return [sys.executable, "-m", "twine"]
    if shutil.which("uvx"):
        return ["uvx", f"twine@{TWINE}"]
    return None


def twine_problems(files: list[pathlib.Path]) -> list[str]:
    if not files:
        return []
    command = twine_command()
    if command is None:
        return ["twine check did not run: neither twine nor uvx is available"]
    done = subprocess.run(
        [*command, "check", "--strict", *map(str, files)],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        return [f"twine check failed:\n{done.stdout}{done.stderr}".rstrip()]
    return []


def problems(
    directory: pathlib.Path,
    *,
    release: bool = False,
    manifest: pathlib.Path | None = None,
) -> list[str]:
    if not directory.is_dir():
        return [f"no directory {directory}"]
    found = set_problems(directory, release)
    wheels = artifacts.wheels(directory)
    sdists = artifacts.sdists(directory)
    for wheel in wheels:
        found += wheel_problems(wheel)
    for sdist in sdists:
        found += sdist_problems(sdist)
    if manifest is not None:
        found += manifest_problems(directory, manifest)
    return found + twine_problems([*wheels, *sdists])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dist", type=pathlib.Path)
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--manifest", type=pathlib.Path)
    args = parser.parse_args(argv)
    found = problems(args.dist, release=args.release, manifest=args.manifest)
    for problem in found:
        print(problem, file=sys.stderr)
    print(f"{len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
