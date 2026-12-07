//! The hand-written members of the table and graphic-frame element classes that take Python
//! arguments or build elements: the factories (`new_tbl`, `new_graphicFrame`...), `tc`, `iter_tcs` and
//! the adders. The members core answers (`firstRow`, `col_idx`, `graphicData_uri`...) are routed to the
//! engine's overrides by `Hand::Engine`.

use pyo3::prelude::*;
use pyo3::types::{PyDict, PyString, PyTuple};
use rusty_pptx_core::table as core;

use crate::convert::percent_format;
use crate::dml::{ecall, ecall1, eget, eset};
use crate::element::{self, Element};
use crate::kit;
use crate::kit::args::{bind_class, bind_required};
use crate::oxml_hand::Hand;
use crate::oxml_shapes::engine_call;
use crate::table::TableIter;

fn wrong_count() -> PyErr {
    pyo3::exceptions::PyRuntimeError::new_err("argument binding returned the wrong count")
}

fn unpack<'py, const N: usize>(
    class: bool,
    qualified: &str,
    names: &[&str; N],
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<[Bound<'py, PyAny>; N]> {
    let bound = if class {
        bind_class(qualified, names, args, kwargs)?
    } else {
        bind_required(qualified, names, args, kwargs)?
    };
    bound.try_into().map_err(|_| wrong_count())
}

fn builtin<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import("builtins")?.getattr(name)
}

fn module_class<'py>(py: Python<'py>, module: &str, name: &str) -> PyResult<Bound<'py, PyAny>> {
    py.import(module)?.getattr(name)
}

fn emu<'py>(py: Python<'py>, value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    module_class(py, "rusty_pptx.util", "Emu")?.call1((value,))
}

fn parse_xml<'py>(py: Python<'py>, xml: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    element::parse_xml(py, xml)
}

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_Table", "bandCol") => Hand::Settable(band_col, set_band_col),
        ("CT_Table", "bandRow") => Hand::Settable(band_row, set_band_row),
        ("CT_Table", "firstCol") => Hand::Settable(first_col, set_first_col),
        ("CT_Table", "firstRow") => Hand::Settable(first_row, set_first_row),
        ("CT_Table", "lastCol") => Hand::Settable(last_col, set_last_col),
        ("CT_Table", "lastRow") => Hand::Settable(last_row, set_last_row),
        ("CT_Table", "tc") => Hand::Method("CT_Table.tc", tbl_tc),
        ("CT_Table", "iter_tcs") => Hand::Method("CT_Table.iter_tcs", iter_tcs),
        ("CT_Table", "add_tr") => Hand::Method("CT_Table.add_tr", add_tr),
        ("CT_Table", "new_tbl") => {
            Hand::Method("CT_Table.new_tbl", |el, a, k| new_tbl(el.as_any(), a, k))
        }
        ("CT_Table", "_tbl_tmpl") => Hand::Method("CT_Table._tbl_tmpl", |el, a, k| {
            kit::bind!("pptx.oxml.table.CT_Table._tbl_tmpl", a, k)?;
            Ok(PyString::new(el.py(), core::TBL_TMPL).into_any())
        }),
        ("CT_Table", "_get_boolean_property") => {
            Hand::Method("CT_Table._get_boolean_property", get_boolean_property)
        }
        ("CT_Table", "_set_boolean_property") => {
            Hand::Method("CT_Table._set_boolean_property", set_boolean_property)
        }
        ("CT_TableGrid", "add_gridCol") => Hand::Method("CT_TableGrid.add_gridCol", add_grid_col),
        ("CT_TableRow", "row_idx") => Hand::Engine { settable: false },
        ("CT_TableRow", "add_tc") => Hand::EngineMethod("CT_TableRow.add_tc"),
        ("CT_TableRow", "_new_tc") => Hand::EngineMethod("CT_TableRow._new_tc"),
        (
            "CT_TableCell",
            "is_merge_origin" | "is_spanned" | "col_idx" | "row_idx" | "tbl" | "text",
        ) => Hand::Engine { settable: false },
        ("CT_TableCell", "anchor" | "marL" | "marR" | "marT" | "marB") => {
            Hand::Engine { settable: true }
        }
        ("CT_TableCell", "_new_txBody") => Hand::EngineMethod("CT_TableCell._new_txBody"),
        ("CT_TableCell", "new") => Hand::Method("CT_TableCell.new", |el, a, k| {
            kit::bind!("pptx.oxml.table.CT_TableCell.new", a, k)?;
            parse_xml(el.py(), PyString::new(el.py(), core::TC_TMPL).as_any())
        }),
        ("CT_TableCell", "append_ps_from") => {
            Hand::Method("CT_TableCell.append_ps_from", append_ps_from)
        }
        ("CT_TableCell", "_get_marX") => Hand::Method("CT_TableCell._get_marX", get_mar_x),
        ("CT_TableCell", "_set_marX") => Hand::Method("CT_TableCell._set_marX", set_mar_x),
        ("CT_TableCellProperties", "_new_gradFill") => {
            Hand::EngineMethod("CT_TableCellProperties._new_gradFill")
        }
        ("CT_GraphicalObject", "chart") => Hand::Engine { settable: false },
        (
            "CT_GraphicalObjectData",
            "_oleObj" | "blob_rId" | "is_embedded_ole_obj" | "progId" | "showAsIcon",
        ) => Hand::Engine { settable: false },
        (
            "CT_GraphicalObjectFrame",
            "chart"
            | "chart_rId"
            | "graphicData"
            | "graphicData_uri"
            | "has_oleobj"
            | "is_embedded_ole_obj",
        ) => Hand::Engine { settable: false },
        ("CT_GraphicalObjectFrame", "new_graphicFrame") => {
            Hand::Method("CT_GraphicalObjectFrame.new_graphicFrame", |el, a, k| {
                new_graphic_frame(el.as_any(), a, k)
            })
        }
        ("CT_GraphicalObjectFrame", "new_table_graphicFrame") => Hand::Method(
            "CT_GraphicalObjectFrame.new_table_graphicFrame",
            |el, a, k| new_table_graphic_frame(el.as_any(), a, k),
        ),
        ("CT_GraphicalObjectFrame", "new_chart_graphicFrame") => Hand::Method(
            "CT_GraphicalObjectFrame.new_chart_graphicFrame",
            |el, a, k| new_chart_graphic_frame(el.as_any(), a, k),
        ),
        ("CT_GraphicalObjectFrame", "new_ole_object_graphicFrame") => Hand::Method(
            "CT_GraphicalObjectFrame.new_ole_object_graphicFrame",
            |el, a, k| new_ole_object_graphic_frame(el.as_any(), a, k),
        ),
        ("CT_OleObject", "is_embedded") => Hand::Engine { settable: false },
        ("CT_GroupShape", "add_table") => Hand::Method("CT_GroupShape.add_table", add_table),
        _ => return None,
    })
}

