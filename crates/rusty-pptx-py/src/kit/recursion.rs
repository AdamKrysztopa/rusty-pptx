//! Python's recursion accounting for native code: one depth, charged once.
//!
//! python-pptx recurses through Python frames and raises `RecursionError` when they pass
//! `sys.getrecursionlimit()`. Native code replaces those frames in two ways, and both are charged
//! here:
//!
//! * a walk with an explicit stack ([`RecursionScope`], [`FrameStack`]) charges one unit per level
//!   of the recursion it replaces, so a structure of any depth either answers or raises the same
//!   error at the same depth, and the C stack never grows with the data. A level is heap, not
//!   stack, so a level takes no C unit: the charge that bounds the C stack is the walk's entry. The
//!   levels a caller of the walk stands for are added with [`with_extra`];
//! * a native function user Python can enter again ([`Reentry`], [`CUnits`]) is C stack the
//!   interpreter does not see. From CPython 3.12 the C recursion limit counts apart from the frame
//!   limit, and a native level between two Python levels spends more stack than the one unit the
//!   interpreter's own entry takes. Such an entry takes both charges: C units, given back on drop,
//!   and a place in the virtual depth. Every `#[pymethods]` function, `#[pyfunction]` and closure
//!   handed to Python takes them first, through `guard_macros` (the explicit attribute above each
//!   `kit::pymethods`, `kit::pyfunction` and `kit::mixin`) or [`guarded_closure`].
//!
//! Before CPython 3.12 one counter holds the frames and the C calls, so the units a native entry
//! holds there are the count upstream's Python frames and builtin calls would have, not stack (the
//! stack is [`check_stack`]'s): each [`Form`] holds what its own entry leaves out of that count
//! ([`legacy_units`]), a body names the builtin calls it replaces, and a walk's depth constants take
//! the value measured for 3.9 and 3.10 or for 3.11 ([`per_interpreter`]). 3.11 counts a builtin call
//! only until its instruction has specialized; the depths here are a cold process's.
//!
//! Where the interpreter keeps the number of Python frames still allowed (CPython 3.12 and later) it
//! is read from the thread state, found once at start-up ([`calibrate`]); otherwise every count asks
//! the Python stack.
//!
//! `Py_EnterRecursiveCall` and `Py_LeaveRecursiveCall` are named in this file only.
//! Every guard type is `!Send`: it belongs to the thread whose counters it holds.

#![allow(clippy::disallowed_methods)]

use std::cell::Cell;
use std::marker::PhantomData;

use pyo3::exceptions::{PyRecursionError, PyValueError};
use pyo3::ffi;
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::PyString;

/// The counters of one thread, in one thread-local so that an entry reaches them with one lookup.
struct Tls {
    /// Native entries that stand for a Python frame upstream on this thread, and the links their
    /// loops walk ([`Hops`]): what the interpreter's own frame count lacks. [`Reentry`] compares it
    /// with the limit.
    nested: Cell<usize>,
    /// What the innermost entry running counts as: the counter that holds its frame says where a
    /// walk beneath it has to leave it out.
    entry: Cell<Entry>,
    /// Links of loops that stand for frames in `nested` with no entry of the interpreter's counter
    /// behind them: before 3.11 the frames and links a check of the virtual depth has to add up are
    /// those, since every entry holds a unit of the counter itself.
    hopped: Cell<usize>,
    /// Python frames of upstream's callers that native code does not have: what [`with_extra`]
    /// adds. A walk's base is the Python frames plus this.
    extra: Cell<usize>,
    /// Lowest address of this thread's stack, 0 where the platform does not say.
    stack_low: Cell<usize>,
}

thread_local! {
    static TLS: Tls = const {
        Tls {
            nested: Cell::new(0),
            entry: Cell::new(Entry::Framed),
            hopped: Cell::new(0),
            extra: Cell::new(0),
            stack_low: Cell::new(UNKNOWN),
        }
    };
}

struct Field<T: 'static>(fn(&Tls) -> &Cell<T>);

impl<T: 'static> Field<T> {
    #[inline]
    fn with<R>(&self, f: impl FnOnce(&Cell<T>) -> R) -> R {
        TLS.with(|t| f((self.0)(t)))
    }
}

static NESTED: Field<usize> = Field(|t| &t.nested);
static ENTRY: Field<Entry> = Field(|t| &t.entry);
static HOPPED: Field<usize> = Field(|t| &t.hopped);
static EXTRA: Field<usize> = Field(|t| &t.extra);

type ThisThread = PhantomData<*mut ()>;

/// What a native entry stands for upstream, which fixes what it costs before CPython 3.12
/// ([`legacy_units`]); from 3.12 every form but the iterator and the forwarded body takes
/// [`REENTRY_UNITS`].
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Form {
    /// A builtin function or method the interpreter enters through a call: it counts that call.
    Function,
    /// A getter, setter or deleter, which the interpreter reaches without counting a call.
    Accessor,
    /// A special method called through a type slot, which the interpreter also does not count.
    Slot,
    /// A special method upstream has in C: no Python frame stands behind it.
    Native,
    /// The generated `__next__` of a kit iterator.
    Iterator,
    /// The native body of a generated Python function.
    Forwarded,
    /// A plain attribute upstream.
    Frameless,
}

/// The interpreters whose depths differ: how one counts a lap of Python code.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Range {
    /// CPython 3.12 and later: C calls and Python frames are counted apart.
    Separate,
    /// One counter; a builtin call stops counting once its instruction has specialized.
    Shared311,
    /// One counter that every builtin call counts in: CPython 3.9 and 3.10.
    Shared39,
}

static RANGE: std::sync::atomic::AtomicU8 = std::sync::atomic::AtomicU8::new(0);

