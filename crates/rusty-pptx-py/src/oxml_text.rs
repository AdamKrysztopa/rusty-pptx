//! The hand-written members of `pptx.oxml.text` that take Python arguments or decide with Python
//! semantics (`isinstance`, `in` over an enumeration, truthiness): what core's overrides answer is
//! routed to the engine by `Hand::Engine`.

use pyo3::exceptions::{PyUnicodeEncodeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyFloat, PyInt, PyString, PyTuple};
use rusty_pptx_core::oxml::CLASSES;
use rusty_pptx_core::oxml::engine::{self, Arg, Ret, Target};
use rusty_pptx_core::oxml::schema_generated::BASEOXMLELEMENT;
use rusty_pptx_core::text as core;

use crate::dml::{ecall, ecall1, eget, eset};
use crate::element::{self, Element, generated, generated_py, wrap};
use crate::errors::to_py_err;
use crate::kit;
use crate::oxml_hand::Hand;

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn import<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_RegularTextRun", "text") => Hand::Engine { settable: true },
        ("CT_RegularTextRun", "_escape_ctrl_chars") => {
            Hand::Method("CT_RegularTextRun._escape_ctrl_chars", |_, a, k| {
                escape_ctrl_chars(a, k)
            })
        }
        ("CT_TextBody", "clear_content") => Hand::EngineMethod("CT_TextBody.clear_content"),
        ("CT_TextBody", "unclear_content") => Hand::EngineMethod("CT_TextBody.unclear_content"),
        ("CT_TextBody", "defRPr" | "is_empty") => Hand::Engine { settable: false },
        ("CT_TextBody", "new") => Hand::Method("CT_TextBody.new", |el, a, k| {
            text_body_new(&text_body_class(el.py())?, a, k)
        }),
        ("CT_TextBody", "new_a_txBody") => Hand::Method("CT_TextBody.new_a_txBody", |el, a, k| {
            text_body_new_a(&text_body_class(el.py())?, a, k)
        }),
        ("CT_TextBody", "new_p_txBody") => Hand::Method("CT_TextBody.new_p_txBody", |el, a, k| {
            text_body_new_p(&text_body_class(el.py())?, a, k)
        }),
        ("CT_TextBody", "new_txPr") => Hand::Method("CT_TextBody.new_txPr", |el, a, k| {
            text_body_new_tx_pr(&text_body_class(el.py())?, a, k)
        }),
        ("CT_TextBody", "_a_txBody_tmpl") => {
            Hand::Method("CT_TextBody._a_txBody_tmpl", |el, a, k| {
                a_tx_body_tmpl(&text_body_class(el.py())?, a, k)
            })
        }
        ("CT_TextBody", "_p_txBody_tmpl") => {
            Hand::Method("CT_TextBody._p_txBody_tmpl", |el, a, k| {
                p_tx_body_tmpl(&text_body_class(el.py())?, a, k)
            })
        }
        ("CT_TextBody", "_txBody_tmpl") => Hand::Method("CT_TextBody._txBody_tmpl", |el, a, k| {
            tx_body_tmpl(&text_body_class(el.py())?, a, k)
        }),
        ("CT_TextBodyProperties", "autofit") => Hand::Settable(autofit, set_autofit),
        ("CT_TextCharacterProperties", "_new_gradFill") => {
            Hand::EngineMethod("CT_TextCharacterProperties._new_gradFill")
        }
        ("CT_TextCharacterProperties", "add_hlinkClick") => {
            Hand::Method("CT_TextCharacterProperties.add_hlinkClick", add_hlink_click)
        }
        ("CT_TextField" | "CT_TextLineBreak" | "CT_TextParagraph", "text") => {
            Hand::Engine { settable: false }
        }
        ("CT_TextParagraph", "_new_r") => Hand::EngineMethod("CT_TextParagraph._new_r"),
        ("CT_TextParagraph", "add_br") => Hand::EngineMethod("CT_TextParagraph.add_br"),
        ("CT_TextParagraph", "add_r") => Hand::Method("CT_TextParagraph.add_r", add_r),
        ("CT_TextParagraph", "append_text") => {
            Hand::Method("CT_TextParagraph.append_text", append_text)
        }
        ("CT_TextParagraph", "content_children") => Hand::Prop(content_children),
        ("CT_TextParagraphProperties", "line_spacing") => {
            Hand::Settable(line_spacing, set_line_spacing)
        }
        ("CT_TextParagraphProperties", "space_after" | "space_before") => {
            Hand::Engine { settable: true }
        }
        ("CT_TextSpacing", "set_spcPct") => Hand::Method("CT_TextSpacing.set_spcPct", set_spc_pct),
        ("CT_TextSpacing", "set_spcPts") => Hand::Method("CT_TextSpacing.set_spcPts", set_spc_pts),
        _ => return None,
    })
}

