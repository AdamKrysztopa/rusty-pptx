"""Python-pptx 1.0.2 evaluation order for slide and table callbacks."""

from importlib import import_module
from types import SimpleNamespace
from weakref import ref

import pytest


@pytest.mark.parametrize(
    ("cls_name", "list_tag", "id_tag", "related"),
    [
        ("Slides", "sldIdLst", "sldId", "related_slide"),
        ("SlideLayouts", "sldLayoutIdLst", "sldLayoutId", "related_slide_layout"),
        ("SlideMasters", "sldMasterIdLst", "sldMasterId", "related_slide_master"),
    ],
)
@pytest.mark.parametrize("route", ["index", "iteration"])
def test_slide_collection_resolves_related_method_before_rid(
    cls_name, list_tag, id_tag, related, route
):
    def probe(lib):
        oxml = import_module(f"{lib}.oxml")
        oxml_ns = import_module(f"{lib}.oxml.ns")
        collection = getattr(import_module(f"{lib}.slide"), cls_name)
        ids = oxml.parse_xml(
            f"<p:{list_tag} {oxml_ns.nsdecls('p', 'r')}>"
            f'<p:{id_tag} id="256" r:id="rId1"/></p:{list_tag}>'
        )
        events = []

        class Parent:
            @property
            def part(self):
                events.append("part")
                return part

        def resolve_related():
            events.append("method")
            ids[0].set(oxml_ns.qn("r:id"), "rId2")
            return lambda rid: rid

        part_type = type(
            "Part", (), {related: property(lambda self: resolve_related())}
        )
        part = part_type()
        slides = collection(ids, Parent())
        result = slides[0] if route == "index" else next(iter(slides))
        return result, events

    expected = ("rId2", ["part", "method"])
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected


def test_removing_slide_layout_resolves_drop_rel_before_rid():
    def probe(lib):
        collection = import_module(f"{lib}.slide").SlideLayouts
        events = []

        class Item:
            @property
            def rId(self):
                events.append("id")
                return "rId1"

        class Part:
            @property
            def drop_rel(self):
                events.append("method")
                return lambda rid: events.append(rid)

        class Layouts(collection):
            def index(self, slide_layout):
                return 0

            def __getattribute__(self, name):
                if name == "_sldLayoutIdLst":
                    return next(lists)
                return super().__getattribute__(name)

        item = Item()
        first = SimpleNamespace(
            sldLayoutId_lst=[item], remove=lambda target: events.append("first")
        )
        second = SimpleNamespace(
            remove=lambda target: events.append(("second", target is item))
        )
        lists = iter([first, second])
        layout = SimpleNamespace(
            used_by_slides=(), slide_master=SimpleNamespace(part=Part())
        )
        Layouts(first, None).remove(layout)
        return events

    expected = [("second", True), "method", "id", "rId1"]
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected


@pytest.mark.parametrize(
    ("collection", "constructor"),
    [
        ("Table", "_Cell"),
        ("_CellCollection", "_Cell"),
        ("_ColumnCollection", "_Column"),
        ("_RowCollection", "_Row"),
    ],
)
def test_table_accessors_capture_the_constructor_before_getting_the_item(
    collection, constructor, monkeypatch
):
    def probe(lib):
        module = import_module(f"{lib}.table")
        cell = object()

        def original(value, parent):
            assert value is cell
            return "original"

        def replacement(value, parent):
            assert value is cell
            return "replacement"

        class Items(list):
            def __getitem__(self, index):
                patch.setattr(module, constructor, replacement)
                return super().__getitem__(index)

        with monkeypatch.context() as patch:
            patch.setattr(module, constructor, original)
            items = Items([cell])
            if collection == "Table":
                table = module.Table(
                    SimpleNamespace(tc=lambda row, col: items[col]), None
                )
                return table.cell(0, 0)
            if collection == "_ColumnCollection":
                source = SimpleNamespace(tblGrid=SimpleNamespace(gridCol_lst=items))
            elif collection == "_RowCollection":
                source = SimpleNamespace(tr_lst=items)
            else:
                source = SimpleNamespace(tc_lst=items)
            return getattr(module, collection)(source, None)[0]

    assert probe("pptx") == "original"
    assert probe("rusty_pptx") == "original"


@pytest.mark.parametrize(
    ("collection", "dimension"), [("rows", "height"), ("columns", "width")]
)
@pytest.mark.parametrize("dependency", ["Emu", "sum"])
def test_table_notification_resolves_module_dependencies_before_dimensions(
    collection, dimension, dependency, monkeypatch
):
    def probe(lib):
        module = import_module(f"{lib}.table")
        util = import_module(f"{lib}.util")

        class Table(module.Table):
            def __getattribute__(self, name):
                if name == collection:
                    patch.setattr(module, dependency, lambda value: 100)
                    return [SimpleNamespace(**{dimension: 15})]
                return super().__getattribute__(name)

        with monkeypatch.context() as patch:
            if dependency == "Emu":
                patch.setattr(module, "Emu", lambda value: value + 10)
                patch.setattr(util, "Emu", lambda value: value + 200)
            else:
                patch.setattr(
                    module, "sum", lambda values: sum(values) + 10, raising=False
                )
            frame = SimpleNamespace()
            table = Table(None, frame)
            getattr(table, f"notify_{dimension}_changed")()
            return getattr(frame, dimension)

    assert probe("pptx") == 25
    assert probe("rusty_pptx") == 25


