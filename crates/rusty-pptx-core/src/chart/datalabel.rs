//! Data labels (`pptx/chart/datalabel.py`): the `c:dLbls` of a series or plot, and one point's
//! label by index.

use super::Arg;
use super::oxml_chart::{bool_explicit_val, set_bool_explicit_val, xpath_nodes};
use super::oxml_datalabel::{
    d_lbl_get_or_add_rich, d_lbl_get_or_add_tx_rich, d_lbl_remove_tx_rich, d_lbls_def_r_pr,
    d_lbls_get_d_lbl_for_point_text, d_lbls_insert_d_lbl_in_sequence_with,
};
use super::oxml_series::{ser_get_d_lbl_with, ser_get_or_add_d_lbl_with};
use crate::error::{Error, Result};
use crate::oxml::EnumMember;
use crate::oxml::engine;
use crate::oxml::pyval::{PyVal, percent_d};
use crate::oxml::schema_generated::{
    BASEOXMLELEMENT, ct_dlbl, ct_dlbl_pos, ct_dlbls, ct_num_fmt, ct_series_composite,
};
use crate::py::PyInt;
use crate::xml::{Document, NodeId};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DataLabels(pub NodeId);

/// The five `show_*` switches of a `c:dLbls`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Show {
    CategoryName,
    LegendKey,
    Percentage,
    SeriesName,
    Value,
}

impl Show {
    fn get_or_add(self, doc: &mut Document, d_lbls: NodeId) -> Result<NodeId> {
        match self {
            Show::CategoryName => ct_dlbls::get_or_add_showCatName(doc, d_lbls),
            Show::LegendKey => ct_dlbls::get_or_add_showLegendKey(doc, d_lbls),
            Show::Percentage => ct_dlbls::get_or_add_showPercent(doc, d_lbls),
            Show::SeriesName => ct_dlbls::get_or_add_showSerName(doc, d_lbls),
            Show::Value => ct_dlbls::get_or_add_showVal(doc, d_lbls),
        }
    }
}

/// The enum member a `c:dLblPos/@val` read answers.
fn position_member(doc: &Document, pos: NodeId) -> Result<&'static EnumMember> {
    match ct_dlbl_pos::val(doc, pos)? {
        PyVal::Enum { member, .. } => Ok(member),
        other => Err(Error::Value(format!("c:dLblPos/@val read as {other:?}"))),
    }
}

/// `c:dLblPos.val = value`.
fn set_position_val(doc: &mut Document, pos: NodeId, value: &Arg) -> Result<()> {
    ct_dlbl_pos::set_val(doc, pos, value)
}

impl DataLabels {
    /// `defRPr`, with `c:txPr` and its ancestors added.
    pub fn font_target(self, doc: &mut Document) -> Result<NodeId> {
        d_lbls_def_r_pr(doc, self.0)
    }

    /// `General` without a `c:numFmt`.
    pub fn number_format(self, doc: &Document) -> Result<String> {
        let Some(num_fmt) = ct_dlbls::numFmt(doc, self.0)? else {
            return Ok("General".to_owned());
        };
        match ct_num_fmt::formatCode(doc, num_fmt)? {
            PyVal::Str(code) => Ok(code),
            other => Err(Error::Value(format!("formatCode read as {other:?}"))),
        }
    }

    /// `get_or_add_numFmt().formatCode = value`. The property then sets
    /// `number_format_is_linked` to false, through the object it was called on.
    pub fn set_format_code(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let num_fmt = self.begin_number_format(doc)?;
        Self::finish_format_code(doc, num_fmt, value)
    }

    /// `c:numFmt.formatCode = value`, on the element [`DataLabels::begin_number_format`]
    /// answered.
    pub fn finish_format_code(doc: &mut Document, num_fmt: NodeId, value: &Arg) -> Result<()> {
        ct_num_fmt::set_formatCode(doc, num_fmt, value)
    }

    /// True without a `c:numFmt` and without its `sourceLinked`.
    pub fn number_format_is_linked(self, doc: &Document) -> Result<bool> {
        let Some(num_fmt) = ct_dlbls::numFmt(doc, self.0)? else {
            return Ok(true);
        };
        match ct_num_fmt::sourceLinked(doc, num_fmt)? {
            PyVal::Bool(linked) => Ok(linked),
            _ => Ok(true),
        }
    }

    /// The `c:numFmt`, added if absent: the first statement of `number_format = value` and of
    /// `number_format_is_linked = value`.
    pub fn begin_number_format(self, doc: &mut Document) -> Result<NodeId> {
        ct_dlbls::get_or_add_numFmt(doc, self.0)
    }

    pub fn finish_number_format_is_linked(
        doc: &mut Document,
        num_fmt: NodeId,
        value: &Arg,
    ) -> Result<()> {
        ct_num_fmt::set_sourceLinked(doc, num_fmt, value)
    }

    pub fn set_number_format_is_linked(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let num_fmt = self.begin_number_format(doc)?;
        Self::finish_number_format_is_linked(doc, num_fmt, value)
    }

    pub fn position(self, doc: &Document) -> Result<Option<&'static EnumMember>> {
        match ct_dlbls::dLblPos(doc, self.0)? {
            None => Ok(None),
            Some(pos) => position_member(doc, pos).map(Some),
        }
    }

    pub fn remove_position(self, doc: &mut Document) -> Result<()> {
        ct_dlbls::_remove_dLblPos(doc, self.0)
    }

    /// The `c:dLblPos`, added if absent: the first statement of `position = value`.
    pub fn begin_position(self, doc: &mut Document) -> Result<NodeId> {
        ct_dlbls::get_or_add_dLblPos(doc, self.0)
    }

    pub fn finish_position(doc: &mut Document, pos: NodeId, value: &Arg) -> Result<()> {
        set_position_val(doc, pos, value)
    }

    /// `None` removes the `c:dLblPos`.
    pub fn set_position(self, doc: &mut Document, value: &Arg) -> Result<()> {
        if matches!(value, PyVal::None) {
            return self.remove_position(doc);
        }
        let pos = self.begin_position(doc)?;
        Self::finish_position(doc, pos, value)
    }

    /// A read that writes: the switch is added with `val="0"` when absent.
    pub fn show(self, doc: &mut Document, which: Show) -> Result<bool> {
        let el = which.get_or_add(doc, self.0)?;
        bool_explicit_val(doc, el)
    }

    pub fn set_show(self, doc: &mut Document, which: Show, on: bool) -> Result<()> {
        let el = which.get_or_add(doc, self.0)?;
        set_bool_explicit_val(doc, el, on)
    }
}

/// One `c:dLbl`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PointLabel(pub NodeId);

impl PointLabel {
    /// Whether the label holds `c:tx/c:rich`; a string reference is not a text frame.
    pub fn has_rich(self, doc: &Document) -> Result<bool> {
        Ok(!xpath_nodes(doc, self.0, "c:tx/c:rich")?.is_empty())
    }

    pub fn position(self, doc: &Document) -> Result<Option<&'static EnumMember>> {
        match ct_dlbl::dLblPos(doc, self.0)? {
            None => Ok(None),
            Some(pos) => position_member(doc, pos).map(Some),
        }
    }

    pub fn remove_position(self, doc: &mut Document) -> Result<()> {
        ct_dlbl::_remove_dLblPos(doc, self.0)
    }

    /// The `c:dLblPos`, added if absent.
    pub fn begin_position(self, doc: &mut Document) -> Result<NodeId> {
        ct_dlbl::get_or_add_dLblPos(doc, self.0)
    }

    pub fn finish_position(doc: &mut Document, pos: NodeId, value: &Arg) -> Result<()> {
        set_position_val(doc, pos, value)
    }

    /// `c:spPr` and `c:txPr` go: a label with a text frame must have neither.
    fn drop_formatting(self, doc: &mut Document) -> Result<()> {
        ct_dlbl::_remove_spPr(doc, self.0)?;
        ct_dlbl::_remove_txPr(doc, self.0)
    }

    /// The `c:rich` of the text frame.
    pub fn rich_target(self, doc: &mut Document) -> Result<NodeId> {
        self.drop_formatting(doc)?;
        d_lbl_get_or_add_rich(doc, self.0)
    }

    /// The `c:tx` holding the `c:rich`.
    pub fn tx_rich_target(self, doc: &mut Document) -> Result<NodeId> {
        self.drop_formatting(doc)?;
        d_lbl_get_or_add_tx_rich(doc, self.0)
    }

    pub fn tx_pr_target(self, doc: &mut Document) -> Result<NodeId> {
        ct_dlbl::get_or_add_txPr(doc, self.0)
    }

    pub fn remove_tx_rich(self, doc: &mut Document) -> Result<()> {
        d_lbl_remove_tx_rich(doc, self.0)
    }
}

/// The label of the point `idx` of the series `ser`. The index is the value as it was given:
/// `"%d" % idx` names the `c:dLbl` to find and the value itself is written into a new one.
#[derive(Clone, Copy, Debug)]
pub struct DataLabel<'a> {
    pub ser: NodeId,
    pub idx: &'a Arg,
}

impl DataLabel<'_> {
    /// `ser.get_dLbl(idx)`: nothing is created.
    pub fn d_lbl(self, doc: &Document) -> Result<Option<NodeId>> {
        ser_get_d_lbl_with(doc, self.ser, || percent_d(self.idx))
    }

    /// `ser.get_or_add_dLbl(idx)`: `c:dLbls` first, then the label, so a rejected index leaves
    /// the `c:dLbls` behind.
    pub fn get_or_add_d_lbl(self, doc: &mut Document) -> Result<NodeId> {
        ser_get_or_add_d_lbl_with(
            doc,
            self.ser,
            || percent_d(self.idx),
            |doc, e| set_idx(doc, e, self.idx),
        )
    }

    /// `ser.dLbls`. With [`DataLabel::d_lbls_target`], [`DataLabel::find_in`] and
    /// [`DataLabel::insert_in`] the two lookups above in steps, for a caller whose `"%d" % idx`
    /// or value conversion runs Python code between them.
    pub fn d_lbls(doc: &Document, ser: NodeId) -> Result<Option<NodeId>> {
        ct_series_composite::dLbls(doc, ser)
    }

    pub fn d_lbls_target(doc: &mut Document, ser: NodeId) -> Result<NodeId> {
        ct_series_composite::get_or_add_dLbls(doc, ser)
    }

    pub fn find_in(doc: &Document, d_lbls: NodeId, idx_text: &str) -> Result<Option<NodeId>> {
        d_lbls_get_d_lbl_for_point_text(doc, d_lbls, idx_text)
    }

    /// A new `c:dLbl` for the index `value`, in sequence.
    pub fn insert_in(doc: &mut Document, d_lbls: NodeId, value: &Arg) -> Result<NodeId> {
        d_lbls_insert_d_lbl_in_sequence_with(doc, d_lbls, |doc, e| set_idx(doc, e, value))
    }

    fn label(self, doc: &Document) -> Result<Option<PointLabel>> {
        Ok(self.d_lbl(doc)?.map(PointLabel))
    }

    fn label_target(self, doc: &mut Document) -> Result<PointLabel> {
        self.get_or_add_d_lbl(doc).map(PointLabel)
    }

    pub fn has_text_frame(self, doc: &Document) -> Result<bool> {
        match self.label(doc)? {
            None => Ok(false),
            Some(label) => label.has_rich(doc),
        }
    }

    pub fn set_has_text_frame(self, doc: &mut Document, on: bool) -> Result<()> {
        if on {
            self.tx_rich_target(doc).map(drop)
        } else {
            self.remove_tx_rich(doc)
        }
    }

    pub fn position(self, doc: &Document) -> Result<Option<&'static EnumMember>> {
        match self.label(doc)? {
            None => Ok(None),
            Some(label) => label.position(doc),
        }
    }

    /// `None` removes the position of an existing label and creates nothing.
    pub fn set_position(self, doc: &mut Document, value: &Arg) -> Result<()> {
        if matches!(value, PyVal::None) {
            return match self.label(doc)? {
                None => Ok(()),
                Some(label) => label.remove_position(doc),
            };
        }
        let pos = self.label_target(doc)?.begin_position(doc)?;
        PointLabel::finish_position(doc, pos, value)
    }

    pub fn rich_target(self, doc: &mut Document) -> Result<NodeId> {
        self.label_target(doc)?.rich_target(doc)
    }

    pub fn tx_rich_target(self, doc: &mut Document) -> Result<NodeId> {
        self.label_target(doc)?.tx_rich_target(doc)
    }

    pub fn tx_pr_target(self, doc: &mut Document) -> Result<NodeId> {
        self.label_target(doc)?.tx_pr_target(doc)
    }

    pub fn remove_tx_rich(self, doc: &mut Document) -> Result<()> {
        match self.label(doc)? {
            None => Ok(()),
            Some(label) => label.remove_tx_rich(doc),
        }
    }
}

