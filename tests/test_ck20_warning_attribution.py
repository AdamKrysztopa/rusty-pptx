"""Warning filters for workbook hyperlinks."""

import subprocess
import sys
import warnings

import pytest


def _write_rejected_url():
    from rusty_pptx.chart.data import CategoryChartData

    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("s", ["https://example.org/" + "x" * 2200])
    return data.xlsx_blob


def test_module_filter_suppresses_xlsxwriter_worksheet_warning():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warnings.filterwarnings(
            "ignore", category=UserWarning, module=r"xlsxwriter\.worksheet$"
        )
        assert _write_rejected_url()
    assert not caught


def test_module_filter_can_promote_worksheet_warning_to_error():
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "error", category=UserWarning, module=r"xlsxwriter\.worksheet$"
        )
        with pytest.raises(UserWarning, match="Ignoring URL"):
            _write_rejected_url()


def test_default_filter_uses_persistent_worksheet_registry():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("default", UserWarning)
        _write_rejected_url()
        _write_rejected_url()
    assert len(caught) == 1
    assert caught[0].category is UserWarning


def test_registry_is_shared_with_later_xlsxwriter_import():
    code = """
import importlib.util, sys, warnings
find_spec = importlib.util.find_spec
importlib.util.find_spec = lambda name, *args, **kwargs: None if name == 'xlsxwriter' else find_spec(name, *args, **kwargs)
try:
    from rusty_pptx.chart.data import CategoryChartData
finally:
    importlib.util.find_spec = find_spec
assert 'xlsxwriter.worksheet' not in sys.modules
data = CategoryChartData()
data.categories = ['a']
data.add_series('s', ['https://example.org/' + 'x' * 2200])
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter('default')
    data.xlsx_blob
    import xlsxwriter.worksheet
    data.xlsx_blob
    assert len(caught) == 1, len(caught)
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
