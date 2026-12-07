//! Parts and their bodies: opaque bytes passed through as read, or XML whose tree is built on
//! first access and re-serialized only once it has changed.

use std::sync::OnceLock;

use super::constants::REGISTERED_PARTS;
use super::package::released;
use super::packuri::PackUri;
use super::rels::Rels;
use crate::error::{Error, Result};
use crate::xml::Document;

/// A part of one package: the slot it is in and the slot's serial when the part was added, so
/// an id of a released part names no later one.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct PartId {
    pub(crate) index: u32,
    pub(crate) serial: u64,
}

impl PartId {
    /// The slot, which a later part may take once this one is released.
    pub fn index(self) -> usize {
        self.index as usize
    }

    /// An id of no package, for the tests that only compare ids.
    #[cfg(test)]
    pub(crate) fn numbered(index: u32) -> PartId {
        PartId { index, serial: 0 }
    }
}

/// The part class `PartFactory` picks for a content type.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum PartKind {
    Part,
    Presentation,
    CoreProperties,
    NotesMaster,
    NotesSlide,
    Slide,
    SlideLayout,
    SlideMaster,
    Chart,
    Image,
    Media,
    /// A class registered from Python (`id` is the binding's); `xml` for an `XmlPart`
    /// subclass, which is parsed at open like the built-in ones.
    Custom {
        id: u32,
        xml: bool,
    },
}

impl PartKind {
    /// `XmlPart` subclasses: parsed at open, `.blob` serialized from the tree.
    pub fn is_xml(self) -> bool {
        matches!(
            self,
            PartKind::Presentation
                | PartKind::CoreProperties
                | PartKind::NotesMaster
                | PartKind::NotesSlide
                | PartKind::Slide
                | PartKind::SlideLayout
                | PartKind::SlideMaster
                | PartKind::Chart
                | PartKind::Custom { xml: true, .. }
        )
    }

    pub fn class_name(self) -> &'static str {
        match self {
            PartKind::Part | PartKind::Custom { xml: false, .. } => "Part",
            PartKind::Custom { xml: true, .. } => "XmlPart",
            PartKind::Presentation => "PresentationPart",
            PartKind::CoreProperties => "CorePropertiesPart",
            PartKind::NotesMaster => "NotesMasterPart",
            PartKind::NotesSlide => "NotesSlidePart",
            PartKind::Slide => "SlidePart",
            PartKind::SlideLayout => "SlideLayoutPart",
            PartKind::SlideMaster => "SlideMasterPart",
            PartKind::Chart => "ChartPart",
            PartKind::Image => "ImagePart",
            PartKind::Media => "MediaPart",
        }
    }
}

/// `PartFactory._part_cls_for`, overridable by the binding (`PartFactory.part_type_for`).
/// Called only on the thread that opens the package.
pub trait PartRegistry {
    fn class_for(&self, content_type: &str) -> PartKind;

    /// `class_for` for a registry that can fail (a Python registry raising); the open
    /// reports the error where the part would be constructed.
    fn try_class_for(&self, content_type: &str) -> Result<PartKind> {
        Ok(self.class_for(content_type))
    }
}

/// The registrations `pptx/__init__.py` makes.
pub struct DefaultRegistry;

impl PartRegistry for DefaultRegistry {
    fn class_for(&self, content_type: &str) -> PartKind {
        REGISTERED_PARTS
            .iter()
            .find(|(ct, _)| *ct == content_type)
            .map_or(PartKind::Part, |(_, k)| *k)
    }
}

/// An immutable member buffer, optionally owned by the binding that supplied it.
#[derive(Clone)]
pub enum Blob {
    Native(std::sync::Arc<Vec<u8>>),
    Shared(std::sync::Arc<dyn BlobBytes>),
}

pub trait BlobBytes: AsRef<[u8]> + std::any::Any + Send + Sync {}

impl<T: AsRef<[u8]> + std::any::Any + Send + Sync> BlobBytes for T {}

impl Blob {
    pub fn shared(bytes: impl BlobBytes) -> Self {
        Self::Shared(std::sync::Arc::new(bytes))
    }

    pub fn retained_bytes(&self) -> usize {
        match self {
            Self::Native(bytes) => bytes.capacity(),
            Self::Shared(bytes) => bytes.as_ref().as_ref().len(),
        }
    }

    pub fn backing<T: std::any::Any>(&self) -> Option<&T> {
        match self {
            Self::Shared(bytes) => (bytes.as_ref() as &dyn std::any::Any).downcast_ref(),
            Self::Native(_) => None,
        }
    }
}

