//! Which parts a package may let go of. A part is *lasting*, and stays as long as the package,
//! until it is made *managed*: when it is made to be, when removing a relationship cuts it off
//! from the package ([`Package::cut_off`]), or when the package is read again. A managed part's
//! relationships and XML tree are then each released once nothing owns them: no [`Hold`], no
//! relationship of a kept part, and for the tree no pinned node.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Weak};

use parking_lot::Mutex;
use rustc_hash::{FxHashMap, FxHashSet};

use super::{Owner, Package, Part, PartBody, PartId, Rels, Target};
use crate::error::{Error, Result};
use crate::opc::packuri::PACKAGE_URI;

/// A serial no slot of any package has had, so an id outlives its part only as a lookup that
/// fails, also after the slot is reused or the package reloaded.
pub(super) fn next_serial() -> u64 {
    static NEXT: AtomicU64 = AtomicU64::new(1);
    NEXT.fetch_add(1, Ordering::Relaxed)
}

pub(in crate::opc) fn released() -> Error {
    Error::Runtime("the part was released".into())
}

pub(super) struct Slot {
    pub(super) serial: u64,
    /// `None` once released; the index then waits in `Package::free`.
    pub(super) part: Option<Part>,
    /// `Some` for a managed part.
    owners: Option<Box<Owners>>,
}

impl Slot {
    pub(super) fn new(serial: u64, part: Part) -> Slot {
        Slot {
            serial,
            part: Some(part),
            owners: None,
        }
    }
}

#[derive(Default)]
struct Owners {
    part: Mutex<Weak<()>>,
    rels: Mutex<Weak<()>>,
}

