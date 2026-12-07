//! Instance state for TrueType hinting.

use super::cleartype::ClearType;
use super::{
    cleartype::{ClearTypeState, RasterPolicy},
    cow_slice::CowSlice,
    definition::{Definition, DefinitionMap, DefinitionState},
    dropout,
    engine::Engine,
    graphics::RetainedGraphicsState,
    program::{Program, ProgramState},
    value_stack::ValueStack,
    zone::{point_bits, point_from_bits, AccessLog, PointPart, StaleWatch, Zone},
    DropoutControl, HintError, HintOutline, HintTables, Long, PointFlags, Target,
};
use alloc::{sync::Arc, vec::Vec};
use raw::types::{F26Dot6, F2Dot14, Fixed, Point};
use std::collections::HashSet;

#[derive(Clone, Default)]
pub struct HintInstance {
    functions: Vec<Definition>,
    instructions: Vec<Definition>,
    cvt: Vec<Long>,
    storage: Vec<Long>,
    graphics: RetainedGraphicsState,
    twilight_scaled: Vec<Point<F26Dot6>>,
    twilight_original_scaled: Vec<Point<F26Dot6>>,
    twilight_flags: Vec<PointFlags>,
    axis_count: u16,
    max_stack: usize,
    cleartype: ClearTypeState,
    persistent_twilight: Option<SharedTwilight>,
}

/// The twilight zone as glyph programs leave it, shared by every glyph
/// hinted afterwards with this instance.
#[derive(Default)]
struct SharedTwilight(std::sync::Mutex<TwilightState>);

#[derive(Default)]
struct TwilightState {
    original: Vec<Point<F26Dot6>>,
    scaled: Vec<Point<F26Dot6>>,
    flags: Vec<PointFlags>,
    /// The control value table glyph programs read: what the control value program
    /// left, changed by the WCVTF instructions of the glyph programs since.
    cvt: Vec<Long>,
    /// How many glyph loads changed `cvt`.
    cvt_changes: u64,
    /// The point flags of FreeType's glyph loader, which later loads read where
    /// they do not write them (the phantom points).
    slot_flags: Vec<u8>,
    /// Kept while a glyph load is logged.
    log: Option<AccessLog>,
}

impl TwilightState {
    fn set_slot_flags(&mut self, flags: &[u8]) {
        if self.slot_flags.len() < flags.len() {
            self.slot_flags.resize(flags.len(), 0);
        }
        self.slot_flags[..flags.len()].copy_from_slice(flags);
    }

    fn part(&self, index: u32, part: PointPart) -> Option<u64> {
        let index = index as usize;
        match part {
            PointPart::Original => self.original.get(index).copied().map(point_bits),
            PointPart::Current => self.scaled.get(index).copied().map(point_bits),
            PointPart::Flags => self.flags.get(index).map(|f| u64::from(f.to_bits())),
        }
    }

    fn set_part(&mut self, index: u32, part: PointPart, value: u64) {
        let index = index as usize;
        match part {
            PointPart::Original => {
                if let Some(p) = self.original.get_mut(index) {
                    *p = point_from_bits(value);
                }
            }
            PointPart::Current => {
                if let Some(p) = self.scaled.get_mut(index) {
                    *p = point_from_bits(value);
                }
            }
            PointPart::Flags => {
                if let Some(f) = self.flags.get_mut(index) {
                    *f = PointFlags::from_bits(value as u8);
                }
            }
        }
    }
}

/// What one glyph load read from the persistent twilight zone before writing
/// it, and what it left there. Loading the same glyph from a zone holding the
/// same values in the parts read gives the same outline and leaves the same
/// writes.
#[derive(Clone, Debug, Default)]
pub struct TwilightAccess {
    reads: Arc<[TwilightValue]>,
    writes: Arc<[u64]>,
    /// The flags the load read from FreeType's loader slot, by position, as they
    /// were when it began.
    slot_reads: Arc<[(u32, u8)]>,
    /// All the flags the load left in the slot.
    slot_flags: Arc<[u8]>,
}

/// A twilight point's part and the bits it held.
type TwilightValue = (u32, PointPart, u64);

