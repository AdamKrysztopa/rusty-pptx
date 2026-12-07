"""Zoo: one instance of every public class, reached from corpus decks through the public API.

An instance is described by a JSON *spec* replayed on either library, so the oracle and the
candidate build it with the same public calls:

    spec  = {"root": ROOT, "steps": [STEP, ...]}
    ROOT  = {"open": deck} | {"new": true} | {"get": dotted} | {"call": dotted, "args": [ARG]}
    STEP  = ["attr", name] | ["item", key] | ["nth", i] | ["value", i]
          | ["call", name, [ARG]] | ["set", name, ARG] | ["with", [STEP]]
    ARG   = JSON scalar | [ARG] | {"tuple": [ARG]} | {"bytes": latin-1 text} | {"get": dotted}
          | {"call": dotted, "args": [ARG]} | {"build": spec} | {"ref": [STEP]} (from this
            spec's root object) | {"fixture": name} (path) | {"stream": name} (BytesIO)

`dotted` is relative to the library root (`util.Pt`). `paths.json` holds the discovered spec
per class, with the ledger `rows` of every member the spec goes through, which a case built on it
waits for too; regenerate it with `uv run python -m tests.zoo.zoo` (discovery runs in the oracle
interpreter) and review the diff.
"""

from __future__ import annotations

import collections.abc as cabc
import enum
import importlib
import io
import itertools
import json
import pathlib
import sys
from collections import deque
from dataclasses import dataclass

from tests.oracle.outcome import HarnessFault

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
PATHS = HERE / "paths.json"
PUBLIC = REPO / "contracts" / "public.json"
CORPUS = REPO / "tests" / "corpus" / "upstream"
PROPERTY_KINDS = ("property-ro", "property-rw", "lazyproperty")
SWEEP_KINDS = PROPERTY_KINDS + ("instance-attribute",)
CALLABLE_KINDS = ("method", "classmethod", "staticmethod", "function")
INSTANCES_PER_CLASS = 12
ITEMS_PER_COLLECTION = 40
CANDIDATES_PER_CLASS = 3

INCH = {"call": "util.Inches", "args": [1]}
CATEGORY_DATA = {
    "root": {"call": "chart.data.CategoryChartData", "args": []},
    "steps": [
        ["set", "categories", ["a", "b"]],
        ["with", [["call", "add_series", ["s", {"tuple": [1, 2]}]]]],
    ],
}
XY_DATA = {
    "root": {"call": "chart.data.XyChartData", "args": []},
    "steps": [
        ["with", [["call", "add_series", ["s"]], ["call", "add_data_point", [1, 2]]]]
    ],
}
BUBBLE_DATA = {
    "root": {"call": "chart.data.BubbleChartData", "args": []},
    "steps": [
        ["with", [["call", "add_series", ["s"]], ["call", "add_data_point", [1, 2, 3]]]]
    ],
}
SLIDE_SHAPES = [
    ["attr", "slides"],
    ["call", "add_slide", [{"ref": [["attr", "slide_layouts"], ["item", 6]]}]],
    ["attr", "shapes"],
]


def _shape(*steps):
    return {"root": {"new": True}, "steps": SLIDE_SHAPES + list(steps)}


def _rectangle(fill_setup=None):
    add = [
        "call",
        "add_shape",
        [{"get": "enum.shapes.MSO_SHAPE.RECTANGLE"}, 0, 0, INCH, INCH],
    ]
    steps = [add]
    if fill_setup:
        steps.append(["with", [["attr", "fill"], ["call", fill_setup, []]]])
    return _shape(*steps)