// ------------------------------------------------------------------------------------ CT_Table

/// `CT_Table.<flag> = value`: `value not in (True, False)` is looked at here, where a tuple is still a
/// tuple for the `%` that words the error.
pub(crate) fn set_table_boolean(
    el: &Bound<'_, PyAny>,
    member: &'static str,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = el.py();
    if !PyTuple::new(py, [true, false])?.contains(value)? {
        let message = percent_format(
            py,
            "assigned value must be either True or False, got %s",
            value,
        )?;
        return Err(pyo3::exceptions::PyValueError::new_err((message.unbind(),)));
    }
    eset(el, member, value)
}

macro_rules! table_flag {
    ($get:ident, $set:ident, $member:literal) => {
        fn $get<'py>(el: &Bound<'py, Element>) -> PyResult<Bound<'py, PyAny>> {
            engine_call(el, $member)
        }

        fn $set(el: &Bound<'_, Element>, value: &Bound<'_, PyAny>) -> PyResult<()> {
            set_table_boolean(el.as_any(), $member, value)
        }
    };
}

table_flag!(band_col, set_band_col, "bandCol");
table_flag!(band_row, set_band_row, "bandRow");
table_flag!(first_col, set_first_col, "firstCol");
table_flag!(first_row, set_first_row, "firstRow");
table_flag!(last_col, set_last_col, "lastCol");
table_flag!(last_row, set_last_row, "lastRow");

/// `self.tr_lst[row_idx].tc_lst[col_idx]`.
fn tbl_tc<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [row_idx, col_idx] = unpack(false, "CT_Table.tc", &["row_idx", "col_idx"], args, kwargs)?;
    eget(&engine_call(el, "tr_lst")?.get_item(row_idx)?, "tc_lst")?.get_item(col_idx)
}

fn iter_tcs<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    bind_required("CT_Table.iter_tcs", &[], args, kwargs)?;
    let py = el.py();
    let rows = engine_call(el, "tr_lst")?.try_iter()?.into_any().unbind();
    let iter = kit::new(py, TableIter::over_rows(rows, crate::table::ITER_TCS))?;
    crate::table::wrap_table_generator(py, iter.into_any(), crate::table::ITER_TCS)
}

fn add_tr<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [height] = unpack(false, "CT_Table.add_tr", &["height"], args, kwargs)?;
    ecall1(el.as_any(), "add_tr", &height)
}

fn add_grid_col<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let [width] = unpack(false, "CT_TableGrid.add_gridCol", &["width"], args, kwargs)?;
    ecall1(el.as_any(), "add_gridCol", &width)
}

fn get_boolean_property<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [propname] = unpack(
        false,
        "CT_Table._get_boolean_property",
        &["propname"],
        args,
        kwargs,
    )?;
    let tbl_pr = eget(el.as_any(), "tblPr")?;
    if tbl_pr.is_none() {
        return Ok(pyo3::types::PyBool::new(py, false).to_owned().into_any());
    }
    let propval = get_by_name(&tbl_pr, &propname)?;
    let table = PyDict::new(py);
    table.set_item(true, true)?;
    table.set_item(false, false)?;
    table.set_item(py.None(), false)?;
    table.as_any().get_item(propval)
}

fn set_boolean_property<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [propname, value] = unpack(
        false,
        "CT_Table._set_boolean_property",
        &["propname", "value"],
        args,
        kwargs,
    )?;
    let allowed = PyTuple::new(py, [true, false])?;
    if !allowed.contains(&value)? {
        let message = percent_format(
            py,
            "assigned value must be either True or False, got %s",
            &value,
        )?;
        return Err(pyo3::exceptions::PyValueError::new_err((message.unbind(),)));
    }
    let tbl_pr = ecall(el.as_any(), "get_or_add_tblPr")?;
    set_by_name(&tbl_pr, &propname, &value)?;
    Ok(py.None().into_bound(py))
}

/// Whether the class of `el` declares `name`; any other name is handled by the proxy object itself.
fn known_member(el: &Bound<'_, Element>, name: &str) -> PyResult<bool> {
    let name = name.to_owned();
    el.get().read(el.py(), move |doc, n| {
        Ok(rusty_pptx_core::oxml::engine::class_of(doc, n)?
            .is_some_and(|c| rusty_pptx_core::oxml::engine::resolve(c, &name).is_some()))
    })
}

/// `getattr(el, name)`, through core's engine for a name that is a str.
fn get_by_name<'py>(
    el: &Bound<'py, PyAny>,
    name: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    match (crate::slide::ours(el), name.cast::<PyString>()) {
        (Some(e), Ok(name)) if known_member(&e, &name.to_cow()?)? => {
            engine_call(&e, &name.to_cow()?)
        }
        _ => builtin(py, "getattr")?.call1((el, name)),
    }
}

/// `setattr(el, name, value)`, through core's engine for a name that is a str.
fn set_by_name(
    el: &Bound<'_, PyAny>,
    name: &Bound<'_, PyAny>,
    value: &Bound<'_, PyAny>,
) -> PyResult<()> {
    let py = el.py();
    match (crate::slide::ours(el), name.cast::<PyString>()) {
        (Some(e), Ok(name)) if known_member(&e, &name.to_cow()?)? => {
            crate::oxml_shapes::engine_set(&e, &name.to_cow()?, value)
        }
        _ => builtin(py, "setattr")?.call1((el, name, value)).map(drop),
    }
}

