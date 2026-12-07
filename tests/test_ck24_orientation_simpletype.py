"""ST_Orientation retains the inherited simple-type call surface."""

import pytest


def test_orientation_from_xml_keyword():
    from rusty_pptx.oxml.chart.axis import ST_Orientation

    assert ST_Orientation.from_xml(xml_value="minMax") == "minMax"


def test_orientation_convert_to_xml_keyword():
    from rusty_pptx.oxml.chart.axis import ST_Orientation

    assert ST_Orientation.convert_to_xml(value="minMax") == "minMax"


def test_orientation_validate_string():
    from rusty_pptx.oxml.chart.axis import ST_Orientation

    assert ST_Orientation.validate_string(value="x") == "x"
    with pytest.raises(TypeError, match="value must be a string"):
        ST_Orientation.validate_string(value=1)


def test_orientation_from_xml_delegates_to_subclass():
    from rusty_pptx.oxml.chart.axis import ST_Orientation

    class CustomOrientation(ST_Orientation):
        @classmethod
        def convert_from_xml(cls, str_value):
            return "custom:" + str_value

    assert CustomOrientation.from_xml("minMax") == "custom:minMax"
