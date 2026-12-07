"""Current python-pptx 1.0.2 comparisons for pending FIX6 divergences."""

import importlib
import json
import subprocess
import sys
import textwrap

import pytest

CHART_NS = 'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'


def module(root, name):
    return importlib.import_module(f"{root}.{name}")


def parse(root, xml):
    return module(root, "oxml").parse_xml(xml)


def exception(fn):
    try:
        fn()
    except (AttributeError, RuntimeError, TypeError, ValueError) as exc:
        return type(exc).__name__, str(exc)
    return None


def test_unbound_hand_method_reports_a_different_receiver_error():
    def invoke(root):
        cls = module(root, "oxml.presentation").CT_SlideIdList
        return exception(lambda: cls.add_sldId(None, "rId1"))

    assert invoke("pptx") == (
        "AttributeError",
        "'NoneType' object has no attribute '_add_sldId'",
    )
    assert invoke("rusty_pptx") == (
        "TypeError",
        "'str' object is not an instance of '_Element'",
    )


def test_chart_levels_reentry_exposes_different_frame_locals():
    def observe(root):
        data = module(root, "chart.data")
        trace = []

        class CheckingCategory(data.Category):
            @property
            def sub_categories(self):
                assert exception(lambda: next(levels)) == (
                    "ValueError",
                    "generator already executing",
                )
                trace.append(sorted(levels.gi_frame.f_locals))
                return []

        categories = data.Categories()
        categories._categories.append(CheckingCategory("X", categories))
        levels = categories.levels
        assert list(levels) == [[(0, "X")]]
        return trace

    assert observe("pptx") == [["levels", "self"]]
    assert observe("rusty_pptx") == [[".0"]]


def test_bar_writer_reads_replaced_attributes_in_a_different_order(monkeypatch):
    def observe(root):
        chart_type = module(root, "enum.chart").XL_CHART_TYPE
        data = module(root, "chart.data").CategoryChartData()
        data.categories = ["C"]
        data.add_series("S", [2])
        writer = module(root, "chart.xmlwriter").ChartXmlWriter(
            chart_type.BAR_CLUSTERED, data
        )
        cls = type(writer)
        original = cls.__getattribute__
        trace = []

        def observed(self, name):
            if name in ("_chart_type", "_chart_data"):
                trace.append(name)
            return original(self, name)

        with monkeypatch.context() as patch:
            patch.setattr(cls, "__getattribute__", observed)
            assert "<c:barChart>" in writer.xml
        return trace

    assert observe("pptx") == [
        "_chart_type",
        "_chart_type",
        "_chart_data",
        "_chart_type",
        "_chart_data",
        "_chart_type",
        "_chart_type",
    ]
    assert observe("rusty_pptx") == ["_chart_type", "_chart_data"]


def test_marker_size_reentry_reaches_more_callbacks():
    def observe(root, limit):
        element = parse(root, f"<c:ser {CHART_NS}/>")
        marker = module(root, "chart.marker").Marker(element)
        calls = 0

        class Reenters(int):
            def __lt__(self, value):
                nonlocal calls
                calls += 1
                marker.size = self
                return super().__lt__(value)

        prior = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(limit)
            with pytest.raises(RecursionError):
                marker.size = Reenters(7)
        finally:
            sys.setrecursionlimit(prior)
        return calls

    for limit in (100, 200):
        want = observe("pptx", limit)
        got = observe("rusty_pptx", limit)
        assert 0 < want < got < limit


def test_axis_element_ignores_replaced_sibling_method():
    def observe(root):
        axis = parse(root, f"<c:valAx {CHART_NS}/>")

        def replacement():
            raise RuntimeError("replacement txPr ran")

        axis.get_or_add_txPr = replacement
        return type(axis.defRPr).__name__

    assert exception(lambda: observe("pptx")) == (
        "RuntimeError",
        "replacement txPr ran",
    )
    assert observe("rusty_pptx") == "CT_TextCharacterProperties"


