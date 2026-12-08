"""FP14 job registry: one job on python-pptx 1.0.2 (side A), on the compatible `rusty_pptx` API
(side B) and on `rusty_pptx.fast` (side C).

A and B run the same reference code; B resolves `pptx` to `rusty_pptx` before anything imports
it. `bind` resolves every name and returns the timed operation. `evidence` turns a result into
section digests outside the clock; `verify` checks a writer's saved packages (it needs lxml,
openpyxl and python-pptx, so it runs in the controller's environment, never in a measured one).
"""

from __future__ import annotations

import datetime
import hashlib
import importlib
import importlib.abc
import importlib.util
import json
import math
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import ClassVar

from bench import fp14_graph
from bench.fixtures import content_digest
from bench.fp14_text import THUMBNAIL_GAP

REPO = Path(__file__).resolve().parent.parent
FAST_TESTS = REPO / "tests" / "fast"

SEARCH_PATTERN = "café budget"
REPLACE_MAPPING = {"café budget": "café forecast"}
CORE_TITLE = "FP14 core title Δ"
CORE_REVISION = 7
CORE_MODIFIED = datetime.datetime(2026, 11, 19, 12, 30, 0)
SELECT_INDICES = (269, 0, 104, 30, 299, 114, 211, 61, 234, 122)
FILL_RECORD = 0
TEMPLATE_SLIDES = 20
CHART_COUNT = 80
CHART_ROWS = 80 * 2 * 64
SELECT_OMITTED = ["view-state", "thumbnail", "app-slide-inventory"]
MERGE_OMITTED = [*SELECT_OMITTED, "later-deck-metadata"]
MERGE_REUSED = {"masters_reused": 2, "layouts_reused": 22}


# ---- digests


def _feed(sink, value) -> None:
    """A typed encoding: 1, 1.0 and True differ, and so do 0.0 and -0.0."""
    if value is None:
        sink(b"N")
    elif value is True:
        sink(b"T")
    elif value is False:
        sink(b"F")
    elif isinstance(value, int):
        sink(b"i%d;" % int(value))
    elif isinstance(value, float):
        sink(b"f" + float.hex(value).encode() + b";")
    elif isinstance(value, str):
        data = str.encode(value, "utf-8", "surrogatepass")
        sink(b"s%d:" % len(data))
        sink(data)
    elif isinstance(value, bytes):
        sink(b"b%d:" % len(value))
        sink(value)
    elif isinstance(value, (list, tuple)):
        sink(b"[")
        for item in value:
            _feed(sink, item)
        sink(b"]")
    elif isinstance(value, dict):
        sink(b"{")
        for key in sorted(value):
            _feed(sink, key)
            _feed(sink, value[key])
        sink(b"}")
    else:
        raise TypeError(f"no digest for {type(value).__name__}")


def digest(value) -> str:
    sha = hashlib.sha256()
    _feed(sha.update, value)
    return sha.hexdigest()


def _file_sha256(path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def outputs_digest(dest: Path) -> tuple[str, int]:
    """Every file under `dest`: a package by its member names and bytes (ZIP metadata aside),
    anything else by its bytes. And their total size."""
    rows, total = [], 0
    for path in sorted(p for p in Path(dest).rglob("*") if p.is_file()):
        total += path.stat().st_size
        if path.suffix == ".pptx":
            key = content_digest(path.read_bytes())
        else:
            key = _file_sha256(path)
        rows.append([path.relative_to(dest).as_posix(), key])
    return digest(rows), total


# ---- sides


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, real_name: str):
        self.real_name = real_name

    def create_module(self, spec):
        module = importlib.import_module(self.real_name)
        self.real_spec, self.real_loader = module.__spec__, module.__loader__
        return module

    def exec_module(self, module):
        # module_from_spec stamped the alias spec onto the real module
        module.__spec__, module.__loader__ = self.real_spec, self.real_loader


class _AliasFinder(importlib.abc.MetaPathFinder):
    def __init__(self, source: str, target: str):
        self.source, self.target = source, target

    def find_spec(self, fullname, path=None, target=None):
        if fullname != self.source and not fullname.startswith(self.source + "."):
            return None
        return importlib.util.spec_from_loader(
            fullname, _AliasLoader(self.target + fullname[len(self.source) :])
        )


def alias(source: str, target: str):
    """Make `source` and `source.*` the module objects of `target`. Refused once `source` is
    imported: the names already bound would keep the other library."""
    if source in sys.modules:
        raise RuntimeError(f"{source} is already imported; it cannot become {target}")
    finder = _AliasFinder(source, target)
    sys.meta_path.insert(0, finder)
    return finder


def setup_side(side: str) -> None:
    if side == "B":
        alias("pptx", "rusty_pptx")


def foreign_modules(side: str, modules: dict | None = None) -> list[str]:
    """The modules of the library this side must not touch."""
    modules = sys.modules if modules is None else modules
    found = []
    for name, module in list(modules.items()):
        root = name.partition(".")[0]
        file = (getattr(module, "__file__", None) or "").replace(os.sep, "/")
        if side == "A":
            bad = root == "rusty_pptx"
        elif side == "C":
            bad = root == "pptx"
        else:
            real = getattr(module, "__name__", "").partition(".")[0]
            bad = (root == "pptx" and real != "rusty_pptx") or (
                "-packages/pptx/" in file
            )
        if bad:
            found.append(name)
    return sorted(found)


def reference_module(stem: str, instance: str = ""):
    """A reference walker of `tests/fast`, which imports `pptx` at its top: loaded after
    `setup_side`, it binds the side's library. `instance` gives a caller its own copy to patch."""
    name = f"fp14_ref_{stem}{instance}"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, FAST_TESTS / f"{stem}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