fn range() -> Range {
    match RANGE.load(std::sync::atomic::Ordering::Relaxed) {
        1 => Range::Shared311,
        2 => Range::Shared39,
        _ => Range::Separate,
    }
}

/// Whether this interpreter counts C calls and Python frames in one counter (before CPython 3.12).
pub fn is_legacy() -> bool {
    range() != Range::Separate
}

/// A depth a walk takes on CPython 3.12 and later, on 3.11, and on 3.9 and 3.10. Before 3.12 the
/// real calls a walk makes below a virtual level count in the same counter as the level, and the
/// Python code upstream runs there is deeper than the native code that replaces it. The 3.11 values
/// are measured on 3.11.18: first calls for a process's first failing depth.
pub fn per_interpreter(modern: usize, py311: usize, py39: usize) -> usize {
    match range() {
        Range::Separate => modern,
        Range::Shared311 => py311,
        Range::Shared39 => py39,
    }
}

/// The units a native entry of a form holds before CPython 3.12, on top of the one the
/// interpreter's own call of it counts (a builtin function or method, a slot called through a
/// type's `tp_call`) or does not (a getter, a slot called directly), against the one frame the
/// Python function upstream has. Negative: the interpreter's own entry is given back, for the
/// native body behind a generated Python function, whose frame and call count twice. Measured on
/// CPython 3.9.25 and 3.11.18, which need the same table, against the Python class with the same
/// structure (`tests/kit/test_recursion_legacy.py`).
const fn legacy_units(form: Form) -> isize {
    match form {
        Form::Function | Form::Iterator | Form::Frameless | Form::Native => 0,
        Form::Accessor | Form::Slot => 1,
        Form::Forwarded => -1,
    }
}

/// Where the frame an entry stands for is counted.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Entry {
    /// [`NESTED`]: a native getter, which upstream's function has no interpreter frame for.
    Framed,
    /// The interpreter's own count: the native body of a generated Python function
    /// ([`Reentry::enter_forwarded_attached`]), whose function is the frame.
    Forwarded,
    /// Neither: a plain attribute upstream, which enters no frame.
    Frameless,
}

/// C units one native level holds while user Python runs below it (from CPython 3.12; see
/// [`legacy_units`] for the older interpreters), on top of the ones the interpreter takes to enter
/// that Python. Measured on macOS arm64 with CPython 3.13.11
/// (`design-recursion-guard.md`): a lap through a native accessor and a `__getattr__` costs 2576 B
/// and the interpreter charges it 3 units; python-pptx's lap costs 848 B for 2 units, 424 B a unit.
/// The native chain must not need more stack than python-pptx's to reach `RecursionError`:
/// ceil(2576 / 424) - 3 = 4 units, where 3 misses by 1.3 % and the main stack overflowed at 3246
/// levels with none.
pub const REENTRY_UNITS: usize = 4;

/// C units of the generated `__next__` of a kit iterator: the generator frame it stands for is
/// kept (a virtual frame), and the level holds one unit less than an accessor. Measured with a
/// chain of Python generators over native iterators (`tests/kit/test_iter_units.py`): three units
/// keep the first failing depth of the chains upstream's `Table.iter_cells` sits in
/// (`tests/test_t23_regressions.py`), four move it away from upstream's by a sixth.
pub const ITERATOR_UNITS: usize = 3;

/// The units of a native body that a generated Python function calls (a `#[kit::mixin]` member).
/// The interpreter's counter takes two entries for that function, one to evaluate it and one for
/// its call of the native function, which a direct native entry did not cost, so the body takes two
/// units less and a level costs what the native entry it replaces cost (`tests/kit/test_k1_contract.py`
/// measures a recursing `__init__` against a native one: 1249 levels at limit 10000 for both).
pub const FORWARDED_UNITS: usize = REENTRY_UNITS - 2;

/// Runs `f` with `n` more levels below it: the Python frames of upstream's callers that native
/// code does not have. The levels are given back when `f` returns or unwinds.
pub fn with_extra<T>(n: usize, f: impl FnOnce() -> T) -> T {
    struct Back(usize);
    impl Drop for Back {
        fn drop(&mut self) {
            EXTRA.with(|v| v.set(v.get() - self.0));
        }
    }
    EXTRA.with(|v| v.set(v.get() + n));
    let _back = Back(n);
    f()
}

/// Native entries and loop links standing for Python frames on this thread now.
pub fn native_frames() -> usize {
    NESTED.with(Cell::get)
}

pub fn recursion_error() -> PyErr {
    PyRecursionError::new_err("maximum recursion depth exceeded")
}

/// `sys.getrecursionlimit()`.
fn recursion_limit() -> usize {
    // SAFETY: reads the interpreter's limit; the GIL is held by every caller.
    usize::try_from(unsafe { ffi::Py_GetRecursionLimit() }).unwrap_or(0)
}

static GETFRAME: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

fn getframe<'py>(py: Python<'py>) -> PyResult<&'py Bound<'py, PyAny>> {
    GETFRAME
        .get(py)
        .map(|f| f.bind(py))
        .ok_or_else(|| pyo3::exceptions::PyRuntimeError::new_err("sys._getframe is not bound"))
}

/// Binds `sys._getframe` from the verified `sys` module, taking the C function of its own method
/// table so a replaced attribute is never called.
pub(crate) fn bind_getframe(py: Python<'_>, sys: &Bound<'_, PyModule>) -> PyResult<()> {
    let function = match crate::convert::sys_c_function(py, sys, c"_getframe")? {
        Some(f) => f,
        None => sys.getattr("_getframe")?.unbind(),
    };
    let _ = GETFRAME.set(py, function);
    Ok(())
}

