//! Python generator semantics for the iterators of a collection.
//!
//! python-pptx's `__iter__` of a collection is usually a generator, and a generator is a state
//! machine whose rules are easy to get nearly right: nothing runs before the first `next()`; the
//! body is "executing" while it runs, so a reentrant `next()` (from a hook the body called)
//! raises `ValueError("generator already executing")` and leaves the position alone; an exception
//! raised by the body finishes the generator, and every later `next()` is `StopIteration`.
//!
//! A [`Body`] is the generator function's frame: one [`Body::resume`] runs it to the next
//! `yield` (or the end), and the frame is out of the core while it runs, so the rules above hold
//! by construction. The class is called `generator` in `builtins` but is not `types.GeneratorType`
//! (`inspect.isgenerator` is false, DIV-091); `close`, `send` and `throw` behave as a
//! generator's do.
//!
//! The iterator of a builtin collection is another machine: it keeps its position behind interior
//! mutability, several threads may advance it, and an error does not finish it (a `dict` iterator
//! keeps raising "dictionary changed size during iteration"); only the end does. That is a
//! [`SharedBody`] in [`IterCore::shared`].

use std::any::Any;
use std::marker::PhantomData;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use parking_lot::Mutex;
use pyo3::exceptions::{
    PyAttributeError, PyBaseException, PyRuntimeError, PyStopIteration, PyTypeError, PyValueError,
};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{PyDict, PyString, PyTraceback, PyTuple, PyType};
use pyo3::{PyTraverseError, PyVisit};

use super::gc::{Dropped, Refs};
use super::source;

/// `iter(iterable)` for a native loop: the interpreter's pending signal handlers run before each
/// item. An iterator written in C executes no bytecode that would run them, so a native loop over
/// an endless one could not be interrupted.
pub(crate) fn interruptible<'py>(
    iterable: &Bound<'py, PyAny>,
) -> PyResult<impl Iterator<Item = PyResult<Bound<'py, PyAny>>> + use<'py>> {
    let py = iterable.py();
    let mut items = iterable.try_iter()?;
    Ok(std::iter::from_fn(move || match py.check_signals() {
        Ok(()) => items.next(),
        Err(raised) => Some(Err(raised)),
    }))
}

/// The frame of a generator function.
pub trait Body: Refs + Send + 'static {
    /// Runs to the next `yield` (`Some(item)`) or to the end (`None`). An error finishes the
    /// generator.
    fn resume(&mut self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>>;
}

/// The state of the iterator of a builtin collection.
pub trait SharedBody: Refs + Send + Sync + 'static {
    /// The next item, or `None` at the end.
    fn advance(&self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>>;
}

/// A [`Body`] that can be reached as its own type again: what [`IterCore::hold`] needs of a body that
/// is stored as a trait object. Every `Body` is one, so no existing body changes.
trait Frame: Body {
    fn as_any_mut(&mut self) -> &mut dyn Any;
}

impl<T: Body> Frame for T {
    fn as_any_mut(&mut self) -> &mut dyn Any {
        self
    }
}

trait SharedFrame: SharedBody {
    fn as_any(&self) -> &dyn Any;
}

impl<T: SharedBody> SharedFrame for T {
    fn as_any(&self) -> &dyn Any {
        self
    }
}

#[derive(Default)]
enum State {
    Suspended(Box<dyn Frame>),
    Shared(Arc<dyn SharedFrame>),
    Running,
    #[default]
    Finished,
}

/// What `__name__` or `__qualname__` of a generator answers: nothing (an `AttributeError`, as an
/// unnamed iterator has none), the text it was made with, or the string a program assigned.
#[derive(Default)]
enum Slot {
    #[default]
    Unset,
    Text(String),
    Object(Py<PyAny>),
}

#[derive(Default)]
struct Names {
    name: Slot,
    qualname: Slot,
}

/// Which of the two names of a generator.
#[derive(Clone, Copy)]
pub enum Which {
    Name,
    Qualname,
}

impl Which {
    fn attribute(self) -> &'static str {
        match self {
            Which::Name => "__name__",
            Which::Qualname => "__qualname__",
        }
    }
}

#[derive(Default)]
struct Inner {
    state: Mutex<State>,
    started: AtomicBool,
    names: Mutex<Names>,
}

#[cfg(feature = "test-hooks")]
static STATE_LOCKS: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

