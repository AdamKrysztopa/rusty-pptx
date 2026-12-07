//! Select, split and merge the slides of decks into new decks, through the ZIP passthrough
//! writer. Each operation reads the packages as graphs, picks the parts that stay, names and
//! numbers them, and writes unchanged payloads as they are. Python-pptx has no equivalent.

mod equivalence;
mod index;
mod xmledit;

use std::collections::VecDeque;
use std::fmt;
use std::io::Write;

use rustc_hash::{FxHashMap, FxHashSet};

use self::index::{Index, Target};
use self::xmledit::{Edit, PresentationEdit, PresentationLists};
use crate::error::Error;
use crate::opc::constants::{ct, rt};
use crate::opc::content_types::xml_for;
use crate::opc::oxml::{RelItem, rels_xml};
use crate::opc::packuri::PackUri;
use crate::opc::zipio::ZipArchive;
use crate::opc::zipio::passthrough::{WriteMember, write};

const FIRST_SLIDE_ID: u64 = 256;
const MAX_SLIDE_ID: u64 = (1 << 31) - 1;
const FIRST_MASTER_ID: u64 = 1 << 31;
const MAX_MASTER_ID: u64 = u32::MAX as u64;
/// The most the edited parts of one output may hold at once.
const MAX_EDIT_BYTES: usize = 256 << 20;
/// The most the members of one output may hold uncompressed.
const MAX_OUTPUT_BYTES: u64 = 4 << 30;

const MODERN_COMMENTS: &str = "application/vnd.ms-powerpoint.comments+xml";
const MODERN_AUTHORS: &str = "application/vnd.ms-powerpoint.authors+xml";

#[derive(Debug)]
pub enum SlideError {
    /// The package is not usable, or a limit is exceeded.
    Parse(String),
    /// The operation does not support what it was asked to do.
    Value(String),
    Index(String),
    Os(std::io::Error),
}

impl fmt::Display for SlideError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            SlideError::Parse(m) | SlideError::Value(m) | SlideError::Index(m) => f.write_str(m),
            SlideError::Os(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for SlideError {}

impl From<Error> for SlideError {
    fn from(e: Error) -> SlideError {
        match e {
            Error::Io(e) => SlideError::Os(e),
            Error::Memory => SlideError::Parse("a package member is over the memory limit".into()),
            other => SlideError::Parse(other.to_string()),
        }
    }
}

/// A relationship removed because it named a slide the output does not hold.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LinkDrop {
    /// The ordinal of the source deck.
    pub source: usize,
    /// The stored partname of the part that held the relationship.
    pub owner: String,
    pub rid: String,
    /// The stored partname of the slide it named.
    pub target: String,
}

#[derive(Debug)]
pub struct SelectOutcome {
    pub slide_ids: Vec<u64>,
    pub dropped_links: Vec<LinkDrop>,
    pub omitted_metadata: Vec<&'static str>,
}

#[derive(Debug)]
pub struct MergeOutcome {
    pub source_slide_counts: Vec<usize>,
    pub slide_count: usize,
    pub masters_reused: usize,
    pub layouts_reused: usize,
    pub dropped_links: Vec<LinkDrop>,
    pub omitted_metadata: Vec<&'static str>,
}

struct ListEntry {
    part: usize,
    id: String,
    rid: String,
}

/// What the operations need of a deck: its presentation, and the slides and masters it lists.
struct Info {
    pres: usize,
    lists: PresentationLists,
    slides: Vec<ListEntry>,
    masters: Vec<ListEntry>,
}

impl Info {
    fn read(index: &Index<'_>) -> Result<Info, SlideError> {
        let pres = index.root_part(rt::OFFICE_DOCUMENT)?;
        if index.parts[pres].ctype != ct::PML_PRESENTATION_MAIN {
            return Err(SlideError::Parse(format!(
                "the presentation part has the unsupported content type {}",
                index.parts[pres].ctype
            )));
        }
        let lists = xmledit::read_presentation(&index.inflate(pres)?.bytes)?;
        let entries = |items: &[xmledit::ListItem],
                       ctype: &str,
                       what: &str|
         -> Result<Vec<ListEntry>, SlideError> {
            let mut seen = FxHashSet::default();
            let mut out = Vec::with_capacity(items.len());
            for item in items {
                let part = index.rel_target(pres, &item.rid).ok_or_else(|| {
                    SlideError::Parse(format!("{what} {} names no part", item.rid))
                })?;
                if index.parts[part].ctype != ctype {
                    return Err(SlideError::Parse(format!(
                        "{what} {} names a part of the type {}",
                        item.rid, index.parts[part].ctype
                    )));
                }
                if !seen.insert(part) {
                    return Err(SlideError::Parse(format!(
                        "the presentation lists {} twice",
                        index.name(part)
                    )));
                }
                let id = item
                    .id
                    .clone()
                    .filter(|id| id.parse::<u64>().is_ok())
                    .ok_or_else(|| SlideError::Parse(format!("{what} {} has no id", item.rid)))?;
                out.push(ListEntry {
                    part,
                    id,
                    rid: item.rid.clone(),
                });
            }
            Ok(out)
        };
        let slides = entries(&lists.slides, ct::PML_SLIDE, "the slide list entry")?;
        let masters = entries(
            &lists.masters,
            ct::PML_SLIDE_MASTER,
            "the master list entry",
        )?;
        Ok(Info {
            pres,
            lists,
            slides,
            masters,
        })
    }
}