fn text_body_class<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    import(py, "rusty_pptx.oxml.text", "CT_TextBody")
}

// ----------------------------------------------------------------------- run text

/// Apply the same control escapes to a Python string that cannot enter Rust's UTF-8 string.
pub(crate) fn escape_run_text_with_surrogates<'py>(
    text: &Bound<'py, PyString>,
) -> PyResult<Bound<'py, PyString>> {
    let py = text.py();
    let replacements = PyDict::new(py);
    for code in 0u8..0x20 {
        let character = char::from(code).to_string();
        replacements.set_item(code, core::escape_ctrl_chars(&character))?;
    }
    let escaped = py
        .get_type::<PyString>()
        .call_method1("translate", (text, replacements))?
        .cast_into::<PyString>()?;
    if text.as_any().is_exact_instance_of::<PyString>() && text.as_any().eq(escaped.as_any())? {
        return Ok(text.clone());
    }
    Ok(escaped)
}

/// `CT_RegularTextRun._escape_ctrl_chars(s)`.
fn escape_ctrl_chars<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [s] = kit::bind!(
        "pptx.oxml.text.CT_RegularTextRun._escape_ctrl_chars",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let text = s
        .cast::<PyString>()
        .map_err(|_| to_py_err(py, crate::text::pattern_error(&s)))?;
    let utf8 = match text.to_cow() {
        Ok(utf8) => utf8,
        Err(error) if error.is_instance_of::<PyUnicodeEncodeError>(py) => {
            return escape_run_text_with_surrogates(text).map(Bound::into_any);
        }
        Err(error) => return Err(error),
    };
    let escaped = core::escape_ctrl_chars(&utf8);
    if s.is_exact_instance_of::<PyString>() && escaped == utf8.as_ref() {
        return Ok(s);
    }
    Ok(PyString::new(py, &escaped).into_any())
}

#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.text.CT_RegularTextRun._escape_ctrl_chars")]
#[pyo3(name = "_ct_regular_text_run_escape_ctrl_chars", signature = (*args, **kwargs))]
fn ct_regular_text_run_escape_ctrl_chars<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    escape_ctrl_chars(args, kwargs)
}

// ----------------------------------------------------------------------- text body factories

fn parse_template<'py>(cls: &Bound<'py, PyAny>, template: &str) -> PyResult<Bound<'py, PyAny>> {
    let xml = cls.call_method0(template)?;
    element::parse_xml(cls.py(), &xml)
}

fn text_body_new<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.text.CT_TextBody.new", args, kwargs)?;
    parse_template(cls, "_txBody_tmpl")
}

fn text_body_new_a<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.text.CT_TextBody.new_a_txBody", args, kwargs)?;
    parse_template(cls, "_a_txBody_tmpl")
}

fn text_body_new_p<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.text.CT_TextBody.new_p_txBody", args, kwargs)?;
    parse_template(cls, "_p_txBody_tmpl")
}

fn text_body_new_tx_pr<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    kit::bind!("pptx.oxml.text.CT_TextBody.new_txPr", args, kwargs)?;
    element::parse_xml(py, PyString::new(py, &core::tx_pr_xml()).as_any())
}

fn a_tx_body_tmpl<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.text.CT_TextBody._a_txBody_tmpl", args, kwargs)?;
    Ok(PyString::new(cls.py(), core::A_TXBODY_TMPL).into_any())
}

fn p_tx_body_tmpl<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.text.CT_TextBody._p_txBody_tmpl", args, kwargs)?;
    Ok(PyString::new(cls.py(), rusty_pptx_core::shapes::P_TXBODY_TMPL).into_any())
}

fn tx_body_tmpl<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.text.CT_TextBody._txBody_tmpl", args, kwargs)?;
    Ok(PyString::new(cls.py(), rusty_pptx_core::shapes::TXBODY_TMPL).into_any())
}

macro_rules! classmethod_fn {
    ($name:ident, $py_name:literal, $id:literal, $body:ident) => {
        #[guard_macros::guarded]
        #[kit::pyfunction($id)]
        #[pyo3(name = $py_name, signature = (cls, *args, **kwargs))]
        fn $name<'py>(
            cls: &Bound<'py, PyAny>,
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            $body(cls, args, kwargs)
        }
    };
}

