//! `pptx.dml`: ColorFormat, FillFormat, LineFormat, ShadowFormat and the gradient stop objects, and
//! the shape-level and slide-level accessors that hand them out. State lives in the instance
//! `__dict__` under upstream's attribute names, and every step is the Python operation upstream
//! performs, so a stand-in element, an unusual number or a user subclass reaches the same error.
//! Elements of this package are driven through core's engine; any other object through its
//! attributes.

use pyo3::exceptions::{PyAttributeError, PyNotImplementedError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyFloat, PyInt, PyString, PyTuple, PyType};
use rusty_pptx_core::oxml::CLASSES;
use rusty_pptx_core::oxml::engine::{self, Arg};
use rusty_pptx_core::oxml::schema_generated::BASEOXMLELEMENT;

use crate::convert::{default_object_repr, percent_format};
use crate::element::{generated, generated_py, val_from_py};
use crate::kit;
use crate::shapes::read_member;
use crate::shared::{ElementProxy, plain_name};
use crate::slide::ours;

fn wrong_count() -> PyErr {
    PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn import<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

fn mso<'py>(py: Python<'py>, class: &str, member: &str) -> PyResult<Bound<'py, PyAny>> {
    import(py, "rusty_pptx.enum.dml", class)?.getattr(member)
}

fn color_class<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    import(py, "rusty_pptx.dml.color", name)
}

fn fill_class<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    import(py, "rusty_pptx.dml.fill", name)
}

fn float<'py>(py: Python<'py>, v: f64) -> Bound<'py, PyAny> {
    PyFloat::new(py, v).into_any()
}

fn class_text<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    slf.getattr("__class__")?.getattr("__name__")
}

// ----------------------------------------------------------------------------- element access

/// A read-only member of `el`, through core's engine when the element is ours.
pub(crate) fn eget<'py>(
    el: &Bound<'py, PyAny>,
    member: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    read_member(el, member)
}

/// A method of `el` without arguments, through core's engine when the element is ours.
pub(crate) fn ecall<'py>(
    el: &Bound<'py, PyAny>,
    member: &'static str,
) -> PyResult<Bound<'py, PyAny>> {
    match ours(el) {
        Some(e) => crate::oxml_shapes::engine_call(&e, member),
        None => el.call_method0(member),
    }
}

/// `el.member(value)`.
pub(crate) fn ecall1<'py>(
    el: &Bound<'py, PyAny>,
    member: &'static str,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    match ours(el) {
        Some(e) => {
            let py = el.py();
            // An adder appends before it validates, so the call is made once with the texts taken.
            let v = val_from_py(value)?;
            let (loc, got) = e.get().write_at(py, move |doc, n| {
                let ret = engine::call(doc, n, BASEOXMLELEMENT, member, Arg::Value(&v))?;
                generated(doc, ret)
            })?;
            generated_py(py, loc, got)
        }
        None => el.call_method1(member, (value,)),
    }
}

/// `el.member = value`.
pub(crate) fn eset(
    el: &Bound<'_, PyAny>,
    member: &'static str,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    match ours(el) {
        Some(e) => crate::oxml_shapes::engine_set(&e, member, value),
        None => el.setattr(member, value),
    }
}

/// The name of the element class upstream constructs for `el`, when `el` is ours.
fn element_class(el: &Bound<'_, PyAny>) -> PyResult<Option<&'static str>> {
    let Some(e) = ours(el) else {
        return Ok(None);
    };
    let class = e.get().read(el.py(), engine::class_of)?;
    Ok(class.map(|c| CLASSES[c].name))
}

fn element_type_is<'py>(
    py: Python<'py>,
    module: &str,
    xclr: &Bound<'py, PyAny>,
    name: &str,
) -> PyResult<bool> {
    Ok(xclr.get_type().is(&import(py, module, name)?))
}

// ----------------------------------------------------------------------------- colour

/// Allocation root of the colour classes: `_Color.__new__` is a factory, and the root's own
/// constructor makes the instance of the class it picks.
#[kit::pyclass(
    name = "_ColorBase",
    module = "rusty_pptx.dml.color",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ColorBase;
const _: () = assert!(size_of::<ColorBase>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl ColorBase {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        ColorBase
    }
}

/// Object factory for color object of the appropriate type, also the base class for all color
/// type classes such as SRgbColor.
#[kit::pyclass(
    name = "_Color",
    module = "rusty_pptx.dml.color",
    extends = ColorBase,
    subclass,
    frozen
)]
pub struct Color;
const _: () = assert!(size_of::<Color>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.color._Color", gc)]
impl Color {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ColorBase).add_subclass(Color)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [x_clr] = kit::bind!("pptx.dml.color._Color.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_xClr", x_clr)
    }

    #[getter]
    fn brightness<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let lum_mod = eget(&slf.getattr("_xClr")?, "lumMod")?;
        let lum_off = eget(&slf.getattr("_xClr")?, "lumOff")?;
        if !lum_off.is_none() {
            return eget(&lum_off, "val");
        }
        if !lum_mod.is_none() {
            return eget(&lum_mod, "val")?.sub(1.0_f64);
        }
        Ok(0_i32.into_pyobject(py)?.into_any())
    }

    #[setter(brightness)]
    fn set_brightness(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        if value.gt(0)? {
            slf.call_method1("_tint", (value,))?;
        } else if value.lt(0)? {
            slf.call_method1("_shade", (value,))?;
        } else {
            ecall(&slf.getattr("_xClr")?, "clear_lum")?;
        }
        Ok(())
    }

    #[getter]
    fn color_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let name = class_text(slf.as_any())?;
        let text = percent_format(
            slf.py(),
            ".color_type property must be implemented on %s",
            name,
        )?;
        Err(PyNotImplementedError::new_err(
            text.cast::<PyString>()?.to_cow()?.into_owned(),
        ))
    }

    /// Raises TypeError on access unless overridden by subclass.
    #[getter]
    fn rgb<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let name = class_text(slf.as_any())?;
        let text = percent_format(slf.py(), "no .rgb property on color type '%s'", name)?;
        Err(PyAttributeError::new_err(
            text.cast::<PyString>()?.to_cow()?.into_owned(),
        ))
    }

    /// Raises TypeError on access unless overridden by subclass.
    #[getter]
    fn theme_color<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        mso(slf.py(), "MSO_THEME_COLOR", "NOT_THEME_COLOR")
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn _shade(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [value] = kit::bind!("pptx.dml.color._Color._shade", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let lum_mod = float(py, 1.0).sub(value.abs()?)?;
        let color_elm = ecall(&slf.getattr("_xClr")?, "clear_lum")?;
        add_luminance(&color_elm, "add_lumMod", "_add_lumMod", &lum_mod)?;
        Ok(())
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn _tint(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let py = slf.py();
        let [lum_off] = kit::bind!("pptx.dml.color._Color._tint", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        let lum_mod = float(py, 1.0).sub(&lum_off)?;
        let color_elm = ecall(&slf.getattr("_xClr")?, "clear_lum")?;
        add_luminance(&color_elm, "add_lumMod", "_add_lumMod", &lum_mod)?;
        add_luminance(&color_elm, "add_lumOff", "_add_lumOff", &lum_off)?;
        Ok(())
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        default_object_repr(slf.as_any())
    }
}

#[rustfmt::skip]
macro_rules! color_subclass {
    ($rust:ident, $name:literal, $id:literal, $member:literal) => {
        #[kit::pyclass(
            name = $name,
            module = "rusty_pptx.dml.color",
            extends = Color,
            subclass,
            frozen
        )]
        pub struct $rust;
        const _: () = assert!(size_of::<$rust>() == 0);

        #[guard_macros::guarded_methods]
        #[kit::pymethods($id, gc)]
        impl $rust {
            #[new]
            #[pyo3(signature = (*_args, **_kwargs))]
            fn __new__(
                _args: &Bound<'_, PyTuple>,
                _kwargs: Option<&Bound<'_, PyDict>>,
            ) -> PyClassInitializer<Self> {
                PyClassInitializer::from(ColorBase)
                    .add_subclass(Color)
                    .add_subclass($rust)
            }

            #[getter]
            fn color_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
                mso(slf.py(), "MSO_COLOR_TYPE", $member)
            }
        }
    };
}