def test_graphic_frame_reads_shape_type_after_comparing_the_uri(monkeypatch):
    def probe(lib):
        frames = import_module(f"{lib}.shapes.graphfrm")
        shapes = import_module(f"{lib}.enum.shapes")

        class ChartUri:
            def __eq__(self, _other):
                patch.setattr(
                    frames, "MSO_SHAPE_TYPE", SimpleNamespace(CHART="replacement")
                )
                return True

        with monkeypatch.context() as patch:
            patch.setattr(frames, "MSO_SHAPE_TYPE", SimpleNamespace(CHART="old"))
            patch.setattr(
                shapes, "MSO_SHAPE_TYPE", SimpleNamespace(CHART="other module")
            )
            element = SimpleNamespace(graphicData_uri=ChartUri())
            return frames.GraphicFrame(element, None).shape_type

    assert probe("pptx") == "replacement"
    assert probe("rusty_pptx") == "replacement"


def test_slide_chart_part_resolves_factory_method_before_reading_package(monkeypatch):
    def probe(lib):
        module = import_module(f"{lib}.parts.slide")
        events = []

        class FactoryType(type):
            @property
            def new(cls):
                events.append("method")
                return lambda *args: "chart part"

        class ChartPart(metaclass=FactoryType):
            pass

        class SlidePart(module.SlidePart):
            def __getattribute__(self, name):
                if name == "_package":
                    events.append("package")
                    return None
                return super().__getattribute__(name)

            def relate_to(self, part, reltype):
                events.append(part)
                return "rId1"

        with monkeypatch.context() as patch:
            patch.setattr(module, "ChartPart", ChartPart)
            assert SlidePart.__new__(SlidePart).add_chart_part(None, None) == "rId1"
        return events

    expected = ["method", "package", "chart part"]
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected


@pytest.mark.parametrize(
    ("cls_name", "list_attr", "related"),
    [
        ("Slides", "sldId_lst", "related_slide"),
        ("SlideLayouts", "sldLayoutId_lst", "related_slide_layout"),
        ("SlideMasters", "sldMasterId_lst", "related_slide_master"),
    ],
)
def test_slide_collection_does_not_consume_past_the_item_it_yields(
    cls_name, list_attr, related
):
    def probe(lib):
        collection = getattr(import_module(f"{lib}.slide"), cls_name)
        events = []

        def ids():
            events.append("first")
            yield SimpleNamespace(rId="rId1")
            events.append("second")
            raise LookupError("source stopped")

        document = SimpleNamespace(**{list_attr: ids()})
        part = SimpleNamespace(**{related: lambda rid: rid})
        slides = iter(collection(document, SimpleNamespace(part=part)))
        assert events == []
        try:
            first = (next(slides), list(events))
        except LookupError as failure:
            first = (str(failure), list(events))
        assert first == ("rId1", ["first"])
        with pytest.raises(LookupError, match="source stopped"):
            next(slides)
        assert events == ["first", "second"]
        assert next(slides, "closed") == "closed"

    probe("pptx")
    probe("rusty_pptx")


@pytest.mark.parametrize("embedded", [True, False])
def test_graphic_frame_uses_the_element_selected_by_the_ole_comparison(embedded):
    def probe(lib):
        frames = import_module(f"{lib}.shapes.graphfrm")
        ole_uri = "http://schemas.openxmlformats.org/presentationml/2006/ole"

        class OleUri:
            def __eq__(self, value):
                if value != ole_uri:
                    return False
                shape._graphicFrame = SimpleNamespace(is_embedded_ole_obj=embedded)
                return True

        element = SimpleNamespace(
            graphicData_uri=OleUri(), is_embedded_ole_obj=not embedded
        )
        shape = frames.GraphicFrame(element, None)
        return shape.shape_type.name

    expected = "EMBEDDED_OLE_OBJECT" if embedded else "LINKED_OLE_OBJECT"
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected


def test_slide_collection_holds_only_its_current_id_until_close():
    def probe(lib):
        slide = import_module(f"{lib}.slide")
        observed = []
        references = []

        class SlideId:
            rId = "rId1"

        class Source:
            def __iter__(self):
                return self

            def __next__(self):
                if len(references) == 2:
                    raise StopIteration
                item = SlideId()
                references.append(ref(item))
                return item

        document = SimpleNamespace(sldId_lst=Source())
        part = SimpleNamespace(related_slide=lambda rid: rid)
        slides = iter(slide.Slides(document, SimpleNamespace(part=part)))
        for _ in range(2):
            assert next(slides) == "rId1"
            observed.append([reference() is not None for reference in references])
        slides.close()
        observed.append([reference() is not None for reference in references])
        return observed

    expected = [[True], [False, True], [False, False]]
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected
