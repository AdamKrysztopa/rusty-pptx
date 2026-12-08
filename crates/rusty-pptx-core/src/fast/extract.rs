//! The deck level of a parse: presentation, slide list, parts and relationships.

use std::collections::HashMap;
use std::rc::Rc;

use super::bullet::Inherits;
use super::ctx::{Ctx, FastError, Res, xsd_bool};
use super::model::{
    DeckModel, Diagnostic, NotesModel, ParagraphModel, PartModel, RelModel, SlideModel,
    TextFrameModel,
};
use super::source::{Lookup, RelInfo, RelTarget, Source};
use crate::opc::constants::rt;
use crate::presentation::is_pptx_main;
use crate::xml::{Document, NodeId, NodeKind};

/// What a parse does beyond the plain tree.
#[derive(Clone, Copy, Debug, Default)]
pub struct ExtractOptions {
    pub strict: bool,
    /// A run's size and Latin typeface fall back to its paragraph's `a:pPr/a:defRPr`.
    pub effective: bool,
}

/// What a slide list entry that names no slide part is: a diagnostic, or the end of the export.
#[derive(Clone, Copy)]
pub(super) enum Dangling {
    Note,
    Fail,
}

/// The main part of a presentation package.
pub(super) fn presentation_part<S: Source>(src: &S) -> Result<S::Part, FastError> {
    let main = src.related_by_type(None, rt::OFFICE_DOCUMENT)?;
    let content_type = src.part_content_type(main);
    if !content_type.as_deref().is_some_and(is_pptx_main) {
        return Err(crate::error::Error::Value(format!(
            "package is not a PowerPoint file, content type is '{}'",
            content_type.as_deref().unwrap_or("None")
        ))
        .into());
    }
    Ok(main)
}

/// Reads the whole deck of `src`. A limit of [`super::budget`] is an error; in `strict` mode so
/// is the first diagnostic.
pub fn extract<S: Source>(src: &S, strict: bool) -> Result<DeckModel, FastError> {
    extract_with_options(
        src,
        ExtractOptions {
            strict,
            effective: false,
        },
    )
}

/// [`extract`] with the options of a parse.
pub fn extract_with_options<S: Source>(
    src: &S,
    options: ExtractOptions,
) -> Result<DeckModel, FastError> {
    let mut cx = Ctx::new(src, options.strict);
    cx.effective = options.effective;
    let (mut deck, list) = deck_header(&mut cx)?;
    for item in list {
        match item {
            ListItem::Diag(d) => cx.replay(d)?,
            ListItem::Slide(r) => {
                let slide = cx.slide(&r)?;
                deck.slides.push(slide);
            }
        }
    }
    deck.diagnostics = cx.diags;
    Ok(deck)
}

/// A slide of the presentation's slide list.
pub(super) struct SlideRef<P> {
    pub index: i64,
    pub slide_id: i64,
    pub part: P,
    /// The slide's position in `DeckModel::parts`.
    pub part_index: Option<usize>,
}

/// An entry of the slide list in document order: a diagnostic the list itself raised (a slide id
/// that is not an integer, a slide without a part) stands where the serial walk raises it.
pub(super) enum ListItem<P> {
    Slide(SlideRef<P>),
    Diag(Diagnostic),
}

/// Everything of a deck but its slides: parts, relationships, core properties, slide size and
/// the slide list. Diagnostics raised before the list are in `cx.diags`.
pub(super) fn deck_header<S: Source>(
    cx: &mut Ctx<'_, S>,
) -> Res<(DeckModel, Vec<ListItem<S::Part>>)> {
    let src = cx.src;
    let mut deck = DeckModel::default();

    let ids = src.part_ids();
    let mut part_index = HashMap::with_capacity(ids.len());
    for (i, &part) in ids.iter().enumerate() {
        part_index.insert(part, i);
        deck.parts.push(PartModel {
            partname: src.part_name(part),
            content_type: src.part_content_type(part),
            relationships: rel_models(src, src.rel_infos(Some(part))),
        });
    }
    deck.relationships = rel_models(src, src.rel_infos(None));

    let main = presentation_part(src)?;
    deck.core_properties = cx.core_properties()?;
    cx.partname = Some(src.part_name(main));
    let list = cx
        .presentation(main, &part_index, &mut deck)
        .and_then(|list| {
            deck.sections = cx.sections(main)?;
            Ok(list)
        });
    cx.partname = None;
    Ok((deck, list?))
}