color_subclass!(HslColor, "_HslColor", "pptx.dml.color._HslColor", "HSL");
color_subclass!(
    PrstColor,
    "_PrstColor",
    "pptx.dml.color._PrstColor",
    "PRESET"
);
color_subclass!(
    ScRgbColor,
    "_ScRgbColor",
    "pptx.dml.color._ScRgbColor",
    "SCRGB"
);
color_subclass!(SysColor, "_SysColor", "pptx.dml.color._SysColor", "SYSTEM");

#[kit::pyclass(
    name = "_NoneColor",
    module = "rusty_pptx.dml.color",
    extends = Color,
    subclass,
    frozen
)]
pub struct NoneColor;
const _: () = assert!(size_of::<NoneColor>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.color._NoneColor", gc)]
impl NoneColor {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ColorBase)
            .add_subclass(Color)
            .add_subclass(NoneColor)
    }

    #[getter]
    fn color_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Ok(slf.py().None().into_bound(slf.py()))
    }

    /// Raise TypeError on attempt to access .theme_color when no color choice is present.
    #[getter]
    fn theme_color<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let name = class_text(slf.as_any())?;
        let text = percent_format(
            slf.py(),
            "no .theme_color property on color type '%s'",
            name,
        )?;
        Err(PyAttributeError::new_err(
            text.cast::<PyString>()?.to_cow()?.into_owned(),
        ))
    }
}

#[kit::pyclass(
    name = "_SchemeColor",
    module = "rusty_pptx.dml.color",
    extends = Color,
    subclass,
    frozen
)]
pub struct SchemeColor;
const _: () = assert!(size_of::<SchemeColor>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.color._SchemeColor", gc)]
impl SchemeColor {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ColorBase)
            .add_subclass(Color)
            .add_subclass(SchemeColor)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [scheme_clr] = kit::bind!("pptx.dml.color._SchemeColor.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_xClr", &scheme_clr)?;
        slf.setattr("_schemeClr", scheme_clr)
    }

    #[getter]
    fn color_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        mso(slf.py(), "MSO_COLOR_TYPE", "SCHEME")
    }

    #[getter]
    fn theme_color<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_schemeClr")?, "val")
    }

    #[setter(theme_color)]
    fn set_theme_color(
        slf: &Bound<'_, Self>,
        mso_theme_color_idx: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        eset(&slf.getattr("_schemeClr")?, "val", mso_theme_color_idx)
    }
}

#[kit::pyclass(
    name = "_SRgbColor",
    module = "rusty_pptx.dml.color",
    extends = Color,
    subclass,
    frozen
)]
pub struct SRgbColor;
const _: () = assert!(size_of::<SRgbColor>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.color._SRgbColor", gc)]
impl SRgbColor {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ColorBase)
            .add_subclass(Color)
            .add_subclass(SRgbColor)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [srgb_clr] = kit::bind!("pptx.dml.color._SRgbColor.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_xClr", &srgb_clr)?;
        slf.setattr("_srgbClr", srgb_clr)
    }

    #[getter]
    fn color_type<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        mso(slf.py(), "MSO_COLOR_TYPE", "RGB")
    }

    #[getter]
    fn rgb<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let val = eget(&slf.getattr("_srgbClr")?, "val")?;
        color_class(py, "RGBColor")?.call_method1("from_string", (val,))
    }

    #[setter(rgb)]
    fn set_rgb(slf: &Bound<'_, Self>, rgb: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&slf.getattr("_srgbClr")?, "val", rgb.str()?.as_any())
    }
}

static SUPER_NEW: PyOnceLock<Py<PyModule>> = PyOnceLock::new();

/// Upstream's last line of `_Color.__new__` / `_Fill.__new__`, `super(_Color, cls).__new__(color_cls)`,
/// run by the interpreter itself on every call: it makes the instance, and says what the running
/// CPython says of a `cls` that is not a subclass (`None` included, whose message changes after
/// the line's first execution on 3.13). Two functions, as upstream has two lines.
fn super_new<'py>(
    py: Python<'py>,
    which: &str,
    factory: Bound<'py, PyType>,
    cls: &Bound<'py, PyAny>,
    chosen: Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let module = SUPER_NEW.get_or_try_init(py, || -> PyResult<Py<PyModule>> {
        Ok(kit::source::module(
            py,
            c"def color_new(factory, cls, chosen):\n    return super(factory, cls).__new__(chosen)\n\n\ndef fill_new(factory, cls, chosen):\n    return super(factory, cls).__new__(chosen)\n",
            c"rusty_pptx/dml.rs",
            c"_dml_super_new",
        )?
        .unbind())
    })?;
    module
        .bind(py)
        .getattr(which)?
        .call1((factory, cls, chosen))
}

/// `_Color.__new__`: the colour class of the element type, looked up as upstream's mapping does
/// (a type outside it is a `KeyError`).
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.color._Color.__new__")]
#[pyo3(name = "__new__", signature = (*args, **kwargs))]
fn color_new<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [cls, x_clr] = kit::bind!("pptx.dml.color._Color.__new__", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let name = if x_clr.is_none() {
        "_NoneColor"
    } else {
        let by_class = element_class(&x_clr)?;
        let mut found = None;
        for (element, color) in [
            ("CT_HslColor", "_HslColor"),
            ("CT_PresetColor", "_PrstColor"),
            ("CT_SchemeColor", "_SchemeColor"),
            ("CT_ScRgbColor", "_ScRgbColor"),
            ("CT_SRgbColor", "_SRgbColor"),
            ("CT_SystemColor", "_SysColor"),
        ] {
            let hit = match by_class {
                Some(c) => c == element,
                None => {
                    ours(&x_clr).is_none()
                        && element_type_is(py, "rusty_pptx.oxml.dml.color", &x_clr, element)?
                }
            };
            if hit {
                found = Some(color);
                break;
            }
        }
        match found {
            Some(color) => color,
            None => return Err(crate::key_error(x_clr.get_type().as_any())),
        }
    };
    let color_cls = color_class(py, name)?;
    super_new(py, "color_new", py.get_type::<Color>(), &cls, color_cls)
}

