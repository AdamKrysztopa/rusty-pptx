from rusty_pptx import _native
from rusty_pptx._native import parse_xml
from rusty_pptx.oxml import simpletypes as _simpletypes

__all__ = ["parse_xml"]

_native._bind_xml_simple_types(_simpletypes)
del _simpletypes
_native._apply_docstrings(__name__)