/// Per written point, a header word (index in bits 0-31, the parts written
/// in bits 32-34, original and current equal in bit 35, flags from bit 40)
/// followed by the original and current coordinates, one word when equal.
fn encode_writes(state: &TwilightState, written: &[(u32, PointPart)]) -> Vec<u64> {
    let mut words = Vec::new();
    let mut rest = written;
    while let Some(&(index, _)) = rest.first() {
        let count = rest.iter().take_while(|w| w.0 == index).count();
        let (point, tail) = rest.split_at(count);
        rest = tail;
        let value = |part| state.part(index, part);
        let has = |part| point.iter().any(|w| w.1 == part);
        let (original, current) = (
            has(PointPart::Original)
                .then(|| value(PointPart::Original))
                .flatten(),
            has(PointPart::Current)
                .then(|| value(PointPart::Current))
                .flatten(),
        );
        let flags = has(PointPart::Flags)
            .then(|| value(PointPart::Flags))
            .flatten();
        let same = original.is_some() && original == current;
        let mut header = u64::from(index)
            | u64::from(original.is_some()) << 32
            | u64::from(current.is_some()) << 33
            | u64::from(flags.is_some()) << 34
            | u64::from(same) << 35;
        header |= flags.unwrap_or(0) << 40;
        words.push(header);
        words.extend(original);
        if !same {
            words.extend(current);
        }
    }
    words
}

impl TwilightAccess {
    /// True when the load neither read nor wrote the twilight zone and read no flags
    /// of the loader's slot, so it repeats whatever they hold.
    pub fn is_empty(&self) -> bool {
        self.reads.is_empty() && self.writes.is_empty() && self.slot_reads.is_empty()
    }

    /// Heap bytes this access holds that [`TwilightPool::intern`] does not share.
    pub fn unshared_bytes(&self) -> usize {
        self.slot_flags.len()
    }

    /// All the flags the load left in the loader's slot.
    pub fn slot_flags(&self) -> &[u8] {
        &self.slot_flags
    }
}

/// Shares equal read and write sets between the accesses it interns. Glyph
/// programs leave the same writes however the zone looked when they began, and
/// few distinct zone states are read.
#[derive(Default)]
pub struct TwilightPool {
    reads: HashSet<Arc<[TwilightValue]>>,
    writes: HashSet<Arc<[u64]>>,
    slot_reads: HashSet<Arc<[(u32, u8)]>>,
    bytes: usize,
}

impl TwilightPool {
    /// `access` with its sets replaced by the pool's equal ones.
    pub fn intern(&mut self, access: TwilightAccess) -> TwilightAccess {
        TwilightAccess {
            reads: share(&mut self.reads, &mut self.bytes, access.reads),
            writes: share(&mut self.writes, &mut self.bytes, access.writes),
            slot_reads: share(&mut self.slot_reads, &mut self.bytes, access.slot_reads),
            slot_flags: access.slot_flags,
        }
    }

    /// Heap bytes held by the pooled sets.
    pub fn bytes(&self) -> usize {
        self.bytes
    }
}

fn share<T: core::hash::Hash + Eq>(
    pool: &mut HashSet<Arc<[T]>>,
    bytes: &mut usize,
    set: Arc<[T]>,
) -> Arc<[T]> {
    if let Some(shared) = pool.get(&set) {
        return shared.clone();
    }
    *bytes += core::mem::size_of_val(&*set);
    pool.insert(set.clone());
    set
}

/// A point flag with the markers its bits carry.
fn flags_from_bits(bits: u8) -> PointFlags {
    use read_fonts::tables::glyf::PointMarker;
    let mut flags = PointFlags::from_bits(bits);
    for (bit, marker) in [
        (0x02, PointMarker::WEAK_INTERPOLATION),
        (0x04, PointMarker::HAS_DELTA),
        (0x08, PointMarker::NEAR),
        (0x10, PointMarker::TOUCHED_X),
        (0x20, PointMarker::TOUCHED_Y),
    ] {
        if bits & bit != 0 {
            flags.set_marker(marker);
        }
    }
    flags
}

