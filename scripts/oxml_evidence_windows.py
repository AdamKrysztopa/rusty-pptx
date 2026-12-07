"""Coverage windows for gen_oxml_evidence: which executed lines a recorded result can depend on.

gen_oxml_evidence.py copies this module into the oracle venv next to its coverage `.pth` and
imports it there. In a worker the harness's `Facade` is built once per scenario, and every result
a scenario records (`record`, `attempt`, `relate`, ...) is appended to `Facade.results`.

A scenario function (`scn_*`) is cut into windows, one per execution of a statement, each its own
coverage context. When a result is recorded, the statement that records it is read for the
names it uses, and the statements before it in the function are followed backwards: one that
stores one of those names, or calls something on one, is part of what the result depends on, and
brings its own names in. The windows of those statements, calls made from them included, are
closed; the others (a call whose result nothing recorded reads, code after the last record) are
not, and the lines they ran do not show that a recorded result observed them.
"""

from __future__ import annotations

import ast
import importlib.abc
import importlib.machinery
import os
import sys

HARNESS = "tests.oracle.harness"
DIRECTORY_ENV = "RUSTY_EVIDENCE_WINDOWS"
SCENARIOS = os.path.join("tests", "oracle", "scenarios") + os.sep
TOOL = 3
# The facade handed to every scenario, which every recording statement goes through.
IGNORED = frozenset({"m"})

_window = 0
_frames: dict[int, list[tuple[int, int]]] = {}
_last_key: dict[int, int] = {}
_written: set[int] = set()
_parsed: dict[str, _File] = {}


class _Statement:
    __slots__ = ("calls", "key", "loads", "roots", "stores")

    def __init__(
        self, key: int, stores: set, loads: set, roots: set, calls: bool = False
    ):
        self.key = key
        self.stores = stores
        self.loads = loads
        self.roots = roots
        self.calls = calls


def _names(node: ast.AST, ctx) -> set[str]:
    return {
        n.id
        for n in ast.walk(node)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ctx)
    }


def _root(node: ast.AST) -> str | None:
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Call)):
        node = node.value if not isinstance(node, ast.Call) else node.func
    return node.id if isinstance(node, ast.Name) else None


def _statement(node: ast.AST, parts: list[ast.AST]) -> _Statement:
    stores, loads, roots = set(), set(), set()
    calls = False
    for part in parts:
        stores |= _names(part, (ast.Store, ast.Del))
        loads |= _names(part, ast.Load)
        for sub in ast.walk(part):
            if isinstance(sub, ast.Call):
                calls = True
                roots.add(_root(sub.func))
            elif isinstance(sub, (ast.Attribute, ast.Subscript)) and isinstance(
                sub.ctx, (ast.Store, ast.Del)
            ):
                roots.add(_root(sub))
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        stores.add(node.name)
    roots.discard(None)
    return _Statement(node.lineno, stores, loads, roots, calls)


def _flatten(body: list[ast.stmt], out: list[_Statement]) -> None:
    for node in body:
        if isinstance(node, (ast.For, ast.AsyncFor)):
            out.append(_statement(node, [node.target, node.iter]))
            _flatten(node.body + node.orelse, out)
        elif isinstance(node, (ast.While, ast.If)):
            out.append(_statement(node, [node.test]))
            _flatten(node.body + node.orelse, out)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            out.append(_statement(node, list(node.items)))
            _flatten(node.body, out)
        elif isinstance(node, ast.Try):
            _flatten(node.body, out)
            for handler in node.handlers:
                out.append(
                    _Statement(handler.lineno, {handler.name} - {None}, set(), set())
                )
                _flatten(handler.body, out)
            _flatten(node.orelse + node.finalbody, out)
        else:
            out.append(_statement(node, [node]))


