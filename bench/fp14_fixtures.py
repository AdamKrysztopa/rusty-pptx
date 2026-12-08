"""FP14 inputs: built by python-pptx 1.0.2 into the run's scratch root, byte for byte the same on
every build of one interpreter and machine, so the frozen plan pins their hashes.

`stage` runs each recipe in a watched child (`python -I bench/fp14_fixtures.py NAME DIR`).
The external corpus (CORP1) is untrusted: this module only hashes its bytes in the parent, and
every open of one of its decks happens in a watched child.
"""

from __future__ import annotations

import datetime
import hashlib
import importlib.util
import json
import shutil
import sys
import zipfile
from contextlib import contextmanager
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = Path(__file__).resolve()
NAMES = (
    "deck300",
    "deck1000",
    "deck5000",
    "media",
    "charts",
    "inherit",
    "edited",
    "template20",
    "batch100",
    "merge3",
)
VIRTUAL = {"batch10": ("batch100", 10)}
BATCH_DECKS, BATCH_SLIDES = 100, 100
MERGE_SLIDES, MERGE_SEEDS = 12, (101, 102, 103)
RECIPES = {
    "deck10": "copy of bench/fixtures/deck10.pptx",
    "deck300": "copy of bench/fixtures/deck300.pptx",
    "deck1000": "bench.fixtures.build_deck, protocol.FIXTURES seed",
    "deck5000": "bench.fixtures.build_deck, protocol.FIXTURES seed",
    "media": "bench.workloads.build_media_deck",
    "charts": "bench.fast_fp7.make_charts",
    "inherit": "bench.fast_fp7.make_inheriting(deck300)",
    "edited": "bench.fast_diff.make_edited(deck300)",
    "template20": "bench.fast_fill.build_template(slides=20)",
    "batch100": "bench.fixtures.build_deck(100, seed) for seeds 0-99",
    "merge3": "bench.fixtures.build_deck(12, seed) for seeds 101-103",
}
BUILD_TIMEOUT = 3600
OPEN_TIMEOUT = 60
CORPUS_PER_SOURCE = 4
CORPUS_SOURCES = ("poi", "libreoffice", "open-xml-sdk")
CREATED = datetime.datetime(2026, 11, 19)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def frozen_writers():
    """No clock reaches a saved byte: ZIP member times, and the creation time XlsxWriter puts
    into the workbook of a chart."""
    import xlsxwriter.workbook

    from bench.fixtures import _frozen_zip_clock

    real = xlsxwriter.workbook.Workbook.__init__

    def init(self, *args, **kwargs):
        real(self, *args, **kwargs)
        self.set_properties({"created": CREATED})

    xlsxwriter.workbook.Workbook.__init__ = init
    try:
        with _frozen_zip_clock():
            yield
    finally:
        xlsxwriter.workbook.Workbook.__init__ = real


def _committed(name: str) -> Path:
    """A committed deck, refused unless it is the pinned one."""
    from bench import fixtures, protocol

    spec = protocol.FIXTURES[name]
    data = fixtures.path(name).read_bytes()
    if (
        fixtures.sha256(data) != spec.file_sha256
        or fixtures.content_digest(data) != spec.content_sha256
    ):
        raise SystemExit(f"{name}: not the deck pinned in bench/protocol.py")
    return fixtures.path(name)


def _media_witness(path: Path) -> dict:
    from bench.workloads import MEDIA_COUNT, MOVIE_BYTES

    with zipfile.ZipFile(path) as z:
        movies = [i for i in z.infolist() if i.file_size == MOVIE_BYTES]
        thumbnails = [
            i.file_size
            for i in z.infolist()
            if i.filename.startswith("docProps/thumbnail.")
        ]
    if len(movies) != MEDIA_COUNT or len(thumbnails) != 1 or not thumbnails[0]:
        raise SystemExit(
            f"media: {len(movies)} movies of {MOVIE_BYTES} bytes, thumbnails {thumbnails}"
        )
    return {"movies": len(movies), "thumbnail_bytes": thumbnails[0]}


