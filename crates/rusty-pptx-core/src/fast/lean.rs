//! A deck read straight off its ZIP directory: only the `.rels` members and the XML parts a parse
//! needs are inflated, media is never touched, and each slide is extracted in a worker that
//! parses, reads and drops that slide's trees.

use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, OnceLock, PoisonError};
use std::thread::{self, ThreadId};

use rustc_hash::{FxHashMap, FxHashSet};

use super::chart_export::{ChartDataModel, chart_slides};
use super::ctx::{Carry, Ctx, FastError, Res};
use super::extract::{ExtractOptions, ListItem, SlideRef, deck_header, presentation_part};
use super::model::{DeckModel, Diagnostic, SlideModel};
use super::source::{Lookup, RelInfo, RelTarget, Source};
use crate::error::{Error, Result};
use crate::opc::content_types::ContentTypeMap;
use crate::opc::package::{Resolved, relationship_lst, resolve_rels, walk_xml_rels};
use crate::opc::packuri::{CONTENT_TYPES_URI, PACKAGE_URI, PackUri};
use crate::opc::zipio::{MemberBudget, PARALLEL_MEMBERS, ZIP_FILECOUNT_LIMIT, ZipArchive};
use crate::opc::{DefaultRegistry, PartKind, PartRegistry};
use crate::xml::Document;
use crate::xml::map_largest_first_with_state;

/// The total size of the slide members below which a parse stays on the calling thread, as the
/// compat open decides.
const MIN_PARALLEL_BYTES: u64 = 256 << 10;

/// A slide and the diagnostics it raised.
type SlideDone = (SlideModel, Vec<Diagnostic>);

/// Relationship lists longer than this get a hash index for `lookup`.
const INDEXED_RELS: usize = 12;

pub(super) struct Rels {
    pub(super) list: Vec<RelInfo<u32>>,
    index: Option<FxHashMap<String, usize>>,
}

impl Rels {
    /// The relationships as `_Relationships.load_from_xml` holds them: a repeated rId replaces
    /// the earlier relationship in its place.
    fn new(items: Vec<(String, String, Resolved<u32>)>) -> Rels {
        let mut list: Vec<RelInfo<u32>> = Vec::with_capacity(items.len());
        let mut seen: FxHashMap<String, usize> = FxHashMap::default();
        for (rid, reltype, target) in items {
            let target = match target {
                Resolved::Part(p) => RelTarget::Part(p),
                Resolved::External(url) => RelTarget::External(url),
            };
            let info = RelInfo {
                rid: rid.clone(),
                reltype,
                target,
            };
            match seen.get(&rid) {
                Some(&i) => list[i] = info,
                None => {
                    seen.insert(rid, list.len());
                    list.push(info);
                }
            }
        }
        let index = (list.len() > INDEXED_RELS).then_some(seen);
        Rels { list, index }
    }

    pub(super) fn get(&self, rid: &str) -> Option<&RelInfo<u32>> {
        match &self.index {
            Some(index) => index.get(rid).map(|&i| &self.list[i]),
            None => self.list.iter().find(|r| r.rid == rid),
        }
    }
}

pub(super) struct LeanPart {
    pub(super) partname: String,
    pub(super) content_type: Arc<str>,
    pub(super) kind: PartKind,
    pub(super) entry: usize,
    pub(super) stored: u64,
    pub(super) rels: Rels,
}

/// What a parse knows of a package without having read it: its parts, their relationships and
/// where their members are.
pub struct LeanIndex<'a> {
    pub(super) zip: ZipArchive<'a>,
    budget: MemberBudget,
    pub(super) parts: Vec<LeanPart>,
    /// Part ids in order of first reference from the package.
    order: Vec<u32>,
    pub(super) root: Rels,
    #[cfg(test)]
    trace: Trace,
}

/// What a test observes of a parse: the parts parsed, in order, and each slide's steps.
#[cfg(test)]
#[derive(Default)]
struct Trace {
    parsed: Mutex<Vec<u32>>,
    /// A part whose parse runs out of memory.
    exhausts: Option<u32>,
    on_parse: Option<Box<dyn Fn(u32) + Send + Sync>>,
    on_slide: Option<Box<dyn Fn(usize, SlideStep) + Send + Sync>>,
}

#[cfg(test)]
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum SlideStep {
    Extracted,
    Recorded,
}

/// An inflated member; its charge on the budget ends with it.
pub(super) struct Member<'b> {
    pub(super) bytes: Vec<u8>,
    budget: &'b MemberBudget,
}

impl Drop for Member<'_> {
    fn drop(&mut self) {
        self.budget.release(self.bytes.capacity());
    }
}

pub(super) fn inflate<'b>(
    zip: &ZipArchive<'_>,
    budget: &'b MemberBudget,
    entry: usize,
) -> Result<Member<'b>> {
    let bytes = zip.read_budgeted(entry, budget, &mut |_| Ok(()))?;
    Ok(Member { bytes, budget })
}

pub(super) fn member_of(zip: &ZipArchive<'_>, uri: &str) -> Option<usize> {
    zip.index_of(uri.strip_prefix('/')?)
}