def built_roots() -> list[dict]:
    """Objects only public calls produce (mirrors scripts/contracts_gen/public.py built_objects)."""
    roots = [CATEGORY_DATA, XY_DATA, BUBBLE_DATA]
    roots += [
        _rectangle(setup) for setup in ("gradient", "patterned", "solid", "background")
    ]
    hyperlink = [
        "with",
        [
            ["attr", "text_frame"],
            ["attr", "paragraphs"],
            ["item", 0],
            ["call", "add_run", []],
            ["attr", "hyperlink"],
            ["set", "address", "https://example.com"],
        ],
    ]
    roots += [
        {"root": {"new": True}, "steps": []},
        _shape(["call", "add_textbox", [0, 0, INCH, INCH]], hyperlink),
        _shape(
            [
                "call",
                "add_connector",
                [{"get": "enum.shapes.MSO_CONNECTOR.STRAIGHT"}, 0, 0, INCH, INCH],
            ]
        ),
        _shape(
            [
                "call",
                "add_shape",
                [{"get": "enum.shapes.MSO_SHAPE.ROUNDED_RECTANGLE"}, 0, 0, INCH, INCH],
            ]
        ),
        _shape(["call", "add_group_shape", []]),
        _shape(
            ["call", "build_freeform", [0, 0]],
            ["with", [["call", "add_line_segments", [[{"tuple": [1, 1]}], True]]]],
            ["with", [["call", "move_to", [2, 2]]]],
        ),
        _shape(["call", "add_table", [2, 2, 0, 0, INCH, INCH]]),
        _shape(
            [
                "call",
                "add_chart",
                [
                    {"get": "enum.chart.XL_CHART_TYPE.LINE_MARKERS"},
                    0,
                    0,
                    INCH,
                    INCH,
                    {"build": CATEGORY_DATA},
                ],
            ]
        ),
        _shape(
            [
                "call",
                "add_chart",
                [
                    {"get": "enum.chart.XL_CHART_TYPE.BUBBLE"},
                    0,
                    0,
                    INCH,
                    INCH,
                    {"build": BUBBLE_DATA},
                ],
            ]
        ),
        {"root": {"new": True}, "steps": [*SLIDE_SHAPES[:2], ["attr", "notes_slide"]]},
    ]
    return roots


def chart_writer_roots(chart_types: list[str]) -> list[dict]:
    roots = []
    for name in chart_types:
        data = (
            BUBBLE_DATA
            if "BUBBLE" in name
            else XY_DATA
            if name.startswith("XY")
            else CATEGORY_DATA
        )
        for factory in (
            "chart.xmlwriter.ChartXmlWriter",
            "chart.xmlwriter.SeriesXmlRewriterFactory",
        ):
            roots.append(
                {
                    "root": {
                        "call": factory,
                        "args": [
                            {"get": f"enum.chart.XL_CHART_TYPE.{name}"},
                            {"build": data},
                        ],
                    },
                    "steps": [],
                }
            )
    return roots


from tests.oracle import images as _images

PNG = _images.png().decode("latin-1")
PACKAGE = {"root": {"new": True}, "steps": [["attr", "part"], ["attr", "package"]]}
VIDEO = {
    "call": "media.Video.from_blob",
    "args": [{"bytes": "\x00\x00\x00 ftypmp42"}, "video/mp4"],
}

# Value types and other classes constructed directly by a public call.
CONSTRUCTED = {
    "pptx.util.Emu": {"call": "util.Emu", "args": [12700]},
    "pptx.util.Pt": {"call": "util.Pt", "args": [1]},
    "pptx.util.Inches": {"call": "util.Inches", "args": [1]},
    "pptx.util.Cm": {"call": "util.Cm", "args": [1]},
    "pptx.util.Mm": {"call": "util.Mm", "args": [1]},
    "pptx.util.Centipoints": {"call": "util.Centipoints", "args": [100]},
    "pptx.util.Length": {"call": "util.Length", "args": [12700]},
    "pptx.util.lazyproperty": {"get": "package.Package.core_properties"},
    "pptx.dml.color.RGBColor": {"call": "dml.color.RGBColor", "args": [1, 2, 3]},
    "pptx.opc.packuri.PackURI": {
        "call": "opc.packuri.PackURI",
        "args": ["/ppt/slides/slide1.xml"],
    },
    "pptx.opc.shared.CaseInsensitiveDict": {
        "call": "opc.shared.CaseInsensitiveDict",
        "args": [],
    },
    "pptx.exc.PythonPptxError": {"call": "exc.PythonPptxError", "args": ["x"]},
    "pptx.exc.PackageNotFoundError": {
        "call": "exc.PackageNotFoundError",
        "args": ["x"],
    },
    "pptx.exc.InvalidXmlError": {"call": "exc.InvalidXmlError", "args": ["x"]},
    "pptx.shapes.autoshape.AutoShapeType": {
        "call": "shapes.autoshape.AutoShapeType",
        "args": [1],
    },
    "pptx.shapes.autoshape.Adjustment": {
        "call": "shapes.autoshape.Adjustment",
        "args": ["adj", 16667],
    },
    "pptx.opc.serialized.PackageReader": {
        "call": "opc.serialized.PackageReader",
        "args": [{"fixture": "minimal.pptx"}],
    },
    "pptx.media.Video": VIDEO,
    "pptx.chart.data.ChartData": {"call": "chart.data.ChartData", "args": []},
    "pptx.chart.xlsx.CategoryWorkbookWriter": {
        "call": "chart.xlsx.CategoryWorkbookWriter",
        "args": [{"build": CATEGORY_DATA}],
    },
    "pptx.chart.xlsx.XyWorkbookWriter": {
        "call": "chart.xlsx.XyWorkbookWriter",
        "args": [{"build": XY_DATA}],
    },
    "pptx.chart.xlsx.BubbleWorkbookWriter": {
        "call": "chart.xlsx.BubbleWorkbookWriter",
        "args": [{"build": BUBBLE_DATA}],
    },
    "pptx.parts.embeddedpackage.EmbeddedDocxPart": {
        "call": "parts.embeddedpackage.EmbeddedDocxPart.new",
        "args": [{"bytes": "PK"}, {"build": PACKAGE}],
    },
    "pptx.parts.embeddedpackage.EmbeddedPptxPart": {
        "call": "parts.embeddedpackage.EmbeddedPptxPart.new",
        "args": [{"bytes": "PK"}, {"build": PACKAGE}],
    },
    "pptx.parts.media.MediaPart": {
        "call": "parts.media.MediaPart.new",
        "args": [{"build": PACKAGE}, {"build": {"root": VIDEO, "steps": []}}],
    },
}

