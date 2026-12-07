//! Copy-on-write buffer for CVT and storage area.

use super::Long;

/// Backing store for the CVT and storage area.
///
/// The CVT and storage area are initialized in the control value program
/// with values that are relevant to a particular size and hinting
/// configuration. However, some fonts contain code in glyph programs
/// that write to these buffers. Any modifications made in a glyph program
/// should not affect future glyphs, but they do persist across the
/// components of one composite glyph, as in FreeType 2.13 and later. To
/// solve this problem, a copy of the buffer is made on the first write in a
/// glyph program and all changes are discarded when the glyph is done.
///
/// For more context, see <https://gitlab.freedesktop.org/freetype/freetype/-/merge_requests/23>
///
/// # Implementation notes
///
/// The current implementation defers the copy but not the allocation. This
/// is to support the guarantee of no heap allocation when operating on user
/// provided memory. Investigation of hinted Noto fonts suggests that writing
/// to CVT/Storage in glyph programs is common for ttfautohinted fonts so the
/// speculative allocation is likely worthwhile.
pub struct CowSlice<'a> {
    base: Base<'a>,
    data_mut: &'a mut [Long],
    /// True if we've initialized the mutable slice
    use_mut: bool,
    /// Set when [`set_base`](Self::set_base) changed a value of the base.
    base_changed: bool,
}

enum Base<'a> {
    Shared(&'a [Long]),
    Persistent(&'a mut [Long]),
}

impl Base<'_> {
    fn slice(&self) -> &[Long] {
        match self {
            Base::Shared(data) => data,
            Base::Persistent(data) => data,
        }
    }
}

impl<'a> CowSlice<'a> {
    /// Creates a new copy-on-write slice with the given buffers.
    ///
    /// The `data` buffer is expected to contain the initial data and the content
    /// of `data_mut` is ignored unless the [`set`](Self::set) method is called
    /// in which case a copy will be made from `data` to `data_mut` and the
    /// mutable buffer will be used for all further access.
    ///
    /// Returns [`CowSliceSizeMismatchError`] if `data.len() != data_mut.len()`.
    pub fn new(
        data: &'a [Long],
        data_mut: &'a mut [Long],
    ) -> Result<Self, CowSliceSizeMismatchError> {
        Self::with_base(Base::Shared(data), data_mut)
    }

    /// Like [`new`](Self::new), for a base that [`set_base`](Self::set_base) writes
    /// to in place.
    pub fn new_persistent(
        data: &'a mut [Long],
        data_mut: &'a mut [Long],
    ) -> Result<Self, CowSliceSizeMismatchError> {
        Self::with_base(Base::Persistent(data), data_mut)
    }

    fn with_base(
        base: Base<'a>,
        data_mut: &'a mut [Long],
    ) -> Result<Self, CowSliceSizeMismatchError> {
        if base.slice().len() != data_mut.len() {
            return Err(CowSliceSizeMismatchError(
                base.slice().len(),
                data_mut.len(),
            ));
        }
        Ok(Self {
            base,
            data_mut,
            use_mut: false,
            base_changed: false,
        })
    }

    /// Creates a new copy-on-write slice with the given mutable buffer.
    ///
    /// This avoids an extra copy and allocation in contexts where the data is
    /// already assumed to be mutable (i.e. when executing `fpgm` and `prep`
    /// programs).
    pub fn new_mut(data_mut: &'a mut [Long]) -> Self {
        Self {
            use_mut: true,
            base: Base::Shared(&[]),
            data_mut,
            base_changed: false,
        }
    }

    /// Returns the value at the given index.
    ///
    /// If mutable data has been initialized, reads from that buffer. Otherwise
    /// reads from the base.
    pub fn get(&self, index: usize) -> Option<Long> {
        if self.use_mut {
            self.data_mut.get(index).copied()
        } else {
            self.base.slice().get(index).copied()
        }
    }

    /// Writes a value to the given index.
    ///
    /// If the mutable buffer hasn't been initialized, first performs a full
    /// buffer copy.
    pub fn set(&mut self, index: usize, value: Long) -> Option<()> {
        // Copy from the base to the mutable buffer if we haven't already
        if !self.use_mut {
            self.data_mut.copy_from_slice(self.base.slice());
            self.use_mut = true;
        }
        *self.data_mut.get_mut(index)? = value;
        Some(())
    }

