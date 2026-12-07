"""Hand saved packages to the artifact manifest that `check_task` validates after its tests."""

from __future__ import annotations

import os
import pathlib
import shutil

ENV = "RUSTY_PPTX_ARTIFACT_MANIFEST"
REPORT_DIR = pathlib.Path(__file__).resolve().parents[2] / "target" / "interop"


def pair_line(candidate, oracle, pages: int | None) -> str:
    fields = [str(candidate), str(oracle)]
    if pages is not None:
        fields.append(f"pages={pages}")
    return "\t".join(fields) + "\n"


def write_manifest(path: pathlib.Path, pairs: list[tuple]) -> pathlib.Path:
    """`pairs` are (candidate, oracle, pages or None)."""
    path.write_text("".join(pair_line(*pair) for pair in pairs), "utf-8")
    return path


def append_to_environment(group: str, pairs: list[tuple]) -> int:
    """Copy the pairs beside the manifest `check_task` named, so they outlive the test's own
    temporary directory, and list them there. Returns how many were listed (0 without it)."""
    target = os.environ.get(ENV)
    if not target:
        return 0
    manifest = pathlib.Path(target)
    kept = manifest.with_name(manifest.name + ".files") / group
    lines = []
    for index, (candidate, oracle, pages) in enumerate(pairs):
        slot = kept / f"{index:04d}"
        slot.mkdir(parents=True, exist_ok=True)
        copies = [
            pathlib.Path(
                shutil.copyfile(src, slot / f"{side}-{pathlib.Path(src).name}")
            )
            for side, src in (("candidate", candidate), ("oracle", oracle))
        ]
        lines.append(pair_line(copies[0].resolve(), copies[1].resolve(), pages))
    with open(manifest, "a", encoding="utf-8") as handle:
        handle.write("".join(lines))
    return len(lines)
