//! `p:presentation/p:extLst/p:ext/p14:sectionLst`, matched by namespace, whatever the prefix and
//! `ext/@uri` say.

use std::collections::HashSet;
use std::rc::Rc;

use super::ctx::{Ctx, Res, to_i64};
use super::model::SectionModel;
use super::source::Source;
use crate::py::parse_int;
use crate::qn;
use crate::xml::{Document, NodeId, QName};

const P14: &str = "http://schemas.microsoft.com/office/powerpoint/2010/main";

impl<S: Source> Ctx<'_, S> {
    /// The sections in document order. A slide id the slide list does not have, or one listed a
    /// second time, stays in its section and is reported.
    pub(super) fn sections(&mut self, main: S::Part) -> Res<Vec<SectionModel>> {
        let doc = self.src.part_tree(main)?;
        let q = Rc::clone(&self.q);
        let p14 = |local| QName::from_parts(Some(P14), local);
        let Some(list) = self.section_list(doc, &p14("sectionLst"))? else {
            return Ok(Vec::new());
        };
        let known = self.listed_slide_ids(doc)?;
        let (section, members, member) = (p14("section"), p14("sldIdLst"), p14("sldId"));
        let mut seen = HashSet::new();
        let mut out = Vec::new();
        for node in doc.children(list)? {
            if !self.is(doc, node, &section)? {
                continue;
            }
            let mut model = SectionModel {
                section_id: doc.attr(node, &q.id)?.map(str::to_owned),
                name: doc.attr(node, &q.name)?.map(str::to_owned),
                slide_ids: Vec::new(),
            };
            if let Some(ids) = doc.first_child_named(node, &members)? {
                for entry in doc.children(ids)? {
                    if !self.is(doc, entry, &member)? {
                        continue;
                    }
                    let Some(text) = doc.attr(entry, &q.id)? else {
                        self.diag("bad-int", "a section slide entry has no id")?;
                        continue;
                    };
                    let Some(id) = self.int_text(text, "section slide id")? else {
                        continue;
                    };
                    if !known.contains(&id) {
                        self.diag(
                            "section-dangling-slide",
                            format!("slide id {id} is not in the slide list"),
                        )?;
                    }
                    if !seen.insert(id) {
                        self.diag(
                            "section-duplicate-slide",
                            format!("slide id {id} is listed in a section more than once"),
                        )?;
                    }
                    model.slide_ids.push(id);
                }
            }
            out.push(model);
        }
        Ok(out)
    }

    fn section_list(&self, doc: &Document, wanted: &QName) -> Res<Option<NodeId>> {
        let Some(extensions) = doc.first_child_named(doc.root(), &qn!("p:extLst"))? else {
            return Ok(None);
        };
        let ext = qn!("p:ext");
        for node in doc.children(extensions)? {
            if self.is(doc, node, &ext)?
                && let Some(list) = doc.first_child_named(node, wanted)?
            {
                return Ok(Some(list));
            }
        }
        Ok(None)
    }

    /// The ids of `p:sldIdLst`; the slide list reports the ones it cannot read.
    fn listed_slide_ids(&self, doc: &Document) -> Res<HashSet<i64>> {
        let mut out = HashSet::new();
        let Some(list) = doc.first_child_named(doc.root(), &self.q.sld_id_lst)? else {
            return Ok(out);
        };
        for entry in doc.children(list)? {
            if self.is(doc, entry, &self.q.sld_id)?
                && let Some(text) = doc.attr(entry, &self.q.id)?
                && let Some(id) = parse_int(text).as_ref().and_then(to_i64)
            {
                out.insert(id);
            }
        }
        Ok(out)
    }
}
