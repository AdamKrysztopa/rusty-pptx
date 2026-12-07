from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

Connector = _native.Connector

Connector.line = lazyproperty(_native._shape_line)
__all__ = ["Connector"]

_native._apply_docstrings(__name__)
