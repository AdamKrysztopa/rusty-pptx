"""What CommonMark makes of a Markdown string, for the block starts the exports must neutralise.

Not a renderer: it classifies each blank-line separated chunk line by line with the CommonMark
0.31 rules for ATX headings (closing sequence included), lists, thematic breaks, block quotes,
fences, HTML blocks and indented code, and which of them may interrupt a paragraph.
"""

from __future__ import annotations

import html
import re

ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
CLOSING = re.compile(r"(?:^|[ \t]+)#+[ \t]*$")
ORDERED = re.compile(r"^ {0,3}(\d{1,9})[.)](?:[ \t]+(.*))?$")
BULLET = re.compile(r"^ {0,3}[-+*](?:[ \t]+(.*))?$")
THEMATIC = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
QUOTE = re.compile(r"^ {0,3}>")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
HTML_START = re.compile(r"^ {0,3}<")
HTML_INTERRUPTS = re.compile(
    r"^ {0,3}<(?:/?(?:address|article|aside|base|blockquote|body|center|div|dl|dt|"
    r"fieldset|footer|form|h[1-6]|head|header|hr|html|li|main|nav|ol|p|section|table|"
    r"tbody|td|tfoot|th|thead|title|tr|ul)(?:[ \t/>]|$)|script|style|pre|!--)",
    re.IGNORECASE,
)
INDENTED = re.compile(r"^(?: {4}|\t)")
ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")


def unescape(text: str) -> str:
    return html.unescape(ESCAPE.sub(r"\1", text))


def heading(line: str):
    """`(level, text)` when `line` is an ATX heading."""
    found = ATX.match(line)
    if found is None:
        return None
    content = found.group(2) or ""
    if CLOSING.search(content):
        content = CLOSING.sub("", content)
    return len(found.group(1)), unescape(content.strip())


def interrupts_paragraph(line: str) -> bool:
    """Whether `line` ends a paragraph that is already open (CommonMark 5.1 and 4.x)."""
    if heading(line) or THEMATIC.match(line) or QUOTE.match(line) or FENCE.match(line):
        return True
    bullet = BULLET.match(line)
    if bullet and bullet.group(1):
        return True
    ordered = ORDERED.match(line)
    if ordered and ordered.group(2) and ordered.group(1) == "1":
        return True
    return bool(HTML_INTERRUPTS.match(line))


def chunk_blocks(chunk: list[str]) -> list[tuple[str, str]]:
    """One blank-line separated chunk. A quote, list, fence, HTML or code block takes the rest
    of the chunk (continuation lines are lazy); a paragraph ends where a line interrupts it."""
    out: list[tuple[str, str]] = []
    paragraph: list[str] = []
    for at, line in enumerate(chunk):
        rest = "\n".join(chunk[at:])
        if paragraph:
            if SETEXT.match(line):
                kind = "h1" if line.lstrip().startswith("=") else "h2"
                out.append((kind, unescape("\n".join(paragraph))))
                paragraph = []
                continue
            if not interrupts_paragraph(line):
                paragraph.append(line)
                continue
            out.append(("p", unescape("\n".join(paragraph))))
            paragraph = []
        found = heading(line)
        if found:
            out.append((f"h{found[0]}", found[1]))
        elif THEMATIC.match(line):
            out.append(("hr", ""))
        elif QUOTE.match(line):
            return [*out, ("quote", rest)]
        elif FENCE.match(line):
            return [*out, ("fence", rest)]
        elif ORDERED.match(line) or BULLET.match(line):
            return [*out, ("list", rest)]
        elif HTML_START.match(line):
            return [*out, ("html", rest)]
        elif INDENTED.match(line):
            return [*out, ("code", rest)]
        else:
            paragraph.append(line)
    if paragraph:
        out.append(("p", unescape("\n".join(paragraph))))
    return out


def blocks(text: str) -> list[tuple[str, str]]:
    """The top-level blocks of `text`, as `(kind, content)` pairs in order."""
    out: list[tuple[str, str]] = []
    chunk: list[str] = []
    for line in [*text.split("\n"), ""]:
        if line.strip():
            chunk.append(line)
        elif chunk:
            out += chunk_blocks(chunk)
            chunk = []
    return out