    /// Writes a value to the given index of the base the copy is made from, as
    /// FreeType's WCVTF does: every later reader sees it, and it outlives the
    /// load. Once the copy exists the write goes to the copy.
    pub fn set_base(&mut self, index: usize, value: Long) -> Option<()> {
        match &mut self.base {
            Base::Persistent(data) if !self.use_mut => {
                let slot = data.get_mut(index)?;
                self.base_changed |= *slot != value;
                *slot = value;
                Some(())
            }
            _ => self.set(index, value),
        }
    }

    /// Whether [`set_base`](Self::set_base) changed a value of the base.
    pub fn base_changed(&self) -> bool {
        self.base_changed
    }

    pub fn is_mut(&self) -> bool {
        self.use_mut
    }

    pub fn len(&self) -> usize {
        if self.use_mut {
            self.data_mut.len()
        } else {
            self.base.slice().len()
        }
    }
}

/// Error returned when the sizes of the immutable and mutable buffers
/// mismatch when constructing a [`CowSlice`].
#[derive(Clone, Debug)]
pub struct CowSliceSizeMismatchError(usize, usize);

impl std::fmt::Display for CowSliceSizeMismatchError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "size mismatch for immutable and mutable buffers: data.len() = {}, data_mut.len() = {}",
            self.0, self.1
        )
    }
}

#[cfg(test)]
mod tests {
    use super::{CowSlice, CowSliceSizeMismatchError};

    #[test]
    fn size_mismatch_error() {
        let data_mut = &mut [0, 0];
        let result = CowSlice::new(&[1, 2, 3], data_mut);
        assert!(matches!(result, Err(CowSliceSizeMismatchError(3, 2))))
    }

    #[test]
    fn copy_on_write() {
        let data = std::array::from_fn::<_, 16, _>(|i| i as i32);
        let mut data_mut = [0i32; 16];
        let mut slice = CowSlice::new(&data, &mut data_mut).unwrap();
        // Not mutable yet
        assert!(!slice.use_mut);
        for i in 0..data.len() {
            assert_eq!(slice.get(i).unwrap(), i as i32);
        }
        // Modify all values
        for i in 0..data.len() {
            let value = slice.get(i).unwrap();
            slice.set(i, value * 2).unwrap();
        }
        // Now we're mutable
        assert!(slice.use_mut);
        for i in 0..data.len() {
            assert_eq!(slice.get(i).unwrap(), i as i32 * 2);
        }
    }

    #[test]
    fn out_of_bounds() {
        let data_mut = &mut [1, 2];
        let slice = CowSlice::new_mut(data_mut);
        assert_eq!(slice.get(0), Some(1));
        assert_eq!(slice.get(1), Some(2));
        assert_eq!(slice.get(2), None);
    }
}

#[cfg(test)]
mod base_tests {
    use super::CowSlice;

    #[test]
    fn base_writes_land_in_place_until_the_copy_exists() {
        let mut base = [1, 2, 3, 4];
        let mut copy = [0; 4];
        let mut slice = CowSlice::new_persistent(&mut base, &mut copy).unwrap();
        slice.set_base(1, 20).unwrap();
        slice.set_base(1, 20).unwrap();
        assert_eq!(slice.get(1), Some(20));
        assert!(slice.base_changed());
        slice.set(2, 30).unwrap();
        slice.set_base(3, 40).unwrap();
        assert_eq!(slice.get(3), Some(40));
        drop(slice);
        assert_eq!(base, [1, 20, 3, 4]);
        assert_eq!(copy, [1, 20, 30, 40]);
    }

    #[test]
    fn a_write_that_changes_nothing_is_no_change() {
        let mut base = [1, 2];
        let mut copy = [0; 2];
        let mut slice = CowSlice::new_persistent(&mut base, &mut copy).unwrap();
        slice.set_base(0, 1).unwrap();
        assert!(!slice.base_changed());
    }
}
