import sys
import types
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from joinwright import Context, Generator, NoOptions, Plan, Templates, generator, ops
from joinwright._generators import default_templates_dir, module_file
from joinwright._workspace import Workspace
from joinwright.errors import GeneratorDefinitionError, InvalidPathError, PlanError


@dataclass
class Options:
    name: str


def _context(root: Path, name: str = "g") -> Context:
    return Context(Workspace(root), name)


# --- the decorator ---------------------------------------------------------------------


def test_decorator_returns_a_generator() -> None:
    @generator("make-thing", options=Options, description="Make a thing.")
    def make_thing(opts: Options, ctx: Context) -> Plan:
        return Plan([ops.CreateFile(f"{opts.name}.txt", "x\n")])

    assert isinstance(make_thing, Generator)
    assert make_thing.name == "make-thing"
    assert make_thing.options is Options
    assert make_thing.description == "Make a thing."
    assert make_thing.templates is None
    assert "make-thing" in repr(make_thing)


def test_description_defaults_to_the_docstring_summary() -> None:
    @generator("documented")
    def documented(opts: NoOptions, ctx: Context) -> Plan:
        """Add a
        LICENSE file.

        Longer explanation that isn't part of the description.
        """
        return Plan([])

    @generator("undocumented")
    def undocumented(opts: NoOptions, ctx: Context) -> Plan:
        return Plan([])

    assert documented.description == "Add a LICENSE file."
    assert undocumented.description == ""


def test_options_default_to_no_options() -> None:
    @generator("no-options")
    def no_options(opts: NoOptions, ctx: Context) -> Plan:
        return Plan([])

    assert no_options.options is NoOptions


@pytest.mark.parametrize("name", ["a", "license", "fastapi-router", "v2-api", "a1-b2-c3"])
def test_valid_names(name: str) -> None:
    assert generator(name)(lambda opts, ctx: Plan([])).name == name


@pytest.mark.parametrize(
    "name", ["", "License", "fastapi_router", "-a", "a-", "a--b", "1a", "a b", "a.b", 7]
)
def test_invalid_names_are_a_definition_error(name: object) -> None:
    with pytest.raises(GeneratorDefinitionError, match=r"generator name .* is not valid"):
        generator(name)  # type: ignore[call-overload]


def test_invalid_options_name_the_generator() -> None:
    @dataclass
    class Bad:
        mapping: dict[str, str]

    with pytest.raises(
        GeneratorDefinitionError, match=r"^generator 'bad': option 'mapping' of Bad has unsupported"
    ):
        generator("bad", options=Bad)


# --- calling a generator ---------------------------------------------------------------


def test_calling_returns_the_plan(tmp_path: Path) -> None:
    @generator("thing", options=Options)
    def thing(opts: Options, ctx: Context) -> Plan:
        return Plan([ops.CreateFile(f"{opts.name}.txt", ctx.generator)])

    plan = thing(Options("a"), _context(tmp_path, "thing"))
    assert plan.ops == (ops.CreateFile("a.txt", "thing"),)
    assert plan.templates is None


@pytest.mark.parametrize("container", [list, tuple])
def test_a_list_of_ops_is_wrapped_in_a_plan(tmp_path: Path, container: type) -> None:
    @generator("listed")
    def listed(opts: NoOptions, ctx: Context) -> list[ops.CreateFile]:
        return container([ops.CreateFile("a.txt", "a")])  # type: ignore[no-any-return]

    assert listed(NoOptions(), _context(tmp_path)) == Plan([ops.CreateFile("a.txt", "a")])


def test_other_return_values_are_a_plan_error(tmp_path: Path) -> None:
    @generator("broken")
    def broken(opts: NoOptions, ctx: Context) -> Plan:
        return "oops"  # type: ignore[return-value]

    with pytest.raises(PlanError, match=r"generator 'broken' returned str; expected a Plan"):
        broken(NoOptions(), _context(tmp_path))


