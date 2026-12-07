//! Axes (`c:catAx`, `c:dateAx`, `c:valAx`; `pptx/chart/axis.py`). A method is one or more
//! upstream statements; where python-pptx asks the caller's value something between two of them,
//! the statements are separate methods.

use super::Arg;
use super::oxml_axis::{
    axis_def_r_pr, axis_orientation, scaling_maximum, scaling_minimum, set_axis_orientation,
};
use super::oxml_chart::xpath_nodes;
use super::oxml_title::{title_get_or_add_tx_rich, title_tx_rich};
use crate::error::{Error, Result};
use crate::oxml::EnumMember;
use crate::oxml::engine::{self, Target};
use crate::oxml::pyval::{PyVal, int_text};
use crate::oxml::schema_generated::{
    ct_axis_unit, ct_boolean, ct_cat_ax, ct_crosses, ct_date_ax, ct_double, ct_lbl_offset,
    ct_num_fmt, ct_scaling, ct_tick_lbl_pos, ct_tick_mark, ct_title, ct_unsigned_int, ct_val_ax,
};
use crate::py::{PyInt, py_float_str};
use crate::xml::{Document, NodeId, QName};

/// `XL_AXIS_CROSSES.CUSTOM`, the crossing given by `c:crossesAt`.
const CUSTOM: i128 = -4114;
/// The label offset an absent `c:lblOffset` reads as, written as no element.
const DEFAULT_OFFSET: i128 = 100;
const NOT_A_CATEGORY_AXIS: &str = "only a category axis has an offset";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum AxisKind {
    Category,
    Date,
    Value,
}

impl AxisKind {
    pub fn from_tag(tag: &str) -> Option<AxisKind> {
        Some(match tag {
            "c:catAx" => AxisKind::Category,
            "c:dateAx" => AxisKind::Date,
            "c:valAx" => AxisKind::Value,
            _ => return None,
        })
    }
}

/// `c:majorTickMark` or `c:minorTickMark`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TickMark {
    Major,
    Minor,
}

/// `c:scaling/c:max` or `c:scaling/c:min`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Bound {
    Maximum,
    Minimum,
}

/// `c:majorUnit` or `c:minorUnit`, which only a `c:valAx` declares.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Unit {
    Major,
    Minor,
}

impl Unit {
    fn member(self) -> &'static str {
        match self {
            Unit::Major => "majorUnit",
            Unit::Minor => "minorUnit",
        }
    }
}

/// What a setter was given where upstream branches on the Python value before writing.
#[derive(Clone, Copy, Debug)]
pub enum Assign<'a> {
    /// `value is XL_TICK_MARK.CROSS`: the removed element stays removed.
    Skip,
    Value(&'a Arg),
}

/// `element.val = value` where the caller has already found `value` unequal to the attribute's
/// default, so the setter's own comparison with it is not repeated.
fn write_val(doc: &mut Document, element: NodeId, value: &Arg) -> Result<()> {
    let target = engine::class_of(doc, element)?.and_then(|c| engine::resolve(c, "val"));
    let Some(Target::Attr(attr)) = target else {
        return Err(Error::Attribute("val".to_owned()));
    };
    let text = attr.st.to_xml(value)?;
    doc.set_attr(element, QName::from_parts(None, "val"), &text)
}

/// The `val` of an element that holds an enumerated value, `None` when it is absent and the
/// attribute has no default.
fn member_of(value: PyVal) -> Result<Option<&'static EnumMember>> {
    match value {
        PyVal::Enum { member, .. } => Ok(Some(member)),
        PyVal::None => Ok(None),
        other => Err(Error::Value(format!("val read as {other:?}"))),
    }
}

/// A `val` read as a float, as every `c:` number element answers it.
fn float_of(value: PyVal) -> Result<f64> {
    match value {
        PyVal::Float(f) => Ok(f),
        other => Err(Error::Value(format!("val read as {other:?}"))),
    }
}

/// A `c:scaling` element.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Scaling(pub NodeId);

impl Scaling {
    pub fn value(self, doc: &Document, bound: Bound) -> Result<Option<f64>> {
        match bound {
            Bound::Maximum => scaling_maximum(doc, self.0),
            Bound::Minimum => scaling_minimum(doc, self.0),
        }
    }

    pub fn remove(self, doc: &mut Document, bound: Bound) -> Result<()> {
        match bound {
            Bound::Maximum => ct_scaling::_remove_max(doc, self.0),
            Bound::Minimum => ct_scaling::_remove_min(doc, self.0),
        }
    }

