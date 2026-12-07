//! Control value table.

use super::{cow_slice::CowSlice, HintErrorKind, Long};

/// Backing store for the control value table.
///
/// This is just a wrapper for [`CowSlice`] that converts out of bounds
/// accesses to appropriate errors.
pub struct Cvt<'a>(CowSlice<'a>);

impl Cvt<'_> {
    pub fn get(&self, index: usize) -> Result<Long, HintErrorKind> {
        self.0
            .get(index)
            .ok_or(HintErrorKind::InvalidCvtIndex(index))
    }

    pub fn set(&mut self, index: usize, value: Long) -> Result<(), HintErrorKind> {
        self.0
            .set(index, value)
            .ok_or(HintErrorKind::InvalidCvtIndex(index))
    }

    /// Writes to the table the glyph started from, as WCVTF does.
    pub fn set_base(&mut self, index: usize, value: Long) -> Result<(), HintErrorKind> {
        self.0
            .set_base(index, value)
            .ok_or(HintErrorKind::InvalidCvtIndex(index))
    }

    pub fn base_changed(&self) -> bool {
        self.0.base_changed()
    }

    pub fn is_mut(&self) -> bool {
        self.0.is_mut()
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }
}

impl<'a> From<CowSlice<'a>> for Cvt<'a> {
    fn from(value: CowSlice<'a>) -> Self {
        Self(value)
    }
}
