//! `pptx.opc.package._Relationships` and `_Relationship`.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, OnceLock};

use rustc_hash::FxHashMap;

use super::packuri::PackUri;
use super::part::PartId;
use crate::error::{Error, Result};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Target {
    Part(PartId),
    External(String),
    /// Something that is neither a part nor a URL: the binding keeps the object under this
    /// token. Upstream stores it as is and fails with an `AssertionError` wherever it needs a
    /// part.
    Object(u32),
}

pub struct Rel {
    /// Identifies this relationship object for as long as the process runs: a relationship
    /// removed and added again under the same rId is another one.
    pub(crate) serial: u64,
    pub(crate) rid: String,
    pub(crate) reltype: String,
    pub(crate) target: Target,
    pub(crate) base_uri: Arc<str>,
    /// `target_partname` and `target_ref` are lazyproperties upstream: computed on first read
    /// and kept, even if the target part is renamed afterwards.
    pub(crate) lazy: Arc<RelLazy>,
}

/// The lazily computed values of one relationship. The Python object that stands for the
/// relationship and the Rust relationship share it, so a value read by either side, by a save, or
/// before the relationship moved into a package, is the value every side sees afterwards.
#[derive(Default)]
pub struct RelLazy {
    pub(crate) partname: OnceLock<PackUri>,
    pub(crate) target_ref: OnceLock<String>,
    /// Set under the package lock when the relationship leaves its collection (popped, cleared,
    /// replaced), so an object cached outside that lock can tell it stands for a relationship
    /// whose rId may already belong to another.
    removed: AtomicBool,
}

impl RelLazy {
    pub fn is_removed(&self) -> bool {
        self.removed.load(Ordering::Acquire)
    }

    fn set_removed(&self, removed: bool) {
        self.removed.store(removed, Ordering::Release);
    }

    pub fn partname(&self) -> Option<&PackUri> {
        self.partname.get()
    }

    pub fn target_ref(&self) -> Option<&str> {
        self.target_ref.get().map(String::as_str)
    }

    pub fn seed_partname(&self, name: PackUri) -> &PackUri {
        self.partname.get_or_init(|| name)
    }

    pub fn seed_target_ref(&self, target_ref: String) -> &str {
        self.target_ref.get_or_init(|| target_ref)
    }
}

/// The lazy values a serialization computed for one relationship, held back until its member
/// is written: a member serialized ahead must not fix a value upstream would not have read yet.
pub struct RelSeed {
    lazy: Arc<RelLazy>,
    partname: Option<PackUri>,
    target_ref: String,
}

impl RelSeed {
    pub(crate) fn new(lazy: Arc<RelLazy>, partname: Option<PackUri>, target_ref: String) -> Self {
        Self {
            lazy,
            partname,
            target_ref,
        }
    }

    /// Keep the values, unless something read them first.
    pub fn commit(self) {
        if let Some(partname) = self.partname {
            let _ = self.lazy.partname.set(partname);
        }
        let _ = self.lazy.target_ref.set(self.target_ref);
    }
}

impl Rel {
    pub(crate) fn new(base_uri: Arc<str>, rid: String, reltype: String, target: Target) -> Rel {
        Rel::with_lazy(base_uri, rid, reltype, target, Arc::default())
    }

    pub(crate) fn with_lazy(
        base_uri: Arc<str>,
        rid: String,
        reltype: String,
        target: Target,
        lazy: Arc<RelLazy>,
    ) -> Rel {
        static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
        Rel {
            serial: NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed),
            rid,
            reltype,
            target,
            base_uri,
            lazy,
        }
    }

    pub fn lazy(&self) -> &Arc<RelLazy> {
        &self.lazy
    }

    pub fn serial(&self) -> u64 {
        self.serial
    }

    #[allow(non_snake_case)]
    pub fn rId(&self) -> &str {
        &self.rid
    }

    pub fn reltype(&self) -> &str {
        &self.reltype
    }

    pub fn target(&self) -> &Target {
        &self.target
    }

    pub fn is_external(&self) -> bool {
        matches!(self.target, Target::External(_))
    }

    pub fn target_part(&self) -> Result<PartId> {
        match self.target {
            Target::Part(p) => Ok(p),
            Target::External(_) => Err(Error::Value(
                "`.target_part` property on _Relationship is undefined when target-mode is \
                 external"
                    .into(),
            )),
            Target::Object(_) => Err(Error::Assertion),
        }
    }

    pub fn base_uri(&self) -> &str {
        &self.base_uri
    }
}