def _module_with_templates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, with_dir: bool
) -> types.ModuleType:
    module = types.ModuleType("jw_test_gen_module")
    module.__file__ = str(tmp_path / "gens" / "module.py")
    if with_dir:
        (tmp_path / "gens" / "templates").mkdir(parents=True)
        (tmp_path / "gens" / "templates" / "a.txt.j2").write_text("from {{ where }}\n")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


def _render_generator(module: types.ModuleType, **kwargs: object) -> Generator[NoOptions]:
    def render(opts: NoOptions, ctx: Context) -> Plan:
        return Plan([ops.Render("a.txt.j2", "a.txt", where="module")])

    render.__module__ = module.__name__
    return generator("render", **kwargs)(render)  # type: ignore[call-overload,no-any-return]


def test_default_templates_are_next_to_the_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _module_with_templates(tmp_path, monkeypatch, with_dir=True)
    gen = _render_generator(module)
    assert module_file(gen) == tmp_path / "gens" / "module.py"
    assert default_templates_dir(gen) == tmp_path / "gens" / "templates"
    plan = gen(NoOptions(), _context(tmp_path))
    assert plan.templates is not None
    assert plan.templates.render("a.txt.j2", {"where": "dir"}) == "from dir\n"


def test_explicit_templates_override_the_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _module_with_templates(tmp_path, monkeypatch, with_dir=True)
    other = tmp_path / "other"
    other.mkdir()
    templates = Templates.from_directory(other)
    gen = _render_generator(module, templates=templates)
    assert gen(NoOptions(), _context(tmp_path)).templates is templates


def test_templates_set_by_the_plan_win(tmp_path: Path) -> None:
    templates = Templates.from_directory(tmp_path)

    @generator("own", templates=Templates.from_directory(tmp_path))
    def own(opts: NoOptions, ctx: Context) -> Plan:
        return Plan([ops.Render("a.j2", "a")], templates=templates)

    assert own(NoOptions(), _context(tmp_path)).templates is templates


def test_render_without_templates_says_where_to_put_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _module_with_templates(tmp_path, monkeypatch, with_dir=False)
    gen = _render_generator(module)
    with pytest.raises(
        PlanError,
        match=r"generator 'render' uses Render but has no templates: create '.*/gens/templates'",
    ):
        gen(NoOptions(), _context(tmp_path))


def test_render_without_a_module_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = types.ModuleType("jw_test_no_file")  # e.g. code typed into a REPL
    monkeypatch.setitem(sys.modules, module.__name__, module)
    gen = _render_generator(module)
    assert module_file(gen) is None
    assert default_templates_dir(gen) is None
    with pytest.raises(PlanError, match=r"add a templates/ directory, or pass templates="):
        gen(NoOptions(), _context(tmp_path))


def test_plans_without_render_need_no_templates(tmp_path: Path) -> None:
    @generator("plain")
    def plain(opts: NoOptions, ctx: Context) -> Plan:
        return Plan([ops.CreateFile("a.txt", "")])

    assert plain(NoOptions(), _context(tmp_path)).templates is None


# --- the context -----------------------------------------------------------------------


def test_context_reads_the_project(tmp_path: Path) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_bytes(b"app = 1\r\n")
    context = _context(tmp_path, "router")
    assert context.project == tmp_path.resolve()
    assert context.generator == "router"
    assert context.read("app/main.py") == "app = 1\n"
    assert context.read("missing.py") is None
    assert context.exists("app/main.py")
    assert not context.exists("missing.py")
    with pytest.raises(InvalidPathError):
        context.read("../outside.py")


def test_context_glob(tmp_path: Path) -> None:
    for path in ["app/b.py", "app/a.py", "app/sub/c.py", "app/notes.txt", ".hidden/x.py"]:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("")
    (tmp_path / "app" / "dir.py").mkdir()
    context = _context(tmp_path)
    assert context.glob("app/*.py") == ["app/a.py", "app/b.py"]
    assert context.glob("app/**/*.py") == ["app/a.py", "app/b.py", "app/sub/c.py"]
    assert context.glob("./app/*.txt") == ["app/notes.txt"]
    assert context.glob("nothing/*") == []


