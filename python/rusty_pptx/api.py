from __future__ import annotations

import os  # noqa: F401
from typing import IO, TYPE_CHECKING  # noqa: F401

from rusty_pptx import _native
from rusty_pptx.opc.constants import CONTENT_TYPE as CT  # noqa: F401
from rusty_pptx.package import Package  # noqa: F401

Presentation = _native._api_presentation
_default_pptx_path = _native._api_default_pptx_path
_is_pptx_package = _native._api_is_pptx_package
_default_pptx_path.__module__ = __name__
_is_pptx_package.__module__ = __name__


_native._apply_docstrings(__name__)