/// The entry slots of a CPython dict, which a dict iterator walks: a removal leaves a hole, an
/// insertion takes the next slot, and a full table compacts its entries while it resizes.
#[derive(Clone, Debug, Default)]
pub struct DictSlots {
    slots: Vec<usize>,
    taken: usize,
    capacity: usize,
}

const DICT_MIN_SIZE: usize = 8;

fn usable_fraction(size: usize) -> usize {
    (size << 1) / 3
}

impl DictSlots {
    pub fn len(&self) -> usize {
        self.slots.len()
    }

    pub fn is_empty(&self) -> bool {
        self.slots.is_empty()
    }

    /// An insertion of a key the dict did not hold.
    pub fn push(&mut self) {
        if self.capacity == 0 {
            self.capacity = usable_fraction(DICT_MIN_SIZE);
        } else if self.taken >= self.capacity {
            let size = (self.slots.len() * 3)
                .next_power_of_two()
                .max(DICT_MIN_SIZE);
            self.capacity = usable_fraction(size);
            self.slots = (0..self.slots.len()).collect();
            self.taken = self.slots.len();
        }
        self.slots.push(self.taken);
        self.taken += 1;
    }

    /// The deletion of the `entry`-th live key.
    pub fn remove(&mut self, entry: usize) {
        self.slots.remove(entry);
    }

    pub fn reset(&mut self) {
        *self = DictSlots::default();
    }

    /// The first live entry at slot `pos` or after it: its position among the live entries and
    /// its slot.
    pub fn scan_from(&self, pos: usize) -> Option<(usize, usize)> {
        let entry = self.slots.partition_point(|&s| s < pos);
        self.slots.get(entry).map(|&slot| (entry, slot))
    }
}

/// An insertion-ordered map rId -> relationship with Python dict semantics: re-inserting a key
/// replaces the value in place.
pub struct Rels {
    pub(crate) base_uri: Arc<str>,
    entries: Vec<Rel>,
    index: FxHashMap<String, usize>,
    slots: DictSlots,
    /// A copy of another package's relationships: it shares their `RelLazy`, and only the
    /// collection they belong to, under that package's lock, may say they are removed.
    mirror: bool,
}

impl Rels {
    pub fn new(base_uri: &str) -> Rels {
        Rels {
            base_uri: Arc::from(base_uri),
            entries: Vec::new(),
            index: FxHashMap::default(),
            slots: DictSlots::default(),
            mirror: false,
        }
    }

    /// The relationships of a part of another package, as this package's copy of it holds them.
    pub fn mirror(base_uri: &str) -> Rels {
        Rels {
            mirror: true,
            ..Rels::new(base_uri)
        }
    }

    fn mark_removed(&self, rel: &Rel) {
        if !self.mirror {
            rel.lazy.set_removed(true);
        }
    }

