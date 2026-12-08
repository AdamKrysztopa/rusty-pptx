"""`python shared_title_probe.py parse|chart_data|labels DECK` prints what the call added to the
peak resident size, and how many titles (`labels`: data-label formats of `chart_data`) and
distinct objects of them it returned."""

from __future__ import annotations

import json
import resource
import sys

from rusty_pptx import fast


def peak_rss() -> int:
    # Linux ru_maxrss starts at the parent's high-water mark; VmHWM does not
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


mode, deck = sys.argv[1:]
before = peak_rss()
if mode == "parse":
    parsed = fast.parse(deck)
    charts = [s.chart for slide in parsed.slides for s in slide.shapes if s.chart]
else:
    charts = fast.chart_data(deck)
grown = peak_rss() - before
if mode == "labels":
    titles = [f.code for c in charts for f in c.number_formats if f.source == "dLbls"]
else:
    titles = [c.title for c in charts]
print(
    json.dumps(
        {
            "grown": grown,
            "frames": len(titles),
            "length": sum(len(t or "") for t in titles),
            "objects": len({id(t) for t in titles}),
        }
    )
)
