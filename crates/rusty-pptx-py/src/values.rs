//! Python value objects built from Rust values: the `rusty_pptx.util` Length family, enum members
//! from pre-built tables, `RGBColor` and `PackURI`. The classes are the verbatim upstream copies
//! in `python/rusty_pptx`; instances are made with the builtin base's `__new__`, skipping the
//! Python-level constructor for values already known valid.

use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::type_object::PyTypeInfo;
use pyo3::types::{PyInt, PyString, PyTuple, PyType};
use rusty_pptx_core::enums::{EnumClass, IntEnum, PptxEnum, ProgId};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LengthCls {
    Length,
    Inches,
    Centipoints,
    Cm,
    Emu,
    Mm,
    Pt,
}

impl LengthCls {
    pub const ALL: [LengthCls; 7] = [
        LengthCls::Length,
        LengthCls::Inches,
        LengthCls::Centipoints,
        LengthCls::Cm,
        LengthCls::Emu,
        LengthCls::Mm,
        LengthCls::Pt,
    ];

    pub const fn name(self) -> &'static str {
        match self {
            LengthCls::Length => "Length",
            LengthCls::Inches => "Inches",
            LengthCls::Centipoints => "Centipoints",
            LengthCls::Cm => "Cm",
            LengthCls::Emu => "Emu",
            LengthCls::Mm => "Mm",
            LengthCls::Pt => "Pt",
        }
    }
}

static LENGTH_CLASSES: [PyOnceLock<Py<PyType>>; 7] = [const { PyOnceLock::new() }; 7];
static INT_NEW: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static TUPLE_NEW: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static STR_NEW: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
static RGB_COLOR: PyOnceLock<Py<PyType>> = PyOnceLock::new();
static PACK_URI: PyOnceLock<Py<PyType>> = PyOnceLock::new();

fn builtin_new<'py, T: PyTypeInfo>(
    py: Python<'py>,
    cell: &'py PyOnceLock<Py<PyAny>>,
) -> PyResult<&'py Bound<'py, PyAny>> {
    cell.get_or_try_init(py, || {
        Ok::<_, PyErr>(py.get_type::<T>().getattr("__new__")?.unbind())
    })
    .map(|f| f.bind(py))
}

pub fn length_class(py: Python<'_>, cls: LengthCls) -> PyResult<&Bound<'_, PyType>> {
    LENGTH_CLASSES[cls as usize].import(py, "rusty_pptx.util", cls.name())
}

/// `int.__new__(cls, emu)`: the value `Emu(emu)` (or the named subclass) holds.
pub fn length(py: Python<'_>, cls: LengthCls, emu: i64) -> PyResult<Py<PyAny>> {
    let class = length_class(py, cls)?;
    Ok(builtin_new::<PyInt>(py, &INT_NEW)?
        .call1((class, emu))?
        .unbind())
}

/// `tuple.__new__(RGBColor, (r, g, b))`.
pub fn rgb_color(py: Python<'_>, r: u8, g: u8, b: u8) -> PyResult<Py<PyAny>> {
    let class = RGB_COLOR.import(py, "rusty_pptx.dml.color", "RGBColor")?;
    let rgb = PyTuple::new(py, [r, g, b])?;
    Ok(builtin_new::<PyTuple>(py, &TUPLE_NEW)?
        .call1((class, rgb))?
        .unbind())
}

/// `str.__new__(PackURI, partname)`, refusing a partname without the leading slash as
/// `PackURI(partname)` does.
pub fn pack_uri(py: Python<'_>, partname: &str) -> PyResult<Py<PyAny>> {
    if !partname.starts_with('/') {
        let shown = PyString::new(py, partname).repr()?;
        return Err(PyValueError::new_err(format!(
            "PackURI must begin with slash, got {shown}"
        )));
    }
    let class = PACK_URI.import(py, "rusty_pptx.opc.packuri", "PackURI")?;
    Ok(builtin_new::<PyString>(py, &STR_NEW)?
        .call1((class, partname))?
        .unbind())
}

const ENUM_CLASSES: usize = EnumClass::ALL.len();

struct EnumTable {
    class: Py<PyType>,
    members: Vec<Py<PyAny>>,
}

static ENUM_TABLES: [PyOnceLock<EnumTable>; ENUM_CLASSES] =
    [const { PyOnceLock::new() }; ENUM_CLASSES];

fn enum_table(py: Python<'_>, cls: EnumClass) -> PyResult<&EnumTable> {
    ENUM_TABLES[cls as usize].get_or_try_init(py, || {
        let module = py.import(format!("rusty_pptx.enum.{}", cls.module()))?;
        let class = module.getattr(cls.name())?.cast_into::<PyType>()?;
        let members: Vec<Py<PyAny>> = class
            .as_any()
            .try_iter()?
            .map(|m| m.map(Bound::unbind))
            .collect::<PyResult<_>>()?;
        if members.len() != cls.member_count() {
            return Err(PyRuntimeError::new_err(format!(
                "rusty_pptx.enum.{}.{} has {} members, the Rust table {}",
                cls.module(),
                cls.name(),
                members.len(),
                cls.member_count()
            )));
        }
        Ok(EnumTable {
            class: class.unbind(),
            members,
        })
    })
}

/// The Python member for a member of an oxml simple type's enumeration, found by the class name.
pub fn xml_enum_member<'py>(
    py: Python<'py>,
    cls: &rusty_pptx_core::oxml::XmlEnum,
    member: &rusty_pptx_core::oxml::EnumMember,
) -> PyResult<Bound<'py, PyAny>> {
    let class = EnumClass::ALL
        .iter()
        .find(|c| c.name() == cls.name)
        .ok_or_else(|| PyRuntimeError::new_err(format!("no enum class named {}", cls.name)))?;
    let index = cls
        .members
        .iter()
        .position(|m| m.name == member.name)
        .ok_or_else(|| PyRuntimeError::new_err(format!("no member {}", member.name)))?;
    Ok(enum_table(py, *class)?.members[index].bind(py).clone())
}