impl<'a> LeanIndex<'a> {
    /// Reads `[Content_Types].xml` and every `.rels` member reachable from the package, in the
    /// order [`crate::opc::Package`] loads them.
    pub fn new(zip: ZipArchive<'a>) -> Res<LeanIndex<'a>> {
        let budget = MemberBudget::new();
        let types = {
            let entry = member_of(&zip, CONTENT_TYPES_URI)
                .ok_or_else(|| Error::Key(format!("no member '{CONTENT_TYPES_URI}' in package")))?;
            ContentTypeMap::from_xml(&inflate(&zip, &budget, entry)?.bytes)?
        };

        let visited = AtomicUsize::new(0);
        let walked = walk_xml_rels(|partname| {
            if visited.fetch_add(1, Ordering::Relaxed) as u64 >= ZIP_FILECOUNT_LIMIT {
                return Err(Error::Memory);
            }
            let Some(entry) = member_of(&zip, partname.rels_uri().as_str()) else {
                return Ok(Vec::new());
            };
            let member = inflate(&zip, &budget, entry)?;
            relationship_lst(&Document::parse_part(&member.bytes)?)
        });
        let xml_rels = match walked {
            Ok(xml_rels) => xml_rels,
            Err(Error::Memory) if visited.load(Ordering::Relaxed) as u64 > ZIP_FILECOUNT_LIMIT => {
                return Err(FastError::Budget(format!(
                    "the package names more than {ZIP_FILECOUNT_LIMIT} parts"
                )));
            }
            Err(e) => return Err(e.into()),
        };

        let mut parts: Vec<LeanPart> = Vec::new();
        let mut by_name: FxHashMap<PackUri, u32> = FxHashMap::default();
        let mut sources: Vec<usize> = Vec::new();
        let mut interned: FxHashMap<String, Arc<str>> = FxHashMap::default();
        for (i, (partname, _)) in xml_rels.iter().enumerate() {
            let Some(entry) = member_of(&zip, partname.as_str()) else {
                continue;
            };
            if partname.as_str() == PACKAGE_URI {
                continue;
            }
            let content_type = types.get(partname)?;
            let kind = DefaultRegistry.try_class_for(content_type)?;
            let content_type = interned
                .entry(content_type.to_owned())
                .or_insert_with(|| content_type.into())
                .clone();
            by_name.insert(partname.clone(), parts.len() as u32);
            parts.push(LeanPart {
                partname: partname.as_str().to_owned(),
                content_type,
                kind,
                entry,
                stored: zip.entries()[entry].file_size(),
                rels: Rels::new(Vec::new()),
            });
            sources.push(i);
        }
        let find = |name: &PackUri| by_name.get(name).copied();
        for (id, &xi) in sources.iter().enumerate() {
            let (owner, xml) = &xml_rels[xi];
            parts[id].rels = Rels::new(resolve_rels(owner.baseURI(), xml, find)?);
        }
        let root = Rels::new(resolve_rels(PACKAGE_URI, &xml_rels[0].1, find)?);
        let order = first_reference_order(&parts, &root);
        Ok(LeanIndex {
            zip,
            budget,
            parts,
            order,
            root,
            #[cfg(test)]
            trace: Trace::default(),
        })
    }

    fn rels_of(&self, owner: Option<u32>) -> &Rels {
        match owner {
            Some(p) => &self.parts[p as usize].rels,
            None => &self.root,
        }
    }

    /// The tree of an XML part, parsed from its member.
    fn parse(&self, part: u32) -> Result<Document> {
        #[cfg(test)]
        {
            self.trace.parsed.lock().unwrap().push(part);
            if let Some(hook) = &self.trace.on_parse {
                hook(part);
            }
            if self.trace.exhausts == Some(part) {
                return Err(Error::Memory);
            }
        }
        let part = &self.parts[part as usize];
        if !part.kind.is_xml() {
            return Err(Error::Attribute(
                "'Part' object has no attribute '_element'".into(),
            ));
        }
        let member = inflate(&self.zip, &self.budget, part.entry)?;
        Document::parse_part(&member.bytes)
    }

    /// The tree in `cell`, parsed by the first caller while the others wait. A failed parse leaves
    /// the cell empty, so that the next caller parses again.
    fn tree_in<'c>(&self, cell: &'c TreeCell, part: u32) -> Result<&'c Document> {
        if let Some(doc) = cell.tree.get() {
            return Ok(doc);
        }
        let _turn = cell.parsing.lock().unwrap_or_else(PoisonError::into_inner);
        if let Some(doc) = cell.tree.get() {
            return Ok(doc);
        }
        let doc = self.parse(part)?;
        Ok(cell.tree.get_or_init(|| Box::new(doc)))
    }

    /// The parts extraction reads from `slide`, `slide` first: its notes slide and the charts the
    /// slide and that notes slide draw. Links to other slides are not followed.
    fn local_parts(&self, slide: u32) -> Vec<u32> {
        let mut found = vec![slide];
        let mut seen: FxHashSet<u32> = FxHashSet::default();
        seen.insert(slide);
        let mut notes = Vec::new();
        for rel in &self.rels_of(Some(slide)).list {
            let RelTarget::Part(p) = rel.target else {
                continue;
            };
            match self.parts[p as usize].kind {
                PartKind::NotesSlide if seen.insert(p) => {
                    found.push(p);
                    notes.push(p);
                }
                PartKind::Chart if seen.insert(p) => found.push(p),
                _ => {}
            }
        }
        for owner in notes {
            for rel in &self.rels_of(Some(owner)).list {
                if let RelTarget::Part(p) = rel.target
                    && self.parts[p as usize].kind == PartKind::Chart
                    && seen.insert(p)
                {
                    found.push(p);
                }
            }
        }
        found
    }

    /// The deck of this index; `workers` is the most threads extraction may use.
    pub fn extract(&self, strict: bool, workers: usize) -> Res<DeckModel> {
        self.extract_counting(strict, workers).map(|(deck, _)| deck)
    }

    /// [`LeanIndex::extract`] and the number of threads that extracted a slide.
    pub fn extract_counting(&self, strict: bool, workers: usize) -> Res<(DeckModel, usize)> {
        let options = ExtractOptions {
            strict,
            effective: false,
        };
        self.extract_counting_with(options, workers)
    }

    /// [`LeanIndex::extract_counting`] with the options of a parse.
    pub fn extract_counting_with(
        &self,
        options: ExtractOptions,
        workers: usize,
    ) -> Res<(DeckModel, usize)> {
        self.extract_counting_when(options, workers, PARALLEL_MEMBERS, MIN_PARALLEL_BYTES)
    }

    /// The chart frames of every slide ([`super::extract_charts`]) and the number of threads that
    /// read a slide; `workers` is the most threads it may use.
    pub fn extract_charts_counting(&self, workers: usize) -> Res<(Vec<ChartDataModel>, usize)> {
        self.extract_charts_when(workers, PARALLEL_MEMBERS, MIN_PARALLEL_BYTES)
    }

    /// [`LeanIndex::extract`] with the smallest deck (slides, bytes of slide members) that is
    /// extracted on more than one thread.
    #[cfg(test)]
    fn extract_when(
        &self,
        strict: bool,
        workers: usize,
        min_slides: usize,
        min_bytes: u64,
    ) -> Res<DeckModel> {
        let options = ExtractOptions {
            strict,
            effective: false,
        };
        self.extract_counting_when(options, workers, min_slides, min_bytes)
            .map(|(deck, _)| deck)
    }

    fn extract_counting_when(
        &self,
        options: ExtractOptions,
        workers: usize,
        min_slides: usize,
        min_bytes: u64,
    ) -> Res<(DeckModel, usize)> {
        let shared = Shared::new(self);
        let header = Scope::new(self, &shared, Vec::new());
        let strict = options.strict;
        let mut cx = Ctx::new(&header, strict);
        cx.effective = options.effective;
        let (mut deck, list) = deck_header(&mut cx)?;
        let common = Arc::default();

        let refs: Vec<(usize, &SlideRef<u32>)> = list
            .iter()
            .filter_map(|item| match item {
                ListItem::Slide(r) => Some(r),
                ListItem::Diag(_) => None,
            })
            .enumerate()
            .collect();
        let total: u64 = refs
            .iter()
            .map(|(_, r)| self.parts[r.part as usize].stored)
            .sum();
        let workers = if total < min_bytes { 1 } else { workers };
        let failed = AtomicUsize::new(usize::MAX);
        let mut done = map_largest_first_with_state(
            &refs,
            workers,
            min_slides,
            |(_, r)| self.parts[r.part as usize].stored as usize,
            || Carry::sharing(&common),
            |carry, &(at, r)| -> Option<(ThreadId, Res<SlideDone>)> {
                if at > failed.load(Ordering::Relaxed) {
                    return None;
                }
                let scope = Scope::new(self, &shared, self.local_parts(r.part));
                let mut slide_cx = Ctx::resume(&scope, strict, carry);
                slide_cx.effective = options.effective;
                let slide = slide_cx.slide(r);
                let diags = slide_cx.suspend(carry);
                #[cfg(test)]
                if let Some(hook) = &self.trace.on_slide {
                    hook(at, SlideStep::Extracted);
                }
                if slide.is_err() {
                    failed.fetch_min(at, Ordering::Relaxed);
                }
                #[cfg(test)]
                if let Some(hook) = &self.trace.on_slide {
                    hook(at, SlideStep::Recorded);
                }
                Some((thread::current().id(), slide.map(|slide| (slide, diags))))
            },
        )
        .into_iter();

        let mut threads: FxHashSet<ThreadId> = FxHashSet::default();
        for item in list {
            match item {
                ListItem::Diag(d) => cx.replay(d)?,
                ListItem::Slide(_) => {
                    let result = done
                        .next()
                        .flatten()
                        .expect("slides before the first error");
                    let (thread, result) = result;
                    threads.insert(thread);
                    let (slide, diags) = result?;
                    deck.slides.push(slide);
                    cx.diags.extend(diags);
                }
            }
        }
        deck.diagnostics = cx.diags;
        Ok((deck, threads.len()))
    }

    fn extract_charts_when(
        &self,
        workers: usize,
        min_slides: usize,
        min_bytes: u64,
    ) -> Res<(Vec<ChartDataModel>, usize)> {
        let shared = Shared(self.parts.iter().map(|_| TreeCell::default()).collect());
        let header = Scope::new(self, &shared, Vec::new());
        let main = presentation_part(&header)?;
        let mut cx = Ctx::new(&header, false);
        cx.partname = Some(header.part_name(main));
        let slides = chart_slides(&mut cx, main)?;
        let common = Arc::default();
        let refs: Vec<(usize, &SlideRef<u32>)> = slides.iter().enumerate().collect();
        let total: u64 = refs
            .iter()
            .map(|(_, r)| self.parts[r.part as usize].stored)
            .sum();
        let workers = if total < min_bytes { 1 } else { workers };
        let failed = AtomicUsize::new(usize::MAX);
        let mut done = map_largest_first_with_state(
            &refs,
            workers,
            min_slides,
            |(_, r)| self.parts[r.part as usize].stored as usize,
            || Carry::sharing(&common),
            |carry, &(at, r)| -> Option<(ThreadId, Res<Vec<ChartDataModel>>)> {
                if at > failed.load(Ordering::Relaxed) {
                    return None;
                }
                let scope = Scope::new(self, &shared, self.local_parts(r.part));
                let mut slide_cx = Ctx::resume(&scope, false, carry);
                slide_cx.export = true;
                let mut charts = Vec::new();
                let read = slide_cx.slide_charts(r, &mut charts).map(|()| charts);
                slide_cx.suspend(carry);
                if read.is_err() {
                    failed.fetch_min(at, Ordering::Relaxed);
                }
                Some((thread::current().id(), read))
            },
        )
        .into_iter();

        let mut threads: FxHashSet<ThreadId> = FxHashSet::default();
        let mut out = Vec::new();
        for _ in &refs {
            let (thread, read) = done
                .next()
                .flatten()
                .expect("slides before the first error");
            threads.insert(thread);
            out.extend(read?);
        }
        Ok((out, threads.len()))
    }
}