# ---- the normal form of a deck tree


def _by_rid(relationships):
    return sorted(relationships, key=lambda r: r["r_id"])


def _deck_digest(deck: dict) -> str:
    # python-pptx has no diagnostics: their entries are outside the comparison, as in
    # tests/fast/support.py `normal`, and the list itself must be there
    if isinstance(deck.get("diagnostics"), list):
        deck["diagnostics"] = []
    return digest(deck)


def tree_sections(tree: dict) -> dict:
    """Digests of a deck tree, one per slide: parts by name and relationships by rId (the order
    FP1 leaves open), everything else as it is. Copies only the lists it reorders."""
    deck = {k: v for k, v in tree.items() if k != "slides"}
    deck["parts"] = [
        dict(part, relationships=_by_rid(part["relationships"]))
        for part in sorted(tree["parts"], key=lambda p: p["partname"])
    ]
    deck["relationships"] = _by_rid(tree["relationships"])
    out = {"deck": _deck_digest(deck)}
    for at, slide in enumerate(tree["slides"]):
        out[f"slide:{at}"] = digest(
            dict(slide, relationships=_by_rid(slide["relationships"]))
        )
    return out


def json_sections(tree: dict) -> dict:
    """The same split for a decoded JSON document, whose every array order is part of the
    result; only the order of object keys is free."""
    out = {"deck": _deck_digest({k: v for k, v in tree.items() if k != "slides"})}
    for at, slide in enumerate(tree["slides"]):
        out[f"slide:{at}"] = digest(slide)
    return out


def tree_counts(tree: dict) -> dict:
    counts = {"slides": len(tree["slides"]), "shapes": 0, "runs": 0}

    def frame(tf):
        if tf is not None:
            counts["runs"] += sum(len(p["runs"]) for p in tf["paragraphs"])

    for slide in tree["slides"]:
        stack = list(slide["shapes"])
        while stack:
            shape = stack.pop()
            counts["shapes"] += 1
            stack.extend(shape["shapes"])
            frame(shape["text_frame"])
            if shape["table"] is not None:
                for row in shape["table"]["rows"]:
                    for cell in row["cells"]:
                        frame(cell["text_frame"])
        if slide["notes"] is not None:
            frame(slide["notes"]["text_frame"])
    return counts


def _finite(values):
    if values is None:
        return None
    return [v if v is None or math.isfinite(v) else None for v in values]