/// Provides access to color settings such as RGB color, theme color, and luminance adjustments.
pub struct ColorFormat;

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.dml.color.ColorFormat", export = "ColorFormat", repr = object)]
impl ColorFormat {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        eg_color_choice_parent: &Bound<'_, PyAny>,
        color: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        slf.setattr("_xFill", eg_color_choice_parent)?;
        slf.setattr("_color", color)
    }

    /// Read/write float value between -1.0 and 1.0 indicating the brightness adjustment for this
    /// color, e.g. -0.25 is 25% darker and 0.4 is 40% lighter. 0 means no brightness adjustment.
    #[getter]
    fn brightness<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_color")?.getattr("brightness")
    }

    #[setter]
    fn set_brightness(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.call_method1("_validate_brightness_value", (value,))?;
        slf.getattr("_color")?.setattr("brightness", value)
    }

    #[classmethod]
    fn from_colorchoice_parent<'py>(
        cls: &Bound<'py, PyAny>,
        eg_color_choice_parent: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let x_clr = eget(eg_color_choice_parent, "eg_colorChoice")?;
        let color = color_class(py, "_Color")?.call1((x_clr,))?;
        cls.call1((eg_color_choice_parent, color))
    }

    /// |RGBColor| value of this color, or None if no RGB color is explicitly defined for this
    /// font. Setting this value to an |RGBColor| instance causes its type to change to
    /// MSO_COLOR_TYPE.RGB. If the color was a theme color with a brightness adjustment, the
    /// brightness adjustment is removed when changing it to an RGB color.
    #[getter]
    fn rgb<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_color")?.getattr("rgb")
    }

    #[setter]
    fn set_rgb(slf: &Bound<'_, PyAny>, rgb: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        if !rgb.is_instance(&color_class(py, "RGBColor")?)? {
            return Err(PyValueError::new_err(
                "assigned value must be type RGBColor",
            ));
        }
        let srgb = color_class(py, "_SRgbColor")?;
        if !slf.getattr("_color")?.is_instance(&srgb)? {
            let srgb_clr = ecall(&slf.getattr("_xFill")?, "get_or_change_to_srgbClr")?;
            slf.setattr("_color", srgb.call1((srgb_clr,))?)?;
        }
        slf.getattr("_color")?.setattr("rgb", rgb)
    }

    /// Theme color value of this color.
    ///
    /// Value is a member of :ref:`MsoThemeColorIndex`, e.g. ``MSO_THEME_COLOR.ACCENT_1``. Raises
    /// AttributeError on access if the color is not type ``MSO_COLOR_TYPE.SCHEME``. Assigning a member
    /// of :ref:`MsoThemeColorIndex` causes the color's type to change to ``MSO_COLOR_TYPE.SCHEME``.
    #[getter]
    fn theme_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_color")?.getattr("theme_color")
    }

    #[setter]
    fn set_theme_color(
        slf: &Bound<'_, PyAny>,
        mso_theme_color_idx: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        let scheme = color_class(py, "_SchemeColor")?;
        if !slf.getattr("_color")?.is_instance(&scheme)? {
            let scheme_clr = ecall(&slf.getattr("_xFill")?, "get_or_change_to_schemeClr")?;
            slf.setattr("_color", scheme.call1((scheme_clr,))?)?;
        }
        slf.getattr("_color")?
            .setattr("theme_color", mso_theme_color_idx)
    }

    /// Read-only. A value from :ref:`MsoColorType`, either RGB or SCHEME, corresponding to the
    /// way this color is defined, or None if no color is defined at the level of this font.
    #[getter]
    fn r#type<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_color")?.getattr("color_type")
    }

    fn _validate_brightness_value(
        slf: &Bound<'_, PyAny>,
        value: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let py = slf.py();
        if value.lt(-1.0_f64)? || value.gt(1.0_f64)? {
            return Err(PyValueError::new_err(
                "brightness must be number in range -1.0 to 1.0",
            ));
        }
        if slf
            .getattr("_color")?
            .is_instance(&color_class(py, "_NoneColor")?)?
        {
            return Err(PyValueError::new_err(
                "can't set brightness when color.type is None. Set color.rgb or .theme_color first.",
            ));
        }
        Ok(())
    }
}

// ----------------------------------------------------------------------------- fill

/// Allocation root of the fill classes, as `_ColorBase` is of the colour classes.
#[kit::pyclass(
    name = "_FillBase",
    module = "rusty_pptx.dml.fill",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct FillBase;
const _: () = assert!(size_of::<FillBase>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods(gc)]
impl FillBase {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        FillBase
    }
}

fn fill_message(slf: &Bound<'_, PyAny>, template: &str) -> PyResult<String> {
    let name = class_text(slf)?;
    let text = percent_format(slf.py(), template, name)?;
    Ok(text.cast::<PyString>()?.to_cow()?.into_owned())
}

/// Object factory for fill object of class matching fill element, such as _SolidFill for
/// ``<a:solidFill>``; also serves as the base class for all fill classes
#[kit::pyclass(
    name = "_Fill",
    module = "rusty_pptx.dml.fill",
    extends = FillBase,
    subclass,
    frozen
)]
pub struct Fill;
const _: () = assert!(size_of::<Fill>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.fill._Fill", gc)]
impl Fill {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(FillBase).add_subclass(Fill)
    }

    /// Raise TypeError for types that do not override this property.
    #[getter]
    fn back_color<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Err(pyo3::exceptions::PyTypeError::new_err(fill_message(
            slf.as_any(),
            "fill type %s has no background color, call .patterned() first",
        )?))
    }

    /// Raise TypeError for types that do not override this property.
    #[getter]
    fn fore_color<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Err(pyo3::exceptions::PyTypeError::new_err(fill_message(
            slf.as_any(),
            "fill type %s has no foreground color, call .solid() or .patterned() first",
        )?))
    }

    /// Raise TypeError for fills that do not override this property.
    #[getter]
    fn pattern<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Err(pyo3::exceptions::PyTypeError::new_err(fill_message(
            slf.as_any(),
            "fill type %s has no pattern, call .patterned() first",
        )?))
    }

    #[getter]
    #[pyo3(name = "type")]
    fn type_<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let name = class_text(slf.as_any())?;
        let text = percent_format(slf.py(), ".type property must be implemented on %s", name)?;
        Err(PyNotImplementedError::new_err(
            text.cast::<PyString>()?.to_cow()?.into_owned(),
        ))
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        default_object_repr(slf.as_any())
    }
}

#[rustfmt::skip]
macro_rules! fill_subclass {
    ($rust:ident, $name:literal, $id:literal, $member:literal) => {
        #[kit::pyclass(
            name = $name,
            module = "rusty_pptx.dml.fill",
            extends = Fill,
            subclass,
            frozen
        )]
        pub struct $rust;
        const _: () = assert!(size_of::<$rust>() == 0);

        #[guard_macros::guarded_methods]
        #[kit::pymethods($id, gc)]
        impl $rust {
            #[new]
            #[pyo3(signature = (*_args, **_kwargs))]
            fn __new__(
                _args: &Bound<'_, PyTuple>,
                _kwargs: Option<&Bound<'_, PyDict>>,
            ) -> PyClassInitializer<Self> {
                PyClassInitializer::from(FillBase)
                    .add_subclass(Fill)
                    .add_subclass($rust)
            }

            #[getter]
            #[pyo3(name = "type")]
            fn type_<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
                mso(slf.py(), "MSO_FILL", $member)
            }
        }
    };
}

fill_subclass!(BlipFill, "_BlipFill", "pptx.dml.fill._BlipFill", "PICTURE");
fill_subclass!(GrpFill, "_GrpFill", "pptx.dml.fill._GrpFill", "GROUP");
fill_subclass!(NoFill, "_NoFill", "pptx.dml.fill._NoFill", "BACKGROUND");

