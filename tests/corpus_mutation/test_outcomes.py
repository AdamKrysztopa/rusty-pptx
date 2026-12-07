"""The outcome table must not turn failures into agreement."""

from tests.corpus_mutation.outcomes import classify

OK = {"status": "ok"}
BAD = {"status": "raised", "phase": "open", "type": "ValueError", "message": "bad"}


def test_saved_packages_require_strict_equality():
    assert classify(OK, OK, []) == "opened+saved equal"
    assert classify(OK, OK, ["rId differs"]) == "different saved package"


def test_exception_phase_type_and_message_must_all_match():
    assert classify(BAD, BAD, []) == "same exception"
    for key, value in (("phase", "save"), ("type", "KeyError"), ("message", "other")):
        assert classify(BAD, {**BAD, key: value}, []) == "different exception"
    assert classify(OK, BAD, []) == "different exception"
    assert classify(BAD, OK, []) == "different exception"


def test_candidate_crash_or_timeout_never_counts_as_exception_agreement():
    for status in ("crash", "hang", "memory"):
        assert classify(BAD, {"status": status}, []) == "candidate crash/hang/memory"


def test_what_each_library_reads_must_agree_before_the_saved_bytes_are_compared():
    assert (
        classify({**OK, "seen": "a"}, {**OK, "seen": "a"}, []) == "opened+saved equal"
    )
    assert classify({**OK, "seen": "a"}, {**OK, "seen": "b"}, []) == "different reading"


def test_a_matching_failure_with_different_saved_packages_is_not_agreement():
    assert classify(BAD, BAD, ["rId differs"]) == "different saved package"


def receipt(path, start, count, **changes):
    import json

    body = {
        "start": start,
        "count": count,
        "seed": 33,
        "seconds": 1800,
        "completed": True,
        "source_hash": "h",
        "findings": 0,
        "counts": {
            "package: opened+saved equal": count // 2,
            "package: same exception": count - count // 2,
            "presentation: same exception": count,
        },
    }
    body.update(changes)
    path.write_text(json.dumps(body))
    return path


def test_two_clean_receipts_that_cover_the_range_are_accepted(tmp_path):
    from tests.corpus_mutation.outcomes import require_clean

    first, second = receipt(tmp_path / "a", 0, 50), receipt(tmp_path / "b", 50, 50)
    assert require_clean([first, second], 100, "h") == []
    assert require_clean([second, first], 100, "h") == []


def test_a_missing_gapped_overlapping_short_failing_or_stale_receipt_is_refused(
    tmp_path,
):
    from tests.corpus_mutation.outcomes import require_clean

    ok = receipt(tmp_path / "a", 0, 50)
    cases = {
        "missing": [tmp_path / "nothing"],
        "none": [],
        "gap": [ok, receipt(tmp_path / "g", 60, 40)],
        "overlap": [ok, receipt(tmp_path / "o", 40, 60)],
        "short": [ok, receipt(tmp_path / "s", 50, 40)],
        "unfinished": [ok, receipt(tmp_path / "u", 50, 50, completed=False)],
        "finding": [ok, receipt(tmp_path / "f", 50, 50, findings=1)],
        "bad outcome": [
            ok,
            receipt(
                tmp_path / "x",
                50,
                50,
                counts={
                    "package: same exception": 50,
                    "presentation: different exception": 50,
                },
            ),
        ],
        "a level short": [
            ok,
            receipt(tmp_path / "l", 50, 50, counts={"package: same exception": 50}),
        ],
        "other seed": [ok, receipt(tmp_path / "e", 50, 50, seed=1)],
        "other wheel": [ok, receipt(tmp_path / "w", 50, 50, source_hash="z")],
    }
    for name, paths in cases.items():
        assert require_clean(paths, 100, "h"), name
    assert require_clean([ok, receipt(tmp_path / "t", 50, 50)], 100, "another"), "stale"


def test_invalid_receipt_numbers_and_ranges_are_rejected(tmp_path):
    from tests.corpus_mutation.outcomes import require_clean

    for changes in (
        {"findings": False},
        {"start": False},
        {"count": True},
        {"start": -1},
        {"count": 0},
        {
            "counts": {
                "package: same exception": True,
                "presentation: same exception": 1,
            }
        },
        {
            "counts": {
                "package: same exception": -1,
                "package: opened+saved equal": 2,
                "presentation: same exception": 1,
            }
        },
    ):
        import json

        path = receipt(tmp_path / "r", 0, 1)
        body = json.loads(path.read_text())
        body.update(changes)
        path.write_text(json.dumps(body))
        assert require_clean([path], 1, "h"), changes
    assert require_clean([receipt(tmp_path / "r", 0, 1)], True, "h")