    /// `_add_max(val=value)`: a refused value adds nothing.
    pub fn add(self, doc: &mut Document, bound: Bound, value: &Arg) -> Result<()> {
        let attrs = [("val", value.clone())];
        match bound {
            Bound::Maximum => ct_scaling::_add_max(doc, self.0, &attrs),
            Bound::Minimum => ct_scaling::_add_min(doc, self.0, &attrs),
        }
        .map(drop)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Axis {
    pub node: NodeId,
    pub kind: AxisKind,
}

/// The generated member `$member` of the axis's own element class.
macro_rules! each {
    ($axis:expr, $member:ident($($arg:expr),*)) => {
        match $axis.kind {
            AxisKind::Category => ct_cat_ax::$member($($arg),*),
            AxisKind::Date => ct_date_ax::$member($($arg),*),
            AxisKind::Value => ct_val_ax::$member($($arg),*),
        }
    };
}

impl Axis {
    pub fn of(doc: &Document, node: NodeId) -> Result<Axis> {
        let tag = engine::nsptag(doc, node)?.unwrap_or_default();
        match AxisKind::from_tag(&tag) {
            Some(kind) => Ok(Axis { node, kind }),
            None => Err(Error::Value(format!("not an axis element: {tag}"))),
        }
    }

    pub fn has_major_gridlines(self, doc: &Document) -> Result<bool> {
        Ok(each!(self, majorGridlines(doc, self.node))?.is_some())
    }

    pub fn set_has_major_gridlines(self, doc: &mut Document, on: bool) -> Result<()> {
        if on {
            self.gridlines_target(doc).map(drop)
        } else {
            each!(self, _remove_majorGridlines(doc, self.node))
        }
    }

    /// `get_or_add_majorGridlines()`.
    pub fn gridlines_target(self, doc: &mut Document) -> Result<NodeId> {
        each!(self, get_or_add_majorGridlines(doc, self.node))
    }

    pub fn has_minor_gridlines(self, doc: &Document) -> Result<bool> {
        Ok(each!(self, minorGridlines(doc, self.node))?.is_some())
    }

    pub fn set_has_minor_gridlines(self, doc: &mut Document, on: bool) -> Result<()> {
        if on {
            each!(self, get_or_add_minorGridlines(doc, self.node)).map(drop)
        } else {
            each!(self, _remove_minorGridlines(doc, self.node))
        }
    }

    pub fn has_title(self, doc: &Document) -> Result<bool> {
        Ok(each!(self, title(doc, self.node))?.is_some())
    }

    pub fn set_has_title(self, doc: &mut Document, on: bool) -> Result<()> {
        if on {
            self.title_target(doc).map(drop)
        } else {
            each!(self, _remove_title(doc, self.node))
        }
    }

    /// `get_or_add_title()`, the element `axis_title` is made over.
    pub fn title_target(self, doc: &mut Document) -> Result<NodeId> {
        each!(self, get_or_add_title(doc, self.node))
    }

    /// False without a `c:delete`, and with one that is true, its default.
    pub fn visible(self, doc: &Document) -> Result<bool> {
        let Some(delete) = each!(self, delete_(doc, self.node))? else {
            return Ok(false);
        };
        match ct_boolean::val(doc, delete)? {
            PyVal::Bool(deleted) => Ok(!deleted),
            other => Err(Error::Value(format!("c:delete/@val read as {other:?}"))),
        }
    }

    /// `get_or_add_delete_()`: the first statement of `visible = value`.
    pub fn delete_target(self, doc: &mut Document) -> Result<NodeId> {
        each!(self, get_or_add_delete_(doc, self.node))
    }

    /// `delete.val = not value`, on the element [`Axis::delete_target`] answered.
    pub fn finish_visible(doc: &mut Document, delete: NodeId, visible: bool) -> Result<()> {
        ct_boolean::set_val(doc, delete, &PyVal::Bool(!visible))
    }

    pub fn set_visible(self, doc: &mut Document, visible: bool) -> Result<()> {
        let delete = self.delete_target(doc)?;
        Self::finish_visible(doc, delete, visible)
    }

    /// The member the tick mark element reads as; `None` without the element, where upstream
    /// answers `XL_TICK_MARK.CROSS`.
    pub fn tick_mark(self, doc: &Document, which: TickMark) -> Result<Option<&'static EnumMember>> {
        let child = match which {
            TickMark::Major => each!(self, majorTickMark(doc, self.node))?,
            TickMark::Minor => each!(self, minorTickMark(doc, self.node))?,
        };
        match child {
            Some(child) => member_of(ct_tick_mark::val(doc, child)?),
            None => Ok(None),
        }
    }

    pub fn remove_tick_mark(self, doc: &mut Document, which: TickMark) -> Result<()> {
        match which {
            TickMark::Major => each!(self, _remove_majorTickMark(doc, self.node)),
            TickMark::Minor => each!(self, _remove_minorTickMark(doc, self.node)),
        }
    }

    /// `_add_majorTickMark(val=value)` after the caller asked `value == XL_TICK_MARK.CROSS`:
    /// `None` is the answer yes, a bare element. A refused value adds nothing.
    pub fn add_tick_mark(
        self,
        doc: &mut Document,
        which: TickMark,
        value: Option<&Arg>,
    ) -> Result<()> {
        let child = match which {
            TickMark::Major => each!(self, _new_majorTickMark(doc, self.node))?,
            TickMark::Minor => each!(self, _new_minorTickMark(doc, self.node))?,
        };
        if let Some(value) = value {
            write_val(doc, child, value)?;
        }
        match which {
            TickMark::Major => each!(self, _insert_majorTickMark(doc, self.node, child)),
            TickMark::Minor => each!(self, _insert_minorTickMark(doc, self.node, child)),
        }
        .map(drop)
    }

    /// The old element goes before the new value is looked at.
    pub fn set_tick_mark(
        self,
        doc: &mut Document,
        which: TickMark,
        value: Assign<'_>,
    ) -> Result<()> {
        self.remove_tick_mark(doc, which)?;
        let Assign::Value(value) = value else {
            return Ok(());
        };
        let attrs = [("val", value.clone())];
        match which {
            TickMark::Major => each!(self, _add_majorTickMark(doc, self.node, &attrs)),
            TickMark::Minor => each!(self, _add_minorTickMark(doc, self.node, &attrs)),
        }
        .map(drop)
    }

    /// `None` without a `c:tickLblPos` or its `val`, where upstream answers `NEXT_TO_AXIS`.
    pub fn tick_label_position(self, doc: &Document) -> Result<Option<&'static EnumMember>> {
        match each!(self, tickLblPos(doc, self.node))? {
            Some(position) => member_of(ct_tick_lbl_pos::val(doc, position)?),
            None => Ok(None),
        }
    }

    /// `get_or_add_tickLblPos()`: the first statement of `tick_label_position = value`.
    pub fn tick_label_position_target(self, doc: &mut Document) -> Result<NodeId> {
        each!(self, get_or_add_tickLblPos(doc, self.node))
    }

    /// `c:tickLblPos.val = value` after the caller asked `value == None`: `None` is the answer
    /// yes, which removes the attribute.
    pub fn finish_tick_label_position(
        doc: &mut Document,
        position: NodeId,
        value: Option<&Arg>,
    ) -> Result<()> {
        match value {
            Some(value) => write_val(doc, position, value),
            None => ct_tick_lbl_pos::set_val(doc, position, &PyVal::None),
        }
    }

    pub fn set_tick_label_position(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let position = self.tick_label_position_target(doc)?;
        ct_tick_lbl_pos::set_val(doc, position, value)
    }

    /// The required `c:scaling` child.
    pub fn scaling(self, doc: &Document) -> Result<NodeId> {
        each!(self, scaling(doc, self.node))
    }

    pub fn scale(self, doc: &Document, bound: Bound) -> Result<Option<f64>> {
        Scaling(self.scaling(doc)?).value(doc, bound)
    }

    /// The old bound goes before the new value is looked at.
    pub fn set_scale(self, doc: &mut Document, bound: Bound, value: Option<&Arg>) -> Result<()> {
        let scaling = Scaling(self.scaling(doc)?);
        scaling.remove(doc, bound)?;
        match value {
            Some(value) => scaling.add(doc, bound, value),
            None => Ok(()),
        }
    }

    /// The error upstream's own attribute lookup raises on an axis without `member`.
    fn missing(self, member: &str) -> Error {
        let class = match self.kind {
            AxisKind::Category => "CT_CatAx",
            AxisKind::Date => "CT_DateAx",
            AxisKind::Value => "CT_ValAx",
        };
        Error::Attribute(format!("'{class}' object has no attribute '{member}'"))
    }

    fn only_value_axis(self, member: &str) -> Result<()> {
        match self.kind {
            AxisKind::Value => Ok(()),
            _ => Err(self.missing(member)),
        }
    }

    /// `self.crossAx.val`.
    pub fn cross_axis_id(self, doc: &Document) -> Result<PyInt> {
        self.only_value_axis("crossAx")?;
        let Some(cross) = ct_val_ax::crossAx(doc, self.node)? else {
            return Err(Error::Attribute(
                "'NoneType' object has no attribute 'val'".to_owned(),
            ));
        };
        match ct_unsigned_int::val(doc, cross)? {
            PyVal::Int(id) => Ok(id),
            other => Err(Error::Value(format!("c:crossAx/@val read as {other:?}"))),
        }
    }