#[kit::pyclass(
    name = "_NoneFill",
    module = "rusty_pptx.dml.fill",
    extends = Fill,
    subclass,
    frozen
)]
pub struct NoneFill;
const _: () = assert!(size_of::<NoneFill>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.fill._NoneFill", gc)]
impl NoneFill {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(FillBase)
            .add_subclass(Fill)
            .add_subclass(NoneFill)
    }

    #[getter]
    #[pyo3(name = "type")]
    fn type_<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        Ok(slf.py().None().into_bound(slf.py()))
    }
}

/// Proxies an `a:gradFill` element.
#[kit::pyclass(
    name = "_GradFill",
    module = "rusty_pptx.dml.fill",
    extends = Fill,
    subclass,
    frozen
)]
pub struct GradFill;
const _: () = assert!(size_of::<GradFill>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.fill._GradFill", gc)]
impl GradFill {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(FillBase)
            .add_subclass(Fill)
            .add_subclass(GradFill)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [grad_fill] = kit::bind!("pptx.dml.fill._GradFill.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_element", &grad_fill)?;
        slf.setattr("_gradFill", grad_fill)
    }

    /// Angle in float degrees of line of a linear gradient.
    #[getter]
    fn gradient_angle<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        if !eget(&slf.getattr("_gradFill")?, "path")?.is_none() {
            return Err(PyValueError::new_err("not a linear gradient"));
        }
        let lin = eget(&slf.getattr("_gradFill")?, "lin")?;
        if lin.is_none() {
            return Ok(py.None().into_bound(py));
        }
        let clockwise = eget(&lin, "ang")?;
        if clockwise.eq(0.0_f64)? {
            Ok(float(py, 0.0))
        } else {
            float(py, 360.0).sub(clockwise)
        }
    }

    #[setter(gradient_angle)]
    fn set_gradient_angle(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let grad_fill = slf.getattr("_gradFill")?;
        let lin = eget(&grad_fill, "lin")?;
        if lin.is_none() {
            return Err(PyValueError::new_err("not a linear gradient"));
        }
        eset(&lin, "ang", &float(slf.py(), 360.0).sub(value)?)
    }

    #[getter]
    #[pyo3(name = "type")]
    fn type_<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        mso(slf.py(), "MSO_FILL", "GRADIENT")
    }
}

/// Provides access to patterned fill properties.
#[kit::pyclass(
    name = "_PattFill",
    module = "rusty_pptx.dml.fill",
    extends = Fill,
    subclass,
    frozen
)]
pub struct PattFill;
const _: () = assert!(size_of::<PattFill>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.fill._PattFill", gc)]
impl PattFill {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(FillBase)
            .add_subclass(Fill)
            .add_subclass(PattFill)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [patt_fill] = kit::bind!("pptx.dml.fill._PattFill.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_element", &patt_fill)?;
        slf.setattr("_pattFill", patt_fill)
    }

    #[getter]
    fn pattern<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_pattFill")?, "prst")
    }

    #[setter(pattern)]
    fn set_pattern(slf: &Bound<'_, Self>, pattern_type: &Bound<'_, PyAny>) -> PyResult<()> {
        eset(&slf.getattr("_pattFill")?, "prst", pattern_type)
    }

    #[getter]
    #[pyo3(name = "type")]
    fn type_<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        mso(slf.py(), "MSO_FILL", "PATTERNED")
    }
}

/// Provides access to fill properties such as color for solid fills.
#[kit::pyclass(
    name = "_SolidFill",
    module = "rusty_pptx.dml.fill",
    extends = Fill,
    subclass,
    frozen
)]
pub struct SolidFill;
const _: () = assert!(size_of::<SolidFill>() == 0);

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.fill._SolidFill", gc)]
impl SolidFill {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(FillBase)
            .add_subclass(Fill)
            .add_subclass(SolidFill)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [solid_fill] = kit::bind!("pptx.dml.fill._SolidFill.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_solidFill", solid_fill)
    }

    #[getter]
    #[pyo3(name = "type")]
    fn type_<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        mso(slf.py(), "MSO_FILL", "SOLID")
    }
}

/// `_Fill.__new__`: the fill class matching the fill element.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.fill._Fill.__new__")]
#[pyo3(name = "__new__", signature = (*args, **kwargs))]
fn fill_new<'py>(
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [cls, x_fill] = kit::bind!("pptx.dml.fill._Fill.__new__", args, kwargs)?
        .try_into()
        .map_err(|_| wrong_count())?;
    let by_class = element_class(&x_fill)?;
    let mut name = "_Fill";
    if x_fill.is_none() {
        name = "_NoneFill";
    } else {
        for (element, fill) in [
            ("CT_BlipFillProperties", "_BlipFill"),
            ("CT_GradientFillProperties", "_GradFill"),
            ("CT_GroupFillProperties", "_GrpFill"),
            ("CT_NoFillProperties", "_NoFill"),
            ("CT_PatternFillProperties", "_PattFill"),
            ("CT_SolidColorFillProperties", "_SolidFill"),
        ] {
            let hit = match by_class {
                Some(c) => c == element,
                None => {
                    ours(&x_fill).is_none()
                        && x_fill.is_instance(&import(py, "rusty_pptx.oxml.dml.fill", element)?)?
                }
            };
            if hit {
                name = fill;
                break;
            }
        }
    }
    let fill_cls = fill_class(py, name)?;
    super_new(py, "fill_new", py.get_type::<Fill>(), &cls, fill_cls)
}

/// |_GradientStops| object providing access to gradient colors.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.fill._GradFill.gradient_stops")]
fn grad_fill_gradient_stops<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let gs_lst = ecall(&slf.getattr("_gradFill")?, "get_or_add_gsLst")?;
    fill_class(slf.py(), "_GradientStops")?.call1((gs_lst,))
}

fn colour_of<'py>(clr: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    color_class(clr.py(), "ColorFormat")?.call_method1("from_colorchoice_parent", (clr,))
}

/// Return |ColorFormat| object that controls background color.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.fill._PattFill.back_color")]
fn patt_fill_back_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    colour_of(&ecall(&slf.getattr("_pattFill")?, "get_or_add_bgClr")?)
}

/// Return |ColorFormat| object that controls foreground color.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.fill._PattFill.fore_color")]
fn patt_fill_fore_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    colour_of(&ecall(&slf.getattr("_pattFill")?, "get_or_add_fgClr")?)
}

/// Return |ColorFormat| object controlling fill color.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.fill._SolidFill.fore_color")]
fn solid_fill_fore_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    colour_of(&slf.getattr("_solidFill")?)
}

/// Provides access to the current fill properties.
///
/// Also provides methods to change the fill type.
pub struct FillFormat;

fn require_gradient(slf: &Bound<'_, PyAny>) -> PyResult<()> {
    let py = slf.py();
    if slf.getattr("type")?.ne(mso(py, "MSO_FILL", "GRADIENT")?)? {
        return Err(pyo3::exceptions::PyTypeError::new_err(
            "Fill is not of type MSO_FILL_TYPE.GRADIENT",
        ));
    }
    Ok(())
}

#[guard_macros::guarded_methods]
#[kit::mixin("pptx.dml.fill.FillFormat", export = "FillFormat", repr = object)]
impl FillFormat {
    fn __init__(
        slf: &Bound<'_, PyAny>,
        eg_fill_properties_parent: &Bound<'_, PyAny>,
        fill_obj: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        slf.setattr("_xPr", eg_fill_properties_parent)?;
        slf.setattr("_fill", fill_obj)
    }