/// Times a step, a hold or a guard took a generator's state lock since the process started.
#[cfg(feature = "test-hooks")]
pub fn state_locks() -> u64 {
    STATE_LOCKS.load(Ordering::Relaxed)
}

impl Inner {
    fn step_state(&self) -> parking_lot::MutexGuard<'_, State> {
        #[cfg(feature = "test-hooks")]
        STATE_LOCKS.fetch_add(1, Ordering::Relaxed);
        self.state.lock()
    }
}

/// The state of one generator, shared with the guards that hold it.
#[derive(Default)]
pub struct IterCore {
    inner: Arc<Inner>,
}

/// Why a level cannot be held.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Hold {
    /// The level is executing: stepping it is `ValueError("generator already executing")`.
    Busy,
    /// The level has finished: it has nothing more to give.
    Finished,
    /// The level is not a suspended body of the type asked for (a builtin collection's iterator,
    /// or another kind of generator): step it as any iterator.
    Other,
}

/// A generator whose body is out of the core and running: the level is "executing" until the guard
/// is [`suspend`](Guard::suspend)ed or [`finish`](Guard::finish)ed, and a guard that is dropped
/// first (an error, a panic) finishes it. The guard belongs to the thread that took it.
struct Guard {
    inner: Arc<Inner>,
    frame: Option<Box<dyn Frame>>,
    _thread: PhantomData<*mut ()>,
}

impl Guard {
    fn suspend(mut self) {
        if let Some(frame) = self.frame.take() {
            let old = std::mem::replace(&mut *self.inner.step_state(), State::Suspended(frame));
            drop(old);
        }
    }

    fn finish(mut self) {
        let frame = self.frame.take();
        let old = std::mem::replace(&mut *self.inner.step_state(), State::Finished);
        drop((old, frame));
    }
}

impl Drop for Guard {
    fn drop(&mut self) {
        if let Some(frame) = self.frame.take() {
            let old = std::mem::replace(&mut *self.inner.state.lock(), State::Finished);
            drop((old, frame));
        }
    }
}

/// A level of a chain of generators held by a native walk, as its body of type `B`.
///
/// The walk holds the levels outermost first, steps the innermost source, and walks back out:
/// [`suspend`](Held::suspend) a level after its own code ran, or [`finish`](Held::finish) it (a
/// dropped guard does the same) on an error or at the end, together with the levels outside it,
/// which are still held. That is what a chain of Python generators does, and no native frame is
/// added per level.
pub struct Held<B: Body> {
    guard: Guard,
    _body: PhantomData<fn() -> B>,
}

impl<B: Body> Held<B> {
    pub fn body_mut(&mut self) -> &mut B {
        self.guard
            .frame
            .as_mut()
            .and_then(|frame| frame.as_any_mut().downcast_mut::<B>())
            .expect("a held level keeps its body, of the type it was held as")
    }

    pub fn suspend(self) {
        self.guard.suspend();
    }

    pub fn finish(self) {
        self.guard.finish();
    }
}

pub fn already_executing() -> PyErr {
    PyValueError::new_err("generator already executing")
}

/// PEP 479: a `StopIteration` that leaves a running generator frame, raised by its body or
/// thrown into it, is a `RuntimeError` that keeps it as cause and context.
fn leaving_the_frame(py: Python<'_>, error: PyErr) -> PyErr {
    if !error.is_instance_of::<PyStopIteration>(py) {
        return error;
    }
    let cause = error.into_value(py);
    let converted = PyRuntimeError::new_err("generator raised StopIteration");
    let value = converted.value(py);
    if value.setattr("__cause__", &cause).is_err() || value.setattr("__context__", &cause).is_err()
    {
        return PyRuntimeError::new_err("generator raised StopIteration");
    }
    converted
}

/// Instantiates a validated `BaseException` subclass for `throw(typ, val)`.
fn instantiate_thrown<'py>(
    class: &Bound<'py, PyType>,
    value: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyBaseException>> {
    let made = match value {
        None => class.call0()?,
        Some(v) if v.is_instance(class)? => v.clone(),
        Some(v) => match v.cast::<PyTuple>() {
            Ok(args) => class.call1(args)?,
            Err(_) => class.call1((v,))?,
        },
    };
    made.cast_into::<PyBaseException>().map_err(|err| {
        let got = super::typename::type_name(err.into_inner().as_any());
        PyTypeError::new_err(format!(
            "calling {} should have returned an instance of BaseException, not {got}",
            class.repr().map_or_else(
                |_| super::typename::type_name(class.as_any()),
                |r| r.to_string()
            )
        ))
    })
}