# Instances of the package classes built without a presentation, which these classes do not
# need: pinned over whatever discovery finds.
PINNED = {
    "pptx.text.text.Font": {
        "call": "text.text.Font",
        "args": [
            {
                "build": _shape(
                    ["call", "add_textbox", [0, 0, INCH, INCH]],
                    ["attr", "text_frame"],
                    ["attr", "paragraphs"],
                    ["item", 0],
                    ["attr", "font"],
                    ["attr", "_rPr"],
                )
            }
        ],
    },
    "pptx.parts.image.Image": {
        "call": "parts.image.Image.from_blob",
        "args": [{"bytes": PNG}, "x.png"],
    },
    "pptx.parts.image.ImagePart": {
        "call": "parts.image.ImagePart",
        "args": [
            {"call": "opc.packuri.PackURI", "args": ["/ppt/media/image1.png"]},
            "image/png",
            None,
            {"bytes": PNG},
            "x.png",
        ],
    },
    "pptx.package.Package": {
        "call": "package.Package.open",
        "args": [{"fixture": "minimal.pptx"}],
    },
    "pptx.opc.package.Part": {
        "call": "opc.package.Part",
        "args": [
            {"call": "opc.packuri.PackURI", "args": ["/ppt/media/x.bin"]},
            "application/octet-stream",
            None,
            {"bytes": "payload"},
        ],
    },
    "pptx.shared.ElementProxy": {
        "call": "shared.ElementProxy",
        "args": [{"call": "oxml.parse_xml", "args": ["<a/>"]}],
    },
    "pptx.opc.package.XmlPart": {
        "call": "opc.package.XmlPart",
        "args": [
            {"call": "opc.packuri.PackURI", "args": ["/ppt/x.xml"]},
            "application/xml",
            None,
            {"call": "oxml.parse_xml", "args": ["<a/>"]},
        ],
    },
    "pptx.parts.slide.BaseSlidePart": {
        "call": "parts.slide.BaseSlidePart",
        "args": [
            {"call": "opc.packuri.PackURI", "args": ["/ppt/slides/slide1.xml"]},
            "application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
            None,
            {"call": "oxml.parse_xml", "args": ["<a/>"]},
        ],
    },
    "pptx.opc.package._Relationship": {
        "call": "opc.package._Relationship",
        "args": [
            "/ppt",
            "rId1",
            "http://example.com/rt",
            "External",
            "http://example.com",
        ],
    },
    "pptx.opc.package._Relationships": {
        "call": "opc.package._Relationships",
        "args": ["/ppt"],
    },
}

