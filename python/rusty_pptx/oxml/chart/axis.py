"""Axis-related oxml objects."""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class BaseAxisElement(BaseOxmlElement):
    """Base class for catAx, dateAx, valAx, and perhaps other axis elements."""


class CT_AxisUnit(BaseOxmlElement):
    """Used for `c:majorUnit` and `c:minorUnit` elements, and others."""


class CT_CatAx(BaseAxisElement):
    """`c:catAx` element, defining a category axis."""


class CT_ChartLines(BaseOxmlElement):
    """
    Used for `c:majorGridlines` and `c:minorGridlines`.

    Specifies gridlines visual properties such as color and width.
    """


class CT_Crosses(BaseOxmlElement):
    """`c:crosses` element, specifying where the other axis crosses this one."""


class CT_DateAx(BaseAxisElement):
    """`c:dateAx` element, defining a date (category) axis."""


class CT_LblOffset(BaseOxmlElement):
    """`c:lblOffset` custom element class."""


class CT_Orientation(BaseOxmlElement):
    """
    `c:xAx/c:scaling/c:orientation` element, defining category order.

    Used to reverse the order categories appear in on a bar chart so they start at the
    top rather than the bottom. Because we read top-to-bottom, the default way looks odd
    to many and perhaps most folks. Also applicable to value and date axes.
    """


class CT_Scaling(BaseOxmlElement):
    """
    `c:scaling` element.

    Defines axis scale characteristics such as maximum value, log vs. linear, etc.
    """


class CT_TickLblPos(BaseOxmlElement):
    """`c:tickLblPos` element."""


class CT_TickMark(BaseOxmlElement):
    """Used for `c:minorTickMark` and `c:majorTickMark`."""


class CT_ValAx(BaseAxisElement):
    """`c:valAx` element, defining a value axis."""


class ST_Orientation:
    """Valid values for `val` attribute on c:orientation (CT_Orientation)."""

    MAX_MIN = "maxMin"
    MIN_MAX = "minMax"

    _members = (MAX_MIN, MIN_MAX)

    validate = classmethod(_native._st_orientation_validate)
    validate_string = classmethod(_native._st_orientation_validate_string)
    from_xml = classmethod(_native._st_orientation_from_xml)
    convert_from_xml = classmethod(_native._st_orientation_convert_from_xml)
    convert_to_xml = classmethod(_native._st_orientation_convert_to_xml)
    to_xml = classmethod(_native._st_orientation_to_xml)


__all__ = [
    "BaseAxisElement",
    "CT_AxisUnit",
    "CT_CatAx",
    "CT_ChartLines",
    "CT_Crosses",
    "CT_DateAx",
    "CT_LblOffset",
    "CT_Orientation",
    "CT_Scaling",
    "CT_TickLblPos",
    "CT_TickMark",
    "CT_ValAx",
    "ST_Orientation",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_AxisUnit": CT_AxisUnit,
    "CT_CatAx": CT_CatAx,
    "CT_ChartLines": CT_ChartLines,
    "CT_Crosses": CT_Crosses,
    "CT_DateAx": CT_DateAx,
    "CT_LblOffset": CT_LblOffset,
    "CT_Orientation": CT_Orientation,
    "CT_Scaling": CT_Scaling,
    "CT_TickLblPos": CT_TickLblPos,
    "CT_TickMark": CT_TickMark,
    "CT_ValAx": CT_ValAx,
}
