//! Shapes: the walk over a shape tree, kind, geometry (placeholders inherit it from layout and
//! master as python-pptx's `shape.left` and friends do), pictures and groups.

use std::collections::HashMap;
use std::rc::Rc;
use std::sync::{Arc, PoisonError};

use super::budget::MAX_GROUP_DEPTH;
use super::bullet::{Declared, Inherits, Levels};
use super::ctx::{Ctx, FastError, Res, xsd_bool};
use super::model::{PictureModel, PlaceholderModel, ShapeModel};
use super::source::{Lookup, Source};
use crate::enums::{PpPlaceholderType, PptxEnum, XmlEnum};
use crate::error::Error;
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
    bullets: Levels,
}

/// The placeholders of a layout or master.
pub(super) struct PhTable {
    entries: Vec<PhEntry>,
    /// The first entry with each index, which is how a layout is matched.
    by_idx: HashMap<i64, usize>,
    /// The first entry of each type, which is how a master is matched.
    by_type: HashMap<PpPlaceholderType, usize>,
    /// Title, body and other; only a master declares them.
    text_styles: [Levels; 3],
}

#[derive(Default)]
pub(super) enum Slot {
    #[default]
    Unread,
    Unreadable(String),
    Built(Arc<PhTable>),
}

/// A layout's placeholders and its master's.
pub(super) struct Inheritance {
    layout: Arc<PhTable>,
    master: Option<Arc<PhTable>>,
}

/// Where one slide placeholder looks: entry numbers in an [`Inheritance`].
pub(super) struct Chain {
    base: Option<usize>,
    above: Option<usize>,
    style: usize,
}

fn text_style(ty: PpPlaceholderType) -> usize {
    use PpPlaceholderType as T;
    match ty {
        T::Title | T::CenterTitle => 0,
        T::Date | T::Footer | T::SlideNumber | T::Header => 2,
        _ => 1,
    }
}

impl Inheritance {
    /// The master placeholder a layout one takes after, by type.
    fn above(&self, base: &PhEntry) -> Option<usize> {
        let wanted = master_type(base.ty)?;
        self.master.as_ref()?.by_type.get(&wanted).copied()
    }

    /// The list styles a slide placeholder takes after, nearest first: the layout placeholder
    /// with its index, the master placeholder of that one's kind, the master's text style.
    /// Without such a layout placeholder only the last, by the slide placeholder's own type.
    pub(super) fn chain(&self, ty: PpPlaceholderType, idx: i64) -> Chain {
        let base = self.layout.by_idx.get(&idx).copied();
        let entry = base.map(|n| &self.layout.entries[n]);
        Chain {
            base,
            above: entry.and_then(|e| self.above(e)),
            style: text_style(entry.map_or(ty, |e| e.ty)),
        }
    }

