//! The members upstream writes by hand on the slide XML classes (`CT_SlideIdList`, `CT_Slide`,
//! `CT_CommonSlideData`, `CT_TimeNodeList` and the `spTree` of every slide-like root), as an element
//! answers for them. `element.rs` serves the generated members; these are ported
//! one by one, with upstream's argument and error behaviour.

use crate::kit;
use pyo3::exceptions::PyStopIteration;
use pyo3::prelude::*;
use pyo3::types::{PyDict, PyTuple};
use rusty_pptx_core::slide as core;

use crate::convert::{percent_format, validate_string};
use crate::element::{self, Element, wrap};
use crate::kit::args::bind_required;
use crate::kit::text::int_to_py;

type Getter = for<'py> fn(&Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>>;
type Setter = for<'py> fn(&Bound<'py, Element>, &Bound<'py, PyAny>) -> PyResult<()>;
pub(crate) type Caller = for<'py> fn(
    &Bound<'py, Element>,
    &Bound<'py, PyTuple>,
    Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>>;

#[derive(Clone, Copy)]
pub(crate) enum Hand {
    Prop(Getter),
    /// A property with a getter and a setter written here.
    Settable(Getter, Setter),
    Method(&'static str, Caller),
    /// A property core's overrides answer through the engine; `settable` when upstream gave it a
    /// setter.
    Engine {
        settable: bool,
    },
    /// A method without arguments that core's overrides run through the engine, named
    /// `Class.member`.
    EngineMethod(&'static str),
}

const SLIDE_ROOTS: [&str; 5] = [
    "CT_Slide",
    "CT_SlideLayout",
    "CT_SlideMaster",
    "CT_NotesSlide",
    "CT_NotesMaster",
];

/// The hand-written member `name` of element class `class` (or the first base that has one), if
/// upstream has one there.
pub(crate) fn lookup(class: &str, name: &str) -> Option<Hand> {
    match rusty_pptx_core::oxml::class_by_name(class) {
        Some(i) => rusty_pptx_core::oxml::CLASSES[i]
            .mro
            .iter()
            .find_map(|&k| lookup_own(rusty_pptx_core::oxml::CLASSES[k].name, name)),
        None => lookup_own(class, name),
    }
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    if let Some(found) = crate::oxml_shapes::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_paths::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::dml::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_text::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_table::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_chart_axis::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_chart_chart::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_chart_datalabel::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_chart_marker::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_chart_series::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_chart_title::lookup_own(class, name) {
        return Some(found);
    }
    if let Some(found) = crate::oxml_coreprops::lookup_own(class, name) {
        return Some(found);
    }
    Some(match (class, name) {
        ("CT_SlideIdList", "_next_id") => Hand::Prop(next_id),
        ("CT_SlideIdList", "add_sldId") => Hand::Method("CT_SlideIdList.add_sldId", add_sld_id),
        ("CT_Slide", "bg") => Hand::Prop(slide_bg),
        ("CT_Slide", "_childTnLst") => Hand::Prop(child_tn_lst),
        ("CT_Slide", "get_or_add_childTnLst") => {
            Hand::Method("CT_Slide.get_or_add_childTnLst", get_or_add_child_tn_lst)
        }
        ("CT_Slide", "_add_childTnLst") => {
            Hand::Method("CT_Slide._add_childTnLst", add_child_tn_lst)
        }
        ("CT_CommonSlideData", "get_or_add_bgPr") => {
            Hand::Method("CT_CommonSlideData.get_or_add_bgPr", get_or_add_bg_pr)
        }
        ("CT_CommonSlideData", "_change_to_noFill_bg") => Hand::Method(
            "CT_CommonSlideData._change_to_noFill_bg",
            change_to_no_fill_bg,
        ),
        ("CT_Hyperlink", "action_verb") => Hand::Prop(hyperlink_action_verb),
        ("CT_Hyperlink", "action_fields") => Hand::Prop(hyperlink_action_fields),
        ("CT_NotesMaster", "new_default") => {
            Hand::Method("CT_NotesMaster.new_default", |el, args, kwargs| {
                let cls = el.py().None().into_bound(el.py());
                crate::oxml_slide::ct_notes_master_new_default(&cls, args, kwargs)
            })
        }
        ("CT_NotesSlide", "new") => Hand::Method("CT_NotesSlide.new", |el, args, kwargs| {
            let cls = el.py().None().into_bound(el.py());
            crate::oxml_slide::ct_notes_slide_new(&cls, args, kwargs)
        }),
        ("CT_TimeNodeList", "_next_cTn_id") => Hand::Prop(next_c_tn_id),
        ("CT_TimeNodeList", "add_video") => Hand::Method("CT_TimeNodeList.add_video", add_video),
        (c, "spTree") if SLIDE_ROOTS.contains(&c) => Hand::Prop(sp_tree),
        _ => return None,
    })
}

/// A hand-written method of an element, as `getattr` returns it.
#[kit::pyclass(name = "_HandMethod", module = "rusty_pptx.oxml.xmlchemy", frozen)]
pub(crate) struct HandMethod {
    element: Py<Element>,
    #[gc(skip)]
    qualified: &'static str,
    #[gc(skip)]
    call: Option<kit::gc::NativeFn<Caller>>,
}

impl HandMethod {
    pub(crate) fn new(element: Py<Element>, qualified: &'static str, call: Caller) -> HandMethod {
        HandMethod {
            element,
            qualified,
            call: Some(kit::gc::NativeFn(call)),
        }
    }

    /// A method the engine runs; its name is the part of `qualified` after the last dot.
    pub(crate) fn engine(element: Py<Element>, qualified: &'static str) -> HandMethod {
        HandMethod {
            element,
            qualified,
            call: None,
        }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl HandMethod {
    #[pyo3(signature = (*args, **kwargs))]
    fn __call__<'py>(
        &self,
        py: Python<'py>,
        args: &Bound<'py, PyTuple>,
        kwargs: Option<&Bound<'py, PyDict>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        match self.call {
            Some(kit::gc::NativeFn(call)) => call(self.element.bind(py), args, kwargs),
            None => {
                bind_required(self.qualified, &[], args, kwargs)?;
                let member = self.qualified.rsplit('.').next().unwrap_or(self.qualified);
                crate::oxml_shapes::engine_call(self.element.bind(py), member)
            }
        }
    }

    #[getter]
    fn __qualname__(&self) -> &'static str {
        self.qualified
    }
}

/// A hand-written property of a class, as the class has it: a read, a write or a refusal of one.
#[kit::pyclass(name = "_HandProperty", module = "rusty_pptx.oxml.xmlchemy", frozen)]
pub(crate) struct HandProperty {
    #[gc(skip)]
    name: &'static str,
    #[gc(skip)]
    hand: Hand,
}

impl HandProperty {
    pub(crate) fn new(name: &'static str, hand: Hand) -> HandProperty {
        HandProperty { name, hand }
    }
}

fn element_of<'py>(instance: &Bound<'py, PyAny>) -> PyResult<Bound<'py, Element>> {
    Ok(instance.clone().cast_into::<Element>()?)
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl HandProperty {
    fn __get__(
        slf: &Bound<'_, Self>,
        instance: Option<&Bound<'_, PyAny>>,
        _owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let Some(instance) = instance.filter(|i| !i.is_none()) else {
            return Ok(slf.clone().into_any().unbind());
        };
        let _reentry =
            crate::kit::recursion::Reentry::enter_form(py, crate::kit::recursion::Form::Accessor)?;
        let el = element_of(instance)?;
        let me = slf.get();
        Ok(match me.hand {
            Hand::Prop(get) | Hand::Settable(get, _) => get(&el)?,
            _ => crate::oxml_shapes::engine_call(&el, me.name)?,
        }
        .unbind())
    }

    fn __set__(
        slf: &Bound<'_, Self>,
        instance: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let el = element_of(instance)?;
        let me = slf.get();
        match me.hand {
            Hand::Settable(_, set) => set(&el, value),
            Hand::Engine { settable: true } => crate::oxml_shapes::engine_set(&el, me.name, value),
            _ => Err(crate::slide::read_only_named(
                py,
                &instance.get_type().name()?.to_cow()?,
                me.name,
            )),
        }
    }

    fn __delete__(slf: &Bound<'_, Self>, instance: &Bound<'_, PyAny>) -> PyResult<()> {
        Err(crate::errors::no_property_deleter(
            slf.py(),
            &instance.get_type().name()?.to_cow()?,
            slf.get().name,
        ))
    }
}