# Classes with no zoo instance, and why. Abstract bases and mixins are not listed: they are
# covered by every zoo subclass that has them in its ledger MRO.
NO_INSTANCE = {
    "pptx.enum.base.DocsPageFormatter": "documentation helper run only while building enum docstrings",
    "pptx.opc.constants.CONTENT_TYPE": "namespace of class attributes, never instantiated",
    "pptx.opc.constants.NAMESPACE": "namespace of class attributes, never instantiated",
    "pptx.opc.constants.RELATIONSHIP_TARGET_MODE": "namespace of class attributes, never instantiated",
    "pptx.opc.constants.RELATIONSHIP_TYPE": "namespace of class attributes, never instantiated",
    "pptx.opc.package.PartFactory": "__new__ returns a Part subclass; no PartFactory instance exists",
    "pptx.opc.serialized.PackageWriter": "constructed and consumed inside PackageWriter.write",
    "pptx.opc.serialized._PhysPkgReader": "abstract; factory() returns private readers outside the ledger",
    "pptx.chart.plot.PlotTypeInspector": "classmethods only",
    "pptx.text.fonts.FontFiles": "classmethods only",
    "pptx.text.layout.TextFitter": "constructed only inside TextFitter.best_fit_font_size",
    "pptx.types.ProvidesExtents": "typing.Protocol",
    "pptx.types.ProvidesPart": "typing.Protocol",
    "pptx.spec.ShapeSpec": "TypedDict: instances are plain dicts",
}


class Ledger(dict):
    """The zoo's read-only ledger snapshot and its index of directly owned rows."""

    def __init__(self, rows):
        super().__init__((row["id"], row) for row in rows)
        self.by_owner: dict[str, list[dict]] = {}
        for row_id, row in self.items():
            owner, _, _ = row_id.rpartition(".")
            self.by_owner.setdefault(owner, []).append(row)


def load_ledger() -> Ledger:
    return Ledger(json.loads(PUBLIC.read_text("utf-8"))["rows"])


def class_rows(ledger: dict) -> dict[str, dict]:
    return {k: r for k, r in ledger.items() if r["kind"] == "class"}


def members_of(ledger: Ledger, class_id: str, kinds) -> list[dict]:
    """Ledger rows of `kinds` defined on `class_id` or a ledger base, nearest definition first."""
    seen: dict[str, dict] = {}
    for base in ledger[class_id]["mro"]:
        prefix = base + "."
        for row in ledger.by_owner.get(base, ()):
            name = row["id"][len(prefix) :]
            if row["kind"] in kinds and name not in seen:
                seen[name] = row
    return [seen[k] for k in sorted(seen)]


def load_paths() -> dict[str, dict]:
    return json.loads(PATHS.read_text("utf-8"))["instances"]


def dotted(m, path: str):
    parts = path.split(".")
    for cut in range(len(parts), 0, -1):
        try:
            obj = importlib.import_module(".".join([m.name, *parts[:cut]]))
        except ImportError:
            continue
        for attr in parts[cut:]:
            obj = getattr(obj, attr)
        return obj
    obj = m.root
    for attr in parts:
        obj = getattr(obj, attr)
    return obj


def arg(m, spec, root_obj):
    if isinstance(spec, list):
        return [arg(m, s, root_obj) for s in spec]
    if not isinstance(spec, dict):
        return spec
    if "tuple" in spec:
        return tuple(arg(m, s, root_obj) for s in spec["tuple"])
    if "bytes" in spec:
        return spec["bytes"].encode("latin-1")
    if "build" in spec:
        return build(m, spec["build"])
    if "ref" in spec:
        return walk_steps(m, root_obj, spec["ref"], root_obj)
    if "fixture" in spec:
        return m.fixture(spec["fixture"])
    if "stream" in spec:
        return io.BytesIO(m.fixture_bytes(spec["stream"]))
    return make_root(m, spec)


def make_root(m, spec: dict):
    if "open" in spec:
        return m.root.Presentation(m.fixture(spec["open"]))
    if "new" in spec:
        return m.root.Presentation()
    if "get" in spec:
        return dotted(m, spec["get"])
    if "call" in spec:
        return dotted(m, spec["call"])(*arg(m, spec.get("args", []), None))
    raise ValueError(f"bad root spec {spec!r}")


def step(m, obj, s, root_obj):
    op = s[0]
    if op == "attr":
        return getattr(obj, s[1])
    if op == "item":
        return obj[s[1]]
    if op == "nth":
        return next(itertools.islice(iter(obj), s[1], None))
    if op == "value":
        return next(itertools.islice(iter(obj.values()), s[1], None))
    if op == "call":
        return getattr(obj, s[1])(*arg(m, s[2], root_obj))
    if op == "set":
        setattr(obj, s[1], arg(m, s[2], root_obj))
        return obj
    if op == "with":
        walk_steps(m, obj, s[1], root_obj)
        return obj
    raise ValueError(f"bad step {s!r}")