/// `CT_Table.new_tbl(rows, cols, width, height, tableStyleId=None)`.
fn new_tbl<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let given = kit::bind!("pptx.oxml.table.CT_Table.new_tbl", args, kwargs)?;
    let [Some(rows), Some(cols), Some(width), Some(height), style] = &given[..] else {
        return Err(wrong_count());
    };
    let style = match style {
        Some(s) if !s.is_none() => s.clone(),
        _ => PyString::new(py, core::DEFAULT_TABLE_STYLE_ID).into_any(),
    };
    let xml = cls.call_method0("_tbl_tmpl")?.rem(style)?;
    let tbl = parse_xml(py, &xml)?;

    let mut rowheight = height.floor_div(rows)?;
    let mut colwidth = width.floor_div(cols)?;
    let range = builtin(py, "range")?;
    let one = 1_i32;
    for col in crate::kit::iter::interruptible(&range.call1((cols,))?)? {
        let col = col?;
        if col.eq(cols.sub(one)?)? {
            colwidth = width.sub(cols.sub(one)?.mul(&colwidth)?)?;
        }
        let kw = PyDict::new(py);
        kw.set_item("width", emu(py, &colwidth)?)?;
        eget(&tbl, "tblGrid")?.call_method("add_gridCol", (), Some(&kw))?;
    }
    for row in crate::kit::iter::interruptible(&range.call1((rows,))?)? {
        let row = row?;
        if row.eq(rows.sub(one)?)? {
            rowheight = height.sub(rows.sub(one)?.mul(&rowheight)?)?;
        }
        let kw = PyDict::new(py);
        kw.set_item("height", emu(py, &rowheight)?)?;
        let tr = tbl.call_method("add_tr", (), Some(&kw))?;
        for _ in crate::kit::iter::interruptible(&range.call1((cols,))?)? {
            tr.call_method0("add_tc")?;
        }
    }
    Ok(tbl)
}

// ------------------------------------------------------------------------------ CT_TableCell

/// `CT_TableCell.append_ps_from(spanned_tc)`.
fn append_ps_from<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [spanned_tc] = unpack(
        false,
        "CT_TableCell.append_ps_from",
        &["spanned_tc"],
        args,
        kwargs,
    )?;
    let source = ecall(&spanned_tc, "get_or_add_txBody")?;
    let target = ecall(el.as_any(), "get_or_add_txBody")?;
    if eget(&source, "is_empty")?.is_truthy()? {
        return Ok(py.None().into_bound(py));
    }
    if eget(&target, "is_empty")?.is_truthy()? {
        ecall(&target, "clear_content")?;
    }
    for p in eget(&source, "p_lst")?.try_iter()? {
        target.call_method1("append", (p?,))?;
    }
    ecall(&source, "unclear_content")?;
    ecall(&target, "unclear_content")?;
    Ok(py.None().into_bound(py))
}

fn get_mar_x<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [attr_name, default] = unpack(
        false,
        "CT_TableCell._get_marX",
        &["attr_name", "default"],
        args,
        kwargs,
    )?;
    let tc_pr = eget(el.as_any(), "tcPr")?;
    if tc_pr.is_none() {
        return emu(py, &default);
    }
    let raw = tc_pr.call_method1("get", (attr_name, &default))?;
    emu(py, &builtin(py, "int")?.call1((raw,))?)
}

fn set_mar_x<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [mar_x, value] = unpack(
        false,
        "CT_TableCell._set_marX",
        &["marX", "value"],
        args,
        kwargs,
    )?;
    if value.is_none() && eget(el.as_any(), "tcPr")?.is_none() {
        return Ok(py.None().into_bound(py));
    }
    let tc_pr = ecall(el.as_any(), "get_or_add_tcPr")?;
    set_by_name(&tc_pr, &mar_x, &value)?;
    Ok(py.None().into_bound(py))
}

// -------------------------------------------------------------------------- graphic frames

pub(crate) fn format_xml_str<'py>(value: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyString>> {
    builtin(value.py(), "format")?
        .call1((value, ""))?
        .cast_into::<PyString>()
        .map_err(Into::into)
}

pub(crate) fn xml_utf8(s: &Bound<'_, PyString>) -> PyResult<String> {
    match s.to_cow() {
        Ok(cow) => Ok(cow.into_owned()),
        Err(_) => Err(crate::errors::to_py_err(
            s.py(),
            rusty_pptx_core::error::Error::XmlSyntax {
                msg: "Invalid bytes in character encoding".to_owned(),
                line: 1,
                col: 1,
                code: 81,
                log: Vec::new(),
                input: None,
            },
        )),
    }
}

fn text_of(value: &Bound<'_, PyAny>) -> PyResult<String> {
    let s = format_xml_str(value)?;
    xml_utf8(&s)
}

