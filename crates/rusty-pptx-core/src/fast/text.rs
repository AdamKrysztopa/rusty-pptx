//! Text frames: paragraphs, runs and the run properties python-pptx reads without creating any.

use std::rc::Rc;

use super::bullet::{Above, Inherits, Levels, style_level};
use super::ctx::{Ctx, Res, xsd_bool};
use super::model::{ParagraphModel, RunModel, Span, TextFrameModel, Underline};
use super::names::Q;
use super::source::{Lookup, Source};
use crate::xml::{Document, NodeId, NodeKind};

/// What a run sets for itself, whether or not the value could be read.
#[derive(Default)]
struct Explicit {
    size: bool,
    font_name: bool,
}

/// The paragraph defaults a run inherits.
#[derive(Default)]
struct Defaults {
    size: Option<i64>,
    font_name: Option<String>,
}

/// The `typeface` of the first `a:latin` child of run properties `r_pr`, borrowed from `doc`:
/// `None` without the element, `Some(None)` when it names no typeface.
pub(super) fn latin_typeface<'d>(
    doc: &'d Document,
    r_pr: NodeId,
    q: &Q,
) -> Res<Option<Option<&'d str>>> {
    match doc.first_child_named(r_pr, &q.latin)? {
        Some(latin) => Ok(Some(doc.attr(latin, &q.typeface)?)),
        None => Ok(None),
    }
}

