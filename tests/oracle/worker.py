"""Differential worker: `python -I tests/oracle/worker.py request.json`.

Runs scenario jobs against one library root in this interpreter and writes JSON lines to the
request's `result_path`: a meta line, then one encoded Outcome per job, flushed as each job
finishes. A guard violation writes a `harness_error` line and exits 3.
"""

import contextlib
import hashlib
import importlib
import importlib.abc
import importlib.util
import json
import os
import pathlib
import signal
import site
import sys
import sysconfig
import traceback
import warnings


class JobTimeout(BaseException):
    pass


class ImportBlocker(importlib.abc.MetaPathFinder):
    def __init__(self, names):
        self.names = list(names)
        self.hits = []

    def blocked(self, fullname):
        return any(fullname == n or fullname.startswith(n + ".") for n in self.names)

    def find_spec(self, fullname, path=None, target=None):
        if self.blocked(fullname):
            self.hits.append(fullname)
            raise ImportError(
                f"oracle worker: import of {fullname!r} is forbidden on this side"
            )


class Guards:
    def __init__(self, req, harness_error):
        self.req = req
        self.fail = harness_error
        self.forbid = req["forbid"]
        self.blocker = ImportBlocker(self.forbid)

    def site_dirs(self):
        dirs = set(site.getsitepackages()) | {
            sysconfig.get_paths()["purelib"],
            sysconfig.get_paths()["platlib"],
        }
        return [pathlib.Path(d).resolve() for d in dirs]

    def before(self):
        for name in self.forbid:
            spec = importlib.util.find_spec(name)
            if spec is not None:
                self.fail(
                    f"forbidden module {name!r} is importable here: {spec.origin}"
                )
        sys.meta_path.insert(0, self.blocker)
        root = importlib.import_module(self.req["root"])
        origin = pathlib.Path(root.__file__).resolve()
        repo = pathlib.Path(self.req["repo"]).resolve()
        if self.req["require_site_packages"]:
            if not any(origin.is_relative_to(d) for d in self.site_dirs()):
                self.fail(
                    f"{self.req['root']} loaded from {origin}, not this interpreter's site-packages"
                )
            if origin.is_relative_to(repo / "python"):
                self.fail(
                    f"{self.req['root']} loaded from the checkout sources: {origin}"
                )
        expected = self.req.get("expect_version")
        if expected is not None and getattr(root, "__version__", None) != expected:
            self.fail(
                f"{self.req['root']} version {getattr(root, '__version__', None)!r} != {expected!r}"
            )
        native = None
        if importlib.util.find_spec(f"{self.req['root']}._native") is not None:
            native = importlib.import_module(f"{self.req['root']}._native")
        return {
            "source_hash": getattr(native, "__source_hash__", None),
            "test_hooks": bool(getattr(native, "__test_hooks__", False)),
            "build_profile": getattr(native, "__build_profile__", None),
            "build_opt_level": getattr(native, "__build_opt_level__", None),
            "debug_assertions": getattr(native, "__debug_assertions__", None),
            "root": self.req["root"],
            "origin": str(origin),
            "version": getattr(root, "__version__", None),
            "python": sys.version,
            "executable": sys.executable,
        }

    def after(self):
        if self.blocker.hits:
            self.fail(
                f"library tried to import forbidden modules: {sorted(set(self.blocker.hits))}"
            )
        for name, module in list(sys.modules.items()):
            if self.blocker.blocked(name):
                self.fail(f"forbidden module {name!r} is loaded")
            spec = getattr(module, "__spec__", None)
            origin = getattr(spec, "origin", None) or getattr(module, "__file__", None)
            if isinstance(origin, str) and any(
                p in self.forbid for p in pathlib.PurePath(origin).parts
            ):
                self.fail(
                    f"module {name!r} was loaded from a forbidden package: {origin}"
                )


def main(argv):
    with open(argv[1], encoding="utf-8") as f:
        req = json.load(f)
    with open(req["result_path"], "w", encoding="utf-8") as out:
        serve(req, out)