/// A source deck opened for selecting and splitting.
pub struct SlideSet<'a> {
    index: Index<'a>,
    info: Info,
}

impl<'a> SlideSet<'a> {
    pub fn open(zip: &'a ZipArchive<'a>) -> Result<SlideSet<'a>, SlideError> {
        let index = Index::new(zip)?;
        let info = Info::read(&index)?;
        Ok(SlideSet { index, info })
    }

    pub fn slide_count(&self) -> usize {
        self.info.slides.len()
    }

    /// Whether `indices` name distinct slides of the deck.
    pub fn check_indices(&self, indices: &[usize]) -> Result<(), SlideError> {
        let count = self.info.slides.len();
        let mut seen = FxHashSet::default();
        for &at in indices {
            if at >= count {
                return Err(SlideError::Index(format!(
                    "slide index {at} is out of range for a deck of {count} slides"
                )));
            }
            if !seen.insert(at) {
                return Err(SlideError::Value(format!(
                    "slide index {at} is selected twice"
                )));
            }
        }
        Ok(())
    }

    /// Write the slides at `indices`, in that order, as a deck.
    pub fn select<W: Write>(
        &self,
        indices: &[usize],
        sink: W,
    ) -> Result<(W, SelectOutcome), SlideError> {
        self.check_indices(indices)?;
        let src = Src {
            index: &self.index,
            info: &self.info,
            label: "the source deck".to_owned(),
            selection: indices.to_vec(),
        };
        let (sink, done) = assemble(vec![src], false, sink)?;
        Ok((
            sink,
            SelectOutcome {
                slide_ids: done.slide_ids,
                dropped_links: done.drops,
                omitted_metadata: done.omitted,
            },
        ))
    }
}

/// One deck to merge, and the name that errors call it.
pub struct MergeInput<'a> {
    pub zip: &'a ZipArchive<'a>,
    pub label: String,
}

/// Decks opened for merging: every input is indexed before a sink is needed.
pub struct MergeSet<'a> {
    decks: Vec<(Index<'a>, Info, String)>,
}