impl From<Vec<u8>> for Blob {
    fn from(bytes: Vec<u8>) -> Self {
        Self::Native(std::sync::Arc::new(bytes))
    }
}

impl std::ops::Deref for Blob {
    type Target = [u8];

    fn deref(&self) -> &[u8] {
        match self {
            Self::Native(bytes) => bytes,
            Self::Shared(bytes) => bytes.as_ref().as_ref(),
        }
    }
}

#[allow(clippy::large_enum_variant)]
pub enum PartBody {
    /// Byte-exact pass-through; `.blob` is writable.
    Opaque { bytes: Blob },
    /// Saved by serializing `tree`; `saved_rev` is the revision as read (`None`: created in
    /// memory, always dirty).
    Xml {
        tree: Document,
        saved_rev: Option<u64>,
    },
    /// The part is kept for its name or its relationships only: nothing can read its body.
    Released,
}

impl PartBody {
    pub fn opaque(bytes: Vec<u8>) -> PartBody {
        PartBody::Opaque {
            bytes: bytes.into(),
        }
    }

    /// A tree parsed at open.
    pub fn from_tree(doc: Document) -> PartBody {
        let saved_rev = Some(doc.revision());
        PartBody::Xml {
            tree: doc,
            saved_rev,
        }
    }

    pub fn from_document(doc: Document) -> PartBody {
        PartBody::Xml {
            tree: doc,
            saved_rev: None,
        }
    }

    pub fn is_xml(&self) -> bool {
        matches!(self, PartBody::Xml { .. })
    }

    pub fn tree(&self) -> Result<&Document> {
        match self {
            PartBody::Opaque { .. } => Err(Error::Attribute(
                "'Part' object has no attribute '_element'".into(),
            )),
            PartBody::Xml { tree, .. } => Ok(tree),
            PartBody::Released => Err(released()),
        }
    }

    pub fn tree_mut(&mut self) -> Result<&mut Document> {
        match self {
            PartBody::Opaque { .. } => Err(Error::Attribute(
                "'Part' object has no attribute '_element'".into(),
            )),
            PartBody::Xml { tree, .. } => Ok(tree),
            PartBody::Released => Err(released()),
        }
    }

    /// Whether the tree changed since it was read (a part created in memory always is).
    pub fn is_dirty(&self) -> bool {
        match self {
            PartBody::Opaque { .. } | PartBody::Released => false,
            PartBody::Xml { tree, saved_rev } => saved_rev.is_none_or(|rev| tree.revision() != rev),
        }
    }
}

pub struct Part {
    pub(crate) partname: PackUri,
    /// `None` where python-pptx was given `None`: only writing `[Content_Types].xml` needs a string.
    pub(crate) content_type: Option<String>,
    pub(crate) kind: PartKind,
    pub(crate) body: PartBody,
    /// Created on first use with the partname's baseURI at that moment (upstream lazyproperty).
    pub(crate) rels: OnceLock<Rels>,
    /// The collection was released with its last owner and is not made again.
    pub(crate) rels_released: bool,
}

impl Part {
    pub fn new(partname: PackUri, content_type: String, kind: PartKind, body: PartBody) -> Part {
        Part::with_content_type(partname, Some(content_type), kind, body)
    }

    pub fn with_content_type(
        partname: PackUri,
        content_type: Option<String>,
        kind: PartKind,
        body: PartBody,
    ) -> Part {
        Part {
            partname,
            content_type,
            kind,
            body,
            rels: OnceLock::new(),
            rels_released: false,
        }
    }

    pub fn partname(&self) -> &PackUri {
        &self.partname
    }

    pub fn content_type(&self) -> Option<&str> {
        self.content_type.as_deref()
    }

    pub fn kind(&self) -> PartKind {
        self.kind
    }

    pub fn body(&self) -> &PartBody {
        &self.body
    }

    pub(crate) fn release_rels(&mut self) {
        self.rels = OnceLock::new();
        self.rels_released = true;
    }

    /// # Panics
    ///
    /// For a collection that was released: no caller can still name it.
    pub fn rels(&self) -> &Rels {
        assert!(!self.rels_released, "the relationships were released");
        self.rels.get_or_init(|| Rels::new(self.partname.baseURI()))
    }

    pub(crate) fn try_rels(&self) -> Result<&Rels> {
        if self.rels_released {
            return Err(released());
        }
        Ok(self.rels())
    }

    pub fn rels_mut(&mut self) -> &mut Rels {
        self.rels();
        self.rels.get_mut().expect("initialized above")
    }

    pub fn has_rels(&self) -> bool {
        self.rels.get().is_some_and(|r| !r.is_empty())
    }
}
