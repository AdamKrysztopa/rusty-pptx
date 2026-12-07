"""What the binding kit builds once, observed from Python and compared with python-pptx: the
signature and descriptor kind of every closed ledger member (unbound and bound), `inspect.signature`
of classes and of their subclasses, the generator rules of `_ImageParts.__iter__`, and the
collection of reference cycles that run through native objects."""

import gc
import inspect
import json
import pathlib
import weakref

from tests.oracle import images
from tests.oracle.harness import scenario

REPO = pathlib.Path(__file__).resolve().parents[3]
CALLABLE = {"method", "classmethod", "staticmethod"}
PROPERTY = {"property-ro", "property-rw"}
DECK = "minimal.pptx"


def closed_rows():
    rows = json.loads((REPO / "contracts" / "public.json").read_text("utf-8"))["rows"]
    return [
        r
        for r in rows
        if r.get("evidence")
        and (r["kind"] in CALLABLE | PROPERTY)
        and r["id"].count(".") >= 3
    ]


def resolve(m, dotted):
    parts = dotted.split(".")
    for stop in range(len(parts) - 1, 1, -1):
        try:
            owner = m.imp(".".join(parts[1:stop]) if stop > 1 else "")
        except ImportError:
            continue
        for name in parts[stop:-1]:
            owner = getattr(owner, name)
        return owner, parts[-1]
    raise LookupError(dotted)


def shape(sig):
    return [
        [p.name, p.kind.name, None if p.default is p.empty else repr(p.default)]
        for p in sig.parameters.values()
    ]


def call_shape(owner, name):
    static = inspect.getattr_static(owner, name)
    return shape(inspect.signature(getattr(owner, name))), type(static).__name__


@scenario
def scn_kit_closed_members_have_the_ledger_surface(m, out):
    seen = {}
    for row in closed_rows():
        try:
            owner, name = resolve(m, row["id"])
        except (LookupError, AttributeError):
            continue
        static = inspect.getattr_static(owner, name)
        if row["kind"] in PROPERTY:
            seen[row["id"]] = [
                "property" if isinstance(static, property) else type(static).__name__,
                static.fset is not None if isinstance(static, property) else None,
            ]
        else:
            sig = shape(inspect.signature(getattr(owner, name)))
            seen[row["id"]] = [row["kind"], sig[1:] if row["kind"] == "method" else sig]
    m.record("members", sorted(seen.items()))


def instances(m):
    prs = m.root.Presentation(m.fixture(DECK))
    part = prs.part
    package = part.package
    rels = part.rels
    image = m.imp("parts.image").Image.from_blob(images.png(3, 2))
    return {
        "prs": prs,
        "presentation_part": part,
        "package": package,
        "rels": rels,
        "image": image,
        "core_props_part": package.core_properties.part
        if hasattr(package.core_properties, "part")
        else None,
    }


@scenario
def scn_kit_bound_members_drop_the_receiver(m, out):
    found = {}
    for label, obj in instances(m).items():
        if obj is None:
            continue
        for row in closed_rows():
            if row["kind"] != "method":
                continue
            _, name = row["id"].rsplit(".", 1)
            cls_name = row["id"].rsplit(".", 2)[-2]
            if cls_name not in {k.__name__ for k in type(obj).__mro__}:
                continue
            try:
                found[f"{label}.{name}"] = shape(inspect.signature(getattr(obj, name)))
            except (ValueError, TypeError, AttributeError) as error:
                found[f"{label}.{name}"] = [type(error).__name__]
    m.record("bound signatures", sorted(found.items()))


@scenario
def scn_kit_class_signatures_and_subclasses(m, out):
    image = m.imp("parts.image")
    package = m.imp("opc.package")
    serialized = m.imp("opc.serialized")
    classes = {
        "Image": image.Image,
        "ImagePart": image.ImagePart,
        "Part": package.Part,
        "XmlPart": package.XmlPart,
        "_Relationship": package._Relationship,
        "PackageReader": serialized.PackageReader,
        "PackageWriter": serialized.PackageWriter,
    }

    class Plain:
        pass

    for name, cls in classes.items():
        m.record(f"{name} signature", shape(inspect.signature(cls)))
        m.record(f"{name}.__init__", [cls.__init__.__name__, cls.__init__.__qualname__])

        sub = type("Sub", (cls,), {})
        m.record(f"{name} subclass without __init__", shape(inspect.signature(sub)))

        def own(self, only):
            return None

        over = type("Over", (cls,), {"__init__": own})
        m.record(
            f"{name} subclass with its own __init__", shape(inspect.signature(over))
        )
    m.record("unrelated class", shape(inspect.signature(Plain)))
    m.record(
        "instances have no __signature__",
        hasattr(image.Image.from_blob(images.png(2, 2)), "__signature__"),
    )


@scenario
def scn_kit_property_errors_are_cpython_s(m, out):
    objs = instances(m)
    probes = [
        ("image", "blob", b"x"),
        ("image", "filename", "x"),
        ("presentation_part", "core_properties", None),
        ("presentation_part", "blob", b"x"),
        ("rels", "xml", "x"),
        ("package", "main_document_part", None),
    ]
    for label, attr, value in probes:
        obj = objs[label]
        for action in ("set", "delete"):
            try:
                if action == "set":
                    setattr(obj, attr, value)
                else:
                    delattr(obj, attr)
                result = "ok"
            except Exception as error:  # noqa: BLE001
                result = [type(error).__name__, str(error)]
            m.record(f"{label}.{attr} {action}", result)