classmethod_fn!(
    ct_text_body_new,
    "_ct_text_body_new",
    "pptx.oxml.text.CT_TextBody.new",
    text_body_new
);
classmethod_fn!(
    ct_text_body_new_a_tx_body,
    "_ct_text_body_new_a_tx_body",
    "pptx.oxml.text.CT_TextBody.new_a_txBody",
    text_body_new_a
);
classmethod_fn!(
    ct_text_body_new_p_tx_body,
    "_ct_text_body_new_p_tx_body",
    "pptx.oxml.text.CT_TextBody.new_p_txBody",
    text_body_new_p
);
classmethod_fn!(
    ct_text_body_new_tx_pr,
    "_ct_text_body_new_tx_pr",
    "pptx.oxml.text.CT_TextBody.new_txPr",
    text_body_new_tx_pr
);
classmethod_fn!(
    ct_text_body_a_tx_body_tmpl,
    "_ct_text_body_a_tx_body_tmpl",
    "pptx.oxml.text.CT_TextBody._a_txBody_tmpl",
    a_tx_body_tmpl
);
classmethod_fn!(
    ct_text_body_p_tx_body_tmpl,
    "_ct_text_body_p_tx_body_tmpl",
    "pptx.oxml.text.CT_TextBody._p_txBody_tmpl",
    p_tx_body_tmpl
);
classmethod_fn!(
    ct_text_body_tx_body_tmpl,
    "_ct_text_body_tx_body_tmpl",
    "pptx.oxml.text.CT_TextBody._txBody_tmpl",
    tx_body_tmpl
);

// ----------------------------------------------------------------------- body properties

fn mso_auto_size<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
    import(py, "rusty_pptx.enum.text", "MSO_AUTO_SIZE")
}

/// `CT_TextBodyProperties.autofit`.
fn autofit<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let members = mso_auto_size(py)?;
    for (child, member) in [
        ("noAutofit", "NONE"),
        ("normAutofit", "TEXT_TO_FIT_SHAPE"),
        ("spAutoFit", "SHAPE_TO_FIT_TEXT"),
    ] {
        if !eget(el.as_any(), child)?.is_none() {
            return members.getattr(member);
        }
    }
    Ok(py.None().into_bound(py))
}

/// `CT_TextBodyProperties.autofit = value`.
fn set_autofit(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = el.py();
    let members = mso_auto_size(py)?;
    if !value.is_none() && !members.contains(value)? {
        let shown = py
            .import("builtins")?
            .getattr("format")?
            .call1((value, ""))?;
        let message = PyString::new(py, "").call_method1(
            "join",
            ((
                "only None or a member of the MSO_AUTO_SIZE enumeration can be assigned to CT_TextBodyProperties.autofit, got ",
                shown,
            ),),
        )?;
        return Err(PyValueError::new_err((message.unbind(),)));
    }
    ecall(el.as_any(), "_remove_eg_textAutoFit")?;
    if value.eq(members.getattr("NONE")?)? {
        ecall(el.as_any(), "_add_noAutofit")?;
    } else if value.eq(members.getattr("TEXT_TO_FIT_SHAPE")?)? {
        ecall(el.as_any(), "_add_normAutofit")?;
    } else if value.eq(members.getattr("SHAPE_TO_FIT_TEXT")?)? {
        ecall(el.as_any(), "_add_spAutoFit")?;
    }
    Ok(())
}

// ----------------------------------------------------------------------- run properties

/// `CT_TextCharacterProperties.add_hlinkClick(rId)`.
fn add_hlink_click<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [r_id] = kit::bind!(
        "pptx.oxml.text.CT_TextCharacterProperties.add_hlinkClick",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let hlink_click = ecall(el.as_any(), "get_or_add_hlinkClick")?;
    eset(&hlink_click, "rId", &r_id)?;
    Ok(hlink_click)
}

// ----------------------------------------------------------------------- paragraph

/// `CT_TextParagraph.add_r(text=None)`.
fn add_r<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [text] = kit::bind!("pptx.oxml.text.CT_TextParagraph.add_r", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let r = ecall(el.as_any(), "_add_r")?;
    if let Some(text) = text
        && !text.is_none()
        && text.is_truthy()?
    {
        eset(&r, "text", &text)?;
    }
    Ok(r)
}