/// Whether the Python stack of the caller holds at least `n` frames (the one running the native
/// call counts as the first).
fn depth_reaches(py: Python<'_>, n: usize) -> PyResult<bool> {
    if n == 0 {
        return Ok(true);
    }
    match getframe(py)?.call1((n - 1,)) {
        Ok(_) => Ok(true),
        Err(error) if error.is_instance_of::<PyValueError>(py) => Ok(false),
        Err(error) => Err(error),
    }
}

/// Python frames on the stack of the caller, counting the one running the native call: found by
/// doubling and bisecting `sys._getframe`, which costs the same at depth 10 and at depth 400.
fn python_depth_probe(py: Python<'_>) -> PyResult<usize> {
    let mut high = 16;
    let mut low = 0;
    while depth_reaches(py, high)? {
        low = high;
        high *= 2;
    }
    while high - low > 1 {
        let middle = low + (high - low) / 2;
        if depth_reaches(py, middle)? {
            low = middle;
        } else {
            high = middle;
        }
    }
    Ok(low)
}

/// One entry of the interpreter's own recursion counter, or the error it raises when full.
pub fn enter_c_unit(py: Python<'_>) -> PyResult<()> {
    // SAFETY: the call only touches the interpreter's recursion counter; the GIL is held.
    if unsafe { ffi::Py_EnterRecursiveCall(c"".as_ptr()) } != 0 {
        return Err(PyErr::fetch(py));
    }
    Ok(())
}

/// [`enter_c_unit`] for code that holds no `Python` token but runs under the GIL.
fn enter_c_unit_attached() -> PyResult<()> {
    // SAFETY: only called from code that runs under the GIL.
    enter_c_unit(unsafe { Python::assume_attached() })
}

/// Gives back one unit taken by [`enter_c_unit`] on this thread.
fn leave_c_unit() {
    // SAFETY: balances an entry made on this thread by `enter_c_unit` or `enter_c_unit_attached`.
    unsafe { ffi::Py_LeaveRecursiveCall() };
}

/// `n` entries of the interpreter's C recursion counter, held until the value is dropped: for a
/// native level that user Python can enter again but that is not a frame upstream has. A level that
/// also stands for an upstream frame is a [`Reentry`].
pub struct CUnits {
    taken: usize,
    _thread: ThisThread,
}

impl CUnits {
    pub fn enter(py: Python<'_>, n: usize) -> PyResult<CUnits> {
        let mut held = CUnits {
            taken: 0,
            _thread: PhantomData,
        };
        for _ in 0..n {
            enter_c_unit(py)?;
            held.taken += 1;
        }
        Ok(held)
    }
}

impl Drop for CUnits {
    fn drop(&mut self) {
        (0..self.taken).for_each(|_| leave_c_unit());
    }
}

/// `obj.name()` for a body that keeps upstream's call of a special method (`x.__len__()`). Where a
/// native class answers, the interpreter counts the call of its slot wrapper and the slot's entry
/// then holds the frame, where upstream's call of a Python method counts its frame alone: before
/// CPython 3.12 the wrapper's call is given back.
pub fn call_kept<'py>(
    obj: &Bound<'py, PyAny>,
    name: &Bound<'py, PyString>,
) -> PyResult<Bound<'py, PyAny>> {
    let method = obj.getattr(name)?;
    let _credit = (is_legacy() && is_native_slot(&method)?).then(Credit::take);
    method.call0()
}

/// Whether `method` is the bound slot wrapper of one of this module's classes.
fn is_native_slot(method: &Bound<'_, PyAny>) -> PyResult<bool> {
    if method.get_type().name()? != "method-wrapper" {
        return Ok(false);
    }
    let module = method.getattr("__objclass__")?.getattr("__module__")?;
    Ok(module
        .cast::<PyString>()
        .is_ok_and(|m| m.to_cow().is_ok_and(|m| m.starts_with("rusty_pptx"))))
}

/// One entry of the interpreter's C counter given back while the value is held: for a shim that the
/// interpreter calls through `tp_call` (one entry it took) and that calls the function an upstream
/// caller would have called directly, so a call through the shim costs what the direct call cost.
pub struct Credit {
    _thread: ThisThread,
}

impl Credit {
    pub fn take() -> Credit {
        leave_c_unit();
        Credit {
            _thread: PhantomData,
        }
    }
}

impl Drop for Credit {
    fn drop(&mut self) {
        // The entry released in `take` is free again, so this cannot reach the limit.
        let _ = enter_c_unit_attached();
    }
}

/// Stack left to a thread below which a guarded entry raises `RecursionError`: 25 native laps of
/// 2.6 KB, room for the interpreter to build the exception and unwind.
const RESERVE: usize = 64 * 1024;

const UNKNOWN: usize = usize::MAX;

/// Bytes the arguments and the environment take at the top of the main thread's stack: the size
/// the platform reports for that stack counts from below them, so they are stack the frames never
/// get (a test that hands a megabyte of JSON to a child in `argv` loses a megabyte).
#[cfg(any(target_os = "macos", target_os = "linux", target_os = "android"))]
fn main_thread_arguments() -> usize {
    let words = std::env::args_os().count() + std::env::vars_os().count();
    let strings: usize = std::env::args_os().map(|a| a.len() + 1).sum::<usize>()
        + std::env::vars_os()
            .map(|(k, v)| k.len() + v.len() + 2)
            .sum::<usize>();
    strings + words * std::mem::size_of::<usize>()
}

