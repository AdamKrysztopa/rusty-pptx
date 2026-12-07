//! Shapes: the walk over a shape tree, kind, geometry (placeholders inherit it from layout and
//! master as python-pptx's `shape.left` and friends do), pictures and groups.

use std::rc::Rc;

use super::budget::MAX_GROUP_DEPTH;
use super::ctx::{Ctx, FastError, Res};
use super::model::{PictureModel, PlaceholderModel, ShapeModel};
use super::source::{Lookup, Source};
use crate::enums::{PpPlaceholderType, PptxEnum, XmlEnum};
use crate::opc::constants::rt;
use crate::oxml::pyval::PyVal;
use crate::oxml::simpletypes::SimpleType;
use crate::py::{PyInt, parse_int};
use crate::table::{
    GRAPHIC_DATA_URI_CHART, GRAPHIC_DATA_URI_OLEOBJ, GRAPHIC_DATA_URI_TABLE, ole_is_embedded,
    ole_obj,
};
use crate::xml::{Document, NodeId, NodeKind, QName};

pub(super) struct PhEntry {
    ty: PpPlaceholderType,
    idx: i64,
    /// A `p:sp`, the only element a layout wraps in a class that inherits from the master.
    sp: bool,
    geom: [Option<i64>; 4],
}

/// The placeholders of a layout or master, with the master a layout inherits from.
pub(super) struct PhTable {
    entries: Vec<PhEntry>,
    master: Option<Rc<PhTable>>,
}

/// `LayoutPlaceholder._base_placeholder`'s table; a type outside it is a `KeyError` upstream.
fn master_type(ty: PpPlaceholderType) -> Option<PpPlaceholderType> {
    use PpPlaceholderType as T;
    Some(match ty {
        T::Body
        | T::Chart
        | T::Bitmap
        | T::OrgChart
        | T::MediaClip
        | T::Object
        | T::Picture
        | T::Subtitle
        | T::Table => T::Body,
        T::CenterTitle | T::Title => T::Title,
        T::Date => T::Date,
        T::Footer => T::Footer,
        T::SlideNumber => T::SlideNumber,
        _ => return None,
    })
}

/// What a slide placeholder reads of `slot` (left, top, width, height) when it has no value of
/// its own: the layout placeholder with its index, which in turn asks the master by type.
fn inherited(layout: &PhTable, idx: i64, slot: usize) -> Option<i64> {
    let base = layout.entries.iter().find(|e| e.idx == idx)?;
    if let Some(value) = base.geom[slot] {
        return Some(value);
    }
    if !base.sp {
        return None;
    }
    let wanted = master_type(base.ty)?;
    let master = layout.master.as_ref()?;
    master.entries.iter().find(|e| e.ty == wanted)?.geom[slot]
}

fn first_element_child(doc: &Document, n: NodeId) -> Res<Option<NodeId>> {
    for c in doc.children(n)? {
        if doc.kind(c)? == NodeKind::Element {
            return Ok(Some(c));
        }
    }
    Ok(None)
}