impl<S: Source> Ctx<'_, S> {
    /// The paragraphs of a `p:txBody` or `a:txBody`; each paragraph steps `path` by its index.
    pub(super) fn text_frame(
        &mut self,
        doc: &Document,
        body: NodeId,
        owner: S::Part,
        inherits: Inherits,
    ) -> Res<TextFrameModel> {
        let q = Rc::clone(&self.q);
        let list_style = doc.first_child_named(body, &q.lst_style)?;
        let own = self.levels(doc, list_style, true)?;
        let mut above = Above::Unread(inherits);
        let mut paragraphs = Vec::new();
        for p in doc.children(body)? {
            if !self.is(doc, p, &q.a_p)? {
                continue;
            }
            self.path.push(paragraphs.len() as u32);
            let paragraph = self.paragraph(doc, p, owner, &own, &mut above);
            self.path.pop();
            paragraphs.push(paragraph?);
        }
        Ok(TextFrameModel { paragraphs })
    }

    fn paragraph(
        &mut self,
        doc: &Document,
        p: NodeId,
        owner: S::Part,
        own: &Levels,
        above: &mut Above,
    ) -> Res<ParagraphModel> {
        let q = Rc::clone(&self.q);
        let mut model = ParagraphModel::default();
        let mut declared = None;
        let mut level = 0;
        if let Some(p_pr) = doc.first_child_named(p, &q.p_pr)? {
            model.level = self.int_attr(doc, p_pr, &q.lvl)?.unwrap_or(0);
            if !(0..=8).contains(&model.level) {
                self.note(
                    "bad-level",
                    format!("paragraph level {} is outside 0 to 8", model.level),
                );
            }
            level = doc.attr(p_pr, &q.lvl)?.map_or(0, style_level);
            declared = self.declared(doc, p_pr, true)?;
        }
        model.bullet = match declared.or_else(|| own.at(level)) {
            Some(choice) => choice,
            None => self.inherited_choice(above, owner, level)?.flatten(),
        };
        let mut defaults: Option<Defaults> = None;
        for child in doc.children(p)? {
            if doc.kind(child)? != NodeKind::Element {
                continue;
            }
            let name = doc.name(child)?;
            if name == q.a_r {
                self.path.push(model.runs.len() as u32);
                let run = self.run(doc, child, owner);
                self.path.pop();
                let (mut run, explicit) = run?;
                if self.effective && !(explicit.size && explicit.font_name) {
                    if defaults.is_none() {
                        defaults = Some(self.paragraph_defaults(doc, p)?);
                    }
                    if let Some(found) = &defaults {
                        if !explicit.size {
                            run.size = found.size;
                        }
                        if !explicit.font_name {
                            run.font_name.clone_from(&found.font_name);
                        }
                    }
                }
                model.text.push_str(&run.text);
                model.spans.push(Span::Run(model.runs.len()));
                model.runs.push(run);
            } else if name == q.a_br {
                model.text.push('\u{b}');
                model.spans.push(Span::Break);
            } else if name == q.a_fld {
                let text = child_text(doc, child, &q.a_t)?;
                model.text.push_str(&text);
                model.spans.push(Span::Field(text));
            }
        }
        Ok(model)
    }

    /// `a:pPr/a:defRPr` of a paragraph: the size and Latin typeface its runs take where they set
    /// none, which python-pptx reads as `paragraph.font` once the elements exist.
    fn paragraph_defaults(&mut self, doc: &Document, p: NodeId) -> Res<Defaults> {
        let q = Rc::clone(&self.q);
        let Some(p_pr) = doc.first_child_named(p, &q.p_pr)? else {
            return Ok(Defaults::default());
        };
        let Some(def) = doc.first_child_named(p_pr, &q.def_rpr)? else {
            return Ok(Defaults::default());
        };
        let size = self
            .int_attr(doc, def, &q.sz)?
            .map(|sz| sz.saturating_mul(127));
        let font_name = latin_typeface(doc, def, &q)?.flatten().map(str::to_owned);
        Ok(Defaults { size, font_name })
    }

    fn run(&mut self, doc: &Document, r: NodeId, owner: S::Part) -> Res<(RunModel, Explicit)> {
        let q = Rc::clone(&self.q);
        let mut run = RunModel {
            text: child_text(doc, r, &q.a_t)?,
            ..RunModel::default()
        };
        let mut explicit = Explicit::default();
        let Some(r_pr) = doc.first_child_named(r, &q.r_pr)? else {
            return Ok((run, explicit));
        };
        run.bold = self.bool_attr(doc, r_pr, &q.b)?;
        run.italic = self.bool_attr(doc, r_pr, &q.i)?;
        run.underline = match doc.attr(r_pr, &q.u)? {
            None => Underline::Absent,
            Some("none") => Underline::None,
            Some("sng") => Underline::Single,
            Some(other) => Underline::Other(other.to_owned()),
        };
        explicit.size = doc.attr(r_pr, &q.sz)?.is_some();
        run.size = self
            .int_attr(doc, r_pr, &q.sz)?
            .map(|sz| sz.saturating_mul(127));
        if let Some(typeface) = latin_typeface(doc, r_pr, &q)? {
            explicit.font_name = true;
            run.font_name = typeface.map(str::to_owned);
        }
        if let Some(link) = doc.first_child_named(r_pr, &q.hlink_click)?
            && let Some(r_id) = doc.attr(link, &q.r_id)?
            && !r_id.is_empty()
        {
            match self.src.lookup(owner, r_id) {
                Lookup::Part(part) => run.hyperlink = Some(self.src.part_name(part)),
                Lookup::External(url) => run.hyperlink = Some(url),
                Lookup::Missing => {
                    self.diag(
                        "dangling-rel",
                        format!("hyperlink relationship {r_id:?} is not in the part"),
                    )?;
                }
            }
        }
        Ok((run, explicit))
    }

    /// An `xsd:boolean` attribute ([`xsd_bool`]); anything else is `None` with a
    /// `bad-enum` diagnostic.
    pub(super) fn bool_attr(
        &mut self,
        doc: &Document,
        n: NodeId,
        name: &crate::xml::QName,
    ) -> Res<Option<bool>> {
        let Some(text) = doc.attr(n, name)? else {
            return Ok(None);
        };
        let value = xsd_bool(text);
        if value.is_none() {
            self.diag("bad-enum", format!("not a boolean: {text:?}"))?;
        }
        Ok(value)
    }
}

/// The text of `parent`'s first `tag` child, `""` without one or without text.
pub(super) fn child_text(doc: &Document, parent: NodeId, tag: &crate::xml::QName) -> Res<String> {
    Ok(match doc.first_child_named(parent, tag)? {
        Some(t) => doc.text(t)?.unwrap_or("").to_owned(),
        None => String::new(),
    })
}