/// `c:idx.val = value`, answering the integer written for the comparison that places the label.
fn set_idx(doc: &mut Document, idx: NodeId, value: &Arg) -> Result<PyInt> {
    engine::set_attr(doc, idx, BASEOXMLELEMENT, "val", value)?;
    value
        .integral()
        .ok_or_else(|| Error::Type("value must be an integral type".to_owned()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::error::Error;
    use crate::oxml::pyval::PyVal;
    use crate::py::PyInt;
    use crate::xml::Document;

    const NS: &str = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";
    const BODY: &str = "<a:bodyPr/><a:lstStyle/><a:p><a:pPr><a:defRPr/></a:pPr></a:p>";
    const SHOWS: &str = "<c:showLegendKey val=\"0\"/><c:showVal val=\"1\"/><c:showCatName val=\"0\"/><c:showSerName val=\"0\"/><c:showPercent val=\"0\"/><c:showBubbleSize val=\"0\"/>";
    const DEFAULTS: &str = "<c:showLegendKey val=\"0\"/><c:showVal val=\"0\"/><c:showCatName val=\"0\"/><c:showSerName val=\"0\"/><c:showPercent val=\"0\"/><c:showBubbleSize val=\"0\"/><c:showLeaderLines val=\"1\"/>";

    fn parse(tag: &str, inner: &str) -> Document {
        let xml = format!("<{tag} {NS}>{inner}</{tag}>");
        Document::parse(xml.as_bytes()).unwrap()
    }

    /// The children of the root, as text.
    fn inner(doc: &Document) -> String {
        let mut out = Vec::new();
        doc.serialize(&mut out);
        let all = String::from_utf8(out)
            .unwrap()
            .replace(&format!(" {NS}"), "");
        let body = all.split_once('\n').map_or(all.as_str(), |(_, rest)| rest);
        match body.split_once('>') {
            Some((open, rest)) if !open.ends_with('/') => {
                rest[..rest.rfind("</").unwrap()].to_owned()
            }
            _ => String::new(),
        }
    }

    fn ser(inner_xml: &str) -> (Document, NodeId) {
        let doc = parse(
            "c:ser",
            &format!("<c:idx val=\"0\"/><c:order val=\"0\"/>{inner_xml}<c:val/>"),
        );
        let root = doc.root();
        (doc, root)
    }

    fn in_ser(d_lbls: &str) -> String {
        format!("<c:idx val=\"0\"/><c:order val=\"0\"/>{d_lbls}<c:val/>")
    }

    fn int(v: i128) -> PyVal {
        PyVal::Int(PyInt::Small(v))
    }

    // Expected values: python-pptx 1.0.2 probes of 2026-11-22, T28b plan sections 2.2 and 2.3.
    #[test]
    fn show_getter_creates_child_with_val_0() {
        let mut doc = parse("c:dLbls", "");
        let labels = DataLabels(doc.root());
        assert!(!labels.show(&mut doc, Show::Value).unwrap());
        assert_eq!(inner(&doc), "<c:showVal val=\"0\"/>");
    }

    #[test]
    fn show_children_in_schema_order() {
        let all = [
            Show::LegendKey,
            Show::Value,
            Show::CategoryName,
            Show::SeriesName,
            Show::Percentage,
        ];
        let mut backward = all;
        backward.reverse();
        for order in [all, backward] {
            let mut doc = parse("c:dLbls", "");
            let labels = DataLabels(doc.root());
            for which in order {
                labels.show(&mut doc, which).unwrap();
            }
            assert_eq!(
                inner(&doc),
                "<c:showLegendKey val=\"0\"/><c:showVal val=\"0\"/><c:showCatName val=\"0\"/><c:showSerName val=\"0\"/><c:showPercent val=\"0\"/>"
            );
        }
    }

    #[test]
    fn show_existing_without_val_is_true() {
        let mut doc = parse("c:dLbls", "<c:showVal/>");
        let labels = DataLabels(doc.root());
        assert!(labels.show(&mut doc, Show::Value).unwrap());
    }

    #[test]
    fn set_show_writes_explicit_0_and_1() {
        let mut doc = parse("c:dLbls", "<c:showPercent val=\"1\"/>");
        let labels = DataLabels(doc.root());
        labels.set_show(&mut doc, Show::Value, true).unwrap();
        assert_eq!(
            inner(&doc),
            "<c:showVal val=\"1\"/><c:showPercent val=\"1\"/>"
        );
        labels.set_show(&mut doc, Show::Value, false).unwrap();
        assert!(!labels.show(&mut doc, Show::Value).unwrap());
    }

    #[test]
    fn linked_true_without_num_fmt() {
        let mut doc = parse("c:dLbls", "");
        let labels = DataLabels(doc.root());
        assert_eq!(labels.number_format(&doc).unwrap(), "General");
        assert!(labels.number_format_is_linked(&doc).unwrap());
        assert_eq!(labels.position(&doc).unwrap(), None);
        assert_eq!(inner(&doc), "");
        labels
            .set_format_code(&mut doc, &PyVal::Str("0%".to_owned()))
            .unwrap();
        assert!(labels.number_format_is_linked(&doc).unwrap());
        labels
            .set_number_format_is_linked(&mut doc, &PyVal::Bool(false))
            .unwrap();
        assert_eq!(
            inner(&doc),
            "<c:numFmt formatCode=\"0%\" sourceLinked=\"0\"/>"
        );
        assert!(!labels.number_format_is_linked(&doc).unwrap());
        assert_eq!(labels.number_format(&doc).unwrap(), "0%");
        labels
            .set_number_format_is_linked(&mut doc, &PyVal::None)
            .unwrap();
        assert_eq!(inner(&doc), "<c:numFmt formatCode=\"0%\"/>");
    }

    #[test]
    fn set_position_none_removes() {
        let mut doc = parse("c:dLbls", "<c:showVal val=\"1\"/>");
        let labels = DataLabels(doc.root());
        labels.set_position(&mut doc, &int(-4108)).unwrap();
        assert_eq!(
            inner(&doc),
            "<c:dLblPos val=\"ctr\"/><c:showVal val=\"1\"/>"
        );
        assert_eq!(labels.position(&doc).unwrap().unwrap().name, "CENTER");
        labels.set_position(&mut doc, &PyVal::None).unwrap();
        assert_eq!(inner(&doc), "<c:showVal val=\"1\"/>");
    }

    #[test]
    fn set_position_invalid_leaves_empty_element() {
        let mut doc = parse("c:dLbls", "<c:showVal val=\"1\"/>");
        let labels = DataLabels(doc.root());
        let err = labels
            .set_position(&mut doc, &PyVal::Str("ctr".to_owned()))
            .unwrap_err();
        // python-pptx 1.0.2, T28b plan section 2.2, `pos='ctr'`.
        assert!(
            matches!(&err, Error::Value(m) if m == "'ctr' is not a valid XL_DATA_LABEL_POSITION"),
            "{err:?}"
        );
        assert_eq!(inner(&doc), "<c:dLblPos/><c:showVal val=\"1\"/>");
    }

    #[test]
    fn set_format_code_rejected_leaves_empty_num_fmt() {
        let mut doc = parse("c:dLbls", "<c:showVal val=\"1\"/>");
        let labels = DataLabels(doc.root());
        let err = labels.set_format_code(&mut doc, &int(5)).unwrap_err();
        // python-pptx 1.0.2, T28b plan section 2.2, `nf=5`.
        assert!(
            matches!(&err, Error::Type(m) if m == "value must be a string, got <class 'int'>"),
            "{err:?}"
        );
        assert_eq!(inner(&doc), "<c:numFmt/><c:showVal val=\"1\"/>");
    }

    #[test]
    fn font_target_of_a_set_precedes_the_show_children() {
        let mut doc = parse("c:dLbls", "<c:showVal val=\"1\"/>");
        let labels = DataLabels(doc.root());
        labels.font_target(&mut doc).unwrap();
        assert_eq!(
            inner(&doc),
            format!("<c:txPr>{BODY}</c:txPr><c:showVal val=\"1\"/>")
        );
    }

    #[test]
    fn getters_create_nothing() {
        let (doc, root) = ser("");
        let idx = int(2);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        assert_eq!(label.d_lbl(&doc).unwrap(), None);
        assert!(!label.has_text_frame(&doc).unwrap());
        assert_eq!(label.position(&doc).unwrap(), None);
        assert_eq!(inner(&doc), in_ser(""));
    }

    #[test]
    fn set_position_none_without_label_creates_nothing() {
        let (mut doc, root) = ser("");
        let idx = int(2);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        label.set_position(&mut doc, &PyVal::None).unwrap();
        label.set_has_text_frame(&mut doc, false).unwrap();
        assert_eq!(inner(&doc), in_ser(""));
    }

    #[test]
    fn set_position_creates_dlbls_and_dlbl_with_defaults() {
        let (mut doc, root) = ser("");
        let idx = int(2);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        label.set_position(&mut doc, &int(-4108)).unwrap();
        assert_eq!(
            inner(&doc),
            in_ser(&format!(
                "<c:dLbls><c:dLbl><c:idx val=\"2\"/><c:spPr/><c:txPr>{BODY}</c:txPr><c:dLblPos val=\"ctr\"/>{SHOWS}</c:dLbl>{DEFAULTS}</c:dLbls>"
            ))
        );
        assert_eq!(label.position(&doc).unwrap().unwrap().name, "CENTER");
        label.set_position(&mut doc, &PyVal::None).unwrap();
        assert_eq!(label.position(&doc).unwrap(), None);
    }

    #[test]
    fn rich_target_removes_sp_pr_and_tx_pr() {
        let (mut doc, root) = ser("");
        let idx = int(1);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        label.rich_target(&mut doc).unwrap();
        assert_eq!(
            inner(&doc),
            in_ser(&format!(
                "<c:dLbls><c:dLbl><c:idx val=\"1\"/><c:tx><c:rich>{BODY}</c:rich></c:tx>{SHOWS}</c:dLbl>{DEFAULTS}</c:dLbls>"
            ))
        );
        assert!(label.has_text_frame(&doc).unwrap());
    }

    #[test]
    fn has_text_frame_false_for_str_ref() {
        let (mut doc, root) =
            ser("<c:dLbls><c:dLbl><c:idx val=\"1\"/><c:tx><c:strRef/></c:tx></c:dLbl></c:dLbls>");
        let idx = int(1);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        assert!(!label.has_text_frame(&doc).unwrap());
        label.set_has_text_frame(&mut doc, true).unwrap();
        assert!(label.has_text_frame(&doc).unwrap());
        assert!(!inner(&doc).contains("strRef"));
    }

    #[test]
    fn remove_tx_rich_keeps_str_ref_tx() {
        let before =
            "<c:dLbls><c:dLbl><c:idx val=\"1\"/><c:tx><c:strRef/></c:tx></c:dLbl></c:dLbls>";
        let (mut doc, root) = ser(before);
        let idx = int(1);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        label.set_has_text_frame(&mut doc, false).unwrap();
        assert_eq!(inner(&doc), in_ser(before));
    }

    #[test]
    fn tx_pr_target_after_rich_adds_tx_pr_after_tx() {
        let (mut doc, root) = ser("");
        let idx = int(1);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        label.rich_target(&mut doc).unwrap();
        label.tx_pr_target(&mut doc).unwrap();
        assert!(inner(&doc).contains(&format!(
            "<c:tx><c:rich>{BODY}</c:rich></c:tx><c:txPr>{BODY}</c:txPr><c:showLegendKey"
        )));
    }

    #[test]
    fn idx_true_finds_1_and_writes_true() {
        let (doc, root) =
            ser("<c:dLbls><c:dLbl><c:idx val=\"1\"/><c:dLblPos val=\"t\"/></c:dLbl></c:dLbls>");
        let yes = PyVal::Bool(true);
        let label = DataLabel {
            ser: root,
            idx: &yes,
        };
        assert_eq!(label.position(&doc).unwrap().unwrap().name, "ABOVE");
        let (mut doc, root) = ser("");
        let label = DataLabel {
            ser: root,
            idx: &yes,
        };
        label.get_or_add_d_lbl(&mut doc).unwrap();
        assert!(inner(&doc).contains("<c:idx val=\"True\"/>"));
    }

    #[test]
    fn idx_negative_rejected_after_dlbls_created() {
        let (mut doc, root) = ser("");
        let idx = int(-1);
        let label = DataLabel {
            ser: root,
            idx: &idx,
        };
        let err = label.get_or_add_d_lbl(&mut doc).unwrap_err();
        // python-pptx 1.0.2, T28b plan section 2.3, `idx=-1`.
        assert!(
            matches!(&err, Error::Value(m) if m == "value must be in range 0 to 4294967295 inclusive, got -1"),
            "{err:?}"
        );
        assert_eq!(
            inner(&doc),
            in_ser(&format!("<c:dLbls>{DEFAULTS}</c:dLbls>"))
        );
    }

    #[test]
    fn a_label_is_found_by_the_text_the_caller_formatted() {
        let (mut doc, root) = ser("");
        assert_eq!(DataLabel::d_lbls(&doc, root).unwrap(), None);
        let d_lbls = DataLabel::d_lbls_target(&mut doc, root).unwrap();
        assert_eq!(DataLabel::d_lbls(&doc, root).unwrap(), Some(d_lbls));
        assert_eq!(DataLabel::find_in(&doc, d_lbls, "4").unwrap(), None);
        let made = DataLabel::insert_in(&mut doc, d_lbls, &int(4)).unwrap();
        assert_eq!(DataLabel::find_in(&doc, d_lbls, "4").unwrap(), Some(made));
    }
}