impl<S: Source> Ctx<'_, S> {
    /// The shape elements below `parent` (`iter_shape_elms`), each as a model. `groups` is the
    /// number of `p:grpSp` already open above `parent`.
    pub(super) fn shape_list(
        &mut self,
        doc: &Document,
        parent: NodeId,
        owner: S::Part,
        groups: usize,
    ) -> Res<Vec<ShapeModel>> {
        let mut out = Vec::new();
        for child in doc.children(parent)? {
            if doc.kind(child)? != NodeKind::Element || !self.is_shape_tag(doc, child)? {
                continue;
            }
            self.path.push(out.len() as u32);
            let shape = self.shape(doc, child, owner, groups);
            self.path.pop();
            out.push(shape?);
        }
        Ok(out)
    }

    pub(super) fn is_shape_tag(&self, doc: &Document, n: NodeId) -> Res<bool> {
        let name = doc.name(n)?;
        let q = &self.q;
        Ok(name == q.sp
            || name == q.grp_sp
            || name == q.graphic_frame
            || name == q.cxn_sp
            || name == q.pic
            || name == q.content_part)
    }

    fn shape(
        &mut self,
        doc: &Document,
        el: NodeId,
        owner: S::Part,
        groups: usize,
    ) -> Res<ShapeModel> {
        let q = Rc::clone(&self.q);
        let name = doc.name(el)?;
        let ph = self.ph_element(doc, el)?;
        let c_nv_pr = match first_element_child(doc, el)? {
            Some(nv) => doc.first_child_named(nv, &q.c_nv_pr)?,
            None => None,
        };
        let shape_id = match c_nv_pr.map(|c| doc.attr(c, &q.id)).transpose()?.flatten() {
            Some(text) => self.int_text(text, "shape id")?.unwrap_or(0),
            None => 0,
        };
        let shape_name = match c_nv_pr {
            Some(c) => doc.attr(c, &q.name)?.unwrap_or_default().to_owned(),
            None => String::new(),
        };
        let kind = self.kind(doc, el, &name, ph.is_some(), groups > 0)?;
        let placeholder = match ph {
            Some(ph) => Some(self.placeholder(doc, ph)?),
            None => None,
        };

        let xfrm = self.xfrm(doc, el, &name)?;
        let (mut geom, rotation) = self.read_xfrm(doc, xfrm, true)?;
        if let Some((_, idx)) = placeholder
            && groups == 0
            && geom.iter().any(Option::is_none)
            && (name == q.sp || name == q.pic)
            && let Some(layout) = self.layout_table(owner)?
        {
            for (slot, value) in geom.iter_mut().enumerate() {
                if value.is_none() {
                    *value = inherited(&layout, idx, slot);
                }
            }
        }

        let mut picture = None;
        let mut shapes = Vec::new();
        let mut text_frame = None;
        let mut table = None;
        let mut chart = None;
        if name == q.sp
            && let Some(body) = doc.first_child_named(el, &q.tx_body)?
        {
            text_frame = Some(self.text_frame(doc, body, owner)?);
        } else if name == q.graphic_frame {
            if let Some(tbl) = self.graphic_child(doc, el, &q.tbl)? {
                table = Some(self.table(doc, tbl, owner)?);
            }
            chart = self.chart(doc, el, owner)?;
        }
        if name == q.pic {
            picture = Some(self.picture(doc, el, owner)?);
        } else if name == q.grp_sp {
            if groups >= MAX_GROUP_DEPTH {
                return Err(FastError::Budget(format!(
                    "more than {MAX_GROUP_DEPTH} nested groups"
                )));
            }
            shapes = self.shape_list(doc, el, owner, groups + 1)?;
        }
        Ok(ShapeModel {
            shape_id,
            name: shape_name,
            kind,
            left: geom[0],
            top: geom[1],
            width: geom[2],
            height: geom[3],
            rotation,
            placeholder: placeholder.map(|(ty, idx)| PlaceholderModel { ty: ty.name(), idx }),
            text_frame,
            table,
            chart,
            picture,
            shapes,
        })
    }

    /// `a:graphic/a:graphicData/<tag>` of a graphic frame.
    pub(super) fn graphic_child(
        &self,
        doc: &Document,
        frame: NodeId,
        tag: &QName,
    ) -> Res<Option<NodeId>> {
        let q = &self.q;
        let Some(graphic) = doc.first_child_named(frame, &q.graphic)? else {
            return Ok(None);
        };
        let Some(data) = doc.first_child_named(graphic, &q.graphic_data)? else {
            return Ok(None);
        };
        Ok(doc.first_child_named(data, tag)?)
    }

    /// `./*[1]/p:nvPr/p:ph`.
    pub(super) fn ph_element(&self, doc: &Document, el: NodeId) -> Res<Option<NodeId>> {
        let Some(first) = first_element_child(doc, el)? else {
            return Ok(None);
        };
        for nv in doc.children(first)? {
            if doc.kind(nv)? == NodeKind::Element
                && doc.name(nv)? == self.q.nv_pr
                && let Some(ph) = doc.first_child_named(nv, &self.q.ph)?
            {
                return Ok(Some(ph));
            }
        }
        Ok(None)
    }

    /// The type and index of a `p:ph`; python-pptx's defaults are `OBJECT` and 0.
    fn placeholder(&mut self, doc: &Document, ph: NodeId) -> Res<(PpPlaceholderType, i64)> {
        let q = Rc::clone(&self.q);
        let ty = match doc.attr(ph, &q.ty)? {
            None => PpPlaceholderType::Object,
            Some(text) => match PpPlaceholderType::from_xml(text) {
                Some(ty) => ty,
                None => {
                    self.diag("bad-enum", format!("unknown placeholder type {text:?}"))?;
                    PpPlaceholderType::Object
                }
            },
        };
        let idx = self.int_attr(doc, ph, &q.idx)?.unwrap_or(0);
        Ok((ty, idx))
    }

    pub(super) fn kind(
        &mut self,
        doc: &Document,
        el: NodeId,
        name: &QName,
        has_ph: bool,
        in_group: bool,
    ) -> Res<&'static str> {
        let q = Rc::clone(&self.q);
        if *name == q.grp_sp {
            return Ok("GROUP");
        }
        if *name == q.cxn_sp {
            return Ok("LINE");
        }
        if *name == q.sp {
            if has_ph {
                return Ok("PLACEHOLDER");
            }
            let sp_pr = doc.first_child_named(el, &q.sp_pr)?;
            let has = |tag: &QName| -> Res<bool> {
                Ok(match sp_pr {
                    Some(pr) => doc.first_child_named(pr, tag)?.is_some(),
                    None => false,
                })
            };
            if has(&q.cust_geom)? {
                return Ok("FREEFORM");
            }
            let tx_box = match doc.first_child_named(el, &q.nv_sp_pr)? {
                Some(nv) => match doc.first_child_named(nv, &q.c_nv_sp_pr)? {
                    Some(c) => matches!(doc.attr(c, &q.tx_box)?, Some("1" | "true")),
                    None => false,
                },
                None => false,
            };
            return Ok(if tx_box {
                "TEXT_BOX"
            } else if has(&q.prst_geom)? {
                "AUTO_SHAPE"
            } else {
                "UNKNOWN"
            });
        }
        if *name == q.pic {
            if has_ph && !in_group {
                return Ok("PLACEHOLDER");
            }
            let video = match doc.first_child_named(el, &q.nv_pic_pr)? {
                Some(nv) => match doc.first_child_named(nv, &q.nv_pr)? {
                    Some(pr) => doc.first_child_named(pr, &q.video_file)?.is_some(),
                    None => false,
                },
                None => false,
            };
            return Ok(if video { "MEDIA" } else { "PICTURE" });
        }
        if *name == q.graphic_frame {
            let data = match doc.first_child_named(el, &q.graphic)? {
                Some(g) => doc.first_child_named(g, &q.graphic_data)?,
                None => None,
            };
            let Some(data) = data else {
                return Ok("UNKNOWN");
            };
            return Ok(match doc.attr(data, &q.uri)? {
                Some(GRAPHIC_DATA_URI_CHART) => "CHART",
                Some(GRAPHIC_DATA_URI_TABLE) => "TABLE",
                Some(GRAPHIC_DATA_URI_OLEOBJ) => match ole_obj(doc, data)? {
                    Some(ole) if ole_is_embedded(doc, ole)? => "EMBEDDED_OLE_OBJECT",
                    _ => "LINKED_OLE_OBJECT",
                },
                _ => "UNKNOWN",
            });
        }
        Ok("UNKNOWN")
    }

    /// The `a:xfrm` (or `p:xfrm`) a shape element keeps its geometry in.
    fn xfrm(&self, doc: &Document, el: NodeId, name: &QName) -> Res<Option<NodeId>> {
        let q = &self.q;
        if *name == q.graphic_frame {
            return Ok(doc.first_child_named(el, &q.p_xfrm)?);
        }
        let holder = if *name == q.grp_sp {
            &q.grp_sp_pr
        } else if *name == q.content_part {
            return Ok(None);
        } else {
            &q.sp_pr
        };
        match doc.first_child_named(el, holder)? {
            Some(pr) => Ok(doc.first_child_named(pr, &q.a_xfrm)?),
            None => Ok(None),
        }
    }

    /// Left, top, width, height and rotation of an xfrm. `report` is false where a bad value is
    /// not the deck's own shape (a layout or master read on behalf of a slide).
    fn read_xfrm(
        &mut self,
        doc: &Document,
        xfrm: Option<NodeId>,
        report: bool,
    ) -> Res<([Option<i64>; 4], f64)> {
        let q = Rc::clone(&self.q);
        let Some(xfrm) = xfrm else {
            return Ok(([None; 4], 0.0));
        };
        let mut geom = [None; 4];
        if let Some(off) = doc.first_child_named(xfrm, &q.off)? {
            geom[0] = self.measure(doc, off, &q.x, report)?;
            geom[1] = self.measure(doc, off, &q.y, report)?;
        }
        if let Some(ext) = doc.first_child_named(xfrm, &q.ext)? {
            geom[2] = self.coord(doc, ext, &q.cx, report)?;
            geom[3] = self.coord(doc, ext, &q.cy, report)?;
        }
        let rotation = match self.coord(doc, xfrm, &q.rot, report)? {
            Some(rot) => rot.rem_euclid(21_600_000) as f64 / 60_000.0,
            None => 0.0,
        };
        Ok((geom, rotation))
    }

    /// An `ST_Coordinate`: whole EMU or a universal measure such as `1in`.
    fn measure(
        &mut self,
        doc: &Document,
        n: NodeId,
        name: &QName,
        report: bool,
    ) -> Res<Option<i64>> {
        let Some(text) = doc.attr(n, name)? else {
            return Ok(None);
        };
        let value = match SimpleType::Coordinate.from_xml(text) {
            Ok(PyVal::Length {
                emu: PyInt::Small(v),
                ..
            }) => i64::try_from(v).ok(),
            _ => None,
        };
        if value.is_none() && report {
            self.diag("bad-length", format!("{name} is not a length: {text:?}"))?;
        }
        Ok(value)
    }

    fn coord(&mut self, doc: &Document, n: NodeId, name: &QName, report: bool) -> Res<Option<i64>> {
        if report {
            return self.int_attr(doc, n, name);
        }
        Ok(doc
            .attr(n, name)?
            .and_then(parse_int)
            .as_ref()
            .and_then(super::ctx::to_i64))
    }

    /// `a:blip/@r:embed` of a `p:pic` and the image part it names.
    fn picture(&mut self, doc: &Document, el: NodeId, owner: S::Part) -> Res<PictureModel> {
        let q = Rc::clone(&self.q);
        let blip = match doc.first_child_named(el, &q.blip_fill)? {
            Some(fill) => doc.first_child_named(fill, &q.blip)?,
            None => None,
        };
        let Some(r_id) = blip.map(|b| doc.attr(b, &q.r_embed)).transpose()?.flatten() else {
            return Ok(PictureModel::default());
        };
        let mut model = PictureModel {
            r_id: Some(r_id.to_owned()),
            ..PictureModel::default()
        };
        match self.src.lookup(owner, r_id) {
            Lookup::Part(part) => {
                model.partname = Some(self.src.part_name(part));
                model.content_type = self.src.part_content_type(part);
            }
            Lookup::External(_) => {}
            Lookup::Missing => {
                self.diag(
                    "dangling-rel",
                    format!("picture relationship {r_id:?} is not in the part"),
                )?;
            }
        }
        Ok(model)
    }

    /// The placeholders of the layout `slide` uses (and of its master), built once per part.
    pub(super) fn layout_table(&mut self, slide: S::Part) -> Res<Option<Rc<PhTable>>> {
        let Ok(layout) = self.src.related_by_type(Some(slide), rt::SLIDE_LAYOUT) else {
            return Ok(None);
        };
        if let Some(table) = self.placeholders.get(&layout) {
            return Ok(Some(Rc::clone(table)));
        }
        let master = match self.src.related_by_type(Some(layout), rt::SLIDE_MASTER) {
            Ok(master) => Some(self.ph_table(master, None)?),
            Err(_) => None,
        };
        let table = self.ph_table(layout, master)?;
        Ok(Some(table))
    }

    fn ph_table(&mut self, part: S::Part, master: Option<Rc<PhTable>>) -> Res<Rc<PhTable>> {
        if let Some(table) = self.placeholders.get(&part) {
            return Ok(Rc::clone(table));
        }
        let q = Rc::clone(&self.q);
        let src = self.src;
        let doc = src.part_tree(part)?;
        let tree = match doc.first_child_named(doc.root(), &q.c_sld)? {
            Some(c) => doc.first_child_named(c, &q.sp_tree)?,
            None => None,
        };
        let mut entries = Vec::new();
        if let Some(tree) = tree {
            for child in doc.children(tree)? {
                if doc.kind(child)? != NodeKind::Element || !self.is_shape_tag(doc, child)? {
                    continue;
                }
                let Some(ph) = self.ph_element(doc, child)? else {
                    continue;
                };
                let ty = doc
                    .attr(ph, &q.ty)?
                    .map_or(Some(PpPlaceholderType::Object), PpPlaceholderType::from_xml);
                let idx = self.coord(doc, ph, &q.idx, false)?.unwrap_or(0);
                let name = doc.name(child)?;
                let xfrm = self.xfrm(doc, child, &name)?;
                let (geom, _) = self.read_xfrm(doc, xfrm, false)?;
                entries.push(PhEntry {
                    ty: ty.unwrap_or(PpPlaceholderType::Object),
                    idx,
                    sp: name == q.sp,
                    geom,
                });
            }
        }
        let table = Rc::new(PhTable { entries, master });
        self.placeholders.insert(part, Rc::clone(&table));
        Ok(table)
    }
}
