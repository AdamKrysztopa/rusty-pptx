from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

Package = _native.Package
_ImageParts = _native._ImageParts
_MediaParts = _native._MediaParts

Package.core_properties = lazyproperty(_native._package_core_properties)
Package._image_parts = lazyproperty(_native._package_image_parts)
Package._media_parts = lazyproperty(_native._package_media_parts)

__all__ = ["Package"]

_native._apply_docstrings(__name__)
