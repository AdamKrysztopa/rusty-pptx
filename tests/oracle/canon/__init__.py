"""Package comparator. Depends only on zipfile, lxml and openpyxl, never on pptx or rusty_pptx."""

from .compare import Diff, compare
from .diagnose import diagnose

__all__ = ["Diff", "compare", "diagnose"]
