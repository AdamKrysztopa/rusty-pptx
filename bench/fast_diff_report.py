"""The normalised report both sides of the FAST diff benchmark produce, and what is taken from it.
Standard library only: the candidate side imports it without python-pptx."""

from __future__ import annotations

import hashlib
import json


def digest(report) -> str:
    text = json.dumps(report, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def counts(report) -> dict:
    out = {
        "slides added": len(report["added"]),
        "slides removed": len(report["removed"]),
        "slides moved": len(report["moved"]),
    }

    def bump(key):
        out[key] = out.get(key, 0) + 1

    for change in report["changes"]:
        bump(f"shapes {change[2]}")
        for name, *_ in change[7]:
            bump(f"field {name}")
        for text in change[8]:
            bump("cell text" if text[0] else "frame text")
            if text[3]:
                bump("coarse")
    return out
