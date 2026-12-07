//! Test seam for the relationship cache: a Python callable that runs once at a named point of
//! a `_Relationships` operation, with no Rust lock held, so a test can force the interleaving.

#[cfg(feature = "test-hooks")]
mod armed {
    use parking_lot::Mutex;
    use pyo3::prelude::*;

    static ARMED: Mutex<Option<(String, Py<PyAny>)>> = Mutex::new(None);

    pub fn fire(py: Python<'_>, point: &str) -> PyResult<()> {
        let taken = {
            let mut slot = ARMED.lock();
            match slot.as_ref() {
                Some((at, _)) if at == point => slot.take(),
                _ => None,
            }
        };
        match taken {
            Some((_, callback)) => callback.call0(py).map(drop),
            None => Ok(()),
        }
    }

    /// Runs `callback` once, the next time an operation reaches `point` (`"pop"`: a relationship
    /// has left the package and the cache is untouched; `"read"`: a relationship has been read
    /// from the package and not yet cached; `"publish"`: a relationship to a managed part is in
    /// the package and has no object yet; `"moved"`: an element has moved into another document
    /// and the elements that stand for its nodes do not say so yet; `"reload"`: a package read
    /// again has its new graph and the objects of the replaced one do not own it yet; `"cut"`: a
    /// removed relationship has cut parts off and nothing has taken them over; `"handed"`: parts
    /// are managed and their sources do not all hold their relationship objects yet; `"adopt"`: a
    /// part joining the package has not moved its relationships in yet; `"copied"`: a copy of
    /// another package's part is in the package and nothing relates it yet); `None` disarms.
    #[guard_macros::guarded]
    #[crate::kit::pyfunction]
    #[pyo3(signature = (point, callback=None))]
    pub fn _rels_gap_for_test(point: String, callback: Option<Py<PyAny>>) {
        let old = {
            let mut slot = ARMED.lock();
            std::mem::replace(&mut *slot, callback.map(|c| (point, c)))
        };
        drop(old);
    }
}

#[cfg(feature = "test-hooks")]
pub(crate) use armed::{_rels_gap_for_test_kit, fire};

#[cfg(not(feature = "test-hooks"))]
#[inline(always)]
pub(crate) fn fire(_py: pyo3::Python<'_>, _point: &str) -> pyo3::PyResult<()> {
    Ok(())
}