impl IterCore {
    pub fn new(body: impl Body) -> IterCore {
        IterCore {
            inner: Arc::new(Inner {
                state: Mutex::new(State::Suspended(Box::new(body))),
                started: AtomicBool::new(false),
                names: Mutex::new(Names::default()),
            }),
        }
    }

    /// A generator that answers `__name__` and `__qualname__` as upstream's generator function does.
    pub fn named(body: impl Body, name: &str, qualname: &str) -> IterCore {
        let core = IterCore::new(body);
        *core.inner.names.lock() = Names {
            name: Slot::Text(name.to_owned()),
            qualname: Slot::Text(qualname.to_owned()),
        };
        core
    }

    /// `generator.__name__` or `generator.__qualname__`.
    pub fn name(&self, py: Python<'_>, which: Which, owner: &str) -> PyResult<Py<PyAny>> {
        let names = self.inner.names.lock();
        let slot = match which {
            Which::Name => &names.name,
            Which::Qualname => &names.qualname,
        };
        match slot {
            Slot::Text(text) => Ok(PyString::new(py, text).into_any().unbind()),
            Slot::Object(object) => Ok(object.clone_ref(py)),
            Slot::Unset => Err(PyAttributeError::new_err(format!(
                "'{owner}' object has no attribute '{}'",
                which.attribute()
            ))),
        }
    }

    /// `generator.__name__ = value`; `None` is what `del` passes, and a generator takes neither.
    pub fn set_name(&self, which: Which, value: Option<&Bound<'_, PyAny>>) -> PyResult<()> {
        let Some(text) = value.filter(|v| v.is_instance_of::<PyString>()) else {
            return Err(PyTypeError::new_err(format!(
                "{} must be set to a string object",
                which.attribute()
            )));
        };
        let old = {
            let mut names = self.inner.names.lock();
            let slot = match which {
                Which::Name => &mut names.name,
                Which::Qualname => &mut names.qualname,
            };
            std::mem::replace(slot, Slot::Object(text.clone().unbind()))
        };
        drop(old);
        Ok(())
    }

    /// The iterator of a builtin collection.
    pub fn shared(body: impl SharedBody) -> IterCore {
        IterCore {
            inner: Arc::new(Inner {
                state: Mutex::new(State::Shared(Arc::new(body))),
                started: AtomicBool::new(false),
                names: Mutex::new(Names::default()),
            }),
        }
    }

    /// Reads a [`SharedBody`] of type `B`; `None` once the iterator is finished or holds another
    /// type.
    pub fn peek_shared<B: SharedBody, R>(&self, read: impl FnOnce(&B) -> R) -> Option<R> {
        let state = self.inner.state.try_lock()?;
        match &*state {
            State::Shared(frame) => frame.as_any().downcast_ref::<B>().map(read),
            _ => None,
        }
    }

    /// `next(generator)`: `None` is `StopIteration`.
    pub fn next(&self, py: Python<'_>) -> PyResult<Option<Py<PyAny>>> {
        self.inner.started.store(true, Ordering::Relaxed);
        let mut state = self.inner.step_state();
        if let State::Shared(body) = &*state {
            let body = body.clone();
            drop(state);
            let step = body.advance(py);
            if matches!(step, Ok(None)) {
                let old = std::mem::replace(&mut *self.inner.state.lock(), State::Finished);
                drop(old);
            }
            return step;
        }
        let taken = self.take_from(&mut state);
        drop(state);
        match taken {
            Err(Hold::Busy) => Err(already_executing()),
            Err(_) => Ok(None),
            Ok(mut guard) => {
                let frame = guard.frame.as_deref_mut();
                let step = frame
                    .map_or(Ok(None), |body| body.resume(py))
                    .map_err(|e| leaving_the_frame(py, e));
                match &step {
                    Ok(Some(_)) => guard.suspend(),
                    _ => guard.finish(),
                }
                step
            }
        }
    }

    /// Takes the suspended body out of the core: the level is executing from here on.
    fn take(&self) -> Result<Guard, Hold> {
        self.take_from(&mut self.inner.step_state())
    }

