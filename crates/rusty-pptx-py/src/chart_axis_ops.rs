//! The element members the axis proxies use, run as python-pptx's xmlchemy bodies run them: each
//! method is looked up by name on the element object at the moment upstream looks it up, so one
//! assigned there (from inside a value's conversion too) is called, and one frame is charged where
//! upstream enters one. A member whose element and element children carry nothing of the user's,
//! with room below the recursion limit for all of upstream's frames, is one core call.

use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyBool, PyDict, PyFloat, PyInt, PyString, PyTuple};
use rusty_pptx_core::error::Error;
use rusty_pptx_core::oxml::engine::{self, Target};
use rusty_pptx_core::oxml::schema_generated::BASEOXMLELEMENT;
use rusty_pptx_core::oxml::{AttrDecl, CLASSES, Card, ChildDecl, Default, Op, SimpleType};
use rusty_pptx_core::xml::{NodeId, NodeKind, QName};

use crate::chart_datalabel::{below, refused_by_type, untouched};
use crate::element::{Element, wrap};
use crate::errors::to_py_err;
use crate::kit::recursion::{Hops, per_interpreter};
use crate::slide::ours;

/// More frames than any element member here enters upstream: below this room, the member runs
/// statement by statement.
const DEEPEST: usize = 16;
// What upstream enters below a frame held here. Before CPython 3.12 the C calls it makes there
// count against the same limit, so each charge is `per_interpreter(3.12+, 3.11, 3.9 and 3.10)`,
// fitted by `tests/chart/test_axis_binding.py`'s boundary comparison.

/// `qn` and `NamespacePrefixedTag.__new__`.
fn qn() -> usize {
    per_interpreter(2, 4, 5)
}

/// `lazyproperty.__get__` and `cast`, naming `_add_child`'s creator and then its inserter.
fn qn_in_add() -> usize {
    per_interpreter(2, 4, 7)
}

fn qn_in_add_last() -> usize {
    per_interpreter(2, 4, 5)
}

/// `get_child_element_list`'s `qn`.
fn qn_in_p_lst() -> usize {
    per_interpreter(2, 4, 7)
}

/// `BaseAttribute._clark_name` as an attribute is read, and as it is written or removed.
fn clark_read() -> usize {
    per_interpreter(1, 5, 6)
}

fn clark_write() -> usize {
    per_interpreter(1, 1, 7)
}

/// What `new_child_element` calls: `OxmlElement` and `NamespacePrefixedTag.__new__`.
const MADE: usize = 2;
/// `to_xml`, `EnumType.__call__`, `Enum.__new__`; and `_missing_` under them for a refusal.
fn enum_to_xml() -> [usize; 2] {
    [per_interpreter(3, 6, 3), per_interpreter(4, 4, 9)]
}
/// `from_xml`, its generator and the generator iterating the class.
const ENUM_FROM_XML: usize = 3;

/// A method of a captured enum class, which is Python code: the frames held here are not on the
/// interpreter's stack, so the room it would take upstream is asked for around it.
fn enum_method<'py>(
    py: Python<'py>,
    class: &str,
    method: &str,
    value: &Bound<'py, PyAny>,
    [frames, refusal]: [usize; 2],
) -> PyResult<Bound<'py, PyAny>> {
    let class = enum_class(py, class)?;
    reach(py, frames)?;
    let answer = class.call_method1(method, (value,));
    if answer.is_err() {
        reach(py, refusal)?;
    }
    answer
}

pub(crate) const AXES: &[&str] = &["CT_CatAx", "CT_DateAx", "CT_ValAx"];