macro_rules! graphic_frame_xml {
    ($($arg:tt)*) => {
        format!(
            concat!(
    "<p:graphicFrame {ns}>\n",
    "  <p:nvGraphicFramePr>\n",
    "    <p:cNvPr id=\"{id_}\" name=\"{name}\"/>\n",
    "    <p:cNvGraphicFramePr>\n",
    "      <a:graphicFrameLocks noGrp=\"1\"/>\n",
    "    </p:cNvGraphicFramePr>\n",
    "    <p:nvPr/>\n",
    "  </p:nvGraphicFramePr>\n",
    "  <p:xfrm>\n",
    "    <a:off x=\"{x}\" y=\"{y}\"/>\n",
    "    <a:ext cx=\"{cx}\" cy=\"{cy}\"/>\n",
    "  </p:xfrm>\n",
    "  <a:graphic>\n",
    "    <a:graphicData/>\n",
    "  </a:graphic>\n",
    "</p:graphicFrame>"
            ),
            $($arg)*
        )
    };
}

/// `CT_GraphicalObjectFrame.new_graphicFrame(id_, name, x, y, cx, cy)`.
fn new_graphic_frame<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let [id_, name, x, y, cx, cy] = kit::bind!(
        "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_graphicFrame",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let (id_, name, x, y, cx, cy) = (
        format_xml_str(&id_)?,
        format_xml_str(&name)?,
        format_xml_str(&x)?,
        format_xml_str(&y)?,
        format_xml_str(&cx)?,
        format_xml_str(&cy)?,
    );
    let xml = graphic_frame_xml!(
        ns = rusty_pptx_core::shapes::NSDECLS_AP,
        id_ = xml_utf8(&id_)?,
        name = xml_utf8(&name)?,
        x = xml_utf8(&x)?,
        y = xml_utf8(&y)?,
        cx = xml_utf8(&cx)?,
        cy = xml_utf8(&cy)?,
    );
    parse_xml(py, PyString::new(py, &xml).as_any())
}

fn graphic_data<'py>(frame: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    eget(&eget(frame, "graphic")?, "graphicData")
}

/// `CT_GraphicalObjectFrame.new_table_graphicFrame(id_, name, rows, cols, x, y, cx, cy)`.
fn new_table_graphic_frame<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let [id_, name, rows, cols, x, y, cx, cy] = kit::bind!(
        "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_table_graphicFrame",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let frame = cls.call_method1("new_graphicFrame", (id_, name, x, y, &cx, &cy))?;
    eset(
        &graphic_data(&frame)?,
        "uri",
        PyString::new(py, core::GRAPHIC_DATA_URI_TABLE).as_any(),
    )?;
    let tbl = module_class(py, "rusty_pptx.oxml.table", "CT_Table")?
        .call_method1("new_tbl", (rows, cols, cx, cy))?;
    graphic_data(&frame)?.call_method1("append", (tbl,))?;
    Ok(frame)
}

/// `CT_GraphicalObjectFrame.new_chart_graphicFrame(id_, name, rId, x, y, cx, cy)`.
fn new_chart_graphic_frame<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    let [id_, name, r_id, x, y, cx, cy] = kit::bind!(
        "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_chart_graphicFrame",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let frame = module_class(
        py,
        "rusty_pptx.oxml.shapes.graphfrm",
        "CT_GraphicalObjectFrame",
    )?
    .call_method1("new_graphicFrame", (id_, name, x, y, cx, cy))?;
    let data = graphic_data(&frame)?;
    eset(
        &data,
        "uri",
        PyString::new(py, core::GRAPHIC_DATA_URI_CHART).as_any(),
    )?;
    let xml = format!(
        "<c:chart xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\" r:id=\"{}\"/>",
        text_of(&r_id)?
    );
    data.call_method1(
        "append",
        (parse_xml(py, PyString::new(py, &xml).as_any())?,),
    )?;
    Ok(frame)
}