    /// Return a |FillFormat| instance initialized to the settings contained in
    /// *eg_fillProperties_parent*, which must be an element having EG_FillProperties in its
    /// child element sequence in the XML schema.
    #[classmethod]
    fn from_fill_parent<'py>(
        cls: &Bound<'py, PyAny>,
        eg_fill_properties_parent: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let py = cls.py();
        let fill_elm = eget(eg_fill_properties_parent, "eg_fillProperties")?;
        let fill = fill_class(py, "_Fill")?.call1((fill_elm,))?;
        cls.call1((eg_fill_properties_parent, fill))
    }

    /// Return a |ColorFormat| object representing background color.
    ///
    /// This property is only applicable to pattern fills and lines.
    #[getter]
    fn back_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_fill")?.getattr("back_color")
    }

    /// Sets the fill type to noFill, i.e. transparent.
    fn background(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        let no_fill = ecall(&slf.getattr("_xPr")?, "get_or_change_to_noFill")?;
        slf.setattr("_fill", fill_class(slf.py(), "_NoFill")?.call1((no_fill,))?)
    }

    /// Return a |ColorFormat| instance representing the foreground color of this fill.
    #[getter]
    fn fore_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_fill")?.getattr("fore_color")
    }

    /// Sets the fill type to gradient.
    ///
    /// If the fill is not already a gradient, a default gradient is added. The default gradient
    /// corresponds to the default in the built-in PowerPoint "White" template. This gradient is
    /// linear at angle 90-degrees (upward), with two stops. The first stop is Accent-1 with tint
    /// 100%, shade 100%, and satMod 130%. The second stop is Accent-1 with tint 50%, shade 100%,
    /// and satMod 350%.
    fn gradient(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        let grad_fill = ecall(&slf.getattr("_xPr")?, "get_or_change_to_gradFill")?;
        slf.setattr(
            "_fill",
            fill_class(slf.py(), "_GradFill")?.call1((grad_fill,))?,
        )
    }

    /// Angle in float degrees of line of a linear gradient.
    ///
    /// Read/Write. May be |None|, indicating the angle should be inherited from the style
    /// hierarchy. An angle of 0.0 corresponds to a left-to-right gradient. Increasing angles
    /// represent counter-clockwise rotation of the line, for example 90.0 represents a
    /// bottom-to-top gradient. Raises |TypeError| when the fill type is not
    /// MSO_FILL_TYPE.GRADIENT. Raises |ValueError| for a non-linear gradient (e.g. a radial
    /// gradient).
    #[getter]
    fn gradient_angle<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        require_gradient(slf)?;
        slf.getattr("_fill")?.getattr("gradient_angle")
    }

    #[setter]
    fn set_gradient_angle(slf: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        require_gradient(slf)?;
        slf.getattr("_fill")?.setattr("gradient_angle", value)
    }

    /// |GradientStops| object providing access to stops of this gradient.
    ///
    /// Raises |TypeError| when fill is not gradient (call `fill.gradient()` first). Each stop
    /// represents a color between which the gradient smoothly transitions.
    #[getter]
    fn gradient_stops<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        require_gradient(slf)?;
        slf.getattr("_fill")?.getattr("gradient_stops")
    }

    /// Return member of :ref:`MsoPatternType` indicating fill pattern.
    ///
    /// Raises |TypeError| when fill is not patterned (call `fill.patterned()` first). Returns
    /// |None| if no pattern has been set; PowerPoint may display the default `PERCENT_5` pattern in
    /// this case. Assigning |None| will remove any explicit pattern setting, although relying on
    /// the default behavior is discouraged and may produce rendering differences across client
    /// applications.
    #[getter]
    fn pattern<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_fill")?.getattr("pattern")
    }

    #[setter]
    fn set_pattern(slf: &Bound<'_, PyAny>, pattern_type: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.getattr("_fill")?.setattr("pattern", pattern_type)
    }

    /// Selects the pattern fill type.
    ///
    /// Note that calling this method does not by itself set a foreground or background color of
    /// the pattern. Rather it enables subsequent assignments to properties like fore_color to set
    /// the pattern and colors.
    fn patterned(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        let patt_fill = ecall(&slf.getattr("_xPr")?, "get_or_change_to_pattFill")?;
        slf.setattr(
            "_fill",
            fill_class(slf.py(), "_PattFill")?.call1((patt_fill,))?,
        )
    }

    /// Sets the fill type to solid, i.e. a solid color. Note that calling this method does not
    /// set a color or by itself cause the shape to appear with a solid color fill; rather it
    /// enables subsequent assignments to properties like fore_color to set the color.
    fn solid(slf: &Bound<'_, PyAny>) -> PyResult<()> {
        let solid_fill = ecall(&slf.getattr("_xPr")?, "get_or_change_to_solidFill")?;
        slf.setattr(
            "_fill",
            fill_class(slf.py(), "_SolidFill")?.call1((solid_fill,))?,
        )
    }

    /// The type of this fill, e.g. `MSO_FILL_TYPE.SOLID`.
    #[getter]
    fn r#type<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        slf.getattr("_fill")?.getattr("type")
    }
}

// ----------------------------------------------------------------------------- gradient stops

/// `_GradientStops(Sequence)`: a plain class over `Sequence` alone, as upstream's is, built by the
/// kit with its members as plain functions.
pub struct GradientStops;

#[guard_macros::guarded_methods]
#[kit::mixin(
    "pptx.dml.fill._GradientStops",
    py_bases = ["collections.abc.Sequence"],
    export = "_GradientStops",
    repr = object
)]
impl GradientStops {
    fn __init__(slf: &Bound<'_, PyAny>, gs_lst: &Bound<'_, PyAny>) -> PyResult<()> {
        slf.setattr("_gsLst", gs_lst)
    }

    fn __getitem__<'py>(
        slf: &Bound<'py, PyAny>,
        idx: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let gs = slf.getattr("_gsLst")?.get_item(idx)?;
        fill_class(slf.py(), "_GradientStop")?.call1((gs,))
    }

    #[replaces(1)]
    fn __len__(slf: &Bound<'_, PyAny>) -> PyResult<usize> {
        slf.getattr("_gsLst")?.len()
    }
}

/// A single gradient stop.
///
/// A gradient stop defines a color and a position.
#[kit::pyclass(
    name = "_GradientStop",
    module = "rusty_pptx.dml.fill",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct GradientStop;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.fill._GradientStop", gc)]
impl GradientStop {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(GradientStop)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [gs] = kit::bind!("pptx.dml.fill._GradientStop.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_element", &gs)?;
        slf.setattr("_gs", gs)
    }

    /// Location of stop in gradient path as float between 0.0 and 1.0.
    ///
    /// The value represents a percentage, where 0.0 (0%) represents the start of the path and 1.0
    /// (100%) represents the end of the path. For a linear gradient, these would represent
    /// opposing extents of the filled area.
    #[getter]
    fn position<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_gs")?, "pos")
    }

    #[setter(position)]
    fn set_position(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let number = py.get_type::<PyFloat>().call1((value,))?;
        eset(&slf.getattr("_gs")?, "pos", &number)
    }
}

/// Return |ColorFormat| object controlling stop color.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.fill._GradientStop.color")]
fn gradient_stop_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    colour_of(&slf.getattr("_gs")?)
}