/// `Package::iter_parts` over the lean relationships.
fn first_reference_order(parts: &[LeanPart], root: &Rels) -> Vec<u32> {
    let mut order = Vec::new();
    let mut visited: FxHashSet<u32> = FxHashSet::default();
    let mut stack: Vec<(Option<u32>, usize)> = vec![(None, 0)];
    while let Some((owner, i)) = stack.pop() {
        let rels = match owner {
            Some(p) => &parts[p as usize].rels,
            None => root,
        };
        let Some(rel) = rels.list.get(i) else {
            continue;
        };
        stack.push((owner, i + 1));
        if let RelTarget::Part(p) = rel.target
            && visited.insert(p)
        {
            order.push(p);
            stack.push((Some(p), 0));
        }
    }
    order
}

/// [`read`] on archive bytes, forced onto `workers` threads however small the deck.
#[cfg(test)]
pub(super) fn read_with(bytes: &[u8], strict: bool, workers: usize) -> Res<DeckModel> {
    LeanIndex::new(ZipArchive::new(bytes)?)?.extract_when(strict, workers, 2, 0)
}

/// [`LeanIndex::extract_charts_counting`] on archive bytes, forced onto `workers` threads however
/// small the deck.
#[cfg(test)]
pub(super) fn read_charts_with(bytes: &[u8], workers: usize) -> Res<(Vec<ChartDataModel>, usize)> {
    LeanIndex::new(ZipArchive::new(bytes)?)?.extract_charts_when(workers, 2, 0)
}