def _ref_json():
    """The reference `to_json`: the walk's own tree, serialised once. It is the FAST schema,
    class tags included, with a non-finite cache value written as null."""
    tree = reference_module("oracle_tree", "_json")
    tree.numbers = _finite

    def one(path) -> bytes:
        return json.dumps(
            tree.bench_tree(path),
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")

    return one


def _text_rows(records) -> list:
    return [
        (r["index"], r["slide_id"], r["title"], r["text"], r["notes"]) for r in records
    ]


def _fast_text_rows(records) -> list:
    return [(r.index, r.slide_id, r.title, r.text, r.notes) for r in records]


def _text_counts(rows) -> dict:
    return {"records": len(rows), "characters": sum(len(r[3]) for r in rows)}


def _missing(counts: dict, *names: str) -> list[str]:
    return [f"no {name}" for name in names if not counts.get(name)]


# ---- jobs


class Job:
    sides = "ABC"
    unavailable: ClassVar[dict[str, str]] = {}
    kind = "read"
    threads = 1
    per_source = False
    allow_slide_renames = False

    def __init__(self, id: str, inputs: tuple[str, ...], fw: str | None = None):
        self.id, self.inputs, self.fw = id, inputs, fw

    def bind(self, side: str, paths: list[str]):
        """The operation of `side`, called with a fresh empty directory."""
        if side == "C":
            return self.fast(importlib.import_module("rusty_pptx.fast"), paths)
        return self.reference(importlib.import_module("pptx"), paths)

    def evidence(self, result, dest: Path) -> dict:
        raise NotImplementedError

    def witness(self, evidence: dict, paths: list[str], meta: dict) -> list[str]:
        """Why the reference result is too thin to be a measurement."""
        raise NotImplementedError


class Parse(Job):
    effective = False

    def reference(self, pptx, paths):
        tree = reference_module("oracle_tree")
        path = paths[0]
        return lambda dest: tree.bench_tree(path)

    def fast(self, fast, paths):
        from tests.fast.tree import to_tree

        path, effective = paths[0], self.effective
        if effective:
            return lambda dest: to_tree(fast.parse(path, effective=True))
        return lambda dest: to_tree(fast.parse(path))

    def evidence(self, result, dest):
        return {"sections": tree_sections(result), "counts": tree_counts(result)}

    def witness(self, evidence, paths, meta):
        text = () if "media" in meta else ("runs",)  # the media deck holds no text
        return _missing(evidence["counts"], "slides", "shapes", *text)


class ParseEffective(Parse):
    effective = True

    def reference(self, pptx, paths):
        tree = reference_module("oracle_tree", "_effective")
        fonts = reference_module("oracle_fp7")

        class Effective(reference_module("oracle_tree").Walker):
            def run_tree(self, run, addr, part):
                record = super().run_tree(run, addr, part)
                record["size"], record["font_name"] = fonts.effective(
                    run._r, run._r.getparent()
                )
                return record

        tree.Walker = Effective
        path = paths[0]
        return lambda dest: tree.bench_tree(path)

    def witness(self, evidence, paths, meta):
        """Counted from python-pptx alone: runs that took a font from their paragraph, and
        placeholders with a position they do not store."""
        import pptx
        from pptx.oxml.ns import qn

        walk = reference_module("oracle_exports").walk
        fonts = reference_module("oracle_fp7")
        found = {"font fallbacks": 0, "inherited positions": 0}
        for slide in pptx.Presentation(paths[0]).slides:
            for shape in walk(slide.shapes):
                element = shape._element
                if element.has_ph_elm and not element.xpath("./p:spPr/a:xfrm"):
                    found["inherited positions"] += shape.left is not None
                if element.tag == qn("p:sp") and element.txBody is not None:
                    for paragraph in shape.text_frame.paragraphs:
                        for run in paragraph.runs:
                            r_pr = run._r.rPr
                            own = None if r_pr is None else r_pr.sz
                            size, _ = fonts.effective(run._r, paragraph._p)
                            found["font fallbacks"] += own is None and size is not None
        evidence["counts"].update(found)
        return super().witness(evidence, paths, meta) + _missing(
            found, "font fallbacks", "inherited positions"
        )


class Json(Job):
    def reference(self, pptx, paths):
        one, path = _ref_json(), paths[0]
        return lambda dest: one(path)

    def fast(self, fast, paths):
        path = paths[0]
        return lambda dest: fast.to_json(path)

    def evidence(self, result, dest):
        tree = json.loads(result.decode("utf-8"))
        return {
            "sections": json_sections(tree),
            "counts": tree_counts(tree),
            "output_bytes": len(result),
        }

    witness = Parse.witness


class Text(Job):
    def reference(self, pptx, paths):
        exports = reference_module("oracle_exports")
        path = paths[0]
        return lambda dest: _text_rows(exports.bench_text(path, False, True))

    def fast(self, fast, paths):
        path = paths[0]
        return lambda dest: _fast_text_rows(
            fast.extract_text(path, notes=False, tables=True)
        )

    def evidence(self, result, dest):
        return {
            "sections": {f"slide:{i}": digest(row) for i, row in enumerate(result)},
            "counts": _text_counts(result),
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "records", "characters")


class Markdown(Job):
    def reference(self, pptx, paths):
        exports = reference_module("oracle_exports")
        path = paths[0]
        return lambda dest: exports.bench_markdown(path, True, True)

    def fast(self, fast, paths):
        path = paths[0]
        return lambda dest: fast.to_markdown(path, notes=True, tables=True)

    def evidence(self, result, dest):
        return {
            "sections": {"markdown": digest(result)},
            "counts": {
                "characters": len(result),
                "slides": result.count("## Slide "),
                "notes": result.count("### Notes"),
                "table rules": result.count("| --- |"),
            },
            "output_bytes": len(result.encode("utf-8")),
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "slides", "notes", "table rules")


class Inventory(Job):
    def reference(self, pptx, paths):
        fp6 = reference_module("oracle_fp6")
        path = paths[0]
        return lambda dest: fp6.inventory_of(path, pptx.Presentation(path))

    def fast(self, fast, paths):
        from bench.fast_inventory import inventory_plain

        path = paths[0]
        return lambda dest: inventory_plain(fast.inventory(path))

    def evidence(self, result, dest):
        return {
            "sections": {name: digest(value) for name, value in result.items()},
            "counts": {
                "slides": result["slide_count"],
                "media": len(result["media"]),
                "fonts": len(result["fonts_used"]),
                "shape kinds": len(result["shape_counts"]),
            },
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "slides", "media", "shape kinds")


class Metadata(Job):
    def reference(self, pptx, paths):
        fp6 = reference_module("oracle_fp6")
        path = paths[0]
        return lambda dest: fp6.metadata_of(pptx.Presentation(path))

    def fast(self, fast, paths):
        from bench.fast_inventory import properties_plain

        path = paths[0]
        return lambda dest: properties_plain(fast.metadata(path))

    def evidence(self, result, dest):
        return {
            "sections": {name: digest(value) for name, value in result.items()},
            "counts": {"fields": len(result), "set": sum(map(bool, result.values()))},
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "fields", "set")


def zip_thumbnail(path):
    """The stdlib reference: one ZIP open, the root relationship checked, the raw member."""
    from xml.etree import ElementTree

    office = (
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
        "officeDocument"
    )
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if "[Content_Types].xml" not in names or "_rels/.rels" not in names:
            raise RuntimeError("not a package")
        main = [
            rel
            for rel in ElementTree.fromstring(z.read("_rels/.rels"))
            if rel.get("Type") == office
        ]
        if len(main) != 1 or main[0].get("TargetMode") == "External":
            raise RuntimeError("no single internal officeDocument relationship")
        if main[0].get("Target").lstrip("/") not in names:
            raise RuntimeError("the officeDocument relationship has no member")
        found = [
            n
            for n in names
            if n.startswith("docProps/thumbnail.") and "/" not in n[len("docProps/") :]
        ]
        if not found:
            return None
        if len(found) != 1:
            raise RuntimeError("more than one thumbnail")
        return z.read(found[0])


class Thumbnail(Job):
    sides = "AC"
    unavailable: ClassVar = {"B": THUMBNAIL_GAP}

    def bind(self, side, paths):
        path = paths[0]
        if side == "A":
            return lambda dest: zip_thumbnail(path)
        if side != "C":
            raise ValueError("thumbnail has no compatible-API side")
        fast = importlib.import_module("rusty_pptx.fast")
        return lambda dest: fast.thumbnail(path)

    def evidence(self, result, dest):
        return {
            "sections": {"thumbnail": digest(result)},
            "counts": {"bytes": 0 if result is None else len(result)},
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "bytes")


class ExtractMedia(Job):
    def reference(self, pptx, paths):
        from bench.fast_inventory import output_names

        fp6 = reference_module("oracle_fp6")
        path = paths[0]

        def extract(dest):
            parts = fp6.media_parts(pptx.Presentation(path).part.package)
            names = output_names([str(p.partname) for p in parts])
            items = []
            with zipfile.ZipFile(path) as z:
                for part, name in zip(parts, names):
                    info = z.getinfo(str(part.partname).lstrip("/"))
                    with open(os.path.join(dest, name), "xb") as sink:
                        sink.write(part.blob)
                    items.append(
                        {
                            "partname": str(part.partname),
                            "content_type": part.content_type,
                            "compressed_size": info.compress_size,
                            "stored_size": info.file_size,
                            "output_name": name,
                        }
                    )
            return items

        return extract

    def fast(self, fast, paths):
        from bench.fast_inventory import media_plain

        path = paths[0]
        return lambda dest: [
            media_plain(m) for m in fast.extract_media(path, dest, workers=1)
        ]

    def evidence(self, result, dest):
        files = sorted(p.name for p in Path(dest).iterdir())
        sections = {"names": digest(files)}
        total = 0
        for at, item in enumerate(result):
            written = Path(dest) / item["output_name"]
            total += written.stat().st_size
            sections[f"media:{at}"] = digest([item, _file_sha256(written)])
        return {
            "sections": sections,
            "counts": {"files": len(files), "bytes": total},
            "output_bytes": total,
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "files", "bytes")


class ChartData(Job):
    def reference(self, pptx, paths):
        fp7 = reference_module("oracle_fp7")
        path = paths[0]

        def export(dest):
            records = fp7.walk(pptx.Presentation(path), verify=False, listed_ids=True)
            return [(record, fp7.projection(record)) for record in records]

        return export

    def fast(self, fast, paths):
        from tests.fast.tree import to_tree

        path = paths[0]
        return lambda dest: [(to_tree(c), c.to_csv()) for c in fast.chart_data(path)]

    def evidence(self, result, dest):
        from bench.fast_fp7 import rows_of

        sections = {}
        for at, (record, text) in enumerate(result):
            record = dict(record)
            # The oracle's two lists of unreadable points are FAST's diagnostics.
            if "errors" in record and not record["errors"] and not record["string_x"]:
                del record["errors"], record["string_x"]
                record["diagnostics"] = []
            sections[f"chart:{at}"] = digest([record, text])
        return {
            "sections": sections,
            "counts": {
                "charts": len(result),
                "rows": rows_of([text for _, text in result]),
            },
        }

    def witness(self, evidence, paths, meta):
        wanted = {"charts": CHART_COUNT, "rows": CHART_ROWS}
        return [
            f"{name}: {evidence['counts'][name]}, the recipe has {value}"
            for name, value in wanted.items()
            if evidence["counts"][name] != value
        ]


class Search(Job):
    threads = 4

    def reference(self, pptx, paths):
        from concurrent.futures import thread  # noqa: F401 - loaded before the clock

        from bench.fast_batch import oracle_search

        search = reference_module("oracle_search")
        return lambda dest: oracle_search(paths, SEARCH_PATTERN, self.threads, search)

    def fast(self, fast, paths):
        from bench.fast_batch import record_of

        return lambda dest: [
            record_of(h)
            for h in fast.search(
                paths,
                SEARCH_PATTERN,
                regex=False,
                ignore_case=False,
                notes=True,
                workers=self.threads,
            )
        ]

    def evidence(self, result, dest):
        by_source: dict[int, list] = {}
        for record in result:
            by_source.setdefault(record[0], []).append(record)
        sections = {f"source:{k}": digest(v) for k, v in by_source.items()}
        sections["order"] = digest([record[0] for record in result])
        return {
            "sections": sections,
            "counts": {"hits": len(result), "sources with hits": len(by_source)},
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "hits")


class Batch(Job):
    """A reference job mapped over every source on `threads` threads, in source order."""

    threads = 4
    per_source = True

    def reference(self, pptx, paths):
        from concurrent.futures import ThreadPoolExecutor, thread  # noqa: F401

        one = self.one()

        def run(dest):
            with ThreadPoolExecutor(max_workers=self.threads) as pool:
                return list(pool.map(one, paths))

        return run


class BatchParse(Batch):
    sections = staticmethod(tree_sections)

    def one(self):
        return reference_module("oracle_tree").bench_tree

    def fast(self, fast, paths):
        from tests.fast.tree import to_tree

        return lambda dest: [
            to_tree(d)
            for d in fast.parse_many(paths, workers=self.threads, on_error="raise")
        ]

    def evidence(self, result, dest):
        counts = {"sources": len(result), "slides": 0, "shapes": 0, "runs": 0}
        sections = {}
        for at, tree in enumerate(result):
            sections[f"source:{at}"] = digest(self.sections(tree))
            for name, value in tree_counts(tree).items():
                counts[name] += value
        return {"sections": sections, "counts": counts}

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "sources", "slides", "shapes", "runs")