#[cfg(target_os = "macos")]
fn thread_stack_low() -> Option<usize> {
    // SAFETY: both calls only read the calling thread's own descriptor.
    unsafe {
        let thread = libc::pthread_self();
        let top = libc::pthread_get_stackaddr_np(thread) as usize;
        let low = top.checked_sub(libc::pthread_get_stacksize_np(thread))?;
        let main = libc::pthread_main_np() == 1;
        Some(low + if main { main_thread_arguments() } else { 0 })
    }
}

#[cfg(any(target_os = "linux", target_os = "android"))]
fn thread_stack_low() -> Option<usize> {
    // SAFETY: `attr` is initialised by `pthread_getattr_np` before it is read and destroyed after.
    unsafe {
        let mut attr: libc::pthread_attr_t = std::mem::zeroed();
        if libc::pthread_getattr_np(libc::pthread_self(), &mut attr) != 0 {
            return None;
        }
        let mut address = std::ptr::null_mut();
        let mut size = 0;
        let status = libc::pthread_attr_getstack(&attr, &mut address, &mut size);
        libc::pthread_attr_destroy(&mut attr);
        let main = libc::syscall(libc::SYS_gettid) == libc::c_long::from(libc::getpid());
        (status == 0).then_some(address as usize + if main { main_thread_arguments() } else { 0 })
    }
}

#[cfg(windows)]
fn thread_stack_low() -> Option<usize> {
    unsafe extern "system" {
        fn GetCurrentThreadStackLimits(low: *mut usize, high: *mut usize);
    }
    let (mut low, mut high) = (0, 0);
    // SAFETY: fills two integers; available from Windows 8.
    unsafe { GetCurrentThreadStackLimits(&mut low, &mut high) };
    (low != 0).then_some(low)
}

#[cfg(not(any(
    target_os = "macos",
    target_os = "linux",
    target_os = "android",
    windows
)))]
fn thread_stack_low() -> Option<usize> {
    None
}

/// Raises `RecursionError`, as CPython does, when this thread has less than [`RESERVE`] of stack
/// left: units count levels, not bytes, and a thread of 1 MiB runs out within the default limit.
#[inline]
pub fn check_stack() -> PyResult<()> {
    TLS.with(check_stack_in)
}

#[inline(always)]
fn check_stack_in(tls: &Tls) -> PyResult<()> {
    let low = {
        let mut low = tls.stack_low.get();
        if low == UNKNOWN {
            low = thread_stack_low().unwrap_or(0);
            tls.stack_low.set(low);
        }
        low
    };
    if low == 0 {
        return Ok(());
    }
    let here = 0u8;
    if (&raw const here as usize).saturating_sub(low) < RESERVE {
        return Err(recursion_error());
    }
    Ok(())
}

/// Links of a loop that upstream writes as recursion that are not counted against the limit while
/// the Python stack is known to be at least this far below it, when the interpreter's counter
/// cannot be read and each count walks the Python stack.
const HOP_FREE: usize = 16;

// ------------------------------------------------------------------------ the interpreter's counter

/// Where `PyThreadState` keeps the number of Python frames still allowed, found once and checked.
///
/// From CPython 3.12 the thread state holds `py_recursion_remaining`, `sys.getrecursionlimit()`
/// minus the frames on the stack. The limited API does not expose it, and the layout is not part of
/// the ABI, so no offset is written down: at start-up the first words of the thread state are read
/// at three known stack depths and the one that moves with the depth, one for one, is the counter.
/// Anything else (no such word, more than one, an interpreter before 3.12) leaves the counter unread
/// and every count falls back to `sys._getframe`.
#[derive(Clone, Copy)]
struct Counter {
    offset: usize,
    /// What the word holds beyond `limit - frames`.
    bias: i64,
}

static COUNTER: std::sync::OnceLock<Option<Counter>> = std::sync::OnceLock::new();

/// Where the thread state keeps the C units still allowed (`c_recursion_remaining`, CPython 3.12
/// and 3.13), found by the same probe; [`NO_WORD`] where the interpreter counts them otherwise
/// (3.14 reads the stack pointer) or the probe is not conclusive. A guard then takes and gives
/// back all its units with one read and write, which `Py_EnterRecursiveCall` and
/// `Py_LeaveRecursiveCall` do one unit at a time, each looking its thread state up again.
static C_WORD: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(NO_WORD);
const NO_WORD: usize = usize::MAX;

/// Takes `units` of the C budget in `state` at `offset`, or says it cannot: fewer are left, and
/// the interpreter's own entry has to run to raise (or recover) as it does.
///
/// # Safety
/// `state` is the calling thread's state, `offset` the word [`C_WORD`] holds, the GIL is held.
#[inline(always)]
unsafe fn take_c_units(state: *mut u8, offset: usize, units: usize) -> bool {
    // SAFETY: the caller's contract; the word is a 4-byte field at a multiple of 4.
    unsafe {
        let word = state.add(offset).cast::<i32>();
        let left = word.read();
        if i64::from(left) < units as i64 {
            return false;
        }
        word.write(left - units as i32);
    }
    true
}

/// Gives back what [`take_c_units`] took.
///
/// # Safety
/// As [`take_c_units`], on the same state.
#[inline(always)]
unsafe fn give_c_units(state: *mut u8, offset: usize, units: usize) {
    // SAFETY: the caller's contract.
    unsafe {
        let word = state.add(offset).cast::<i32>();
        word.write(word.read() + units as i32);
    }
}

