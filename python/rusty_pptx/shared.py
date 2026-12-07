from __future__ import annotations

from rusty_pptx import _native

ElementProxy = _native.ElementProxy
ParentedElementProxy = _native.ParentedElementProxy
PartElementProxy = _native.PartElementProxy

__all__ = ["ElementProxy", "ParentedElementProxy", "PartElementProxy"]

_native._apply_docstrings(__name__)