    /// The parent of the first sibling-axis `c:axId` whose `val` text is `id`.
    pub fn axis_with_id(self, doc: &Document, id: &str) -> Result<NodeId> {
        let expr = format!("(../c:catAx | ../c:valAx | ../c:dateAx)/c:axId[@val=\"{id}\"]");
        let found = xpath_nodes(doc, self.node, &expr)?;
        let parent = match found.first() {
            Some(&ax_id) => doc.parent(ax_id)?,
            None => None,
        };
        parent.ok_or_else(|| Error::Index("list index out of range".to_owned()))
    }

    /// `_cross_xAx`: the axis this one crosses.
    pub fn cross_axis(self, doc: &Document) -> Result<Axis> {
        let id = int_text(&self.cross_axis_id(doc)?)?;
        Axis::of(doc, self.axis_with_id(doc, &id)?)
    }

    /// The member `c:crosses` holds on this axis; `None` without it, where upstream answers
    /// `XL_AXIS_CROSSES.CUSTOM`.
    pub fn crosses(self, doc: &Document) -> Result<Option<&'static EnumMember>> {
        match each!(self, crosses(doc, self.node))? {
            Some(crosses) => member_of(ct_crosses::val(doc, crosses)?),
            None => Ok(None),
        }
    }

    pub fn crosses_at(self, doc: &Document) -> Result<Option<f64>> {
        match each!(self, crossesAt(doc, self.node))? {
            Some(at) => float_of(ct_double::val(doc, at)?).map(Some),
            None => Ok(None),
        }
    }

    pub fn has_crosses_at(self, doc: &Document) -> Result<bool> {
        Ok(each!(self, crossesAt(doc, self.node))?.is_some())
    }

    pub fn remove_crosses(self, doc: &mut Document) -> Result<()> {
        each!(self, _remove_crosses(doc, self.node))
    }

    pub fn remove_crosses_at(self, doc: &mut Document) -> Result<()> {
        each!(self, _remove_crossesAt(doc, self.node))
    }

    /// `_add_crosses(val=value)`: a refused value adds nothing.
    pub fn add_crosses(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let attrs = [("val", value.clone())];
        each!(self, _add_crosses(doc, self.node, &attrs)).map(drop)
    }

    /// `_add_crossesAt(val=value)`: a refused value adds nothing.
    pub fn add_crosses_at(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let attrs = [("val", value.clone())];
        each!(self, _add_crossesAt(doc, self.node, &attrs)).map(drop)
    }

    /// `ValueAxis.crosses = value`: written on the crossing axis, whose old elements go before
    /// the value is looked at.
    pub fn set_crosses(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let cross = self.cross_axis(doc)?;
        let custom = value.py_eq(&PyVal::int(CUSTOM));
        if custom && cross.has_crosses_at(doc)? {
            return Ok(());
        }
        cross.remove_crosses(doc)?;
        cross.remove_crosses_at(doc)?;
        if custom {
            cross.add_crosses_at(doc, &PyVal::Float(0.0))
        } else {
            cross.add_crosses(doc, value)
        }
    }

    /// `ValueAxis.crosses_at = value`.
    pub fn set_crosses_at(self, doc: &mut Document, value: Option<&Arg>) -> Result<()> {
        let cross = self.cross_axis(doc)?;
        cross.remove_crosses(doc)?;
        cross.remove_crosses_at(doc)?;
        match value {
            Some(value) => cross.add_crosses_at(doc, value),
            None => Ok(()),
        }
    }

    pub fn unit(self, doc: &Document, which: Unit) -> Result<Option<f64>> {
        self.only_value_axis(which.member())?;
        let child = match which {
            Unit::Major => ct_val_ax::majorUnit(doc, self.node)?,
            Unit::Minor => ct_val_ax::minorUnit(doc, self.node)?,
        };
        match child {
            Some(child) => float_of(ct_axis_unit::val(doc, child)?).map(Some),
            None => Ok(None),
        }
    }

    pub fn remove_unit(self, doc: &mut Document, which: Unit) -> Result<()> {
        self.only_value_axis(&format!("_remove_{}", which.member()))?;
        match which {
            Unit::Major => ct_val_ax::_remove_majorUnit(doc, self.node),
            Unit::Minor => ct_val_ax::_remove_minorUnit(doc, self.node),
        }
    }

    /// Adds the unit element with `value`, which the caller has checked as `ST_AxisUnit` does:
    /// in Python `value <= 0.0` is the value's own comparison, asked before its `float()`.
    pub fn add_unit(self, doc: &mut Document, which: Unit, value: f64) -> Result<()> {
        self.only_value_axis(&format!("_add_{}", which.member()))?;
        let child = match which {
            Unit::Major => ct_val_ax::_new_majorUnit(doc, self.node)?,
            Unit::Minor => ct_val_ax::_new_minorUnit(doc, self.node)?,
        };
        doc.set_attr(child, QName::from_parts(None, "val"), &py_float_str(value))?;
        match which {
            Unit::Major => ct_val_ax::_insert_majorUnit(doc, self.node, child),
            Unit::Minor => ct_val_ax::_insert_minorUnit(doc, self.node, child),
        }
        .map(drop)
    }

    /// The old unit goes before the new value is looked at.
    pub fn set_unit(self, doc: &mut Document, which: Unit, value: Option<&Arg>) -> Result<()> {
        self.remove_unit(doc, which)?;
        let Some(value) = value else {
            return Ok(());
        };
        let attrs = [("val", value.clone())];
        match which {
            Unit::Major => ct_val_ax::_add_majorUnit(doc, self.node, &attrs),
            Unit::Minor => ct_val_ax::_add_minorUnit(doc, self.node, &attrs),
        }
        .map(drop)
    }

    pub fn reverse_order(self, doc: &Document) -> Result<bool> {
        Ok(axis_orientation(doc, self.node)? == "maxMin")
    }

    pub fn set_reverse_order(self, doc: &mut Document, on: bool) -> Result<()> {
        set_axis_orientation(doc, self.node, on)
    }
}

/// A `c:title` as the title of an axis.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AxisTitle(pub NodeId);

impl AxisTitle {
    /// A `c:tx` holding only a `c:strRef` is no text frame.
    pub fn has_text_frame(self, doc: &Document) -> Result<bool> {
        Ok(title_tx_rich(doc, self.0)?.is_some())
    }

    /// False removes the whole `c:tx`.
    pub fn set_has_text_frame(self, doc: &mut Document, on: bool) -> Result<()> {
        if on {
            self.text_frame_target(doc).map(drop)
        } else {
            ct_title::_remove_tx(doc, self.0)
        }
    }

    /// `get_or_add_tx_rich()`, the `c:rich` the text frame is made over.
    pub fn text_frame_target(self, doc: &mut Document) -> Result<NodeId> {
        title_get_or_add_tx_rich(doc, self.0)
    }
}