/// Whether the word `offset` bytes into the thread state is the C budget: it falls by one for each
/// unit taken and is whole again when they are given back. Only that word is read. In CPython 3.12
/// and 3.13 it follows `py_recursion_remaining` and `py_recursion_limit` (`c_recursion_remaining`),
/// so the place to ask about is eight bytes past the frame counter, which [`locate`] verified.
fn is_c_word(offset: usize) -> bool {
    const UNITS: i32 = 3;
    let before = read_word(offset);
    let mut taken = 0;
    let mut steps = true;
    for k in 1..=UNITS {
        // SAFETY: the probe runs with the GIL held, and gives back every unit it takes.
        if unsafe { ffi::Py_EnterRecursiveCall(c"".as_ptr()) } != 0 {
            // SAFETY: the failed entry took nothing; the error it raised is cleared.
            unsafe { ffi::PyErr_Clear() };
            steps = false;
            break;
        }
        taken += 1;
        steps &= read_word(offset) == before.wrapping_sub(k);
    }
    for _ in 0..taken {
        // SAFETY: balances an entry above.
        unsafe { ffi::Py_LeaveRecursiveCall() };
    }
    steps && read_word(offset) == before
}

/// Words of the thread state that are read and searched; a 3.12 thread state is larger.
const SCAN_BYTES: usize = 256;

fn read_word(offset: usize) -> i32 {
    // SAFETY: `PyThreadState_Get` returns the calling thread's state, which is larger than
    // `SCAN_BYTES` from 3.12 on (the only versions that call this), and `offset` is a multiple of 4
    // below it; the GIL is held.
    unsafe {
        let state = ffi::PyThreadState_Get() as *const u8;
        std::ptr::read_unaligned(state.add(offset).cast::<i32>())
    }
}

fn snapshot() -> Vec<i32> {
    (0..SCAN_BYTES / 4).map(|i| read_word(i * 4)).collect()
}

/// Finds the counter from the words and Python depths of three samples taken at different depths.
fn locate(samples: &[(Vec<i32>, usize)], limit: usize) -> Option<Counter> {
    let mut found = None;
    for index in 0..SCAN_BYTES / 4 {
        let bias = i64::from(samples[0].0[index]) + samples[0].1 as i64 - limit as i64;
        let fits = samples
            .iter()
            .all(|(words, depth)| i64::from(words[index]) + *depth as i64 - limit as i64 == bias);
        let moves = samples[0].0[index] != samples[1].0[index];
        if fits && moves && bias.abs() <= 8 {
            if found.is_some() {
                return None;
            }
            found = Some(Counter {
                offset: index * 4,
                bias,
            });
        }
    }
    found
}

const CALIBRATION: &std::ffi::CStr = c"def f(n, probe):
    return probe() if n == 0 else f(n - 1, probe)
";

/// Reads the counter's place once. Called from the module's start-up; any failure leaves it unread.
pub(crate) fn calibrate(py: Python<'_>) {
    COUNTER.get_or_init(|| {
        if py.version_info() < (3, 12) {
            let range = if py.version_info() < (3, 11) { 2 } else { 1 };
            RANGE.store(range, std::sync::atomic::Ordering::Relaxed);
            return None;
        }
        let try_it = || -> PyResult<Option<Counter>> {
            let scope = pyo3::types::PyDict::new(py);
            py.run(CALIBRATION, Some(&scope), None)?;
            let f = scope.get_item("f")?.expect("f was just defined");
            let samples = std::sync::Arc::new(parking_lot::Mutex::new(Vec::new()));
            let sink = samples.clone();
            let probe = pyo3::types::PyCFunction::new_closure(
                py,
                None,
                None,
                guarded_closure(move |args, _| {
                    let words = snapshot();
                    let depth = python_depth_probe(args.py())?;
                    sink.lock().push((words, depth));
                    Ok::<_, PyErr>(())
                }),
            )?;
            for n in [0usize, 5, 11] {
                f.call1((n, &probe))?;
            }
            let samples = samples.lock().clone();
            Ok(locate(&samples, recursion_limit()))
        };
        try_it().ok().flatten()
    });
    // 32-bit Windows builds check the stack in `Py_EnterRecursiveCall` too, which one write skips.
    #[cfg(not(all(windows, target_pointer_width = "32")))]
    if let Some(Some(counter)) = COUNTER.get()
        && is_c_word(counter.offset + 8)
    {
        C_WORD.store(counter.offset + 8, std::sync::atomic::Ordering::Relaxed);
    }
}

/// Where the interpreter's counter was found in the thread state, or `None` when it is not read.
#[guard_macros::guarded]
#[crate::kit::pyfunction]
pub(crate) fn _recursion_counter_offset() -> Option<usize> {
    COUNTER.get().copied().flatten().map(|c| c.offset)
}

/// The frames still allowed below the caller, from the interpreter's counter or, when it cannot be
/// read, from the Python stack.
#[inline]
fn frames_left(py: Python<'_>) -> PyResult<usize> {
    if let Some(Some(counter)) = COUNTER.get() {
        let left = i64::from(read_word(counter.offset)) - counter.bias;
        return Ok(usize::try_from(left).unwrap_or(0));
    }
    Ok(recursion_limit().saturating_sub(python_depth_probe(py)?))
}

/// [`within_limit`] for an entry that already holds the thread state.
#[inline(always)]
fn within_limit_in(py: Python<'_>, state: *const u8, extra: usize) -> PyResult<bool> {
    if let Some(Some(counter)) = COUNTER.get() {
        // SAFETY: `state` is the calling thread's state, which the counter's offset was found in.
        let word = unsafe { std::ptr::read_unaligned(state.add(counter.offset).cast::<i32>()) };
        let left = usize::try_from(i64::from(word) - counter.bias).unwrap_or(0);
        return Ok(left > extra);
    }
    within_limit(py, extra)
}

/// Python frames on the stack of the caller, counting the one running the native call.
pub fn python_depth(py: Python<'_>) -> PyResult<usize> {
    if let Some(Some(_)) = COUNTER.get() {
        return Ok(recursion_limit().saturating_sub(frames_left(py)?));
    }
    python_depth_probe(py)
}