/// [`read_with`] with the options of a parse.
#[cfg(test)]
pub(super) fn read_options_with(
    bytes: &[u8],
    options: ExtractOptions,
    workers: usize,
) -> Res<DeckModel> {
    LeanIndex::new(ZipArchive::new(bytes)?)?
        .extract_counting_when(options, workers, 2, 0)
        .map(|(deck, _)| deck)
}

/// Parses `zip` and extracts its deck.
pub fn read(zip: ZipArchive<'_>, strict: bool, workers: usize) -> Res<DeckModel> {
    LeanIndex::new(zip)?.extract(strict, workers)
}

/// Trees of the parts every slide may reach (presentation, layouts, masters, theme, core
/// properties), parsed once per parse by whichever worker asks first.
pub(super) struct Shared(Vec<TreeCell>);

impl Shared {
    pub(super) fn new(index: &LeanIndex<'_>) -> Shared {
        Shared(index.parts.iter().map(|_| TreeCell::default()).collect())
    }
}

#[derive(Default)]
pub(super) struct TreeCell {
    tree: OnceLock<Box<Document>>,
    parsing: Mutex<()>,
}

/// The package as one slide sees it: slide-scoped trees are its own and die with it.
pub(super) struct Scope<'l, 'a> {
    lean: &'l LeanIndex<'a>,
    shared: &'l Shared,
    local_ids: Vec<u32>,
    local: Vec<TreeCell>,
}

impl<'l, 'a> Scope<'l, 'a> {
    pub(super) fn new(lean: &'l LeanIndex<'a>, shared: &'l Shared, local_ids: Vec<u32>) -> Self {
        let local = local_ids.iter().map(|_| TreeCell::default()).collect();
        Scope {
            lean,
            shared,
            local_ids,
            local,
        }
    }
}

impl Source for Scope<'_, '_> {
    type Part = u32;

    fn part_ids(&self) -> Vec<u32> {
        self.lean.order.clone()
    }

    fn rel_infos(&self, owner: Option<u32>) -> Vec<RelInfo<u32>> {
        self.lean.rels_of(owner).list.clone()
    }

    fn related_by_type(&self, owner: Option<u32>, reltype: &str) -> Result<u32> {
        let mut found = self
            .lean
            .rels_of(owner)
            .list
            .iter()
            .filter(|r| r.reltype == reltype);
        let Some(first) = found.next() else {
            return Err(Error::Key(format!(
                "no relationship of type '{reltype}' in collection"
            )));
        };
        if found.next().is_some() {
            return Err(Error::Value(format!(
                "multiple relationships of type '{reltype}' in collection"
            )));
        }
        match first.target {
            RelTarget::Part(p) => Ok(p),
            RelTarget::External(_) => Err(Error::Value(
                "`.target_part` property on _Relationship is undefined when target-mode is \
                 external"
                    .into(),
            )),
        }
    }

    fn lookup(&self, owner: u32, rid: &str) -> Lookup<u32> {
        match self.lean.rels_of(Some(owner)).get(rid).map(|r| &r.target) {
            Some(RelTarget::Part(p)) => Lookup::Part(*p),
            Some(RelTarget::External(url)) => Lookup::External(url.clone()),
            None => Lookup::Missing,
        }
    }

    fn has_rel_type(&self, owner: u32, reltype: &str) -> bool {
        self.lean
            .rels_of(Some(owner))
            .list
            .iter()
            .any(|r| r.reltype == reltype)
    }

    fn part_name(&self, part: u32) -> String {
        self.lean.parts[part as usize].partname.clone()
    }

    fn part_content_type(&self, part: u32) -> Option<String> {
        Some(self.lean.parts[part as usize].content_type.to_string())
    }