/// The classes the element layer holds since it was imported, as python-pptx's descriptors do.
struct Captured {
    enums: [(&'static str, Py<PyAny>); 3],
    cross: Py<PyAny>,
    orientation: Py<PyAny>,
    min_max: Py<PyAny>,
}

static CAPTURED: PyOnceLock<Captured> = PyOnceLock::new();

/// Called once by `pptx.chart.axis` as it is imported.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _capture_axis_enums(
    tick_mark: &Bound<'_, PyAny>,
    tick_label_position: &Bound<'_, PyAny>,
    crosses: &Bound<'_, PyAny>,
    orientation: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = tick_mark.py();
    CAPTURED
        .get_or_try_init(py, || {
            Ok::<_, PyErr>(Captured {
                cross: tick_mark.getattr("CROSS")?.unbind(),
                min_max: orientation.getattr("MIN_MAX")?.unbind(),
                orientation: orientation.clone().unbind(),
                enums: [
                    ("XL_TICK_MARK", tick_mark.clone().unbind()),
                    (
                        "XL_TICK_LABEL_POSITION",
                        tick_label_position.clone().unbind(),
                    ),
                    ("XL_AXIS_CROSSES", crosses.clone().unbind()),
                ],
            })
        })
        .map(drop)
}

fn captured(py: Python<'_>) -> PyResult<&Captured> {
    if CAPTURED.get(py).is_none() {
        py.import("rusty_pptx.chart.axis")?;
    }
    CAPTURED.get(py).ok_or_else(|| {
        pyo3::exceptions::PyRuntimeError::new_err("the axis enumerations were not captured")
    })
}

// ----------------------------------------------------------------------------- frames and lookup

/// One Python frame upstream is inside while the value is held.
struct Frame(#[allow(dead_code)] Hops);

fn frame(py: Python<'_>) -> PyResult<Frame> {
    let mut hops = Hops::begin();
    hops.hop(py)?;
    Ok(Frame(hops))
}

/// `RecursionError` unless upstream could enter `depth` more frames here.
fn reach(py: Python<'_>, depth: usize) -> PyResult<()> {
    Hops::begin().reach(py, depth)
}

/// `obj` as a package element, with its element class.
fn package<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Option<(Bound<'py, Element>, usize)>> {
    let Some(el) = ours(obj) else {
        return Ok(None);
    };
    let class = el.get().read(obj.py(), engine::class_of)?;
    Ok(class.map(|c| (el, c)))
}

/// Whether `name` is assigned on the element object itself.
fn assigned(el: &Bound<'_, Element>, name: &str) -> PyResult<bool> {
    el.getattr("__dict__")?.cast::<PyDict>()?.contains(name)
}

/// `obj` when it is a package element of one of `classes`, whatever is assigned on it.
fn of<'py>(obj: &Bound<'py, PyAny>, classes: &[&str]) -> PyResult<Option<Bound<'py, Element>>> {
    Ok(package(obj)?
        .filter(|(_, c)| classes.contains(&CLASSES[*c].name))
        .map(|(el, _)| el))
}

/// `obj` when its class declares the generated child member `name` and nothing is assigned
/// under that name, so upstream would run the generated body.
fn generated<'py>(
    obj: &Bound<'py, PyAny>,
    name: &str,
) -> PyResult<Option<(Bound<'py, Element>, &'static ChildDecl, Op)>> {
    let Some((el, class)) = package(obj)? else {
        return Ok(None);
    };
    match engine::resolve(class, name) {
        Some(Target::Child(decl, op)) if !assigned(&el, name)? => Ok(Some((el, decl, op))),
        _ => Ok(None),
    }
}

/// `obj` when it is a package element with nothing assigned under `name`, a method every element
/// class has.
fn helper<'py>(obj: &Bound<'py, PyAny>, name: &str) -> PyResult<Option<Bound<'py, Element>>> {
    match package(obj)? {
        Some((el, _)) if !assigned(&el, name)? => Ok(Some(el)),
        _ => Ok(None),
    }
}

/// Whether one core call may stand for upstream's whole member on `el`: nothing is assigned on it
/// or on an element child it might be asked through, and the recursion limit is far enough.
fn fast(el: &Bound<'_, Element>) -> PyResult<bool> {
    let py = el.py();
    if reach(py, DEEPEST).is_err() || !untouched(el)? {
        return Ok(false);
    }
    let children: Vec<NodeId> = el.get().read(py, |doc, n| {
        let mut found = Vec::new();
        for child in doc.children(n)? {
            if doc.kind(child)? == NodeKind::Element {
                found.push(child);
            }
        }
        Ok(found)
    })?;
    for node in children {
        let child = wrap(py, &el.get().loc(), node)?;
        if !untouched(child.cast::<Element>()?)? {
            return Ok(false);
        }
    }
    Ok(true)
}

fn clark(tag: &str) -> PyResult<String> {
    let py_err = |e: Error| Python::attach(|py| to_py_err(py, e));
    Ok(QName::from_prefixed(tag).map_err(py_err)?.clark())
}

