//! `pptx/oxml/chart/axis.py`: `BaseAxisElement` (the three axis classes) and `CT_Scaling`. The
//! axis lookups use the engine with the base class as hint, so the element's own class decides.

use super::oxml_dispatch::{add_with_f64, attr_f64, attr_str, set_str};
use super::oxml_templates_generated as tmpl;
use crate::error::Result;
use crate::oxml::engine;
use crate::oxml::schema_generated::{BASEOXMLELEMENT, ct_scaling};
use crate::shapes::detached;
use crate::xml::{Document, NodeId};

fn scaling(doc: &Document, ax: NodeId) -> Result<NodeId> {
    engine::get_required(doc, ax, BASEOXMLELEMENT, "scaling")
}

/// `BaseAxisElement.defRPr`: `c:txPr/a:p/a:pPr/a:defRPr`, with its ancestors added when absent.
pub fn axis_def_r_pr(doc: &mut Document, ax: NodeId) -> Result<NodeId> {
    let tx_pr = engine::get_or_add(doc, ax, BASEOXMLELEMENT, "get_or_add_txPr")?;
    crate::text::def_rpr(doc, tx_pr)
}

/// `BaseAxisElement.orientation`: `c:scaling/c:orientation/@val`, `minMax` when absent.
pub fn axis_orientation(doc: &Document, ax: NodeId) -> Result<String> {
    match ct_scaling::orientation(doc, scaling(doc, ax)?)? {
        None => Ok("minMax".to_owned()),
        Some(o) => attr_str(doc, o, "val"),
    }
}

/// `BaseAxisElement.orientation = value`: the `c:orientation` is removed, then added with
/// `maxMin` when `value == "maxMin"`; a failed set elsewhere leaves it removed.
pub fn set_axis_orientation(doc: &mut Document, ax: NodeId, max_min: bool) -> Result<()> {
    set_axis_orientation_with(doc, ax, max_min, |doc, o| set_str(doc, o, "val", "maxMin"))
}

/// [`set_axis_orientation`] with a caller-provided writer for `c:orientation/@val` so equality-
/// accepted values keep their own conversion/validation.
pub fn set_axis_orientation_with(
    doc: &mut Document,
    ax: NodeId,
    max_min: bool,
    set_val: impl FnOnce(&mut Document, NodeId) -> Result<()>,
) -> Result<()> {
    ct_scaling::_remove_orientation(doc, scaling(doc, ax)?)?;
    if max_min {
        let o = ct_scaling::get_or_add_orientation(doc, scaling(doc, ax)?)?;
        set_val(doc, o)?;
    }
    Ok(())
}

/// `BaseAxisElement._new_title`.
pub fn axis_new_title(doc: &mut Document) -> Result<NodeId> {
    super::oxml_title::new_title(doc)
}

/// `BaseAxisElement._new_txPr`.
pub fn axis_new_tx_pr(doc: &mut Document) -> Result<NodeId> {
    detached(doc, tmpl::NEW_TX_PR)
}

/// `CT_Scaling.maximum`: the `c:max/@val` float, `None` without a `c:max`.
pub fn scaling_maximum(doc: &Document, sc: NodeId) -> Result<Option<f64>> {
    match ct_scaling::max(doc, sc)? {
        None => Ok(None),
        Some(m) => attr_f64(doc, m, "val").map(Some),
    }
}

/// `CT_Scaling.maximum = value`: the `c:max` is removed, and added again unless `value` is `None`.
pub fn set_scaling_maximum(doc: &mut Document, sc: NodeId, value: Option<f64>) -> Result<()> {
    ct_scaling::_remove_max(doc, sc)?;
    match value {
        None => Ok(()),
        Some(v) => add_with_f64(doc, sc, "_add_max", v).map(|_| ()),
    }
}

