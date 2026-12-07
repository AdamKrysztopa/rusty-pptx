//! `pptx.action`: ActionSetting and Hyperlink, the click and hover behaviours of a shape. State
//! lives in the instance `__dict__` under upstream's attribute names and each member performs the
//! steps upstream performs, so a stand-in element or part reaches the error upstream reaches.

use pyo3::exceptions::{PyAssertionError, PyNameError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PySuper, PyTuple, PyType};

use crate::dml::{ecall, eget, eset};
use crate::kit;
use crate::shapes::Subshape;
use crate::shared::plain_name;
use crate::slide::ours;

fn import<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

fn pp_action<'py>(py: Python<'py>, member: &str) -> PyResult<Bound<'py, PyAny>> {
    import(py, "rusty_pptx.enum.action", "PP_ACTION")?.getattr(member)
}

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

/// `assert condition`, which `python -O` skips.
fn assert_that(py: Python<'_>, condition: impl FnOnce() -> PyResult<bool>) -> PyResult<()> {
    let optimized = py
        .import("sys")?
        .getattr("flags")?
        .getattr("optimize")?
        .extract::<i32>()?
        > 0;
    if optimized || condition()? {
        Ok(())
    } else {
        Err(PyAssertionError::new_err(()))
    }
}

/// The `assert isinstance(self._element, CT_NonVisualDrawingProps)` of a hover action: upstream
/// imports that class only for type checking, so evaluating it raises `NameError` whatever the
/// element is, and `python -O` skips the whole statement.
fn hover_assertion(py: Python<'_>) -> PyResult<()> {
    let optimized = py
        .import("sys")?
        .getattr("flags")?
        .getattr("optimize")?
        .extract::<i32>()?
        > 0;
    if optimized {
        return Ok(());
    }
    let name = "CT_NonVisualDrawingProps";
    let err = PyNameError::new_err(format!("name '{name}' is not defined"));
    if py.version_info() >= (3, 10) {
        err.value(py).setattr("name", name)?;
    }
    Err(err)
}

/// The `a:hlinkClick` or `a:hlinkHover` element of `slf`: `hover` picks the second.
fn hlink_of<'py>(slf: &Bound<'py, PyAny>, assert_c_nv_pr: bool) -> PyResult<Bound<'py, PyAny>> {
    let hover = slf.getattr("_hover")?.is_truthy()?;
    let element = slf.getattr("_element")?;
    if hover {
        if assert_c_nv_pr {
            hover_assertion(slf.py())?;
        }
        return eget(&element, "hlinkHover");
    }
    eget(&element, "hlinkClick")
}

/// `self._element.remove(hlink)` after dropping the relationship `hlink.rId` names.
fn drop_hlink(slf: &Bound<'_, PyAny>, hlink: &Bound<'_, PyAny>) -> PyResult<()> {
    let r_id = eget(hlink, "rId")?;
    if r_id.is_truthy()? {
        slf.getattr("part")?.call_method1("drop_rel", (r_id,))?;
    }
    slf.getattr("_element")?.call_method1("remove", (hlink,))?;
    Ok(())
}

/// `copy.copy(slf)` as the default protocol does for a Python object: a new instance of the same
/// class holding the same attribute values, `_parent` included.
fn shallow_copy<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let class = slf.get_type();
    let twin = class.call_method1("__new__", (&class,))?;
    match slf.getattr("_parent") {
        Ok(parent) => twin.setattr("_parent", parent)?,
        Err(e) if e.is_instance_of::<pyo3::exceptions::PyAttributeError>(slf.py()) => {}
        Err(e) => return Err(e),
    }
    twin.getattr("__dict__")?
        .call_method1("update", (slf.getattr("__dict__")?,))?;
    Ok(twin)
}

fn init_xpr<'py>(
    slf: &Bound<'py, PyAny>,
    class: &Bound<'py, PyType>,
    given: Vec<Option<Bound<'py, PyAny>>>,
) -> PyResult<()> {
    let py = slf.py();
    let mut given = given.into_iter();
    let (Some(x_pr), Some(parent), hover) = (
        given.next().flatten(),
        given.next().flatten(),
        given.next().flatten(),
    ) else {
        return Err(wrong_count());
    };
    if slf.get_type().is(class) {
        slf.setattr("_parent", parent)?;
    } else {
        PySuper::new(class, slf)?.call_method1("__init__", (parent,))?;
    }
    slf.setattr("_element", x_pr)?;
    match hover {
        Some(hover) => slf.setattr("_hover", hover),
        None => slf.setattr("_hover", false.into_pyobject(py)?),
    }
}