/// One owner of a managed part's payload, which is kept while any lives.
pub struct Hold(#[allow(dead_code)] Arc<()>);

fn hold(cell: &Mutex<Weak<()>>) -> Hold {
    let mut weak = cell.lock();
    Hold(weak.upgrade().unwrap_or_else(|| {
        let fresh = Arc::new(());
        *weak = Arc::downgrade(&fresh);
        fresh
    }))
}

fn held(cell: &Mutex<Weak<()>>) -> bool {
    cell.lock().strong_count() > 0
}

fn part_targets(rels: &Rels) -> impl Iterator<Item = PartId> {
    rels.iter().filter_map(|rel| match rel.target {
        Target::Part(id) => Some(id),
        _ => None,
    })
}

fn targets(part: &Part) -> impl Iterator<Item = PartId> {
    part.rels.get().into_iter().flat_map(part_targets)
}

impl Package {
    /// Makes `id` managed. The next [`Package::release_unowned`] may drop it, so the caller
    /// takes its hold in the same lock entry.
    pub fn manage(&mut self, id: PartId) -> Result<()> {
        self.try_part(id)?;
        let slot = &mut self.parts[id.index()];
        if slot.owners.is_none() {
            slot.owners = Some(Box::default());
            self.managed.push(id.index);
        }
        Ok(())
    }

    fn owners(&self, id: PartId) -> Result<Option<&Owners>> {
        self.try_part(id)?;
        Ok(self.parts[id.index()].owners.as_deref())
    }

    /// An owner of the whole part, for the object that stands for it; `None` when the part is
    /// not managed.
    pub fn hold_part(&self, id: PartId) -> Result<Option<Hold>> {
        Ok(self.owners(id)?.map(|o| hold(&o.part)))
    }

    /// An owner of the part's relationships alone, for the collection that stands for them;
    /// `None` when the part is not managed.
    pub fn hold_rels(&self, id: PartId) -> Result<Option<Hold>> {
        Ok(self.owners(id)?.map(|o| hold(&o.rels)))
    }

    /// The managed slots that a relationship of a kept part reaches. Kept are the parts that are
    /// not managed, those with a hold, and those reached from either.
    fn referenced(&self, owned: &[(u32, bool, bool)]) -> FxHashSet<u32> {
        let mut stack: Vec<PartId> = part_targets(&self.rels).collect();
        let unmanaged = self.parts.iter().filter(|s| s.owners.is_none());
        stack.extend(unmanaged.filter_map(|s| s.part.as_ref()).flat_map(targets));
        for &(index, part_held, rels_held) in owned {
            if let Some(part) = &self.parts[index as usize].part
                && (part_held || rels_held)
            {
                stack.extend(targets(part));
            }
        }
        let mut reached = FxHashSet::default();
        while let Some(id) = stack.pop() {
            let Some(slot) = self.parts.get(id.index()) else {
                continue;
            };
            if slot.serial != id.serial || slot.owners.is_none() {
                continue;
            }
            if let Some(part) = &slot.part
                && reached.insert(id.index)
            {
                stack.extend(targets(part));
            }
        }
        reached
    }

    /// Releases what nothing owns of the managed parts. Only for a point where every `PartId` a
    /// caller keeps is backed by a hold, a pin or a relationship. True when a tree is now kept by
    /// pins alone: `unpinned` is called once its last pin goes.
    pub fn release_unowned(&mut self, unpinned: fn()) -> bool {
        let owned: Vec<(u32, bool, bool)> = self
            .managed
            .iter()
            .filter_map(|&i| {
                let owners = self.parts[i as usize].owners.as_deref()?;
                Some((i, held(&owners.part), held(&owners.rels)))
            })
            .collect();
        if owned.iter().all(|&(_, part_held, _)| part_held) {
            return false;
        }
        let reached = self.referenced(&owned);
        let mut waiting = false;
        let mut freed = FxHashSet::default();
        for (index, part_held, rels_held) in owned {
            let slot = &mut self.parts[index as usize];
            let Some(part) = slot.part.as_mut() else {
                continue;
            };
            let whole = part_held || reached.contains(&index);
            if !whole {
                match part.body.tree() {
                    Ok(tree) if tree.is_pinned() => {
                        tree.on_unpinned(unpinned);
                        waiting = true;
                    }
                    _ => part.body = PartBody::Released,
                }
                if !rels_held {
                    part.release_rels();
                    if matches!(part.body, PartBody::Released) {
                        slot.part = None;
                        slot.owners = None;
                        freed.insert(index);
                    }
                }
            }
        }
        if !freed.is_empty() {
            self.managed.retain(|i| !freed.contains(i));
            self.free.extend(freed);
        }
        waiting
    }

    /// The lasting parts that `from` leads to and the package's relationships no longer do:
    /// what removing relationships to `from` cut off.
    pub fn cut_off(&self, from: &[PartId]) -> Vec<PartId> {
        let mut left: FxHashSet<PartId> = from.iter().copied().collect();
        left.retain(|&id| self.try_part(id).is_ok());
        if left.is_empty() {
            return Vec::new();
        }
        let mut seen = FxHashSet::default();
        let mut stack: Vec<PartId> = part_targets(&self.rels).collect();
        while let Some(id) = stack.pop() {
            if let Ok(part) = self.try_part(id)
                && seen.insert(id)
            {
                left.remove(&id);
                if left.is_empty() {
                    return Vec::new();
                }
                stack.extend(targets(part));
            }
        }
        let mut cut = Vec::new();
        stack.extend_from_slice(from);
        while let Some(id) = stack.pop() {
            if let Ok(part) = self.try_part(id)
                && seen.insert(id)
            {
                if self.parts[id.index()].owners.is_none() {
                    cut.push(id);
                }
                stack.extend(targets(part));
            }
        }
        cut
    }

    /// The relationships, the package's own included, that lead to one of `into`, each by its
    /// owner and rId.
    pub fn relationships_into(&self, into: &FxHashSet<PartId>) -> Vec<(Owner, String)> {
        let parts = self
            .parts()
            .filter_map(|(id, part)| Some((Owner::Part(id), part.rels.get()?)));
        std::iter::once((Owner::Package, &self.rels))
            .chain(parts)
            .flat_map(|(owner, rels)| {
                rels.iter()
                    .filter(|rel| matches!(rel.target, Target::Part(to) if into.contains(&to)))
                    .map(move |rel| (owner, rel.rid.clone()))
            })
            .collect()
    }

    /// The parts that are not managed, which stay as long as the package does.
    pub fn lasting_parts(&self) -> Vec<PartId> {
        self.parts()
            .map(|(id, _)| id)
            .filter(|id| self.parts[id.index()].owners.is_none())
            .collect()
    }

    /// Makes the graph of `loaded` the package's, as reading the package again does. The parts
    /// it replaces stay as they are; the caller makes each managed as it gives it an owner
    /// ([`Package::manage`]). The answer is each loaded part's id in `loaded` and its id here.
    pub fn publish(&mut self, mut loaded: Package) -> Vec<(PartId, PartId)> {
        let mut ids = FxHashMap::default();
        let mut moved = Vec::with_capacity(loaded.parts.len());
        if self.parts.is_empty() && loaded.parts.iter().all(|slot| slot.part.is_some()) {
            // A fresh load has already allocated the part table. Keep it, but issue new ids
            // and leave all the incoming parts unmanaged, just as when appending them below.
            self.parts = std::mem::take(&mut loaded.parts);
            for (index, slot) in (0..).zip(&mut self.parts) {
                let from = PartId {
                    index,
                    serial: slot.serial,
                };
                slot.serial = next_serial();
                slot.owners = None;
                moved.push((
                    from,
                    PartId {
                        index,
                        serial: slot.serial,
                    },
                ));
            }
        } else {
            for (index, slot) in (0..).zip(loaded.parts) {
                let Some(part) = slot.part else {
                    continue;
                };
                let from = PartId {
                    index,
                    serial: slot.serial,
                };
                moved.push((from, self.insert_part(part)));
            }
        }
        ids.extend(moved.iter().copied());
        for &(_, id) in &moved {
            if let Some(rels) = self.part_mut(id).rels.get_mut() {
                rels.retarget(&ids);
            }
        }
        self.rels.reset();
        self.rels = loaded.rels;
        self.rels.retarget(&ids);
        moved
    }

    /// The package's own object is gone, and with it every relationship and part object: what is
    /// left are the trees with a pinned node, each under its part's name for the elements that
    /// hold the package alive, and each released by [`Package::release_unowned`] as its last
    /// pin goes.
    pub fn close(&mut self) {
        self.rels = Rels::new(PACKAGE_URI);
        self.managed = Vec::new();
        self.free = Vec::new();
        for (index, slot) in (0..).zip(&mut self.parts) {
            slot.owners = None;
            match slot.part.as_mut() {
                Some(part) if part.body.tree().is_ok_and(|t| t.is_pinned()) => {
                    part.release_rels();
                    slot.owners = Some(Box::default());
                    self.managed.push(index);
                }
                _ => slot.part = None,
            }
        }
    }
}

#[cfg(test)]
mod tests;