impl Clone for SharedTwilight {
    fn clone(&self) -> Self {
        let state = self.lock();
        Self(std::sync::Mutex::new(TwilightState {
            original: state.original.clone(),
            scaled: state.scaled.clone(),
            flags: state.flags.clone(),
            cvt: state.cvt.clone(),
            cvt_changes: state.cvt_changes,
            slot_flags: state.slot_flags.clone(),
            log: None,
        }))
    }
}

impl SharedTwilight {
    fn lock(&self) -> std::sync::MutexGuard<'_, TwilightState> {
        self.0
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

/// FreeType's TT_Run_Context limits the twilight zone of each run to
/// max(30, 2 * (points + CVT entries)) to bound malformed bytecode.
fn twilight_limit(points: usize, cvt_len: usize, available: usize) -> usize {
    (2 * (points + cvt_len)).max(30).min(0xFFFF).min(available)
}

impl HintInstance {
    /// Runs the font and control value programs for a size and location.
    ///
    /// The caller resolves `cleartype` because it depends on the font's
    /// settings at the size.
    pub fn reconfigure(
        &mut self,
        tables: &HintTables,
        scale: i32,
        ppem: i32,
        target: Target,
        coords: &[F2Dot14],
        cleartype: ClearTypeState,
    ) -> Result<(), HintError> {
        self.setup(tables, scale, coords);
        self.cleartype = cleartype;
        // FreeType 2.14.3 runs fpgm with a zeroed CVT. tt_size_run_prep then
        // resets the graphics state, zeroes the twilight zone and the storage
        // area and scales the CVT before running prep.
        let scaled_cvt = self.cvt.clone();
        self.cvt.fill(0);
        let font_graphics =
            self.run_control_program(tables, scale, ppem, target, coords, Program::Font)?;
        self.cvt.copy_from_slice(&scaled_cvt);
        self.storage.fill(0);
        self.twilight_scaled.fill(Default::default());
        self.twilight_original_scaled.fill(Default::default());
        self.twilight_flags.fill(Default::default());
        let prep_graphics =
            self.run_control_program(tables, scale, ppem, target, coords, Program::ControlValue)?;
        // Without a control value program FreeType does not run its context, and what
        // it saves for the glyphs is the graphics state fpgm left.
        self.graphics = if tables.prep.is_empty() {
            font_graphics
        } else {
            prep_graphics
        };
        self.persistent_twilight = None;
        Ok(())
    }

    fn run_control_program(
        &mut self,
        tables: &HintTables,
        scale: i32,
        ppem: i32,
        target: Target,
        coords: &[F2Dot14],
        program: Program,
    ) -> Result<RetainedGraphicsState, HintError> {
        let limit = twilight_limit(0, tables.cvt.len(), self.twilight_scaled.len());
        let twilight_contours = [limit as u16];
        let twilight = Zone::new(
            &[],
            &mut self.twilight_original_scaled[..limit],
            &mut self.twilight_scaled[..limit],
            &mut self.twilight_flags[..limit],
            &twilight_contours,
        );
        let glyph = Zone::default();
        let mut stack_buf = vec![0; self.max_stack];
        let value_stack = ValueStack::new(&mut stack_buf, false);
        let graphics = RetainedGraphicsState::new(scale, ppem, target);
        let mut engine = Engine::new(
            tables.cvt.len(),
            tables.glyph_count,
            ProgramState::new(tables.fpgm, tables.prep, &[], Program::Font),
            graphics,
            DefinitionState::new(
                DefinitionMap::Mut(&mut self.functions),
                DefinitionMap::Mut(&mut self.instructions),
            ),
            CowSlice::new_mut(&mut self.cvt),
            CowSlice::new_mut(&mut self.storage),
            value_stack,
            twilight,
            glyph,
            self.axis_count,
            coords,
            false,
            self.cleartype,
        );
        engine.run_program(program, false)?;
        Ok(*engine.retained_graphics_state())
    }

