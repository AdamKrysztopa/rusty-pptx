"""DIV-099: the instance dictionaries of ActionSetting and Hyperlink. Each test runs the same call
on python-pptx 1.0.2 and on rusty_pptx."""

from __future__ import annotations

import pptx
import rusty_pptx


def fields(lib):
    prs = lib.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shape = slide.shapes.add_textbox(0, 0, 914400, 914400)
    click = shape.click_action
    return {
        "ActionSetting": sorted(vars(click)),
        "Hyperlink": sorted(vars(click.hyperlink)),
    }


def test_div_099_vars_lacks_the_parent():
    assert fields(pptx) == {
        "ActionSetting": ["_element", "_hover", "_parent"],
        "Hyperlink": ["_element", "_hover", "_parent"],
    }
    assert fields(rusty_pptx) == {
        "ActionSetting": ["_element", "_hover"],
        "Hyperlink": ["_element", "_hover"],
    }


def test_div_099_the_parent_stays_readable():
    prs = rusty_pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shape = slide.shapes.add_textbox(0, 0, 914400, 914400)
    click = shape.click_action
    assert click._parent is shape
    assert click.hyperlink._parent is shape
    assert "_parent" in dir(click)


def test_div_099_a_copied_dictionary_does_not_carry_the_parent():
    outcomes = {}
    for name, lib in (("pptx", pptx), ("rusty_pptx", rusty_pptx)):
        prs = lib.Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        click = slide.shapes.add_textbox(0, 0, 914400, 914400).click_action
        blank = type(click).__new__(type(click))
        vars(blank).update(vars(click))
        try:
            outcomes[name] = type(blank.part).__name__ and "part"
        except AttributeError as exc:
            outcomes[name] = type(exc).__name__
    assert outcomes == {"pptx": "part", "rusty_pptx": "AttributeError"}