    pub fn base_uri(&self) -> &str {
        &self.base_uri
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    pub fn contains(&self, rid: &str) -> bool {
        self.index.contains_key(rid)
    }

    /// `rels[rId]`.
    pub fn get(&self, rid: &str) -> Result<&Rel> {
        self.index
            .get(rid)
            .map(|&i| &self.entries[i])
            .ok_or_else(|| Error::Key(format!("no relationship with key '{rid}'")))
    }

    pub fn at(&self, i: usize) -> Option<&Rel> {
        self.entries.get(i)
    }

    pub fn iter(&self) -> impl Iterator<Item = &Rel> {
        self.entries.iter()
    }

    pub fn rids(&self) -> impl Iterator<Item = &str> {
        self.entries.iter().map(|r| r.rid.as_str())
    }

    /// What a dict iterator positioned at slot `pos` of the upstream `_rels` dict reaches next.
    pub fn scan_from(&self, pos: usize) -> Option<(&Rel, usize)> {
        self.slots
            .scan_from(pos)
            .map(|(entry, slot)| (&self.entries[entry], slot))
    }

    /// Names each part target by the id `ids` gives it.
    pub(super) fn retarget(&mut self, ids: &FxHashMap<PartId, PartId>) {
        for rel in &mut self.entries {
            if let Target::Part(id) = &mut rel.target
                && let Some(&moved) = ids.get(id)
            {
                *id = moved;
            }
        }
    }

    /// `self._rels.clear()`.
    pub fn reset(&mut self) {
        for rel in &self.entries {
            self.mark_removed(rel);
        }
        self.entries.clear();
        self.index.clear();
        self.slots.reset();
    }

    pub(crate) fn insert(&mut self, rel: Rel) {
        if !self.mirror {
            rel.lazy.set_removed(false);
        }
        match self.index.get(&rel.rid) {
            Some(&i) => {
                let old = std::mem::replace(&mut self.entries[i], rel);
                if !Arc::ptr_eq(&old.lazy, &self.entries[i].lazy) {
                    self.mark_removed(&old);
                }
            }
            None => {
                self.slots.push();
                self.index.insert(rel.rid.clone(), self.entries.len());
                self.entries.push(rel);
            }
        }
    }

    /// A relationship with the rId it was saved with (`load_from_xml`).
    pub fn insert_internal(&mut self, rid: &str, reltype: &str, target: PartId) {
        self.insert_internal_with(rid, reltype, target, Arc::default());
    }

    pub fn insert_external(&mut self, rid: &str, reltype: &str, target_ref: &str) {
        self.insert_external_with(rid, reltype, target_ref, Arc::default());
    }

    /// As `insert_internal`, for a relationship that already has lazy values to keep.
    pub fn insert_internal_with(
        &mut self,
        rid: &str,
        reltype: &str,
        target: PartId,
        lazy: Arc<RelLazy>,
    ) {
        let rel = Rel::with_lazy(
            self.base_uri.clone(),
            rid.to_owned(),
            reltype.to_owned(),
            Target::Part(target),
            lazy,
        );
        self.insert(rel);
    }

    pub fn insert_object_with(&mut self, rid: &str, reltype: &str, token: u32, lazy: Arc<RelLazy>) {
        let rel = Rel::with_lazy(
            self.base_uri.clone(),
            rid.to_owned(),
            reltype.to_owned(),
            Target::Object(token),
            lazy,
        );
        self.insert(rel);
    }

    pub fn insert_external_with(
        &mut self,
        rid: &str,
        reltype: &str,
        target_ref: &str,
        lazy: Arc<RelLazy>,
    ) {
        let rel = Rel::with_lazy(
            self.base_uri.clone(),
            rid.to_owned(),
            reltype.to_owned(),
            Target::External(target_ref.to_owned()),
            lazy,
        );
        self.insert(rel);
    }

    /// `_next_rId`: the first free `rId<n>` counting down from `len + 1`.
    #[allow(non_snake_case)]
    pub fn next_rId(&self) -> String {
        (1..=self.len() + 1)
            .rev()
            .map(|n| format!("rId{n}"))
            .find(|c| !self.contains(c))
            .expect("more distinct rIds than relationships")
    }

    fn add(&mut self, reltype: &str, target: Target) -> String {
        let rid = self.next_rId();
        let rel = Rel::new(
            self.base_uri.clone(),
            rid.clone(),
            reltype.to_owned(),
            target,
        );
        self.insert(rel);
        rid
    }

    fn of_reltype<'a>(&'a self, reltype: &'a str) -> impl Iterator<Item = &'a Rel> + 'a {
        self.entries.iter().filter(move |r| r.reltype == reltype)
    }

