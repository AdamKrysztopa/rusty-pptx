from __future__ import annotations

from collections.abc import Sequence  # noqa: F401
from typing import TYPE_CHECKING  # noqa: F401

from rusty_pptx import _native
from rusty_pptx.dml.color import ColorFormat  # noqa: F401
from rusty_pptx.enum.dml import MSO_FILL  # noqa: F401
from rusty_pptx.oxml.dml.fill import (  # noqa: F401
    CT_BlipFillProperties,
    CT_GradientFillProperties,
    CT_GroupFillProperties,
    CT_NoFillProperties,
    CT_PatternFillProperties,
    CT_SolidColorFillProperties,
)
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement  # noqa: F401
from rusty_pptx.shared import ElementProxy  # noqa: F401
from rusty_pptx.util import lazyproperty

FillFormat = _native.FillFormat
_Fill = _native._Fill
_BlipFill = _native._BlipFill
_GradFill = _native._GradFill
_GrpFill = _native._GrpFill
_NoFill = _native._NoFill
_NoneFill = _native._NoneFill
_PattFill = _native._PattFill
_SolidFill = _native._SolidFill
_GradientStops = _native._GradientStops
_GradientStop = _native._GradientStop

_GradFill.gradient_stops = lazyproperty(_native._grad_fill_gradient_stops)
_PattFill.back_color = lazyproperty(_native._patt_fill_back_color)
_PattFill.fore_color = lazyproperty(_native._patt_fill_fore_color)
_SolidFill.fore_color = lazyproperty(_native._solid_fill_fore_color)
_GradientStop.color = lazyproperty(_native._gradient_stop_color)

_native._apply_docstrings(__name__)