fn answer<'py>(el: &Bound<'py, Element>, node: Option<NodeId>) -> PyResult<Bound<'py, PyAny>> {
    match node {
        Some(node) => wrap(el.py(), &el.get().loc(), node),
        None => Ok(el.py().None().into_bound(el.py())),
    }
}

// ----------------------------------------------------------------------------- child elements

/// `obj.<prop>` for a child element.
pub(crate) fn get<'py>(obj: &Bound<'py, PyAny>, prop: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    // a property of the element class: nothing assigned on the object stands in for it
    let member = package(obj)?.and_then(|(el, c)| Some((el, engine::resolve(c, prop)?)));
    let Some((el, Target::Child(decl, Op::Get | Op::GetRequired))) = member else {
        return obj.getattr(prop);
    };
    let required = decl.card == Card::OneAndOnlyOne;
    if fast(&el)? {
        let found = el.get().read(py, |doc, n| {
            if required {
                engine::get_required(doc, n, BASEOXMLELEMENT, prop).map(Some)
            } else {
                engine::get_child(doc, n, BASEOXMLELEMENT, prop)
            }
        })?;
        return answer(&el, found);
    }
    let _get_child_element = frame(py)?;
    reach(py, qn())?;
    let found = el.call_method1("find", (clark(decl.tag)?,))?;
    if found.is_none() && required {
        let missing = format!("required ``<{}>`` child element not present", decl.tag);
        return Err(to_py_err(py, Error::InvalidXml(missing)));
    }
    Ok(found)
}

/// `obj.get_or_add_<prop>()`.
pub(crate) fn get_or_add<'py>(obj: &Bound<'py, PyAny>, prop: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    let name = format!("get_or_add_{prop}");
    let Some((el, _, Op::GetOrAdd)) = generated(obj, &name)? else {
        return obj.call_method0(name.as_str());
    };
    if fast(&el)? {
        let node = el.get().write(py, |doc, n| {
            engine::get_or_add(doc, n, BASEOXMLELEMENT, &name)
        })?;
        return answer(&el, Some(node));
    }
    let _get_or_add_child = frame(py)?;
    let child = get(el.as_any(), prop)?;
    if child.is_none() {
        add(el.as_any(), prop, None)
    } else {
        Ok(child)
    }
}

/// `obj._add_<prop>()`, or `obj._add_<prop>(val=value)`.
pub(crate) fn add<'py>(
    obj: &Bound<'py, PyAny>,
    prop: &str,
    value: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    let name = format!("_add_{prop}");
    let Some((el, _, Op::Add(_))) = generated(obj, &name)? else {
        let kwargs = PyDict::new(py);
        if let Some(value) = value {
            kwargs.set_item("val", value)?;
        }
        return obj.call_method(name.as_str(), (), Some(&kwargs));
    };
    if value.is_none() && fast(&el)? {
        let node = el.get().write(py, |doc, n| {
            engine::add(doc, n, BASEOXMLELEMENT, &name, &[])
        })?;
        return answer(&el, Some(node));
    }
    let _add_child = frame(py)?;
    reach(py, qn_in_add())?;
    let child = new(el.as_any(), prop)?;
    if let Some(value) = value {
        set_attr(&child, "val", value)?;
    }
    reach(py, qn_in_add_last())?;
    insert(el.as_any(), prop, &child)?;
    Ok(child)
}

/// `obj._new_<prop>()`.
fn new<'py>(obj: &Bound<'py, PyAny>, prop: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    let name = format!("_new_{prop}");
    let Some((el, class)) = package(obj)? else {
        return obj.call_method0(name.as_str());
    };
    let target = engine::resolve(class, &name);
    let generic = matches!(target, Some(Target::Child(_, Op::New(_))));
    // the creators upstream writes by hand: `new_title` and `new_txPr` are a second frame
    let (calls, below_them) = match (&target, prop) {
        (Some(Target::Hand { .. }), "title" | "txPr") => (2, 1),
        (Some(Target::Hand { .. }), "rich") => (1, 1),
        _ if generic => (1, MADE),
        _ => return obj.call_method0(name.as_str()),
    };
    if assigned(&el, &name)? {
        return obj.call_method0(name.as_str());
    }
    let _creator = frame(py)?;
    let _second = (calls == 2).then(|| frame(py)).transpose()?;
    reach(py, below_them)?;
    let node = el.get().write(py, |doc, n| {
        engine::new_child(doc, n, BASEOXMLELEMENT, &name)
    })?;
    answer(&el, Some(node))
}

