"""Run behave with the overlay installed: `launch.py <pptx|rusty_pptx> [behave args...]`."""

import sys

import overlay


def main(argv):
    overlay.install(argv[0])
    from behave.__main__ import main as behave_main

    return behave_main(argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
