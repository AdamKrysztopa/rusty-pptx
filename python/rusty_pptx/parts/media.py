from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

MediaPart = _native.MediaPart

MediaPart.sha1 = lazyproperty(_native._media_part_sha1)

__all__ = ["MediaPart"]

_native._apply_docstrings(__name__)