/// A deck's slide width, slide height and slide list.
pub(super) type SlideHeader<P> = (Option<i64>, Option<i64>, Vec<ListItem<P>>);

/// The slide size and the slide list of a deck, for a reader that needs nothing else of the
/// deck level.
pub(super) fn slide_header<S: Source>(cx: &mut Ctx<'_, S>) -> Res<SlideHeader<S::Part>> {
    let main = presentation_part(cx.src)?;
    let mut scratch = DeckModel::default();
    cx.partname = Some(cx.src.part_name(main));
    let list = cx.presentation(main, &HashMap::new(), &mut scratch);
    cx.partname = None;
    Ok((scratch.slide_width, scratch.slide_height, list?))
}

fn rel_models<S: Source>(src: &S, infos: Vec<RelInfo<S::Part>>) -> Vec<RelModel> {
    infos
        .into_iter()
        .map(|info| {
            let (target, is_external) = match info.target {
                RelTarget::Part(p) => (src.part_name(p), false),
                RelTarget::External(url) => (url, true),
            };
            RelModel {
                r_id: info.rid,
                reltype: info.reltype,
                target,
                is_external,
            }
        })
        .collect()
}

impl<S: Source> Ctx<'_, S> {
    /// The slide size into `deck`, and the slide list. The list's diagnostics are collected into
    /// the list, never raised: [`Ctx::replay`] raises them in order.
    fn presentation(
        &mut self,
        main: S::Part,
        part_index: &HashMap<S::Part, usize>,
        deck: &mut DeckModel,
    ) -> Res<Vec<ListItem<S::Part>>> {
        let src = self.src;
        let doc = src.part_tree(main)?;
        let root = doc.root();
        let q = Rc::clone(&self.q);
        if let Some(size) = doc.first_child_named(root, &q.sld_sz)? {
            deck.slide_width = self.int_attr(doc, size, &q.cx)?;
            deck.slide_height = self.int_attr(doc, size, &q.cy)?;
        }
        let Some(list) = doc.first_child_named(root, &q.sld_id_lst)? else {
            return Ok(Vec::new());
        };
        let strict = std::mem::replace(&mut self.strict, false);
        let mark = self.diags.len();
        let items = self.slide_list(doc, list, main, Some(part_index), Dangling::Note, mark);
        self.strict = strict;
        if items.is_err() && strict && self.diags.len() > mark {
            return Err(FastError::Strict(self.diags.swap_remove(mark)));
        }
        items
    }

    pub(super) fn slide_list(
        &mut self,
        doc: &Document,
        list: NodeId,
        main: S::Part,
        part_index: Option<&HashMap<S::Part, usize>>,
        dangling: Dangling,
        mark: usize,
    ) -> Res<Vec<ListItem<S::Part>>> {
        let src = self.src;
        let q = Rc::clone(&self.q);
        let mut items = Vec::new();
        let mut slides = 0i64;
        for entry in doc.children(list)? {
            if !self.is(doc, entry, &q.sld_id)? {
                continue;
            }
            let r_id = doc.attr(entry, &q.r_id)?.map(str::to_owned);
            let slide_part = match r_id.as_deref().map(|rid| src.lookup(main, rid)) {
                Some(Lookup::Part(part)) => Some(part),
                _ => None,
            };
            let Some(slide_part) = slide_part else {
                let message = format!("slide list entry {r_id:?} has no slide part");
                if matches!(dangling, Dangling::Fail) {
                    return Err(super::chart_export::unresolved(message));
                }
                self.diag("dangling-rel", message)?;
                items.extend(self.diags.drain(mark..).map(ListItem::Diag));
                continue;
            };
            let slide_id = self.int_attr(doc, entry, &q.id)?.unwrap_or(0);
            items.extend(self.diags.drain(mark..).map(ListItem::Diag));
            items.push(ListItem::Slide(SlideRef {
                index: slides,
                slide_id,
                part: slide_part,
                part_index: part_index.and_then(|index| index.get(&slide_part).copied()),
            }));
            slides += 1;
        }
        Ok(items)
    }

    pub(super) fn slide(&mut self, r: &SlideRef<S::Part>) -> Res<SlideModel> {
        let (index, slide_id, part) = (r.index, r.slide_id, r.part);
        let src = self.src;
        let partname = src.part_name(part);
        let outer = self.partname.replace(partname.clone());
        self.slide_index = Some(index);
        self.path.clear();
        let doc = src.part_tree(part)?;
        let q = Rc::clone(&self.q);
        let hidden = !self.bool_attr(doc, doc.root(), &q.show)?.unwrap_or(true);
        let c_sld = doc.first_child_named(doc.root(), &self.q.c_sld)?;
        let name = match c_sld {
            Some(c) => doc.attr(c, &self.q.name)?.unwrap_or_default().to_owned(),
            None => String::new(),
        };
        let sp_tree = match c_sld {
            Some(c) => doc.first_child_named(c, &self.q.sp_tree)?,
            None => None,
        };
        let shapes = match sp_tree {
            Some(tree) => self.shape_list(doc, tree, part, 0)?,
            None => Vec::new(),
        };
        let (layout_partname, layout_name) = self.layout_of(part)?;
        let notes = self.notes_of(part)?;
        let slide = SlideModel {
            index,
            slide_id,
            partname,
            name,
            layout_partname,
            layout_name,
            shapes,
            notes,
            part_index: r.part_index,
            hidden,
        };
        self.slide_index = None;
        self.partname = outer;
        Ok(slide)
    }

    /// The notes slide of `slide`: its text frame is the first body placeholder's, `None` when
    /// there is no such placeholder. A placeholder without `p:txBody` has the frame python-pptx
    /// would add, one empty paragraph, which is made here and never written.
    fn notes_of(&mut self, slide: S::Part) -> Res<Option<NotesModel>> {
        let src = self.src;
        if !src.has_rel_type(slide, rt::NOTES_SLIDE) {
            return Ok(None);
        }
        let notes = match src.related_by_type(Some(slide), rt::NOTES_SLIDE) {
            Ok(notes) => notes,
            Err(e) => {
                self.diag("notes-unreadable", format!("notes slide unreadable: {e}"))?;
                return Ok(None);
            }
        };
        let outer = self.partname.replace(src.part_name(notes));
        let outer_path = std::mem::take(&mut self.path);
        let model = self.notes_slide(notes);
        self.partname = outer;
        self.path = outer_path;
        model.map(Some)
    }

    fn notes_slide(&mut self, notes: S::Part) -> Res<NotesModel> {
        let q = Rc::clone(&self.q);
        let src = self.src;
        let doc = src.part_tree(notes)?;
        let sp_tree = match doc.first_child_named(doc.root(), &q.c_sld)? {
            Some(c) => doc.first_child_named(c, &q.sp_tree)?,
            None => None,
        };
        let mut model = NotesModel {
            partname: src.part_name(notes),
            text_frame: None,
            frame_in_source: false,
            placeholder_index: 0,
            hidden: false,
        };
        let Some(tree) = sp_tree else {
            return Ok(model);
        };
        let mut index = 0u32;
        for shape in doc.children(tree)? {
            if doc.kind(shape)? != NodeKind::Element || !self.is_shape_tag(doc, shape)? {
                continue;
            }
            let here = index;
            index += 1;
            let Some(ph) = self.ph_element(doc, shape)? else {
                continue;
            };
            if doc.attr(ph, &q.ty)? != Some("body") {
                continue;
            }
            model.placeholder_index = here;
            if let Some(c) = self.c_nv_pr(doc, shape)? {
                model.hidden = doc.attr(c, &q.hidden)?.and_then(xsd_bool) == Some(true);
            }
            if doc.name(shape)? == q.sp {
                self.path = vec![here];
                model.text_frame = Some(match doc.first_child_named(shape, &q.tx_body)? {
                    Some(body) => {
                        model.frame_in_source = true;
                        self.text_frame(doc, body, notes, Inherits::Nothing)?
                    }
                    None => TextFrameModel {
                        paragraphs: vec![ParagraphModel::default()],
                    },
                });
            }
            break;
        }
        Ok(model)
    }

    fn layout_of(&mut self, slide: S::Part) -> Res<(Option<String>, Option<String>)> {
        let src = self.src;
        let layout = match src.related_by_type(Some(slide), rt::SLIDE_LAYOUT) {
            Ok(layout) => layout,
            Err(e) => {
                self.diag("missing-part", format!("slide has no usable layout: {e}"))?;
                return Ok((None, None));
            }
        };
        let name = self.c_sld_name(src.part_tree(layout)?)?;
        Ok((Some(src.part_name(layout)), Some(name)))
    }

    /// `cSld/@name`, `""` when absent.
    pub(super) fn c_sld_name(&self, doc: &Document) -> Res<String> {
        Ok(match doc.first_child_named(doc.root(), &self.q.c_sld)? {
            Some(c) => doc.attr(c, &self.q.name)?.unwrap_or_default().to_owned(),
            None => String::new(),
        })
    }
}