    fn part_tree(&self, part: u32) -> Result<&Document> {
        let cell = match self.local_ids.iter().position(|&p| p == part) {
            Some(i) => &self.local[i],
            None => &self.shared.0[part as usize],
        };
        self.lean.tree_in(cell, part)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fast::ctx::Common;
    use crate::fast::tests::{builder, slide};
    use crate::opc::Package;
    use crate::opc::constants::ct;

    fn assert_sync<T: Sync>() {}

    fn index_of(bytes: &[u8]) -> LeanIndex<'_> {
        LeanIndex::new(ZipArchive::new(bytes).unwrap()).unwrap()
    }

    /// How often the tree of the part named `partname` was built.
    fn parses(index: &LeanIndex<'_>, partname: &str) -> usize {
        let id = index
            .parts
            .iter()
            .position(|p| p.partname == partname)
            .unwrap_or_else(|| panic!("no part {partname}")) as u32;
        index
            .trace
            .parsed
            .lock()
            .unwrap()
            .iter()
            .filter(|&&p| p == id)
            .count()
    }

    #[test]
    fn the_shared_pieces_cross_threads() {
        assert_sync::<Document>();
        assert_sync::<ZipArchive<'static>>();
        assert_sync::<LeanIndex<'static>>();
    }

    /// Sets the 4-byte field `at` bytes into the central directory record of member `name`.
    fn patch_central(bytes: &mut [u8], name: &str, at: usize, value: u32) {
        let mut pos = 0;
        while let Some(found) = bytes[pos..].windows(4).position(|w| w == b"PK\x01\x02") {
            let rec = pos + found;
            let name_len = u16::from_le_bytes([bytes[rec + 28], bytes[rec + 29]]) as usize;
            if &bytes[rec + 46..rec + 46 + name_len] == name.as_bytes() {
                bytes[rec + at..rec + at + 4].copy_from_slice(&value.to_le_bytes());
                return;
            }
            pos = rec + 4;
        }
        panic!("no central directory record for {name}");
    }

    const CRC_AT: usize = 16;
    const SIZE_AT: usize = 24;

    fn media_deck() -> crate::fast::tests::Builder {
        builder()
            .slide(slide("").rel("rIdV", "video", "../media/movie1.mp4"))
            .part("ppt/media/movie1.mp4", "video/mp4", "not really a movie")
    }

    #[test]
    fn a_member_that_is_never_needed_is_never_inflated() {
        let b = media_deck();
        let mut bytes = b.bytes();
        let clean = b.parse();
        patch_central(&mut bytes, "ppt/media/movie1.mp4", CRC_AT, 0xdead_beef);
        assert!(Package::open(&bytes).is_err(), "Package reads every member");
        for workers in [1, 4] {
            let lean = read_with(&bytes, false, workers).unwrap();
            assert_eq!(lean, clean);
        }
        assert!(
            clean
                .parts
                .iter()
                .any(|p| p.partname == "/ppt/media/movie1.mp4")
        );
    }

    #[test]
    fn a_corrupt_part_the_parse_never_reads_does_not_fail_it() {
        let b = builder()
            .slide(slide("").rel("rIdN", "notesMaster", "../notesMasters/notesMaster1.xml"))
            .part(
                "ppt/notesMasters/notesMaster1.xml",
                ct::PML_NOTES_MASTER,
                "<p:notesMaster",
            );
        let bytes = b.bytes();
        assert!(Package::open(&bytes).is_err());
        for workers in [1, 4] {
            let lean = read_with(&bytes, false, workers).unwrap();
            assert!(
                lean.parts
                    .iter()
                    .any(|p| p.partname == "/ppt/notesMasters/notesMaster1.xml")
            );
        }
    }

    #[test]
    fn a_corrupt_slide_fails_the_parse() {
        let mut bytes = builder().slide(slide("")).bytes();
        patch_central(&mut bytes, "ppt/slides/slide1.xml", CRC_AT, 1);
        for workers in [1, 4] {
            assert!(read_with(&bytes, false, workers).is_err());
        }
    }

    #[test]
    fn a_declared_size_is_only_a_scheduling_weight() {
        let b = builder().slide(slide(""));
        let mut bytes = b.bytes();
        patch_central(&mut bytes, "ppt/slides/slide1.xml", SIZE_AT, 300 << 20);
        assert_eq!(read_with(&bytes, false, 1).unwrap(), b.parse());
    }

    #[test]
    fn more_parts_than_a_zip_directory_holds_is_a_budget_error() {
        let mut b = builder().slide(slide(""));
        let mut rels = String::new();
        for n in 0..ZIP_FILECOUNT_LIMIT + 1 {
            rels.push_str(&format!(
                "<Relationship Id=\"r{n}\" Type=\"http://x/y\" Target=\"gone/{n}.xml\"/>"
            ));
        }
        b.package_rels = rels;
        let err = read_with(&b.bytes(), false, 1).unwrap_err();
        assert!(matches!(err, FastError::Budget(_)), "{err:?}");
    }

    #[test]
    fn a_relationship_cycle_ends_and_reads_like_package() {
        let b = builder()
            .slide(slide("").rel("rIdS", "slide", "slide2.xml"))
            .slide(slide("").rel("rIdS", "slide", "slide1.xml"));
        assert_eq!(b.parse().parts.len(), 5);
    }

    #[test]
    fn a_repeated_rid_keeps_the_place_of_the_first_and_the_target_of_the_last() {
        let b = builder().slide(
            slide("")
                .external("rIdX", "hyperlink", "https://example.test/a")
                .external("rIdY", "hyperlink", "https://example.test/b")
                .external("rIdX", "hyperlink", "https://example.test/c"),
        );
        let deck = b.parse();
        let rels = &deck.parts[deck.slides[0].part_index.unwrap()].relationships;
        let ids: Vec<_> = rels.iter().map(|r| r.r_id.as_str()).collect();
        assert_eq!(ids, ["rIdL", "rIdX", "rIdY"]);
        assert_eq!(rels[1].target, "https://example.test/c");
    }

