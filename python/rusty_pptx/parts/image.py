from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

Image = _native.Image
ImagePart = _native.ImagePart

Image.content_type = lazyproperty(_native._image_content_type)
Image.dpi = lazyproperty(_native._image_dpi)
Image.ext = lazyproperty(_native._image_ext)
Image.sha1 = lazyproperty(_native._image_sha1)
Image.size = lazyproperty(_native._image_size)
Image._pil_props = lazyproperty(_native._image_pil_props)
ImagePart.sha1 = lazyproperty(_native._image_part_sha1)

__all__ = ["Image", "ImagePart"]

_native._apply_docstrings(__name__)
