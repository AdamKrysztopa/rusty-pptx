"""Reader-facing text for the benchmark reports."""

TEXT = {
    "title": "Benchmark results",
    "diagnostic": "Diagnostic run. These measurements do not support release claims.",
    "identity": "Run details",
    "dispositions": "Performance verdicts by job",
    "job": "Job",
    "disposition": "Verdict for `fast`",
    "why": "Rows that did not pass",
    "blocks": "Blocks (planned/attempted/verified)",
    "speedup": "A/C speedup lower bound (min. 10x)",
    "rss_bound": "C/A peak RSS upper bound (max. 1.0)",
    "problems": "Incomplete or invalid rows and unavailable APIs",
    "corpus": "External corpus (geometric means across decks)",
    "withheld": "insufficient data",
    "zip_reference": "A uses Python's ZIP library",
    "unavailable": "no bounds",
    "a_over_ceiling": "python-pptx exceeded the memory ceiling",
    "results_intro": (
        "The {date} run on macOS arm64 used python-pptx 1.0.2 as the reference. "
        "The thumbnail reference used Python's ZIP library. "
        "Each figure is a geometric mean over 30 paired blocks. Speedup is reference "
        "wall time divided by API wall time. Above 1x, the API was faster. The memory "
        "ratio compares the peak resident set size (RSS) of `rusty_pptx.fast` with "
        "the reference. Below 1.0, `fast` used less memory.\n\n"
        "Each verdict covers every required input for that `rusty_pptx.fast` job on "
        "both interpreters. To pass, each row needs a speedup lower bound of at least "
        "10x and a peak RSS ratio upper bound of at most 1.0."
    ),
    "input": "Input",
    "memory": "Peak RSS (`fast`/reference)",
    "verdict_PASS": "meets 10x and peak RSS targets",
    "verdict_REMOVE FROM RELEASE": "misses 10x or peak RSS target, no claim",
    "verdict_UNPROVEN": "insufficient evidence, no claim",
    "verdict_INVALID": "invalid required row, no claim",
    "short_intro": (
        "For each required row that did not pass, the first number is the lower bound "
        "on speedup. The second is the upper bound on the peak RSS ratio. "
        "Rows without bounds give the reason."
    ),
}

THUMBNAIL_GAP = (
    "The compatible API has no lookup for a thumbnail stored at the standard ZIP path "
    "without a relationship. The reference uses Python's ZIP library."
)
