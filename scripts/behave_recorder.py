"""behave formatter that writes one JSON record per executed case, keyed like contracts/behave.json."""

from __future__ import annotations

import json
from pathlib import PurePath

from behave.formatter.base import Formatter
from behave.model import ScenarioOutline


def case_records(feature) -> list[dict]:
    rel = f"features/{PurePath(feature.filename).name}"
    records = []
    for scenario in feature.scenarios:
        if isinstance(scenario, ScenarioOutline):
            for example in scenario.scenarios:
                records.append(
                    _record(f"{rel}:{scenario.line}:{example._row.line}", example)
                )
        else:
            records.append(_record(f"{rel}:{scenario.line}", scenario))
    return records


def _record(case_id: str, scenario) -> dict:
    steps = []
    error = None
    for step in scenario.steps:
        steps.append(
            {"text": f"{step.keyword} {step.name}", "status": step.status.name}
        )
        if error is None and step.error_message:
            error = step.error_message
    return {
        "id": case_id,
        "status": scenario.status.name,
        "steps": steps,
        "error": error,
    }


class Recorder(Formatter):
    name = "recorder"
    description = "Write case outcomes as JSON lines"

    def __init__(self, stream_opener, config):
        super().__init__(stream_opener, config)
        self.stream = self.open()

    def feature(self, feature):
        self._feature = feature

    def eof(self):
        for record in case_records(self._feature):
            self.stream.write(json.dumps(record, sort_keys=True) + "\n")
        self.stream.flush()