/// `CT_Scaling.minimum`.
pub fn scaling_minimum(doc: &Document, sc: NodeId) -> Result<Option<f64>> {
    match ct_scaling::min(doc, sc)? {
        None => Ok(None),
        Some(m) => attr_f64(doc, m, "val").map(Some),
    }
}

/// `CT_Scaling.minimum = value`.
pub fn set_scaling_minimum(doc: &mut Document, sc: NodeId, value: Option<f64>) -> Result<()> {
    ct_scaling::_remove_min(doc, sc)?;
    match value {
        None => Ok(()),
        Some(v) => add_with_f64(doc, sc, "_add_min", v).map(|_| ()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart::oxml_dispatch::golden;

    #[test]
    fn golden() {
        golden::run("axis");
    }

    fn parse(xml: &str) -> Document {
        let ns = "xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\" xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"";
        Document::parse(xml.replace("NS", ns).as_bytes()).unwrap()
    }

    fn xml(doc: &Document, n: NodeId) -> String {
        golden::tostring(doc, n)
            .replace(
                " xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"",
                "",
            )
            .replace(
                " xmlns:a=\"http://schemas.openxmlformats.org/drawingml/2006/main\"",
                "",
            )
    }

    #[test]
    fn min_set_before_max_still_writes_max_first() {
        let mut doc = parse(r#"<c:scaling NS><c:orientation val="minMax"/></c:scaling>"#);
        let sc = doc.root();
        set_scaling_minimum(&mut doc, sc, Some(1.0)).unwrap();
        set_scaling_maximum(&mut doc, sc, Some(2.0)).unwrap();
        assert_eq!(
            xml(&doc, sc),
            r#"<c:scaling><c:orientation val="minMax"/><c:max val="2.0"/><c:min val="1.0"/></c:scaling>"#
        );
        assert_eq!(scaling_maximum(&doc, sc).unwrap(), Some(2.0));
        set_scaling_maximum(&mut doc, sc, None).unwrap();
        assert_eq!(scaling_maximum(&doc, sc).unwrap(), None);
    }

    #[test]
    fn orientation_is_removed_unless_max_min() {
        let mut doc = parse("<c:valAx NS><c:scaling/><c:delete val=\"0\"/></c:valAx>");
        let ax = doc.root();
        assert_eq!(axis_orientation(&doc, ax).unwrap(), "minMax");
        set_axis_orientation(&mut doc, ax, true).unwrap();
        assert_eq!(axis_orientation(&doc, ax).unwrap(), "maxMin");
        set_axis_orientation(&mut doc, ax, false).unwrap();
        assert_eq!(axis_orientation(&doc, ax).unwrap(), "minMax");
        let doc = parse("<c:valAx NS/>");
        assert_eq!(
            axis_orientation(&doc, doc.root()).unwrap_err().to_string(),
            "required ``<c:scaling>`` child element not present"
        );
    }

    #[test]
    fn def_r_pr_adds_tx_pr_after_delete_on_every_axis_class() {
        for tag in ["c:catAx", "c:dateAx", "c:valAx"] {
            let mut doc = parse(&format!(
                "<{tag} NS><c:scaling/><c:delete val=\"0\"/></{tag}>"
            ));
            let ax = doc.root();
            let d = axis_def_r_pr(&mut doc, ax).unwrap();
            assert_eq!(xml(&doc, d), "<a:defRPr/>");
            assert!(
                xml(&doc, ax).contains("<c:delete val=\"0\"/><c:txPr>"),
                "{tag}"
            );
        }
    }

    #[test]
    fn t30b_192_set_axis_orientation_with_delegates_value_write() {
        let mut doc = parse("<c:valAx NS><c:scaling/></c:valAx>");
        let ax = doc.root();
        let err = set_axis_orientation_with(&mut doc, ax, true, |_, _| {
            Err(crate::error::Error::Value("bad orientation".into()))
        })
        .unwrap_err();
        assert_eq!(err.to_string(), "bad orientation");
    }
}