    #[test]
    fn a_relationship_to_a_missing_member_is_left_out() {
        let b = builder().slide(slide("").rel("rIdG", "image", "../media/gone.png"));
        let deck = b.parse();
        let rels = &deck.parts[deck.slides[0].part_index.unwrap()].relationships;
        assert!(rels.iter().all(|r| r.r_id != "rIdG"));
    }

    #[test]
    fn a_relationship_without_a_target_fails_both_readers_alike() {
        let mut b = builder().slide(slide(""));
        b.package_rels = "<Relationship Id=\"rIdZ\" Type=\"http://x/y\"/>".to_owned();
        let bytes = b.bytes();
        let package = Package::open(&bytes)
            .err()
            .expect("package refuses")
            .to_string();
        let lean = read_with(&bytes, false, 1).unwrap_err().to_string();
        assert_eq!(lean, package);
    }

    const BAD_SHAPE: &str = "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"s\"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x=\"1\" y=\"1\"/><a:ext cx=\"w\" cy=\"1\"/></a:xfrm></p:spPr></p:sp>";

    fn deck_with_bad_slides(slides: usize, bad: &[usize]) -> crate::fast::tests::Builder {
        let mut b = builder();
        for n in 0..slides {
            b = b.slide(slide(if bad.contains(&n) { BAD_SHAPE } else { "" }));
        }
        b
    }

    /// What `force_reversed_completion` saw: the slides in the order their results were recorded
    /// and the threads that ran them.
    struct Seen {
        recorded: Mutex<Vec<usize>>,
        recorded_one: std::sync::Condvar,
        threads: Mutex<FxHashSet<std::thread::ThreadId>>,
    }

    /// Makes slide `low` wait, after it is extracted, until slide `high` has been recorded, so
    /// that `high` completes first whatever the schedule. A serial run cannot get past the wait.
    fn force_reversed_completion(index: &mut LeanIndex<'_>, low: usize, high: usize) -> Arc<Seen> {
        let seen = Arc::new(Seen {
            recorded: Mutex::default(),
            recorded_one: std::sync::Condvar::new(),
            threads: Mutex::default(),
        });
        let hook = Arc::clone(&seen);
        index.trace.on_slide = Some(Box::new(move |at, step| {
            hook.threads
                .lock()
                .unwrap()
                .insert(std::thread::current().id());
            match step {
                SlideStep::Extracted if at == low => {
                    let waited = hook
                        .recorded_one
                        .wait_timeout_while(
                            hook.recorded.lock().unwrap(),
                            std::time::Duration::from_secs(10),
                            |recorded| !recorded.contains(&high),
                        )
                        .unwrap();
                    assert!(
                        !waited.1.timed_out(),
                        "slide {high} never finished while slide {low} waited for it"
                    );
                }
                SlideStep::Recorded => {
                    hook.recorded.lock().unwrap().push(at);
                    hook.recorded_one.notify_all();
                }
                SlideStep::Extracted => {}
            }
        }));
        seen
    }

    fn completed_before(seen: &Seen, first: usize, second: usize) -> bool {
        let recorded = seen.recorded.lock().unwrap();
        let at = |n| recorded.iter().position(|&r| r == n).unwrap();
        at(first) < at(second)
    }

    #[test]
    fn strict_mode_reports_the_lowest_slide_when_a_later_one_finishes_first() {
        let b = deck_with_bad_slides(8, &[3, 6]);
        assert!(matches!(b.parse_err(true), FastError::Strict(_)));
        let bytes = b.bytes();
        let mut index = index_of(&bytes);
        let seen = force_reversed_completion(&mut index, 3, 6);
        match index.extract_when(true, 4, 2, 0) {
            Err(FastError::Strict(d)) => {
                assert_eq!(d.partname.as_deref(), Some("/ppt/slides/slide4.xml"))
            }
            other => panic!("{other:?}"),
        }
        assert!(completed_before(&seen, 6, 3));
        assert!(seen.threads.lock().unwrap().len() > 1, "ran on one thread");
    }

    #[test]
    fn diagnostics_stay_in_slide_order_when_a_later_slide_finishes_first() {
        let b = deck_with_bad_slides(8, &[3, 6]);
        let bytes = b.bytes();
        let mut index = index_of(&bytes);
        let seen = force_reversed_completion(&mut index, 3, 6);
        let deck = index.extract_when(false, 4, 2, 0).unwrap();
        assert!(completed_before(&seen, 6, 3));
        assert!(seen.threads.lock().unwrap().len() > 1, "ran on one thread");
        let diags: Vec<_> = deck.diagnostics.iter().map(|d| d.slide_index).collect();
        assert_eq!(diags, [Some(3), Some(6)]);
        assert_eq!(deck, b.parse());
    }

    #[test]
    fn a_chart_two_slides_share_is_read_for_each() {
        let chart = "<c:chartSpace xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"><c:chart><c:plotArea><c:barChart><c:ser><c:idx val=\"0\"/><c:order val=\"0\"/></c:ser></c:barChart></c:plotArea></c:chart></c:chartSpace>";
        let frame = "<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id=\"2\" name=\"C\"/><p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"1\" cy=\"1\"/></p:xfrm><a:graphic><a:graphicData uri=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"><c:chart r:id=\"rIdC\"/></a:graphicData></a:graphic></p:graphicFrame>";
        let b = builder()
            .slide(slide(frame).rel("rIdC", "chart", "../charts/chart1.xml"))
            .slide(slide(frame).rel("rIdC", "chart", "../charts/chart1.xml"))
            .part("ppt/charts/chart1.xml", ct::DML_CHART, chart);
        let deck = b.parse();
        assert!(deck.slides.iter().all(|s| s.shapes[0].chart.is_some()));

        let bytes = b.bytes();
        for workers in [1, 4] {
            let index = index_of(&bytes);
            index.extract_when(false, workers, 2, 0).unwrap();
            assert_eq!(parses(&index, "/ppt/charts/chart1.xml"), 2, "{workers}");
            assert_eq!(
                parses(&index, "/ppt/slideLayouts/slideLayout1.xml"),
                1,
                "{workers}"
            );
        }
    }