    /// Makes twilight zone writes by glyph programs visible to every glyph
    /// hinted afterwards, as FreeType does until the control value program
    /// runs again. Turning it on starts from the state prep left.
    pub fn set_persistent_twilight(&mut self, on: bool) {
        self.persistent_twilight = on.then(|| {
            SharedTwilight(std::sync::Mutex::new(TwilightState {
                original: self.twilight_original_scaled.clone(),
                scaled: self.twilight_scaled.clone(),
                flags: self.twilight_flags.clone(),
                cvt: self.cvt.clone(),
                cvt_changes: 0,
                slot_flags: Vec::new(),
                log: None,
            }))
        });
    }

    /// Whether glyph loads leave their point flags to the next ones.
    pub fn keeps_slot_flags(&self) -> bool {
        self.persistent_twilight.is_some()
    }

    /// Fills `flags` with what the loads so far left in FreeType's loader.
    pub fn load_slot_flags(&self, flags: &mut [PointFlags]) {
        let Some(shared) = &self.persistent_twilight else {
            return;
        };
        let state = shared.lock();
        for (i, flag) in flags.iter_mut().enumerate() {
            *flag = state
                .slot_flags
                .get(i)
                .map_or_else(PointFlags::default, |&bits| flags_from_bits(bits));
        }
    }

    /// Leaves `flags` in FreeType's loader for the next load.
    pub fn store_slot_flags(&self, flags: &[PointFlags]) {
        let Some(shared) = &self.persistent_twilight else {
            return;
        };
        let mut state = shared.lock();
        if let Some(log) = &state.log {
            log.set_slot_flags(flags.iter().map(|flag| flag.to_bits()));
        }
        if state.slot_flags.len() < flags.len() {
            state.slot_flags.resize(flags.len(), 0);
        }
        for (slot, flag) in state.slot_flags.iter_mut().zip(flags) {
            *slot = flag.to_bits();
        }
    }

    /// How many glyph loads have written to the control value table every
    /// later glyph reads; what a load computed before one of them is stale.
    pub fn cvt_changes(&self) -> u64 {
        self.persistent_twilight
            .as_ref()
            .map_or(0, |shared| shared.lock().cvt_changes)
    }

    /// Starts logging what the glyph programs of one load read from and
    /// write to the persistent twilight zone.
    pub fn start_twilight_log(&self) {
        if let Some(shared) = &self.persistent_twilight {
            let mut state = shared.lock();
            let points = state.scaled.len();
            state.log = Some(AccessLog::new(points));
        }
    }

    /// Ends the log [`Self::start_twilight_log`] started; `None` when
    /// persistence is off.
    pub fn finish_twilight_log(&self) -> Option<TwilightAccess> {
        let shared = self.persistent_twilight.as_ref()?;
        let mut state = shared.lock();
        let parts = state.log.take()?.into_parts();
        Some(TwilightAccess {
            reads: parts.reads.into(),
            writes: encode_writes(&state, &parts.written).into(),
            slot_reads: parts.slot_reads.into(),
            slot_flags: parts.slot_flags.into(),
        })
    }

    /// True when the persistent twilight zone holds the values `access` read.
    pub fn twilight_matches(&self, access: &TwilightAccess) -> bool {
        self.persistent_twilight.as_ref().is_some_and(|shared| {
            let state = shared.lock();
            access
                .reads
                .iter()
                .all(|&(index, part, value)| state.part(index, part) == Some(value))
                && access.slot_reads.iter().all(|&(position, before)| {
                    state
                        .slot_flags
                        .get(position as usize)
                        .copied()
                        .unwrap_or(0)
                        == before
                })
        })
    }

    /// Leaves in the persistent twilight zone and in the loader's slot what the load
    /// `access` logged wrote.
    pub fn apply_twilight(&self, access: &TwilightAccess) {
        if let Some(shared) = &self.persistent_twilight {
            let mut state = shared.lock();
            let mut words = access.writes.iter().copied();
            while let Some(header) = words.next() {
                let index = header as u32;
                let mut original = None;
                if header >> 32 & 1 != 0 {
                    original = words.next();
                    state.set_part(index, PointPart::Original, original.unwrap_or(0));
                }
                if header >> 33 & 1 != 0 {
                    let current = if header >> 35 & 1 != 0 {
                        original
                    } else {
                        words.next()
                    };
                    state.set_part(index, PointPart::Current, current.unwrap_or(0));
                }
                if header >> 34 & 1 != 0 {
                    state.set_part(index, PointPart::Flags, header >> 40);
                }
            }
            state.set_slot_flags(&access.slot_flags);
        }
    }