class BatchJson(Batch):
    sections = staticmethod(json_sections)

    def one(self):
        return _ref_json()

    def fast(self, fast, paths):
        return lambda dest: fast.to_json_many(
            paths, workers=self.threads, on_error="raise"
        )

    def evidence(self, result, dest):
        trees = BatchParse.evidence(
            self, [json.loads(b.decode("utf-8")) for b in result], dest
        )
        return {**trees, "output_bytes": sum(map(len, result))}

    witness = BatchParse.witness


class BatchText(Batch):
    def one(self):
        exports = reference_module("oracle_exports")
        return lambda path: _text_rows(exports.bench_text(path, False, True))

    def fast(self, fast, paths):
        return lambda dest: [
            _fast_text_rows(records)
            for records in fast.extract_text_many(
                paths,
                notes=False,
                tables=True,
                workers=self.threads,
                on_error="raise",
            )
        ]

    def evidence(self, result, dest):
        rows = [row for records in result for row in records]
        return {
            "sections": {f"source:{i}": digest(v) for i, v in enumerate(result)},
            "counts": {"sources": len(result), **_text_counts(rows)},
        }

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "sources", "records", "characters")


class Diff(Job):
    allow_slide_renames = True

    def reference(self, pptx, paths):
        oracle = importlib.import_module("bench.fast_diff_oracle")
        before, after = paths
        return lambda dest: oracle.run(before, after)

    def fast(self, fast, paths):
        from bench.fast_diff import candidate_report

        before, after = paths
        return lambda dest: candidate_report(fast.diff(before, after, by="slide_id"))

    def evidence(self, result, dest):
        from bench.fast_diff_report import counts

        return {
            "sections": {name: digest(value) for name, value in result.items()},
            "counts": counts(result),
        }

    def witness(self, evidence, paths, meta):
        """The report holds exactly what the edit script of the `edited` fixture did."""
        from bench.fast_diff import recipe_witnesses

        expect, recipes = meta["edited"]["expect"], meta["edited"]["recipes"]
        counts = evidence["counts"]
        problems = [
            f"{name}: {counts.get(name, 0)}, the script made {value}"
            for name, value in expect.items()
            if name != "cross-run edits" and counts.get(name, 0) != value
        ]
        problems += [f"the script made no {k}" for k, v in expect.items() if not v]
        report = self.reference(None, paths)(None)
        try:
            recipe_witnesses(report, recipes)
        except RuntimeError as error:
            problems.append(str(error))
        return problems