/// `obj._insert_<prop>(child)`.
fn insert<'py>(obj: &Bound<'py, PyAny>, prop: &str, child: &Bound<'py, PyAny>) -> PyResult<()> {
    let name = format!("_insert_{prop}");
    let Some((el, decl, Op::Insert(_))) = generated(obj, &name)? else {
        return obj.call_method1(name.as_str(), (child,)).map(drop);
    };
    let _insert_child = frame(obj.py())?;
    insert_element_before(el.as_any(), child, decl.successors)
}

fn insert_element_before<'py>(
    obj: &Bound<'py, PyAny>,
    child: &Bound<'py, PyAny>,
    successors: &[&str],
) -> PyResult<()> {
    let py = obj.py();
    let tags = PyTuple::new(py, successors)?;
    let Some(el) = helper(obj, "insert_element_before")? else {
        let mut args = vec![child.clone()];
        args.extend(tags.iter());
        return obj
            .call_method1("insert_element_before", PyTuple::new(py, args)?)
            .map(drop);
    };
    let _insert_element_before = frame(py)?;
    let successor = first_child_found_in(el.as_any(), successors)?;
    if successor.is_none() {
        el.call_method1("append", (child,)).map(drop)
    } else {
        successor.call_method1("addprevious", (child,)).map(drop)
    }
}

fn first_child_found_in<'py>(
    obj: &Bound<'py, PyAny>,
    tags: &[&str],
) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    let Some(el) = helper(obj, "first_child_found_in")? else {
        return obj.call_method1("first_child_found_in", PyTuple::new(py, tags)?);
    };
    let _first_child_found_in = frame(py)?;
    for tag in tags {
        reach(py, qn())?;
        let child = el.call_method1("find", (clark(tag)?,))?;
        if !child.is_none() {
            return Ok(child);
        }
    }
    Ok(py.None().into_bound(py))
}

/// `obj._remove_<prop>()`.
pub(crate) fn remove(obj: &Bound<'_, PyAny>, prop: &str) -> PyResult<()> {
    let py = obj.py();
    let name = format!("_remove_{prop}");
    let Some((el, decl, Op::Remove)) = generated(obj, &name)? else {
        return obj.call_method0(name.as_str()).map(drop);
    };
    if fast(&el)? {
        return el
            .get()
            .write(py, |doc, n| engine::remove(doc, n, BASEOXMLELEMENT, &name));
    }
    let _remove_child = frame(py)?;
    remove_all(el.as_any(), decl.tag)
}

fn remove_all(obj: &Bound<'_, PyAny>, tag: &str) -> PyResult<()> {
    let py = obj.py();
    let Some(el) = helper(obj, "remove_all")? else {
        return obj.call_method1("remove_all", (tag,)).map(drop);
    };
    let _remove_all = frame(py)?;
    reach(py, qn())?;
    let matching = el.call_method1("findall", (clark(tag)?,))?;
    for child in matching.try_iter()? {
        el.call_method1("remove", (child?,))?;
    }
    Ok(())
}

// ----------------------------------------------------------------------------- attributes

/// The declaration of an attribute whose conversions are written here.
fn attribute<'py>(
    obj: &Bound<'py, PyAny>,
    name: &str,
) -> PyResult<Option<(Bound<'py, Element>, &'static AttrDecl)>> {
    use SimpleType as S;
    let Some((el, class)) = package(obj)? else {
        return Ok(None);
    };
    let Some(Target::Attr(decl)) = engine::resolve(class, name) else {
        return Ok(None);
    };
    let known = match decl.st {
        S::XsdBoolean
        | S::XsdDouble
        | S::AxisUnit
        | S::XsdString
        | S::XsdUnsignedInt
        | S::LblOffset
        | S::Orientation => true,
        S::Enum(cls) => captured(obj.py())?.enums.iter().any(|e| e.0 == cls.name),
        _ => false,
    };
    Ok(known.then_some((el, decl)))
}