/// `CT_GraphicalObjectFrame.new_ole_object_graphicFrame(...)`.
fn new_ole_object_graphic_frame<'py>(
    _cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = args.py();
    let [
        id_,
        name,
        ole_object_r_id,
        prog_id,
        icon_r_id,
        x,
        y,
        cx,
        cy,
        img_w,
        img_h,
    ] = kit::bind!(
        "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_ole_object_graphicFrame",
        args,
        kwargs
    )?
    .try_into()
    .map_err(|_| wrong_count())?;
    let id_ = format_xml_str(&id_)?;
    let name = format_xml_str(&name)?;
    let x1 = format_xml_str(&x)?;
    let y1 = format_xml_str(&y)?;
    let cx1 = format_xml_str(&cx)?;
    let cy1 = format_xml_str(&cy)?;
    let ole = format_xml_str(&ole_object_r_id)?;
    let img_w = format_xml_str(&img_w)?;
    let img_h = format_xml_str(&img_h)?;
    let prog = format_xml_str(&prog_id)?;
    let icon = format_xml_str(&icon_r_id)?;
    let x2 = format_xml_str(&x)?;
    let y2 = format_xml_str(&y)?;
    let cx2 = format_xml_str(&cx)?;
    let cy2 = format_xml_str(&cy)?;
    let xml = format!(
        concat!(
            "<p:graphicFrame {ns}>\n",
            "  <p:nvGraphicFramePr>\n",
            "    <p:cNvPr id=\"{id_}\" name=\"{name}\"/>\n",
            "    <p:cNvGraphicFramePr>\n",
            "      <a:graphicFrameLocks noGrp=\"1\"/>\n",
            "    </p:cNvGraphicFramePr>\n",
            "    <p:nvPr/>\n",
            "  </p:nvGraphicFramePr>\n",
            "  <p:xfrm>\n",
            "    <a:off x=\"{x1}\" y=\"{y1}\"/>\n",
            "    <a:ext cx=\"{cx1}\" cy=\"{cy1}\"/>\n",
            "  </p:xfrm>\n",
            "  <a:graphic>\n",
            "    <a:graphicData",
            "        uri=\"http://schemas.openxmlformats.org/presentationml/2006/ole\">\n",
            "      <p:oleObj showAsIcon=\"1\"",
            "                r:id=\"{ole}\"",
            "                imgW=\"{img_w}\"",
            "                imgH=\"{img_h}\"",
            "                progId=\"{prog}\">\n",
            "        <p:embed/>\n",
            "        <p:pic>\n",
            "          <p:nvPicPr>\n",
            "            <p:cNvPr id=\"0\" name=\"\"/>\n",
            "            <p:cNvPicPr/>\n",
            "            <p:nvPr/>\n",
            "          </p:nvPicPr>\n",
            "          <p:blipFill>\n",
            "            <a:blip r:embed=\"{icon}\"/>\n",
            "            <a:stretch>\n",
            "              <a:fillRect/>\n",
            "            </a:stretch>\n",
            "          </p:blipFill>\n",
            "          <p:spPr>\n",
            "            <a:xfrm>\n",
            "              <a:off x=\"{x2}\" y=\"{y2}\"/>\n",
            "              <a:ext cx=\"{cx2}\" cy=\"{cy2}\"/>\n",
            "            </a:xfrm>\n",
            "            <a:prstGeom prst=\"rect\">\n",
            "              <a:avLst/>\n",
            "            </a:prstGeom>\n",
            "          </p:spPr>\n",
            "        </p:pic>\n",
            "      </p:oleObj>\n",
            "    </a:graphicData>\n",
            "  </a:graphic>\n",
            "</p:graphicFrame>"
        ),
        ns = "xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\" xmlns:p=\"http://schemas.openxmlformats.org/presentationml/2006/main\" xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\"",
        id_ = xml_utf8(&id_)?,
        name = xml_utf8(&name)?,
        x1 = xml_utf8(&x1)?,
        y1 = xml_utf8(&y1)?,
        cx1 = xml_utf8(&cx1)?,
        cy1 = xml_utf8(&cy1)?,
        ole = xml_utf8(&ole)?,
        img_w = xml_utf8(&img_w)?,
        img_h = xml_utf8(&img_h)?,
        prog = xml_utf8(&prog)?,
        icon = xml_utf8(&icon)?,
        x2 = xml_utf8(&x2)?,
        y2 = xml_utf8(&y2)?,
        cx2 = xml_utf8(&cx2)?,
        cy2 = xml_utf8(&cy2)?,
    );
    parse_xml(py, PyString::new(py, &xml).as_any())
}

/// `CT_GroupShape.add_table(id_, name, rows, cols, x, y, cx, cy)`.
fn add_table<'py>(
    el: &Bound<'py, Element>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = el.py();
    let [id_, name, rows, cols, x, y, cx, cy] = unpack(
        false,
        "CT_GroupShape.add_table",
        &["id_", "name", "rows", "cols", "x", "y", "cx", "cy"],
        args,
        kwargs,
    )?;
    let graphic_frame = module_class(
        py,
        "rusty_pptx.oxml.shapes.graphfrm",
        "CT_GraphicalObjectFrame",
    )?
    .call_method1(
        "new_table_graphicFrame",
        (id_, name, rows, cols, x, y, cx, cy),
    )?;
    el.call_method1("insert_element_before", (&graphic_frame, "p:extLst"))?;
    Ok(graphic_frame)
}

