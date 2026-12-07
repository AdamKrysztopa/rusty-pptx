//! The core properties part.

use super::ctx::{Ctx, Res};
use super::model::CorePropsModel;
use super::source::Source;
use crate::coreprops::{Stamp, Text, revision_of, stamp_of, text_of};
use crate::opc::constants::rt;
use crate::xml::Document;

impl<S: Source> Ctx<'_, S> {
    /// The package's core properties, `None` when it has no such relationship. Reading never
    /// creates the part, which python-pptx's `core_properties` does.
    pub(super) fn core_properties(&mut self) -> Res<Option<CorePropsModel>> {
        let src = self.src;
        let part = match src.related_by_type(None, rt::CORE_PROPERTIES) {
            Ok(part) => part,
            Err(e) => {
                if src
                    .rel_infos(None)
                    .iter()
                    .any(|r| r.reltype == rt::CORE_PROPERTIES)
                {
                    self.diag("missing-part", format!("core properties unreadable: {e}"))?;
                }
                return Ok(None);
            }
        };
        let doc = src.part_tree(part)?;
        Ok(Some(core_properties_of(doc)?))
    }
}

/// The values of a parsed core properties part.
pub(super) fn core_properties_of(doc: &Document) -> Res<CorePropsModel> {
    let root = doc.root();
    let text = |which| text_of(doc, root, which);
    let revision = revision_of(doc, root)?;
    Ok(CorePropsModel {
        title: text(Text::Title)?,
        subject: text(Text::Subject)?,
        author: text(Text::Author)?,
        keywords: text(Text::Keywords)?,
        comments: text(Text::Comments)?,
        category: text(Text::Category)?,
        last_modified_by: text(Text::LastModifiedBy)?,
        content_status: text(Text::ContentStatus)?,
        identifier: text(Text::Identifier)?,
        language: text(Text::Language)?,
        version: text(Text::Version)?,
        revision,
        created: stamp_of(doc, root, Stamp::Created)?,
        modified: stamp_of(doc, root, Stamp::Modified)?,
        last_printed: stamp_of(doc, root, Stamp::LastPrinted)?,
    })
}
