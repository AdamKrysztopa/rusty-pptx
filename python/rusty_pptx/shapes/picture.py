from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.shared import ParentedElementProxy
from rusty_pptx.util import lazyproperty

_BasePicture = _native._BasePicture
Picture = _native.Picture
Movie = _native.Movie

_BasePicture.line = lazyproperty(_native._base_picture_line)
Movie.media_format = lazyproperty(_native._movie_media_format)


class _MediaFormat(ParentedElementProxy):
    pass


__all__ = ["Movie", "Picture"]

_native._apply_docstrings(__name__)