# ---- writers


def _members(data: bytes) -> dict[str, bytes]:
    from tests.fast.edit_support import members

    return members(data)


def _strict(a: bytes, b: bytes, books=frozenset()) -> list[str]:
    from tests.oracle.canon.compare import compare

    return [str(d) for d in compare(a, b, generated_workbooks=frozenset(books))][:20]


def _workbooks(*packages: bytes) -> set[str]:
    return {n for data in packages for n in _members(data) if n.endswith(".xlsx")}


def _written(dest) -> list[str]:
    return sorted(
        p.relative_to(dest).as_posix() for p in Path(dest).rglob("*") if not p.is_dir()
    )


class Writer(Job):
    """A job that saves packages. `result` is `(report, fast_report)`: what both APIs say, and
    what only FAST says."""

    kind = "writer"

    def evidence(self, result, dest):
        report, extra = result
        content, size = outputs_digest(dest)
        return {
            "sections": {"report": digest(report)},
            "counts": self.counts(report, dest),
            "output_bytes": size,
            "verified_key": digest([content, extra]),
        }

    def counts(self, report, dest) -> dict:
        return {"files": sum(p.is_file() for p in Path(dest).rglob("*"))}

    def witness(self, evidence, paths, meta):
        return _missing(evidence["counts"], "files")

    def save_control(self, paths, expected_dir: Path) -> None:
        pass

    def verify(self, side, paths, dest, expected_dir, result) -> list[str]:
        raise NotImplementedError


class EditWriter(Writer):
    """One package in, one out. A and B must equal python-pptx's own save; FAST must equal the
    source with only the members python-pptx's edit changed."""

    def save_control(self, paths, expected_dir):
        import pptx

        pptx.Presentation(paths[0]).save(str(expected_dir / "control.pptx"))

    def verify(self, side, paths, dest, expected_dir, result):
        from tests.fast.edit_support import changed_between, spliced, untouched_exactly

        written = _written(dest)
        if written != ["out.pptx"]:
            return [f"outputs {written[:5]}, expected out.pptx alone"]
        source = Path(paths[0]).read_bytes()
        out = (Path(dest) / "out.pptx").read_bytes()
        edited = (Path(expected_dir) / "ref" / "out.pptx").read_bytes()
        control = (Path(expected_dir) / "control.pptx").read_bytes()
        changed = changed_between(control, edited)
        books = {n for n in changed if n.endswith(".xlsx")}
        problems = [] if changed else ["the reference edit changed no member"]
        if side == "C":
            problems += _strict(out, spliced(source, edited, changed), books)
            if changed_between(source, out) != changed:
                problems.append(
                    f"changed members {changed_between(source, out)}, expected {changed}"
                )
            try:
                untouched_exactly(source, out, changed)
            except AssertionError as error:
                problems.append(str(error))
        else:
            problems += _strict(out, edited, books)
        return problems + self.facts(side, paths, dest, result, changed)

    def facts(self, side, paths, dest, result, changed) -> list[str]:
        return []


class ReplaceText(EditWriter):
    def reference(self, pptx, paths):
        from tests.fast.edit_reference import replace_text

        path = paths[0]

        def run(dest):
            prs = pptx.Presentation(path)
            report = replace_text(prs, REPLACE_MAPPING)
            prs.save(os.path.join(dest, "out.pptx"))
            return report, None

        return run

    def fast(self, fast, paths):
        path = paths[0]

        def run(dest):
            r = fast.replace_text(
                path,
                os.path.join(dest, "out.pptx"),
                REPLACE_MAPPING,
                regex=False,
                match_case=True,
                scope="all",
            )
            report = {
                "replacements": r.replacements,
                "per_slide_counts": r.per_slide_counts,
                "addresses": r.addresses_touched,
            }
            return report, None

        return run

    def counts(self, report, dest):
        return {
            **super().counts(report, dest),
            "replacements": report["replacements"],
            "paragraphs": len(report["addresses"]),
        }

    def witness(self, evidence, paths, meta):
        from bench import fast_edit

        work = fast_edit.expected_work(Path(paths[0]), REPLACE_MAPPING)
        (key,) = (k.encode("utf-8") for k in REPLACE_MAPPING)
        single = 0
        with zipfile.ZipFile(paths[0]) as z:
            for name in work["members"]:
                single += sum(
                    text.count(key) for text in fast_edit.RUN_TEXT.findall(z.read(name))
                )
        found = {
            "slide members": sum("/slides/" in n for n in work["members"]),
            "notes members": sum("/notesSlides/" in n for n in work["members"]),
            "matches across runs": work["matches"] - single,
        }
        evidence["counts"].update(found)
        problems = _missing(evidence["counts"], "replacements", *found)
        for name, value in (
            ("replacements", work["matches"]),
            ("paragraphs", work["paragraphs"]),
        ):
            if evidence["counts"][name] != value:
                problems.append(
                    f"{name}: {evidence['counts'][name]}, the stored text has {value}"
                )
        return problems

    def facts(self, side, paths, dest, result, changed):
        from bench import fast_edit

        (replacement,) = REPLACE_MAPPING.values()
        out = Path(dest) / "out.pptx"
        added = fast_edit.occurrences(out, replacement) - fast_edit.occurrences(
            Path(paths[0]), replacement
        )
        if added != result[0]["replacements"]:
            return [f"{added} new {replacement!r}, report says {result[0]}"]
        return []


