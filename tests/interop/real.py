"""Open and save one corpus deck on both sides, and plant differences the comparison must see."""

from __future__ import annotations

import io
import pathlib
import zipfile
from dataclasses import dataclass

from tests.corpus_mutation.runner import OK_OUTCOMES, run_case_in
from tests.corpus_mutation.worker import LEVELS
from tests.interop.corpus import MANIFEST_PATH, DeckEntry, load_manifest

DECK_TIMEOUT = 300
EQUAL = "opened+saved equal"
assert EQUAL in OK_OUTCOMES


@dataclass(frozen=True)
class LevelRun:
    level: str
    outcome: str
    oracle: dict
    candidate: dict
    differences: list
    oracle_save: pathlib.Path | None
    candidate_save: pathlib.Path | None


def public_decks() -> list[DeckEntry]:
    return [
        d for d in load_manifest(MANIFEST_PATH).decks if d.redistribution == "public"
    ]


def run_deck(deck: DeckEntry, folder: pathlib.Path) -> dict[str, LevelRun]:
    """Open, read, save on python-pptx and on rusty_pptx, each in its own interpreter."""
    path = deck.resolve_path()
    found = run_case_in(folder, path.read_bytes(), DECK_TIMEOUT)
    runs = {}
    for level in LEVELS:
        outcome, oracle, candidate, diffs = found[level]
        saves = [folder / f"{level}-{side}.pptx" for side in ("oracle", "candidate")]
        kept = [p if p.is_file() else None for p in saves]
        runs[level] = LevelRun(level, outcome, oracle, candidate, diffs, *kept)
    return runs


def rewrite(data: bytes, edit) -> bytes:
    """`data` with each member passed through `edit(name, bytes) -> bytes | None` (None drops it)."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            changed = edit(info.filename, src.read(info))
            if changed is not None:
                dst.writestr(info, changed)
    return out.getvalue()


def _first(name_ok, change):
    done = []

    def edit(name, data):
        if done or not name_ok(name):
            return data
        done.append(name)
        return change(data)

    return edit, done


def plant(data: bytes, kind: str) -> bytes:
    """`data` with exactly one difference of `kind`, the five the strict comparison names."""
    xml_slide = lambda n: n.startswith("ppt/slides/slide") and n.endswith(".xml")
    if kind == "member name":
        edit, done = _first(lambda n: n.startswith("ppt/slides/_rels/"), lambda d: None)
    elif kind == "content type":
        edit, done = _first(
            lambda n: n == "[Content_Types].xml",
            lambda d: d.replace(b'ContentType="', b'ContentType="x-', 1),
        )
    elif kind == "relationship id":
        edit, done = _first(
            lambda n: n.startswith("ppt/slides/_rels/"),
            lambda d: d.replace(b'Id="rId', b'Id="rId9', 1),
        )
    elif kind == "xml tree":
        edit, done = _first(
            xml_slide, lambda d: d.replace(b"<p:cSld", b'<p:cSld planted="1"', 1)
        )
    elif kind == "payload":
        edit, done = _first(
            lambda n: n.startswith("ppt/media/"),
            lambda d: d[:-1] + bytes([d[-1] ^ 1]),
        )
    else:
        raise ValueError(kind)
    planted = rewrite(data, edit)
    if not done:
        raise LookupError(f"no member to plant a {kind} difference in")
    return planted


PLANTED = ("member name", "content type", "relationship id", "xml tree", "payload")