@pytest.mark.parametrize(
    ("name", "candidate"),
    [
        ("bool", True),
        ("len", "ValueAxis"),
        ("ValueError", ("ValueError", "chart has no category axis")),
    ],
)
def test_chart_members_ignore_replaced_module_builtins(monkeypatch, name, candidate):
    def observe(root):
        mod = module(root, "chart.chart")
        axis = "<c:valAx/>" if name == "len" else ""
        space = parse(
            root,
            f"<c:chartSpace {CHART_NS}><c:chart><c:plotArea>{axis}</c:plotArea>"
            "</c:chart></c:chartSpace>",
        )
        chart = mod.Chart(space, None)

        def replacement(*args):
            raise RuntimeError(f"replacement {name} ran")

        with monkeypatch.context() as patch:
            patch.setattr(mod, name, replacement, raising=False)
            try:
                if name == "bool":
                    chart.has_legend = True
                    return chart.has_legend
                if name == "len":
                    return type(chart.value_axis).__name__
                return chart.category_axis
            except (RuntimeError, ValueError) as exc:
                return type(exc).__name__, str(exc)

    assert observe("pptx") == ("RuntimeError", f"replacement {name} ran")
    assert observe("rusty_pptx") == candidate


FIT_PROBE = textwrap.dedent(
    """
    import importlib
    import json
    import sys
    import xml.etree.ElementTree as ET

    root = importlib.import_module(sys.argv[1])
    module = importlib.import_module(sys.argv[1] + ".text.text")
    font_file = sys.argv[2]

    class Fixed:
        @classmethod
        def best_fit_font_size(cls, *args):
            return 12

    def frame():
        prs = root.Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        box = slide.shapes.add_textbox(0, 0, 5000000, 914400)
        box.text_frame.text = "aa"
        return box.text_frame

    warm = frame()
    warm.fit_text(font_file=font_file)
    module.TextFitter = Fixed
    result = []
    for limit in range(4, 21):
        f = frame()
        original = f._element.xml
        prior = sys.getrecursionlimit()
        try:
            sys.setrecursionlimit(limit)
            f.fit_text(font_file=font_file)
        except RecursionError:
            got = "recursion"
        else:
            got = "success"
        finally:
            sys.setrecursionlimit(prior)
        if limit in (15, 16, 20):
            xml = f._element.xml
            ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
            body = ET.fromstring(xml)
            body_pr = body.find("a:bodyPr", ns)
            run_pr = body.find("a:p/a:r/a:rPr", ns)
            latin = None if run_pr is None else run_pr.find("a:latin", ns)
            result.append([
                got, xml != original, body_pr.get("wrap"),
                [child.tag.split("}")[-1] for child in body_pr],
                None if latin is None else latin.get("typeface"),
                None if run_pr is None else run_pr.get("sz"),
            ])
    print(json.dumps(result))
    """
)


def assert_stub_fitter_boundary(want, got, minor):
    complete = ["success", True, "square", ["noAutofit"], "Calibri", "1200"]
    assert want[-1] == got[-1] == complete
    if minor == 11:
        assert want[0] == ["recursion", False, "none", ["spAutoFit"], None, None]
        assert got[0] == ["recursion", True, "square", ["noAutofit"], "Calibri", None]
        assert want[1] == got[1] == complete
    elif minor in (9, 13):
        assert want[:2] == got[:2]


@pytest.mark.parametrize("damage", ["wrap", "autofit", "both_recurse_at_16"])
def test_stub_fitter_boundary_rejects_bad_evidence(damage):
    complete = ["success", True, "square", ["noAutofit"], "Calibri", "1200"]
    want = [["recursion", False, "none", ["spAutoFit"], None, None], complete, complete]
    got = [
        ["recursion", True, "square", ["noAutofit"], "Calibri", None],
        complete,
        complete,
    ]
    if damage == "wrap":
        got[0][2] = "none"
    elif damage == "autofit":
        got[0][3] = ["spAutoFit"]
    else:
        want[1] = got[1] = ["recursion", *complete[1:]]
    with pytest.raises(AssertionError):
        assert_stub_fitter_boundary(want, got, 11)


def test_module_scope_stub_fitter_leaves_partial_xml_on_311():
    from pathlib import Path

    font = Path(__file__).parent / "corpus" / "fonts" / "DejaVuSans.ttf"

    def observe(root):
        proc = subprocess.run(
            [sys.executable, "-I", "-c", FIT_PROBE, root, str(font)],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return json.loads(proc.stdout)

    want, got = (observe(root) for root in ("pptx", "rusty_pptx"))
    assert_stub_fitter_boundary(want, got, sys.version_info.minor)