/// `CT_TextParagraph.append_text(text)`.
fn append_text<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [text] = kit::bind!("pptx.oxml.text.CT_TextParagraph.append_text", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let text = text
        .cast::<PyString>()
        .map_err(|_| to_py_err(py, crate::text::pattern_error(&text)))?;
    match text.to_cow() {
        Ok(text) => {
            let text = text.into_owned();
            el.get()
                .write(py, move |doc, n| core::append_text(doc, n, &text))?;
        }
        Err(error) if error.is_instance_of::<PyUnicodeEncodeError>(py) => {
            // Split before assigning each run, so a failed segment leaves earlier content intact.
            let pieces = py.import("re")?.call_method1("split", ("\n|\u{b}", text))?;
            for (index, piece) in pieces.try_iter()?.enumerate() {
                let piece = piece?;
                if index > 0 {
                    el.call_method0("add_br")?;
                }
                if piece.is_truthy()? {
                    el.call_method1("add_r", (piece,))?;
                }
            }
        }
        Err(error) => return Err(error),
    }
    Ok(py.None().into_bound(py))
}

/// `CT_TextParagraph.content_children`.
fn content_children<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let nodes = el.get().read(py, core::content_children)?;
    let loc = el.get().loc();
    let items = nodes
        .into_iter()
        .map(|n| wrap(py, &loc, n))
        .collect::<PyResult<Vec<_>>>()?;
    Ok(PyTuple::new(py, items)?.into_any())
}

// ----------------------------------------------------------------------- spacing

/// `CT_TextParagraphProperties.line_spacing`.
fn line_spacing<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    crate::oxml_shapes::engine_call(el, "line_spacing")
}

/// `CT_TextParagraphProperties.line_spacing = value`.
fn set_line_spacing(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = el.py();
    ecall(el.as_any(), "_remove_lnSpc")?;
    if value.is_none() {
        return Ok(());
    }
    let length = crate::values::length_class(py, crate::values::LengthCls::Length)?;
    let setter = if value.is_instance(length.as_any())? {
        "set_spcPts"
    } else {
        "set_spcPct"
    };
    let ln_spc = ecall(el.as_any(), "_add_lnSpc")?;
    ln_spc.call_method1(setter, (value,))?;
    Ok(())
}

fn spacing_setter<'py>(
    el: &Bound<'py, Element>,
    member: &'static str,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    if value.is_exact_instance_of::<PyFloat>() || value.is_exact_instance_of::<PyInt>() {
        ecall1(el.as_any(), member, value)?;
        return Ok(py.None().into_bound(py));
    }
    let (loc, child) = el.get().write_at(py, move |doc, node| {
        let target = engine::class_of(doc, node)?.and_then(|class| engine::resolve(class, member));
        let result = match target {
            Some(Target::Hand { class, .. }) if CLASSES[class].name == "CT_TextSpacing" => {
                Ret::Node(core::spacing_value_child(
                    doc,
                    node,
                    member == "set_spcPts",
                )?)
            }
            _ => engine::call(doc, node, BASEOXMLELEMENT, member, Arg::None)?,
        };
        generated(doc, result)
    })?;
    // The setter can ask for text after creating its child. Resolve that request
    // outside the write lock without repeating the removal or insertion.
    let child = generated_py(py, loc, child)?;
    eset(&child, "val", value)?;
    Ok(py.None().into_bound(py))
}

fn set_spc_pct<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [value] = kit::bind!("pptx.oxml.text.CT_TextSpacing.set_spcPct", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    spacing_setter(el, "set_spcPct", &value)
}

fn set_spc_pts<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [value] = kit::bind!("pptx.oxml.text.CT_TextSpacing.set_spcPts", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    spacing_setter(el, "set_spcPts", &value)
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function_as(
        m,
        "_ct_regular_text_run_escape_ctrl_chars",
        ct_regular_text_run_escape_ctrl_chars_kit,
    )?;
    kit::register_function_as(m, "_ct_text_body_new", ct_text_body_new_kit)?;
    kit::register_function_as(
        m,
        "_ct_text_body_new_a_tx_body",
        ct_text_body_new_a_tx_body_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_text_body_new_p_tx_body",
        ct_text_body_new_p_tx_body_kit,
    )?;
    kit::register_function_as(m, "_ct_text_body_new_tx_pr", ct_text_body_new_tx_pr_kit)?;
    kit::register_function_as(
        m,
        "_ct_text_body_a_tx_body_tmpl",
        ct_text_body_a_tx_body_tmpl_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_text_body_p_tx_body_tmpl",
        ct_text_body_p_tx_body_tmpl_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_text_body_tx_body_tmpl",
        ct_text_body_tx_body_tmpl_kit,
    )?;
    Ok(())
}