    pub fn get_or_add(&mut self, reltype: &str, target: PartId) -> String {
        let found = self
            .of_reltype(reltype)
            .find(|r| r.target == Target::Part(target))
            .map(|r| r.rid.clone());
        found.unwrap_or_else(|| self.add(reltype, Target::Part(target)))
    }

    /// `get_or_add` as upstream's matching walk does it for a target that may not be a part: an
    /// object relationship of the same type that comes before a match fails the walk, because
    /// reading its `target_part` is an `assert`.
    pub fn try_get_or_add(&mut self, reltype: &str, target: Target) -> Result<String> {
        let mut found = None;
        for r in self.of_reltype(reltype) {
            match &r.target {
                Target::External(_) => {}
                Target::Object(_) => return Err(Error::Assertion),
                t if *t == target => {
                    found = Some(r.rid.clone());
                    break;
                }
                _ => {}
            }
        }
        Ok(match found {
            Some(rid) => rid,
            None => self.add(reltype, target),
        })
    }

    pub fn get_or_add_ext_rel(&mut self, reltype: &str, target_ref: &str) -> String {
        let found = self
            .of_reltype(reltype)
            .find(|r| matches!(&r.target, Target::External(u) if u == target_ref))
            .map(|r| {
                let _ = r.lazy.target_ref.get_or_init(|| target_ref.to_owned());
                r.rid.clone()
            });
        found.unwrap_or_else(|| self.add(reltype, Target::External(target_ref.to_owned())))
    }

    pub fn part_with_reltype(&self, reltype: &str) -> Result<PartId> {
        let mut found = self.of_reltype(reltype);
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
        first.target_part()
    }

    /// `pop(rId)`: `KeyError(rId)` when absent.
    pub fn pop(&mut self, rid: &str) -> Result<Rel> {
        let i = self
            .index
            .remove(rid)
            .ok_or_else(|| Error::Key(rid.to_owned()))?;
        let rel = self.entries.remove(i);
        self.mark_removed(&rel);
        self.slots.remove(i);
        for v in self.index.values_mut() {
            if *v > i {
                *v -= 1;
            }
        }
        Ok(rel)
    }

    /// rIds in the order `_Relationships.xml` writes them.
    pub(crate) fn numeric_order(&self) -> Result<Vec<&Rel>> {
        let mut keyed: Vec<(crate::py::PyInt, &str, &Rel)> = self
            .entries
            .iter()
            .map(|r| Ok((rid_number(&r.rid)?, r.rid.as_str(), r)))
            .collect::<Result<_>>()?;
        keyed.sort_by(|a, b| {
            let order = match (&a.0, &b.0) {
                (crate::py::PyInt::Small(x), crate::py::PyInt::Small(y)) => x.cmp(y),
                (x, y) => x.cmp_with_huge(y),
            };
            order.then_with(|| a.1.cmp(b.1))
        });
        Ok(keyed.into_iter().map(|(_, _, r)| r).collect())
    }

    /// Long IDs need the interpreter's digit limit on the thread that performs conversion.
    pub(crate) fn has_long_numeric_id(&self) -> bool {
        self.entries
            .iter()
            .any(|r| r.rid.starts_with("rId") && r.rid.len() > 643)
    }
}

/// `int(rId[3:]) if rId.startswith("rId") and rId[3:].isdigit() else 0`.
fn rid_number(rid: &str) -> Result<crate::py::PyInt> {
    let Some(rest) = rid.strip_prefix("rId") else {
        return Ok(crate::py::PyInt::Small(0));
    };
    if rest.is_empty() {
        return Ok(crate::py::PyInt::Small(0));
    }
    if rest.len() <= 18 && rest.bytes().all(|b| b.is_ascii_digit()) {
        return Ok(crate::py::PyInt::Small(
            rest.parse().expect("at most 18 digits"),
        ));
    }
    if !rest.chars().all(crate::py::isdigit) {
        return Ok(crate::py::PyInt::Small(0));
    }
    crate::py::parse_int(rest).ok_or_else(|| Error::Value(crate::py::int_error(rest)))
}