    /// Leaves `flags` in the loader's slot, as the load that logged them did.
    pub fn apply_slot_flags(&self, flags: &[u8]) {
        if let Some(shared) = &self.persistent_twilight {
            shared.lock().set_slot_flags(flags);
        }
    }

    /// Returns true if we should actually apply hinting.
    ///
    /// The control value program can disable hinting completely. For an
    /// antialiased target, the ClearType `gasp` policy can also disable it.
    pub fn is_enabled(&self) -> bool {
        if self.is_disabled_by_program() {
            return false;
        }
        // A font that clears the ClearType grid fitting flag for this size is
        // asking not to be grid fit at all, whatever the antialiasing.
        if self.cleartype.is_native_enhanced()
            && self.graphics.target.is_smooth()
            && !self.cleartype.policy.grid_fit
        {
            return false;
        }
        true
    }

    /// Returns true if the control value program disabled hinting for the
    /// size.
    ///
    /// The program does this through bit 0 of the instruction control flags.
    pub fn is_disabled_by_program(&self) -> bool {
        self.graphics.instruct_control & 1 != 0
    }

    /// Returns the dropout control left by the control value program.
    ///
    /// It applies to any glyph that does not set its own.
    pub fn dropout_control(&self) -> DropoutControl {
        dropout::from_scan_state(self.graphics.scan_control, self.graphics.scan_type)
    }

    /// Returns the smoothing and grid fitting the font requests at this size.
    pub fn raster_policy(&self) -> RasterPolicy {
        self.cleartype.policy
    }

    /// Returns true if the horizontal offset of a composite component with
    /// `ROUND_XY_TO_GRID` should be rounded to a full pixel.
    pub(crate) fn round_composite_x_offset(&self) -> bool {
        // ClearType positions components on a finer horizontal grid, which
        // the interpreter approximates by not rounding at all. Monochrome
        // rendering and hint reliant fonts keep the full pixel grid.
        self.cleartype.mode == ClearType::Enhanced
            && (!self.graphics.target.is_smooth() || self.cleartype.is_hint_reliant)
    }

    /// FreeType's version 40 interpreter puts the vertical phantom points at
    /// half the advance, except for monochrome and LCD targets.
    pub(crate) fn centers_vertical_phantoms(&self) -> bool {
        self.graphics.target.is_grayscale_cleartype()
    }

    /// Returns true if backward compatibility mode has been activated
    /// by the hinter settings or the `prep` table.
    pub fn backward_compatibility(&self) -> bool {
        // As the glyph program sets it up.
        if self.cleartype.is_hint_reliant {
            false
        } else if self.graphics.target.preserve_linear_metrics() {
            true
        } else if self.graphics.target.is_smooth() {
            (self.graphics.instruct_control & 0x4) == 0
        } else {
            false
        }
    }