    fn linked_deck(slides: usize) -> crate::fast::tests::Builder {
        let mut b = builder();
        for i in 0..slides {
            let next = format!("slide{}.xml", (i + 1) % slides + 1);
            b = b.slide(slide("").rel("rIdS", "slide", &next));
        }
        b
    }

    fn id_of(index: &LeanIndex<'_>, partname: &str) -> u32 {
        index
            .parts
            .iter()
            .position(|p| p.partname == partname)
            .unwrap_or_else(|| panic!("no part {partname}")) as u32
    }

    #[test]
    fn workers_that_reach_a_shared_part_together_parse_it_once() {
        let mut b = builder();
        for _ in 0..16 {
            b = b.slide(slide(""));
        }
        let bytes = b.bytes();
        let layout = "/ppt/slideLayouts/slideLayout1.xml";
        let mut index = index_of(&bytes);
        let id = id_of(&index, layout);
        index.trace.on_parse = Some(Box::new(move |part| {
            if part == id {
                std::thread::sleep(std::time::Duration::from_millis(150));
            }
        }));
        let (deck, threads) = index
            .extract_counting_when(ExtractOptions::default(), 4, 2, 0)
            .unwrap();
        assert!(threads > 1, "ran on one thread");
        assert_eq!(parses(&index, layout), 1);
        assert_eq!(deck, b.parse());
    }

    #[test]
    fn every_worker_takes_after_one_summary_of_each_style_source() {
        let marker =
            |tag: &str, letter: &str| format!("<a:{tag}><a:buChar char=\"{letter}\"/></a:{tag}>");
        let shape = |ph: &str, paragraphs: &str| {
            format!(
                "<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"s\"/><p:cNvSpPr/><p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/>{paragraphs}</p:txBody></p:sp>"
            )
        };
        let mut b = builder();
        b.layout_shapes = shape(
            "<p:ph idx=\"1\"/>",
            &format!("<a:lstStyle>{}</a:lstStyle><a:p/>", marker("lvl1pPr", "L")),
        );
        b.master_children = format!(
            "<p:txStyles><p:bodyStyle>{}</p:bodyStyle></p:txStyles>",
            marker("lvl2pPr", "B")
        );
        b.presentation_children = format!(
            "<p:defaultTextStyle>{}</p:defaultTextStyle>",
            marker("lvl1pPr", "D")
        );
        for _ in 0..16 {
            let placeholder = shape("<p:ph idx=\"1\"/>", "<a:p/><a:p><a:pPr lvl=\"1\"/></a:p>");
            b = b.slide(slide(&(placeholder + &shape("", "<a:p/>"))));
        }
        let bytes = b.bytes();
        let mut index = index_of(&bytes);
        let id = id_of(&index, "/ppt/slideLayouts/slideLayout1.xml");
        index.trace.on_parse = Some(Box::new(move |part| {
            if part == id {
                std::thread::sleep(std::time::Duration::from_millis(150));
            }
        }));
        let (deck, threads) = index
            .extract_counting_when(ExtractOptions::default(), 4, 2, 0)
            .unwrap();
        assert!(threads > 1, "ran on one thread");
        let bullets = |slide: &crate::fast::model::SlideModel| {
            let frames = slide.shapes.iter().filter_map(|s| s.text_frame.as_ref());
            frames
                .flat_map(|f| &f.paragraphs)
                .map(|p| p.bullet.clone().expect("a bullet"))
                .collect::<Vec<_>>()
        };
        let first = bullets(&deck.slides[0]);
        assert_eq!(first.len(), 3);
        for slide in &deck.slides[1..] {
            for (one, other) in first.iter().zip(bullets(slide)) {
                assert!(std::sync::Arc::ptr_eq(one, &other), "{one:?} built twice");
            }
        }
    }

    #[test]
    fn an_unreadable_master_is_read_once_and_noted_alike_by_any_number_of_workers() {
        let mut b = builder();
        b.master_shapes = "<p:sp>".to_owned();
        for _ in 0..16 {
            b = b.slide(slide("<p:sp><p:nvSpPr><p:cNvPr id=\"2\" name=\"s\"/><p:cNvSpPr/><p:nvPr><p:ph idx=\"1\"/></p:nvPr></p:nvSpPr><p:spPr><a:xfrm><a:off x=\"1\" y=\"1\"/><a:ext cx=\"1\" cy=\"1\"/></a:xfrm></p:spPr><p:txBody><a:bodyPr/><a:p/></p:txBody></p:sp>"));
        }
        let bytes = b.bytes();
        let master = "/ppt/slideMasters/slideMaster1.xml";
        let mut index = index_of(&bytes);
        let id = id_of(&index, master);
        index.trace.on_parse = Some(Box::new(move |part| {
            if part == id {
                std::thread::sleep(std::time::Duration::from_millis(150));
            }
        }));
        let (deck, threads) = index
            .extract_counting_when(ExtractOptions::default(), 4, 2, 0)
            .unwrap();
        assert!(threads > 1, "ran on one thread");
        assert_eq!(parses(&index, master), 1);
        assert_eq!(deck.diagnostics.len(), 16);
        let (serial, _) = index_of(&bytes)
            .extract_counting_when(ExtractOptions::default(), 1, 2, 0)
            .unwrap();
        assert_eq!(deck, serial);
    }

