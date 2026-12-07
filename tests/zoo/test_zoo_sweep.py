import gc
import json
import threading
import time
import weakref
from types import SimpleNamespace

import pytest
from lxml import etree
from pptx.oxml import parse_xml

from tests.oracle.harness import job, oracle_side, run_jobs
from tests.oracle.outcome import Encoder, compare, window_start
from tests.zoo import zoo


@pytest.mark.parametrize("case", zoo.sweep_cases(), ids=lambda c: c.id)
def test_zoo_sweep(case, differential):
    differential.check(case)


def test_zoo_covers_every_class():
    ledger = zoo.load_ledger()
    paths = zoo.load_paths()
    classes = zoo.class_rows(ledger)
    assert set(paths) <= set(classes), sorted(set(paths) - set(classes))
    assert not set(paths) & set(zoo.NO_INSTANCE), (
        "listed as NO_INSTANCE but the zoo has one"
    )
    uncovered = [
        c
        for c in classes
        if c not in paths
        and c not in zoo.NO_INSTANCE
        and not any(c in ledger[z]["mro"] for z in paths)
    ]
    assert uncovered == []


def test_member_index_does_not_retain_rows_from_discarded_ledgers(monkeypatch):
    class Row(dict):
        pass

    class_id = "pptx.sample.Sample"
    probes = []

    def create_rows(_text):
        prop = Row(id=class_id + ".name", kind="property-ro")
        probes.append(weakref.ref(prop))
        return {"rows": [{"id": class_id, "mro": [class_id]}, prop]}

    monkeypatch.setattr(zoo, "json", SimpleNamespace(loads=create_rows))
    ledgers = [zoo.load_ledger() for _ in range(3)]
    for ledger in ledgers:
        assert zoo.members_of(ledger, class_id, zoo.PROPERTY_KINDS) == [
            ledger[class_id + ".name"]
        ]
    del ledger, ledgers
    gc.collect()
    assert [probe() for probe in probes] == [None] * 3


def test_zoo_paths_current(oracle_python):
    [outcome] = run_jobs(
        oracle_side(oracle_python), [job("tests.zoo.zoo:job_discover")], 600
    )
    assert outcome.status == "ok", outcome.info
    assert outcome.results[-1]["label"] == "return", outcome.results
    fresh = json.loads(outcome.artifacts["out/paths.json"])
    assert fresh == json.loads(zoo.PATHS.read_text("utf-8")), (
        "run `uv run python -m tests.zoo.zoo`"
    )


def test_case_keys_unique():
    keys = [
        c.key for c in zoo.sweep_cases() + zoo.setter_cases() + zoo.parameter_cases()
    ]
    assert len(keys) == len(set(keys))


def test_oracle_outcomes_do_not_depend_on_the_clock(oracle_python):
    cases = zoo.sweep_cases() + zoo.setter_cases()
    jobs = [j for c in cases for _, j in c.jobs]
    labels = [f"{c.id}[{label}]" for c in cases for label, _ in c.jobs]
    side = oracle_side(oracle_python)
    box = {}
    first = threading.Thread(target=lambda: box.update(a=run_jobs(side, jobs)))
    first.start()
    time.sleep(1.1)
    box["b"] = run_jobs(side, jobs)
    first.join()
    unstable = [
        label for label, a, b in zip(labels, box["a"], box["b"]) if compare(a, b)
    ]
    assert unstable == []


def test_exact_set_of_reads_compared_as_generated_workbooks():
    flagged = {c.id for c in zoo.sweep_cases() if c.jobs[0][1]["kwargs"]["workbook"]}
    assert flagged == {
        "pptx.chart.data._BaseChartData.xlsx_blob@pptx.chart.data.BubbleChartData",
        "pptx.chart.data._BaseChartData.xlsx_blob@pptx.chart.data.CategoryChartData",
        "pptx.chart.data._BaseChartData.xlsx_blob@pptx.chart.data.ChartData",
        "pptx.chart.data._BaseChartData.xlsx_blob@pptx.chart.data.XyChartData",
        "pptx.chart.xlsx._BaseWorkbookWriter.xlsx_blob@pptx.chart.xlsx.BubbleWorkbookWriter",
        "pptx.chart.xlsx._BaseWorkbookWriter.xlsx_blob@pptx.chart.xlsx.CategoryWorkbookWriter",
        "pptx.chart.xlsx._BaseWorkbookWriter.xlsx_blob@pptx.chart.xlsx.XyWorkbookWriter",
        "pptx.opc.package.Part.blob@pptx.parts.embeddedpackage.EmbeddedXlsxPart",
    }


def test_a_case_waits_for_every_member_on_its_path():
    """A case whose instance is reached through a member of an open task is that task's too."""
    cases = {c.id: c for c in zoo.sweep_cases()}
    for row in (
        "pptx.shared.ElementProxy.element",
        "pptx.dml.chtfmt.ChartFormat.fill",
        "pptx.dml.chtfmt.ChartFormat.line",
    ):
        rows = cases[f"{row}@pptx.dml.chtfmt.ChartFormat"].rows
        assert rows[:2] == (row, "pptx.dml.chtfmt.ChartFormat")
        assert "pptx.chart.chart.Chart.category_axis" in rows
        # `format` is inherited: the row is the base's, found from the receiver's class.
        assert "pptx.chart.axis._BaseAxis.format" in rows
        assert "pptx.shapes.graphfrm.GraphicFrame.chart" in rows


def test_every_path_dependency_is_a_ledger_row():
    ledger = zoo.load_ledger()
    paths = zoo.load_paths()
    for class_id, spec in paths.items():
        assert set(spec["rows"]) <= set(ledger), class_id
    walked = [spec for spec in paths.values() if spec["steps"]]
    assert walked and all(spec["rows"] for spec in walked if _reads_a_member(spec))


def _reads_a_member(spec):
    return any(step[0] in ("attr", "call", "set") for step in spec["steps"])


def _seen(value):
    obj = SimpleNamespace(name=value)
    encoder = Encoder("pptx", {}, window_start())
    return encoder.encode(zoo.read_attr(obj, "name"))


def test_a_plain_element_cannot_substitute_for_a_registered_shape_element():
    xml = (
        b'<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )
    shape = parse_xml(xml)
    plain = etree.fromstring(xml)
    assert type(shape).__name__ == "CT_Shape"
    assert shape.tag == plain.tag
    assert _seen(shape) != _seen(plain)


def test_a_plain_string_cannot_substitute_for_a_chart_xpath_string():
    [smart] = etree.XML(b"<v>Series 1</v>").xpath("text()")
    assert smart.getparent().tag == "v"
    assert _seen(smart) != _seen("Series 1")