    /// Runs the glyph program and returns the dropout control it requests.
    ///
    /// A failing program is an error only when `is_pedantic` is set.
    pub fn hint(
        &self,
        tables: &HintTables,
        outline: &mut HintOutline,
        is_pedantic: bool,
    ) -> Result<DropoutControl, HintError> {
        let mut guard = self.persistent_twilight.as_ref().map(SharedTwilight::lock);
        let mut shared = guard.as_deref_mut();
        // Twilight zone
        if let Some(state) = shared.as_deref() {
            outline
                .twilight_original_scaled
                .copy_from_slice(&state.original);
            outline.twilight_scaled.copy_from_slice(&state.scaled);
            outline.twilight_flags.copy_from_slice(&state.flags);
        } else {
            outline
                .twilight_original_scaled
                .copy_from_slice(&self.twilight_original_scaled);
            outline
                .twilight_scaled
                .copy_from_slice(&self.twilight_scaled);
            outline.twilight_flags.copy_from_slice(&self.twilight_flags);
        }
        let limit = twilight_limit(
            outline.scaled.len(),
            tables.cvt.len(),
            outline.twilight_points.min(outline.twilight_scaled.len()),
        );
        outline.twilight_points = limit;
        let twilight_contours = [limit as u16];
        let mut local_cvt;
        let (log, slot, persistent_cvt): (_, &[u8], &mut [Long]) = match shared.as_deref_mut() {
            Some(TwilightState {
                log,
                slot_flags,
                cvt,
                ..
            }) => (log.as_ref(), slot_flags, cvt),
            None => {
                local_cvt = self.cvt.clone();
                (None, &[], &mut local_cvt)
            }
        };
        let mut twilight = Zone::new(
            &[],
            &mut outline.twilight_original_scaled[..limit],
            &mut outline.twilight_scaled[..limit],
            &mut outline.twilight_flags[..limit],
            &twilight_contours,
        );
        twilight.log = log;
        // Glyph zone
        let phantoms_from = outline.scaled.len().saturating_sub(4);
        let mut glyph = Zone::new(
            outline.unscaled,
            outline.original_scaled,
            outline.scaled,
            outline.flags,
            outline.contours,
        );
        glyph.stale = log.map(|log| StaleWatch {
            from: phantoms_from,
            base: outline.slot_base,
            slot,
            log,
        });
        let value_stack = ValueStack::new(outline.stack, is_pedantic);
        // Writes by an earlier component of the same glyph stay visible
        // (FreeType ChangeLog 2023-01-07, "Reset cvt and storage in context
        // load").
        let cvt = if outline.cvt_live {
            CowSlice::new_mut(outline.cvt)
        } else {
            CowSlice::new_persistent(persistent_cvt, outline.cvt).unwrap()
        };
        let storage = if outline.storage_live {
            CowSlice::new_mut(outline.storage)
        } else {
            CowSlice::new(&self.storage, outline.storage).unwrap()
        };
        let mut engine = Engine::new(
            tables.cvt.len(),
            tables.glyph_count,
            ProgramState::new(tables.fpgm, tables.prep, outline.bytecode, Program::Glyph),
            self.graphics,
            DefinitionState::new(
                DefinitionMap::Ref(&self.functions),
                DefinitionMap::Ref(&self.instructions),
            ),
            cvt,
            storage,
            value_stack,
            twilight,
            glyph,
            self.axis_count,
            outline.coords,
            outline.is_composite,
            self.cleartype,
        );
        // A failure stops the outline only when hinting is pedantic.
        // Otherwise the glyph keeps whatever the program did before it
        // failed, including its dropout control and phantom points, as in
        // FreeType.
        let outcome = engine.run_program(Program::Glyph, is_pedantic);
        let cvt_changed = engine.base_cvt_changed();
        if let (Err(mut error), true) = (outcome, is_pedantic) {
            drop(engine);
            if let (Some(state), true) = (shared.as_deref_mut(), cvt_changed) {
                state.cvt_changes += 1;
            }
            error.glyph_id = Some(outline.glyph_id);
            return Err(error);
        }
        // Scan conversion state is retained, so the glyph program may have
        // changed it from whatever the control value program left.
        let (cvt_live, storage_live) = engine.cvt_storage_live();
        let retained = engine.retained_graphics_state();
        let dropout_control = dropout::from_scan_state(retained.scan_control, retained.scan_type);
        let backward_compatibility = engine.backward_compatibility();
        drop(engine);
        if let Some(state) = shared {
            state.cvt_changes += u64::from(cvt_changed);
            state
                .original
                .copy_from_slice(outline.twilight_original_scaled);
            state.scaled.copy_from_slice(outline.twilight_scaled);
            state.flags.copy_from_slice(outline.twilight_flags);
        }
        outline.cvt_live = cvt_live;
        outline.storage_live = storage_live;
        // If we're not running in backward compatibility mode, capture
        // modified phantom points.
        if !backward_compatibility {
            for (i, p) in (outline.scaled[outline.scaled.len() - 4..])
                .iter()
                .enumerate()
            {
                outline.phantom[i] = *p;
            }
        }
        Ok(dropout_control)
    }