/// A hand-written method of a class, which binds to an element as a function does.
#[kit::pyclass(name = "_HandFunction", module = "rusty_pptx.oxml.xmlchemy", frozen)]
pub(crate) struct HandFunction {
    #[gc(skip)]
    hand: Hand,
}

impl HandFunction {
    pub(crate) fn new(hand: Hand) -> HandFunction {
        HandFunction { hand }
    }
}

#[guard_macros::guarded_methods]
#[kit::pymethods]
impl HandFunction {
    fn __get__(
        slf: &Bound<'_, Self>,
        instance: Option<&Bound<'_, PyAny>>,
        _owner: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let py = slf.py();
        let Some(instance) = instance.filter(|i| !i.is_none()) else {
            return Ok(slf.clone().into_any().unbind());
        };
        let element = element_of(instance)?.unbind();
        let bound = match slf.get().hand {
            Hand::Method(qualified, call) => HandMethod::new(element, qualified, call),
            Hand::EngineMethod(qualified) => HandMethod::engine(element, qualified),
            _ => unreachable!("a function is installed for a method"),
        };
        Ok(kit::new(py, bound)?.into_any().unbind())
    }

    /// `Class.method(element, ..)`.
    #[pyo3(signature = (element, *args, **kwargs))]
    fn __call__(
        slf: &Bound<'_, Self>,
        element: &Bound<'_, PyAny>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<Py<PyAny>> {
        let bound = Self::__get__(slf, Some(element), None)?;
        Ok(bound.bind(slf.py()).call(args, kwargs)?.unbind())
    }
}