/// The object upstream's descriptor holds as the attribute's default.
fn default_object<'py>(py: Python<'py>, decl: &AttrDecl) -> PyResult<Bound<'py, PyAny>> {
    Ok(match decl.default {
        Default::Bool(b) => PyBool::new(py, b).to_owned().into_any(),
        Default::Int(i) => i.into_pyobject(py)?.into_any(),
        Default::Enum(cls, "CROSS") if cls.name == "XL_TICK_MARK" => {
            captured(py)?.cross.bind(py).clone()
        }
        Default::Enum(cls, member) => enum_class(py, cls.name)?.getattr(member)?,
        Default::Str(_) if decl.st == SimpleType::Orientation => {
            captured(py)?.min_max.bind(py).clone()
        }
        Default::Str(text) => PyString::new(py, text).into_any(),
        _ => py.None().into_bound(py),
    })
}

fn enum_class<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    captured(py)?
        .enums
        .iter()
        .find(|e| e.0 == name)
        .map(|e| e.1.bind(py).clone())
        .ok_or_else(|| PyValueError::new_err(format!("{name} was not captured")))
}

/// `obj.<name>` for an attribute.
pub(crate) fn get_attr<'py>(obj: &Bound<'py, PyAny>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    let Some((el, decl)) = attribute(obj, name)? else {
        return obj.getattr(name);
    };
    let _get_attr_value = frame(py)?;
    reach(py, clark_read())?;
    let text = el.call_method1("get", (decl.attr,))?;
    if !text.is_none() {
        return from_xml(&text, decl.st);
    }
    if !decl.required {
        return default_object(py, decl);
    }
    let template = PyString::new(py, "required '%s' attribute not present on element %s");
    let message = template.rem((decl.attr, el.getattr("tag")?))?;
    Err(to_py_err(py, Error::InvalidXml(message.extract()?)))
}

/// `obj.<name> = value` for an attribute.
pub(crate) fn set_attr(
    obj: &Bound<'_, PyAny>,
    name: &str,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = obj.py();
    let Some((el, decl)) = attribute(obj, name)? else {
        return obj.setattr(name, value);
    };
    let _set_attr_value = frame(py)?;
    if !decl.required && value.eq(default_object(py, decl)?)? {
        reach(py, clark_write())?;
        let attrib = el.getattr("attrib")?;
        if attrib.contains(decl.attr)? {
            el.getattr("attrib")?.del_item(decl.attr)?;
        }
        return Ok(());
    }
    let text = to_xml(value, decl.st)?;
    reach(py, clark_write())?;
    el.call_method1("set", (decl.attr, text)).map(drop)
}

fn from_xml<'py>(text: &Bound<'py, PyAny>, st: SimpleType) -> PyResult<Bound<'py, PyAny>> {
    use SimpleType as S;
    let py = text.py();
    let builtin = |name: &str| py.import("builtins")?.getattr(name);
    // `from_xml` and `convert_from_xml`, then what that calls
    const CONVERT: usize = 2;
    match st {
        S::Enum(cls) => enum_method(
            py,
            cls.name,
            "from_xml",
            text,
            [ENUM_FROM_XML, ENUM_FROM_XML],
        ),
        S::XsdBoolean => below(py, CONVERT, || {
            if !PyTuple::new(py, ["1", "0", "true", "false"])?.contains(text)? {
                let template = PyString::new(
                    py,
                    "value must be one of '1', '0', 'true' or 'false', got '%s'",
                );
                let message = template.rem(text)?.extract()?;
                return Err(to_py_err(py, Error::InvalidXml(message)));
            }
            let on = PyTuple::new(py, ["1", "true"])?.contains(text)?;
            Ok(PyBool::new(py, on).to_owned().into_any())
        }),
        S::XsdDouble | S::AxisUnit => below(py, CONVERT, || builtin("float")?.call1((text,))),
        S::XsdUnsignedInt => below(py, CONVERT, || builtin("int")?.call1((text,))),
        S::LblOffset => below(py, CONVERT, || {
            if !text.call_method1("endswith", ("%",))?.is_truthy()? {
                return builtin("int")?.call1((text,));
            }
            let digits = below(py, 1, || text.call_method1("replace", ("%", "")))?;
            builtin("int")?.call1((digits,))
        }),
        _ => Ok(text.clone()),
    }
}