/// The major gridlines of the axis element `.0`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MajorGridlines(pub NodeId);

impl MajorGridlines {
    /// `get_or_add_majorGridlines()`, the element `format` is made over.
    pub fn format_target(self, doc: &mut Document) -> Result<NodeId> {
        Axis::of(doc, self.0)?.gridlines_target(doc)
    }
}

/// The tick labels of the axis element `.0`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TickLabels(pub NodeId);

impl TickLabels {
    fn axis(self, doc: &Document) -> Result<Axis> {
        Axis::of(doc, self.0)
    }

    /// `defRPr`, with `c:txPr` and its ancestors added.
    pub fn font_target(self, doc: &mut Document) -> Result<NodeId> {
        axis_def_r_pr(doc, self.0)
    }

    /// `General` without a `c:numFmt`.
    pub fn number_format(self, doc: &Document) -> Result<String> {
        let axis = self.axis(doc)?;
        let Some(num_fmt) = each!(axis, numFmt(doc, axis.node))? else {
            return Ok("General".to_owned());
        };
        match ct_num_fmt::formatCode(doc, num_fmt)? {
            PyVal::Str(code) => Ok(code),
            other => Err(Error::Value(format!("formatCode read as {other:?}"))),
        }
    }

    /// `get_or_add_numFmt()`: the first statement of both number format setters.
    pub fn number_format_target(self, doc: &mut Document) -> Result<NodeId> {
        let axis = self.axis(doc)?;
        each!(axis, get_or_add_numFmt(doc, axis.node))
    }

    /// `c:numFmt.formatCode = value`.
    pub fn finish_format_code(doc: &mut Document, num_fmt: NodeId, value: &Arg) -> Result<()> {
        ct_num_fmt::set_formatCode(doc, num_fmt, value)
    }

    /// `get_or_add_numFmt().formatCode = value`. The property then sets
    /// `number_format_is_linked` to false, through the object it was called on.
    pub fn set_format_code(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let num_fmt = self.number_format_target(doc)?;
        Self::finish_format_code(doc, num_fmt, value)
    }

    /// False without a `c:numFmt`; true without its `sourceLinked`.
    pub fn number_format_is_linked(self, doc: &Document) -> Result<bool> {
        let axis = self.axis(doc)?;
        let Some(num_fmt) = each!(axis, numFmt(doc, axis.node))? else {
            return Ok(false);
        };
        match ct_num_fmt::sourceLinked(doc, num_fmt)? {
            PyVal::None => Ok(true),
            PyVal::Bool(linked) => Ok(linked),
            other => Err(Error::Value(format!("sourceLinked read as {other:?}"))),
        }
    }

    /// `c:numFmt.sourceLinked = value`.
    pub fn finish_number_format_is_linked(
        doc: &mut Document,
        num_fmt: NodeId,
        value: &Arg,
    ) -> Result<()> {
        ct_num_fmt::set_sourceLinked(doc, num_fmt, value)
    }

    pub fn set_number_format_is_linked(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let num_fmt = self.number_format_target(doc)?;
        Self::finish_number_format_is_linked(doc, num_fmt, value)
    }

    /// 100 without a `c:lblOffset` or its `val`. A `c:valAx` has no such member.
    pub fn offset(self, doc: &Document) -> Result<PyInt> {
        let axis = self.axis(doc)?;
        let child = match axis.kind {
            AxisKind::Category => ct_cat_ax::lblOffset(doc, axis.node)?,
            AxisKind::Date => ct_date_ax::lblOffset(doc, axis.node)?,
            AxisKind::Value => return Err(axis.missing("lblOffset")),
        };
        let Some(child) = child else {
            return Ok(PyInt::Small(DEFAULT_OFFSET));
        };
        match ct_lbl_offset::val(doc, child)? {
            PyVal::Int(offset) => Ok(offset),
            other => Err(Error::Value(format!("c:lblOffset/@val read as {other:?}"))),
        }
    }

    pub fn remove_offset(self, doc: &mut Document) -> Result<()> {
        let axis = self.axis(doc)?;
        match axis.kind {
            AxisKind::Category => ct_cat_ax::_remove_lblOffset(doc, axis.node),
            AxisKind::Date => ct_date_ax::_remove_lblOffset(doc, axis.node),
            AxisKind::Value => Err(axis.missing("_remove_lblOffset")),
        }
    }

    /// `_add_lblOffset()`: a new `c:lblOffset` without a `val`.
    pub fn offset_target(self, doc: &mut Document) -> Result<NodeId> {
        let axis = self.axis(doc)?;
        match axis.kind {
            AxisKind::Category => ct_cat_ax::_add_lblOffset(doc, axis.node, &[]),
            AxisKind::Date => ct_date_ax::_add_lblOffset(doc, axis.node, &[]),
            AxisKind::Value => Err(axis.missing("_add_lblOffset")),
        }
    }

    /// `lblOffset.val = value` after the caller checked it as `ST_LblOffset` does: `None` for a
    /// value equal to the default, which removes the attribute, else its `str()`.
    pub fn finish_offset(doc: &mut Document, offset: NodeId, text: Option<&str>) -> Result<()> {
        match text {
            Some(text) => doc.set_attr(offset, QName::from_parts(None, "val"), text),
            None => ct_lbl_offset::set_val(doc, offset, &PyVal::int(DEFAULT_OFFSET)),
        }
    }

    /// Only a `c:catAx` takes an offset, a `c:dateAx` included in the refusal; the old element
    /// goes before the new value is looked at.
    pub fn set_offset(self, doc: &mut Document, value: &Arg) -> Result<()> {
        if self.axis(doc)?.kind != AxisKind::Category {
            return Err(Error::Value(NOT_A_CATEGORY_AXIS.to_owned()));
        }
        self.remove_offset(doc)?;
        if value.py_eq(&PyVal::int(DEFAULT_OFFSET)) {
            return Ok(());
        }
        let offset = self.offset_target(doc)?;
        ct_lbl_offset::set_val(doc, offset, value)
    }
}

#[cfg(test)]
mod tests {
    // Expected XML and messages: python-pptx 1.0.2 probes of 2026-11-22, T28a plan section 2.
    use super::*;

    #[test]
    fn the_three_axis_tags_map_and_others_do_not() {
        assert_eq!(AxisKind::from_tag("c:catAx"), Some(AxisKind::Category));
        assert_eq!(AxisKind::from_tag("c:dateAx"), Some(AxisKind::Date));
        assert_eq!(AxisKind::from_tag("c:valAx"), Some(AxisKind::Value));
        assert_eq!(AxisKind::from_tag("c:serAx"), None);
    }

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

    fn parse(tag: &str, inner: &str) -> (Document, Axis) {
        let xml = format!("<c:{tag} {NS}>{inner}</c:{tag}>");
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let axis = Axis::of(&doc, doc.root()).unwrap();
        (doc, axis)
    }