def walk_steps(m, obj, steps, root_obj):
    for s in steps:
        obj = step(m, obj, s, root_obj)
    return obj


def build(m, spec: dict):
    root_obj = make_root(m, spec["root"])
    return walk_steps(m, root_obj, spec["steps"], root_obj)


def instances(m):
    """Yield `(class row id, fresh instance)` for every class in paths.json."""
    for class_id, spec in load_paths().items():
        yield class_id, build(m, spec)


# ---------------------------------------------------------------- discovery (oracle only)


def _class_id(obj) -> str:
    cls = type(obj)
    return f"{type.__getattribute__(cls, '__module__')}.{type.__getattribute__(cls, '__qualname__')}"


def _is_value(obj) -> bool:
    return isinstance(
        obj, (enum.Enum, str, int, float, bytes, tuple)
    ) and not isinstance(obj, list)


def _walk(m, spec, ledger, classes, found):
    root_obj = build(m, spec)
    counts: dict[str, int] = {}
    queue = deque([(root_obj, [])])
    seen = {id(root_obj)}
    keep = [root_obj]

    def enqueue(value, steps):
        if type(value) in (list, tuple):
            for i, item in enumerate(itertools.islice(value, ITEMS_PER_COLLECTION)):
                enqueue(item, [*steps, ["item", i]])
        elif _class_id(value) in classes and id(value) not in seen:
            seen.add(id(value))
            keep.append(value)
            queue.append((value, steps))

    while queue:
        obj, steps = queue.popleft()
        cid = _class_id(obj)
        found.setdefault(cid, [])
        path = [*spec["steps"], *steps]
        if len(found[cid]) < CANDIDATES_PER_CLASS or (
            not _through_notes_master(path)
            and all(_through_notes_master(c["steps"]) for c in found[cid])
        ):
            found[cid].append({"root": spec["root"], "steps": path})
        if counts.get(cid, 0) >= INSTANCES_PER_CLASS or _is_value(obj):
            continue
        counts[cid] = counts.get(cid, 0) + 1
        for row in members_of(ledger, cid, PROPERTY_KINDS):
            name = row["id"].rpartition(".")[2]
            if name.startswith("_"):
                continue
            try:
                value = getattr(obj, name)
            except Exception:  # noqa: BLE001, S112
                continue
            enqueue(value, [*steps, ["attr", name]])
        try:
            if isinstance(obj, cabc.Mapping):
                items = [
                    (["value", i], v)
                    for i, v in enumerate(
                        itertools.islice(obj.values(), ITEMS_PER_COLLECTION)
                    )
                ]
            elif hasattr(type(obj), "__iter__") or hasattr(type(obj), "__getitem__"):
                items = [
                    (["nth", i], v)
                    for i, v in enumerate(
                        itertools.islice(iter(obj), ITEMS_PER_COLLECTION)
                    )
                ]
            else:
                items = []
        except Exception:  # noqa: BLE001
            items = []
        for s, value in items:
            enqueue(value, [*steps, s])


def _verified(m, spec, class_id) -> bool:
    try:
        return _class_id(build(m, spec)) == class_id
    except Exception:  # noqa: BLE001
        return False


# A path through the notes objects (not ported until the notes task) is taken only when no other
# path reaches the class.
def _through_notes_master(steps) -> bool:
    return ["attr", "notes_master"] in steps or ["attr", "notes_slide"] in steps