    pub(super) fn at(&self, chain: &Chain, level: usize) -> Declared {
        let own = chain
            .base
            .and_then(|n| self.layout.entries[n].bullets.at(level));
        own.or_else(|| {
            let master = self.master.as_ref()?;
            let entry = chain
                .above
                .and_then(|n| master.entries[n].bullets.at(level));
            entry.or_else(|| master.text_styles[chain.style].at(level))
        })
    }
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
fn inherited(tables: &Inheritance, idx: i64, slot: usize) -> Option<i64> {
    let base = &tables.layout.entries[*tables.layout.by_idx.get(&idx)?];
    if let Some(value) = base.geom[slot] {
        return Some(value);
    }
    if !base.sp {
        return None;
    }
    let above = tables.above(base)?;
    tables.master.as_ref()?.entries[above].geom[slot]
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

    /// The shape's own `p:cNvPr`, under its first child element.
    pub(super) fn c_nv_pr(&self, doc: &Document, el: NodeId) -> Res<Option<NodeId>> {
        Ok(match first_element_child(doc, el)? {
            Some(nv) => doc.first_child_named(nv, &self.q.c_nv_pr)?,
            None => None,
        })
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
        let c_nv_pr = self.c_nv_pr(doc, el)?;
        let shape_id = match c_nv_pr.map(|c| doc.attr(c, &q.id)).transpose()?.flatten() {
            Some(text) => self.int_text(text, "shape id")?.unwrap_or(0),
            None => 0,
        };
        let shape_name = match c_nv_pr {
            Some(c) => doc.attr(c, &q.name)?.unwrap_or_default().to_owned(),
            None => String::new(),
        };
        let hidden = match c_nv_pr {
            Some(c) => self.bool_attr(doc, c, &q.hidden)?.unwrap_or(false),
            None => false,
        };
        let alt = |name: &QName| -> Res<Option<String>> {
            Ok(match c_nv_pr {
                Some(c) => doc.attr(c, name)?.map(str::to_owned),
                None => None,
            })
        };
        let (alt_text, alt_title) = (alt(&q.descr)?, alt(&q.title)?);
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
            && let Some(layout) = self.inheritance(owner)?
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
            let inherits = placeholder.map_or(Inherits::Presentation, |(ty, idx)| {
                Inherits::Placeholder(ty, idx)
            });
            text_frame = Some(self.text_frame(doc, body, owner, inherits)?);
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
            hidden,
            alt_text,
            alt_title,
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
                    Some(c) => doc.attr(c, &q.tx_box)?.and_then(xsd_bool) == Some(true),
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

    /// The placeholders of the layout `slide` uses and of its master, for geometry: a part of
    /// the two that cannot be read is the parse's error.
    pub(super) fn inheritance(&mut self, slide: S::Part) -> Res<Option<Inheritance>> {
        let Ok(layout) = self.src.related_by_type(Some(slide), rt::SLIDE_LAYOUT) else {
            return Ok(None);
        };
        let master = match self.src.related_by_type(Some(layout), rt::SLIDE_MASTER) {
            Ok(master) => Some(self.ph_table(master)?),
            Err(_) => None,
        };
        let layout = self.ph_table(layout)?;
        Ok(Some(Inheritance { layout, master }))
    }

    /// The same for bullets, where such a part is only unavailable.
    pub(super) fn style_inheritance(&mut self, slide: S::Part) -> Res<Option<Inheritance>> {
        let Ok(part) = self.src.related_by_type(Some(slide), rt::SLIDE_LAYOUT) else {
            return Ok(None);
        };
        let Some(layout) = self.style_table(part)? else {
            return Ok(None);
        };
        let master = match self.src.related_by_type(Some(part), rt::SLIDE_MASTER) {
            Ok(master) => self.style_table(master)?,
            Err(_) => None,
        };
        Ok(Some(Inheritance { layout, master }))
    }

    /// `ph_table`, with a part that cannot be read noted once a slide. The failure is kept,
    /// so that no later slide inflates and parses the part again.
    fn style_table(&mut self, part: S::Part) -> Res<Option<Arc<PhTable>>> {
        let why = match self.shared_table(part, true) {
            Ok(Ok(table)) => return Ok(Some(table)),
            Ok(Err(why)) => why,
            Err(e) => unreadable(&e).ok_or(e)?,
        };
        let noted = Some((self.slide_index, part));
        if self.unreadable != noted {
            self.unreadable = noted;
            let name = self.src.part_name(part);
            self.note(
                "style-unreadable",
                format!("no bullet is inherited from {name}, which cannot be read: {why}"),
            );
        }
        Ok(None)
    }

    fn ph_table(&mut self, part: S::Part) -> Res<Arc<PhTable>> {
        self.shared_table(part, false)?
            .map_err(|why| Error::Value(why).into())
    }

    /// Built once a parse: lookup and build share the part's lock, so the first worker reads
    /// while the others wait. `settle` takes the kept reason a part cannot be read; without it
    /// the part is read again for its error. Only a failure of the part itself is kept.
    fn shared_table(&mut self, part: S::Part, settle: bool) -> Res<Result<Arc<PhTable>, String>> {
        if let Some(table) = self.placeholders.get(&part) {
            return Ok(Ok(Arc::clone(table)));
        }
        let slot = self.common.slot(part);
        let mut slot = slot.lock().unwrap_or_else(PoisonError::into_inner);
        let table = match &*slot {
            Slot::Built(table) => Arc::clone(table),
            Slot::Unreadable(why) if settle => return Ok(Err(why.clone())),
            Slot::Unread | Slot::Unreadable(_) => match self.read_table(part) {
                Ok(table) => {
                    let table = Arc::new(table);
                    *slot = Slot::Built(Arc::clone(&table));
                    table
                }
                Err(e) => {
                    if let Some(why) = unreadable(&e) {
                        *slot = Slot::Unreadable(why);
                    }
                    return Err(e);
                }
            },
        };
        self.placeholders.insert(part, Arc::clone(&table));
        Ok(Ok(table))
    }

    fn read_table(&mut self, part: S::Part) -> Res<PhTable> {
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
                let bullets = match doc.first_child_named(child, &q.tx_body)? {
                    Some(body) => {
                        let style = doc.first_child_named(body, &q.lst_style)?;
                        self.levels(doc, style, false)?
                    }
                    None => Levels::default(),
                };
                entries.push(PhEntry {
                    ty: ty.unwrap_or(PpPlaceholderType::Object),
                    idx,
                    sp: name == q.sp,
                    geom,
                    bullets,
                });
            }
        }
        let mut text_styles = <[Levels; 3]>::default();
        if let Some(styles) = doc.first_child_named(doc.root(), &q.tx_styles)? {
            for (slot, name) in text_styles.iter_mut().zip(&q.text_styles) {
                let style = doc.first_child_named(styles, name)?;
                *slot = self.levels(doc, style, false)?;
            }
        }
        let (mut by_idx, mut by_type) = (HashMap::new(), HashMap::new());
        for (n, entry) in entries.iter().enumerate() {
            by_idx.entry(entry.idx).or_insert(n);
            by_type.entry(entry.ty).or_insert(n);
        }
        Ok(PhTable {
            entries,
            by_idx,
            by_type,
            text_styles,
        })
    }
}

/// Why a part cannot be read, when the fault is the part's own: running out of memory or
/// budget and a strict refusal belong to the parse.
fn unreadable(e: &FastError) -> Option<String> {
    match e {
        FastError::Core(e) if !matches!(e, Error::Memory) => Some(e.to_string()),
        _ => None,
    }
}