// ----------------------------------------------------------------------------- line

/// Provides access to line properties such as color, style, and width.
///
/// A LineFormat object is typically accessed via the ``.line`` property of a shape such as |Shape|
/// or |Picture|.
#[kit::pyclass(
    name = "LineFormat",
    module = "rusty_pptx.dml.line",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct LineFormat;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.line.LineFormat", gc)]
impl LineFormat {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        LineFormat
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [parent] = kit::bind!("pptx.dml.line.LineFormat.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_parent", parent)
    }

    /// Return value indicating line style.
    ///
    /// Returns a member of :ref:`MsoLineDashStyle` indicating line style, or |None| if no
    /// explicit value has been set. When no explicit value has been set, the line dash style is
    /// inherited from the style hierarchy.
    ///
    /// Assigning |None| removes any existing explicitly-defined dash style.
    #[getter]
    fn dash_style<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let ln = slf.getattr("_ln")?;
        if ln.is_none() {
            return Ok(slf.py().None().into_bound(slf.py()));
        }
        eget(&ln, "prstDash_val")
    }

    #[setter(dash_style)]
    fn set_dash_style(slf: &Bound<'_, Self>, dash_style: &Bound<'_, PyAny>) -> PyResult<()> {
        if dash_style.is_none() {
            let ln = slf.getattr("_ln")?;
            if ln.is_none() {
                return Ok(());
            }
            ecall(&ln, "_remove_prstDash")?;
            ecall(&ln, "_remove_custDash")?;
            return Ok(());
        }
        let ln = slf.call_method0("_get_or_add_ln")?;
        eset(&ln, "prstDash_val", dash_style)
    }

    /// The width of the line expressed as an integer number of :ref:`English Metric Units <EMU>`. The
    /// returned value is an instance of |Length|, a value class having properties such as
    /// `.inches`, `.cm`, and `.pt` for converting the value into convenient units.
    #[getter]
    fn width<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        let py = slf.py();
        let ln = slf.getattr("_ln")?;
        if ln.is_none() {
            return Ok(crate::values::length(py, crate::values::LengthCls::Emu, 0)?.into_bound(py));
        }
        eget(&ln, "w")
    }

    #[setter(width)]
    fn set_width(slf: &Bound<'_, Self>, emu: &Bound<'_, PyAny>) -> PyResult<()> {
        let py = slf.py();
        let zero = 0_i32.into_pyobject(py)?.into_any();
        let emu = if emu.is_none() { &zero } else { emu };
        let ln = slf.call_method0("_get_or_add_ln")?;
        eset(&ln, "w", emu)
    }

    /// Return the ``<a:ln>`` element containing the line format properties in the XML.
    fn _get_or_add_ln<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        ecall(&slf.getattr("_parent")?, "get_or_add_ln")
    }

    #[getter]
    fn _ln<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyAny>> {
        eget(&slf.getattr("_parent")?, "ln")
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        default_object_repr(slf.as_any())
    }
}

/// The |ColorFormat| instance that provides access to the color settings for this line.
/// Essentially a shortcut for ``line.fill.fore_color``. As a side-effect, accessing this
/// property causes the line fill type to be set to ``MSO_FILL.SOLID``. If this sounds risky for
/// your use case, use ``line.fill.type`` to non-destructively discover the existing fill type.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.line.LineFormat.color")]
fn line_format_color<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = slf.py();
    if slf
        .getattr("fill")?
        .getattr("type")?
        .ne(mso(py, "MSO_FILL", "SOLID")?)?
    {
        slf.getattr("fill")?.call_method0("solid")?;
    }
    slf.getattr("fill")?.getattr("fore_color")
}

/// |FillFormat| instance for this line, providing access to fill properties such as
/// foreground color.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.dml.line.LineFormat.fill")]
fn line_format_fill<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let ln = slf.call_method0("_get_or_add_ln")?;
    fill_class(slf.py(), "FillFormat")?.call_method1("from_fill_parent", (ln,))
}

// ----------------------------------------------------------------------------- shadow

/// Provides access to shadow effect on a shape.
#[kit::pyclass(
    name = "ShadowFormat",
    module = "rusty_pptx.dml.effect",
    subclass,
    frozen,
    weakref,
    dict
)]
pub struct ShadowFormat;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.dml.effect.ShadowFormat", gc)]
impl ShadowFormat {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(_args: &Bound<'_, PyTuple>, _kwargs: Option<&Bound<'_, PyDict>>) -> Self {
        ShadowFormat
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [sp_pr] = kit::bind!("pptx.dml.effect.ShadowFormat.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_element", sp_pr)
    }

    /// True if shape inherits shadow settings.
    ///
    /// Read/write. An explicitly-defined shadow setting on a shape causes this property to return
    /// |False|. A shape with no explicitly-defined shadow setting inherits its shadow settings
    /// from the style hierarchy (and so returns |True|).
    ///
    /// Assigning |True| causes any explicitly-defined shadow setting to be removed and
    /// inheritance is restored. Note this has the side-effect of removing **all**
    /// explicitly-defined effects, such as glow and reflection, and restoring inheritance for all
    /// effects on the shape. Assigning |False| causes the inheritance link to be broken and
    /// **no** effects to appear on the shape.
    #[getter]
    fn inherit(slf: &Bound<'_, Self>) -> PyResult<bool> {
        Ok(eget(&slf.getattr("_element")?, "effectLst")?.is_none())
    }

    #[setter(inherit)]
    fn set_inherit(slf: &Bound<'_, Self>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let inherit = value.is_truthy()?;
        let element = slf.getattr("_element")?;
        if inherit {
            ecall(&element, "_remove_effectLst")?;
        } else {
            ecall(&element, "get_or_add_effectLst")?;
        }
        Ok(())
    }

    fn __repr__<'py>(slf: &Bound<'py, Self>) -> PyResult<Bound<'py, PyString>> {
        default_object_repr(slf.as_any())
    }
}

// ----------------------------------------------------------------------------- background

/// Provides access to slide background properties.
///
/// Note that the presence of this object does not by itself imply an explicitly-defined
/// background; a slide with an inherited background still has a |_Background| object.
#[kit::pyclass(
    name = "_Background",
    module = "rusty_pptx.slide",
    extends = ElementProxy,
    subclass,
    frozen,
    weakref
)]
pub struct Background;

#[guard_macros::guarded_methods]
#[kit::pymethods("pptx.slide._Background", gc)]
impl Background {
    #[new]
    #[pyo3(signature = (*_args, **_kwargs))]
    fn __new__(
        _args: &Bound<'_, PyTuple>,
        _kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyClassInitializer<Self> {
        PyClassInitializer::from(ElementProxy::blank()).add_subclass(Background)
    }

    #[pyo3(signature = (*args, **kwargs))]
    fn __init__(
        slf: &Bound<'_, Self>,
        args: &Bound<'_, PyTuple>,
        kwargs: Option<&Bound<'_, PyDict>>,
    ) -> PyResult<()> {
        let [c_sld] = kit::bind!("pptx.slide._Background.__init__", args, kwargs)?
            .try_into()
            .map_err(|_| wrong_count())?;
        slf.setattr("_element", &c_sld)?;
        slf.setattr("_cSld", c_sld)
    }
}

/// |FillFormat| instance for this background.
///
/// This |FillFormat| object is used to interrogate or specify the fill of the slide
/// background.
///
/// Note that accessing this property is potentially destructive. A slide background can also
/// be specified by a background style reference and accessing this property will remove that
/// reference, if present, and replace it with NoFill. This is frequently the case for a slide
/// master background.
///
/// This is also the case when there is no explicitly defined background (background is
/// inherited); merely accessing this property will cause the background to be set to NoFill
/// and the inheritance link will be interrupted. This is frequently the case for a slide
/// background.
///
/// Of course, if you are accessing this property in order to set the fill, then these changes
/// are of no consequence, but the existing background cannot be reliably interrogated using
/// this property unless you have already established it is an explicit fill.
///
/// If the background is already a fill, then accessing this property makes no changes to the
/// current background.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.slide._Background.fill")]
fn background_fill<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let bg_pr = slf.getattr("_cSld")?.call_method0("get_or_add_bgPr")?;
    fill_class(slf.py(), "FillFormat")?.call_method1("from_fill_parent", (bg_pr,))
}

