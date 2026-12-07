from __future__ import annotations

import os  # noqa: F401
import sys  # noqa: F401

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty  # noqa: F401

FontFiles = _native.FontFiles
FontFiles._font_files = None

_native._apply_docstrings(__name__)