// ------------------------------------------------------------------------- class-level API

macro_rules! class_fn {
    ($rust:ident, $id:literal, $name:literal, $body:expr) => {
        #[guard_macros::guarded]
        #[kit::pyfunction($id)]
        #[pyo3(name = $name, signature = (*args, **kwargs))]
        fn $rust<'py>(
            args: &Bound<'py, PyTuple>,
            kwargs: Option<&Bound<'py, PyDict>>,
        ) -> PyResult<Bound<'py, PyAny>> {
            let (cls, rest) = split_cls(args)?;
            $body(&cls, &rest, kwargs)
        }
    };
}

fn split_cls<'py>(
    args: &Bound<'py, PyTuple>,
) -> PyResult<(Bound<'py, PyAny>, Bound<'py, PyTuple>)> {
    let cls = args.get_item(0).map_err(|_| {
        pyo3::exceptions::PyTypeError::new_err("missing 1 required positional argument: 'cls'")
    })?;
    let rest = PyTuple::new(args.py(), args.iter().skip(1))?;
    Ok((cls, rest))
}

class_fn!(
    ct_table_new_tbl,
    "pptx.oxml.table.CT_Table.new_tbl",
    "new_tbl",
    new_tbl
);
class_fn!(
    ct_graphic_frame_new_graphic_frame,
    "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_graphicFrame",
    "new_graphicFrame",
    new_graphic_frame
);
class_fn!(
    ct_graphic_frame_new_table_graphic_frame,
    "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_table_graphicFrame",
    "new_table_graphicFrame",
    new_table_graphic_frame
);
class_fn!(
    ct_graphic_frame_new_chart_graphic_frame,
    "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_chart_graphicFrame",
    "new_chart_graphicFrame",
    new_chart_graphic_frame
);
class_fn!(
    ct_graphic_frame_new_ole_object_graphic_frame,
    "pptx.oxml.shapes.graphfrm.CT_GraphicalObjectFrame.new_ole_object_graphicFrame",
    "new_ole_object_graphicFrame",
    new_ole_object_graphic_frame
);
class_fn!(
    ct_table_tbl_tmpl,
    "pptx.oxml.table.CT_Table._tbl_tmpl",
    "_tbl_tmpl",
    tbl_tmpl
);
class_fn!(
    ct_table_cell_new,
    "pptx.oxml.table.CT_TableCell.new",
    "new",
    table_cell_new
);

/// `CT_Table._tbl_tmpl()`.
fn tbl_tmpl<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    kit::bind!("pptx.oxml.table.CT_Table._tbl_tmpl", args, kwargs)?;
    Ok(PyString::new(cls.py(), core::TBL_TMPL).into_any())
}

/// `CT_TableCell.new()`.
fn table_cell_new<'py>(
    cls: &Bound<'py, PyAny>,
    args: &Bound<'py, PyTuple>,
    kwargs: Option<&Bound<'py, PyDict>>,
) -> PyResult<Bound<'py, PyAny>> {
    let py = cls.py();
    kit::bind!("pptx.oxml.table.CT_TableCell.new", args, kwargs)?;
    parse_xml(py, PyString::new(py, core::TC_TMPL).as_any())
}

pub(crate) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    kit::register_function_as(m, "_ct_table_new_tbl", ct_table_new_tbl_kit)?;
    kit::register_function_as(m, "_ct_table_tbl_tmpl", ct_table_tbl_tmpl_kit)?;
    kit::register_function_as(m, "_ct_table_cell_new", ct_table_cell_new_kit)?;
    kit::register_function_as(
        m,
        "_ct_graphical_object_frame_new_graphic_frame",
        ct_graphic_frame_new_graphic_frame_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_graphical_object_frame_new_table_graphic_frame",
        ct_graphic_frame_new_table_graphic_frame_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_graphical_object_frame_new_chart_graphic_frame",
        ct_graphic_frame_new_chart_graphic_frame_kit,
    )?;
    kit::register_function_as(
        m,
        "_ct_graphical_object_frame_new_ole_object_graphic_frame",
        ct_graphic_frame_new_ole_object_graphic_frame_kit,
    )?;
    Ok(())
}