// ----------------------------------------------------------------------------- accessors

/// `Shape.fill`: |FillFormat| instance for this shape.
pub(crate) fn shape_fill_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let sp_pr = eget(&slf.getattr("_sp")?, "spPr")?;
    fill_class(slf.py(), "FillFormat")?.call_method1("from_fill_parent", (sp_pr,))
}

/// `Shape.line`: |LineFormat| instance for this shape.
pub(crate) fn shape_line_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    import(slf.py(), "rusty_pptx.dml.line", "LineFormat")?.call1((slf,))
}

/// The `a:ln` element containing the line format properties such as line color and width.
pub(crate) fn shape_ln_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    eget(&slf.getattr("_sp")?, "ln")
}

/// Return the `a:ln` element containing the line format properties XML for this shape.
pub(crate) fn shape_get_or_add_ln<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    ecall(&slf.getattr("_sp")?, "get_or_add_ln")
}

fn shadow_of<'py>(py: Python<'py>, sp_pr: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    import(py, "rusty_pptx.dml.effect", "ShadowFormat")?.call1((sp_pr,))
}

/// |ShadowFormat| object providing access to shadow for this shape.
pub(crate) fn base_shape_shadow_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    shadow_of(slf.py(), &eget(&slf.getattr("_element")?, "spPr")?)
}

/// |ShadowFormat| object representing shadow effect for this group.
pub(crate) fn group_shape_shadow_of<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    shadow_of(slf.py(), &eget(&slf.getattr("_grpSp")?, "grpSpPr")?)
}

/// Unconditionally raises |NotImplementedError|.
pub(crate) fn graphic_frame_shadow_of<'py>(
    _slf: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    Err(PyNotImplementedError::new_err(
        "shadow property on GraphicFrame not yet supported",
    ))
}

/// |_Background| object providing slide background properties.
pub(crate) fn base_slide_background_of<'py>(
    slf: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let c_sld = eget(&slf.getattr("_element")?, "cSld")?;
    import(slf.py(), "rusty_pptx.slide", "_Background")?.call1((c_sld,))
}

/// |True| if this slide inherits the slide master background.
pub(crate) fn slide_follow_master_background_of(slf: &Bound<'_, PyAny>) -> PyResult<bool> {
    Ok(slf.getattr("_element")?.getattr("bg")?.is_none())
}

#[rustfmt::skip]
macro_rules! accessor {
    ($entry:ident, $body:ident, $name:literal) => {
        #[guard_macros::guarded]
        #[kit::pyfunction]
        #[pyo3(name = $name)]
        fn $entry<'py>(slf: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
            $body(slf)
        }
    };
}

accessor!(shape_fill, shape_fill_of, "fill");
accessor!(shape_line, shape_line_of, "line");
accessor!(base_shape_shadow, base_shape_shadow_of, "shadow");
accessor!(group_shape_shadow, group_shape_shadow_of, "shadow");
accessor!(graphic_frame_shadow, graphic_frame_shadow_of, "shadow");
accessor!(
    base_slide_background,
    base_slide_background_of,
    "background"
);

// ----------------------------------------------------------------------------- oxml hand members

use crate::element::{self, Element};
use crate::oxml_hand::Hand;

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("_BaseColorElement", "add_lumMod") => {
            Hand::Method("_BaseColorElement.add_lumMod", add_lum_mod)
        }
        ("_BaseColorElement", "add_lumOff") => {
            Hand::Method("_BaseColorElement.add_lumOff", add_lum_off)
        }
        ("_BaseColorElement", "clear_lum") => Hand::EngineMethod("_BaseColorElement.clear_lum"),
        ("CT_BlipFillProperties", "crop") => Hand::Method("CT_BlipFillProperties.crop", crop),
        ("CT_GradientFillProperties", "new_gradFill") => {
            Hand::EngineMethod("CT_GradientFillProperties.new_gradFill")
        }
        ("CT_GradientFillProperties", "_new_gsLst") => {
            Hand::EngineMethod("CT_GradientFillProperties._new_gsLst")
        }
        ("CT_GradientStopList", "new_gsLst") => Hand::EngineMethod("CT_GradientStopList.new_gsLst"),
        ("CT_PatternFillProperties", "_new_bgClr") => {
            Hand::EngineMethod("CT_PatternFillProperties._new_bgClr")
        }
        ("CT_PatternFillProperties", "_new_fgClr") => {
            Hand::EngineMethod("CT_PatternFillProperties._new_fgClr")
        }
        ("CT_Background", "add_noFill_bgPr") => Hand::EngineMethod("CT_Background.add_noFill_bgPr"),
        ("CT_BackgroundProperties", "_new_gradFill") => {
            Hand::EngineMethod("CT_BackgroundProperties._new_gradFill")
        }
        _ => return None,
    })
}

fn add_luminance<'py>(
    el: &Bound<'py, PyAny>,
    method: &'static str,
    add_child: &'static str,
    value: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    if value.is_exact_instance_of::<PyFloat>() || value.is_exact_instance_of::<PyInt>() {
        return ecall1(el, method, value);
    }
    let Some(element) = ours(el) else {
        return el.call_method1(method, (value,));
    };
    let py = el.py();
    let (loc, child) = element.get().write_at(py, move |doc, node| {
        let target = engine::class_of(doc, node)?.and_then(|class| engine::resolve(class, method));
        let adder = match target {
            Some(engine::Target::Hand { class, .. })
                if CLASSES[class].name == "_BaseColorElement" =>
            {
                add_child
            }
            _ => method,
        };
        let result = engine::call(doc, node, BASEOXMLELEMENT, adder, Arg::None)?;
        generated(doc, result)
    })?;
    // Append first, then use the attribute setter's lazy text conversion. Any requested
    // formatting runs outside the document lock without repeating the append.
    let child = generated_py(py, loc, child)?;
    eset(&child, "val", value)?;
    Ok(child)
}

fn add_lum_mod<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [value] = kit::bind!(
        "pptx.oxml.dml.color._BaseColorElement.add_lumMod",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    add_luminance(el.as_any(), "add_lumMod", "_add_lumMod", &value)
}

fn add_lum_off<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [value] = kit::bind!(
        "pptx.oxml.dml.color._BaseColorElement.add_lumOff",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    add_luminance(el.as_any(), "add_lumOff", "_add_lumOff", &value)
}