// ------------------------------------------------------------------------------ ActionSetting

/// Properties specifying how a shape or run reacts to mouse actions.
#[kit::pyclass(
    name = "ActionSetting",
    module = "rusty_pptx.action",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ActionSetting;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.action.ActionSetting", gc)]
impl ActionSetting {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(ActionSetting)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        init_xpr(
            slf.as_any(),
            &slf.py().get_type::<Self>(),
            kit::bind!("pptx.action.ActionSetting.__init__", args, kwargs)?,
        )
    }

    fn __copy__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        shallow_copy(slf.as_any())
    }

    /// Member of :ref:`PpActionType` enumeration, such as `PP_ACTION.HYPERLINK`.
    ///
    /// The returned member indicates the type of action that will result when the specified shape
    /// or text is clicked or the mouse pointer is positioned over the shape during a slide show.
    ///
    /// If there is no click-action or the click-action value is not recognized (is not one of the
    /// official `MsoPpAction` values) then `PP_ACTION.NONE` is returned.
    #[getter]
    fn action<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let hlink = slf.getattr("_hlink")?;
        if hlink.is_none() {
            return pp_action(py, "NONE");
        }
        let action_verb = hlink.getattr("action_verb")?;
        if action_verb.eq(PyString::new(py, "hlinkshowjump"))? {
            let relative_target = hlink.getattr("action_fields")?.get_item("jump")?;
            let table = PyDict::new(py);
            for (key, member) in [
                ("firstslide", "FIRST_SLIDE"),
                ("lastslide", "LAST_SLIDE"),
                ("lastslideviewed", "LAST_SLIDE_VIEWED"),
                ("nextslide", "NEXT_SLIDE"),
                ("previousslide", "PREVIOUS_SLIDE"),
                ("endshow", "END_SHOW"),
            ] {
                table.set_item(key, pp_action(py, member)?)?;
            }
            return match table.get_item(&relative_target)? {
                Some(found) => Ok(found),
                None => Err(crate::key_error(&relative_target)),
            };
        }
        let table = PyDict::new(py);
        table.set_item(py.None(), pp_action(py, "HYPERLINK")?)?;
        for (key, member) in [
            ("hlinksldjump", "NAMED_SLIDE"),
            ("hlinkpres", "PLAY"),
            ("hlinkfile", "OPEN_FILE"),
            ("customshow", "NAMED_SLIDE_SHOW"),
            ("ole", "OLE_VERB"),
            ("macro", "RUN_MACRO"),
            ("program", "RUN_PROGRAM"),
        ] {
            table.set_item(key, pp_action(py, member)?)?;
        }
        match table.get_item(&action_verb)? {
            Some(found) => Ok(found),
            None => pp_action(py, "NONE"),
        }
    }

    /// The slide in this presentation that is the target of the slide jump action in this shape.
    ///
    /// Slide jump actions include `PP_ACTION.FIRST_SLIDE`, `LAST_SLIDE`, `NEXT_SLIDE`,
    /// `PREVIOUS_SLIDE`, and `NAMED_SLIDE`. Returns |None| for all other actions. Assigning
    /// |None| removes any slide jump action.
    #[getter]
    fn target_slide<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let slf = slf.as_any();
        let jumps = PyTuple::new(
            py,
            [
                pp_action(py, "FIRST_SLIDE")?,
                pp_action(py, "LAST_SLIDE")?,
                pp_action(py, "NEXT_SLIDE")?,
                pp_action(py, "PREVIOUS_SLIDE")?,
                pp_action(py, "NAMED_SLIDE")?,
            ],
        )?;
        if !jumps.contains(slf.getattr("action")?)? {
            return Ok(py.None().into_bound(py));
        }
        if slf.getattr("action")?.eq(pp_action(py, "FIRST_SLIDE")?)? {
            return slf.getattr("_slides")?.get_item(0);
        }
        if slf.getattr("action")?.eq(pp_action(py, "LAST_SLIDE")?)? {
            return slf.getattr("_slides")?.get_item(-1);
        }
        if slf.getattr("action")?.eq(pp_action(py, "NEXT_SLIDE")?)? {
            let next = slf.getattr("_slide_index")?.add(1)?;
            if next.ge(slf.getattr("_slides")?.len()?)? {
                return Err(PyValueError::new_err("no next slide"));
            }
            return slf.getattr("_slides")?.get_item(next);
        }
        if slf
            .getattr("action")?
            .eq(pp_action(py, "PREVIOUS_SLIDE")?)?
        {
            let prev = slf.getattr("_slide_index")?.sub(1)?;
            if prev.lt(0)? {
                return Err(PyValueError::new_err("no previous slide"));
            }
            return slf.getattr("_slides")?.get_item(prev);
        }
        if slf.getattr("action")?.eq(pp_action(py, "NAMED_SLIDE")?)? {
            assert_that(py, || Ok(!slf.getattr("_hlink")?.is_none()))?;
            let r_id = eget(&slf.getattr("_hlink")?, "rId")?;
            let slide_part = slf.getattr("part")?.call_method1("related_part", (r_id,))?;
            return slide_part.getattr("slide");
        }
        Ok(py.None().into_bound(py))
    }

    #[setter(target_slide)]
    fn set_target_slide(slf: &Bound<'_, Self>, slide: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        slf.call_method0("_clear_click_action")?;
        if slide.is_none() {
            return Ok(());
        }
        let hlink = ecall(&slf.getattr("_element")?, "get_or_add_hlinkClick")?;
        eset(
            &hlink,
            "action",
            PyString::new(py, "ppaction://hlinksldjump").as_any(),
        )?;
        let slide_type =
            import(py, "rusty_pptx.opc.constants", "RELATIONSHIP_TYPE")?.getattr("SLIDE")?;
        let r_id = slf
            .getattr("part")?
            .call_method1("relate_to", (slide.getattr("part")?, slide_type))?;
        eset(&hlink, "rId", &r_id)
    }

    /// Remove any existing click action.
    fn _clear_click_action(slf: &Bound<'_, Self>) -> PyResult<()> {
        let hlink = slf.getattr("_hlink")?;
        if hlink.is_none() {
            return Ok(());
        }
        drop_hlink(slf.as_any(), &hlink)
    }

    /// Reference to the `a:hlinkClick` or `a:hlinkHover` element for this click action.
    ///
    /// Returns |None| if the element is not present.
    #[getter]
    fn _hlink<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        hlink_of(slf.as_any(), true)
    }
}