def build(name: str, folder: Path) -> dict:
    """The recipe of `name` into `folder`; runs in the build child."""
    from bench import fixtures, protocol

    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{name}.pptx"
    meta: dict = {}
    files = [out]
    if name in ("deck10", "deck300"):
        shutil.copyfile(_committed(name), out)
    elif name in ("deck1000", "deck5000"):
        spec = protocol.FIXTURES[name]
        data = fixtures.build_deck(spec.slides, spec.seed)
        if fixtures.content_digest(data) != spec.content_sha256:
            raise SystemExit(f"{name}: content digest differs from bench/protocol.py")
        out.write_bytes(data)
    elif name == "batch100":
        files = []
        for seed in range(BATCH_DECKS):
            path = folder / f"deck-{seed:03d}.pptx"
            path.write_bytes(fixtures.build_deck(BATCH_SLIDES, seed))
            files.append(path)
    elif name == "merge3":
        files = []
        for at, seed in enumerate(MERGE_SEEDS):
            path = folder / f"part{at:02d}.pptx"
            path.write_bytes(fixtures.build_deck(MERGE_SLIDES, seed))
            files.append(path)
    elif name == "media":
        from bench.workloads import build_media_deck

        build_media_deck(out)
        meta = _media_witness(out)
    elif name in ("charts", "inherit"):
        from bench import fast_fp7

        with frozen_writers():
            if name == "charts":
                fast_fp7.make_charts(str(out))
            else:
                fast_fp7.make_inheriting(str(_committed("deck300")), str(out))
    elif name in ("edited", "template20"):
        from bench.fp14_jobs import TEMPLATE_SLIDES, alias

        # The FP10 and FP11 recipes are written against rusty_pptx; python-pptx writes here.
        alias("rusty_pptx", "pptx")
        with frozen_writers():
            if name == "edited":
                from bench.fast_diff import make_edited

                expect, recipes = make_edited(_committed("deck300"), out)
                meta = {"expect": expect, "recipes": recipes}
            else:
                from bench.fast_fill import build_template

                build_template(out, TEMPLATE_SLIDES)
    else:
        raise SystemExit(f"unknown fixture {name!r}")
    return {"files": [f.name for f in files], "meta": meta}


def _watched(python, *args: str, timeout: float) -> str:
    from bench import fp14_watch

    verdict = fp14_watch.run([str(python), "-I", str(SCRIPT), *args], timeout)
    if verdict.kind != "ok":
        raise RuntimeError(
            f"{' '.join(args[:2])}: {verdict.kind} {verdict.why} {verdict.stderr[-1500:]}"
        )
    return verdict.stdout


def stage(root: Path, names, python) -> dict:
    """Build `names` under `root`; the manifest of what was written."""
    manifest = {}
    for name in names:
        folder = root / name
        made = json.loads(
            _watched(python, name, str(folder), timeout=BUILD_TIMEOUT).splitlines()[-1]
        )
        manifest[name] = {
            "recipe": RECIPES[name],
            "meta": made["meta"],
            "files": [
                {
                    "path": f"{name}/{file}",
                    "sha256": sha256(folder / file),
                    "bytes": (folder / file).stat().st_size,
                }
                for file in made["files"]
            ],
        }
    return manifest


def input_files(manifest: dict, name: str) -> list[dict]:
    if name in VIRTUAL:
        base, count = VIRTUAL[name]
        return manifest[base]["files"][:count]
    return manifest[name]["files"]


def input_paths(manifest: dict, root: Path, name: str) -> list[str]:
    return [str(root / f["path"]) for f in input_files(manifest, name)]


def base_names(inputs) -> list[str]:
    """The fixtures that must be built for `inputs`, in build order."""
    wanted = {VIRTUAL.get(name, (name, 0))[0] for name in inputs}
    return sorted(wanted, key=lambda n: (NAMES.index(n) if n in NAMES else -1, n))


def verify_staged(manifest: dict, root: Path) -> list[str]:
    """The files under `root` that are not the manifest's."""
    problems = []
    for name, entry in manifest.items():
        for file in entry["files"]:
            path = root / file["path"]
            if not path.is_file():
                problems.append(f"{name}: {file['path']} is missing")
            elif sha256(path) != file["sha256"]:
                problems.append(f"{name}: {file['path']} differs from the frozen plan")
    return problems


# ---- the external corpus


