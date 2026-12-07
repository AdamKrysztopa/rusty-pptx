//! The chart legend (`c:legend`, `pptx/chart/legend.py`).

use super::Arg;
use super::oxml_chart::{bool_explicit_val, set_bool_explicit_val, set_layout_horz_offset_with};
use super::oxml_datalabel::{legend_def_r_pr, legend_horz_offset};
use crate::error::{Error, Result};
use crate::oxml::EnumMember;
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{
    BASEOXMLELEMENT, ENUM_XL_LEGEND_POSITION, ct_legend, ct_legend_pos,
};
use crate::xml::{Document, NodeId};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Legend(pub NodeId);

/// `XL_LEGEND_POSITION.RIGHT`, what an absent `c:legendPos` reads as.
pub fn default_position() -> Result<&'static EnumMember> {
    ENUM_XL_LEGEND_POSITION
        .members
        .iter()
        .find(|m| m.name == "RIGHT")
        .ok_or_else(|| Error::Attribute("RIGHT".to_owned()))
}

impl Legend {
    /// `defRPr`, with `c:txPr` and its ancestors added.
    pub fn font_target(self, doc: &mut Document) -> Result<NodeId> {
        legend_def_r_pr(doc, self.0)
    }

    pub fn horz_offset(self, doc: &Document) -> Result<f64> {
        legend_horz_offset(doc, self.0)
    }

    /// The `c:layout`, added if absent: what `horz_offset = value` does before it asks
    /// `value == 0.0`.
    pub fn begin_horz_offset(self, doc: &mut Document) -> Result<NodeId> {
        ct_legend::get_or_add_layout(doc, self.0)
    }

    /// The next statements on the layout [`Legend::begin_horz_offset`] answered. `is_zero` is
    /// the caller's `value == 0.0`, which in Python can be anything's `__eq__`: true removes the
    /// `c:manualLayout`; false sets `c:xMode` to `factor` and answers the `c:x` still to be
    /// written.
    pub fn horz_offset_target(
        doc: &mut Document,
        layout: NodeId,
        is_zero: bool,
    ) -> Result<Option<NodeId>> {
        let mut target = None;
        set_layout_horz_offset_with(doc, layout, is_zero, |_, x| {
            target = Some(x);
            Ok(())
        })?;
        Ok(target)
    }

    /// `c:x.val = value`, on the `c:x` [`Legend::horz_offset_target`] answered.
    pub fn finish_horz_offset(doc: &mut Document, x: NodeId, value: &Arg) -> Result<()> {
        engine::set_attr(doc, x, BASEOXMLELEMENT, "val", value)
    }

    pub fn set_horz_offset(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let layout = self.begin_horz_offset(doc)?;
        let is_zero = value.py_eq(&PyVal::Float(0.0));
        match Self::horz_offset_target(doc, layout, is_zero)? {
            None => Ok(()),
            Some(x) => Self::finish_horz_offset(doc, x, value),
        }
    }

    /// True without a `c:overlay`.
    pub fn include_in_layout(self, doc: &Document) -> Result<bool> {
        match ct_legend::overlay(doc, self.0)? {
            None => Ok(true),
            Some(overlay) => bool_explicit_val(doc, overlay),
        }
    }

    /// `None` removes the `c:overlay`.
    pub fn set_include_in_layout(self, doc: &mut Document, value: Option<bool>) -> Result<()> {
        let Some(on) = value else {
            return ct_legend::_remove_overlay(doc, self.0);
        };
        let overlay = ct_legend::get_or_add_overlay(doc, self.0)?;
        set_bool_explicit_val(doc, overlay, on)
    }

