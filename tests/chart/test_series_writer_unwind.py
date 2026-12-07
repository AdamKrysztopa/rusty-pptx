"""The current series writer remains a traceback local when rendering unwinds."""

import gc
import importlib
import json
import subprocess
import sys
import traceback
import weakref

import pytest


def observe_writer_unwind(root, route, failure, *, inspect_owner=False):
    prs_type = importlib.import_module(root).Presentation
    xmlwriter = importlib.import_module(f"{root}.chart.xmlwriter")
    data_type = importlib.import_module(f"{root}.chart.data").CategoryChartData
    chart_type = importlib.import_module(f"{root}.enum.chart").XL_CHART_TYPE
    original = xmlwriter._CategorySeriesXmlWriter
    refs = []

    class WriterError(RuntimeError):
        pass

    error = WriterError(f"replacement {failure}")

    class Writer(original):
        def __init__(self, series):
            if refs and failure == "constructor":
                raise error
            super().__init__(series)
            refs.append(weakref.ref(self))

        @property
        def tx_xml(self):
            if failure == "fragment":
                raise error
            return super().tx_xml

    data = data_type()
    data.categories = ["C"]
    data.add_series("one", [1])
    data.add_series("two", [2])
    prs = prs_type()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    xmlwriter._CategorySeriesXmlWriter = Writer
    try:
        try:
            if route == "xml":
                _ = xmlwriter.ChartXmlWriter(chart_type.COLUMN_CLUSTERED, data).xml
            else:
                slide.shapes.add_chart(
                    chart_type.COLUMN_CLUSTERED, 0, 0, 914400, 914400, data
                )
        except WriterError as exc:
            assert exc is error
            during = [ref() is not None for ref in refs]
            owns_writer = False
            if inspect_owner:
                # Reading f_locals can materialize another strong reference on CPython 3.9.
                frame = exc.__traceback__
                while frame is not None:
                    if frame.tb_frame.f_code.co_name == "_ser_xml" and refs:
                        owns_writer |= (
                            frame.tb_frame.f_locals.get("xml_writer") is refs[0]()
                            and refs[0]() is not None
                        )
                    frame = frame.tb_next
            traceback.clear_frames(exc.__traceback__)
            cleared = [ref() is not None for ref in refs]
            exc.__traceback__ = None
        else:
            pytest.fail("replacement writer did not raise")
    finally:
        xmlwriter._CategorySeriesXmlWriter = original

    gc.collect()
    return (
        during,
        cleared,
        [ref() is not None for ref in refs],
        len(slide.shapes),
        owns_writer,
    )


@pytest.mark.parametrize("route", ["xml", "add_chart"])
@pytest.mark.parametrize("failure", ["constructor", "fragment"])
def test_failed_chart_render_keeps_series_writer_in_traceback(route, failure):
    # python-pptx 1.0.2 probes on CPython 3.9.25 and 3.13.18, both routes.
    expected = ([True], [False], [False], 0)
    for root in ("pptx", "rusty_pptx"):
        assert observe_writer_unwind(root, route, failure)[:4] == expected
        assert observe_writer_unwind(root, route, failure, inspect_owner=True)[4]


def test_first_writer_error_needs_no_frame_bootstrap_or_getframe():
    program = """
import importlib, json, runpy, sys

root = sys.argv[1]
observe = runpy.run_path(sys.argv[2])["observe_writer_unwind"]
for module in ("", ".chart.xmlwriter", ".chart.data", ".enum.chart"):
    importlib.import_module(root + module)
events = []

def audit(event, args):
    if event == "compile" and args[1] == "rusty_pptx_chart_series_xml.py":
        events.append(event)
    elif event == "sys._getframe" and args[0].f_code.co_name == "_ser_xml":
        events.append(event)
        raise PermissionError("chart writer frame inspection denied")

sys.addaudithook(audit)
observation = observe(root, "xml", "constructor")
print(json.dumps([events, observation]))
"""
    for root in ("pptx", "rusty_pptx"):
        done = subprocess.run(
            [sys.executable, "-I", "-c", program, root, __file__],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        events, observation = json.loads(done.stdout)
        assert events == []
        assert observation[:4] == [[True], [False], [False], 0]
