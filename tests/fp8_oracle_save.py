"""python-pptx 1.0.2 opens a deck, optionally sets its title, and saves it. Run with the oracle
interpreter: `python -I fp8_oracle_save.py SRC DST [TITLE]`."""

import sys

from pptx import Presentation

src, dst = sys.argv[1], sys.argv[2]
prs = Presentation(src)
if len(sys.argv) > 3:
    prs.core_properties.title = sys.argv[3]
prs.save(dst)
