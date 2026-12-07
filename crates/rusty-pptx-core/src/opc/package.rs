//! `pptx.opc.package.OpcPackage` with `_PackageLoader` and `PackageWriter`, plus the partname
//! allocation of `pptx.package.Package`.

use std::borrow::Cow;
use std::fs::{File, Metadata};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::Arc;

use rustc_hash::{FxHashMap, FxHashSet};

use super::constants::{rt, rtm};
use super::content_types::{self, ContentTypeMap};
use super::oxml::{self, PR_NS, RelItem, missing_member, target_mode};
use super::packuri::{CONTENT_TYPES_URI, PACKAGE_URI, PackUri};
use super::part::{Blob, DefaultRegistry, Part, PartBody, PartId, PartKind, PartRegistry};
use super::pyformat::format_int;
use super::rels::{Rel, RelLazy, RelSeed, Rels, Target};
use super::zipio::{
    self, Deflated, PARALLEL_MEMBERS, SAVE_WINDOW_BYTES, Seek, ZipArchive, ZipMode, ZipWriter,
};
use crate::error::{Error, Result};
use crate::xml::{Document, NodeKind, QName};

mod ownership;

pub use ownership::Hold;
use ownership::Slot;
pub(super) use ownership::released;

/// What `part_view` reads of a part.
pub struct PartView {
    pub partname: PackUri,
    pub content_type: Option<String>,
    pub blob: Vec<u8>,
    pub base_uri: Arc<str>,
    pub rels: Vec<RelView>,
}

pub struct RelView {
    pub rid: String,
    pub reltype: String,
    pub target: Target,
    pub lazy: Arc<RelLazy>,
}

/// The source or holder of a relationship collection.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Owner {
    Package,
    Part(PartId),
}

/// One relationship reached by `iter_rels`: its owner and rId.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RelRef {
    pub owner: Owner,
    pub rid: String,
}

#[derive(Clone, Copy, Debug, Default)]
pub struct SaveOptions {
    /// Override the R15 rule (`None` = parallel from `PARALLEL_MEMBERS` members).
    pub parallel: Option<bool>,
}

/// One member `PackageWriter._write` writes, in its order.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SaveMember {
    ContentTypes,
    PackageRels,
    Blob(PartId),
    Rels(PartId),
}

pub struct SavePlan {
    parts: Vec<PartId>,
    members: Vec<SaveMember>,
    deferred: FxHashSet<PartId>,
    defer_large_blobs: bool,
}

impl SavePlan {
    /// Leave the bodies of `parts` out of a save done ahead: the caller serializes each when its
    /// turn comes (a part whose bytes Python computes).
    pub fn defer(&mut self, parts: impl IntoIterator<Item = PartId>) {
        self.deferred.extend(parts);
    }

    /// The caller serializes `part` after all: its body is built like any other's.
    pub fn undefer(&mut self, part: PartId) {
        self.deferred.remove(&part);
    }

    /// Leave large opaque bodies for the stream writer to compress at their turn. They still
    /// count toward the window's weight, so no additional members are buffered ahead.
    pub fn defer_large_blobs(&mut self) {
        self.defer_large_blobs = true;
    }

    pub fn deferred_large_blob<'a>(&self, part: &'a Part) -> Option<&'a Blob> {
        match part.body() {
            PartBody::Opaque { bytes }
                if self.defer_large_blobs && bytes.len() as u64 >= SAVE_WINDOW_BYTES =>
            {
                Some(bytes)
            }
            _ => None,
        }
    }

    pub fn members(&self) -> &[SaveMember] {
        &self.members
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct OpenOptions {
    /// Override the default member-count and size thresholds for parallel open.
    pub parallel: Option<bool>,
    /// The interpreter's `zipfile` behaviour and the kind of object read.
    pub zip: ZipMode,
}

impl OpenOptions {
    pub(super) fn parallel_open(self, members: usize, sizes: impl Iterator<Item = u64>) -> bool {
        const MIN_PARALLEL_BYTES: u64 = 256 << 10;
        self.parallel.unwrap_or_else(|| {
            members >= PARALLEL_MEMBERS
                && sizes
                    .scan(0u64, |total, size| {
                        *total = total.saturating_add(size);
                        Some(*total)
                    })
                    .any(|total| total >= MIN_PARALLEL_BYTES)
        })
    }
}

/// What the binding does while a package loads, on the calling thread and in upstream order.
pub trait LoadHook {
    /// A `UserWarning` `zipfile` emits while reading (overlapping entries sharing a header).
    fn warn(&mut self, _message: &str) {}

    /// A `UserWarning` `zipfile` emits during archive construction; may abort opening when
    /// warnings are treated as errors.
    fn warn_checked(&mut self, message: &str) -> Result<()> {
        self.warn(message);
        Ok(())
    }

    /// `PartClass.load(partname, content_type, package, blob)` for a `PartKind::Custom`
    /// class, called where `PartFactory` would call it (an XML class's parse comes first).
    fn load(
        &mut self,
        _partname: &PackUri,
        _content_type: &str,
        _kind: PartKind,
        _blob: &[u8],
    ) -> Result<()> {
        Ok(())
    }

    /// The whole of `PartClass.load` for a `PartKind::Custom` class: `tree` is the parse of an
    /// XML class (its parse came first), and the result is the body the part keeps. The
    /// default is `load` followed by the parsed tree or the opaque bytes.
    fn load_part(
        &mut self,
        partname: &PackUri,
        content_type: &str,
        kind: PartKind,
        blob: Blob,
        tree: Option<Document>,
    ) -> Result<PartBody> {
        self.load(partname, content_type, kind, &blob)?;
        Ok(match tree {
            Some(doc) => PartBody::from_tree(doc),
            None => PartBody::Opaque { bytes: blob },
        })
    }
}

/// A hook that only collects warnings.
#[derive(Default)]
pub struct Warnings(pub Vec<String>);

impl LoadHook for Warnings {
    fn warn(&mut self, message: &str) {
        self.0.push(message.to_owned());
    }
}

pub struct Package {
    parts: Vec<Slot>,
    /// Indices of released slots, taken again by the next parts added.
    free: Vec<u32>,
    /// Indices of the managed parts' slots.
    managed: Vec<u32>,
    rels: Rels,
}

/// What a package holds, for the tests that count what survives a deletion.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Census {
    /// Part slots, vacant ones included.
    pub slots: usize,
    /// Slots holding a part.
    pub parts: usize,
    /// XML trees held.
    pub documents: usize,
    /// Parts whose relationship collection exists.
    pub rel_states: usize,
    /// Bytes of the opaque bodies.
    pub blob_bytes: usize,
}

static DEFAULT_TEMPLATE: &[u8] = include_bytes!("../../templates/default.pptx");

impl Package {
    /// `OpcPackage.open(stream)`: a ZIP package in memory.
    pub fn open(data: &[u8]) -> Result<Package> {
        Package::open_with(data, &DefaultRegistry, OpenOptions::default())
    }

    pub fn open_with(
        data: &[u8],
        registry: &dyn PartRegistry,
        opts: OpenOptions,
    ) -> Result<Package> {
        Package::open_hooked(data, registry, opts, &mut Warnings::default())
    }

