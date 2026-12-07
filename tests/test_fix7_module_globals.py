"""Public calls that resolve dependencies from the modules that define them."""

import io
import pickle
import subprocess
import sys
from importlib import import_module
from types import SimpleNamespace

import pytest


def test_presentation_resolves_default_path_package_and_validator(monkeypatch):
    def probe(lib):
        api = import_module(f"{lib}.api")
        presentation = object()
        part = SimpleNamespace(presentation=presentation)
        calls = []

        def default_path():
            calls.append("default path")
            return "selected template.pptx"

        def open_package(path):
            calls.append(("open", path))
            return SimpleNamespace(main_document_part=part)

        def is_pptx_package(candidate):
            calls.append(("validate", candidate is part))
            return True

        with monkeypatch.context() as patch:
            patch.setattr(api, "_default_pptx_path", default_path)
            patch.setattr(api, "Package", SimpleNamespace(open=open_package))
            patch.setattr(api, "_is_pptx_package", is_pptx_package)
            return api.Presentation() is presentation, calls

    expected = (
        True,
        ["default path", ("open", "selected template.pptx"), ("validate", True)],
    )
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected


@pytest.mark.parametrize("name", ["_default_pptx_path", "_is_pptx_package"])
def test_presentation_helpers_pickle_by_their_api_name(name):
    for lib in ("pptx", "rusty_pptx"):
        api = import_module(f"{lib}.api")
        helper = getattr(api, name)
        for protocol in range(pickle.HIGHEST_PROTOCOL + 1):
            assert pickle.loads(pickle.dumps(helper, protocol)) is helper
        assert helper.__module__ == api.__name__


def test_workbook_writer_uses_the_module_bytesio(monkeypatch):
    def probe(lib):
        data = import_module(f"{lib}.chart.data")
        xlsx = import_module(f"{lib}.chart.xlsx")
        chart = data.CategoryChartData()
        chart.categories = ["A"]
        chart.add_series("Series", [1])
        calls = []

        class WorkbookStream(io.BytesIO):
            def __init__(self):
                super().__init__()
                calls.append("create")

            def getvalue(self):
                calls.append("read")
                return super().getvalue()

        with monkeypatch.context() as patch:
            patch.setattr(xlsx, "io", SimpleNamespace(BytesIO=WorkbookStream))
            blob = xlsx.CategoryWorkbookWriter(chart).xlsx_blob
        return blob[:4], calls

    expected = (b"PK\x03\x04", ["create", "read"])
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected


def test_workbook_writer_uses_bytesio_replaced_before_import():
    source = """
import importlib, io, sys, xlsxwriter

root = sys.argv[1]
module = root + ".chart.xlsx"
assert module not in sys.modules
created = []


class WorkbookStream(io.BytesIO):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        created.append(self)


io.BytesIO = WorkbookStream
xlsx = importlib.import_module(module)
data = importlib.import_module(root + ".chart.data")
chart = data.CategoryChartData()
chart.categories = ["A"]
chart.add_series("Series", [1])
created.clear()
blob = xlsx.CategoryWorkbookWriter(chart).xlsx_blob
assert blob[:4] == b"PK\\x03\\x04"
print(len(created))
"""

    def probe(lib):
        process = subprocess.run(
            [sys.executable, "-I", "-c", source, lib],
            timeout=30,
            capture_output=True,
            text=True,
            check=False,
        )
        assert process.returncode == 0, process.stderr
        return int(process.stdout.strip())

    expected = probe("pptx")
    assert expected > 0
    assert probe("rusty_pptx") == expected


@pytest.mark.parametrize(
    ("family", "member"),
    [
        ("category", "tx"),
        ("category", "cat"),
        ("number", "cat"),
        ("multilevel", "cat"),
        ("category", "val"),
        ("xy", "xVal"),
        ("xy", "yVal"),
        ("bubble", "bubbleSize"),
    ],
)
def test_series_fragments_use_the_module_namespace_declaration(
    family, member, monkeypatch
):
    def probe(lib):
        data = import_module(f"{lib}.chart.data")
        writer = import_module(f"{lib}.chart.xmlwriter")
        ns = import_module(f"{lib}.oxml.ns")
        if family in ("xy", "bubble"):
            if family == "xy":
                series = data.XyChartData().add_series("Series")
                series.add_data_point(1, 2)
                xml_writer = writer._XySeriesXmlWriter(series)
            else:
                series = data.BubbleChartData().add_series("Series")
                series.add_data_point(1, 2, 3)
                xml_writer = writer._BubbleSeriesXmlWriter(series)
        else:
            chart = data.CategoryChartData()
            if family == "multilevel":
                chart.add_category("Group").add_sub_category("Item")
            else:
                chart.categories = [1] if family == "number" else ["A"]
            series = chart.add_series("Series", [2])
            xml_writer = writer._CategorySeriesXmlWriter(series, False)
        calls = []

        def nsdecls(*prefixes):
            calls.append(prefixes)
            return ns.nsdecls(*prefixes) + ' xmlns:callback="urn:fix7"'

        with monkeypatch.context() as patch:
            patch.setattr(writer, "nsdecls", nsdecls, raising=False)
            element = getattr(xml_writer, member)
            inline = getattr(xml_writer, member + "_xml")
        return element.nsmap.get("callback"), "xmlns:callback" in inline, calls

    expected = ("urn:fix7", False, [("c",)])
    assert probe("pptx") == expected
    assert probe("rusty_pptx") == expected