/// A |Hyperlink| object representing the hyperlink action defined on this click or hover mouse
/// event. A |Hyperlink| object is always returned, even if no hyperlink or other click action is
/// defined.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.action.ActionSetting.hyperlink")]
fn action_setting_hyperlink<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    import(slf.py(), "rusty_pptx.action", "Hyperlink")?.call1((
        slf.getattr("_element")?,
        slf.getattr("_parent")?,
        slf.getattr("_hover")?,
    ))
}

/// Reference to the slide containing the shape having this click action.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.action.ActionSetting._slide")]
fn action_setting_slide<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("part")?.getattr("slide")
}

/// Position in the slide collection of the slide containing the shape having this click action.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.action.ActionSetting._slide_index")]
fn action_setting_slide_index<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("_slides")?
        .call_method1("index", (slf.getattr("_slide")?,))
}

/// Reference to the slide collection for this presentation.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.action.ActionSetting._slides")]
fn action_setting_slides<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("part")?
        .getattr("package")?
        .getattr("presentation_part")?
        .getattr("presentation")?
        .getattr("slides")
}

// ---------------------------------------------------------------------------------- Hyperlink

/// Represents a hyperlink action on a shape or text run.
#[kit::pyclass(
    name = "Hyperlink",
    module = "rusty_pptx.action",
    extends = Subshape,
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct Hyperlink;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.action.Hyperlink", gc)]
impl Hyperlink {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(Subshape::blank()).add_subclass(Hyperlink)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        init_xpr(
            slf.as_any(),
            &slf.py().get_type::<Self>(),
            kit::bind!("pptx.action.Hyperlink.__init__", args, kwargs)?,
        )
    }

    fn __copy__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        shallow_copy(slf.as_any())
    }

    /// Read/write. The URL of the hyperlink.
    ///
    /// URL can be on http, https, mailto, or file scheme; others may work. Returns |None| if no
    /// hyperlink is defined, including when another action such as `RUN_MACRO` is defined on the
    /// object. Assigning |None| removes any action defined on the object, whether it is a hyperlink
    /// action or not.
    #[getter]
    fn address<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let hlink = slf.getattr("_hlink")?;
        if hlink.is_none() {
            return Ok(py.None().into_bound(py));
        }
        let r_id = eget(&hlink, "rId")?;
        if !r_id.is_truthy()? {
            return Ok(py.None().into_bound(py));
        }
        slf.getattr("part")?.call_method1("target_ref", (r_id,))
    }

    #[setter(address)]
    fn set_address(slf: &Bound<'_, Self>, url: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        slf.call_method0("_remove_hlink")?;
        if url.is_truthy()? {
            let relationship_type = import(py, "rusty_pptx.opc.constants", "RELATIONSHIP_TYPE")?
                .getattr("HYPERLINK")?;
            let kwargs = PyDict::new(py);
            kwargs.set_item("is_external", true)?;
            let r_id = slf.getattr("part")?.call_method(
                "relate_to",
                (url, relationship_type),
                Some(&kwargs),
            )?;
            let hlink = slf.call_method0("_get_or_add_hlink")?;
            eset(&hlink, "rId", &r_id)?;
        }
        Ok(())
    }

    /// Get the `a:hlinkClick` or `a:hlinkHover` element for the Hyperlink object.
    ///
    /// The actual element depends on the value of `self._hover`. Create the element if not
    /// present.
    fn _get_or_add_hlink<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let element = slf.getattr("_element")?;
        if slf.getattr("_hover")?.is_truthy()? {
            return ecall(&element, "get_or_add_hlinkHover");
        }
        ecall(&element, "get_or_add_hlinkClick")
    }

    /// Reference to the `a:hlinkClick` or `h:hlinkHover` element for this click action.
    ///
    /// Returns |None| if the element is not present.
    #[getter]
    fn _hlink<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        hlink_of(slf.as_any(), false)
    }

    /// Remove the a:hlinkClick or a:hlinkHover element.
    ///
    /// Also drops any relationship it might have.
    fn _remove_hlink(slf: &Bound<'_, Self>) -> PyResult<()> {
        let hlink = slf.getattr("_hlink")?;
        if hlink.is_none() {
            return Ok(());
        }
        drop_hlink(slf.as_any(), &hlink)
    }
}