    pub fn open_hooked(
        data: &[u8],
        registry: &dyn PartRegistry,
        opts: OpenOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<Package> {
        let zip = ZipArchive::with_mode_hook(data, opts.zip, &mut |msg| hook.warn_checked(msg))?;
        Package::open_archive(&zip, registry, opts, hook)
    }

    fn open_archive(
        zip: &ZipArchive<'_>,
        registry: &dyn PartRegistry,
        opts: OpenOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<Package> {
        let mut kinds = KindCache::new(registry);
        let mut reader = if zip.is_file() {
            let blobs = ZipReader::read_file(zip, hook)?;
            ZipReader::from_blobs(blobs, &mut kinds, opts)
        } else {
            ZipReader::load(zip, &mut kinds, opts, hook)?
        };
        Loader::new(&mut reader, kinds, hook)?.load()
    }

    /// `OpcPackage.open(file)` from the members `_ZipPkgReader._blobs` holds, read by the
    /// caller: `(partname, blob)` in `zipfile.namelist()` order, one entry per name.
    pub fn open_blobs(
        blobs: Vec<(String, Vec<u8>)>,
        registry: &dyn PartRegistry,
        opts: OpenOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<Package> {
        let blobs = blobs
            .into_iter()
            .map(|(uri, blob)| (uri, blob.into()))
            .collect();
        Self::open_owned_blobs(blobs, registry, opts, hook)
    }

    pub fn open_owned_blobs(
        blobs: Vec<(String, Blob)>,
        registry: &dyn PartRegistry,
        opts: OpenOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<Package> {
        let mut kinds = KindCache::new(registry);
        let mut reader = ZipReader::from_blobs(blobs, &mut kinds, opts);
        Loader::new(&mut reader, kinds, hook)?.load()
    }

    /// `OpcPackage.open(path)` for a `str` path: a directory is an extracted package, a ZIP
    /// file is read, anything else is `PackageNotFoundError`.
    pub fn open_path(path: &Path) -> Result<Package> {
        Package::open_path_with(
            path,
            &DefaultRegistry,
            OpenOptions::default(),
            &mut Warnings::default(),
        )
    }

    pub fn open_path_with(
        path: &Path,
        registry: &dyn PartRegistry,
        opts: OpenOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<Package> {
        if path.is_dir() {
            return Package::open_dir_with(path, registry, hook);
        }
        let not_found =
            || Error::PackageNotFound(format!("Package not found at '{}'", path.display()));
        let mut probe = open_without_blocking(path).map_err(|_| not_found())?;
        if !probe.metadata().is_ok_and(|m| m.is_file())
            || !zipio::is_zipfile_reader(&mut probe, opts.zip)
        {
            return Err(not_found());
        }
        // zipfile.is_zipfile closes its probe before the reader opens the path again.
        drop(probe);
        let mut file = reopen_archive(path)?;
        let opts = OpenOptions {
            zip: ZipMode {
                seek: Seek::File,
                ..opts.zip
            },
            ..opts
        };
        let stamp = file.metadata()?;
        let len = stamp.len();
        if len <= zipio::SMALL_ARCHIVE_BYTES {
            let mut data = Vec::new();
            data.try_reserve_exact(len as usize + 1)
                .map_err(|_| Error::Memory)?;
            (&mut file).take(len + 1).read_to_end(&mut data)?;
            if data.len() as u64 == len && same_snapshot(&stamp, &file.metadata()?) {
                return Self::open_path_snapshot(&file, &stamp, &data, registry, opts, hook);
            }
        }
        let zip = ZipArchive::with_file_hook(&file, opts.zip, &mut |msg| hook.warn_checked(msg))?;
        Package::open_archive(&zip, registry, opts, hook)
    }

    pub(super) fn open_path_snapshot(
        file: &File,
        stamp: &Metadata,
        data: &[u8],
        registry: &dyn PartRegistry,
        opts: OpenOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<Package> {
        let mut warned = false;
        let mut zip = ZipArchive::with_mode_hook(data, opts.zip, &mut |msg| {
            warned = true;
            hook.warn_checked(msg)
        })?;
        let mut kinds = KindCache::new(registry);
        if !warned && !zip.may_warn_members() {
            let reader = ZipReader::load(&zip, &mut KindCache::new(&DefaultRegistry), opts, hook);
            if same_snapshot(stamp, &file.metadata()?) {
                return Loader::new(&mut reader?, kinds, hook)?.load();
            }
        }
        // The central directory has already been read, just as in ZipFile. Discard only
        // the speculative member results. The live reads now observe any shortened member.
        zip.follow_file(file)?;
        let blobs = ZipReader::read_file(&zip, hook)?;
        let mut reader = ZipReader::from_blobs(blobs, &mut kinds, opts);
        Loader::new(&mut reader, kinds, hook)?.load()
    }

    pub fn open_dir(path: &Path) -> Result<Package> {
        Package::open_dir_with(path, &DefaultRegistry, &mut Warnings::default())
    }

    pub fn open_dir_with(
        path: &Path,
        registry: &dyn PartRegistry,
        hook: &mut dyn LoadHook,
    ) -> Result<Package> {
        let root = std::path::absolute(path).unwrap_or_else(|_| path.to_path_buf());
        let mut reader = DirReader { root };
        Loader::new(&mut reader, KindCache::new(registry), hook)?.load()
    }

    /// A package with no parts and no relationships, the state of `OpcPackage(pkg_file)`
    /// before `open` loads it.
    pub fn detached() -> Package {
        Package {
            parts: Vec::new(),
            free: Vec::new(),
            managed: Vec::new(),
            rels: Rels::new(PACKAGE_URI),
        }
    }

    /// The package `Presentation()` opens when given no file.
    pub fn default_template() -> Result<Package> {
        Package::open(DEFAULT_TEMPLATE)
    }

    // ------------------------------------------------------------------ parts

    /// # Panics
    ///
    /// For an id whose part was released ([`Package::try_part`] answers an error instead).
    pub fn part(&self, id: PartId) -> &Part {
        self.try_part(id).unwrap_or_else(|e| panic!("{e}"))
    }

    /// # Panics
    ///
    /// As [`Package::part`].
    pub fn part_mut(&mut self, id: PartId) -> &mut Part {
        self.try_part_mut(id).unwrap_or_else(|e| panic!("{e}"))
    }

    pub fn try_part(&self, id: PartId) -> Result<&Part> {
        self.parts
            .get(id.index())
            .filter(|slot| slot.serial == id.serial)
            .and_then(|slot| slot.part.as_ref())
            .ok_or_else(released)
    }

    pub fn try_part_mut(&mut self, id: PartId) -> Result<&mut Part> {
        self.parts
            .get_mut(id.index())
            .filter(|slot| slot.serial == id.serial)
            .and_then(|slot| slot.part.as_mut())
            .ok_or_else(released)
    }

    /// Every part loaded or added and not released, in slot order (reachable or not).
    pub fn parts(&self) -> impl Iterator<Item = (PartId, &Part)> {
        self.parts.iter().enumerate().filter_map(|(i, slot)| {
            let id = PartId {
                index: i as u32,
                serial: slot.serial,
            };
            slot.part.as_ref().map(|p| (id, p))
        })
    }

    pub fn add_part(
        &mut self,
        partname: PackUri,
        content_type: &str,
        kind: PartKind,
        body: PartBody,
    ) -> PartId {
        self.add_part_with(partname, Some(content_type), kind, body)
    }

    /// `add_part` for a content type that may be absent.
    pub fn add_part_with(
        &mut self,
        partname: PackUri,
        content_type: Option<&str>,
        kind: PartKind,
        body: PartBody,
    ) -> PartId {
        let part = Part::with_content_type(partname, content_type.map(str::to_owned), kind, body);
        self.insert_part(part)
    }

    fn insert_part(&mut self, part: Part) -> PartId {
        let serial = ownership::next_serial();
        let slot = Slot::new(serial, part);
        let index = match self.free.pop() {
            Some(index) => {
                self.parts[index as usize] = slot;
                index
            }
            None => {
                self.parts.push(slot);
                self.parts.len() as u32 - 1
            }
        };
        PartId { index, serial }
    }

    pub fn partname(&self, id: PartId) -> &PackUri {
        &self.part(id).partname
    }

    pub fn set_partname(&mut self, id: PartId, partname: PackUri) {
        self.part_mut(id).partname = partname;
    }

    pub fn content_type(&self, id: PartId) -> Option<&str> {
        self.part(id).content_type.as_deref()
    }

    /// `part.blob`: opaque bytes as read or set, or the XML serialized from the tree.
    pub fn blob(&self, id: PartId) -> Result<Cow<'_, [u8]>> {
        match &self.try_part(id)?.body {
            PartBody::Opaque { bytes } => Ok(Cow::Borrowed(bytes)),
            body => Ok(Cow::Owned(body.tree()?.to_bytes())),
        }
    }

    pub fn owned_blob(&self, id: PartId) -> Result<Blob> {
        match &self.try_part(id)?.body {
            PartBody::Opaque { bytes } => Ok(bytes.clone()),
            body => Ok(body.tree()?.to_bytes().into()),
        }
    }

    /// `part.blob = bytes`; `XmlPart.blob` has no setter.
    pub fn set_blob(&mut self, id: PartId, blob: Vec<u8>) -> Result<()> {
        self.set_owned_blob(id, blob.into())
    }

    pub fn set_owned_blob(&mut self, id: PartId, blob: Blob) -> Result<()> {
        let part = self.try_part_mut(id)?;
        match &mut part.body {
            PartBody::Opaque { bytes } => {
                *bytes = blob;
                Ok(())
            }
            PartBody::Xml { .. } => Err(Error::NoSetter {
                attr: "blob".into(),
                class: part.kind.class_name().into(),
            }),
            PartBody::Released => Err(released()),
        }
    }

    /// The part's XML tree, built from the bytes read at open on first access.
    pub fn xml(&self, id: PartId) -> Result<&Document> {
        self.try_part(id)?.body.tree()
    }

    /// Mutable tree; any mutation (which bumps the document revision) makes the part dirty.
    pub fn xml_mut(&mut self, id: PartId) -> Result<&mut Document> {
        self.try_part_mut(id)?.body.tree_mut()
    }

    /// Two parts' trees at once, for moving a node between them.
    pub fn xml_pair_mut(&mut self, a: PartId, b: PartId) -> Result<(&mut Document, &mut Document)> {
        if a == b {
            return Err(Error::Value("both nodes are in the same part".into()));
        }
        self.try_part(a)?;
        self.try_part(b)?;
        let (lo, hi, swap) = if a.index() < b.index() {
            (a, b, false)
        } else {
            (b, a, true)
        };
        let (head, tail) = self.parts.split_at_mut(hi.index());
        let first = head[lo.index()].part.as_mut().ok_or_else(released)?;
        let second = tail[0].part.as_mut().ok_or_else(released)?;
        let (first, second) = (first.body.tree_mut()?, second.body.tree_mut()?);
        Ok(if swap {
            (second, first)
        } else {
            (first, second)
        })
    }

    /// Replace the part's body (its tree moves in or out whole, keeping every node id).
    pub fn replace_body(&mut self, id: PartId, body: PartBody) -> PartBody {
        std::mem::replace(&mut self.part_mut(id).body, body)
    }

    pub fn census(&self) -> Census {
        let mut census = Census {
            slots: self.parts.len(),
            ..Census::default()
        };
        for (_, part) in self.parts() {
            census.parts += 1;
            match &part.body {
                PartBody::Opaque { bytes } => census.blob_bytes += bytes.len(),
                PartBody::Xml { .. } => census.documents += 1,
                PartBody::Released => {}
            }
            census.rel_states += usize::from(part.rels.get().is_some());
        }
        census
    }

    // ------------------------------------------------------------------ relationships

    pub fn rels(&self, owner: Owner) -> &Rels {
        match owner {
            Owner::Package => &self.rels,
            Owner::Part(id) => self.part(id).rels(),
        }
    }

    pub fn rels_mut(&mut self, owner: Owner) -> &mut Rels {
        match owner {
            Owner::Package => &mut self.rels,
            Owner::Part(id) => self.part_mut(id).rels_mut(),
        }
    }

    /// [`Package::rels`] for an owner that may have been released.
    pub fn try_rels(&self, owner: Owner) -> Result<&Rels> {
        match owner {
            Owner::Package => Ok(&self.rels),
            Owner::Part(id) => self.try_part(id)?.try_rels(),
        }
    }

    pub fn try_rels_mut(&mut self, owner: Owner) -> Result<&mut Rels> {
        self.try_rels(owner)?;
        Ok(self.rels_mut(owner))
    }

    /// `_Relationship.target_partname`, computed on first read and kept.
    pub fn target_partname<'a>(&'a self, rel: &'a Rel) -> Result<&'a PackUri> {
        let part = match rel.target {
            Target::Part(p) => p,
            Target::External(_) => {
                return Err(Error::Value(
                    "`.target_partname` property on _Relationship is undefined when target-mode \
                     is external"
                        .into(),
                ));
            }
            Target::Object(_) => return Err(Error::Assertion),
        };
        Ok(rel
            .lazy
            .partname
            .get_or_init(|| self.partname(part).clone()))
    }

    /// `_Relationship.target_ref`, computed on first read and kept.
    pub fn target_ref<'a>(&'a self, rel: &'a Rel) -> Result<&'a str> {
        if let Some(r) = rel.lazy.target_ref.get() {
            return Ok(r);
        }
        let r = match &rel.target {
            Target::External(url) => url.clone(),
            Target::Part(_) => self.target_partname(rel)?.relative_ref(&rel.base_uri),
            Target::Object(_) => return Err(Error::Assertion),
        };
        Ok(rel.lazy.target_ref.get_or_init(|| r))
    }

    /// `part_related_by(reltype)`.
    pub fn part_related_by(&self, owner: Owner, reltype: &str) -> Result<PartId> {
        self.rels(owner).part_with_reltype(reltype)
    }

    /// `related_part(rId)`.
    pub fn related_part(&self, owner: Owner, rid: &str) -> Result<PartId> {
        self.rels(owner).get(rid)?.target_part()
    }

    /// `main_document_part`.
    pub fn main_part(&self) -> Result<PartId> {
        self.part_related_by(Owner::Package, rt::OFFICE_DOCUMENT)
    }

    /// `drop_rel(rId)`: unconditional on the package; an `XmlPart` drops it only while fewer
    /// than two `r:id` attributes in its XML refer to it. Plain parts have no `drop_rel`.
    pub fn drop_rel(&mut self, owner: Owner, rid: &str) -> Result<()> {
        let id = match owner {
            Owner::Package => {
                self.rels.pop(rid)?;
                return Ok(());
            }
            Owner::Part(id) => id,
        };
        if !self.part(id).body.is_xml() {
            return Err(Error::Attribute(format!(
                "'{}' object has no attribute 'drop_rel'",
                self.part(id).kind.class_name()
            )));
        }
        if self.rel_ref_count(id, rid)? < 2 {
            self.part_mut(id).rels_mut().pop(rid)?;
        }
        Ok(())
    }

    /// `XmlPart._rel_ref_count`: `//@r:id` values equal to `rid` in the part's document.
    pub fn rel_ref_count(&self, id: PartId, rid: &str) -> Result<usize> {
        let doc = self.xml(id)?;
        let q = QName::from_parts(Some(super::constants::ns::OFC_RELATIONSHIPS), "id");
        let mut count = 0;
        let mut stack = vec![doc.root()];
        while let Some(n) = stack.pop() {
            if doc.kind(n)? != NodeKind::Element {
                continue;
            }
            if doc.attr(n, &q)? == Some(rid) {
                count += 1;
            }
            stack.extend(doc.children(n)?);
        }
        Ok(count)
    }

    /// [`Document::maybe_reclaim`] of every part's tree, for a point where no node id is held
    /// without a pin; returns the slots freed.
    pub fn reclaim_elements(&mut self) -> usize {
        self.parts
            .iter_mut()
            .filter_map(|slot| slot.part.as_mut())
            .filter_map(|p| p.body.tree_mut().ok())
            .map(Document::maybe_reclaim)
            .sum()
    }

    // ------------------------------------------------------------------ graph

    /// `iter_rels`: depth-first over relationships, each part's rels walked once.
    pub fn iter_rels(&self) -> Vec<RelRef> {
        self.iter_rels_checked().0
    }

    /// Like [`Package::iter_rels`], stopping immediately after the first relationship whose
    /// target is a non-part object and reporting whether one was reached.
    pub fn iter_rels_checked(&self) -> (Vec<RelRef>, bool) {
        let mut out = Vec::new();
        let mut visited: FxHashSet<PartId> = FxHashSet::default();
        let mut stack: Vec<(Owner, usize)> = vec![(Owner::Package, 0)];
        while let Some((owner, i)) = stack.pop() {
            let Some(rel) = self.rels(owner).at(i) else {
                continue;
            };
            stack.push((owner, i + 1));
            out.push(RelRef {
                owner,
                rid: rel.rid.clone(),
            });
            match rel.target {
                Target::Part(p) => {
                    if visited.insert(p) {
                        stack.push((Owner::Part(p), 0));
                    }
                }
                Target::External(_) => {}
                Target::Object(_) => return (out, true),
            }
        }
        (out, false)
    }

    /// Whether a relationship to something that is not a part is reachable: upstream's walk
    /// (`iter_parts`, a save) fails on it with an `AssertionError`.
    pub fn has_object_target(&self) -> bool {
        let mut owners = vec![Owner::Package];
        owners.extend(self.iter_parts().into_iter().map(Owner::Part));
        owners.into_iter().any(|o| {
            self.rels(o)
                .iter()
                .any(|r| matches!(r.target, Target::Object(_)))
        })
    }

    /// The state of a part another package's relationships reach, as a snapshot: the partname,
    /// content type, the bytes `part.blob` gives and the relationships.
    pub fn part_view(&self, id: PartId) -> Result<PartView> {
        let part = self.try_part(id)?;
        let rels = part.try_rels()?;
        Ok(PartView {
            partname: part.partname.clone(),
            content_type: part.content_type.clone(),
            blob: self.blob(id)?.into_owned(),
            base_uri: rels.base_uri.clone(),
            rels: rels
                .iter()
                .map(|r| RelView {
                    rid: r.rid.clone(),
                    reltype: r.reltype.clone(),
                    target: r.target.clone(),
                    lazy: r.lazy.clone(),
                })
                .collect(),
        })
    }

    /// Makes the part `id` a copy of `view`, its relationships built by `rels`.
    pub fn refresh_part(&mut self, id: PartId, view: &PartView, rels: Rels) {
        let part = self.part_mut(id);
        part.partname = view.partname.clone();
        part.content_type = view.content_type.clone();
        part.body = PartBody::opaque(view.blob.clone());
        part.rels = std::sync::OnceLock::from(rels);
    }

    /// `iter_parts`: each reachable part once, in order of first reference.
    pub fn iter_parts(&self) -> Vec<PartId> {
        let mut out = Vec::new();
        let mut visited: FxHashSet<PartId> = FxHashSet::default();
        let mut stack: Vec<(Owner, usize)> = vec![(Owner::Package, 0)];
        while let Some((owner, i)) = stack.pop() {
            let Some(rel) = self.rels(owner).at(i) else {
                continue;
            };
            stack.push((owner, i + 1));
            if let Target::Part(p) = rel.target
                && visited.insert(p)
            {
                out.push(p);
                stack.push((Owner::Part(p), 0));
            }
        }
        out
    }

    /// `next_partname(tmpl)`: `tmpl` holds one `%d`; counts down from one past the number of
    /// reachable partnames sharing the template's prefix.
    pub fn next_partname(&self, tmpl: &str) -> Result<PackUri> {
        // `tmpl[: (tmpl % 42).find("42")]`, in code points, -1 included
        let probe: Vec<char> = format_int(tmpl, 42)?.chars().collect();
        let chars: Vec<char> = tmpl.chars().collect();
        let found = probe.windows(2).position(|w| w == ['4', '2']);
        let end = match found {
            Some(i) => i.min(chars.len()),
            None => chars.len().saturating_sub(1),
        };
        let prefix: String = chars[..end].iter().collect();
        let prefix = prefix.as_str();
        let names: FxHashSet<&str> = self
            .iter_parts()
            .into_iter()
            .map(|p| self.partname(p).as_str())
            .filter(|n| n.starts_with(prefix))
            .collect();
        for n in (1..=names.len() + 1).rev() {
            let candidate = format_int(tmpl, n as i64)?;
            if !names.contains(candidate.as_str()) {
                return PackUri::new(candidate);
            }
        }
        Err(Error::Value(
            "ProgrammingError: ran out of candidate_partnames".into(),
        ))
    }

    /// The index `Package.next_image_partname` gives its partname: the first gap in the sorted
    /// image indexes.
    pub fn next_image_idx(&self) -> Result<u128> {
        let mut idxs: Vec<u128> = self
            .iter_parts()
            .into_iter()
            .map(|p| self.partname(p))
            .filter(|n| n.starts_with("/ppt/media/image"))
            .map(|n| n.try_idx())
            .collect::<Result<Vec<_>>>()?
            .into_iter()
            .flatten()
            .collect();
        idxs.sort_unstable();
        Ok(first_gap(&idxs))
    }

    /// `Package.next_image_partname(ext)`.
    pub fn next_image_partname(&self, ext: &str) -> Result<PackUri> {
        PackUri::new(format!("/ppt/media/image{}.{ext}", self.next_image_idx()?))
    }

    /// `Package.next_media_partname(ext)`; an index-less media partname makes upstream's
    /// sort raise `TypeError` from its first comparison involving `None`.
    pub fn next_media_partname(&self, ext: &str) -> Result<PackUri> {
        let idx = self.next_media_idx()?;
        PackUri::new(format!("/ppt/media/media{idx}.{ext}"))
    }

    /// The index `next_media_partname` gives its partname: the first gap in the sorted media
    /// indexes.
    pub fn next_media_idx(&self) -> Result<u128> {
        let raw: Vec<Option<u128>> = self
            .iter_parts()
            .into_iter()
            .map(|p| self.partname(p))
            .filter(|n| n.starts_with("/ppt/media/media"))
            .map(|n| n.try_idx())
            .collect::<Result<Vec<_>>>()?;
        if let Some(first) = raw.iter().position(Option::is_none) {
            return Err(sort_none_error(&raw, first));
        }
        let mut idxs: Vec<u128> = raw.into_iter().flatten().collect();
        idxs.sort_unstable();
        Ok(first_gap(&idxs))
    }

    // ------------------------------------------------------------------ save

    /// `OpcPackage.save`: the reachable graph, written to a non-seeking writer.
    pub fn save<W: Write>(&self, w: W) -> Result<W> {
        self.save_with(w, SaveOptions::default())
    }

    pub fn save_with<W: Write>(&self, w: W, opts: SaveOptions) -> Result<W> {
        self.save_hooked(w, opts, &mut Warnings::default())
    }

    /// `save_with`, passing `zipfile`'s `UserWarning`s (a member name written twice) to
    /// `hook.warn` as `writestr` emits them.
    pub fn save_hooked<W: Write>(
        &self,
        w: W,
        opts: SaveOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<W> {
        let plan = self.save_plan();
        let parallel = self.save_parallel(&plan, opts.parallel);
        let mut writer = ZipWriter::new(w);
        let mut from = 0;
        while from < plan.members.len() {
            let to = self.save_window(&plan, from);
            for d in self.save_members_in(&plan, from..to, parallel) {
                if let Some(mut d) = d? {
                    d.commit();
                    let added = writer.add(&d);
                    for message in writer.warnings.drain(..) {
                        hook.warn(&message);
                    }
                    added?;
                }
            }
            from = to;
        }
        writer.finish()
    }

    /// `PackageWriter.write(file, self._rels, tuple(self.iter_parts()))`: the parts are fixed
    /// when the save starts, each member is serialized when its turn comes.
    pub fn save_plan(&self) -> SavePlan {
        let parts = self.iter_parts();
        let mut members = Vec::with_capacity(2 + 2 * parts.len());
        members.extend([SaveMember::ContentTypes, SaveMember::PackageRels]);
        for &p in &parts {
            members.extend([SaveMember::Blob(p), SaveMember::Rels(p)]);
        }
        SavePlan {
            parts,
            members,
            deferred: FxHashSet::default(),
            defer_large_blobs: false,
        }
    }

    /// The deflated member, or `None` for the `.rels` of a part without relationships
    /// (`if part._rels`).
    pub fn save_member(&self, plan: &SavePlan, member: SaveMember) -> Result<Option<Deflated>> {
        self.save_member_as(plan, member, false, &mut zipio::Deflater::default())
    }

    /// [`Package::save_member`] that leaves the relationships' lazy values alone: they ride on
    /// the returned member and are kept by [`Deflated::commit`] when it is written.
    pub fn save_member_pending(
        &self,
        plan: &SavePlan,
        member: SaveMember,
    ) -> Result<Option<Deflated>> {
        self.save_member_as(plan, member, true, &mut zipio::Deflater::default())
    }

    fn save_member_as(
        &self,
        plan: &SavePlan,
        member: SaveMember,
        pending: bool,
        deflater: &mut zipio::Deflater,
    ) -> Result<Option<Deflated>> {
        let mut seeds = Vec::new();
        let (name, payload) = match member {
            SaveMember::ContentTypes => {
                let listed = plan
                    .parts
                    .iter()
                    .map(|&p| self.try_part(p))
                    .collect::<Result<Vec<_>>>()?;
                let ct = content_types::xml_for(
                    listed.iter().map(|p| (p.partname(), p.content_type())),
                )?;
                (CONTENT_TYPES_URI[1..].to_owned(), Payload::Owned(ct))
            }
            SaveMember::PackageRels => (
                PackUri::package().rels_uri().membername().to_owned(),
                Payload::Owned(self.rels_xml_as(&self.rels, pending.then_some(&mut seeds))?),
            ),
            SaveMember::Blob(p) => {
                let part = self.try_part(p)?;
                if plan.deferred.contains(&p)
                    || (pending && plan.deferred_large_blob(part).is_some())
                {
                    return Ok(None);
                }
                let payload = match &part.body {
                    PartBody::Opaque { bytes } => Payload::Borrowed(bytes),
                    body @ PartBody::Xml { .. } => Payload::Xml(body),
                    PartBody::Released => return Err(released()),
                };
                (part.partname.membername().to_owned(), payload)
            }
            SaveMember::Rels(p) => {
                let part = self.try_part(p)?;
                if part.rels_released {
                    return Err(released());
                }
                if part.rels().is_empty() {
                    return Ok(None);
                }
                (
                    part.partname.rels_uri().membername().to_owned(),
                    Payload::Owned(self.rels_xml_as(part.rels(), pending.then_some(&mut seeds))?),
                )
            }
        };
        let mut deflated = Member { name, payload }.deflate(deflater)?;
        deflated.seeds = seeds;
        Ok(Some(deflated))
    }

    /// Every member of `plan`, deflated in scoped workers when the package is large enough
    /// (`parallel: None` applies the `PARALLEL_MEMBERS` rule).
    pub fn save_members(
        &self,
        plan: &SavePlan,
        parallel: Option<bool>,
    ) -> Vec<Result<Option<Deflated>>> {
        let parallel = self.save_parallel(plan, parallel);
        self.save_members_in(plan, 0..plan.members.len(), parallel)
    }

    /// Whether `plan` is deflated in workers: decided once for the whole plan, so that the
    /// windows of one save agree.
    pub fn save_parallel(&self, plan: &SavePlan, parallel: Option<bool>) -> bool {
        // Worker threads do not inherit the calling interpreter's integer conversion limit.
        parallel.unwrap_or(plan.members.len() >= PARALLEL_MEMBERS)
            && !plan.members.iter().any(|member| match member {
                SaveMember::PackageRels => self.rels.has_long_numeric_id(),
                SaveMember::Rels(id) => self
                    .try_part(*id)
                    .ok()
                    .and_then(|part| part.rels.get())
                    .is_some_and(Rels::has_long_numeric_id),
                _ => false,
            })
    }

    /// Where the window of members that starts at `from` ends: the members up to
    /// `SAVE_WINDOW_BYTES` of weight, and always at least one. The deflated members of a window
    /// wait in memory until they are written, so the window is what a save holds above the
    /// package itself.
    pub fn save_window(&self, plan: &SavePlan, from: usize) -> usize {
        let mut weight = 0u64;
        let mut end = from;
        for &member in &plan.members[from..] {
            let next = weight.saturating_add(self.planned_weight(plan, member));
            if end > from && next > SAVE_WINDOW_BYTES {
                break;
            }
            weight = next;
            end += 1;
        }
        end
    }

    fn planned_weight(&self, plan: &SavePlan, member: SaveMember) -> u64 {
        let held_back = !plan.deferred.is_empty()
            && matches!(member, SaveMember::Blob(p) if plan.deferred.contains(&p));
        if held_back {
            0
        } else {
            self.member_weight(member)
        }
    }

    /// The members `plan.members()[range]`, deflated in scoped workers when `parallel`.
    pub fn save_members_in(
        &self,
        plan: &SavePlan,
        range: std::ops::Range<usize>,
        parallel: bool,
    ) -> Vec<Result<Option<Deflated>>> {
        let members: Vec<(SaveMember, u64)> = plan.members[range]
            .iter()
            .map(|&m| {
                (
                    m,
                    if parallel {
                        self.planned_weight(plan, m)
                    } else {
                        0
                    },
                )
            })
            .collect();
        let workers = if parallel {
            let weight = members.iter().map(|&(_, weight)| weight).sum();
            zipio::save_workers(weight, crate::xml::default_parse_workers())
        } else {
            1
        };
        crate::xml::map_largest_first_with_state(
            &members,
            workers,
            2,
            |&(_, weight)| usize::try_from(weight).unwrap_or(usize::MAX),
            zipio::Deflater::default,
            |deflater, &(m, _)| self.save_member_as(plan, m, true, deflater),
        )
    }

    /// About how many bytes the members of `plan` give to deflate.
    pub fn save_weight(&self, plan: &SavePlan) -> u64 {
        plan.members.iter().map(|&m| self.member_weight(m)).sum()
    }

    /// About how many bytes `member` is before it is deflated, found without serializing it.
    fn member_weight(&self, member: SaveMember) -> u64 {
        // XML attributes can expand by up to six bytes for each source byte.
        let relationships = |rels: &Rels| {
            rels.iter()
                .map(|rel| {
                    let target = match &rel.target {
                        Target::External(value) => value.len(),
                        Target::Part(id) => self.try_part(*id).map_or(0, |p| {
                            p.partname()
                                .as_str()
                                .len()
                                .saturating_add(rel.base_uri.len().saturating_mul(3))
                        }),
                        Target::Object(_) => 0,
                    };
                    let target = target.max(rel.lazy.target_ref().map_or(0, str::len));
                    80 + (rel.rid.len() as u64 + rel.reltype.len() as u64 + target as u64)
                        .saturating_mul(6)
                })
                .fold(256u64, u64::saturating_add)
        };
        match member {
            SaveMember::ContentTypes => 256 + self.parts.len() as u64 * 100,
            SaveMember::PackageRels => relationships(&self.rels),
            SaveMember::Rels(p) => self
                .try_part(p)
                .ok()
                .and_then(|part| part.rels.get())
                .map_or(0, relationships),
            SaveMember::Blob(p) => match self.try_part(p).map(Part::body) {
                Ok(PartBody::Opaque { bytes }) => bytes.len() as u64,
                Ok(PartBody::Xml { tree, .. }) => tree.written_size_estimate() as u64,
                _ => 0,
            },
        }
    }

    /// `_Relationships.xml` of the package's or a part's relationships.
    pub fn rels_xml_of(&self, owner: Owner) -> Result<Vec<u8>> {
        self.rels_xml(self.try_rels(owner)?)
    }

    /// `_Relationships.xml`.
    fn rels_xml(&self, rels: &Rels) -> Result<Vec<u8>> {
        self.rels_xml_as(rels, None)
    }

    /// `_Relationships.xml`; with `seeds`, the values each relationship computes lazily are
    /// handed back instead of kept, so a failed or superseded write leaves them unread.
    fn rels_xml_as(&self, rels: &Rels, seeds: Option<&mut Vec<RelSeed>>) -> Result<Vec<u8>> {
        let ordered = rels.numeric_order()?;
        let Some(seeds) = seeds else {
            let mut items = Vec::with_capacity(ordered.len());
            for r in ordered {
                items.push(RelItem {
                    rid: &r.rid,
                    reltype: &r.reltype,
                    target: self.target_ref(r)?,
                    external: r.is_external(),
                });
            }
            return oxml::rels_xml(items);
        };
        let mut fresh: Vec<Option<(String, Option<PackUri>)>> = Vec::with_capacity(ordered.len());
        for r in &ordered {
            fresh.push(self.compute_target_ref(r)?);
        }
        let xml = oxml::rels_xml(ordered.iter().zip(&fresh).map(|(r, f)| {
            RelItem {
                rid: &r.rid,
                reltype: &r.reltype,
                target: f
                    .as_ref()
                    .map_or_else(|| r.lazy.target_ref().unwrap_or_default(), |(t, _)| t),
                external: r.is_external(),
            }
        }))?;
        for (r, f) in ordered.iter().zip(fresh) {
            if let Some((target_ref, partname)) = f {
                seeds.push(RelSeed::new(r.lazy.clone(), partname, target_ref));
            }
        }
        Ok(xml)
    }

    /// What [`Package::target_ref`] would keep for `rel`, and the target partname it would keep
    /// with it, computed without keeping them; `None` where they are kept already.
    fn compute_target_ref(&self, rel: &Rel) -> Result<Option<(String, Option<PackUri>)>> {
        if rel.lazy.target_ref().is_some() {
            return Ok(None);
        }
        Ok(Some(match &rel.target {
            Target::External(url) => (url.clone(), None),
            Target::Part(part) => {
                let (name, seed) = match rel.lazy.partname() {
                    Some(kept) => (kept.clone(), None),
                    None => {
                        let name = self.partname(*part).clone();
                        (name.clone(), Some(name))
                    }
                };
                (name.relative_ref(&rel.base_uri), seed)
            }
            Target::Object(_) => return Err(Error::Assertion),
        }))
    }
}

/// The `TypeError` CPython's sort raises at its first comparison involving `None` (at index
/// `first`): the run scan compares each item with its predecessor, so the later item is on
/// the left, except when the list starts with `None` and the first comparison is
/// `items[1] < items[0]`.
fn sort_none_error(items: &[Option<u128>], first: usize) -> Error {
    let name = |v: &Option<u128>| if v.is_some() { "int" } else { "NoneType" };
    let (lhs, rhs) = match (first, items.len()) {
        (_, 1) => ("int", "NoneType"),
        (0, _) => (name(&items[1]), "NoneType"),
        _ => ("NoneType", "int"),
    };
    Error::Type(format!(
        "'<' not supported between instances of '{lhs}' and '{rhs}'"
    ))
}

fn first_gap(sorted: &[u128]) -> u128 {
    for (i, &v) in sorted.iter().enumerate() {
        let idx = i as u128 + 1;
        if idx < v {
            return idx;
        }
    }
    sorted.len() as u128 + 1
}

enum Payload<'a> {
    Borrowed(&'a Blob),
    Owned(Vec<u8>),
    Xml(&'a PartBody),
}

struct Member<'a> {
    name: String,
    payload: Payload<'a>,
}

impl Member<'_> {
    fn deflate(&self, deflater: &mut zipio::Deflater) -> Result<Deflated> {
        let bytes: Cow<'_, [u8]> = match &self.payload {
            Payload::Borrowed(b) => Cow::Borrowed(b),
            Payload::Owned(b) => Cow::Borrowed(b),
            Payload::Xml(body) => Cow::Owned(body.tree()?.to_bytes()),
        };
        Ok(Deflated::with_deflater(&self.name, &bytes, deflater))
    }
}

// ---------------------------------------------------------------------- reading

/// `_PhysPkgReader`: `contains` and `get` by partname.
trait BlobReader {
    fn contains(&self, uri: &str) -> bool;
    /// The member's bytes, handed over (each part takes its own once).
    fn get(&mut self, uri: &str) -> Result<Blob>;
    /// The member's bytes, left in place (`[Content_Types].xml` may also be a part).
    fn get_shared(&mut self, uri: &str) -> Result<Blob> {
        self.get(uri)
    }
    /// A pre-parsed `.rels` member (ZIP input parses them alongside inflation).
    fn take_rels(&mut self, _uri: &str) -> Option<Result<Document>> {
        None
    }
    /// The tree built for a registered XML member, if it was.
    fn take_prepared(&mut self, _uri: &str) -> Option<Result<Box<Document>>> {
        None
    }
}

/// `open(2)` that does not wait for a writer: a FIFO with none would block here, before any
/// check that the file is a ZIP.
fn open_without_blocking(path: &Path) -> std::io::Result<std::fs::File> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        std::fs::OpenOptions::new()
            .read(true)
            .custom_flags(libc::O_NONBLOCK)
            .open(path)
    }
    #[cfg(not(unix))]
    {
        std::fs::File::open(path)
    }
}

fn same_snapshot(before: &Metadata, after: &Metadata) -> bool {
    if before.len() != after.len()
        || before
            .modified()
            .ok()
            .zip(after.modified().ok())
            .is_none_or(|(a, b)| a != b)
    {
        return false;
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        (before.ctime(), before.ctime_nsec()) == (after.ctime(), after.ctime_nsec())
    }
    #[cfg(not(unix))]
    true
}

/// The second open belongs to ZipFile, whose path errors include the filename.
pub(super) fn reopen_archive(path: &Path) -> Result<std::fs::File> {
    open_without_blocking(path).map_err(|error| match error.kind() {
        std::io::ErrorKind::NotFound => Error::FileNotFound(path.to_string_lossy().into_owned()),
        _ => Error::Io(error),
    })
}

struct DirReader {
    root: PathBuf,
}

impl BlobReader for DirReader {
    fn contains(&self, uri: &str) -> bool {
        self.root.join(&uri[1..]).exists()
    }

    fn get(&mut self, uri: &str) -> Result<Blob> {
        std::fs::read(self.root.join(&uri[1..]))
            .map(Blob::from)
            .map_err(|_| Error::Key(format!("no member '{uri}' in package")))
    }
}

/// `PartFactory._part_cls_for` answers, asked once per content type and only on the calling
/// thread (a Python registry needs the GIL), before any work goes to the workers.
struct KindCache<'r> {
    registry: &'r dyn PartRegistry,
    kinds: FxHashMap<String, PartKind>,
    failed: FxHashMap<String, Error>,
}

impl<'r> KindCache<'r> {
    fn new(registry: &'r dyn PartRegistry) -> Self {
        KindCache {
            registry,
            kinds: FxHashMap::default(),
            failed: FxHashMap::default(),
        }
    }

