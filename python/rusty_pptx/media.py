from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import lazyproperty

SPEAKER_IMAGE_BYTES = _native.SPEAKER_IMAGE_BYTES
Video = _native.Video

Video.sha1 = lazyproperty(_native._video_sha1)

__all__ = ["SPEAKER_IMAGE_BYTES", "Video"]

_native._apply_docstrings(__name__)
