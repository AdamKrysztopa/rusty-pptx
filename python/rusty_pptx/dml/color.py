"""DrawingML objects related to color, ColorFormat being the most prominent."""

from __future__ import annotations

from rusty_pptx.enum.dml import MSO_COLOR_TYPE, MSO_THEME_COLOR  # noqa: F401
from rusty_pptx.oxml.dml.color import (  # noqa: F401
    CT_HslColor, CT_PresetColor, CT_SRgbColor, CT_ScRgbColor, CT_SchemeColor, CT_SystemColor,
)

from rusty_pptx import _native


class RGBColor(tuple):
    """
    Immutable value object defining a particular RGB color.
    """

    def __new__(cls, r, g, b):
        msg = "RGBColor() takes three integer values 0-255"
        for val in (r, g, b):
            if not isinstance(val, int) or val < 0 or val > 255:
                raise ValueError(msg)
        return super(RGBColor, cls).__new__(cls, (r, g, b))

    def __str__(self):
        """
        Return a hex string rgb value, like '3C2F80'
        """
        return "%02X%02X%02X" % self

    @classmethod
    def from_string(cls, rgb_hex_str):
        """
        Return a new instance from an RGB color hex string like ``'3C2F80'``.
        """
        r = int(rgb_hex_str[:2], 16)
        g = int(rgb_hex_str[2:4], 16)
        b = int(rgb_hex_str[4:], 16)
        return cls(r, g, b)


ColorFormat = _native.ColorFormat
_Color = _native._Color
_HslColor = _native._HslColor
_NoneColor = _native._NoneColor
_PrstColor = _native._PrstColor
_SchemeColor = _native._SchemeColor
_ScRgbColor = _native._ScRgbColor
_SRgbColor = _native._SRgbColor
_SysColor = _native._SysColor