/// What `<simple type>.to_xml(value)` answers, asking `value` what upstream asks, with upstream's
/// frames between `set_attr_value` and each question.
fn to_xml<'py>(value: &Bound<'py, PyAny>, st: SimpleType) -> PyResult<Bound<'py, PyAny>> {
    use SimpleType as S;
    // `to_xml`, then `validate` or `convert_to_xml`
    const CHECK: usize = 2;
    let py = value.py();
    let refuse = |st: SimpleType, frames: usize| -> PyResult<()> {
        below(py, frames, || {
            let refused = refused_by_type(value)?;
            st.to_xml(&refused).map(drop).map_err(|e| to_py_err(py, e))
        })
    };
    let float = py.get_type::<PyFloat>();
    let number = |frames: usize| -> PyResult<bool> {
        below(py, frames, || {
            let numbers = PyTuple::new(py, [py.get_type::<PyInt>(), float.clone()])?;
            value.is_instance(&numbers)
        })
    };
    let float_text = |value: &Bound<'py, PyAny>| -> PyResult<Bound<'py, PyAny>> {
        below(py, CHECK, || Ok(float.call1((value,))?.str()?.into_any()))
    };
    let string = |frames: usize| -> PyResult<()> {
        let is_str = below(py, frames, || {
            value.is_instance(py.get_type::<PyString>().as_any())
        })?;
        if is_str {
            Ok(())
        } else {
            refuse(SimpleType::XsdString, frames)
        }
    };
    match st {
        S::Enum(cls) => enum_method(py, cls.name, "to_xml", value, enum_to_xml()),
        S::XsdBoolean => below(py, CHECK, || {
            if !PyTuple::new(py, [true, false])?.contains(value)? {
                let template = PyString::new(
                    py,
                    "only True or False (and possibly None) may be assigned, got '%s'",
                );
                return Err(PyTypeError::new_err(template.rem(value)?.unbind()));
            }
            let texts = PyDict::new(py);
            texts.set_item(true, "1")?;
            texts.set_item(false, "0")?;
            texts.as_any().get_item(value)
        }),
        S::XsdDouble => {
            if !number(CHECK)? {
                refuse(S::XsdDouble, CHECK)?;
            }
            float_text(value)
        }
        S::AxisUnit => {
            // `super().validate` is one frame deeper than the positivity test
            if !number(CHECK + 1)? {
                refuse(S::AxisUnit, CHECK + 1)?;
            }
            below(py, CHECK, || {
                if value.le(0.0_f64)? {
                    let template = PyString::new(py, "must be positive numeric value, got %s");
                    return Err(PyValueError::new_err(template.rem(value)?.unbind()));
                }
                Ok(())
            })?;
            float_text(value)
        }
        S::XsdString => {
            string(CHECK + 1)?;
            Ok(value.clone())
        }
        S::LblOffset => {
            // `validate`, `validate_int_in_range`, `validate_int`
            let integral = below(py, CHECK + 2, || {
                let integral = py.import("numbers")?.getattr("Integral")?;
                // `ABCMeta.__instancecheck__` and `__subclasscheck__`
                reach(py, per_interpreter(2, 5, 9))?;
                value.is_instance(&integral)
            })?;
            if !integral {
                refuse(S::LblOffset, CHECK + 2)?;
            }
            below(py, CHECK + 1, || {
                if value.lt(0)? || value.gt(1000)? {
                    let template =
                        PyString::new(py, "value must be in range %d to %d inclusive, got %d");
                    let operands = (0, 1000, value).into_pyobject(py)?;
                    return Err(PyValueError::new_err(template.rem(operands)?.unbind()));
                }
                Ok(())
            })?;
            below(py, CHECK, || Ok(value.str()?.into_any()))
        }
        S::Orientation => {
            string(CHECK + 1)?;
            below(py, CHECK, || {
                let members = captured(py)?.orientation.bind(py).getattr("_members")?;
                if !members.contains(value)? {
                    let template = PyString::new(py, "must be one of %s, got '%s'");
                    let operands = PyTuple::new(py, [members, value.clone()])?;
                    return Err(PyValueError::new_err(template.rem(operands)?.unbind()));
                }
                Ok(value.clone())
            })
        }
        _ => Err(PyTypeError::new_err("no conversion for this attribute")),
    }
}

// ----------------------------------------------------------------------------- hand members