def discover(m) -> dict:
    ledger = load_ledger()
    classes = class_rows(ledger)
    roots = [
        {"root": {"open": d.name}, "steps": []}
        for d in sorted(CORPUS.glob("*.ppt[xm]"))
    ]
    roots += built_roots()
    chart_types = [
        r.rpartition(".")[2]
        for r in ledger
        if r.startswith("pptx.enum.chart.XL_CHART_TYPE.")
        and ledger[r]["kind"] == "enum-member"
        and "alias_of" not in ledger[r]
    ]
    roots += [{"root": spec, "steps": []} for spec in CONSTRUCTED.values()]
    for class_id in classes:
        members = [
            k
            for k in ledger
            if k.startswith(class_id + ".") and ledger[k]["kind"] == "enum-member"
        ]
        if members:
            roots.append({"root": {"get": members[0][len("pptx.") :]}, "steps": []})
    found: dict[str, list] = {}
    writer_roots = chart_writer_roots(chart_types)
    for spec in roots + writer_roots:
        try:
            _walk(m, spec, ledger, classes, found)
        except NotImplementedError:
            if spec not in writer_roots:
                raise
    chosen = {}
    for class_id, spec in PINNED.items():
        found.setdefault(class_id, []).insert(0, {"root": spec, "steps": []})
    for class_id in sorted(found):
        ordered = sorted(
            found[class_id],
            key=lambda s: (_through_notes_master(s["steps"]), len(s["steps"])),
        )
        if class_id in PINNED:
            ordered = ordered[:0] + [{"root": PINNED[class_id], "steps": []}]
        for spec in ordered:
            if _verified(m, spec, class_id):
                chosen[class_id] = spec
                break
    return chosen


def path_rows(m, spec, ledger) -> list[str]:
    """The ledger row of every member `spec` reads, calls or sets on the way to its instance,
    each resolved from the class of the object it is used on."""
    found: set[str] = set()

    def note(obj, name):
        class_id = _class_id(obj)
        if class_id in ledger:
            for row in members_of(ledger, class_id, SWEEP_KINDS + CALLABLE_KINDS):
                if row["id"].rpartition(".")[2] == name:
                    found.add(row["id"])

    def of_args(value, root_obj):
        if isinstance(value, list):
            for item in value:
                of_args(item, root_obj)
        elif isinstance(value, dict):
            if "ref" in value:
                walk(root_obj, value["ref"], root_obj)
            elif "build" in value:
                found.update(path_rows(m, value["build"], ledger))
            else:
                of_args(value.get("tuple", value.get("args", [])), root_obj)

    def walk(obj, steps, root_obj):
        for s in steps:
            op = s[0]
            if op in ("attr", "call", "set"):
                note(obj, s[1])
            if op in ("call", "set"):
                of_args(s[2], root_obj)
            if op == "with":
                walk(obj, s[1], root_obj)
            else:
                obj = step(m, obj, s, root_obj)

    of_args(spec["root"].get("args", []), None)
    root_obj = make_root(m, spec["root"])
    walk(root_obj, spec["steps"], root_obj)
    return sorted(found)


def job_discover(m, out):
    ledger = load_ledger()
    chosen = {
        class_id: {**spec, "rows": path_rows(m, spec, ledger)}
        for class_id, spec in discover(m).items()
    }
    text = json.dumps({"instances": chosen}, indent=1, sort_keys=True) + "\n"
    pathlib.Path(out, "paths.json").write_text(text, "utf-8")
    return sorted(chosen)


def regenerate() -> None:
    from tests.oracle.harness import default_python, job, oracle_side, run_jobs

    [outcome] = run_jobs(
        oracle_side(default_python("oracle")), [job("tests.zoo.zoo:job_discover")], 600
    )
    if outcome.status != "ok" or "out/paths.json" not in outcome.artifacts:
        raise SystemExit(
            f"discovery failed: {outcome.status} {outcome.info} {outcome.results}"
        )
    PATHS.write_bytes(outcome.artifacts["out/paths.json"])
    print(f"wrote {PATHS}")


if __name__ == "__main__":
    sys.exit(regenerate())


# ---------------------------------------------------------------- sweep and setter matrix


@dataclass(frozen=True)
class Case:
    kind: str
    id: str
    rows: tuple
    jobs: tuple
    isolated: bool = False

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"


WRONG_ENUMS = (
    ("PP_ACTION", "enum.action.PP_ACTION_TYPE.END_SHOW"),
    ("XL_TICK_MARK", "enum.chart.XL_TICK_MARK.CROSS"),
)


# (case id, matrix label) pairs the oracle does not finish, and why. A stale entry fails
# tests/zoo/test_setter_matrix.py::test_unbounded_entries_exist.
_EAGER_TABLE = "python-pptx builds rows x cols cells eagerly; with this count the oracle never finishes"
UNBOUNDED = {
    (case, label): _EAGER_TABLE
    for case in (
        "pptx.shapes.placeholder.TablePlaceholder.insert_table(required)",
        "pptx.shapes.shapetree.SlideShapes.add_table(required)",
    )
    for label in ("2**63", "10**30", "Length")
}