/// Whether the Python frames on the stack of the caller plus `extra` virtual frames stay below
/// `sys.getrecursionlimit()`. Without the counter, asks for the frame that would be the limit's
/// last: `sys._getframe(limit - extra - 1)` raises `ValueError` when the stack is shallower,
/// about 100 ns and 1 ns for each frame the stack has.
#[inline]
fn within_limit(py: Python<'_>, extra: usize) -> PyResult<bool> {
    if let Some(Some(_)) = COUNTER.get() {
        return Ok(frames_left(py)? > extra);
    }
    let Some(index) = recursion_limit().checked_sub(extra + 1) else {
        return Ok(false);
    };
    match getframe(py)?.call1((index,)) {
        Ok(_) => Ok(false),
        Err(error) if error.is_instance_of::<PyValueError>(py) => Ok(true),
        Err(error) => Err(error),
    }
}

/// A closure for `PyCFunction::new_closure` that takes the guard before it runs: closures handed to
/// Python are entries like any other.
pub fn guarded_closure<F, R>(
    f: F,
) -> impl for<'a, 'b, 'p, 'q> Fn(
    &'a Bound<'p, pyo3::types::PyTuple>,
    Option<&'b Bound<'q, pyo3::types::PyDict>>,
) -> PyResult<R>
+ Send
+ 'static
where
    F: for<'a, 'b, 'p, 'q> Fn(
            &'a Bound<'p, pyo3::types::PyTuple>,
            Option<&'b Bound<'q, pyo3::types::PyDict>>,
        ) -> PyResult<R>
        + Send
        + 'static,
{
    move |args, kwargs| {
        let _reentry = Reentry::enter(args.py())?;
        f(args, kwargs)
    }
}

/// Runs `f` and gives back what it returns; the entries the guard macros wrap run their bodies
/// through it so that the closure's return type is the entry's own.
#[inline(always)]
pub fn run<R, F: FnOnce() -> R>(f: F) -> R {
    f()
}

/// One native entry running that stands for a Python frame upstream. User code reached through an
/// attribute can enter such functions again without end (a subclass reusing a property under
/// another name), so each entry checks the stack left to the thread, takes [`REENTRY_UNITS`] of the
/// interpreter's C counter and counts as a frame against `sys.getrecursionlimit()`, as upstream's
/// frames do. The guard is not `Send`: it belongs to the thread whose counters it holds.
///
/// A native getter that walks a chain of the same getter in a loop, which upstream does by
/// recursion, calls [`Hops::hop`] once for each further link.
pub struct Reentry {
    framed: bool,
    units: usize,
    credit: bool,
    outer_entry: Entry,
    /// The thread state the units were taken in, when they were taken in one step
    /// ([`C_WORD`]); null when each went through `Py_EnterRecursiveCall`.
    state: *mut u8,
    _thread: ThisThread,
}

impl Reentry {
    /// [`Reentry::enter`] for an entry the interpreter called, which holds the GIL.
    #[inline]
    pub fn enter_attached() -> PyResult<Reentry> {
        // SAFETY: only entries that the interpreter called take this guard, and it calls with the GIL held.
        Reentry::enter(unsafe { Python::assume_attached() })
    }

    /// The guard of a generated iterator `__next__`: a framed entry of [`ITERATOR_UNITS`].
    #[inline]
    pub fn enter_iterator_attached() -> PyResult<Reentry> {
        Reentry::enter_form_attached(Form::Iterator)
    }

    /// The guard of an entry of the given [`Form`].
    #[inline]
    pub fn enter_form_attached(form: Form) -> PyResult<Reentry> {
        // SAFETY: only entries that the interpreter called take this guard, and it calls with the GIL held.
        Reentry::enter_form(unsafe { Python::assume_attached() }, form)
    }

    pub fn enter_form(py: Python<'_>, form: Form) -> PyResult<Reentry> {
        Reentry::enter_replacing(py, form, 0)
    }

    /// The guard of an entry whose body replaces `calls` builtin calls of upstream's body, which
    /// CPython 3.9 and 3.10 count (`#[replaces(n)]` in `guard_macros`); 3.11 counts none of those
    /// once its instructions have specialized.
    #[inline]
    pub fn enter_replacing_attached(form: Form, calls: usize) -> PyResult<Reentry> {
        // SAFETY: only entries that the interpreter called take this guard, and it calls with the GIL held.
        Reentry::enter_replacing(unsafe { Python::assume_attached() }, form, calls)
    }

    fn enter_replacing(py: Python<'_>, form: Form, calls: usize) -> PyResult<Reentry> {
        let (units, framed, forwarded, credit) = match (form, is_legacy()) {
            (Form::Iterator, false) => (ITERATOR_UNITS, true, false, false),
            (Form::Forwarded, false) => (FORWARDED_UNITS, false, true, false),
            (Form::Frameless, false) => (REENTRY_UNITS, false, false, false),
            (_, false) => (REENTRY_UNITS, true, false, false),
            (form, true) => {
                let replaced = if range() == Range::Shared39 { calls } else { 0 };
                let n = legacy_units(form) + replaced as isize;
                (
                    n.max(0) as usize,
                    !matches!(form, Form::Frameless | Form::Forwarded | Form::Native),
                    form == Form::Forwarded,
                    n < 0,
                )
            }
        };
        Reentry::enter_units(py, units, framed, forwarded, credit)
    }

    pub fn enter(py: Python<'_>) -> PyResult<Reentry> {
        Reentry::enter_form(py, Form::Function)
    }