    /// The kind, or `PartKind::Part` for a content type whose class lookup failed; the error
    /// comes from `check` when the part is constructed, in upstream's order.
    fn get(&mut self, content_type: &str) -> PartKind {
        if let Some(&k) = self.kinds.get(content_type) {
            return k;
        }
        let k = match self.registry.try_class_for(content_type) {
            Ok(k) => k,
            Err(e) => {
                self.failed.insert(content_type.to_owned(), e);
                PartKind::Part
            }
        };
        self.kinds.insert(content_type.to_owned(), k);
        k
    }

    fn check(&mut self, content_type: &str) -> Result<PartKind> {
        let k = self.get(content_type);
        match self.failed.remove(content_type) {
            Some(e) => Err(e),
            None => Ok(k),
        }
    }
}

struct Inflated {
    blob: Option<Blob>,
    rels: Option<Result<Document>>,
    prepared: Option<Result<Box<Document>>>,
}

impl Inflated {
    fn new(uri: &str, blob: Blob, xml: bool) -> Inflated {
        let rels = is_rels_name(uri).then(|| Document::parse_part(&blob));
        let prepared = xml.then(|| Document::parse_part(&blob).map(Box::new));
        Inflated {
            blob: Some(blob),
            rels,
            prepared,
        }
    }
}

/// `_ZipPkgReader`: every member read up front (CRC-checked), as `_blobs` does.
struct ZipReader {
    index: FxHashMap<String, usize>,
    members: Vec<Inflated>,
}

impl ZipReader {
    /// A live file is read in directory order, stopping at the first failed member and
    /// delivering warnings before reading its data. Parse the resulting blobs in parallel.
    fn read_file(zip: &ZipArchive<'_>, hook: &mut dyn LoadHook) -> Result<Vec<(String, Blob)>> {
        let budget = zipio::MemberBudget::new();
        let mut index = FxHashMap::default();
        let mut blobs: Vec<(String, Vec<u8>)> = Vec::new();
        for name in zip.names() {
            let entry = zip.index_of(name).expect("every listed name has an entry");
            let mut read = || zip.read_budgeted(entry, &budget, &mut |msg| hook.warn_checked(msg));
            match index.entry(name) {
                std::collections::hash_map::Entry::Occupied(at) => {
                    let i: usize = *at.get();
                    let old = std::mem::take(&mut blobs[i].1);
                    budget.release(old.capacity());
                    drop(old);
                    blobs[i].1 = read()?;
                }
                std::collections::hash_map::Entry::Vacant(at) => {
                    at.insert(blobs.len());
                    blobs.push((format!("/{name}"), read()?));
                }
            }
        }
        Ok(blobs
            .into_iter()
            .map(|(uri, blob)| (uri, blob.into()))
            .collect())
    }