class CoreProps(EditWriter):
    PROPS: ClassVar = {
        "title": CORE_TITLE,
        "revision": CORE_REVISION,
        "modified": CORE_MODIFIED,
    }

    def reference(self, pptx, paths):
        path = paths[0]

        def run(dest):
            prs = pptx.Presentation(path)
            core = prs.core_properties
            for name, value in self.PROPS.items():
                setattr(core, name, value)
            prs.save(os.path.join(dest, "out.pptx"))
            return None, None

        return run

    def fast(self, fast, paths):
        path = paths[0]

        def run(dest):
            fast.set_core_properties(path, os.path.join(dest, "out.pptx"), **self.PROPS)
            return None, None

        return run

    def facts(self, side, paths, dest, result, changed):
        import pptx

        fp6 = reference_module("oracle_fp6")
        found = fp6.metadata_of(pptx.Presentation(str(Path(dest) / "out.pptx")))
        wanted = dict(self.PROPS, modified=CORE_MODIFIED.isoformat())
        problems = [
            f"{name}: {found[name]!r}, expected {value!r}"
            for name, value in wanted.items()
            if str(found[name]).replace("+00:00", "") != str(value)
        ]
        if changed != ["docProps/core.xml"]:
            problems.append(f"python-pptx changed {changed}, not the core part alone")
        return problems


def build_lazy_helpers(pptx) -> None:
    """rusty-pptx compiles its `_unpack` module at first use, so no later worker can import it
    by name; adding a slide to the default deck reaches it before the clock."""
    prs = pptx.Presentation()
    prs.slides.add_slide(prs.slide_layouts[6])


def fill_data() -> dict:
    from bench.fast_fill import record

    return record(FILL_RECORD)


class Fill(EditWriter):
    FIELDS = (
        "replacements",
        "row_templates_expanded",
        "rows_inserted",
        "charts_updated",
        "missing_keys",
    )

    def reference(self, pptx, paths):
        importlib.import_module("pptx.chart.data")
        from tests.fast.template_reference import fill_template

        build_lazy_helpers(pptx)
        path, data = paths[0], fill_data()

        def run(dest):
            prs = pptx.Presentation(path)
            report = fill_template(prs, data, missing="error")
            prs.save(os.path.join(dest, "out.pptx"))
            return {name: report[name] for name in self.FIELDS}, None

        return run

    def fast(self, fast, paths):
        path, data = paths[0], fill_data()

        def run(dest):
            r = fast.fill_template(
                path, os.path.join(dest, "out.pptx"), data, missing="error"
            )
            report = {name: getattr(r, name) for name in self.FIELDS}
            return report, {"changed_parts": r.changed_parts}

        return run

    def counts(self, report, dest):
        return {
            **super().counts(report, dest),
            **{n: report[n] for n in self.FIELDS if n != "missing_keys"},
        }

    def witness(self, evidence, paths, meta):
        from bench.fast_fill import PER_FILL

        return [
            f"{name}: {evidence['counts'][name]}, the recipe has {value}"
            for name, value in PER_FILL.items()
            if evidence["counts"][name] != value
        ]

    def facts(self, side, paths, dest, result, changed):
        """Text, notes, rows, chart caches, worksheet cells and series formulas of the output,
        against the record, read by python-pptx."""
        from bench import fast_fill

        with tempfile.TemporaryDirectory(dir=Path(dest).parent) as scratch:
            shutil.copy(
                Path(dest) / "out.pptx", Path(scratch) / f"out-{FILL_RECORD}.pptx"
            )
            found = fast_fill.verify(scratch, FILL_RECORD + 1, TEMPLATE_SLIDES)
        problems = [f"output {f['field']} differs" for f in found["failures"]]
        if side == "C" and sorted(result[1]["changed_parts"]) != [
            f"/{n}" for n in changed
        ]:
            problems.append(f"changed_parts {result[1]['changed_parts']} != {changed}")
        return problems


def _select_report(r) -> dict:
    return {
        "dst": os.path.basename(r.dst),
        "indices": r.indices,
        "slide_ids": r.slide_ids,
        "dropped_links": r.dropped_links,
        "omitted_metadata": r.omitted_metadata,
    }