def matrix(annotation: str | None) -> list[tuple[str, object]]:
    """The setter-matrix values; the wrong enum is one the annotation does not name."""
    text = annotation or ""
    wrong = next(path for name, path in WRONG_ENUMS if name not in text)
    return [
        ("None", None),
        ("True", True),
        ("0", 0),
        ("-1", -1),
        ("2**63", 2**63),
        ("10**30", 10**30),
        ("1.5", 1.5),
        ("'x'", "x"),
        ("b'x'", {"bytes": "x"}),
        ("[]", []),
        ("wrong-enum", {"get": wrong}),
        ("Length", {"call": "util.Pt", "args": [1]}),
    ]


def _rel(row_id: str) -> str:
    return row_id[len("pptx.") :]


def target_class(ledger: dict, paths: dict, class_id: str) -> str | None:
    if class_id in paths:
        return class_id
    subs = sorted(z for z in paths if class_id in ledger[z]["mro"])
    return subs[0] if subs else None


def case_rows(spec: dict, *rows: str) -> tuple:
    """`rows` and the rows of the path to the instance, none twice."""
    return tuple(dict.fromkeys((*rows, *spec["rows"])))


def sweep_cases() -> list[Case]:
    ledger, paths = load_ledger(), load_paths()
    cases = []
    for class_id in sorted(paths):
        for row in members_of(ledger, class_id, SWEEP_KINDS):
            name = row["id"].rpartition(".")[2]
            job = {
                "ref": "tests.zoo.zoo:job_read",
                "kwargs": {
                    "cls": class_id,
                    "spec": paths[class_id],
                    "name": name,
                    "clock": row["id"] in CLOCK_ROWS,
                    "workbook": generated_workbook(
                        row["id"], class_id, paths[class_id]
                    ),
                },
            }
            cases.append(
                Case(
                    "sweep",
                    f"{row['id']}@{class_id}",
                    case_rows(paths[class_id], row["id"], class_id),
                    (("read", job),),
                )
            )
    return cases


def setter_cases() -> list[Case]:
    ledger, paths = load_ledger(), load_paths()
    cases = []
    for row_id, row in sorted(ledger.items()):
        if row["kind"] != "property-rw":
            continue
        owner, _, name = row_id.rpartition(".")
        target = target_class(ledger, paths, owner)
        if target is None:
            continue
        params = row["setter"]["params"]
        annotation = params[1].get("annotation") if len(params) > 1 else None
        jobs = tuple(
            (
                label,
                {
                    "ref": "tests.zoo.zoo:job_set",
                    "kwargs": {
                        "cls": target,
                        "spec": paths[target],
                        "name": name,
                        "value": value,
                    },
                },
            )
            for label, value in matrix(annotation)
        )
        rows = (row_id, owner) if target == owner else (row_id, owner, target)
        rows = case_rows(paths[target], *rows)
        cases.append(Case("setter", f"{row_id}@{target}", rows, jobs))
    return cases


def untargeted_rows() -> dict[str, str]:
    """Setter and bound-method rows with no zoo instance to exercise: row id -> owner class."""
    ledger, paths = load_ledger(), load_paths()
    out = {}
    for row_id, row in sorted(ledger.items()):
        owner, _, name = row_id.rpartition(".")
        bound = (
            row["kind"] == "method"
            and name not in ("__init__", "__new__")
            and _call_params(row)
        )
        if (row["kind"] == "property-rw" or bound) and target_class(
            ledger, paths, owner
        ) is None:
            out[row_id] = owner
    return out


def _call_params(row: dict) -> list[dict]:
    params = list(row["signature"]["params"])
    name = row["id"].rpartition(".")[2]
    if (
        params
        and params[0]["name"] in ("self", "cls")
        and (row["kind"] != "function" or name == "__new__")
    ):
        params = params[1:]
    return [p for p in params if p["kind"] not in ("VAR_POSITIONAL", "VAR_KEYWORD")]