    fn load(
        zip: &ZipArchive<'_>,
        kinds: &mut KindCache<'_>,
        opts: OpenOptions,
        hook: &mut dyn LoadHook,
    ) -> Result<Self> {
        let mut unique: Vec<(String, usize, bool)> = Vec::new();
        let mut index: FxHashMap<String, usize> = FxHashMap::default();
        for name in zip.names() {
            let uri = format!("/{name}");
            if !index.contains_key(&uri) {
                index.insert(uri.clone(), unique.len());
                let entry = zip.index_of(name).expect("every listed name has an entry");
                unique.push((uri, entry, false));
            }
        }
        let types = index
            .get(CONTENT_TYPES_URI)
            .and_then(|&i| zip.read(unique[i].1).ok())
            .and_then(|b| ContentTypeMap::from_xml(&b).ok());
        if let Some(t) = &types {
            for (uri, _, xml) in &mut unique {
                if let Ok(content_type) =
                    PackUri::new(uri.clone()).and_then(|p| Ok(t.get(&p)?.to_owned()))
                {
                    *xml = kinds.get(&content_type).is_xml();
                }
            }
        }
        let entries = zip.entries();
        // Each name is read once, from its last central-directory entry.
        let size_of = |i: usize| entries[unique[i].1].file_size();
        let parallel = opts.parallel_open(unique.len(), (0..unique.len()).map(size_of));
        let budget = zipio::MemberBudget::new();
        let read_one = |(uri, e, xml): &(String, usize, bool)| {
            let mut warnings = Vec::new();
            let read = zip
                .read_warn_budgeted(*e, &mut warnings, &budget)
                .map(|blob| Inflated::new(uri, blob.into(), *xml));
            (warnings, read)
        };
        // Members this big are decoded one at a time even in a parallel open: side by side
        // each holds its output and its decoder's working memory, which together can pass what
        // the same members take in turn (and what python-pptx takes).
        const SERIAL_BYTES: u64 = 16 << 20;
        let mut results: Vec<Option<_>> = (0..unique.len()).map(|_| None).collect();
        let small: Vec<usize> = (0..unique.len())
            .filter(|&i| !parallel || size_of(i) < SERIAL_BYTES)
            .collect();
        let batch = zipio::par_map(&small, parallel, |&i| size_of(i), |&i| read_one(&unique[i]));
        for (&i, result) in small.iter().zip(batch) {
            results[i] = Some(result);
        }
        for i in 0..unique.len() {
            if results[i].is_none() {
                results[i] = Some(read_one(&unique[i]));
            }
        }
        let mut results: Vec<_> = results.into_iter().flatten().collect();
        if parallel {
            // A member refused for the working memory of the others fits once they are done,
            // as it does when read alone, and only a refusal then is final.
            for (item, result) in unique.iter().zip(&mut results) {
                if matches!(result.1, Err(Error::Memory)) {
                    *result = read_one(item);
                }
            }
        }
        // replayed per namelist entry: a duplicate name is read (and warns) once per listing
        let mut members: Vec<Option<Inflated>> = (0..results.len()).map(|_| None).collect();
        let mut warned: Vec<Vec<String>> = vec![Vec::new(); results.len()];
        let mut pending: Vec<Option<Result<Inflated>>> = Vec::with_capacity(results.len());
        for (i, (warnings, read)) in results.into_iter().enumerate() {
            warned[i] = warnings;
            pending.push(Some(read));
        }
        for name in zip.names() {
            let i = index[&format!("/{name}")];
            for w in &warned[i] {
                hook.warn(w);
            }
            if let Some(read) = pending[i].take() {
                members[i] = Some(read?);
            }
        }
        Ok(ZipReader {
            index,
            members: members
                .into_iter()
                .map(|m| m.expect("every member read"))
                .collect(),
        })
    }
}

impl ZipReader {
    /// `_blobs` already read by the caller (`zipfile` itself, for a stream), in dict order.
    fn from_blobs(
        blobs: Vec<(String, Blob)>,
        kinds: &mut KindCache<'_>,
        opts: OpenOptions,
    ) -> ZipReader {
        let index: FxHashMap<String, usize> = blobs
            .iter()
            .enumerate()
            .map(|(i, (uri, _))| (uri.clone(), i))
            .collect();
        let types = index
            .get(CONTENT_TYPES_URI)
            .and_then(|&i| ContentTypeMap::from_xml(&blobs[i].1).ok());
        let parallel =
            opts.parallel_open(blobs.len(), blobs.iter().map(|(_, blob)| blob.len() as u64));
        let flagged: Vec<(String, std::sync::Mutex<Option<Blob>>, bool)> = blobs
            .into_iter()
            .map(|(uri, blob)| {
                let xml = types.as_ref().is_some_and(|t| {
                    PackUri::new(uri.clone())
                        .and_then(|p| Ok(t.get(&p)?.to_owned()))
                        .is_ok_and(|ct| kinds.get(&ct).is_xml())
                });
                (uri, std::sync::Mutex::new(Some(blob)), xml)
            })
            .collect();
        let members = zipio::par_map(
            &flagged,
            parallel,
            |(_, b, _)| {
                b.lock()
                    .map_or(0, |b| b.as_ref().map_or(0, |blob| blob.len() as u64))
            },
            |(uri, blob, xml)| {
                let blob = blob
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .take()
                    .expect("each member is parsed once");
                Inflated::new(uri, blob, *xml)
            },
        );
        ZipReader { index, members }
    }
}

/// Members `PackURI.rels_uri` can name: `<dir>/_rels/<file>.rels`.
fn is_rels_name(uri: &str) -> bool {
    let (dir, file) = super::packuri::split(uri);
    file.ends_with(".rels") && super::packuri::split(dir).1 == "_rels"
}

impl BlobReader for ZipReader {
    fn contains(&self, uri: &str) -> bool {
        self.index.contains_key(uri)
    }

