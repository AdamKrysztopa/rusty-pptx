"""The report classes and signatures of the slide operations. Kept out of `fields`, which
`bench.fast_repr` imports: nested constants there are untracked by the collector during its
retention sample and skew the object count."""

from tests.fast.fields import INT, STR

LINK_DROP = "tuple[LinkDrop, ...]"
LINK_DROP_ALIAS = "LinkDrop = tuple[int, str, str, str]"
SLIDE_OP_PATH = "str | PathLike[str]"

# The slide operations take paths, not parse sources: name -> (positional parameters as
# (name, annotation), return annotation).
SLIDE_OPS: dict[str, tuple[tuple[tuple[str, str], ...], str]] = {
    "select_slides": (
        (
            ("src", SLIDE_OP_PATH),
            ("dst", SLIDE_OP_PATH),
            ("indices", "Iterable[int]"),
        ),
        "SelectReport",
    ),
    "split": ((("src", SLIDE_OP_PATH), ("dest_dir", SLIDE_OP_PATH)), "SplitReport"),
    "merge": (
        (("sources", f"Iterable[{SLIDE_OP_PATH}]"), ("dst", SLIDE_OP_PATH)),
        "MergeReport",
    ),
}

# class name -> field name -> annotation, in declaration order
REPORT_TYPES: dict[str, dict[str, str]] = {
    "SelectReport": {
        "dst": STR,
        "indices": "tuple[int, ...]",
        "slide_ids": "tuple[int, ...]",
        "dropped_links": LINK_DROP,
        "omitted_metadata": "tuple[str, ...]",
    },
    "SplitReport": {"outputs": "tuple[SelectReport, ...]"},
    "MergeReport": {
        "dst": STR,
        "source_slide_counts": "tuple[int, ...]",
        "slide_count": INT,
        "masters_reused": INT,
        "layouts_reused": INT,
        "dropped_links": LINK_DROP,
        "omitted_metadata": "tuple[str, ...]",
    },
}
