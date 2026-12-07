"""Reproducers for the differences proposed for approval in FIX7."""

import io
import pickle
import platform
import random
import sys
import weakref
import zlib
from importlib import import_module
from types import SimpleNamespace

import pytest

from tests.test_divergences import REPO, gd
from tests.test_t30_media_edges import package_with


def test_rejecting_a_deflate_chunk_can_change_the_partial_archive():
    payload = random.Random(7).randbytes(180_000)

    def save(lib, reject=None):
        package, _ = package_with(lib, payload)

        class Writer(io.BytesIO):
            def write(self, data):
                lengths.append(len(data))
                if len(data) == reject:
                    raise OSError("write rejected")
                return super().write(data)

        lengths = []
        output = Writer()
        error = None
        try:
            package.save(output)
        except OSError as exc:
            error = str(exc)
        return error, lengths, len(output.getvalue())

    expected, candidate = save("pptx"), save("rusty_pptx")
    assert expected[0] is candidate[0] is None
    # The measured divergence concerns compressors' chunk boundaries. If the two system
    # builds emit the same large write, both writers must reject it.
    reject = max(expected[1])
    ours = save("rusty_pptx", reject)
    theirs = save("pptx", reject)
    assert theirs[0] == "write rejected"
    if (
        sys.platform == "darwin"
        and platform.machine() == "arm64"
        and zlib.ZLIB_RUNTIME_VERSION == "1.2.12"
    ):
        assert (reject, max(candidate[1])) == (163980, 163886)
    if reject in candidate[1]:
        assert ours[0] == "write rejected"
    else:
        assert ours == candidate
        assert theirs[2] < ours[2]


@pytest.mark.parametrize("populated", [False, True])
def test_accessed_relationship_state_is_not_picklable(populated):
    def relationships(lib):
        cls = import_module(f"{lib}.opc.package")._Relationships
        rels = cls("/ppt")
        len(rels)
        if populated:
            rels.get_or_add_ext_rel("urn:kind", "https://example.test/target")
        return rels

    oracle = relationships("pptx")
    restored = pickle.loads(pickle.dumps(oracle, protocol=4))
    assert list(restored) == (["rId1"] if populated else [])
    if populated:
        assert restored["rId1"].target_ref == "https://example.test/target"
    with pytest.raises(pickle.PicklingError, match="_RelationshipsState"):
        pickle.dumps(relationships("rusty_pptx"), protocol=4)


def test_div_311_records_the_materialized_relationship_dictionary():
    def observe(lib):
        cls = import_module(f"{lib}.opc.package")._Relationships
        rels = cls("/ppt")
        before = set(vars(rels))
        assert len(rels) == 0
        return before, set(vars(rels))

    assert observe("pptx") == ({"_base_uri"}, {"_base_uri", "_rels"})
    assert observe("rusty_pptx") == ({"_base_uri"}, {"_base_uri", "_kit_state"})
    detail = next(
        entry["delta"] for entry in gd.load_entries(REPO) if entry["id"] == "DIV-311"
    )
    assert all(name in detail for name in ("vars()", "_rels", "_kit_state"))


def test_autoshape_initializer_rejects_a_foreign_receiver():
    def initialize(lib, obj):
        shape_type = import_module(f"{lib}.shapes.autoshape").AutoShapeType
        rectangle = import_module(f"{lib}.enum.shapes").MSO_AUTO_SHAPE_TYPE.RECTANGLE
        return shape_type.__init__(obj, rectangle)

    foreign = SimpleNamespace()
    assert initialize("pptx", foreign) is None
    assert (foreign._basename, foreign._loaded) == ("Rectangle", True)
    ours = SimpleNamespace()
    with pytest.raises(TypeError, match="descriptor '__init__' for 'AutoShapeType'"):
        initialize("rusty_pptx", ours)
    assert vars(ours) == {}