pub fn enum_class(py: Python<'_>, cls: EnumClass) -> PyResult<&Bound<'_, PyType>> {
    Ok(enum_table(py, cls)?.class.bind(py))
}

/// The Python member for `member`, the same object `rusty_pptx.enum` holds.
pub fn enum_member<E: PptxEnum>(py: Python<'_>, member: E) -> PyResult<Py<PyAny>> {
    Ok(enum_table(py, E::CLASS)?.members[member.index()].clone_ref(py))
}

/// `cls(value)` for an int-valued enum: a member of `cls` or its int value; failures are
/// upstream's (`cls(value)` raised by Python).
pub fn int_enum_from_py<E: IntEnum>(obj: &Bound<'_, PyAny>) -> PyResult<E> {
    let py = obj.py();
    let table = enum_table(py, E::CLASS)?;
    if let Some(member) = int_member::<E>(table, obj) {
        return Ok(member);
    }
    let canonical = table.class.bind(py).call1((obj,))?;
    int_member::<E>(table, &canonical).ok_or_else(|| not_canonical(E::CLASS))
}

fn int_member<E: IntEnum>(table: &EnumTable, obj: &Bound<'_, PyAny>) -> Option<E> {
    if !obj.get_type().is(table.class.bind(obj.py())) {
        return None;
    }
    let member = E::from_value(obj.extract::<i64>().ok()?)?;
    table.members[member.index()].is(obj).then_some(member)
}

/// `PROG_ID(value)`.
pub fn prog_id_from_py(obj: &Bound<'_, PyAny>) -> PyResult<ProgId> {
    let py = obj.py();
    let table = enum_table(py, EnumClass::ProgId)?;
    if let Some(member) = prog_id_member(table, obj) {
        return Ok(member);
    }
    let canonical = table.class.bind(py).call1((obj,))?;
    prog_id_member(table, &canonical).ok_or_else(|| not_canonical(EnumClass::ProgId))
}

fn prog_id_member(table: &EnumTable, obj: &Bound<'_, PyAny>) -> Option<ProgId> {
    if !obj.get_type().is(table.class.bind(obj.py())) {
        return None;
    }
    let value: String = obj.getattr("value").ok()?.extract().ok()?;
    let member = ProgId::from_value(&value)?;
    table.members[member.index()].is(obj).then_some(member)
}

fn not_canonical(cls: EnumClass) -> PyErr {
    PyRuntimeError::new_err(format!(
        "{}({{value}}) returned an object missing from the Rust table",
        cls.name()
    ))
}

/// Upstream's `BaseXmlEnum.from_xml` failure: `ValueError(f"{cls} has no XML mapping for {xml!r}")`.
pub fn from_xml_error(py: Python<'_>, cls: EnumClass, xml_value: &str) -> PyErr {
    match PyString::new(py, xml_value).repr() {
        Ok(r) => PyValueError::new_err(format!("{} has no XML mapping for {}", cls.name(), r)),
        Err(e) => e,
    }
}

#[cfg(feature = "test-hooks")]
pub(crate) mod hooks {
    use pyo3::types::PyList;
    use rusty_pptx_core::enums::XmlEnum;
    use rusty_pptx_core::match_enum_class;

    use super::*;

    fn class_named(name: &str) -> PyResult<EnumClass> {
        EnumClass::ALL
            .into_iter()
            .find(|c| c.name() == name)
            .ok_or_else(|| PyValueError::new_err(format!("no enum class {name}")))
    }

    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _length_for_test(py: Python<'_>, cls: &str, emu: i64) -> PyResult<Py<PyAny>> {
        let cls = LengthCls::ALL
            .into_iter()
            .find(|c| c.name() == cls)
            .ok_or_else(|| PyValueError::new_err(format!("no length class {cls}")))?;
        length(py, cls, emu)
    }

    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _rgb_for_test(py: Python<'_>, r: u8, g: u8, b: u8) -> PyResult<Py<PyAny>> {
        rgb_color(py, r, g, b)
    }

    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _pack_uri_for_test(py: Python<'_>, partname: &str) -> PyResult<Py<PyAny>> {
        pack_uri(py, partname)
    }

    fn rows_xml<E: XmlEnum>() -> Vec<(&'static str, i64, Option<&'static str>)> {
        E::MEMBERS
            .iter()
            .map(|m| (m.name(), i64::from(m.value()), m.xml_value()))
            .collect()
    }

    fn rows_int<E: IntEnum>() -> Vec<(&'static str, i64, Option<&'static str>)> {
        E::MEMBERS
            .iter()
            .map(|m| (m.name(), i64::from(m.value()), None))
            .collect()
    }

    /// `[(module, class, kind, members)]` from the Rust tables; `members` holds
    /// `(name, value, xml_value)` for int enums and `(name, value, progId, icon, width, height)`
    /// for `PROG_ID`.
    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _enum_tables_for_test(py: Python<'_>) -> PyResult<Bound<'_, PyList>> {
        let out = PyList::empty(py);
        for cls in EnumClass::ALL {
            let (kind, members) = match_enum_class!(cls, T,
                xml => ("xml", rows_xml::<T>().into_pyobject(py)?.into_any()),
                int => ("int", rows_int::<T>().into_pyobject(py)?.into_any()),
                prog_id => {
                    let rows: Vec<_> = T::MEMBERS
                        .iter()
                        .map(|m| (m.name(), m.value(), m.prog_id(), m.icon_filename(), m.width(), m.height()))
                        .collect();
                    ("prog_id", rows.into_pyobject(py)?.into_any())
                },
            );
            out.append((cls.module(), cls.name(), kind, members))?;
        }
        Ok(out)
    }

    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _enum_member_for_test(py: Python<'_>, cls: &str, index: usize) -> PyResult<Py<PyAny>> {
        let cls = class_named(cls)?;
        if index >= cls.member_count() {
            return Err(PyValueError::new_err(format!(
                "{} has {} members",
                cls.name(),
                cls.member_count()
            )));
        }
        match_enum_class!(cls, T,
            xml => enum_member(py, T::MEMBERS[index]),
            int => enum_member(py, T::MEMBERS[index]),
            prog_id => enum_member(py, T::MEMBERS[index]),
        )
    }

    /// The Rust member `cls(value)` gives, as `(index, xml)`; `xml` is `to_xml()`'s text, or
    /// its error message for a member without one, and `None` for a non-XML class.
    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _enum_from_py_for_test(
        cls: &str,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<(usize, Option<String>)> {
        let cls = class_named(cls)?;
        match_enum_class!(cls, T,
            xml => {
                let m = int_enum_from_py::<T>(value)?;
                Ok((m.index(), Some(m.to_xml().map(str::to_owned).unwrap_or_else(|e| e.to_string()))))
            },
            int => Ok((int_enum_from_py::<T>(value)?.index(), None)),
            prog_id => Ok((prog_id_from_py(value)?.index(), None)),
        )
    }

    /// `cls.from_xml(xml_value)` through the Rust table: the member index, `None` for a class
    /// without XML values, or upstream's `ValueError`.
    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    pub fn _enum_from_xml_for_test(
        py: Python<'_>,
        cls: &str,
        xml_value: &str,
    ) -> PyResult<Option<usize>> {
        let cls = class_named(cls)?;
        match_enum_class!(cls, T,
            xml => match T::from_xml(xml_value) {
                Some(m) => Ok(Some(m.index())),
                None => Err(from_xml_error(py, cls, xml_value)),
            },
            int => Ok(None),
            prog_id => Ok(None),
        )
    }
}
