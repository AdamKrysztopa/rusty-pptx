//! The marker PowerPoint shows before a paragraph. `a:buNone`, `a:buChar`, `a:buAutoNum` and
//! `a:buBlip` are one choice: the first style source that declares any of them at the
//! paragraph's level decides.

use std::rc::Rc;
use std::sync::{Arc, PoisonError};

use super::ctx::{Ctx, Res, to_i64};
use super::extract::presentation_part;
use super::model::BulletModel;
use super::shape::{Chain, Inheritance};
use super::source::Source;
use crate::enums::PpPlaceholderType;
use crate::py::{PyInt, parse_int};
use crate::xml::{Document, NodeId, NodeKind};

/// What one style source says for one level: nothing, `buNone` (`Some(None)`) or a marker.
pub(super) type Declared = Option<Option<Arc<BulletModel>>>;

/// The nine levels of a list style, absent when none of them declares anything.
#[derive(Default)]
pub(super) struct Levels(Option<Box<[Declared; 9]>>);

impl Levels {
    pub fn at(&self, level: usize) -> Declared {
        self.0.as_ref().and_then(|levels| levels[level].clone())
    }
}

/// The style level of an `a:pPr/@lvl`, clamped before the number is narrowed: one too large
/// for `Paragraph.level` is still the ninth.
pub(super) fn style_level(lvl: &str) -> usize {
    let below = match parse_int(lvl) {
        Some(PyInt::Small(v)) => return v.clamp(0, 8) as usize,
        Some(PyInt::Big(digits)) => digits.starts_with('-'),
        Some(PyInt::Huge { neg, .. }) => neg,
        None => true,
    };
    if below { 0 } else { 8 }
}

/// Where the paragraphs of a text body look after the body's own list style.
#[derive(Clone, Copy)]
pub(super) enum Inherits {
    Nothing,
    /// A slide placeholder of this type and index.
    Placeholder(PpPlaceholderType, i64),
    /// A slide shape that is no placeholder.
    Presentation,
}

/// [`Inherits`] once a paragraph has had to look there.
pub(super) enum Above {
    Unread(Inherits),
    Nothing,
    Default(Arc<Levels>),
    Placeholder(Inheritance, Chain),
}

impl<S: Source> Ctx<'_, S> {
    /// What a paragraph of `owner` with no choice of its own or its list style takes at
    /// `level`. Nothing above the body is read before the first paragraph that asks.
    pub(super) fn inherited_choice(
        &mut self,
        above: &mut Above,
        owner: S::Part,
        level: usize,
    ) -> Res<Declared> {
        if let Above::Unread(inherits) = *above {
            *above = match inherits {
                Inherits::Nothing => Above::Nothing,
                Inherits::Presentation => Above::Default(self.default_text_style()?),
                Inherits::Placeholder(ty, idx) => match self.style_inheritance(owner)? {
                    Some(found) => {
                        let chain = found.chain(ty, idx);
                        Above::Placeholder(found, chain)
                    }
                    None => Above::Nothing,
                },
            };
        }
        Ok(match above {
            Above::Default(levels) => levels.at(level),
            Above::Placeholder(found, chain) => found.at(chain, level),
            Above::Unread(_) | Above::Nothing => None,
        })
    }

    /// The choice a `pPr`-shaped element declares. `report` is false for a layout, master or
    /// presentation read on behalf of a slide.
    pub(super) fn declared(
        &mut self,
        doc: &Document,
        holder: NodeId,
        report: bool,
    ) -> Res<Declared> {
        let q = Rc::clone(&self.q);
        let mut found = None;
        for child in doc.children(holder)? {
            if doc.kind(child)? != NodeKind::Element {
                continue;
            }
            let name = doc.name(child)?;
            let kind = if name == q.bu_none {
                None
            } else if name == q.bu_char {
                Some("char")
            } else if name == q.bu_auto_num {
                Some("autonum")
            } else if name == q.bu_blip {
                Some("blip")
            } else {
                continue;
            };
            if found.is_some() {
                if report {
                    self.note(
                        "bullet-conflict",
                        "more than one of buNone, buChar, buAutoNum and buBlip",
                    );
                }
                break;
            }
            found = Some(match kind {
                Some(kind) => Some(Arc::new(self.marker(doc, child, kind, report)?)),
                None => None,
            });
        }
        Ok(found)
    }

    fn marker(
        &mut self,
        doc: &Document,
        n: NodeId,
        kind: &'static str,
        report: bool,
    ) -> Res<BulletModel> {
        let q = Rc::clone(&self.q);
        let mut model = BulletModel {
            kind,
            char: None,
            scheme: None,
            start_at: None,
        };
        if kind == "char" {
            model.char = doc.attr(n, &q.char)?.map(str::to_owned);
        } else if kind == "autonum" {
            model.scheme = doc.attr(n, &q.ty)?.map(str::to_owned);
            if let Some(text) = doc.attr(n, &q.start_at)? {
                model.start_at = parse_int(text).as_ref().and_then(to_i64);
                if report && model.start_at.is_none() {
                    self.note("bad-int", format!("startAt is not an integer: {text:?}"));
                }
            }
        }
        Ok(model)
    }

    /// The presentation's `p:defaultTextStyle`, read once.
    ///
    /// Contested and unverified: PowerPoint may take the master's `p:otherStyle` for these
    /// shapes instead.
    pub(super) fn default_text_style(&mut self) -> Res<Arc<Levels>> {
        let common = Arc::clone(&self.common);
        if let Some(levels) = common.default_text_style.get() {
            return Ok(Arc::clone(levels));
        }
        let _turn = common
            .reading_default_text_style
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if let Some(levels) = common.default_text_style.get() {
            return Ok(Arc::clone(levels));
        }
        let q = Rc::clone(&self.q);
        let src = self.src;
        let doc = src.part_tree(presentation_part(src)?)?;
        let style = doc.first_child_named(doc.root(), &q.default_text_style)?;
        let levels = self.levels(doc, style, false)?;
        #[cfg(test)]
        common
            .default_text_styles_built
            .fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        Ok(Arc::clone(
            common.default_text_style.get_or_init(|| Arc::new(levels)),
        ))
    }

    /// The `lvl1pPr` to `lvl9pPr` of a list style; `a:defPPr` is not a level.
    pub(super) fn levels(
        &mut self,
        doc: &Document,
        style: Option<NodeId>,
        report: bool,
    ) -> Res<Levels> {
        let mut out = Levels::default();
        let Some(style) = style else {
            return Ok(out);
        };
        let q = Rc::clone(&self.q);
        let mut seen = [false; 9];
        for child in doc.children(style)? {
            if doc.kind(child)? != NodeKind::Element {
                continue;
            }
            let name = doc.name(child)?;
            let Some(level) = q.lvl_p_pr.iter().position(|tag| *tag == name) else {
                continue;
            };
            if std::mem::replace(&mut seen[level], true) {
                continue;
            }
            if let found @ Some(_) = self.declared(doc, child, report)? {
                out.0.get_or_insert_default()[level] = found;
            }
        }
        Ok(out)
    }
}