impl<'a> MergeSet<'a> {
    pub fn open(inputs: &[MergeInput<'a>]) -> Result<MergeSet<'a>, SlideError> {
        if inputs.is_empty() {
            return Err(SlideError::Value(
                "merge needs at least one source deck".to_owned(),
            ));
        }
        let mut decks = Vec::with_capacity(inputs.len());
        for input in inputs {
            let index = Index::new(input.zip).map_err(|e| label_error(e, &input.label))?;
            let info = Info::read(&index).map_err(|e| label_error(e, &input.label))?;
            decks.push((index, info, input.label.clone()));
        }
        Ok(MergeSet { decks })
    }

    pub fn write<W: Write>(&self, sink: W) -> Result<(W, MergeOutcome), SlideError> {
        let srcs: Vec<Src<'_, '_>> = self
            .decks
            .iter()
            .map(|(index, info, label)| Src {
                index,
                info,
                label: label.clone(),
                selection: (0..info.slides.len()).collect(),
            })
            .collect();
        let counts = srcs.iter().map(|s| s.selection.len()).collect();
        let (sink, done) = assemble(srcs, true, sink)?;
        Ok((
            sink,
            MergeOutcome {
                source_slide_counts: counts,
                slide_count: done.slide_ids.len(),
                masters_reused: done.masters_reused,
                layouts_reused: done.layouts_reused,
                dropped_links: done.drops,
                omitted_metadata: done.omitted,
            },
        ))
    }
}

fn label_error(e: SlideError, label: &str) -> SlideError {
    match e {
        SlideError::Parse(m) => SlideError::Parse(format!("{label}: {m}")),
        SlideError::Value(m) => SlideError::Value(format!("{label}: {m}")),
        other => other,
    }
}

struct Src<'x, 'a> {
    index: &'x Index<'a>,
    info: &'x Info,
    label: String,
    /// Positions in the deck's slide list, in output order.
    selection: Vec<usize>,
}

struct OutRel {
    rid: String,
    reltype: String,
    target: OutTarget,
}

enum OutTarget {
    Part(usize),
    External(String),
}

struct Out {
    occ: usize,
    part: usize,
    name: PackUri,
    rels: Vec<OutRel>,
    rels_dirty: bool,
    drop_rids: FxHashSet<String>,
    is_master: bool,
}

struct Done {
    slide_ids: Vec<u64>,
    drops: Vec<LinkDrop>,
    omitted: Vec<&'static str>,
    masters_reused: usize,
    layouts_reused: usize,
}

struct Registered {
    id: String,
    rid: String,
    out: usize,
}

#[derive(Default)]
struct Omitted {
    custom_shows: bool,
    extensions: bool,
    view_state: bool,
    thumbnail: bool,
    inventory: bool,
    later: bool,
}

struct Asm<'x, 'a> {
    srcs: Vec<Src<'x, 'a>>,
    merge: bool,
    out: Vec<Out>,
    map: FxHashMap<(usize, usize), usize>,
    used: FxHashSet<String>,
    counters: FxHashMap<String, u64>,
    queue: VecDeque<usize>,
    drops: Vec<LinkDrop>,
    root_rels: Vec<OutRel>,
    root_dirty: bool,
    extra_rels: Vec<OutRel>,
    masters: Vec<Registered>,
    slides: Vec<Registered>,
    notes_master: Option<(usize, usize, usize)>,
    reps: Vec<(usize, usize)>,
    /// The presentation relationship ids of the output: the first deck's and those allocated.
    pres_rids: FxHashSet<String>,
    next_rid: u64,
    omitted: Omitted,
    masters_reused: usize,
    layouts_reused: usize,
    notes_checked: FxHashSet<usize>,
}

fn lower(uri: &PackUri) -> String {
    uri.as_str().to_lowercase()
}

fn join(base: &str, name: &str) -> String {
    if base == "/" {
        format!("/{name}")
    } else {
        format!("{base}/{name}")
    }
}

impl<'x, 'a> Asm<'x, 'a> {
    fn index(&self, occ: usize) -> &'x Index<'a> {
        self.srcs[occ].index
    }

    fn free(&self, uri: &PackUri) -> bool {
        !self.used.contains(&lower(uri)) && !self.used.contains(&lower(&uri.rels_uri()))
    }

    fn reserve(&mut self, uri: &PackUri) {
        self.used.insert(lower(uri));
        self.used.insert(lower(&uri.rels_uri()));
    }

    fn allocate_name(&mut self, uri: &PackUri) -> Result<PackUri, SlideError> {
        if self.free(uri) {
            self.reserve(uri);
            return Ok(uri.clone());
        }
        let filename = uri.filename();
        let (stem, ext) = match filename.rfind('.') {
            Some(dot) => filename.split_at(dot),
            None => (filename, ""),
        };
        let digits = stem.bytes().rev().take_while(u8::is_ascii_digit).count();
        let (prefix, tail) = stem.split_at(stem.len() - digits);
        let key = format!("{}/{prefix}{ext}", uri.baseURI()).to_lowercase();
        let mut n = match self.counters.get(&key) {
            Some(&n) => n,
            None => tail.parse::<u64>().unwrap_or(0),
        };
        loop {
            n = n.checked_add(1).ok_or_else(|| {
                SlideError::Parse("no free partname is left to allocate".to_owned())
            })?;
            let candidate = PackUri::new(join(uri.baseURI(), &format!("{prefix}{n}{ext}")))?;
            if self.free(&candidate) {
                self.counters.insert(key, n);
                self.reserve(&candidate);
                return Ok(candidate);
            }
        }
    }

    fn import(&mut self, occ: usize, part: usize) -> Result<usize, SlideError> {
        if let Some(&at) = self.map.get(&(occ, part)) {
            return Ok(at);
        }
        let uri = self.index(occ).parts[part].uri.clone();
        let name = self.allocate_name(&uri)?;
        let at = self.out.len();
        self.out.push(Out {
            occ,
            part,
            name,
            rels: Vec::new(),
            rels_dirty: false,
            drop_rids: FxHashSet::default(),
            is_master: false,
        });
        self.map.insert((occ, part), at);
        self.queue.push_back(at);
        Ok(at)
    }

    fn new_rid(&mut self) -> String {
        loop {
            self.next_rid += 1;
            let rid = format!("rId{}", self.next_rid);
            if self.pres_rids.insert(rid.clone()) {
                return rid;
            }
        }
    }

    fn drain(&mut self) -> Result<(), SlideError> {
        while let Some(at) = self.queue.pop_front() {
            let (occ, part) = (self.out[at].occ, self.out[at].part);
            if at == 0 {
                self.process_presentation()?;
            } else {
                self.process(at, occ, part)?;
            }
        }
        Ok(())
    }

    fn fail<T>(&self, occ: usize, message: String) -> Result<T, SlideError> {
        Err(SlideError::Value(format!(
            "{}: {message}",
            self.srcs[occ].label
        )))
    }

    fn check_edge(&self, occ: usize, ctype: &str) -> Result<(), SlideError> {
        if !self.merge {
            return Ok(());
        }
        if ctype == MODERN_COMMENTS || ctype == MODERN_AUTHORS {
            return self.fail(occ, "modern comments cannot be merged".to_owned());
        }
        if occ > 0 && ctype == ct::PML_COMMENTS {
            return self.fail(
                occ,
                "comments on slides of a later deck cannot be merged".to_owned(),
            );
        }
        Ok(())
    }

    fn process_presentation(&mut self) -> Result<(), SlideError> {
        let src = self.index(0);
        let pres = self.srcs[0].info.pres;
        for rel in &src.parts[pres].rels {
            match &rel.target {
                Target::Missing(name) => {
                    return Err(SlideError::Parse(format!(
                        "{} names the missing part {name}",
                        src.name(pres)
                    )));
                }
                Target::External(_) => {}
                Target::Part(t) => {
                    let ctype = src.parts[*t].ctype.as_str();
                    match ctype {
                        ct::PML_SLIDE | ct::PML_SLIDE_MASTER | ct::PML_NOTES_MASTER => {}
                        ct::PML_VIEW_PROPS => self.omitted.view_state = true,
                        _ => {
                            self.check_edge(0, ctype)?;
                            self.import(0, *t)?;
                        }
                    }
                }
            }
        }
        Ok(())
    }

    fn process(&mut self, at: usize, occ: usize, part: usize) -> Result<(), SlideError> {
        let src = self.index(occ);
        let owner = &src.parts[part];
        let mut rels = Vec::with_capacity(owner.rels.len());
        let mut dirty = false;
        let mut dropped = FxHashSet::default();
        for rel in &owner.rels {
            let target = match &rel.target {
                Target::Missing(name) => {
                    return Err(SlideError::Parse(format!(
                        "{} names the missing part {name}",
                        src.name(part)
                    )));
                }
                Target::External(text) => OutTarget::External(text.clone()),
                Target::Part(t) => {
                    let tp = &src.parts[*t];
                    self.check_edge(occ, &tp.ctype)?;
                    let to = match tp.ctype.as_str() {
                        ct::PML_SLIDE => match self.map.get(&(occ, *t)) {
                            Some(&to) => to,
                            None => {
                                self.drops.push(LinkDrop {
                                    source: occ,
                                    owner: src.name(part).to_owned(),
                                    rid: rel.rid.clone(),
                                    target: src.name(*t).to_owned(),
                                });
                                dropped.insert(rel.rid.clone());
                                dirty = true;
                                continue;
                            }
                        },
                        ct::PML_NOTES_MASTER => self.use_notes_master(occ, *t)?,
                        ct::PML_NOTES_SLIDE => {
                            self.check_notes_size(occ)?;
                            self.import(occ, *t)?
                        }
                        _ => self.import(occ, *t)?,
                    };
                    if self.out[to].name.as_str() != src.name(*t) {
                        dirty = true;
                    }
                    OutTarget::Part(to)
                }
            };
            rels.push(OutRel {
                rid: rel.rid.clone(),
                reltype: rel.reltype.clone(),
                target,
            });
        }
        let out = &mut self.out[at];
        out.rels = rels;
        out.rels_dirty = dirty;
        out.drop_rids = dropped;
        Ok(())
    }

    fn check_notes_size(&mut self, occ: usize) -> Result<(), SlideError> {
        if occ == 0 || !self.merge || !self.notes_checked.insert(occ) {
            return Ok(());
        }
        let first = &self.srcs[0].info.lists.notes_size;
        if *first != self.srcs[occ].info.lists.notes_size {
            return self.fail(
                occ,
                "its notes pages have a different size than those of the first deck".to_owned(),
            );
        }
        Ok(())
    }

    fn use_notes_master(&mut self, occ: usize, part: usize) -> Result<usize, SlideError> {
        if let Some(&to) = self.map.get(&(occ, part)) {
            return Ok(to);
        }
        let Some((c_occ, c_part, c_out)) = self.notes_master else {
            let to = self.import(occ, part)?;
            self.notes_master = Some((occ, part, to));
            return Ok(to);
        };
        let Some(aliases) = self.aliases(c_occ, c_part, occ, part)? else {
            return self.fail(
                occ,
                format!(
                    "its notes master differs from the one of {}",
                    self.srcs[c_occ].label
                ),
            );
        };
        for (pb, to) in aliases {
            self.map.insert((occ, pb), to);
        }
        Ok(c_out)
    }

    /// Which output part each part reached from `part` of deck `occ` would share, when it is the
    /// same structure as the placed one at `c_part` and no shared dependency already stands for
    /// another output part.
    fn aliases(
        &self,
        c_occ: usize,
        c_part: usize,
        occ: usize,
        part: usize,
    ) -> Result<Option<Vec<(usize, usize)>>, SlideError> {
        let found = equivalence::correspondence(self.index(c_occ), c_part, self.index(occ), part)?;
        let Some(pairs) = found else {
            return Ok(None);
        };
        let mut aliases = Vec::with_capacity(pairs.len());
        for (pa, pb) in pairs {
            let to = self.mapped(c_occ, pa)?;
            if self.map.get(&(occ, pb)).is_some_and(|&had| had != to) {
                return Ok(None);
            }
            aliases.push((pb, to));
        }
        Ok(Some(aliases))
    }

    fn mapped(&self, occ: usize, part: usize) -> Result<usize, SlideError> {
        self.map.get(&(occ, part)).copied().ok_or_else(|| {
            SlideError::Parse(format!(
                "{} was not placed in the output",
                self.index(occ).name(part)
            ))
        })
    }

    fn process_root(&mut self) -> Result<(), SlideError> {
        let src = self.index(0);
        for rel in &src.root {
            let target = match &rel.target {
                Target::Missing(name) => {
                    return Err(SlideError::Parse(format!(
                        "the package names the missing part {name}"
                    )));
                }
                Target::External(text) => OutTarget::External(text.clone()),
                Target::Part(t) => {
                    if rel.reltype == rt::THUMBNAIL {
                        self.omitted.thumbnail = true;
                        self.root_dirty = true;
                        continue;
                    }
                    let to = self.import(0, *t)?;
                    if self.out[to].name.as_str() != src.name(*t) {
                        self.root_dirty = true;
                    }
                    OutTarget::Part(to)
                }
            };
            self.root_rels.push(OutRel {
                rid: rel.rid.clone(),
                reltype: rel.reltype.clone(),
                target,
            });
        }
        Ok(())
    }

    fn check_later(&mut self, occ: usize) -> Result<(), SlideError> {
        let src = self.index(occ);
        let pres = self.srcs[occ].info.pres;
        if src.root.iter().any(|r| r.reltype == rt::CUSTOM_XML)
            || src.parts[pres]
                .rels
                .iter()
                .any(|r| r.reltype == rt::CUSTOM_XML)
        {
            return self.fail(
                occ,
                "custom XML of a later deck cannot be merged".to_owned(),
            );
        }
        if src.root.len() > 1 {
            self.omitted.later = true;
        }
        for rel in &src.parts[pres].rels {
            if let Target::Part(t) = rel.target
                && !matches!(
                    src.parts[t].ctype.as_str(),
                    ct::PML_SLIDE | ct::PML_SLIDE_MASTER | ct::PML_NOTES_MASTER | ct::OFC_THEME
                )
            {
                self.omitted.later = true;
            }
        }
        let info = &self.srcs[occ].info;
        if info.lists.has_custom_shows || info.lists.has_extensions {
            self.omitted.later = true;
        }
        if !info.slides.is_empty() && info.lists.slide_size != self.srcs[0].info.lists.slide_size {
            return self.fail(
                occ,
                "its slides have a different size than those of the first deck".to_owned(),
            );
        }
        self.check_table_styles(occ)?;
        self.check_fonts(occ)
    }

    fn pres_related(&self, occ: usize, reltype: &str) -> Option<usize> {
        let src = self.index(occ);
        src.parts[self.srcs[occ].info.pres]
            .rels
            .iter()
            .find_map(|r| match r.target {
                Target::Part(t) if r.reltype == reltype => Some(t),
                _ => None,
            })
    }

    fn check_table_styles(&self, occ: usize) -> Result<(), SlideError> {
        let Some(later) = self.pres_related(occ, rt::TABLE_STYLES) else {
            return Ok(());
        };
        let later = xmledit::table_styles(&self.index(occ).inflate(later)?.bytes)?;
        if later.is_empty() {
            return Ok(());
        }
        let first = match self.pres_related(0, rt::TABLE_STYLES) {
            Some(p) => xmledit::table_styles(&self.index(0).inflate(p)?.bytes)?,
            None => Vec::new(),
        };
        for style in &later {
            if !first.contains(style) {
                return self.fail(
                    occ,
                    format!(
                        "its table style {} has no exact equivalent in the first deck",
                        style.0
                    ),
                );
            }
        }
        Ok(())
    }

    fn font_faces(&self, occ: usize) -> Result<xmledit::Faces<Vec<u8>>, SlideError> {
        let src = self.index(occ);
        let pres = self.srcs[occ].info.pres;
        let fonts = xmledit::embedded_fonts(&src.inflate(pres)?.bytes)?;
        let mut out = Vec::new();
        for (typeface, faces) in fonts {
            let mut bytes = Vec::new();
            for (face, rid) in faces {
                let part = src.rel_target(pres, &rid).ok_or_else(|| {
                    SlideError::Parse(format!("the embedded font {typeface} names no part"))
                })?;
                bytes.push((face, src.inflate(part)?.bytes.clone()));
            }
            out.push((typeface, bytes));
        }
        Ok(out)
    }

    fn check_fonts(&self, occ: usize) -> Result<(), SlideError> {
        let later = self.font_faces(occ)?;
        if later.is_empty() {
            return Ok(());
        }
        let first = self.font_faces(0)?;
        for font in &later {
            if !first.contains(font) {
                return self.fail(
                    occ,
                    format!(
                        "its embedded font {} has no exact equivalent in the first deck",
                        font.0
                    ),
                );
            }
        }
        Ok(())
    }

    fn register_masters(&mut self, occ: usize) -> Result<(), SlideError> {
        let masters: Vec<(usize, String, String)> = self.srcs[occ]
            .info
            .masters
            .iter()
            .map(|m| (m.part, m.id.clone(), m.rid.clone()))
            .collect();
        for (part, id, rid) in masters {
            if let Some(&out) = self.map.get(&(occ, part)) {
                self.masters.push(Registered { id, rid, out });
                continue;
            }
            if occ > 0 && self.alias_master(occ, part)? {
                continue;
            }
            let out = self.import(occ, part)?;
            self.out[out].is_master = self.merge;
            self.reps.push((occ, part));
            let rid = if occ == 0 { rid } else { self.new_rid() };
            if occ > 0 {
                self.extra_rels.push(OutRel {
                    rid: rid.clone(),
                    reltype: rt::SLIDE_MASTER.to_owned(),
                    target: OutTarget::Part(out),
                });
            }
            self.masters.push(Registered { id, rid, out });
        }
        Ok(())
    }

    /// Whether the master at `part` of deck `occ` is the same family as one already placed;
    /// the families then share their parts.
    fn alias_master(&mut self, occ: usize, part: usize) -> Result<bool, SlideError> {
        for k in 0..self.reps.len() {
            let (r_occ, r_part) = self.reps[k];
            if r_occ >= occ {
                continue;
            }
            let Some(aliases) = self.aliases(r_occ, r_part, occ, part)? else {
                continue;
            };
            for (pb, to) in aliases {
                self.map.insert((occ, pb), to);
                match self.index(occ).parts[pb].ctype.as_str() {
                    ct::PML_SLIDE_MASTER => self.masters_reused += 1,
                    ct::PML_SLIDE_LAYOUT => self.layouts_reused += 1,
                    _ => {}
                }
            }
            return Ok(true);
        }
        Ok(false)
    }

    fn register_slides(&mut self, occ: usize, ids: &mut u64) -> Result<(), SlideError> {
        let selection = self.srcs[occ].selection.clone();
        for at in selection {
            let (part, id, rid) = {
                let entry = &self.srcs[occ].info.slides[at];
                (entry.part, entry.id.clone(), entry.rid.clone())
            };
            let out = self.import(occ, part)?;
            let id = if self.merge {
                if *ids > MAX_SLIDE_ID {
                    return Err(SlideError::Parse(
                        "the merged deck has more slides than slide ids".to_owned(),
                    ));
                }
                *ids += 1;
                (*ids - 1).to_string()
            } else {
                id
            };
            let rid = if occ == 0 { rid } else { self.new_rid() };
            if occ > 0 {
                self.extra_rels.push(OutRel {
                    rid: rid.clone(),
                    reltype: rt::SLIDE.to_owned(),
                    target: OutTarget::Part(out),
                });
            }
            self.slides.push(Registered { id, rid, out });
        }
        Ok(())
    }

    fn run(&mut self) -> Result<(), SlideError> {
        let pres = self.srcs[0].info.pres;
        let at = self.import(0, pres)?;
        if at != 0 {
            return Err(SlideError::Parse(
                "the presentation part was not the first part planned".to_owned(),
            ));
        }
        self.process_root()?;
        let mut ids = FIRST_SLIDE_ID;
        for occ in 0..self.srcs.len() {
            if occ > 0 {
                self.check_later(occ)?;
            }
            self.register_masters(occ)?;
            self.register_slides(occ, &mut ids)?;
            self.drain()?;
        }
        Ok(())
    }
}

fn assemble<W: Write>(
    srcs: Vec<Src<'_, '_>>,
    merge: bool,
    sink: W,
) -> Result<(W, Done), SlideError> {
    let pres_rids = srcs[0].index.parts[srcs[0].info.pres]
        .rels
        .iter()
        .map(|r| r.rid.clone())
        .collect();
    let mut asm = Asm {
        srcs,
        merge,
        out: Vec::new(),
        map: FxHashMap::default(),
        used: FxHashSet::default(),
        counters: FxHashMap::default(),
        queue: VecDeque::new(),
        drops: Vec::new(),
        root_rels: Vec::new(),
        root_dirty: false,
        extra_rels: Vec::new(),
        masters: Vec::new(),
        slides: Vec::new(),
        notes_master: None,
        reps: Vec::new(),
        pres_rids,
        next_rid: 0,
        omitted: Omitted::default(),
        masters_reused: 0,
        layouts_reused: 0,
        notes_checked: FxHashSet::default(),
    };
    asm.run()?;
    emit(asm, sink)
}

enum Body {
    Copy { occ: usize, member: usize },
    Bytes(Vec<u8>),
}

fn rels_bytes(asm: &Asm<'_, '_>, rels: &[OutRel], owner: &PackUri) -> Result<Vec<u8>, SlideError> {
    let base = owner.baseURI().to_owned();
    let targets: Vec<String> = rels
        .iter()
        .map(|r| match &r.target {
            OutTarget::Part(to) => asm.out[*to].name.relative_ref(&base),
            OutTarget::External(text) => text.clone(),
        })
        .collect();
    Ok(rels_xml(rels.iter().zip(&targets).map(|(r, target)| {
        RelItem {
            rid: &r.rid,
            reltype: &r.reltype,
            target,
            external: matches!(r.target, OutTarget::External(_)),
        }
    }))?)
}

fn xml_part(ctype: &str) -> bool {
    matches!(
        ctype,
        ct::PML_SLIDE
            | ct::PML_NOTES_SLIDE
            | ct::PML_SLIDE_LAYOUT
            | ct::PML_SLIDE_MASTER
            | ct::PML_NOTES_MASTER
            | ct::PML_HANDOUT_MASTER
    )
}

fn emit<W: Write>(mut asm: Asm<'_, '_>, sink: W) -> Result<(W, Done), SlideError> {
    let pres_info = &asm.srcs[0].info;
    let has_shows = pres_info.lists.has_custom_shows;
    let mut omitted = std::mem::take(&mut asm.omitted);
    omitted.custom_shows |= has_shows;
    omitted.extensions |= pres_info.lists.has_extensions;

    let mut retained = 0usize;
    let mut bodies: Vec<Body> = Vec::with_capacity(asm.out.len());
    let mut master_ids: FxHashMap<usize, u64> = FxHashMap::default();
    let mut next_id = FIRST_MASTER_ID;
    let take_id = |next: &mut u64| -> Result<u64, SlideError> {
        if *next > MAX_MASTER_ID {
            return Err(SlideError::Parse(
                "the merged deck has more masters and layouts than ids".to_owned(),
            ));
        }
        *next += 1;
        Ok(*next - 1)
    };
    let keep = |retained: &mut usize, bytes: Vec<u8>| -> Result<Body, SlideError> {
        *retained = retained.saturating_add(bytes.len());
        if *retained > MAX_EDIT_BYTES {
            return Err(SlideError::Parse(
                "the edited parts of the output are over the memory limit".to_owned(),
            ));
        }
        Ok(Body::Bytes(bytes))
    };

    for at in 0..asm.out.len() {
        let out = &asm.out[at];
        let src = &asm.srcs[out.occ];
        let part = &src.index.parts[out.part];
        let copy = Body::Copy {
            occ: out.occ,
            member: part.member,
        };
        if at == 0 {
            bodies.push(copy);
            continue;
        }
        let ctype = part.ctype.as_str();
        let shows = src.info.lists.has_custom_shows && xml_part(ctype);
        let first = out.occ == 0;
        let body = if ctype == ct::PML_PRES_PROPS && first {
            let member = src.index.inflate(out.part)?;
            match xmledit::clear_show_range(&member.bytes)? {
                Some(bytes) => {
                    omitted.custom_shows = true;
                    keep(&mut retained, bytes)?
                }
                None => copy,
            }
        } else if ctype == ct::OFC_EXTENDED_PROPERTIES && first {
            let member = src.index.inflate(out.part)?;
            match xmledit::clear_inventory(&member.bytes)? {
                Some(bytes) => {
                    omitted.inventory = true;
                    keep(&mut retained, bytes)?
                }
                None => copy,
            }
        } else if out.is_master || !out.drop_rids.is_empty() || shows {
            let member = src.index.inflate(out.part)?;
            let layout_ids = if out.is_master {
                let count = xmledit::layout_count(&member.bytes)?;
                master_ids.insert(at, take_id(&mut next_id)?);
                let mut ids = Vec::with_capacity(count);
                for _ in 0..count {
                    ids.push(u32::try_from(take_id(&mut next_id)?).unwrap_or(u32::MAX));
                }
                Some(ids)
            } else {
                None
            };
            let edit = Edit {
                drop_rids: Some(&out.drop_rids),
                strip_custom_show: shows,
                layout_ids: layout_ids.as_deref(),
            };
            match xmledit::edit_part(&member.bytes, &edit)? {
                Some(bytes) => keep(&mut retained, bytes)?,
                None => copy,
            }
        } else {
            copy
        };
        bodies.push(body);
    }

    let masters: Vec<(String, String)> = asm
        .masters
        .iter()
        .map(|m| {
            let id = match master_ids.get(&m.out) {
                Some(id) => id.to_string(),
                None => m.id.clone(),
            };
            (id, m.rid.clone())
        })
        .collect();
    let notes_rid = match asm.notes_master {
        None => None,
        Some((occ, part, to)) => {
            let existing = if occ == 0 {
                asm.srcs[0].index.parts[asm.srcs[0].info.pres]
                    .rels
                    .iter()
                    .find(|r| matches!(r.target, Target::Part(t) if t == part))
                    .map(|r| r.rid.clone())
            } else {
                None
            };
            let rid = match existing {
                Some(rid) => rid,
                None => {
                    let rid = asm.new_rid();
                    asm.extra_rels.push(OutRel {
                        rid: rid.clone(),
                        reltype: rt::NOTES_MASTER.to_owned(),
                        target: OutTarget::Part(to),
                    });
                    rid
                }
            };
            Some(rid)
        }
    };
    let slides: Vec<(String, String)> = asm
        .slides
        .iter()
        .map(|s| (s.id.clone(), s.rid.clone()))
        .collect();
    {
        let src = &asm.srcs[0];
        let member = src.index.inflate(src.info.pres)?;
        let bytes = xmledit::rewrite_presentation(
            &member.bytes,
            &PresentationEdit {
                masters: &masters,
                notes_master: notes_rid.as_deref(),
                slides: &slides,
            },
        )?;
        bodies[0] = keep(&mut retained, bytes)?;
    }

    if asm.merge {
        check_custom_xml(&asm)?;
    }

    // the presentation's own relationships: those of the first deck that stay, then new ones
    let pres_rels = {
        let src = &asm.srcs[0];
        let mut rels = Vec::new();
        for rel in &src.index.parts[src.info.pres].rels {
            let target = match &rel.target {
                Target::External(text) => OutTarget::External(text.clone()),
                Target::Part(t) if src.index.parts[*t].ctype == ct::PML_NOTES_MASTER => {
                    match asm.notes_master {
                        Some((0, part, to)) if part == *t => OutTarget::Part(to),
                        _ => continue,
                    }
                }
                Target::Part(t) => match asm.map.get(&(0, *t)) {
                    Some(&to) => OutTarget::Part(to),
                    None => continue,
                },
                Target::Missing(_) => continue,
            };
            rels.push(OutRel {
                rid: rel.rid.clone(),
                reltype: rel.reltype.clone(),
                target,
            });
        }
        rels.extend(std::mem::take(&mut asm.extra_rels));
        rels
    };

    let mut members: Vec<(String, Body)> = Vec::new();
    let mut total: u64 = 0;
    let mut account = |name: &str, size: u64| -> Result<(), SlideError> {
        total = total
            .checked_add(size)
            .filter(|t| *t <= MAX_OUTPUT_BYTES)
            .ok_or_else(|| {
                SlideError::Parse(format!(
                    "the output is over {MAX_OUTPUT_BYTES} bytes at {name}"
                ))
            })?;
        Ok(())
    };

    let types = xml_for(asm.out.iter().map(|o| {
        (
            &o.name,
            Some(asm.srcs[o.occ].index.parts[o.part].ctype.as_str()),
        )
    }))?;
    account("[Content_Types].xml", types.len() as u64)?;
    members.push(("[Content_Types].xml".to_owned(), Body::Bytes(types)));

    let src0 = asm.srcs[0].index;
    let root_name = PackUri::package();
    match (asm.root_dirty, src0.root_rels_member) {
        (false, Some(member)) => {
            account("_rels/.rels", src0.zip.entries()[member].file_size())?;
            members.push(("_rels/.rels".to_owned(), Body::Copy { occ: 0, member }));
        }
        _ => {
            let bytes = rels_bytes(&asm, &asm.root_rels, &root_name)?;
            account("_rels/.rels", bytes.len() as u64)?;
            members.push(("_rels/.rels".to_owned(), Body::Bytes(bytes)));
        }
    }

    for (at, body) in bodies.into_iter().enumerate() {
        let out = &asm.out[at];
        let part = &asm.srcs[out.occ].index.parts[out.part];
        let size = match &body {
            Body::Bytes(b) => b.len() as u64,
            Body::Copy { occ, member } => asm.srcs[*occ].index.zip.entries()[*member].file_size(),
        };
        account(out.name.as_str(), size)?;
        members.push((out.name.membername().to_owned(), body));
        let rels: &[OutRel] = if at == 0 { &pres_rels } else { &out.rels };
        let rels_name = out.name.rels_uri().membername().to_owned();
        let dirty = at == 0 || out.rels_dirty;
        match part.rels_member {
            Some(member) if !dirty => {
                account(
                    "a relationships part",
                    asm.srcs[out.occ].index.zip.entries()[member].file_size(),
                )?;
                members.push((
                    rels_name,
                    Body::Copy {
                        occ: out.occ,
                        member,
                    },
                ));
            }
            _ if rels.is_empty() => {}
            _ => {
                let bytes = rels_bytes(&asm, rels, &out.name)?;
                account("a relationships part", bytes.len() as u64)?;
                members.push((rels_name, Body::Bytes(bytes)));
            }
        }
    }

    let list: Vec<WriteMember<'_>> = members
        .iter()
        .map(|(name, body)| match body {
            Body::Copy { occ, member } => WriteMember::Copy {
                archive: asm.srcs[*occ].index.zip,
                index: *member,
                name,
            },
            Body::Bytes(bytes) => WriteMember::Deflate { name, bytes },
        })
        .collect();
    let sink = write(sink, &list)?;

    let slide_ids = slides
        .iter()
        .map(|(id, _)| id.parse::<u64>().unwrap_or(0))
        .collect();
    let mut codes = Vec::new();
    for (flag, code) in [
        (omitted.custom_shows, "custom-shows"),
        (omitted.extensions, "presentation-extensions"),
        (omitted.view_state, "view-state"),
        (omitted.thumbnail, "thumbnail"),
        (omitted.inventory, "app-slide-inventory"),
        (omitted.later && asm.merge, "later-deck-metadata"),
    ] {
        if flag {
            codes.push(code);
        }
    }
    Ok((
        sink,
        Done {
            slide_ids,
            drops: std::mem::take(&mut asm.drops),
            omitted: codes,
            masters_reused: asm.masters_reused,
            layouts_reused: asm.layouts_reused,
        },
    ))
}

/// Two retained custom XML stores must not share an item id.
fn check_custom_xml(asm: &Asm<'_, '_>) -> Result<(), SlideError> {
    let mut seen: FxHashMap<String, usize> = FxHashMap::default();
    for (at, out) in asm.out.iter().enumerate() {
        let src = &asm.srcs[out.occ];
        if src.index.parts[out.part].ctype != ct::OFC_CUSTOM_XML_PROPERTIES {
            continue;
        }
        let member = src.index.inflate(out.part)?;
        if let Some(id) = xmledit::item_id(&member.bytes)?
            && let Some(prior) = seen.insert(id.clone(), at)
            && prior != at
        {
            return asm.fail(
                out.occ,
                format!("its custom XML item {id} conflicts with another retained store"),
            );
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests;
