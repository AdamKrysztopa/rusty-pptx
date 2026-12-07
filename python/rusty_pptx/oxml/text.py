"""Custom element classes for text-related XML elements"""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement


class CT_RegularTextRun(BaseOxmlElement):
    """`a:r` custom element class"""

    _escape_ctrl_chars = staticmethod(_native._ct_regular_text_run_escape_ctrl_chars)


class CT_TextBody(BaseOxmlElement):
    """`p:txBody` custom element class.

    Also used for `c:txPr` in charts and perhaps other elements.
    """

    new = classmethod(_native._ct_text_body_new)
    new_a_txBody = classmethod(_native._ct_text_body_new_a_tx_body)
    new_p_txBody = classmethod(_native._ct_text_body_new_p_tx_body)
    new_txPr = classmethod(_native._ct_text_body_new_tx_pr)
    _a_txBody_tmpl = classmethod(_native._ct_text_body_a_tx_body_tmpl)
    _p_txBody_tmpl = classmethod(_native._ct_text_body_p_tx_body_tmpl)
    _txBody_tmpl = classmethod(_native._ct_text_body_tx_body_tmpl)


class CT_TextBodyProperties(BaseOxmlElement):
    """`a:bodyPr` custom element class."""


class CT_TextCharacterProperties(BaseOxmlElement):
    """Custom element class for `a:rPr`, `a:defRPr`, and `a:endParaRPr`."""


class CT_TextField(BaseOxmlElement):
    """`a:fld` field element, for either a slide number or date field."""


class CT_TextFont(BaseOxmlElement):
    """Custom element class for `a:latin`, `a:ea`, `a:cs`, and `a:sym`."""


class CT_TextLineBreak(BaseOxmlElement):
    """`a:br` line break element"""


class CT_TextNormalAutofit(BaseOxmlElement):
    """`a:normAutofit` element specifying fit text to shape font reduction, etc."""


class CT_TextParagraph(BaseOxmlElement):
    """`a:p` custom element class"""


class CT_TextParagraphProperties(BaseOxmlElement):
    """`a:pPr` custom element class."""


class CT_TextSpacing(BaseOxmlElement):
    """Used for `a:lnSpc`, `a:spcBef`, and `a:spcAft` elements."""


class CT_TextSpacingPercent(BaseOxmlElement):
    """`a:spcPct` element, specifying spacing in thousandths of a percent in its `val` attribute."""


class CT_TextSpacingPoint(BaseOxmlElement):
    """`a:spcPts` element, specifying spacing in centipoints in its `val` attribute."""


__all__ = [
    "CT_RegularTextRun",
    "CT_TextBody",
    "CT_TextBodyProperties",
    "CT_TextCharacterProperties",
    "CT_TextField",
    "CT_TextFont",
    "CT_TextLineBreak",
    "CT_TextNormalAutofit",
    "CT_TextParagraph",
    "CT_TextParagraphProperties",
    "CT_TextSpacing",
    "CT_TextSpacingPercent",
    "CT_TextSpacingPoint",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_RegularTextRun": CT_RegularTextRun,
    "CT_TextBody": CT_TextBody,
    "CT_TextBodyProperties": CT_TextBodyProperties,
    "CT_TextCharacterProperties": CT_TextCharacterProperties,
    "CT_TextField": CT_TextField,
    "CT_TextFont": CT_TextFont,
    "CT_TextLineBreak": CT_TextLineBreak,
    "CT_TextNormalAutofit": CT_TextNormalAutofit,
    "CT_TextParagraph": CT_TextParagraph,
    "CT_TextParagraphProperties": CT_TextParagraphProperties,
    "CT_TextSpacing": CT_TextSpacing,
    "CT_TextSpacingPercent": CT_TextSpacingPercent,
    "CT_TextSpacingPoint": CT_TextSpacingPoint,
}