class _File:
    """A scenario file: each function's statements and the first line of every statement."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as source:
            tree = ast.parse(source.read())
        self.functions: dict[tuple[str, int], list[_Statement]] = {}
        # Names a function binds itself; the others (modules, helpers) say nothing of which
        # objects its statements pass on.
        self.local: dict[tuple[str, int], frozenset[str]] = {}
        self.start: dict[int, int] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                statements: list[_Statement] = []
                _flatten(node.body, statements)
                first = min([d.lineno for d in node.decorator_list] + [node.lineno])
                self.functions[(node.name, first)] = statements
                params = {a.arg for a in ast.walk(node.args) if isinstance(a, ast.arg)}
                self.local[(node.name, first)] = frozenset(
                    params.union(*(s.stores for s in statements))
                )
        for node in ast.walk(tree):
            if isinstance(node, ast.stmt) and not isinstance(
                node,
                (ast.If, ast.For, ast.While, ast.With, ast.Try, ast.FunctionDef),
            ):
                for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                    self.start.setdefault(line, node.lineno)
        self.slices: dict[tuple[tuple[str, int], int], frozenset[int]] = {}

    def key(self, line: int) -> int:
        return self.start.get(line, line)

    def slice(self, function: tuple[str, int], key: int) -> frozenset[int]:
        found = self.slices.get((function, key))
        if found is not None:
            return found
        statements = self.functions.get(function, [])
        index = next((i for i, s in enumerate(statements) if s.key == key), None)
        if index is None:
            result = frozenset({key})
        else:
            local = self.local[function] - IGNORED
            relevant = set(statements[index].loads) & local
            kept = {key}
            changed = True
            while changed:
                changed = False
                for s in reversed(statements[:index]):
                    if s.key in kept:
                        continue
                    if (
                        (s.stores & relevant)
                        or (s.roots & relevant)
                        or (s.calls and s.loads & relevant)
                    ):
                        kept.add(s.key)
                        relevant |= s.loads & local
                        changed = True
            result = frozenset(kept)
        self.slices[(function, key)] = result
        return result


def _file(path: str) -> _File:
    if path not in _parsed:
        _parsed[path] = _File(path)
    return _parsed[path]


def _coverage():
    import coverage

    return coverage.Coverage.current()


def _context(index: int) -> str:
    return f"{os.getpid()}-{index}"


def _scenario_code(code) -> bool:
    return code.co_name.startswith("scn_") and SCENARIOS in code.co_filename


def _on_line(code, line: int):
    if not _scenario_code(code):
        return sys.monitoring.DISABLE
    global _window
    frame = sys._getframe(1)
    key = _file(code.co_filename).key(line)
    fid = id(frame)
    if _last_key.get(fid) == key and fid in _frames:
        return None
    cov = _coverage()
    if cov is None:
        return None
    _window += 1
    _last_key[fid] = key
    _frames.setdefault(fid, []).append((_window, key))
    cov.switch_context(_context(_window))
    return None


def _scenario_frame():
    frame = sys._getframe(2)
    while frame is not None:
        if _scenario_code(frame.f_code):
            return frame
        frame = frame.f_back
    return None


def close_windows(directory: str) -> None:
    """A result was recorded: close the windows its statement depends on."""
    frame = _scenario_frame()
    if frame is None or _coverage() is None:
        return
    code = frame.f_code
    scenario = _file(code.co_filename)
    key = scenario.key(frame.f_lineno)
    wanted = scenario.slice((code.co_name, code.co_firstlineno), key)
    fresh = [
        index
        for index, statement in _frames.get(id(frame), [])
        if statement in wanted and index not in _written
    ]
    if fresh:
        _written.update(fresh)
        with open(os.path.join(directory, f"{os.getpid()}.closed"), "a") as f:
            f.write("".join(f"{_context(index)}\n" for index in fresh))


def results_list(directory: str):
    class Results(list):
        def append(self, item):
            super().append(item)
            close_windows(directory)

    return Results


def instrument(module, directory: str) -> None:
    facade = module.Facade
    init = facade.__init__
    results = results_list(directory)

    def __init__(self, *args, **kwargs):
        init(self, *args, **kwargs)
        self.results = results(self.results)
        _frames.clear()
        _last_key.clear()

    facade.__init__ = __init__


class _Finder(importlib.abc.MetaPathFinder):
    def __init__(self, directory: str):
        self.directory = directory

    def find_spec(self, name, path=None, target=None):
        if name != HARNESS:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is None or spec.loader is None:
            return spec
        loader, directory = spec.loader, self.directory
        exec_module = loader.exec_module

        def run(module):
            exec_module(module)
            instrument(module, directory)

        loader.exec_module = run
        return spec


def install() -> None:
    directory = os.environ.get(DIRECTORY_ENV)
    if not directory:
        return
    sys.meta_path.insert(0, _Finder(directory))
    sys.monitoring.use_tool_id(TOOL, "oxml-evidence-windows")
    sys.monitoring.register_callback(TOOL, sys.monitoring.events.LINE, _on_line)
    sys.monitoring.set_events(TOOL, sys.monitoring.events.LINE)


install()