def _pick(pool: list[dict]) -> list[tuple[dict, str]]:
    chosen: list[tuple[dict, str]] = []

    def take(candidates, why):
        taken = {r["id"] for r, _ in chosen}
        for row in candidates:
            if row["id"] not in taken:
                chosen.append((row, why))
                return

    take(sorted(pool, key=lambda r: -r["screen"]["slides"]), "most slides")
    for trait in ("charts", "notes", "media"):
        take([r for r in pool if r["screen"].get(trait)], trait)
    while len(chosen) < min(CORPUS_PER_SOURCE, len(pool)):
        take(pool, "fill")
    return chosen


def select_corpus(rows: list[dict], failed_open: dict[str, str]) -> dict:
    """Four decks per source: the most slides, then the first other deck with charts, with notes
    and with media, in SHA-256 order; empty slots take the next decks in that order."""
    selected, eligible, excluded = [], {}, []
    for source in CORPUS_SOURCES:
        pool = []
        for row in rows:
            if row["source"] != source:
                continue
            result = row["screen"]["result"]
            if result != "ok":
                excluded.append({"id": row["id"], "reason": f"screen: {result}"})
            elif row["id"] in failed_open:
                excluded.append({"id": row["id"], "reason": failed_open[row["id"]]})
            else:
                pool.append(row)
        pool.sort(key=lambda r: r["sha256"])
        eligible[source] = len(pool)
        chosen = _pick(pool)
        selected += [
            {
                "id": row["id"],
                "source": source,
                "path": row["path"],
                "sha256": row["sha256"],
                "bytes": row["size"],
                "slides": row["screen"]["slides"],
                "why": why,
            }
            for row, why in chosen
        ]
    return {"eligible": eligible, "selected": selected, "excluded": excluded}


def _fetch_script():
    spec = importlib.util.spec_from_file_location(
        "fp14_fetch_corpus", REPO / "scripts" / "fetch_external_corpus.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _run_fetch(root: Path) -> None:
    script = _fetch_script()
    if script.main(["--root", str(root)]) or script.main(
        ["--root", str(root), "--verify"]
    ):
        raise RuntimeError("the external corpus could not be fetched and verified")


def prepare_corpus(root: Path, oracle_pythons: list) -> dict:
    """Fetch the whole pinned corpus under `root`, recheck every screened deck opens on each
    interpreter, and freeze the sample."""
    script = _fetch_script()
    root.mkdir(parents=True)
    manifest = script.CORPUS / "manifest.toml"
    shutil.copyfile(manifest, root / "manifest.toml")
    _run_fetch(root)
    rows = script.load(root)["file"]
    failed: dict[str, str] = {}
    for row in rows:
        if row["screen"]["result"] != "ok":
            continue
        path = script.local_path(root, row["source"], row["path"])
        for python in oracle_pythons:
            try:
                _watched(python, "--open", str(path), timeout=OPEN_TIMEOUT)
            except RuntimeError as error:
                failed[row["id"]] = f"open: {str(error)[-300:]}"
                break
    return {"manifest_sha256": sha256(manifest), **select_corpus(rows, failed)}


def fetch_selected(root: Path, selection: dict) -> dict:
    """Download only the frozen sample under `root`; fixture manifest entries `corpus-NN`."""
    script = _fetch_script()
    manifest = script.CORPUS / "manifest.toml"
    if sha256(manifest) != selection["manifest_sha256"]:
        raise RuntimeError("the corpus manifest is not the one of the frozen plan")
    corpus = root / "corpus"
    corpus.mkdir(parents=True)
    wanted = {s["id"] for s in selection["selected"]}
    rows = [r for r in script.load(script.CORPUS)["file"] if r["id"] in wanted]
    (corpus / "manifest.toml").write_text(
        script.manifest_text(rows, []), encoding="utf-8"
    )
    _run_fetch(corpus)
    return corpus_entries(selection)


def corpus_entries(selection: dict) -> dict:
    return {
        f"corpus-{at:02d}": {
            "recipe": f"CORP1 {deck['id']}",
            "meta": {},
            "files": [
                {
                    "path": f"corpus/{deck['source']}/{deck['path']}",
                    "sha256": deck["sha256"],
                    "bytes": deck["bytes"],
                }
            ],
        }
        for at, deck in enumerate(selection["selected"])
    }


def main(argv: list[str]) -> int:
    sys.path.append(str(REPO))
    if argv[0] == "--open":
        import pptx

        len(pptx.Presentation(argv[1]).slides)
        return 0
    name, folder = argv
    print(json.dumps(build(name, Path(folder))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