    /// [`IterCore::take`] for a caller that holds the state lock.
    fn take_from(&self, state: &mut State) -> Result<Guard, Hold> {
        match &*state {
            State::Running => return Err(Hold::Busy),
            State::Finished => return Err(Hold::Finished),
            State::Shared(_) => return Err(Hold::Other),
            State::Suspended(_) => {}
        }
        let State::Suspended(frame) = std::mem::replace(state, State::Running) else {
            return Err(Hold::Other);
        };
        Ok(Guard {
            inner: Arc::clone(&self.inner),
            frame: Some(frame),
            _thread: PhantomData,
        })
    }

    /// Holds the level as its body of type `B`: it is executing, and started, until the guard is
    /// suspended or finished. A level that is executing, finished, or not a `B` is the [`Hold`]
    /// that says so, and is left as it was.
    pub fn hold<B: Body>(&self) -> Result<Held<B>, Hold> {
        {
            let mut state = self.inner.state.lock();
            match &mut *state {
                State::Running => return Err(Hold::Busy),
                State::Finished => return Err(Hold::Finished),
                State::Shared(_) => return Err(Hold::Other),
                State::Suspended(frame) => {
                    if frame.as_any_mut().downcast_mut::<B>().is_none() {
                        return Err(Hold::Other);
                    }
                }
            }
        }
        let guard = self.take()?;
        self.inner.started.store(true, Ordering::Relaxed);
        Ok(Held {
            guard,
            _body: PhantomData,
        })
    }

    /// One level held for the duration of `f`, and suspended after it.
    pub fn drive<B: Body, R>(&self, f: impl FnOnce(&mut B) -> R) -> Result<R, Hold> {
        let mut held = self.hold::<B>()?;
        let out = f(held.body_mut());
        held.suspend();
        Ok(out)
    }

    /// `generator.send(value)`: the next item, or `StopIteration`.
    pub fn send(&self, py: Python<'_>, value: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
        if !value.is_none() && !self.inner.started.load(Ordering::Relaxed) {
            return Err(PyTypeError::new_err(
                "can't send non-None value to a just-started generator",
            ));
        }
        self.next(py)?.ok_or_else(|| PyStopIteration::new_err(()))
    }

    /// `generator.close()`.
    pub fn close(&self) -> PyResult<()> {
        self.inner.started.store(true, Ordering::Relaxed);
        let mut state = self.inner.state.lock();
        if matches!(*state, State::Running) {
            return Err(already_executing());
        }
        let old = std::mem::replace(&mut *state, State::Finished);
        drop(state);
        drop(old);
        Ok(())
    }