class SlideWriter(Writer):
    """Select, split and merge: python-pptx has no slide copy, so A and B run the FP12 scripts,
    equal to FAST for these fixtures only. Every output is checked from the ZIP alone against
    the inputs' slides; FAST packages must also be whole."""

    def plan_outputs(self, paths) -> list[dict]:
        """Per output: file name, the slides (layout, shapes, notes, pictures), their ids and
        the (input, position) each slide came from."""
        raise NotImplementedError

    def witness(self, evidence, paths, meta):
        from bench import fast_slide_ops as ops

        lost = set().union(*(ops.uncarried(Path(p)) for p in paths))
        planned = self.plan_outputs(paths)
        held = [slide for one in planned for slide in one["slides"]]
        found = {
            "slides": len(held),
            "notes": sum(s["notes"] is not None for s in held),
            "pictures": sum(len(s["images"]) for s in held),
        }
        evidence["counts"].update(found)
        problems = _missing(evidence["counts"], "files", "slides", "notes", "pictures")
        if lost:
            problems.append(f"the reference script does not carry {sorted(lost)}")
        return problems

    def verify(self, side, paths, dest, expected_dir, result):
        from bench import fast_slide_ops as ops
        from tests.fast import slide_support as ss

        planned = self.plan_outputs(paths)
        written = _written(dest)
        if written != [one["file"] for one in planned]:
            return [f"outputs {written[:5]}... differ from the {len(planned)} planned"]
        problems = []
        sources = [ss.Pkg(source) for source in paths]
        for one in planned:
            path = Path(dest) / one["file"]
            try:
                package = ss.Pkg(path)
                slides = ops.slide_records(package)
                kinds = [package.ctype(part) or "" for part in package.parts()]
            except Exception as error:  # noqa: BLE001 - an unreadable output is a mismatch
                problems.append(f"{one['file']}: unreadable: {error!r}")
                continue
            if slides != one["slides"]:
                problems.append(f"{one['file']}: slide content differs")
            if sum(k.endswith(".slide+xml") for k in kinds) != len(slides) or sum(
                k.endswith(".notesSlide+xml") for k in kinds
            ) != sum(s["notes"] is not None for s in slides):
                problems.append(f"{one['file']}: orphan slide or notes parts")
            if one["ids"] is not None and package.slide_ids() != one["ids"]:
                problems.append(f"{one['file']}: slide ids differ")
            if len(package.masters()) != 1:
                problems.append(f"{one['file']}: {len(package.masters())} masters")
            problems += [
                f"{one['file']}: {p}"
                for p in fp14_graph.problems(package, sources, one["origins"])
            ]
            if side == "C":
                try:
                    ss.check_package(package)
                except AssertionError as error:
                    problems.append(f"{one['file']}: {error}")
            else:
                reference = Path(expected_dir) / "ref" / one["file"]
                problems += [
                    f"{one['file']}: {d}"
                    for d in _strict(path.read_bytes(), reference.read_bytes())
                ]
            if len(problems) > 20:
                break
        if side == "C":
            problems += self.report_problems(result[1], planned)
        return problems

    def report_problems(self, report, planned) -> list[str]:
        wanted = self.expected_report(planned)
        found = json.loads(json.dumps(report))
        wanted = json.loads(json.dumps(wanted))
        if found != wanted:
            return [f"FAST report differs: {str(found)[:300]} != {str(wanted)[:300]}"]
        return []


def _source(path) -> tuple[list[dict], list[int]]:
    from bench import fast_slide_ops as ops
    from tests.fast import slide_support as ss

    package = ss.Pkg(path)
    return ops.slide_records(package), package.slide_ids()


class Select(SlideWriter):
    indices = SELECT_INDICES

    def reference(self, pptx, paths):
        from bench.fast_slide_ops import keep_slides

        path = paths[0]

        def run(dest):
            prs = pptx.Presentation(path)
            ids = prs.slides._sldIdLst
            entries = list(ids)
            keep_slides(prs, set(self.indices))
            for at in self.indices:
                ids.append(entries[at])
            prs.save(os.path.join(dest, "out.pptx"))
            return None, None

        return run

    def fast(self, fast, paths):
        path = paths[0]

        def run(dest):
            report = fast.select_slides(
                path, os.path.join(dest, "out.pptx"), self.indices
            )
            return None, _select_report(report)

        return run

    def plan_outputs(self, paths):
        slides, ids = _source(paths[0])
        return [
            {
                "file": "out.pptx",
                "slides": [slides[i] for i in self.indices],
                "ids": [ids[i] for i in self.indices],
                "origins": [(0, i) for i in self.indices],
            }
        ]

    def expected_report(self, planned):
        return {
            "dst": "out.pptx",
            "indices": list(self.indices),
            "slide_ids": planned[0]["ids"],
            "dropped_links": [],
            "omitted_metadata": SELECT_OMITTED,
        }


class Split(SlideWriter):
    def reference(self, pptx, paths):
        from bench.fast_slide_ops import baseline_split

        path = paths[0]

        def run(dest):
            baseline_split(path, os.path.join(dest, "split"), pptx)
            return None, None

        return run

    def fast(self, fast, paths):
        path = paths[0]

        def run(dest):
            report = fast.split(path, os.path.join(dest, "split"))
            return None, [_select_report(one) for one in report.outputs]

        return run

    def plan_outputs(self, paths):
        slides, ids = _source(paths[0])
        return [
            {
                "file": f"split/slide-{at + 1:04d}.pptx",
                "slides": [slide],
                "ids": [ids[at]],
                "origins": [(0, at)],
            }
            for at, slide in enumerate(slides)
        ]

    def expected_report(self, planned):
        return [
            {
                "dst": one["file"].rpartition("/")[2],
                "indices": [at],
                "slide_ids": one["ids"],
                "dropped_links": [],
                "omitted_metadata": SELECT_OMITTED,
            }
            for at, one in enumerate(planned)
        ]


