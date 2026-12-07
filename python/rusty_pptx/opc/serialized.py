from __future__ import annotations

from typing import Container  # noqa: UP035

from rusty_pptx import _native
from rusty_pptx._native import (
    PackageReader,
    PackageWriter,
    _ContentTypesItem,
    _DirPkgReader,
    _PhysPkgReader,
    _PhysPkgWriter,
    _ZipPkgReader,
    _ZipPkgWriter,
)
from rusty_pptx.opc.packuri import PackURI
from rusty_pptx.util import lazyproperty

PackageReader._blob_reader = lazyproperty(_native._package_reader_blob_reader)
_ZipPkgReader._blobs = lazyproperty(_native._zip_pkg_reader_blobs)
# upstream's base is `Container[PackURI]`, which the extension cannot name while it loads.
_PhysPkgReader.__orig_bases__ = (Container[PackURI],)

__all__ = [
    "PackageReader",
    "PackageWriter",
    "_ContentTypesItem",
    "_DirPkgReader",
    "_PhysPkgReader",
    "_PhysPkgWriter",
    "_ZipPkgReader",
    "_ZipPkgWriter",
]

_native._apply_docstrings(__name__)
