from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.enum.shapes import PROG_ID  # noqa: F401 - the native code looks it up here

EmbeddedPackagePart = _native.EmbeddedPackagePart
EmbeddedDocxPart = _native.EmbeddedDocxPart
EmbeddedPptxPart = _native.EmbeddedPptxPart
EmbeddedXlsxPart = _native.EmbeddedXlsxPart

EmbeddedDocxPart.partname_template = _native._EMBEDDED_DOCX_PARTNAME_TEMPLATE
EmbeddedDocxPart.content_type = _native._EMBEDDED_DOCX_CONTENT_TYPE
EmbeddedPptxPart.partname_template = _native._EMBEDDED_PPTX_PARTNAME_TEMPLATE
EmbeddedPptxPart.content_type = _native._EMBEDDED_PPTX_CONTENT_TYPE
EmbeddedXlsxPart.partname_template = _native._EMBEDDED_XLSX_PARTNAME_TEMPLATE
EmbeddedXlsxPart.content_type = _native._EMBEDDED_XLSX_CONTENT_TYPE

_native._apply_docstrings(__name__)