    fn get(&mut self, uri: &str) -> Result<Blob> {
        self.index
            .get(uri)
            .and_then(|&i| self.members[i].blob.take())
            .ok_or_else(|| Error::Key(format!("no member '{uri}' in package")))
    }

    fn get_shared(&mut self, uri: &str) -> Result<Blob> {
        self.index
            .get(uri)
            .and_then(|&i| self.members[i].blob.clone())
            .ok_or_else(|| Error::Key(format!("no member '{uri}' in package")))
    }

    fn take_rels(&mut self, uri: &str) -> Option<Result<Document>> {
        let &i = self.index.get(uri)?;
        self.members[i].rels.take()
    }

    fn take_prepared(&mut self, uri: &str) -> Option<Result<Box<Document>>> {
        let &i = self.index.get(uri)?;
        self.members[i].prepared.take()
    }
}

/// A `<Relationship>` as read; attributes are checked when upstream reads them.
pub(crate) struct XmlRel {
    id: Option<String>,
    reltype: Option<String>,
    target: Option<String>,
    mode: String,
}

const REL_TAG: &str = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship";

fn required(v: &Option<String>, name: &str) -> Result<String> {
    v.clone().ok_or_else(|| {
        Error::InvalidXml(format!(
            "required '{name}' attribute not present on element {REL_TAG}"
        ))
    })
}

/// `rels.relationship_lst` of a parsed `.rels` document.
pub(crate) fn relationship_lst(doc: &Document) -> Result<Vec<XmlRel>> {
    let root = doc.root();
    if doc.name(root)? != QName::from_parts(Some(PR_NS), "Relationships") {
        return Err(missing_member(doc, root, "relationship_lst"));
    }
    let q = QName::from_parts(Some(PR_NS), "Relationship");
    let attr = |el, name: &str| -> Result<Option<String>> {
        Ok(doc
            .attr(el, &QName::from_parts(None, name))?
            .map(str::to_owned))
    };
    let mut out = Vec::new();
    for el in oxml::child_elements(doc, root, &q)? {
        out.push(XmlRel {
            id: attr(el, "Id")?,
            reltype: attr(el, "Type")?,
            target: attr(el, "Target")?,
            mode: target_mode(doc, el)?.to_owned(),
        });
    }
    Ok(out)
}

/// `_xml_rels`: depth-first from the package, each partname loaded once; `rels_for` is
/// `_xml_rels_for`.
pub(crate) fn walk_xml_rels(
    mut rels_for: impl FnMut(&PackUri) -> Result<Vec<XmlRel>>,
) -> Result<Vec<(PackUri, Vec<XmlRel>)>> {
    let mut out: Vec<(PackUri, Vec<XmlRel>)> = Vec::new();
    let mut visited: FxHashSet<PackUri> = FxHashSet::default();
    let root = PackUri::package();
    let rels = rels_for(&root)?;
    visited.insert(root.clone());
    out.push((root, rels));
    let mut stack: Vec<(usize, usize)> = vec![(0, 0)];
    while let Some((src, i)) = stack.pop() {
        let Some(rel) = out[src].1.get(i) else {
            continue;
        };
        stack.push((src, i + 1));
        if rel.mode == rtm::EXTERNAL {
            continue;
        }
        let base = out[src].0.baseURI().to_owned();
        let target = PackUri::from_rel_ref(&base, &required(&rel.target, "Target")?)?;
        if visited.contains(&target) {
            continue;
        }
        let rels = rels_for(&target)?;
        visited.insert(target.clone());
        out.push((target, rels));
        stack.push((out.len() - 1, 0));
    }
    Ok(out)
}

struct Loader<'r, 'k> {
    reader: &'r mut dyn BlobReader,
    kinds: KindCache<'k>,
    types: ContentTypeMap,
    hook: &'r mut dyn LoadHook,
}

impl<'r, 'k> Loader<'r, 'k> {
    fn new(
        reader: &'r mut dyn BlobReader,
        kinds: KindCache<'k>,
        hook: &'r mut dyn LoadHook,
    ) -> Result<Self> {
        let xml = reader.get_shared(CONTENT_TYPES_URI)?;
        let types = ContentTypeMap::from_xml(&xml)?;
        Ok(Loader {
            reader,
            kinds,
            types,
            hook,
        })
    }

