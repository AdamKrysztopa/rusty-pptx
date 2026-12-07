"""The known-finding filter passes exactly what a finding explains: synthetic outcomes and a
synthetic finding through `Runner.check`, no library and no worker."""

from __future__ import annotations

import pytest

from tests.oracle import outcome
from tests.stateful import known
from tests.stateful.machine import Counterexample, Runner


def returned(label: str, text: str | None) -> dict:
    value = {"t": "none"} if text is None else {"t": "str", "v": text}
    return {"label": label, "value": value}


def raised(label: str, message: str) -> dict:
    return {
        "label": label,
        "raised": {
            "t": "exc",
            "type": "builtins.ValueError",
            "name": "ValueError",
            "foreign": False,
            "mro": [
                f"builtins.{name}"
                for name in ("ValueError", "Exception", "BaseException", "object")
            ],
            "builtin_bases": ["ValueError", "Exception", "BaseException", "object"],
            "args": [{"t": "str", "v": message}],
            "msg": message,
            "cause": None,
        },
    }


def check(steps: list, oracle: list, candidate: list, saved=(b"same", b"same")) -> dict:
    """`Runner.check` on the two traces; the findings it counted, or `Counterexample`."""
    sides = [
        outcome.Outcome(results=results, artifacts={"out/step001.pptx": data})
        for results, data in zip((oracle, candidate), saved)
    ]
    runner = Runner(None, None)
    runner.run = lambda programs: [tuple(sides)]
    runner.check({"deck": "rich", "steps": steps})
    return runner.known_hits


NAMED = ["oxml", "set_attribute", {"name": "mc:Ignorable", "value": "v"}]
LATER = ["slides", "core_text", {"name": "title", "value": "good", "repeat": 1}]


def traces() -> tuple[list, list]:
    label = "1:oxml.set_attribute:set"
    return [raised(label, "one wording")], [raised(label, "another wording")]


@pytest.fixture(autouse=True)
def finding(monkeypatch):
    """A finding that explains the one pair `traces` makes."""
    ((left,), (right,)) = traces()

    def explains(steps: list, oracle: dict, candidate: dict) -> bool:
        return oracle == left and candidate == right

    monkeypatch.setattr(known, "FINDINGS", (known.Finding("synthetic", explains),))


def test_a_known_finding_passes_its_own_difference():
    assert check([NAMED], *traces()) == {"synthetic": 1}


def test_a_difference_no_finding_explains_is_reported():
    oracle, candidate = traces()
    candidate[0] = raised("1:oxml.set_attribute:set", "boom")
    with pytest.raises(Counterexample, match="boom"):
        check([NAMED], oracle, candidate)


def test_a_known_finding_does_not_cover_a_later_value():
    oracle, candidate = traces()
    oracle.append(returned("2:slides.core_text:get", "good"))
    candidate.append(returned("2:slides.core_text:get", "CORRUPTED"))
    with pytest.raises(Counterexample, match="CORRUPTED"):
        check([NAMED, LATER], oracle, candidate)


def test_a_known_finding_does_not_cover_a_saved_package():
    with pytest.raises(Counterexample, match="file out/step001.pptx"):
        check([NAMED], *traces(), saved=(b"saved A", b"CORRUPTED"))


@pytest.mark.parametrize("status", ["crash", "timeout", "memory"])
def test_a_known_finding_never_covers_a_dead_candidate(status):
    oracle, candidate = traces()
    sides = (
        outcome.Outcome(results=oracle),
        outcome.Outcome(results=candidate, status=status),
    )
    runner = Runner(None, None)
    runner.run = lambda programs: [sides]
    with pytest.raises(Counterexample, match=f"candidate run {status}"):
        runner.check({"deck": "rich", "steps": [NAMED]})


def test_a_difference_the_comparator_ignores_does_not_hide_a_known_finding():
    def foreign(words: str) -> dict:
        record = raised("1:oxml.set_attribute:parse", words)
        record["raised"]["foreign"] = True
        return record

    oracle, candidate = traces()
    oracle.insert(0, foreign("lxml words it one way"))
    candidate.insert(0, foreign("and the candidate another"))
    assert check([NAMED], oracle, candidate) == {"synthetic": 1}