// ----------------------------------------------------------------------------- click_action

/// |ActionSetting| instance providing access to click behaviors.
///
/// Click behaviors are hyperlink-like behaviors including jumping to a hyperlink (web page) or to
/// another slide in the presentation. The click action is that defined on the overall shape, not a
/// run of text within the shape. An |ActionSetting| object is always returned, even when no click
/// behavior is defined on the shape.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.base.BaseShape.click_action")]
fn base_shape_click_action<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    let element = slf.getattr("_element")?;
    let c_nv_pr = match ours(&element) {
        Some(el) => {
            let node = el.get().read(py, rusty_pptx_core::shapes::c_nv_pr)?;
            crate::element::wrap(py, &el.get().loc(), node)?
        }
        None => element.getattr("_nvXxPr")?.getattr("cNvPr")?,
    };
    import(py, "rusty_pptx.action", "ActionSetting")?.call1((c_nv_pr, slf))
}

/// Unconditionally raises `TypeError`.
///
/// A group shape cannot have a click action or hover action.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.shapes.group.GroupShape.click_action")]
fn group_shape_click_action<'py>(_slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    Err(PyTypeError::new_err(
        "a group shape cannot have a click action",
    ))
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<ActionSetting>(m)?;
    kit::register::<Hyperlink>(m)?;
    plain_name(&py.get_type::<ActionSetting>())?;
    plain_name(&py.get_type::<Hyperlink>())?;
    kit::register_function_as(m, "_action_setting_hyperlink", action_setting_hyperlink_kit)?;
    kit::register_function_as(m, "_action_setting_slide", action_setting_slide_kit)?;
    kit::register_function_as(
        m,
        "_action_setting_slide_index",
        action_setting_slide_index_kit,
    )?;
    kit::register_function_as(m, "_action_setting_slides", action_setting_slides_kit)?;
    kit::register_function_as(m, "_base_shape_click_action", base_shape_click_action_kit)?;
    kit::register_function_as(m, "_group_shape_click_action", group_shape_click_action_kit)?;
    Ok(())
}
