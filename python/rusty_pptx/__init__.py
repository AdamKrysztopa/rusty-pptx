from __future__ import annotations

import sys
from typing import TYPE_CHECKING  # noqa: F401 - part of the upstream namespace

import rusty_pptx.exc as exceptions
from rusty_pptx import _native as _native
from rusty_pptx import shared as shared
from rusty_pptx._native import __version__ as __version__
from rusty_pptx.api import Presentation
from rusty_pptx.opc.constants import CONTENT_TYPE as CT
from rusty_pptx.opc.package import Part, PartFactory, XmlPart
from rusty_pptx.parts.chart import ChartPart
from rusty_pptx.parts.coreprops import CorePropertiesPart
from rusty_pptx.parts.image import ImagePart
from rusty_pptx.parts.media import MediaPart
from rusty_pptx.parts.presentation import PresentationPart
from rusty_pptx.parts.slide import (
    NotesMasterPart,
    NotesSlidePart,
    SlideLayoutPart,
    SlideMasterPart,
    SlidePart,
)
from rusty_pptx.shapes import autoshape as _autoshape
from rusty_pptx.shapes import base as _base
from rusty_pptx.shapes import connector as _connector
from rusty_pptx.shapes import freeform as _freeform
from rusty_pptx.shapes import graphfrm as _graphfrm
from rusty_pptx.shapes import group as _group
from rusty_pptx.shapes import picture as _picture
from rusty_pptx.shapes import placeholder as _placeholder
from rusty_pptx.shapes import shapetree as _shapetree

sys.modules["rusty_pptx.exceptions"] = exceptions
del sys
del (
    _autoshape,
    _base,
    _connector,
    _freeform,
    _graphfrm,
    _group,
    _picture,
    _placeholder,
    _shapetree,
)

__all__ = ["Presentation"]

content_type_to_part_class_map: dict[str, type[Part]] = {  # noqa: F821
    CT.PML_PRESENTATION_MAIN: PresentationPart,
    CT.PML_PRES_MACRO_MAIN: PresentationPart,
    CT.PML_TEMPLATE_MAIN: PresentationPart,
    CT.PML_SLIDESHOW_MAIN: PresentationPart,
    CT.OPC_CORE_PROPERTIES: CorePropertiesPart,
    CT.PML_NOTES_MASTER: NotesMasterPart,
    CT.PML_NOTES_SLIDE: NotesSlidePart,
    CT.PML_SLIDE: SlidePart,
    CT.PML_SLIDE_LAYOUT: SlideLayoutPart,
    CT.PML_SLIDE_MASTER: SlideMasterPart,
    CT.DML_CHART: ChartPart,
    CT.BMP: ImagePart,
    CT.GIF: ImagePart,
    CT.JPEG: ImagePart,
    CT.MS_PHOTO: ImagePart,
    CT.PNG: ImagePart,
    CT.TIFF: ImagePart,
    CT.X_EMF: ImagePart,
    CT.X_WMF: ImagePart,
    CT.ASF: MediaPart,
    CT.AVI: MediaPart,
    CT.MOV: MediaPart,
    CT.MP4: MediaPart,
    CT.MPG: MediaPart,
    CT.MS_VIDEO: MediaPart,
    CT.SWF: MediaPart,
    CT.VIDEO: MediaPart,
    CT.WMV: MediaPart,
    CT.X_MS_VIDEO: MediaPart,
    "image/jpg": ImagePart,
}

PartFactory.part_type_for.update(content_type_to_part_class_map)

del (
    CT,
    ChartPart,
    CorePropertiesPart,
    ImagePart,
    MediaPart,
    Part,
    PartFactory,
    PresentationPart,
    SlideLayoutPart,
    SlideMasterPart,
    SlidePart,
    XmlPart,
)

# Import the modules that python-pptx exposes after a bare package import.
from importlib import import_module as _import_module

for _module in (
    "action",
    "table",
    "media",
    "package",
    "spec",
    "dml.color",
    "dml.effect",
    "enum.action",
    "opc.oxml",
    "opc.packuri",
    "opc.serialized",
    "opc.shared",
    "opc.spec",
    "oxml.action",
    "oxml.chart.chart",
    "oxml.chart.datalabel",
    "oxml.chart.legend",
    "oxml.chart.marker",
    "oxml.chart.plot",
    "oxml.chart.series",
    "oxml.chart.shared",
    "oxml.coreprops",
    "oxml.dml.color",
    "oxml.dml.fill",
    "oxml.dml.line",
    "oxml.presentation",
    "oxml.shapes.autoshape",
    "oxml.shapes.connector",
    "oxml.shapes.graphfrm",
    "oxml.shapes.groupshape",
    "oxml.shapes.picture",
    "oxml.shapes.shared",
    "oxml.slide",
    "oxml.table",
    "oxml.text",
    "oxml.theme",
):
    _import_module(f".{_module}", __name__)
del _module, _import_module

_native._apply_docstrings(__name__)