def serve(req, out):
    def emit(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    def harness_error(message):
        emit({"harness_error": message})
        out.close()
        os._exit(3)

    repo = pathlib.Path(req["repo"])
    sys.path.append(str(repo))
    sys.path.extend(req["extra_path"])
    guards = Guards(req, harness_error)
    try:
        meta = guards.before()
        from tests.oracle import harness, outcome
    except Exception:  # noqa: BLE001
        harness_error(f"worker setup failed:\n{traceback.format_exc()}")
    for module in (harness, outcome):
        if not pathlib.Path(module.__file__).resolve().is_relative_to(repo.resolve()):
            harness_error(
                f"harness module {module.__name__} loaded from {module.__file__}"
            )
    guards.after()
    emit({"meta": meta})

    def on_alarm(signum, frame):
        raise JobTimeout()

    signal.signal(signal.SIGALRM, on_alarm)
    tmp = pathlib.Path(req["tmp"])
    for index, job in enumerate(req["jobs"]):
        try:
            data = run_job(req, job, tmp / f"j{index}", harness, outcome)
        except outcome.HarnessFault:
            harness_error(f"harness fault in {job['ref']}:\n{traceback.format_exc()}")
        guards.after()
        emit(data)


def resolve(ref):
    module_name, _, qualname = ref.partition(":")
    module = importlib.import_module(module_name)
    fn = module
    for part in qualname.split("."):
        fn = getattr(fn, part)
    return fn


@contextlib.contextmanager
def capture_stderr(output):
    """Capture both Python's stderr and writes to its file descriptor for one job."""
    stderr = sys.stderr
    stderr.flush()
    format_warning = warnings.formatwarning
    package_dirs = tuple(directory + os.sep for directory in site.getsitepackages())

    def format_job_warning(message, category, filename, lineno, line=None):
        # A dependency may be installed on just one side. Keep its module path and warning
        # details while ignoring the environment's installation path and source-line echo.
        for directory in package_dirs:
            if filename.startswith(directory):
                filename = filename[len(directory) :].replace(os.sep, "/")
                break
        return format_warning(message, category, filename, lineno, line="")

    original = os.dup(2)
    try:
        os.dup2(output.fileno(), 2)
        warnings.formatwarning = format_job_warning
        try:
            yield
        finally:
            warnings.formatwarning = format_warning
            try:
                stderr.flush()
            finally:
                os.dup2(original, 2)
    finally:
        os.close(original)


def run_job(req, job, jobdir, harness, outcome):
    out_dir, in_dir = jobdir / "out", jobdir / "in"
    out_dir.mkdir(parents=True)
    in_dir.mkdir()
    paths = {}
    for raw, token in (
        (out_dir, "<out>"),
        (in_dir, "<in>"),
        (pathlib.Path(req["tmp"]), "<tmp>"),
        (pathlib.Path(req["fixtures"]), "<fixtures>"),
    ):
        paths[str(raw)] = token
        paths[str(raw.resolve())] = token
    started = outcome.window_start()
    enc = outcome.Encoder(req["root"], paths, started)
    try:
        fn = resolve(job["ref"])
    except Exception as exc:
        raise outcome.HarnessFault(f"cannot resolve {job['ref']}") from exc
    m = harness.Facade(req["root"], enc, out_dir, in_dir, pathlib.Path(req["fixtures"]))
    status, info = "ok", ""
    cwd = os.getcwd()
    stderr_path = jobdir.parent / f"{jobdir.name}-stderr.txt"
    with stderr_path.open("w+b") as diagnostics, capture_stderr(diagnostics):
        os.chdir(out_dir)
        signal.setitimer(signal.ITIMER_REAL, req["job_timeout"])
        try:
            try:
                value = fn(m, str(out_dir), **job.get("kwargs", {}))
            except Exception as exc:  # noqa: BLE001
                m.trace_log.append("raise")
                m.results.append({"label": "raise", "raised": enc.encode(exc)})
            else:
                m.trace_log.append("return")
                m.results.append({"label": "return", "value": enc.encode(value)})
        except JobTimeout:
            status, info = "timeout", f"job exceeded {req['job_timeout']}s"
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            os.chdir(cwd)
    stderr = enc.text(stderr_path.read_bytes().decode("utf-8", "surrogateescape"))
    ended = outcome.window_end()
    artifacts, dirs, deleted = snapshot(jobdir, m.copies, outcome)
    return {
        "status": status,
        "info": info,
        "stderr": stderr,
        "results": m.results,
        "trace": m.trace_log,
        "artifacts": artifacts,
        "dirs": dirs,
        "deleted": deleted,
        "generated_workbooks": m.generated_workbooks,
        "fixtures": m.fixture_hashes,
        "window": [started.isoformat(), ended.isoformat()],
    }


def snapshot(jobdir, copies, outcome):
    """Every file the job left in its directory except unchanged fixture copies, plus empty
    directories and fixture copies that disappeared."""
    artifacts, dirs = {}, []
    for path in sorted(jobdir.rglob("*")):
        rel = path.relative_to(jobdir).as_posix()
        if path.is_dir():
            if rel not in ("in", "out") and not any(path.iterdir()):
                dirs.append(rel + "/")
            continue
        data = path.read_bytes()
        name = rel[len("in/") :] if rel.startswith("in/") else None
        if name in copies and hashlib.sha256(data).hexdigest() == copies[name]:
            continue
        artifacts[rel] = outcome.b64(data)
    deleted = [f"{d}/" for d in ("in", "out") if not (jobdir / d).is_dir()]
    deleted += sorted(f"in/{n}" for n in copies if not (jobdir / "in" / n).exists())
    return artifacts, dirs, deleted


if __name__ == "__main__":
    main(sys.argv)