    /// [`Reentry::enter`] for an entry whose level costs less stack than a getter's and was
    /// measured to need `units` C units, as `#[units(n)]` in `guard_macros` states.
    pub fn enter_attached_units(units: usize, framed: bool) -> PyResult<Reentry> {
        // SAFETY: only entries that the interpreter called take this guard, and it calls with the GIL held.
        Reentry::enter_units(
            unsafe { Python::assume_attached() },
            units,
            framed,
            false,
            false,
        )
    }

    fn enter_units(
        py: Python<'_>,
        units: usize,
        framed: bool,
        forwarded: bool,
        credit: bool,
    ) -> PyResult<Reentry> {
        let word = C_WORD.load(std::sync::atomic::Ordering::Relaxed);
        // SAFETY: the interpreter called this entry, so the GIL is held and the state is the
        // calling thread's.
        let state = if word == NO_WORD || credit {
            std::ptr::null_mut()
        } else {
            unsafe { ffi::PyThreadState_Get() }.cast::<u8>()
        };
        let within = |extra: usize| {
            if state.is_null() {
                within_limit(py, extra)
            } else {
                within_limit_in(py, state, extra)
            }
        };
        TLS.with(|tls| {
            let outer = tls.nested.get();
            check_stack_in(tls)?;
            if framed && (!is_legacy() || tls.hopped.get() > 0) && !within(outer)? {
                return Err(recursion_error());
            }
            if forwarded && outer > 0 && !is_legacy() && !within(outer.saturating_sub(1))? {
                return Err(recursion_error());
            }
            // SAFETY: `state` is the calling thread's state and `word` the offset found in it.
            let in_one = !state.is_null() && unsafe { take_c_units(state, word, units) };
            if !in_one {
                for taken in 0..units {
                    if let Err(error) = enter_c_unit(py) {
                        (0..taken).for_each(|_| leave_c_unit());
                        return Err(error);
                    }
                }
            }
            if credit {
                leave_c_unit();
            }
            if framed {
                tls.nested.set(outer + 1);
            }
            crate::reclaim::entered();
            Ok(Reentry {
                framed,
                units,
                credit,
                outer_entry: tls.entry.replace(match (forwarded, framed) {
                    (true, _) => Entry::Forwarded,
                    (false, true) => Entry::Framed,
                    (false, false) => Entry::Frameless,
                }),
                state: if in_one { state } else { std::ptr::null_mut() },
                _thread: PhantomData,
            })
        })
    }

    /// The guard of a native body that a generated Python function calls: the frame is the
    /// function's, the body takes the stack check and [`FORWARDED_UNITS`].
    #[inline]
    pub fn enter_forwarded_attached() -> PyResult<Reentry> {
        Reentry::enter_form_attached(Form::Forwarded)
    }

    /// The guard of an entry that stands for a plain attribute upstream (`_parent`, `_element`): it
    /// takes the stack check and the C units but does not count as a frame, as an attribute read
    /// enters none.
    #[inline]
    pub fn enter_frameless_attached() -> PyResult<Reentry> {
        Reentry::enter_form_attached(Form::Frameless)
    }
}

impl Drop for Reentry {
    fn drop(&mut self) {
        TLS.with(|tls| {
            if self.framed {
                tls.nested.set(tls.nested.get() - 1);
            }
            tls.entry.set(self.outer_entry);
        });
        if self.state.is_null() {
            (0..self.units).for_each(|_| leave_c_unit());
        } else {
            // SAFETY: the units were taken in this state, in the word found at start-up.
            unsafe {
                give_c_units(
                    self.state,
                    C_WORD.load(std::sync::atomic::Ordering::Relaxed),
                    self.units,
                );
            }
        }
        if self.credit {
            let _ = enter_c_unit_attached();
        }
        crate::reclaim::left();
    }
}

/// The frame the interpreter counts for the entry that is running, when that entry's frame is a
/// generated Python function's: a walk's base leaves it out, as it leaves out the native entry of
/// upstream's function that a framed entry stands for.
fn forwarded_frame() -> usize {
    usize::from(ENTRY.with(Cell::get) == Entry::Forwarded)
}

/// What [`NESTED`] holds of the entry that is running: its own frame, when it is framed.
fn framed_entry() -> usize {
    usize::from(ENTRY.with(Cell::get) == Entry::Framed)
}

/// The links of a chain that a native getter walks in a loop where upstream recurses, taken inside
/// an entry that holds its [`Reentry`]: each link counts as one more frame, for the natives it calls
/// and for the limit.
pub struct Hops {
    outer: usize,
    credit: usize,
    hops: usize,
    room: Option<usize>,
    clear: Option<bool>,
    _thread: ThisThread,
}

impl Hops {
    /// Starts counting below the entry that is running.
    pub fn begin() -> Hops {
        Hops {
            outer: NESTED.with(Cell::get).saturating_sub(framed_entry()),
            credit: forwarded_frame(),
            hops: 0,
            room: None,
            clear: None,
            _thread: PhantomData,
        }
    }

    /// Links walked so far.
    pub fn count(&self) -> usize {
        self.hops
    }

    /// Frames upstream may still enter below the entry before the limit is reached.
    fn room(&mut self, py: Python<'_>) -> PyResult<usize> {
        if let Some(room) = self.room {
            return Ok(room);
        }
        let room = recursion_limit()
            .saturating_sub(python_depth(py)?.saturating_sub(self.credit) + self.outer);
        self.room = Some(room);
        Ok(room)
    }

    /// Python frames upstream has left below the caller of the entry before `RecursionError`.
    pub fn room_below(&mut self, py: Python<'_>) -> PyResult<usize> {
        self.room(py)
    }