    /// `generator.throw(typ, val, tb)`, validated as CPython does before the generator is touched:
    /// an argument that cannot be raised is a `TypeError` and leaves the generator as it was. The
    /// exception surfaces at the suspended `yield`, which no body of this kit catches, so the
    /// generator is finished and the exception propagates; into a generator that has finished it
    /// propagates as it is, and so does one thrown into a generator whose frame never started.
    pub fn throw(
        &self,
        py: Python<'_>,
        typ: &Bound<'_, PyAny>,
        val: Option<&Bound<'_, PyAny>>,
        tb: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<Py<PyAny>> {
        let tb = tb.filter(|t| !t.is_none());
        if let Some(tb) = tb
            && !tb.is_instance_of::<PyTraceback>()
        {
            return Err(PyTypeError::new_err(
                "throw() third argument must be a traceback object",
            ));
        }
        let value = val.filter(|v| !v.is_none());
        enum ThrowKind<'py> {
            Instance(Bound<'py, PyBaseException>),
            Class(Bound<'py, PyType>),
        }
        let kind = if let Ok(instance) = typ.cast::<PyBaseException>() {
            if value.is_some() {
                return Err(PyTypeError::new_err(
                    "instance exception may not have a separate value",
                ));
            }
            ThrowKind::Instance(instance.clone())
        } else if let Some(class) = typ
            .cast::<PyType>()
            .ok()
            .filter(|c| c.is_subclass_of::<PyBaseException>().unwrap_or(false))
        {
            ThrowKind::Class(class.clone())
        } else {
            return Err(PyTypeError::new_err(format!(
                "exceptions must be classes or instances deriving from BaseException, not {}",
                super::typename::type_name(typ)
            )));
        };
        // Exception construction can itself resume the generator. Normalize while
        // the current frame is still available, and inspect its state afterwards.
        let exception = match kind {
            ThrowKind::Instance(instance) => instance,
            ThrowKind::Class(class) => match instantiate_thrown(&class, value) {
                Ok(exception) => exception,
                Err(error) => {
                    let _ = self.close();
                    return Err(error);
                }
            },
        };
        let resumed = self.inner.started.load(Ordering::Relaxed);
        let was_finished = match &*self.inner.state.lock() {
            State::Running => return Err(already_executing()),
            State::Finished => true,
            _ => false,
        };
        self.close()?;
        if let Some(tb) = tb {
            exception.setattr("__traceback__", tb)?;
        }
        let error = PyErr::from_value(exception.into_any());
        let unstarted_passes_through = !resumed && py.version_info() >= (3, 12);
        Err(if was_finished || unstarted_passes_through {
            error
        } else {
            leaving_the_frame(py, error)
        })
    }
}

impl Refs for IterCore {
    fn visit(&self, visit: &PyVisit<'_>) -> Result<(), PyTraverseError> {
        if let Some(names) = self.inner.names.try_lock() {
            for slot in [&names.name, &names.qualname] {
                if let Slot::Object(object) = slot {
                    visit.call(object)?;
                }
            }
        }
        match self.inner.state.try_lock() {
            Some(state) => match &*state {
                State::Suspended(body) => Refs::visit(&**body, visit),
                State::Shared(body) => Refs::visit(&**body, visit),
                _ => Ok(()),
            },
            None => Ok(()),
        }
    }

    fn clear(&self, dropped: &mut Dropped) {
        if let Some(mut names) = self.inner.names.try_lock() {
            dropped.keep(std::mem::take(&mut *names));
        }
        let old = std::mem::replace(&mut *self.inner.state.lock(), State::Finished);
        dropped.keep(old);
    }
}

// SAFETY: every body is `Send` by the bounds on [`Body`] and [`SharedBody`].
const _: () = {
    const fn assert_send<T: Send>() {}
    assert_send::<State>();
};

/// A control method of a generator.
#[derive(Clone, Copy)]
pub enum Call {
    Send,
    Throw,
    Close,
}

static REFERENCE: PyOnceLock<Py<PyAny>> = PyOnceLock::new();

/// Refuses a call whose arguments CPython's generator refuses, with the error the interpreter says:
/// the same call is made on a generator the interpreter made, which rejects it before it resumes
/// anything, so nothing here is hardcoded and the state of `self` is not touched. A call of the
/// shape the method takes returns `Ok`.
pub fn check_call(
    py: Python<'_>,
    call: Call,
    args: &Bound<'_, PyTuple>,
    kwargs: Option<&Bound<'_, PyDict>>,
) -> PyResult<()> {
    let given = args.len();
    let shaped = kwargs.is_none_or(|k| k.is_empty())
        && match call {
            Call::Send => given == 1,
            Call::Throw => (1..=3).contains(&given),
            Call::Close => given == 0,
        };
    if shaped {
        if matches!(call, Call::Throw) && given > 1 && py.version_info() >= (3, 12) {
            PyErr::warn(
                py,
                &py.get_type::<pyo3::exceptions::PyDeprecationWarning>(),
                c"the (type, exc, tb) signature of throw() is deprecated, use the single-arg signature instead.",
                1,
            )?;
        }
        return Ok(());
    }
    let make = match REFERENCE.get(py) {
        Some(make) => make,
        None => {
            let globals = PyDict::new(py);
            source::run(py, c"def reference():\n    yield\n", Some(&globals), None)?;
            let built = globals
                .get_item("reference")?
                .ok_or_else(|| PyRuntimeError::new_err("the reference generator is not defined"))?
                .unbind();
            let _ = REFERENCE.set(py, built);
            REFERENCE.get(py).ok_or_else(|| {
                PyRuntimeError::new_err("the reference generator is not initialized")
            })?
        }
    };
    let name = match call {
        Call::Send => "send",
        Call::Throw => "throw",
        Call::Close => "close",
    };
    let generator = make.bind(py).call0()?;
    generator.getattr(name)?.call(args, kwargs)?;
    Err(PyRuntimeError::new_err(format!(
        "the interpreter's generator accepted a call to {name}() that the kit refused"
    )))
}
