"""Cycles through the chart, its plots and its categories, and suspended category generators, are
collected; a read object outlives its presentation. Runs the release wheel in a subprocess."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT_DIR = str(Path(__file__).resolve().parent.parent)

PRELUDE = """
import gc, weakref
from rusty_pptx import Presentation
from rusty_pptx.chart.data import CategoryChartData
from rusty_pptx.enum.chart import XL_CHART_TYPE

data = CategoryChartData()
usa = data.add_category("US")
usa.add_sub_category("CA")
usa.add_sub_category("NY")
data.add_series("S", (1, 2))
prs = Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
chart = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, 100, 100, data).chart


class Mark:
    pass


def collected(holder):
    mark = Mark()
    holder.__dict__["mark"] = mark
    return weakref.ref(mark)
"""

CASES = {
    "chart_and_plots": """
plots = chart.plots
assert plots is chart.plots and plots._chart is chart
refs = [collected(chart), collected(plots)]
del chart, plots, prs, slide
""",
    "plot_and_chart": """
plot = chart.plots[0]
chart.__dict__["kept"] = plot
refs = [collected(chart), collected(plot)]
del chart, plot, prs, slide
""",
    "series_and_font": """
chart.series, chart.font, chart.plots[0].series
refs = [collected(chart)]
chart.__dict__["me"] = chart
del chart, prs, slide
""",
    "suspended_iter": """
plot = chart.plots[0]
categories = plot.categories
iterator = iter(categories)
next(iterator)
plot.__dict__["iterator"] = iterator
refs = [collected(plot), collected(categories)]
categories.__dict__["plot"] = plot
del chart, prs, slide, plot, categories, iterator
""",
    "unstarted_iter": """
categories = chart.plots[0].categories
categories.__dict__["iterator"] = iter(categories)
refs = [collected(categories)]
del chart, prs, slide, categories
""",
    "suspended_flattened": """
categories = chart.plots[0].categories
iterator = categories._iter_flattened_categories()
next(iterator)
categories.__dict__["iterator"] = iterator
refs = [collected(categories)]
del chart, prs, slide, categories, iterator
""",
    "level_cycle": """
level = chart.plots[0].categories.levels[0]
refs = [collected(level)]
level.__dict__["me"] = level
del chart, prs, slide, level
""",
    "outlives_the_presentation": """
categories = chart.plots[0].categories
plot = chart.plots[0]
level = categories.levels[1]
iterator = iter(categories)
del chart, prs, slide
gc.collect()
assert list(iterator) == ["CA", "NY"]
assert categories.flattened_labels == (("US", "CA"), ("US", "NY"))
assert list(level) == ["US"] and plot.gap_width == 150
refs = []
""",
}


@pytest.mark.parametrize("name", CASES)
def test_collected(name):
    script = (
        PRELUDE
        + CASES[name]
        + """
for _ in range(3):
    gc.collect()
assert [ref() for ref in refs] == [None] * len(refs), [ref() for ref in refs]
print("finished")
"""
    )
    done = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=ROOT_DIR,
    )
    assert done.returncode == 0 and done.stdout.endswith("finished\n"), done.stderr