class Merge(SlideWriter):
    def reference(self, pptx, paths):
        from bench.fast_slide_ops import copy_merge

        build_lazy_helpers(pptx)

        def run(dest):
            copy_merge(paths, os.path.join(dest, "out.pptx"), pptx)
            return None, None

        return run

    def fast(self, fast, paths):
        def run(dest):
            r = fast.merge(paths, os.path.join(dest, "out.pptx"))
            return None, {
                "source_slide_counts": r.source_slide_counts,
                "slide_count": r.slide_count,
                "masters_reused": r.masters_reused,
                "layouts_reused": r.layouts_reused,
                "dropped_links": r.dropped_links,
                "omitted_metadata": r.omitted_metadata,
            }

        return run

    def plan_outputs(self, paths):
        held = [_source(path)[0] for path in paths]
        return [
            {
                "file": "out.pptx",
                "slides": [slide for one in held for slide in one],
                "ids": None,
                "origins": [
                    (source, at)
                    for source, one in enumerate(held)
                    for at in range(len(one))
                ],
                "counts": [len(one) for one in held],
            }
        ]

    def expected_report(self, planned):
        return {
            "source_slide_counts": planned[0]["counts"],
            "slide_count": len(planned[0]["slides"]),
            **MERGE_REUSED,
            "dropped_links": [],
            "omitted_metadata": MERGE_OMITTED,
        }


JOBS: dict[str, Job] = {
    job.id: job
    for job in (
        Parse("parse", ("deck300",), "FW1"),
        Json("json", ("deck300",), "FW2"),
        Text("text", ("deck300",)),
        Markdown("markdown", ("deck300",)),
        Inventory("inventory", ("media",), "FW5"),
        Metadata("metadata", ("media",)),
        Thumbnail("thumbnail", ("media",)),
        ExtractMedia("extract_media", ("media",)),
        ChartData("chart_data", ("charts",)),
        Search("search", ("batch100",), "FW3"),
        BatchParse("parse_many", ("batch10",)),
        BatchJson("to_json_many", ("batch10",)),
        BatchText("extract_text_many", ("batch10",)),
        ReplaceText("replace_text", ("deck300",), "FW4"),
        CoreProps("set_core_properties", ("media",)),
        Diff("diff", ("deck300", "edited")),
        Fill("fill_template", ("template20",)),
        Select("select_slides", ("deck300",)),
        Split("split", ("deck300",)),
        Merge("merge", ("merge3",)),
        ParseEffective("parse_effective", ("inherit",)),
    )
}

FAST_WORKLOADS = {job.fw: job for job in JOBS.values() if job.fw}
HEADLINE = tuple(job for job in JOBS if job != "parse_effective")
SCALE = tuple(
    (job, deck)
    for job in ("parse", "json")
    for deck in ("deck1000", "deck5000", "media")
)
SUPPLEMENTAL = (("parse_effective", "inherit"),)
CORPUS_JOBS = ("parse", "json")
# The only jobs whose compatible side the plan lets a job declare unavailable (FP14 plan,
# section 5). A failing preflight never declares one.
GAP_ELIGIBLE = ("thumbnail", "select_slides", "split", "merge")


def expect(job: Job, paths: list[str], meta: dict, expected_dir: Path) -> dict:
    """The expectation of one job and input, from python-pptx 1.0.2 (side A). A read leaves
    every package it opens as it was; a writer leaves its reference save in `expected_dir`."""
    import pptx

    tree = reference_module("oracle_tree")
    opened: list = []
    real = pptx.Presentation

    def recording(source=None):
        prs = real(source)
        opened.append((prs, tree.snapshot(prs)))
        return prs

    changed: list[str] = []

    def settle():
        for prs, before in opened:
            after = tree.snapshot(prs)
            changed.extend(tree.changes(before, after))
            renamed = tree.renames(before, after)
            if renamed and not job.allow_slide_renames:
                changed.extend(f"renamed {name}" for name in renamed)
        opened.clear()

    expected_dir.mkdir(parents=True, exist_ok=True)
    dest = expected_dir / "ref"
    dest.mkdir()
    snapshots = job.kind == "read" and job.id != "thumbnail"
    if snapshots:
        pptx.Presentation = recording
        tree.Presentation = recording
        reference_module("oracle_tree", "_json").Presentation = recording
        for stem in ("oracle_exports", "oracle_search"):
            reference_module(stem).Presentation = recording
        if job.id == "diff":
            importlib.import_module("bench.fast_diff_oracle").Presentation = recording
    try:
        if job.per_source and snapshots:
            one = job.one()
            result = []
            for path in paths:
                result.append(one(path))
                settle()
        elif job.id == "search" and snapshots:
            from bench.fast_batch import oracle_deck

            search = reference_module("oracle_search")
            result = []
            for source, path in enumerate(paths):
                result += oracle_deck(path, source, SEARCH_PATTERN, search)
                settle()
        else:
            result = job.bind("A", paths)(str(dest))
            settle()
        evidence = job.evidence(result, dest)
    finally:
        if snapshots:
            pptx.Presentation = tree.Presentation = real
            reference_module("oracle_tree", "_json").Presentation = real
            for stem in ("oracle_exports", "oracle_search"):
                reference_module(stem).Presentation = real
            if job.id == "diff":
                importlib.import_module("bench.fast_diff_oracle").Presentation = real
    if job.kind == "writer":
        job.save_control(paths, expected_dir)
    problems = job.witness(evidence, paths, meta)
    if changed:
        problems.append(f"the reference read changed the package: {changed[:5]}")
    evidence.pop("verified_key", None)
    return {**evidence, "problems": problems}


def mismatches(expected: dict, evidence: dict) -> list[str]:
    """The sections that differ from the expectation."""
    wanted, found = expected["sections"], evidence["sections"]
    return sorted(
        name
        for name in wanted.keys() | found.keys()
        if wanted.get(name) != found.get(name)
    )[:20]
