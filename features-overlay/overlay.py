"""Run the pristine upstream acceptance suite against `rusty_pptx` without copying step files.

Two mechanisms, nothing else:
  * `AliasFinder` makes `pptx` and `pptx.*` resolve to the same module objects as
    `rusty_pptx` and `rusty_pptx.*`.
  * `patches.toml` lists the literal expectations that name the import root; `apply_patches`
    rewrites them in an in-memory copy of a step module.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.util
import pathlib
import sys

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

PATCHES = pathlib.Path(__file__).resolve().parent / "patches.toml"
SOURCE_ROOT = "pptx"
TARGETS = ("pptx", "rusty_pptx")
FIELDS = {"target", "file", "lines", "old", "new", "reason"}


class OverlayError(Exception):
    pass


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, real_name: str):
        self.real_name = real_name
        self.real_spec = None
        self.real_loader = None

    def create_module(self, spec):
        module = importlib.import_module(self.real_name)
        self.real_spec = module.__spec__
        self.real_loader = module.__loader__
        return module

    def exec_module(self, module):
        # module_from_spec stamped the alias spec onto the real module
        module.__spec__ = self.real_spec
        module.__loader__ = self.real_loader


class AliasFinder(importlib.abc.MetaPathFinder):
    def __init__(self, source: str, target: str):
        self.source = source
        self.target = target

    def find_spec(self, fullname, path=None, target=None):
        if fullname != self.source and not fullname.startswith(self.source + "."):
            return None
        real_name = self.target + fullname[len(self.source) :]
        return importlib.util.spec_from_loader(fullname, _AliasLoader(real_name))


def install(target: str) -> AliasFinder | None:
    if target not in TARGETS:
        raise OverlayError(f"unknown target {target!r}")
    if target == SOURCE_ROOT:
        return None
    finder = AliasFinder(SOURCE_ROOT, target)
    sys.meta_path.insert(0, finder)
    return finder


def load_patches(path: pathlib.Path = PATCHES) -> list[dict]:
    with open(path, "rb") as f:
        table = tomllib.load(f).get("patch", [])
    for entry in table:
        if set(entry) != FIELDS:
            raise OverlayError(f"patch needs exactly {sorted(FIELDS)}: {entry}")
        if "\n" in entry["old"] or "\n" in entry["new"]:
            raise OverlayError(f"patch text must be a single line: {entry['file']}")
        first, last = entry["lines"]
        if not 1 <= first <= last:
            raise OverlayError(f"bad line range {entry['lines']} in {entry['file']}")
    return table


def apply_patches(
    rel_path: str, source: str, target: str, table: list[dict] | None = None
) -> str:
    """Return `source` with the patches for `rel_path` and `target` applied.

    Every entry for the file is checked against the source whatever the target, so the
    table cannot drift from the upstream text unnoticed.
    """
    entries = load_patches() if table is None else table
    lines = source.splitlines(keepends=True)
    for entry in entries:
        if entry["file"] != rel_path:
            continue
        first, last = entry["lines"]
        window = "".join(lines[first - 1 : last])
        hits = window.count(entry["old"])
        if hits != 1:
            raise OverlayError(
                f"{rel_path}:{first}-{last}: expected one {entry['old']!r}, found {hits}"
            )
        if entry["target"] != target:
            continue
        for index in range(first - 1, min(last, len(lines))):
            if entry["old"] in lines[index]:
                lines[index] = lines[index].replace(entry["old"], entry["new"])
                break
    return "".join(lines)