    /// How many more links a loop that upstream writes as recursion can climb before
    /// `RecursionError`.
    pub fn climbs(&mut self, py: Python<'_>) -> PyResult<usize> {
        Ok(self.room(py)?.saturating_sub(1))
    }

    /// The loop moves on to the next link of the chain, which upstream enters as one more frame.
    pub fn hop(&mut self, py: Python<'_>) -> PyResult<()> {
        self.reach(py, self.hops + 1)?;
        self.hops += 1;
        NESTED.with(|n| n.set(n.get() + 1));
        HOPPED.with(|n| n.set(n.get() + 1));
        Ok(())
    }

    /// A frame `depth` links below the entry, one that upstream's call inside the link enters.
    pub fn reach(&mut self, py: Python<'_>, depth: usize) -> PyResult<()> {
        if COUNTER.get().is_none_or(Option::is_none) && depth < HOP_FREE {
            let clear = match self.clear {
                Some(clear) => clear,
                None => *self.clear.insert(within_limit(
                    py,
                    (self.outer + HOP_FREE).saturating_sub(self.credit),
                )?),
            };
            if clear {
                return Ok(());
            }
        }
        if depth >= self.room(py)? {
            return Err(recursion_error());
        }
        Ok(())
    }
}

impl Drop for Hops {
    fn drop(&mut self) {
        NESTED.with(|n| n.set(n.get() - self.hops));
        HOPPED.with(|n| n.set(n.get() - self.hops));
    }
}

/// The recursion accounting of one native walk. From CPython 3.12 the Python frame limit and the
/// C recursion limit are separate: frames are compared here against `sys.getrecursionlimit()`, and
/// the C units upstream's re-entries use are taken from the interpreter's own C counter.
pub struct RecursionScope {
    base: usize,
    limit: usize,
    modern: bool,
    charged: usize,
    entered: usize,
    _thread: ThisThread,
}

impl RecursionScope {
    pub fn new(py: Python<'_>) -> PyResult<RecursionScope> {
        RecursionScope::start(py, forwarded_frame())
    }

    /// [`RecursionScope::new`] for a walk whose levels are charged below the entry's own frame, so
    /// that frame stays in the base (as upstream's function has it) instead of being credited.
    pub fn keeping_entry_frame(py: Python<'_>) -> PyResult<RecursionScope> {
        RecursionScope::start(py, 0)
    }

    fn start(py: Python<'_>, credit: usize) -> PyResult<RecursionScope> {
        check_stack()?;
        let limit = recursion_limit();
        let modern = py.version_info() >= (3, 12);
        let current = if modern {
            python_depth(py)?.saturating_sub(credit)
        } else {
            0
        };
        Ok(RecursionScope {
            base: current + EXTRA.with(Cell::get),
            limit,
            modern,
            charged: 0,
            entered: 0,
            _thread: PhantomData,
        })
    }

    /// Enters a virtual level subject to the traversal's retained-frame budget as well as
    /// the interpreter limit. This keeps a raised Python limit from exhausting that budget.
    pub fn enter_bounded(&mut self, depth: usize, frame_budget: usize) -> PyResult<()> {
        if depth > frame_budget {
            return Err(recursion_error());
        }
        self.enter(depth)
    }

    /// The level `depth` (1 for the first below the caller) is entered.
    pub fn enter(&mut self, depth: usize) -> PyResult<()> {
        if self.modern {
            if self.base + depth > self.limit {
                return Err(recursion_error());
            }
            return Ok(());
        }
        while self.charged < depth {
            enter_c_unit_attached()?;
            self.charged += 1;
        }
        Ok(())
    }

    /// The level `depth` is popped: whatever was charged for it and the levels below is returned.
    pub fn exit(&mut self, depth: usize) {
        while self.charged >= depth && self.charged > 0 {
            leave_c_unit();
            self.charged -= 1;
        }
    }

    /// `n` C-level re-entries of the interpreter that upstream's calls make at this level (3.12
    /// and later count them apart from frames). Returns how many were taken, for [`Self::release`].
    pub fn units(&mut self, n: usize) -> PyResult<usize> {
        let mut taken = 0;
        if self.modern || is_legacy() {
            for _ in 0..n {
                enter_c_unit_attached()?;
                self.entered += 1;
                taken += 1;
            }
        }
        Ok(taken)
    }

    pub fn release(&mut self, n: usize) {
        for _ in 0..n {
            leave_c_unit();
        }
        self.entered -= n;
    }
}

impl Drop for RecursionScope {
    fn drop(&mut self) {
        for _ in 0..self.charged + self.entered {
            leave_c_unit();
        }
    }
}

/// An explicit stack whose every entry is one level of the recursion it replaces.
pub struct FrameStack<T> {
    scope: RecursionScope,
    items: Vec<T>,
}

impl<T> FrameStack<T> {
    pub fn new(py: Python<'_>) -> PyResult<FrameStack<T>> {
        Ok(FrameStack {
            scope: RecursionScope::new(py)?,
            items: Vec::new(),
        })
    }

    pub fn push(&mut self, item: T) -> PyResult<()> {
        self.scope.enter(self.items.len() + 1)?;
        self.items.push(item);
        Ok(())
    }

    pub fn pop(&mut self) -> Option<T> {
        let item = self.items.pop()?;
        self.scope.exit(self.items.len() + 1);
        Some(item)
    }

    pub fn last_mut(&mut self) -> Option<&mut T> {
        self.items.last_mut()
    }

    pub fn len(&self) -> usize {
        self.items.len()
    }

    pub fn is_empty(&self) -> bool {
        self.items.is_empty()
    }

    pub fn scope(&mut self) -> &mut RecursionScope {
        &mut self.scope
    }
}