fn no_args<'py>(
    what: &str,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<()> {
    bind_required(what, &[], args, kwargs).map(drop)
}

fn node_or_none<'py>(
    el: &Bound<'py, Element>,
    found: Option<rusty_pptx_core::xml::NodeId>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    match found {
        Some(n) => wrap(py, &el.get().loc(), n),
        None => Ok(py.None().into_bound(py)),
    }
}

/// The `action` attribute of an `a:hlinkClick` or `a:hlinkHover` as text, `None` when absent.
fn hyperlink_action(el: &Bound<'_, Element>) -> PyResult<Option<String>> {
    let url = crate::dml::eget(el.as_any(), "action")?;
    if url.is_none() {
        return Ok(None);
    }
    url.extract::<String>().map(Some)
}

/// `CT_Hyperlink.action_verb`: the host portion of the `ppaction://` URL, or |None|.
fn hyperlink_action_verb<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    match hyperlink_action(el)? {
        Some(url) => Ok(pyo3::types::PyString::new(
            py,
            &rusty_pptx_core::action::action_verb(&url),
        )
        .into_any()),
        None => Ok(py.None().into_bound(py)),
    }
}

/// `CT_Hyperlink.action_fields`: the query portion of the `ppaction://` URL as a dict.
fn hyperlink_action_fields<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let pairs = hyperlink_action(el)?
        .and_then(|url| rusty_pptx_core::action::action_pairs(&url))
        .unwrap_or_default();
    let list = pyo3::types::PyList::empty(py);
    for pair in pairs {
        list.append(pyo3::types::PyList::new(py, pair)?)?;
    }
    py.get_type::<PyDict>().call1((list,))
}

fn next_id<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    match el.get().read(py, core::next_slide_id)? {
        Some(id) => Ok(id.into_pyobject(py)?.into_any()),
        None => Err(PyStopIteration::new_err(())),
    }
}

/// `CT_SlideIdList.add_sldId(rId)`; the new id is worked out before `rId` is looked at.
pub(crate) fn add_sld_id<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [r_id] = bind_required("CT_SlideIdList.add_sldId", &["rId"], args, kwargs)?
        .try_into()
        .map_err(|_| pyo3::exceptions::PyTypeError::new_err("argument binding failed"))?;
    next_id(el)?;
    let text = validate_string(&r_id)?.to_cow()?.into_owned();
    let node = el.get().write(py, move |doc, n| {
        let id = core::next_slide_id(doc, n)?.ok_or_else(|| {
            rusty_pptx_core::error::Error::Runtime("slide id list changed".to_owned())
        })?;
        core::add_sld_id(doc, n, id, &text)
    })?;
    wrap(py, &el.get().loc(), node)
}

fn slide_bg<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let found = el.get().read(el.py(), core::slide_bg)?;
    node_or_none(el, found)
}

fn child_tn_lst<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let found = el.get().read(el.py(), core::child_tn_lst)?;
    node_or_none(el, found)
}

fn get_or_add_child_tn_lst<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    no_args("CT_Slide.get_or_add_childTnLst", args, kwargs)?;
    let node = el.get().write(el.py(), core::get_or_add_child_tn_lst)?;
    node_or_none(el, Some(node))
}

fn add_child_tn_lst<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    no_args("CT_Slide._add_childTnLst", args, kwargs)?;
    let node = el.get().write(el.py(), core::add_child_tn_lst)?;
    node_or_none(el, Some(node))
}

fn sp_tree<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let node = el.get().read(el.py(), core::sp_tree)?;
    node_or_none(el, Some(node))
}

fn get_or_add_bg_pr<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    no_args("CT_CommonSlideData.get_or_add_bgPr", args, kwargs)?;
    let node = el.get().write(el.py(), core::get_or_add_bg_pr)?;
    node_or_none(el, Some(node))
}

fn change_to_no_fill_bg<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    no_args("CT_CommonSlideData._change_to_noFill_bg", args, kwargs)?;
    let node = el.get().write(el.py(), core::change_to_no_fill_bg)?;
    node_or_none(el, Some(node))
}

fn next_c_tn_id<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let id = el.get().read(py, |doc, _| core::next_c_tn_id(doc))?;
    int_to_py(py, id)
}

fn add_video<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [shape_id] = bind_required("CT_TimeNodeList.add_video", &["shape_id"], args, kwargs)?
        .try_into()
        .map_err(|_| pyo3::exceptions::PyTypeError::new_err("argument binding failed"))?;
    let next = next_c_tn_id(el)?;
    let xml = percent_format(
        py,
        core::VIDEO_XML_TEMPLATE,
        (core::NSDECLS_P, next, shape_id),
    )?;
    let video = element::parse_xml(py, &xml)?;
    el.as_any().call_method1("append", (video,))?;
    Ok(py.None().into_bound(py))
}