def parameter_cases() -> list[Case]:
    ledger, paths = load_ledger(), load_paths()
    cases = []
    for row_id, row in sorted(ledger.items()):
        if row["kind"] not in CALLABLE_KINDS or not row.get("signature"):
            continue
        params = _call_params(row)
        if not params:
            continue
        owner, _, name = row_id.rpartition(".")
        bound = row["kind"] == "method" and name not in ("__init__", "__new__")
        target = target_class(ledger, paths, owner) if bound else None
        if bound and target is None:
            continue
        required = [p["name"] for p in params if "default" not in p]
        groups = [("required", required)] if required else []
        groups += [
            (p["name"], [*required, p["name"]]) for p in params if "default" in p
        ]
        for label, names in groups:
            annotation = " ".join(
                p.get("annotation") or "" for p in params if p["name"] in names
            )
            positional = [
                p["name"]
                for p in params
                if p["kind"] == "POSITIONAL_ONLY" or name.startswith("__")
            ]
            jobs = tuple(
                (
                    vlabel,
                    {
                        "ref": "tests.zoo.zoo:job_call",
                        "kwargs": {
                            "owner": _rel(owner),
                            "kind": row["kind"],
                            "name": name,
                            "spec": paths[target] if target else None,
                            "positional": [n for n in names if n in positional],
                            "keyword": [n for n in names if n not in positional],
                            "value": value,
                        },
                    },
                )
                for vlabel, value in matrix(annotation)
                if (f"{row_id}({label})", vlabel) not in UNBOUNDED
            )
            # An unbound call needs no zoo instance, so only its own row decides pending.
            rows = case_rows(paths[target], row_id, owner) if bound else (row_id,)
            cases.append(Case("parameter", f"{row_id}({label})", rows, jobs))
    return cases


CLOCK_ROWS = frozenset(
    f"pptx.parts.coreprops.CorePropertiesPart.{n}"
    for n in ("created", "modified", "last_printed")
)


def instance(m, spec):
    """The zoo instance; on the oracle a failing spec is a harness defect, not an outcome."""
    if m.name != "pptx":
        return m.attempt("build", build, m, spec)
    try:
        obj = build(m, spec)
    except Exception as exc:
        raise HarnessFault(f"zoo spec fails on the oracle: {spec}") from exc
    return m.record("build", obj)


WORKBOOK_WRITERS = frozenset({"add_chart", "replace_data"})
WORKBOOK_ROWS = frozenset(
    {
        "pptx.chart.data._BaseChartData.xlsx_blob",
        "pptx.chart.xlsx._BaseWorkbookWriter.xlsx_blob",
    }
)


def generated_workbook(row_id: str, class_id: str, spec: dict) -> bool:
    """Reads returning a workbook the library generated (not one read from a deck)."""
    if row_id in WORKBOOK_ROWS:
        return True
    return (
        row_id == "pptx.opc.package.Part.blob"
        and class_id == "pptx.parts.embeddedpackage.EmbeddedXlsxPart"
        and bool(_called(spec["steps"]) & WORKBOOK_WRITERS)
    )


def _called(steps) -> set[str]:
    names = set()
    for s in steps:
        if s[0] == "call":
            names.add(s[1])
        elif s[0] == "with":
            names |= _called(s[1])
    return names


def read_attr(obj, name):
    """Read an attribute, recording an XML element's concrete class and tag."""
    value = getattr(obj, name)
    if hasattr(value, "getparent") and hasattr(value, "tag"):
        return ("element", type(value), value.tag)
    return value


def job_read(m, out, cls, spec, name, clock=False, workbook=False):
    obj = instance(m, spec)
    if obj is None:
        return
    attempt = (
        m.attempt_clock if clock else m.attempt_workbook if workbook else m.attempt
    )
    attempt(f"get {name}", read_attr, obj, name)
    attempt(f"get {name} again", read_attr, obj, name)


def job_set(m, out, cls, spec, name, value):
    obj = instance(m, spec)
    if obj is None:
        return
    m.attempt(f"set {name}", setattr, obj, name, arg(m, value, obj))
    m.attempt(f"get {name}", getattr, obj, name)


def job_call(m, out, owner, kind, name, spec, positional, keyword, value):
    if spec is not None:
        obj = instance(m, spec)
        if obj is None:
            return
        fn = getattr(obj, name)
    elif kind == "function":
        fn = dotted(m, f"{owner}.{name}")
    elif name in ("__init__", "__new__"):
        fn = dotted(m, owner)
    else:
        fn = getattr(dotted(m, owner), name)
    args = [arg(m, value, None) for _ in positional]
    kwargs = {n: arg(m, value, None) for n in keyword}
    m.attempt("call", fn, *args, **kwargs)