    /// Captures limits, resizes buffers and scales the CVT.
    fn setup(&mut self, tables: &HintTables, scale: i32, coords: &[F2Dot14]) {
        let axis_count = tables.axis_count;
        self.functions.clear();
        self.functions
            .resize(tables.max_function_defs as usize, Definition::default());
        self.instructions
            .resize(tables.max_instruction_defs as usize, Definition::default());
        self.cvt.clear();
        let cvt = tables.cvt;
        if let Some(cvar) = &tables.cvar {
            // First accumulate all the deltas in 16.16
            let mut values = vec![0i32; cvt.len()];
            let _ = cvar.deltas(axis_count, coords, &mut values);
            // Now add the base CVT values
            for (value, base_value) in values.iter_mut().zip(cvt.iter()) {
                // Deltas are converted from 16.16 to 26.6
                // See <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/truetype/ttgxvar.c#L3822>
                let delta = Fixed::from_bits(*value).to_f26dot6().to_bits();
                let base_value = base_value.get() as i32 * 64;
                *value = base_value + delta;
            }
            self.cvt.extend(values.into_iter().map(Long::from));
        } else {
            // CVT values are converted to 26.6 on load
            // See <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/truetype/ttpload.c#L350>
            self.cvt
                .extend(cvt.iter().map(|value| Long::from(value.get() as i32) * 64));
        }
        // More weird scaling. This is due to the fact that CVT values are
        // already in 26.6
        // See <https://gitlab.freedesktop.org/freetype/freetype/-/blob/57617782464411201ce7bbc93b086c1b4d7d84a5/src/truetype/ttobjs.c#L996>
        // FreeType 2.13.3 and later divide by 64 before scaling (ChangeLog
        // 2024-07-19); the older order rounds some entries 1/64 px lower.
        let scale = Fixed::from_bits(scale);
        for value in &mut self.cvt {
            *value = Long::from((Fixed::from_bits((*value / 64) as i32) * scale).to_bits());
        }
        self.storage.clear();
        self.storage.resize(tables.max_storage as usize, 0);
        let max_twilight_points = tables.max_twilight_points as usize;
        self.twilight_scaled.clear();
        self.twilight_scaled
            .resize(max_twilight_points, Default::default());
        self.twilight_original_scaled.clear();
        self.twilight_original_scaled
            .resize(max_twilight_points, Default::default());
        self.twilight_flags.clear();
        self.twilight_flags
            .resize(max_twilight_points, Default::default());
        self.axis_count = axis_count;
        self.max_stack = tables.max_stack_elements as usize;
        self.graphics = RetainedGraphicsState::default();
    }
}

#[cfg(test)]
impl HintInstance {
    /// Enable instruct control bit 1 which effectively disables hinting.
    ///
    /// This mimics what the `prep` table might do for various configurations
    /// and font sizes. Used for testing.    
    pub fn simulate_prep_flag_suppress_hinting(&mut self) {
        self.graphics.instruct_control |= 1;
    }
}

#[cfg(test)]
mod tests {
    use super::{super::super::Outlines, HintInstance};
    use read_fonts::{types::F2Dot14, FontRef};

    #[test]
    fn scaled_cvar_cvt() {
        let font = FontRef::new(font_test_data::CVAR).unwrap();
        let outlines = Outlines::new(&font).unwrap();
        let mut instance = HintInstance::default();
        let coords = [0.5, -0.5].map(F2Dot14::from_f32);
        let ppem = 16;
        // ppem * 64 / upem
        let scale = 67109;
        instance
            .reconfigure(
                &outlines.hint_tables(),
                scale,
                ppem,
                Default::default(),
                &coords,
                Default::default(),
            )
            .unwrap();
        let expected = [
            778, 10, 731, 0, 731, 10, 549, 10, 0, 0, 0, -10, 0, -10, -256, -10, 0, 0, 0, 0, 0, 0,
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 95, 137, 99, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
            0, 0, 0, 0, 0, 0, 60, 0, 81, 0, 0, 0, 0, 0, 51, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ];
        assert_eq!(&instance.cvt, &expected);
    }
}