    fn text(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let all = String::from_utf8(out)
            .unwrap()
            .replace(&format!(" {NS}"), "");
        all.split_once('\n')
            .map_or(all.clone(), |(_, rest)| rest.to_owned())
    }

    const TITLE: &str = "<c:title><c:layout/><c:overlay val=\"0\"/></c:title>";

    #[test]
    fn axis_of_refuses_another_element() {
        let doc = Document::parse(format!("<c:legend {NS}/>").as_bytes()).unwrap();
        assert_eq!(
            Axis::of(&doc, doc.root()).unwrap_err().to_string(),
            "not an axis element: c:legend"
        );
    }

    #[test]
    fn axis_has_major_gridlines_absent_is_false() {
        for tag in ["catAx", "dateAx", "valAx"] {
            let (doc, axis) = parse(tag, "");
            assert!(!axis.has_major_gridlines(&doc).unwrap(), "{tag}");
            assert!(!axis.has_minor_gridlines(&doc).unwrap(), "{tag}");
            assert!(!axis.has_title(&doc).unwrap(), "{tag}");
        }
    }

    #[test]
    fn axis_set_has_gridlines_adds_and_removes() {
        let (mut doc, axis) = parse("catAx", "<c:crossAx val=\"1\"/>");
        axis.set_has_minor_gridlines(&mut doc, true).unwrap();
        axis.set_has_major_gridlines(&mut doc, true).unwrap();
        assert_eq!(
            text(&doc),
            "<c:catAx><c:majorGridlines/><c:minorGridlines/><c:crossAx val=\"1\"/></c:catAx>"
        );
        axis.set_has_major_gridlines(&mut doc, false).unwrap();
        axis.set_has_minor_gridlines(&mut doc, false).unwrap();
        assert_eq!(text(&doc), "<c:catAx><c:crossAx val=\"1\"/></c:catAx>");
    }

    #[test]
    fn axis_set_has_title_true_inserts_default_title_before_crossax() {
        let (mut doc, axis) = parse("valAx", "<c:crossAx val=\"1\"/>");
        axis.set_has_title(&mut doc, true).unwrap();
        assert_eq!(
            text(&doc),
            format!("<c:valAx>{TITLE}<c:crossAx val=\"1\"/></c:valAx>")
        );
        assert!(axis.has_title(&doc).unwrap());
        axis.set_has_title(&mut doc, false).unwrap();
        assert_eq!(text(&doc), "<c:valAx><c:crossAx val=\"1\"/></c:valAx>");
    }

    #[test]
    fn axis_visible_absent_is_false() {
        for (inner, visible) in [
            ("", false),
            ("<c:delete/>", false),
            ("<c:delete val=\"false\"/>", true),
        ] {
            let (doc, axis) = parse("dateAx", inner);
            assert_eq!(axis.visible(&doc).unwrap(), visible, "{inner}");
        }
        let (doc, axis) = parse("dateAx", "<c:delete val=\"x\"/>");
        assert_eq!(
            axis.visible(&doc).unwrap_err().to_string(),
            "value must be one of '1', '0', 'true' or 'false', got 'x'"
        );
    }