    /// `PartFactory(partname, content_type, package, blob)`: an XML class parses first, using
    /// a worker's result when there is one; a custom class's load then runs through the hook.
    fn body(
        &mut self,
        partname: &PackUri,
        content_type: &str,
        kind: PartKind,
        blob: Blob,
    ) -> Result<PartBody> {
        let tree = if kind.is_xml() {
            let parsed = match self.reader.take_prepared(partname) {
                Some(p) => p,
                None => Document::parse_part(&blob).map(Box::new),
            };
            let mut parsed = parsed?;
            parsed.publish_log();
            Some(parsed)
        } else {
            None
        };
        if let PartKind::Custom { .. } = kind {
            return self
                .hook
                .load_part(partname, content_type, kind, blob, tree.map(|t| *t));
        }
        Ok(match tree {
            Some(doc) => PartBody::from_tree(*doc),
            None => PartBody::Opaque { bytes: blob },
        })
    }

    /// `_xml_rels_for(partname)`.
    fn xml_rels_for(&mut self, partname: &PackUri) -> Result<Vec<XmlRel>> {
        let uri = partname.rels_uri();
        if !self.reader.contains(&uri) {
            return Ok(Vec::new());
        }
        let mut doc = match self.reader.take_rels(&uri) {
            Some(d) => d?,
            None => Document::parse_part(&self.reader.get(&uri)?)?,
        };
        doc.publish_log();
        relationship_lst(&doc)
    }