    pub fn position(self, doc: &Document) -> Result<&'static EnumMember> {
        let Some(pos) = ct_legend::legendPos(doc, self.0)? else {
            return default_position();
        };
        match ct_legend_pos::val(doc, pos)? {
            PyVal::Enum { member, .. } => Ok(member),
            _ => default_position(),
        }
    }

    /// The `c:legendPos`, added if absent: the first statement of `position = value`.
    pub fn begin_position(self, doc: &mut Document) -> Result<NodeId> {
        ct_legend::get_or_add_legendPos(doc, self.0)
    }

    /// `c:legendPos.val = value`; the default, `RIGHT`, removes the attribute.
    pub fn finish_position(doc: &mut Document, pos: NodeId, value: &Arg) -> Result<()> {
        ct_legend_pos::set_val(doc, pos, value)
    }

    pub fn set_position(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let pos = self.begin_position(doc)?;
        Self::finish_position(doc, pos, value)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::error::Error;
    use crate::oxml::pyval::PyVal;
    use crate::py::PyInt;
    use crate::xml::Document;

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";

    fn parse(inner: &str) -> (Document, Legend) {
        let xml = format!("<c:legend {NS}>{inner}</c:legend>");
        let doc = Document::parse(xml.as_bytes()).unwrap();
        let root = doc.root();
        (doc, Legend(root))
    }

    fn inner(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let all = String::from_utf8(out)
            .unwrap()
            .replace(&format!(" {NS}"), "");
        let body = all.split_once('\n').map_or(all.as_str(), |(_, rest)| rest);
        match body.strip_prefix("<c:legend>") {
            Some(rest) => rest.trim_end_matches("</c:legend>").to_owned(),
            None => {
                assert_eq!(body, "<c:legend/>");
                String::new()
            }
        }
    }

    fn int(v: i128) -> PyVal {
        PyVal::Int(PyInt::Small(v))
    }

    #[test]
    fn legend_is_a_copy_of_its_node() {
        let (_, a) = parse("");
        let b = a;
        assert_eq!(a, b);
        assert_eq!(std::mem::size_of::<Legend>(), std::mem::size_of::<NodeId>());
    }

    // Expected values: python-pptx 1.0.2 probes of 2026-11-22, T28b plan section 2.4.
    #[test]
    fn defaults_on_empty_legend() {
        let (doc, legend) = parse("");
        assert_eq!(legend.horz_offset(&doc).unwrap(), 0.0);
        assert!(legend.include_in_layout(&doc).unwrap());
        assert_eq!(legend.position(&doc).unwrap().name, "RIGHT");
        assert_eq!(inner(&doc), "");
        let (doc, legend) = parse("<c:legendPos/><c:overlay/>");
        assert_eq!(legend.position(&doc).unwrap().name, "RIGHT");
        assert!(legend.include_in_layout(&doc).unwrap());
    }

    #[test]
    fn include_in_layout_is_not_inverted() {
        let (mut doc, legend) = parse("<c:legendPos val=\"b\"/><c:txPr/>");
        legend.set_include_in_layout(&mut doc, Some(true)).unwrap();
        assert_eq!(
            inner(&doc),
            "<c:legendPos val=\"b\"/><c:overlay val=\"1\"/><c:txPr/>"
        );
        assert!(legend.include_in_layout(&doc).unwrap());
        legend.set_include_in_layout(&mut doc, Some(false)).unwrap();
        assert!(!legend.include_in_layout(&doc).unwrap());
    }

    #[test]
    fn set_include_in_layout_none_removes_overlay() {
        let (mut doc, legend) = parse("<c:overlay val=\"0\"/>");
        legend.set_include_in_layout(&mut doc, None).unwrap();
        assert_eq!(inner(&doc), "");
    }

    #[test]
    fn set_position_right_writes_bare_element() {
        let (mut doc, legend) = parse("<c:overlay val=\"1\"/>");
        legend.set_position(&mut doc, &int(-4107)).unwrap();
        assert_eq!(
            inner(&doc),
            "<c:legendPos val=\"b\"/><c:overlay val=\"1\"/>"
        );
        assert_eq!(legend.position(&doc).unwrap().name, "BOTTOM");
        legend.set_position(&mut doc, &int(-4152)).unwrap();
        assert_eq!(inner(&doc), "<c:legendPos/><c:overlay val=\"1\"/>");
    }

    #[test]
    fn set_position_invalid_leaves_empty_element() {
        let (mut doc, legend) = parse("<c:overlay val=\"1\"/>");
        let err = legend.set_position(&mut doc, &PyVal::None).unwrap_err();
        // python-pptx 1.0.2, T28b plan section 2.4, `lpos=None`.
        assert!(
            matches!(&err, Error::Value(m) if m == "None is not a valid XL_LEGEND_POSITION"),
            "{err:?}"
        );
        assert_eq!(inner(&doc), "<c:legendPos/><c:overlay val=\"1\"/>");
    }

    #[test]
    fn set_horz_offset_writes_a_factor_offset_and_zero_keeps_the_empty_layout() {
        let (mut doc, legend) = parse("<c:overlay val=\"0\"/>");
        legend
            .set_horz_offset(&mut doc, &PyVal::Float(0.5))
            .unwrap();
        assert_eq!(
            inner(&doc),
            "<c:layout><c:manualLayout><c:xMode/><c:x val=\"0.5\"/></c:manualLayout></c:layout><c:overlay val=\"0\"/>"
        );
        assert_eq!(legend.horz_offset(&doc).unwrap(), 0.5);
        legend.set_horz_offset(&mut doc, &int(0)).unwrap();
        assert_eq!(inner(&doc), "<c:layout/><c:overlay val=\"0\"/>");
    }

    #[test]
    fn set_horz_offset_rejected_after_layout_created() {
        let (mut doc, legend) = parse(
            "<c:layout><c:manualLayout><c:xMode val=\"edge\"/><c:x val=\"0.1\"/></c:manualLayout></c:layout>",
        );
        let err = legend
            .set_horz_offset(&mut doc, &PyVal::Str("x".to_owned()))
            .unwrap_err();
        // python-pptx 1.0.2, T28b plan section 2.4, `horz='x'`.
        assert!(
            matches!(&err, Error::Type(m) if m == "value must be a number, got <class 'str'>"),
            "{err:?}"
        );
        assert_eq!(
            inner(&doc),
            "<c:layout><c:manualLayout><c:xMode/><c:x val=\"0.1\"/></c:manualLayout></c:layout>"
        );
    }

    #[test]
    fn the_callers_zero_test_decides_on_the_layout_the_setter_began_with() {
        let (mut doc, legend) =
            parse("<c:layout><c:manualLayout><c:x val=\"0.1\"/></c:manualLayout></c:layout>");
        let layout = legend.begin_horz_offset(&mut doc).unwrap();
        // an `__eq__` that takes the layout out before it answers: upstream keeps the one it has
        doc.remove(layout).unwrap();
        assert_eq!(
            Legend::horz_offset_target(&mut doc, layout, true).unwrap(),
            None
        );
        assert_eq!(inner(&doc), "");
    }

    #[test]
    fn the_offset_target_is_made_before_the_value_is_converted() {
        let (mut doc, legend) = parse("");
        let layout = legend.begin_horz_offset(&mut doc).unwrap();
        assert!(
            Legend::horz_offset_target(&mut doc, layout, false)
                .unwrap()
                .is_some()
        );
        assert_eq!(
            inner(&doc),
            "<c:layout><c:manualLayout><c:xMode/><c:x/></c:manualLayout></c:layout>"
        );
    }

    #[test]
    fn font_target_in_schema_position() {
        let (mut doc, legend) = parse("<c:legendPos val=\"r\"/><c:extLst/>");
        legend.font_target(&mut doc).unwrap();
        assert_eq!(
            inner(&doc),
            "<c:legendPos val=\"r\"/><c:txPr><a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr/></a:pPr></a:p></c:txPr><c:extLst/>"
        );
    }
}