static UNPACK4: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// `a, b, c, d = cropping`, run by the interpreter itself: it reads at most five items and words
/// every failure (and names the types) as the running CPython does.
fn unpack4<'py>(item: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyTuple>> {
    let py = item.py();
    let function = UNPACK4.get_or_try_init(py, || -> PyResult<Py<PyAny>> {
        let module = kit::source::module(
            py,
            c"def unpack4(cropping):\n    a, b, c, d = cropping\n    return a, b, c, d\n",
            c"rusty_pptx/dml.rs",
            c"_unpack4",
        )?;
        Ok(module.getattr("unpack4")?.unbind())
    })?;
    Ok(function.bind(py).call1((item,))?.cast_into::<PyTuple>()?)
}

/// `CT_BlipFillProperties.crop(cropping)`: set an `a:srcRect` child to crop according to
/// *cropping* values. The child is added first and the four values are then assigned in turn.
fn crop<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [cropping] = kit::bind!(
        "pptx.oxml.dml.fill.CT_BlipFillProperties.crop",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let src_rect = ecall(el.as_any(), "_add_srcRect")?;
    let values = unpack4(&cropping)?;
    for (side, value) in ["l", "t", "r", "b"].into_iter().zip(values.iter()) {
        eset(&src_rect, side, &value)?;
    }
    Ok(py.None().into_bound(py))
}

/// `CT_GradientFillProperties.new_gradFill()`: the default gradient subtree.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.dml.fill.CT_GradientFillProperties.new_gradFill")]
#[pyo3(name = "new_gradFill", signature = (cls, *args, **kwargs))]
fn ct_gradient_fill_new_grad_fill<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    kit::bind!(
        "pptx.oxml.dml.fill.CT_GradientFillProperties.new_gradFill",
        args,
        kwargs
    )?;
    element::parse_xml(
        py,
        PyString::new(py, rusty_pptx_core::shapes::GRAD_FILL_TMPL).as_any(),
    )
}

/// `CT_GradientStopList.new_gsLst()`: the default stop-list subtree.
#[guard_macros::guarded]
#[kit::pyfunction("pptx.oxml.dml.fill.CT_GradientStopList.new_gsLst")]
#[pyo3(name = "new_gsLst", signature = (cls, *args, **kwargs))]
fn ct_gradient_stop_list_new_gs_lst<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    kit::bind!(
        "pptx.oxml.dml.fill.CT_GradientStopList.new_gsLst",
        args,
        kwargs
    )?;
    element::parse_xml(
        py,
        PyString::new(py, &rusty_pptx_core::dml::gs_lst_xml()).as_any(),
    )
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    let py = m.py();
    kit::register::<ColorBase>(m)?;
    kit::register::<Color>(m)?;
    kit::register::<HslColor>(m)?;
    kit::register::<NoneColor>(m)?;
    kit::register::<PrstColor>(m)?;
    kit::register::<SchemeColor>(m)?;
    kit::register::<ScRgbColor>(m)?;
    kit::register::<SRgbColor>(m)?;
    kit::register::<SysColor>(m)?;
    kit::register_mixin::<ColorFormat>(m)?;
    kit::register::<FillBase>(m)?;
    kit::register::<Fill>(m)?;
    kit::register::<BlipFill>(m)?;
    kit::register::<GradFill>(m)?;
    kit::register::<GrpFill>(m)?;
    kit::register::<NoFill>(m)?;
    kit::register::<NoneFill>(m)?;
    kit::register::<PattFill>(m)?;
    kit::register::<SolidFill>(m)?;
    kit::register_mixin::<FillFormat>(m)?;
    kit::register_mixin::<GradientStops>(m)?;
    kit::register::<GradientStop>(m)?;
    kit::register::<LineFormat>(m)?;
    kit::register::<ShadowFormat>(m)?;
    kit::register::<Background>(m)?;
    plain_name(&py.get_type::<ColorBase>())?;
    plain_name(&py.get_type::<Color>())?;
    plain_name(&py.get_type::<HslColor>())?;
    plain_name(&py.get_type::<NoneColor>())?;
    plain_name(&py.get_type::<PrstColor>())?;
    plain_name(&py.get_type::<SchemeColor>())?;
    plain_name(&py.get_type::<ScRgbColor>())?;
    plain_name(&py.get_type::<SRgbColor>())?;
    plain_name(&py.get_type::<SysColor>())?;
    plain_name(&py.get_type::<FillBase>())?;
    plain_name(&py.get_type::<Fill>())?;
    plain_name(&py.get_type::<BlipFill>())?;
    plain_name(&py.get_type::<GradFill>())?;
    plain_name(&py.get_type::<GrpFill>())?;
    plain_name(&py.get_type::<NoFill>())?;
    plain_name(&py.get_type::<NoneFill>())?;
    plain_name(&py.get_type::<PattFill>())?;
    plain_name(&py.get_type::<SolidFill>())?;
    plain_name(&py.get_type::<GradientStop>())?;
    plain_name(&py.get_type::<LineFormat>())?;
    plain_name(&py.get_type::<ShadowFormat>())?;
    plain_name(&py.get_type::<Background>())?;

    kit::install_factory(
        m,
        &py.get_type::<Color>(),
        &[
            py.get_type::<HslColor>(),
            py.get_type::<NoneColor>(),
            py.get_type::<PrstColor>(),
            py.get_type::<SchemeColor>(),
            py.get_type::<ScRgbColor>(),
            py.get_type::<SRgbColor>(),
            py.get_type::<SysColor>(),
        ],
        color_new_kit,
    )?;
    kit::install_factory(
        m,
        &py.get_type::<Fill>(),
        &[
            py.get_type::<BlipFill>(),
            py.get_type::<GradFill>(),
            py.get_type::<GrpFill>(),
            py.get_type::<NoFill>(),
            py.get_type::<NoneFill>(),
            py.get_type::<PattFill>(),
            py.get_type::<SolidFill>(),
        ],
        fill_new_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_gradient_fill_properties_new_grad_fill",
        ct_gradient_fill_new_grad_fill_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_gradient_stop_list_new_gs_lst",
        ct_gradient_stop_list_new_gs_lst_kit,
    )?;
    kit::register_function_as(m, "_grad_fill_gradient_stops", grad_fill_gradient_stops_kit)?;
    kit::register_function_as(m, "_patt_fill_back_color", patt_fill_back_color_kit)?;
    kit::register_function_as(m, "_patt_fill_fore_color", patt_fill_fore_color_kit)?;
    kit::register_function_as(m, "_solid_fill_fore_color", solid_fill_fore_color_kit)?;
    kit::register_function_as(m, "_gradient_stop_color", gradient_stop_color_kit)?;
    kit::register_function_as(m, "_line_format_color", line_format_color_kit)?;
    kit::register_function_as(m, "_line_format_fill", line_format_fill_kit)?;
    kit::register_function_as(m, "_background_fill", background_fill_kit)?;
    kit::register_function_as(m, "_shape_fill", shape_fill_kit)?;
    kit::register_function_as(m, "_shape_line", shape_line_kit)?;
    kit::register_function_as(m, "_base_shape_shadow", base_shape_shadow_kit)?;
    kit::register_function_as(m, "_group_shape_shadow", group_shape_shadow_kit)?;
    kit::register_function_as(m, "_graphic_frame_shadow", graphic_frame_shadow_kit)?;
    kit::register_function_as(m, "_base_slide_background", base_slide_background_kit)?;
    Ok(())
}