    /// `ask` on four threads sharing one parse's records, with the first read of `slow` held
    /// long enough for all four to arrive.
    fn on_four_workers<T: Send>(
        index: &mut LeanIndex<'_>,
        slow: &str,
        ask: impl Fn(&mut Ctx<'_, Scope<'_, '_>>, u32) -> T + Sync,
    ) -> (Vec<T>, Arc<Common<u32>>) {
        let held = id_of(index, slow);
        index.trace.on_parse = Some(Box::new(move |part| {
            if part == held {
                std::thread::sleep(std::time::Duration::from_millis(150));
            }
        }));
        let index = &*index;
        let shared = Shared::new(index);
        let common: Arc<Common<u32>> = Arc::default();
        let slide = id_of(index, "/ppt/slides/slide1.xml");
        let answers = std::thread::scope(|threads| {
            let workers: Vec<_> = (0..4)
                .map(|_| {
                    threads.spawn(|| {
                        let scope = Scope::new(index, &shared, index.local_parts(slide));
                        let mut carry = Carry::sharing(&common);
                        let mut cx = Ctx::resume(&scope, false, &mut carry);
                        ask(&mut cx, slide)
                    })
                })
                .collect();
            workers.into_iter().map(|w| w.join().unwrap()).collect()
        });
        (answers, common)
    }

    #[test]
    fn the_default_text_style_is_built_once_by_any_number_of_workers() {
        let mut b = builder().slide(slide(""));
        b.presentation_children =
            "<p:defaultTextStyle><a:lvl1pPr><a:buChar char=\"D\"/></a:lvl1pPr></p:defaultTextStyle>"
                .to_owned();
        let bytes = b.bytes();
        let mut index = index_of(&bytes);
        let (answers, common) = on_four_workers(&mut index, "/ppt/presentation.xml", |cx, _| {
            cx.default_text_style().is_ok()
        });
        assert_eq!(answers, [true; 4]);
        let built = common.default_text_styles_built.load(Ordering::Relaxed);
        assert_eq!(built, 1);
    }

    #[test]
    fn a_style_source_that_runs_out_of_memory_fails_every_worker() {
        let bytes = builder().slide(slide("")).bytes();
        let master = "/ppt/slideMasters/slideMaster1.xml";
        let mut index = index_of(&bytes);
        index.trace.exhausts = Some(id_of(&index, master));
        let (answers, _) = on_four_workers(&mut index, master, |cx, slide| {
            match cx.style_inheritance(slide) {
                Err(FastError::Core(Error::Memory)) => "out of memory",
                Err(_) => "another error",
                Ok(_) => "no error",
            }
        });
        assert_eq!(answers, ["out of memory"; 4]);
    }

    #[test]
    fn a_slide_scope_does_not_follow_links_to_other_slides() {
        let mut sizes = Vec::new();
        for slides in [4, 16, 64, 256] {
            let bytes = linked_deck(slides).bytes();
            let index = index_of(&bytes);
            let first = id_of(&index, "/ppt/slides/slide1.xml");
            sizes.push(index.local_parts(first).len());
            let total: usize = (1..=slides)
                .map(|n| index.local_parts(id_of(&index, &format!("/ppt/slides/slide{n}.xml"))))
                .map(|scope| scope.len())
                .sum();
            assert_eq!(total, slides, "one part per slide scope, {slides} slides");
        }
        assert_eq!(sizes, [1, 1, 1, 1]);
    }

    #[test]
    fn a_slide_scope_holds_its_notes_slide_and_charts() {
        let chart =
            "<c:chartSpace xmlns:c=\"http://schemas.openxmlformats.org/drawingml/2006/chart\"/>";
        let notes = format!(
            "<p:notes {}><p:cSld><p:spTree/></p:cSld></p:notes>",
            crate::fast::tests::NS
        );
        let b = builder()
            .slide(
                slide("")
                    .rel("rIdN", "notesSlide", "../notesSlides/notesSlide1.xml")
                    .rel("rIdC", "chart", "../charts/chart1.xml")
                    .rel("rIdS", "slide", "slide2.xml"),
            )
            .slide(slide(""))
            .part(
                "ppt/notesSlides/notesSlide1.xml",
                ct::PML_NOTES_SLIDE,
                &notes,
            )
            .part("ppt/charts/chart1.xml", ct::DML_CHART, chart);
        let bytes = b.bytes();
        let index = index_of(&bytes);
        let first = id_of(&index, "/ppt/slides/slide1.xml");
        let mut scope = index.local_parts(first);
        assert_eq!(scope[0], first);
        scope.sort_unstable();
        let mut expected = vec![
            first,
            id_of(&index, "/ppt/notesSlides/notesSlide1.xml"),
            id_of(&index, "/ppt/charts/chart1.xml"),
        ];
        expected.sort_unstable();
        assert_eq!(scope, expected);
    }

    #[test]
    fn a_zip_without_content_types_fails_both_readers_alike() {
        let mut w = crate::opc::zipio::ZipWriter::new(Vec::new());
        w.add(&crate::opc::zipio::Deflated::new("a.txt", b"x"))
            .unwrap();
        let bytes = w.finish().unwrap();
        let package = Package::open(&bytes)
            .err()
            .expect("package refuses")
            .to_string();
        let lean = read_with(&bytes, false, 1).unwrap_err().to_string();
        assert_eq!(lean, package);
    }

    #[test]
    fn the_lean_reader_never_opens_a_package() {
        let source = include_str!("lean.rs");
        let (head, _) = source.split_once("#[cfg(test)]\nmod tests").unwrap();
        assert!(!head.contains(concat!("Package", "::open")));
        assert!(!head.contains(concat!("Package", "::new")));
    }
}
