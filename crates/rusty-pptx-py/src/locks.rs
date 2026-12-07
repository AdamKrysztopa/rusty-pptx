//! Slots that hold Python objects. Dropping a `Py` runs `__del__`, which may call straight back into
//! the object being edited, so a replaced or removed value must outlive the guard that exposed it.

use parking_lot::Mutex;

/// Stores `value` and hands back what it replaced; the caller drops that once no lock is held.
#[must_use = "dropping the displaced value inside the call chain keeps its finalizer under the lock"]
pub(crate) fn put<T>(slot: &Mutex<T>, value: T) -> T {
    std::mem::replace(&mut *slot.lock(), value)
}