/// `obj.defRPr` of an axis: `self.get_or_add_txPr().defRPr`, and that `CT_TextBody` member.
pub(crate) fn def_rpr<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    let Some(axis) = of(obj, AXES)? else {
        return obj.getattr("defRPr");
    };
    let _axis_def_rpr = frame(py)?;
    let tx_pr = get_or_add(axis.as_any(), "txPr")?;
    let Some(body) = of(&tx_pr, &["CT_TextBody"])? else {
        return tx_pr.getattr("defRPr");
    };
    let _body_def_rpr = frame(py)?;
    let paragraphs = {
        let _p_lst = frame(py)?;
        reach(py, qn_in_p_lst())?;
        body.call_method1("findall", (clark("a:p")?,))?
    };
    let p_pr = get_or_add(&paragraphs.get_item(0)?, "pPr")?;
    get_or_add(&p_pr, "defRPr")
}

/// `obj.orientation` of an axis.
pub(crate) fn orientation<'py>(obj: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = obj.py();
    let Some(axis) = of(obj, AXES)? else {
        return obj.getattr("orientation");
    };
    let _orientation = frame(py)?;
    let found = get(&get(axis.as_any(), "scaling")?, "orientation")?;
    if found.is_none() {
        return captured(py)?.orientation.bind(py).getattr("MIN_MAX");
    }
    get_attr(&found, "val")
}

/// `obj.orientation = value` of an axis.
pub(crate) fn set_orientation(obj: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = obj.py();
    let Some(axis) = of(obj, AXES)? else {
        return obj.setattr("orientation", value);
    };
    let _orientation = frame(py)?;
    remove(&get(axis.as_any(), "scaling")?, "orientation")?;
    let max_min = captured(py)?.orientation.bind(py).getattr("MAX_MIN")?;
    if value.eq(max_min)? {
        let added = get_or_add(&get(axis.as_any(), "scaling")?, "orientation")?;
        set_attr(&added, "val", value)?;
    }
    Ok(())
}

/// `scaling.maximum` or `scaling.minimum`, `child` naming the element that holds it.
pub(crate) fn bound<'py>(
    scaling: &Bound<'py, PyAny>,
    [member, child]: [&str; 2],
) -> PyResult<Bound<'py, PyAny>> {
    let Some(el) = of(scaling, &["CT_Scaling"])? else {
        return scaling.getattr(member);
    };
    let _bound = frame(scaling.py())?;
    let found = get(el.as_any(), child)?;
    if found.is_none() {
        Ok(found)
    } else {
        get_attr(&found, "val")
    }
}

/// `scaling.maximum = value` or `scaling.minimum = value`.
pub(crate) fn set_bound<'py>(
    scaling: &Bound<'py, PyAny>,
    [member, child]: [&str; 2],
    value: &Bound<'py, PyAny>,
) -> PyResult<()> {
    let Some(el) = of(scaling, &["CT_Scaling"])? else {
        return scaling.setattr(member, value);
    };
    let _bound = frame(scaling.py())?;
    remove(el.as_any(), child)?;
    if !value.is_none() {
        add(el.as_any(), child, Some(value))?;
    }
    Ok(())
}

/// `title.tx_rich`.
pub(crate) fn tx_rich<'py>(title: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = title.py();
    let Some(el) = of(title, &["CT_Title"])? else {
        return title.getattr("tx_rich");
    };
    let _tx_rich = frame(py)?;
    // `BaseOxmlElement.xpath`, whose C calls count before 3.12
    reach(py, per_interpreter(0, 6, 7))?;
    let found = el.call_method1("xpath", ("c:tx/c:rich",))?;
    if found.is_truthy()? {
        found.get_item(0)
    } else {
        Ok(py.None().into_bound(py))
    }
}

/// `title.get_or_add_tx_rich()`.
pub(crate) fn get_or_add_tx_rich<'py>(title: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    const NAME: &str = "get_or_add_tx_rich";
    let el = match of(title, &["CT_Title"])? {
        Some(el) if !assigned(&el, NAME)? => el,
        _ => return title.call_method0(NAME),
    };
    let _get_or_add_tx_rich = frame(title.py())?;
    let tx = get_or_add(el.as_any(), "tx")?;
    remove(&tx, "strRef")?;
    get_or_add(&tx, "rich")
}
