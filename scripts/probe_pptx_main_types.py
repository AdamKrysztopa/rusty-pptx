"""Record python-pptx 1.0.2's _is_pptx_package verdict for the four main content types the test
only_the_presentation_and_macro_enabled_main_types_are_pptx in
crates/rusty-pptx-core/src/presentation/tests.rs asserts. Run with the oracle interpreter:
.venv-oracle/bin/python -I <this>
"""

import json
from types import SimpleNamespace

from pptx.api import _is_pptx_package

TYPES = (
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
)


def main() -> None:
    print(
        json.dumps(
            {t: _is_pptx_package(SimpleNamespace(content_type=t)) for t in TYPES},
            indent=2,
        )
    )


main()