def deck(m):
    prs = m.root.Presentation(m.fixture(DECK))
    pkg = prs.part.package
    RT = m.imp("opc.constants").RELATIONSHIP_TYPE
    for blob in (images.png(3, 3), images.jpeg(4, 4), images.png(5, 5)):
        part = pkg.get_or_add_image_part(__import__("io").BytesIO(blob))
        prs.part.relate_to(part, RT.IMAGE)
    return prs, pkg


def outcome(call):
    try:
        value = call()
        return ["value", type(value).__name__ if hasattr(value, "sha1") else value]
    except StopIteration:
        return ["StopIteration"]
    except Exception as error:  # noqa: BLE001
        return [type(error).__name__, str(error)]


@scenario
def scn_kit_image_parts_is_a_generator(m, out):
    _prs, pkg = deck(m)
    it = iter(pkg._image_parts)
    m.record("iter is identity", iter(it) is it)
    m.record("sequence", [outcome(lambda: next(it)) for _ in range(5)])
    m.record("exhausted stays exhausted", [outcome(lambda: next(it)) for _ in range(3)])
    m.record("a fresh iteration restarts", len(list(pkg._image_parts)))
    m.record("close then next", [outcome(it.close), outcome(lambda: next(it))])

    _prs2, pkg2 = deck(m)
    started = []
    real = pkg2.iter_rels

    def hooked():
        started.append(True)
        return real()

    pkg2.iter_rels = hooked
    it2 = iter(pkg2._image_parts)
    m.record("nothing runs before the first next", started)
    next(it2)
    m.record("runs on the first next", started)

    _prs3, pkg3 = deck(m)
    real3 = pkg3.iter_rels
    state = {}

    def reentrant():
        state["inner"] = outcome(lambda: next(state["it"]))
        state["close"] = outcome(lambda: state["it"].close())
        return real3()

    pkg3.iter_rels = reentrant
    state["it"] = iter(pkg3._image_parts)
    first = next(state["it"])
    m.record("reentry", [state["inner"], state["close"], type(first).__name__])
    m.record(
        "position after reentry", [outcome(lambda: next(state["it"])) for _ in range(3)]
    )

    _prs4, pkg4 = deck(m)
    real4 = pkg4.iter_rels

    def failing():
        yield from list(real4())[:2]
        raise RuntimeError("iter_rels failed")

    pkg4.iter_rels = failing
    it4 = iter(pkg4._image_parts)
    m.record(
        "an exception finishes the generator",
        [outcome(lambda: next(it4)) for _ in range(6)],
    )


@scenario
def scn_kit_cycles_through_native_objects_are_collected(m, out):
    class Probe:
        pass

    def freed(build):
        gc.collect()
        probe = Probe()
        build(probe)
        ref = weakref.ref(probe)
        del probe
        gc.collect()
        return ref() is None

    def through_presentation(probe):
        prs = m.root.Presentation(m.fixture(DECK))
        prs.probe = probe
        probe.prs = prs

    def through_image(probe):
        image = m.imp("parts.image").Image.from_blob(images.png(2, 2))
        image.probe = probe
        probe.image = image

    def through_package_graph(probe):
        prs, pkg = deck(m)
        probe.graph = [prs, pkg, prs.part, list(pkg._image_parts)]
        pkg.probe = probe

    def through_the_generator(probe):
        _prs, pkg = deck(m)
        it = iter(pkg._image_parts)
        next(it)
        probe.it = it
        pkg.probe = probe
        probe.pkg = pkg

    def through_relationship(probe):
        prs, _pkg = deck(m)
        rel = next(iter(prs.part.rels.values()))
        probe.rel = rel
        probe.rels = prs.part.rels

    for label, build in [
        ("presentation", through_presentation),
        ("image", through_image),
        ("package graph", through_package_graph),
        ("generator", through_the_generator),
        ("relationship", through_relationship),
    ]:
        m.record(f"{label} cycle collected", freed(build))


@scenario
def scn_kit_super_init_reaches_the_base_method(m, out):
    data = m.imp("chart.data")
    cd = data.CategoryChartData(number_format="0.0")
    cd.categories = ["a", "b"]
    series = cd.add_series("s", (1, 2))
    points = [[p.value, p.number_format] for p in series._data_points]
    m.record("points built through super().__init__", points)

    class Point(data.CategoryDataPoint):
        def __init__(self, series_data, value, number_format):
            super().__init__(series_data, value, number_format)
            self.seen = [value, number_format]

    point = Point(series, 7, "0.00")
    m.record("a subclass of a subclass", [point.value, point.number_format, point.seen])

    class Chart(data.CategoryChartData):
        def __init__(self):
            super().__init__(number_format="x")
            self.extra = True

    chart = Chart()
    m.record("a subclass chart", [chart.number_format, chart.extra, len(chart)])