def remaining_recursion():
    count = 0

    def descend():
        nonlocal count
        count += 1
        descend()

    try:
        descend()
    except RecursionError:
        return count


def test_chart_rewriter_depth_inside_the_workbook_writer(monkeypatch):
    def probe(lib):
        api = import_module(lib)
        data = import_module(f"{lib}.chart.data")
        xlsx = import_module(f"{lib}.chart.xlsx")
        chart_type = import_module(f"{lib}.enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
        xmlwriter = import_module(f"{lib}.chart.xmlwriter")
        chart_data = data.CategoryChartData()
        chart_data.categories = ["A", "B"]
        chart_data.add_series("Series", [1, 2])
        prs = api.Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        chart = slide.shapes.add_chart(
            chart_type, 0, 0, 100000, 100000, chart_data
        ).chart
        seen = []
        inside_values_ref = False
        writer = xlsx.CategoryWorkbookWriter
        original_values_ref = writer.values_ref
        original_col_letter = writer._series_col_letter

        def values_ref(self, series):
            nonlocal inside_values_ref
            inside_values_ref = True
            try:
                return original_values_ref(self, series)
            finally:
                inside_values_ref = False

        def series_col_letter(self, series):
            if inside_values_ref:
                seen.append(remaining_recursion())
            return original_col_letter(self, series)

        limit = sys.getrecursionlimit()
        try:
            with monkeypatch.context() as patch:
                patch.setattr(writer, "values_ref", values_ref)
                patch.setattr(writer, "_series_col_letter", series_col_letter)
                sys.setrecursionlimit(400)
                chart.replace_data(chart_data)
                xmlwriter._CategorySeriesXmlRewriter(chart_data).replace_series_data(
                    chart._chartSpace
                )
        finally:
            sys.setrecursionlimit(limit)
        assert len(seen) == 2 and all(count > 300 for count in seen)
        return seen

    reference, candidate = probe("pptx"), probe("rusty_pptx")
    if sys.version_info[:2] == (3, 13):
        assert tuple(a - b for a, b in zip(candidate, reference)) == (3, 2)
    if sys.version_info[:2] == (3, 9):
        assert candidate == reference


def test_unregistered_xml_element_surface():
    attributes = (
        "makeelement",
        "iterdescendants",
        "itersiblings",
        "sourceline",
        "base",
        "getchildren",
        "getiterator",
        "cssselect",
    )

    def probe(lib):
        element = import_module(f"{lib}.oxml").parse_xml(b"<r><c/></r>")
        return element, [hasattr(element, name) for name in attributes]

    expected, expected_members = probe("pptx")
    candidate, candidate_members = probe("rusty_pptx")
    assert expected_members == [True] * len(attributes)
    assert candidate_members == [False] * len(attributes)
    assert [child.tag for child in expected.getchildren()] == ["c"]
    assert [child.tag for child in expected.getiterator()] == ["r", "c"]
    assert expected._init() is candidate._init() is None
    assert not hasattr(expected, "__dict__")
    assert vars(candidate) == {}
    with pytest.raises(TypeError, match="weak reference"):
        weakref.ref(expected)
    assert weakref.ref(candidate)() is candidate
    detail = next(
        entry["delta"] for entry in gd.load_entries(REPO) if entry["id"] == "DIV-314"
    )
    assert all(name in detail for name in attributes)


def test_eager_loader_does_not_refresh_a_replaced_factory_table(monkeypatch):
    def probe(lib):
        module = import_module(f"{lib}.opc.package")
        uri = import_module(f"{lib}.opc.packuri").PackURI
        package = module.OpcPackage("unused")
        first, second = "application/x-fix7-first", "application/x-fix7-second"
        for name, kind in (("first", first), ("second", second)):
            part = module.Part(uri(f"/{name}.bin"), kind, package, b"data")
            package.relate_to(part, f"urn:{name}")

        class LaterPart(module.Part):
            pass

        factory = module.PartFactory

        class FirstPart(module.Part):
            @classmethod
            def load(cls, *args):
                patch.setattr(
                    factory,
                    "part_type_for",
                    {**factory.part_type_for, second: LaterPart},
                )
                return super().load(*args)

        stream = io.BytesIO()
        package.save(stream)
        stream.seek(0)
        with monkeypatch.context() as patch:
            patch.setattr(
                factory, "part_type_for", {**factory.part_type_for, first: FirstPart}
            )
            opened = module.OpcPackage.open(stream)
        return [type(p).__name__ for p in opened.iter_parts()]

    assert probe("pptx") == ["FirstPart", "LaterPart"]
    assert probe("rusty_pptx") == ["FirstPart", "Part"]


def test_registered_core_properties_use_native_descriptors():
    def probe(lib):
        cls = import_module(f"{lib}.oxml.coreprops").CT_CoreProperties
        return [
            type(getattr(cls, name)).__name__
            for name in (
                "title_text",
                "modified_datetime",
                "revision_number",
            )
        ]

    assert probe("pptx") == ["property"] * 3
    assert probe("rusty_pptx") == ["_HandProperty"] * 3


def test_eager_loader_publishes_a_metaclass_bytearray_as_bytes(monkeypatch):
    def probe(lib):
        module = import_module(f"{lib}.opc.package")
        kind = "application/octet-stream"
        package, _ = package_with(lib, b"old")
        stream = io.BytesIO()
        package.save(stream)
        stream.seek(0)

        class Meta(type(module.Part)):
            def __call__(cls, *args, **kwargs):
                part = super().__call__(*args, **kwargs)
                part.blob = bytearray(b"changed")
                return part

        class CustomPart(module.Part, metaclass=Meta):
            pass

        with monkeypatch.context() as patch:
            patch.setitem(module.PartFactory.part_type_for, kind, CustomPart)
            part = next(module.OpcPackage.open(stream).iter_parts())
        assert isinstance(part, CustomPart)
        return type(part.blob), part.blob

    assert probe("pptx") == (bytearray, b"changed")
    assert probe("rusty_pptx") == (bytes, b"changed")


@pytest.mark.parametrize(
    ("module", "concrete", "base"),
    [("color", "_SRgbColor", "_Color"), ("fill", "_SolidFill", "_Fill")],
)
def test_color_and_fill_have_visible_native_allocation_bases(module, concrete, base):
    def probe(lib):
        cls = getattr(import_module(f"{lib}.dml.{module}"), concrete)
        return tuple(parent.__name__ for parent in cls.__mro__)

    assert probe("pptx") == (concrete, base, "object")
    assert probe("rusty_pptx") == (concrete, base, f"{base}Base", "object")


@pytest.mark.parametrize("nested", [False, True])
def test_label_conversion_observes_more_recursion_room(nested):
    def probe(lib):
        data = import_module(f"{lib}.chart.data")
        chart_type = import_module(f"{lib}.enum.chart").XL_CHART_TYPE.COLUMN_CLUSTERED
        chart = data.CategoryChartData()
        depths = []

        class Label:
            def __str__(self):
                depths.append(remaining_recursion())
                return "Label"

        if nested:
            chart.add_category(Label()).add_sub_category(Label())
        else:
            chart.categories = [Label(), Label()]
        chart.add_series("Series", [1, 2])
        limit = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(400)
            assert b"<c:v>Label</c:v>" in chart.xml_bytes(chart_type)
        finally:
            sys.setrecursionlimit(limit)
        assert len(depths) == 2 and all(count > 300 for count in depths)
        return depths

    reference, candidate = probe("pptx"), probe("rusty_pptx")
    if sys.version_info[:2] in ((3, 9), (3, 13)):
        expected = 4 if nested and sys.version_info[:2] == (3, 13) else 3
        assert tuple(a - b for a, b in zip(candidate, reference)) == (
            expected,
            expected,
        )