    fn xml_rels(&mut self) -> Result<Vec<(PackUri, Vec<XmlRel>)>> {
        walk_xml_rels(|partname| self.xml_rels_for(partname))
    }

    fn load(mut self) -> Result<Package> {
        let xml_rels = self.xml_rels()?;
        let mut parts: Vec<Part> = Vec::new();
        let mut ids: Vec<PartId> = Vec::new();
        let mut by_name: FxHashMap<PackUri, PartId> = FxHashMap::default();
        let mut sources: Vec<usize> = Vec::new();
        for (i, (partname, _)) in xml_rels.iter().enumerate() {
            if partname.as_str() == PACKAGE_URI || !self.reader.contains(partname) {
                continue;
            }
            let content_type = self.types.get(partname)?.to_owned();
            let kind = self.kinds.check(&content_type)?;
            let blob = self.reader.get(partname)?;
            let body = self.body(partname, &content_type, kind, blob)?;
            let id = PartId {
                index: parts.len() as u32,
                serial: ownership::next_serial(),
            };
            by_name.insert(partname.clone(), id);
            ids.push(id);
            parts.push(Part::new(partname.clone(), content_type, kind, body));
            sources.push(i);
        }
        for (pi, &xi) in sources.iter().enumerate() {
            let base = parts[pi].partname.baseURI().to_owned();
            let rels = load_rels(&base, &xml_rels[xi].1, &by_name)?;
            let _ = parts[pi].rels.set(rels);
        }
        let rels = load_rels(PACKAGE_URI, &xml_rels[0].1, &by_name)?;
        let parts = ids
            .into_iter()
            .zip(parts)
            .map(|(id, part)| Slot::new(id.serial, part))
            .collect();
        Ok(Package {
            parts,
            free: Vec::new(),
            managed: Vec::new(),
            rels,
        })
    }
}

/// What a relationship names once its target is looked up.
pub(crate) enum Resolved<T> {
    Part(T),
    External(String),
}

/// `_Relationships.load_from_xml`: internal targets `find` does not know are skipped. Each
/// item is `(rId, reltype, target)`.
pub(crate) fn resolve_rels<T>(
    base_uri: &str,
    xml: &[XmlRel],
    find: impl Fn(&PackUri) -> Option<T>,
) -> Result<Vec<(String, String, Resolved<T>)>> {
    let mut out = Vec::with_capacity(xml.len());
    for r in xml {
        let target = if r.mode == rtm::EXTERNAL {
            Resolved::External(required(&r.target, "Target")?)
        } else {
            let partname = PackUri::from_rel_ref(base_uri, &required(&r.target, "Target")?)?;
            match find(&partname) {
                Some(part) => Resolved::Part(part),
                None if r.mode == rtm::INTERNAL => continue,
                None => return Err(Error::Key(partname.as_str().to_owned())),
            }
        };
        let rid = required(&r.id, "Id")?;
        let reltype = required(&r.reltype, "Type")?;
        out.push((rid, reltype, target));
    }
    Ok(out)
}

/// `_Relationships.load_from_xml`: internal targets missing from the package are skipped.
fn load_rels(base_uri: &str, xml: &[XmlRel], parts: &FxHashMap<PackUri, PartId>) -> Result<Rels> {
    let mut rels = Rels::new(base_uri);
    let base: std::sync::Arc<str> = rels.base_uri.clone();
    for (rid, reltype, target) in resolve_rels(base_uri, xml, |name| parts.get(name).copied())? {
        let target = match target {
            Resolved::Part(id) => Target::Part(id),
            Resolved::External(url) => Target::External(url),
        };
        rels.insert(Rel::new(base.clone(), rid, reltype, target));
    }
    Ok(rels)
}