    #[test]
    fn axis_set_visible_true_writes_val_0() {
        let (mut doc, axis) = parse("valAx", "<c:scaling/>");
        axis.set_visible(&mut doc, true).unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:scaling/><c:delete val=\"0\"/></c:valAx>"
        );
    }

    #[test]
    fn axis_set_visible_false_writes_bare_delete() {
        let (mut doc, axis) = parse("valAx", "<c:delete val=\"0\"/>");
        axis.set_visible(&mut doc, false).unwrap();
        assert_eq!(text(&doc), "<c:valAx><c:delete/></c:valAx>");
    }

    #[test]
    fn axis_set_reverse_order_false_removes_orientation() {
        let (mut doc, axis) = parse(
            "valAx",
            "<c:scaling><c:orientation val=\"maxMin\"/></c:scaling>",
        );
        assert!(axis.reverse_order(&doc).unwrap());
        axis.set_reverse_order(&mut doc, false).unwrap();
        assert_eq!(text(&doc), "<c:valAx><c:scaling/></c:valAx>");
        assert!(!axis.reverse_order(&doc).unwrap());
        axis.set_reverse_order(&mut doc, true).unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:scaling><c:orientation val=\"maxMin\"/></c:scaling></c:valAx>"
        );
    }

    fn int(v: i128) -> PyVal {
        PyVal::Int(PyInt::Small(v))
    }

    fn str_(v: &str) -> PyVal {
        PyVal::Str(v.to_owned())
    }

    const BOTH_MARKS: &str = "<c:majorTickMark val=\"out\"/><c:minorTickMark val=\"out\"/>";

    #[test]
    fn axis_tick_mark_absent_is_none_and_bare_is_cross() {
        let (doc, axis) = parse("catAx", "<c:majorTickMark/>");
        let member = axis.tick_mark(&doc, TickMark::Major).unwrap().unwrap();
        assert_eq!(member.name, "CROSS");
        assert!(axis.tick_mark(&doc, TickMark::Minor).unwrap().is_none());
        let (doc, axis) = parse("catAx", "<c:minorTickMark val=\"q\"/>");
        assert_eq!(
            axis.tick_mark(&doc, TickMark::Minor)
                .unwrap_err()
                .to_string(),
            "XL_TICK_MARK has no XML mapping for 'q'"
        );
    }

    #[test]
    fn axis_set_major_tick_mark_skip_only_removes() {
        let (mut doc, axis) = parse("valAx", BOTH_MARKS);
        axis.set_tick_mark(&mut doc, TickMark::Major, Assign::Skip)
            .unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:minorTickMark val=\"out\"/></c:valAx>"
        );
    }

    #[test]
    fn axis_set_major_tick_mark_invalid_leaves_it_removed() {
        let (mut doc, axis) = parse("valAx", BOTH_MARKS);
        let value = str_("in");
        let err = axis
            .set_tick_mark(&mut doc, TickMark::Major, Assign::Value(&value))
            .unwrap_err();
        assert_eq!(err.to_string(), "'in' is not a valid XL_TICK_MARK");
        assert_eq!(
            text(&doc),
            "<c:valAx><c:minorTickMark val=\"out\"/></c:valAx>"
        );
    }

    #[test]
    fn axis_set_tick_mark_equal_to_cross_writes_bare_element_in_order() {
        let (mut doc, axis) = parse("valAx", BOTH_MARKS);
        let cross = int(4);
        axis.set_tick_mark(&mut doc, TickMark::Major, Assign::Value(&cross))
            .unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:majorTickMark/><c:minorTickMark val=\"out\"/></c:valAx>"
        );
    }

    #[test]
    fn axis_add_tick_mark_writes_a_value_the_caller_found_unequal_to_cross() {
        let (mut doc, axis) = parse("valAx", "");
        let cross = int(4);
        axis.add_tick_mark(&mut doc, TickMark::Minor, Some(&cross))
            .unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:minorTickMark val=\"cross\"/></c:valAx>"
        );
    }

    #[test]
    fn axis_tick_label_position_absent_and_bare_default() {
        for inner in ["", "<c:tickLblPos/>"] {
            let (doc, axis) = parse("dateAx", inner);
            assert!(axis.tick_label_position(&doc).unwrap().is_none(), "{inner}");
        }
        let (doc, axis) = parse("dateAx", "<c:tickLblPos val=\"low\"/>");
        assert_eq!(axis.tick_label_position(&doc).unwrap().unwrap().name, "LOW");
    }

    #[test]
    fn axis_set_tick_label_position_invalid_leaves_empty_element() {
        let (mut doc, axis) = parse("valAx", "<c:crossAx val=\"1\"/>");
        let err = axis
            .set_tick_label_position(&mut doc, &str_("high"))
            .unwrap_err();
        assert_eq!(
            err.to_string(),
            "'high' is not a valid XL_TICK_LABEL_POSITION"
        );
        assert_eq!(
            text(&doc),
            "<c:valAx><c:tickLblPos/><c:crossAx val=\"1\"/></c:valAx>"
        );
        axis.set_tick_label_position(&mut doc, &int(-4127)).unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:tickLblPos val=\"high\"/><c:crossAx val=\"1\"/></c:valAx>"
        );
        axis.set_tick_label_position(&mut doc, &PyVal::None)
            .unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:tickLblPos/><c:crossAx val=\"1\"/></c:valAx>"
        );
    }

    const SCALED: &str = "<c:scaling><c:max val=\"2\"/></c:scaling>";

    #[test]
    fn axis_set_maximum_scale_none_removes() {
        let (mut doc, axis) = parse("catAx", SCALED);
        assert_eq!(axis.scale(&doc, Bound::Maximum).unwrap(), Some(2.0));
        axis.set_scale(&mut doc, Bound::Maximum, None).unwrap();
        assert_eq!(text(&doc), "<c:catAx><c:scaling/></c:catAx>");
        assert_eq!(axis.scale(&doc, Bound::Maximum).unwrap(), None);
    }

    #[test]
    fn axis_set_maximum_scale_rejected_after_removal() {
        let (mut doc, axis) = parse("catAx", SCALED);
        let value = PyVal::Other {
            type_repr: "<class 'str'>".to_owned(),
            repr: String::new().into(),
            str: String::new().into(),
            tp_name: String::new(),
            buffer: false,
        };
        let err = axis
            .set_scale(&mut doc, Bound::Maximum, Some(&value))
            .unwrap_err();
        assert_eq!(err.to_string(), "value must be a number, got <class 'str'>");
        assert_eq!(text(&doc), "<c:catAx><c:scaling/></c:catAx>");
    }

    #[test]
    fn axis_scaling_children_in_schema_order() {
        let (mut doc, axis) = parse("valAx", "<c:scaling><c:extLst/></c:scaling>");
        axis.set_scale(&mut doc, Bound::Minimum, Some(&int(1)))
            .unwrap();
        axis.set_scale(&mut doc, Bound::Maximum, Some(&int(2)))
            .unwrap();
        axis.set_reverse_order(&mut doc, true).unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:scaling><c:orientation val=\"maxMin\"/><c:max val=\"2.0\"/><c:min val=\"1.0\"/><c:extLst/></c:scaling></c:valAx>"
        );
    }

    // python-pptx 1.0.2 probe of 2026-11-22 (T28a plan 2.2): `<c:max val=" 1_0.5e1 "/>` reads
    // 105.0, `val="zz"` is float()'s ValueError, an axis without `c:scaling` is InvalidXmlError.
    #[test]
    fn axis_maximum_scale_python_float_text() {
        let (doc, axis) = parse(
            "valAx",
            "<c:scaling><c:max val=\" 1_0.5e1 \"/><c:min val=\"zz\"/></c:scaling>",
        );
        assert_eq!(axis.scale(&doc, Bound::Maximum).unwrap(), Some(105.0));
        assert_eq!(
            axis.scale(&doc, Bound::Minimum).unwrap_err().to_string(),
            "could not convert string to float: 'zz'"
        );
        let (doc, axis) = parse("valAx", "");
        assert_eq!(
            axis.scale(&doc, Bound::Maximum).unwrap_err().to_string(),
            "required ``<c:scaling>`` child element not present"
        );
    }

    // python-pptx 1.0.2 probe of 2026-11-22 (T28a plan 2.3): `maximum_scale = 10**30` writes
    // `<c:max val="1e+30"/>`.
    #[test]
    fn axis_scaling_bounds_added_by_the_caller_are_written_as_python_floats() {
        let (mut doc, axis) = parse("valAx", "<c:scaling/>");
        let scaling = axis.scaling(&doc).unwrap();
        Scaling(scaling)
            .add(&mut doc, Bound::Maximum, &PyVal::Float(1e30))
            .unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:scaling><c:max val=\"1e+30\"/></c:scaling></c:valAx>"
        );
        Scaling(scaling).remove(&mut doc, Bound::Maximum).unwrap();
        assert_eq!(text(&doc), "<c:valAx><c:scaling/></c:valAx>");
    }

    /// A plot area holding `inner`, and its first axis.
    fn area(inner: &str) -> (Document, Axis) {
        let xml = format!("<c:plotArea {NS}>{inner}</c:plotArea>");
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let first = doc.children(doc.root()).unwrap().next().unwrap();
        let axis = Axis::of(&doc, first).unwrap();
        (doc, axis)
    }

    const PAIR: &str =
        "<c:valAx><c:crossAx val=\"7\"/></c:valAx><c:catAx><c:axId val=\"7\"/></c:catAx>";

    fn custom() -> PyVal {
        int(-4114)
    }

    #[test]
    fn axis_cross_axis_first_match_in_document_order() {
        let (doc, axis) = area(
            "<c:valAx><c:crossAx val=\"2\"/></c:valAx><c:dateAx><c:axId val=\"2\"/></c:dateAx><c:catAx><c:axId val=\"2\"/></c:catAx>",
        );
        assert_eq!(axis.cross_axis(&doc).unwrap().kind, AxisKind::Date);
    }

    #[test]
    fn axis_cross_axis_no_crossax_is_attribute_error() {
        let (doc, axis) = area("<c:valAx/>");
        assert_eq!(
            axis.cross_axis(&doc).unwrap_err().to_string(),
            "'NoneType' object has no attribute 'val'"
        );
        let (doc, axis) = area("<c:catAx/>");
        assert_eq!(
            axis.cross_axis(&doc).unwrap_err().to_string(),
            "'CT_CatAx' object has no attribute 'crossAx'"
        );
    }

    #[test]
    fn axis_cross_axis_dangling_is_index_error() {
        let (doc, axis) = area("<c:valAx><c:crossAx val=\"9\"/></c:valAx>");
        let err = axis.cross_axis(&doc).unwrap_err();
        assert!(matches!(err, Error::Index(_)), "{err:?}");
        assert_eq!(err.to_string(), "list index out of range");
    }

    #[test]
    fn axis_cross_axis_compares_decimal_text() {
        let (doc, axis) = area(
            "<c:valAx><c:crossAx val=\"07\"/></c:valAx><c:catAx><c:axId val=\"7\"/></c:catAx>",
        );
        assert_eq!(axis.cross_axis_id(&doc).unwrap(), PyInt::Small(7));
        assert_eq!(axis.cross_axis(&doc).unwrap().kind, AxisKind::Category);
        let (doc, axis) = area(
            "<c:valAx><c:crossAx val=\"7\"/></c:valAx><c:catAx><c:axId val=\"07\"/></c:catAx>",
        );
        assert!(axis.cross_axis(&doc).is_err());
    }

    #[test]
    fn axis_crosses_absent_is_custom() {
        let (doc, axis) = area(PAIR);
        let cross = axis.cross_axis(&doc).unwrap();
        assert!(cross.crosses(&doc).unwrap().is_none());
        assert_eq!(cross.crosses_at(&doc).unwrap(), None);
        assert!(!cross.has_crosses_at(&doc).unwrap());
    }

    fn cross_text(doc: &Document) -> String {
        let all = text(doc);
        let from = all.find("<c:catAx>").unwrap();
        all[from..].trim_end_matches("</c:plotArea>").to_owned()
    }

    #[test]
    fn axis_set_crosses_custom_keeps_existing_crosses_at() {
        let (mut doc, axis) = area(
            "<c:valAx><c:crossAx val=\"7\"/></c:valAx><c:catAx><c:axId val=\"7\"/><c:crossesAt val=\"3\"/></c:catAx>",
        );
        axis.set_crosses(&mut doc, &custom()).unwrap();
        assert_eq!(
            cross_text(&doc),
            "<c:catAx><c:axId val=\"7\"/><c:crossesAt val=\"3\"/></c:catAx>"
        );
    }

    #[test]
    fn axis_set_crosses_custom_writes_zero_and_a_member_replaces_it() {
        let (mut doc, axis) = area(PAIR);
        axis.set_crosses(&mut doc, &custom()).unwrap();
        assert_eq!(
            cross_text(&doc),
            "<c:catAx><c:axId val=\"7\"/><c:crossesAt val=\"0.0\"/></c:catAx>"
        );
        axis.set_crosses(&mut doc, &int(-4105)).unwrap();
        assert_eq!(
            cross_text(&doc),
            "<c:catAx><c:axId val=\"7\"/><c:crosses val=\"autoZero\"/></c:catAx>"
        );
        let cross = axis.cross_axis(&doc).unwrap();
        assert_eq!(cross.crosses(&doc).unwrap().unwrap().name, "AUTOMATIC");
    }

    #[test]
    fn axis_set_crosses_invalid_after_clear() {
        let (mut doc, axis) = area(
            "<c:valAx><c:crossAx val=\"7\"/></c:valAx><c:catAx><c:axId val=\"7\"/><c:crosses val=\"max\"/></c:catAx>",
        );
        let err = axis.set_crosses(&mut doc, &int(42)).unwrap_err();
        assert_eq!(err.to_string(), "42 is not a valid XL_AXIS_CROSSES");
        assert_eq!(cross_text(&doc), "<c:catAx><c:axId val=\"7\"/></c:catAx>");
    }

    #[test]
    fn axis_set_crosses_at_none_clears_both() {
        let (mut doc, axis) = area(
            "<c:valAx><c:crossAx val=\"7\"/></c:valAx><c:catAx><c:axId val=\"7\"/><c:crosses val=\"max\"/><c:crossesAt val=\"1\"/></c:catAx>",
        );
        axis.set_crosses_at(&mut doc, None).unwrap();
        assert_eq!(cross_text(&doc), "<c:catAx><c:axId val=\"7\"/></c:catAx>");
        axis.set_crosses_at(&mut doc, Some(&int(10))).unwrap();
        assert_eq!(
            cross_text(&doc),
            "<c:catAx><c:axId val=\"7\"/><c:crossesAt val=\"10.0\"/></c:catAx>"
        );
    }

    #[test]
    fn axis_set_major_unit_zero_rejected_after_removal() {
        let (mut doc, axis) = parse("valAx", "<c:majorUnit val=\"5\"/>");
        assert_eq!(axis.unit(&doc, Unit::Major).unwrap(), Some(5.0));
        let err = axis
            .set_unit(&mut doc, Unit::Major, Some(&int(0)))
            .unwrap_err();
        assert_eq!(err.to_string(), "must be positive numeric value, got 0");
        assert_eq!(text(&doc), "<c:valAx/>");
    }

    #[test]
    fn axis_units_are_written_in_order_and_unchecked_when_the_caller_checked() {
        let (mut doc, axis) = parse("valAx", "<c:dispUnits/>");
        axis.set_unit(&mut doc, Unit::Minor, Some(&int(1))).unwrap();
        axis.add_unit(&mut doc, Unit::Major, -1.0).unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:majorUnit val=\"-1.0\"/><c:minorUnit val=\"1.0\"/><c:dispUnits/></c:valAx>"
        );
        axis.remove_unit(&mut doc, Unit::Minor).unwrap();
        assert_eq!(axis.unit(&doc, Unit::Minor).unwrap(), None);
    }

    #[test]
    fn axis_major_unit_on_cat_ax_is_attribute_error() {
        let (mut doc, axis) = parse("catAx", "");
        let expected = "'CT_CatAx' object has no attribute 'majorUnit'";
        assert_eq!(
            axis.unit(&doc, Unit::Major).unwrap_err().to_string(),
            expected
        );
        assert_eq!(
            axis.set_unit(&mut doc, Unit::Major, None)
                .unwrap_err()
                .to_string(),
            "'CT_CatAx' object has no attribute '_remove_majorUnit'"
        );
        let (doc, axis) = parse("dateAx", "");
        assert_eq!(
            axis.unit(&doc, Unit::Minor).unwrap_err().to_string(),
            "'CT_DateAx' object has no attribute 'minorUnit'"
        );
    }

    fn title(inner: &str) -> (Document, AxisTitle) {
        let xml = format!("<c:title {NS}>{inner}</c:title>");
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let root = doc.root();
        (doc, AxisTitle(root))
    }

    const RICH: &str =
        "<c:rich><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr/></a:pPr></a:p></c:rich>";

    #[test]
    fn axis_title_text_frame_target_replaces_str_ref() {
        let (mut doc, title) = title("<c:tx><c:strRef/></c:tx>");
        assert!(!title.has_text_frame(&doc).unwrap());
        title.text_frame_target(&mut doc).unwrap();
        assert!(title.has_text_frame(&doc).unwrap());
        assert_eq!(
            text(&doc),
            format!("<c:title><c:tx>{RICH}</c:tx></c:title>")
        );
    }

    #[test]
    fn axis_title_set_has_text_frame_false_removes_tx() {
        let (mut doc, title) = title("<c:tx><c:strRef/></c:tx><c:layout/>");
        title.set_has_text_frame(&mut doc, false).unwrap();
        assert_eq!(text(&doc), "<c:title><c:layout/></c:title>");
        title.set_has_text_frame(&mut doc, true).unwrap();
        assert_eq!(
            text(&doc),
            format!("<c:title><c:tx>{RICH}</c:tx><c:layout/></c:title>")
        );
    }

    fn labels(tag: &str, inner: &str) -> (Document, TickLabels) {
        let (doc, axis) = parse(tag, inner);
        (doc, TickLabels(axis.node))
    }

    const TX_PR: &str =
        "<c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr/></a:pPr></a:p></c:txPr>";

    #[test]
    fn axis_labels_font_target_creates_default_tx_pr() {
        let (mut doc, labels) = labels("valAx", "<c:crossAx val=\"1\"/>");
        labels.font_target(&mut doc).unwrap();
        assert_eq!(
            text(&doc),
            format!("<c:valAx>{TX_PR}<c:crossAx val=\"1\"/></c:valAx>")
        );
    }

    #[test]
    fn axis_labels_font_target_without_paragraph_is_index_error() {
        let (mut doc, labels) = labels("valAx", "<c:txPr><a:bodyPr/></c:txPr>");
        assert_eq!(
            labels.font_target(&mut doc).unwrap_err().to_string(),
            "list index out of range"
        );
    }

    #[test]
    fn axis_gridlines_format_target_adds_them_once() {
        let (mut doc, axis) = parse("catAx", "<c:crossAx val=\"1\"/>");
        let gridlines = MajorGridlines(axis.node);
        let first = gridlines.format_target(&mut doc).unwrap();
        assert_eq!(gridlines.format_target(&mut doc).unwrap(), first);
        assert_eq!(
            text(&doc),
            "<c:catAx><c:majorGridlines/><c:crossAx val=\"1\"/></c:catAx>"
        );
    }

    #[test]
    fn axis_labels_number_format_defaults() {
        let (doc, tick) = labels("catAx", "");
        assert_eq!(tick.number_format(&doc).unwrap(), "General");
        let (doc, tick) = labels("catAx", "<c:numFmt/>");
        assert_eq!(
            tick.number_format(&doc).unwrap_err().to_string(),
            "required 'formatCode' attribute not present on element {http://schemas.openxmlformats.org/drawingml/2006/chart}numFmt"
        );
    }

    #[test]
    fn axis_labels_linked_false_without_num_fmt() {
        for (inner, linked) in [
            ("", false),
            ("<c:numFmt/>", true),
            ("<c:numFmt sourceLinked=\"0\"/>", false),
        ] {
            let (doc, tick) = labels("valAx", inner);
            assert_eq!(
                tick.number_format_is_linked(&doc).unwrap(),
                linked,
                "{inner}"
            );
        }
    }

    #[test]
    fn axis_labels_set_linked_creates_num_fmt_without_format_code() {
        let (mut doc, tick) = labels("valAx", "");
        tick.set_number_format_is_linked(&mut doc, &PyVal::Bool(true))
            .unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:numFmt sourceLinked=\"1\"/></c:valAx>"
        );
        tick.set_number_format_is_linked(&mut doc, &PyVal::None)
            .unwrap();
        assert_eq!(text(&doc), "<c:valAx><c:numFmt/></c:valAx>");
    }

    #[test]
    fn axis_labels_set_format_code_keeps_the_link_and_refuses_a_number() {
        let (mut doc, tick) = labels("valAx", "<c:numFmt sourceLinked=\"1\"/>");
        tick.set_format_code(&mut doc, &str_("0.0%")).unwrap();
        assert_eq!(
            text(&doc),
            "<c:valAx><c:numFmt sourceLinked=\"1\" formatCode=\"0.0%\"/></c:valAx>"
        );
        let (mut doc, tick) = labels("valAx", "");
        assert!(tick.set_format_code(&mut doc, &int(5)).is_err());
        assert_eq!(text(&doc), "<c:valAx><c:numFmt/></c:valAx>");
    }

    #[test]
    fn axis_labels_offset_defaults_and_percent() {
        for (inner, offset) in [
            ("", 100),
            ("<c:lblOffset/>", 100),
            ("<c:lblOffset val=\"50%\"/>", 50),
            ("<c:lblOffset val=\"2000\"/>", 2000),
        ] {
            let (doc, tick) = labels("dateAx", inner);
            assert_eq!(tick.offset(&doc).unwrap(), PyInt::Small(offset), "{inner}");
        }
    }

    #[test]
    fn axis_labels_offset_on_val_ax_is_attribute_error() {
        let (doc, tick) = labels("valAx", "");
        assert_eq!(
            tick.offset(&doc).unwrap_err().to_string(),
            "'CT_ValAx' object has no attribute 'lblOffset'"
        );
    }

    #[test]
    fn axis_labels_clear_offset_rejects_date_and_value_axis() {
        for tag in ["dateAx", "valAx"] {
            let (mut doc, tick) = labels(tag, "");
            assert_eq!(
                tick.set_offset(&mut doc, &int(100))
                    .unwrap_err()
                    .to_string(),
                "only a category axis has an offset",
                "{tag}"
            );
        }
        let (mut doc, tick) = labels("catAx", "<c:lblOffset val=\"40\"/>");
        tick.set_offset(&mut doc, &PyVal::Float(100.0)).unwrap();
        assert_eq!(text(&doc), "<c:catAx/>");
    }

    #[test]
    fn axis_labels_add_offset_rejected_leaves_empty_element() {
        let (mut doc, tick) = labels("catAx", "<c:lblOffset val=\"40\"/>");
        assert_eq!(
            tick.set_offset(&mut doc, &int(1001))
                .unwrap_err()
                .to_string(),
            "value must be in range 0 to 1000 inclusive, got 1001"
        );
        assert_eq!(text(&doc), "<c:catAx><c:lblOffset/></c:catAx>");
        tick.set_offset(&mut doc, &PyVal::Bool(true)).unwrap();
        assert_eq!(text(&doc), "<c:catAx><c:lblOffset val=\"True\"/></c:catAx>");
    }

    #[test]
    fn axis_labels_finish_offset_writes_the_text_the_caller_made() {
        let (mut doc, tick) = labels("catAx", "");
        let added = tick.offset_target(&mut doc).unwrap();
        TickLabels::finish_offset(&mut doc, added, Some("abc")).unwrap();
        assert_eq!(text(&doc), "<c:catAx><c:lblOffset val=\"abc\"/></c:catAx>");
        TickLabels::finish_offset(&mut doc, added, None).unwrap();
        assert_eq!(text(&doc), "<c:catAx><c:lblOffset/></c:catAx>");
    }
}
