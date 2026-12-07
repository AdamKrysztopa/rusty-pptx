//! TrueType hinting.

mod call_stack;
mod cleartype;
mod cow_slice;
mod cvt;
mod definition;
mod dropout;
mod engine;
mod graphics;
mod instance;
mod math;
mod program;
mod projection;
mod round;
mod storage;
mod value_stack;
mod zone;

use super::super::Target;

pub use cleartype::{ClearType, ClearTypeState, RasterPolicy};
pub use read_fonts::model::glyph::outline::DropoutControl;

use read_fonts::{
    tables::{cvar::Cvar, glyf::PointFlags},
    types::{BigEndian, F26Dot6, F2Dot14, GlyphId, Point},
};

// What can go wrong reading bytecode is the font format's, so read-fonts
// states it; this interpreter reports it.
pub use instance::{HintInstance, TwilightAccess, TwilightPool};
pub use read_fonts::tables::glyf::bytecode::HintError;
pub(crate) use read_fonts::tables::glyf::bytecode::HintErrorKind;

/// FreeType's `FT_Long`, the width of the interpreter stack: 64 bits on LP64
/// platforms (macOS, Linux), 32 bits on Windows.
#[cfg(not(windows))]
pub type Long = i64;
#[cfg(windows)]
pub type Long = i32;

/// The tables the interpreter reads from a font.
///
/// The tables are borrowed, so the interpreter is the same whether a
/// [`FontRef`](crate::FontRef) or a [`Font`](crate::font::Font) supplies
/// them.
#[derive(Clone, Default, yoke::Yokeable)]
pub struct HintTables<'a> {
    pub fpgm: &'a [u8],
    pub prep: &'a [u8],
    pub cvt: &'a [BigEndian<i16>],
    pub cvar: Option<Cvar<'a>>,
    pub max_function_defs: u16,
    pub max_instruction_defs: u16,
    pub max_twilight_points: u16,
    pub max_stack_elements: u16,
    pub max_storage: u16,
    /// The glyph count of the face, which bounds the loops a program may run.
    pub glyph_count: u32,
    /// The number of variation axes, used to size the `cvar` deltas.
    pub axis_count: u16,
}

/// Outline data that is passed to the hinter.
pub struct HintOutline<'a> {
    pub glyph_id: GlyphId,
    pub unscaled: &'a [Point<i32>],
    pub scaled: &'a mut [Point<F26Dot6>],
    pub original_scaled: &'a mut [Point<F26Dot6>],
    pub flags: &'a mut [PointFlags],
    pub contours: &'a [u16],
    pub phantom: &'a mut [Point<F26Dot6>],
    pub bytecode: &'a [u8],
    pub stack: &'a mut [Long],
    pub cvt: &'a mut [Long],
    pub storage: &'a mut [Long],
    pub twilight_scaled: &'a mut [Point<F26Dot6>],
    pub twilight_original_scaled: &'a mut [Point<F26Dot6>],
    pub twilight_flags: &'a mut [PointFlags],
    pub is_composite: bool,
    /// Where the zone's points start in the flags FreeType's loader keeps.
    pub slot_base: usize,
    pub cvt_live: bool,
    pub storage_live: bool,
    /// Twilight points the programs of this load may still use; FreeType's
    /// TT_Run_Context only lowers it until the next glyph load.
    pub twilight_points: usize,
    pub coords: &'a [F2Dot14],
}
