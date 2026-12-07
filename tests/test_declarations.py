import ast
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "check_declarations.py"


def run(package, allowlist=None):
    cmd = [sys.executable, str(SCRIPT), "--package", str(package)]
    if allowlist is not None:
        cmd += ["--allowlist", str(allowlist)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def test_committed_package_has_no_def():
    done = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr


def test_def_is_reported_with_its_line(tmp_path):
    (tmp_path / "shapes.py").write_text("class A:\n    def f(self):\n        pass\n")
    done = run(tmp_path)
    assert done.returncode == 1
    assert "shapes.py:2: def f" in done.stderr


def test_abc_register_is_reported_with_its_line(tmp_path):
    (tmp_path / "foreign.py").write_text(
        "import numbers\nclass R:\n    pass\nnumbers.Rational.register(R)\n"
    )
    done = run(tmp_path)
    assert done.returncode == 1
    assert "foreign.py:4: register()" in done.stderr


def test_async_nested_and_strings_are_judged_by_syntax(tmp_path):
    (tmp_path / "a.py").write_text(
        'X = "def not_a_function"\nasync def g():\n    pass\n'
    )
    done = run(tmp_path)
    assert "def g" in done.stderr
    assert "not_a_function" not in done.stderr


def test_a_lambda_is_reported_with_its_line(tmp_path):
    (tmp_path / "b.py").write_text(
        'X = "lambda: not_a_function"\nclass A:\n    size = property(lambda self: 1)\n'
    )
    done = run(tmp_path)
    assert done.returncode == 1, done.stderr
    assert "b.py:3: lambda" in done.stderr
    assert "b.py:1" not in done.stderr


def test_allowlisted_value_type_copy_may_define_functions(tmp_path):
    (tmp_path / "util.py").write_text("def inches(v):\n    return v\n")
    allow = tmp_path / "allow.txt"
    allow.write_text("# copies\nutil.py  # Length family\n")
    assert run(tmp_path, allow).returncode == 0
    assert run(tmp_path, tmp_path / "none.txt").returncode == 1


def native_names(package):
    """Every dotted name `python/rusty_pptx` takes from `_native`, as (file:line, path)."""
    found = []
    for source in sorted(package.rglob("*.py")):
        tree = ast.parse(source.read_text("utf-8"), filename=str(source))
        where = source.relative_to(package).as_posix()
        nodes = list(ast.walk(tree))
        inner = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
        for node in nodes:
            if isinstance(node, ast.ImportFrom) and node.module == "rusty_pptx._native":
                found += [(f"{where}:{node.lineno}", (a.name,)) for a in node.names]
            elif isinstance(node, ast.Attribute) and id(node) not in inner:
                chain = []
                tip = node
                while isinstance(tip, ast.Attribute):
                    chain.append(tip.attr)
                    tip = tip.value
                if isinstance(tip, ast.Name) and tip.id == "_native":
                    found.append((f"{where}:{node.lineno}", tuple(reversed(chain))))
    return found


def missing_native_names(package, native):
    missing = []
    for where, path in native_names(package):
        target = native
        for part in path:
            if not hasattr(target, part):
                missing.append(f"{where}: _native.{'.'.join(path)}")
                break
            target = getattr(target, part)
    return sorted(set(missing))


def stale_wheel(native, root=REPO):
    from tests.oracle.harness import source_hash

    built, tree = getattr(native, "__source_hash__", None), source_hash(root)
    if built == tree:
        return None
    return (
        f"installed _native hash {built} != checkout {tree}: rebuild with "
        "`uv run maturin build --release --out dist` and "
        "`uv pip install --no-cache --no-deps --force-reinstall dist/*.whl`"
    )


def test_the_installed_wheel_is_built_from_this_checkout():
    from rusty_pptx import _native

    assert stale_wheel(_native) is None, stale_wheel(_native)


def test_a_wheel_of_another_source_hash_is_reported():
    import types

    old = types.SimpleNamespace(__source_hash__="0" * 64)
    assert "rebuild with" in stale_wheel(old)
    assert "rebuild with" in stale_wheel(types.SimpleNamespace())


def test_every_native_name_the_package_uses_is_in_the_built_module():
    from rusty_pptx import _native

    missing = missing_native_names(REPO / "python" / "rusty_pptx", _native)
    assert missing == [], (
        "the built module lacks names python/ takes from it; a registration was "
        "dropped from crates/rusty-pptx-py:\n" + "\n".join(missing)
    )


def test_a_missing_native_name_is_reported_with_its_line(tmp_path):
    (tmp_path / "package.py").write_text(
        "from rusty_pptx import _native\n"
        "from rusty_pptx._native import parse_xml, _no_such_function\n"
        "A = _native._no_such_class._method\n"
        "B = _native.parse_xml\n"
    )
    from rusty_pptx import _native

    assert missing_native_names(tmp_path, _native) == [
        "package.py:2: _native._no_such_function",
        "package.py:3: _native._no_such_class._method",
    ]


def test_runtime_helpers_keep_behavior_native():
    """The Python functions the kit builds for its mixins hold nothing but argument forwarding."""
    import ast

    import rusty_pptx.shapes.placeholder
    import rusty_pptx.shapes.shapetree  # noqa: F401
    from rusty_pptx import _native

    sources = _native._kit_sources()
    assert sources
    for source in sources:
        [function] = ast.parse(source).body
        assert isinstance(function, ast.FunctionDef), source
        params = [a.arg for a in function.args.args]
        assert not (
            function.args.vararg or function.args.kwarg or function.args.kwonlyargs
        )
        [statement] = function.body
        assert isinstance(statement, ast.Return), source
        call = statement.value
        assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name), source
        assert call.func.id == "_target", source
        assert not call.keywords
        assert [a.id for a in call.args] == params, source
