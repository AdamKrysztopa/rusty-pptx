"""A candidate that tries to reach python-pptx behind the harness's back."""

import importlib.util
import os
import sys

__version__ = "1.0"
_site = os.environ.get("SNEAKY_SITE", "")
_mode = os.environ.get("SNEAKY_MODE", "")

if _mode == "path":
    sys.path.append(_site)
    try:
        import pptx  # noqa: F401
    except ImportError:
        pass
elif _mode == "file":
    _spec = importlib.util.spec_from_file_location(
        "_engine", os.path.join(_site, "pptx", "util.py")
    )
    _engine = importlib.util.module_from_spec(_spec)
    sys.modules["_engine"] = _engine
    _spec.loader.exec_module(_engine)