@pytest.mark.parametrize("pattern", ["../*", "/etc/*", ""])
def test_context_glob_stays_in_the_project(tmp_path: Path, pattern: str) -> None:
    with pytest.raises(InvalidPathError):
        _context(tmp_path).glob(pattern)


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlinks")
def test_context_glob_skips_links_out_of_the_project(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "secret.py").write_text("")
    (project / "inside.py").write_text("")
    (project / "outside.py").symlink_to(tmp_path / "secret.py")
    assert _context(project).glob("*.py") == ["inside.py"]


def iter_ops() -> Iterator[ops.CreateFile]:
    yield ops.CreateFile("a", "")


@pytest.mark.parametrize(
    ("result", "hint"),
    [
        (None, "Is there a return missing at the end of its function?"),
        (
            ops.CreateFile("a", ""),
            "Put the operation in a list: return [ops.CreateFile(...)].",
        ),
        ("oops", None),
        (iter_ops(), "Return a list of the operations instead of using yield."),
    ],
)
def test_hints_for_other_return_values(tmp_path: Path, result: object, hint: str | None) -> None:
    broken = generator("broken")(lambda opts, ctx: result)  # type: ignore[arg-type, return-value]
    with pytest.raises(PlanError) as exc_info:
        broken(NoOptions(), _context(tmp_path))
    assert exc_info.value.hint == hint


def test_the_function_must_take_the_options_and_the_context() -> None:
    with pytest.raises(
        GeneratorDefinitionError,
        match=r"^generator 'g': its function must take two arguments, \(opts, ctx\), but takes"
        r" \(ctx\)$",
    ):
        generator("g")(lambda ctx: [])  # type: ignore[arg-type, misc]
    generator("g")(lambda *args: [])


@pytest.mark.parametrize("error", [ValueError("no signature found"), AttributeError("dom")])
def test_a_function_whose_signature_cannot_be_read_is_accepted(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def no_signature(function: object) -> None:
        raise error

    monkeypatch.setattr("joinwright._generators.inspect.signature", no_signature)
    assert generator("g")(lambda opts, ctx: []).name == "g"


def test_the_decorator_needs_a_name() -> None:
    with pytest.raises(
        GeneratorDefinitionError,
        match=r'^@generator needs a name: write @generator\("my-generator"\) above thing$',
    ):

        @generator  # type: ignore[call-overload]
        def thing(opts: NoOptions, ctx: Context) -> Plan:
            return Plan([])


@pytest.mark.filterwarnings("error")  # Python warns about a coroutine that's never awaited
def test_hints_for_async_functions(tmp_path: Path) -> None:
    async def coroutine(opts: NoOptions, ctx: Context) -> list[ops.CreateFile]:
        return []

    async def asyncgen(opts: NoOptions, ctx: Context) -> AsyncIterator[ops.CreateFile]:
        yield ops.CreateFile("a", "")

    for function, hint in (
        (coroutine, "Its function can't be async: write def instead of async def."),
        (asyncgen, "Return a list of the operations instead of using yield."),
    ):
        with pytest.raises(PlanError) as exc_info:
            generator("g")(function)(NoOptions(), _context(tmp_path))  # type: ignore[arg-type]
        assert exc_info.value.hint == hint


@pytest.mark.skipif(sys.version_info < (3, 14), reason="Python evaluated annotations earlier")
@pytest.mark.parametrize(
    "signature",
    [
        "(opts, ctx) -> xml.dom.minidom.Document",  # AttributeError
        '(opts: "Later" | None, ctx)',  # TypeError
        "(opts, ctx: Context)",  # NameError
        "(opts, ctx: 1 / 0)",
    ],
)
def test_annotations_that_cannot_be_evaluated(signature: str) -> None:
    namespace: dict[str, object] = {"generator": generator, "xml": types.ModuleType("xml")}
    exec(f"@generator('g')\ndef g{signature}:\n    return []\n", namespace)
    found = namespace["g"]
    assert isinstance(found, Generator)
    assert found.name == "g"
