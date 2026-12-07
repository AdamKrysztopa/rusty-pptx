"""The oxml hook renders raw KeyError arguments exactly once."""

import pytest


@pytest.mark.hooks
def test_unknown_prefix_and_universal_measure_keys():
    from rusty_pptx import _native

    result = _native._oxml_script(
        [["new", "unknown:child"], ["st_from", "ST_UniversalMeasure", "1ip"]]
    )
    assert result == ["KeyError: 'unknown'", "KeyError: 'ip'"]
