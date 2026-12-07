from __future__ import annotations

import io  # noqa: F401 - looked up by the binding
from _io import BytesIO as _ORIGINAL_BYTES_IO  # noqa: F401 - CPython's original class
from contextlib import contextmanager  # noqa: F401
from importlib.util import find_spec as _find_spec

from rusty_pptx import _native

# Expose the upstream class when installed without making it a runtime dependency.
if _find_spec("xlsxwriter") is not None:
    from xlsxwriter import Workbook

    _ORIGINAL_WORKBOOK = Workbook
del _find_spec

_BaseWorkbookWriter = _native._BaseWorkbookWriter
CategoryWorkbookWriter = _native.CategoryWorkbookWriter
XyWorkbookWriter = _native.XyWorkbookWriter
BubbleWorkbookWriter = _native.BubbleWorkbookWriter


_native._apply_docstrings(__name__)
