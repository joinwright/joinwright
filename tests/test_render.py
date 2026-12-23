import sys
from pathlib import Path

import pytest

from joinwright import Templates
from joinwright.errors import TemplateError, TemplateNotFoundError


def _templates(tmp_path: Path, files: dict[str, str]) -> Templates:
    for name, text in files.items():
        path = tmp_path / "templates" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    (tmp_path / "templates").mkdir(exist_ok=True)
    return Templates.from_directory(tmp_path / "templates")


def test_renders_with_context(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"hello.txt.j2": "Hello {{ name }}!\n"})
    assert templates.render("hello.txt.j2", {"name": "world"}) == "Hello world!\n"


def test_keeps_a_missing_trailing_newline_missing(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"a.j2": "no newline", "b.j2": "newline\n"})
    assert templates.render("a.j2", {}) == "no newline"
    assert templates.render("b.j2", {}) == "newline\n"


def test_block_tags_on_their_own_line_leave_no_blank_lines(tmp_path: Path) -> None:
    template = (
        "items = [\n    {% for item in items %}\n    {{ item | tojson }},\n    {% endfor %}\n]\n"
    )
    templates = _templates(tmp_path, {"list.py.j2": template})
    rendered = templates.render("list.py.j2", {"items": ["a", "b"]})
    assert rendered == 'items = [\n    "a",\n    "b",\n]\n'


def test_does_not_html_escape(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"a.j2": "{{ code }}"})
    assert templates.render("a.j2", {"code": "a < b && c > 'd'"}) == "a < b && c > 'd'"


def test_undefined_variable_is_an_error(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"a.j2": "{{ name }} {{ missing }}"})
    with pytest.raises(
        TemplateError,
        match=r"template 'a.j2': 'missing' is undefined. Variables provided: name, x",
    ):
        templates.render("a.j2", {"x": 1, "name": "n"})


def test_undefined_variable_with_no_context(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"a.j2": "{{ missing.attr }}"})
    with pytest.raises(TemplateError, match=r"Variables provided: \(nothing\)"):
        templates.render("a.j2", {})


def test_syntax_error_names_template_and_line(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"bad.j2": "ok\n{% if %}\n"})
    with pytest.raises(TemplateError, match=r"syntax error in template 'bad.j2', line 2"):
        templates.render("bad.j2", {})


def test_missing_template_suggests_a_close_match(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"router.py.j2": "", "test.py.j2": ""})
    with pytest.raises(TemplateNotFoundError) as exc:
        templates.render("ruoter.py.j2", {})
    message = str(exc.value)
    assert message.startswith("template 'ruoter.py.j2' not found in directory ")
    assert message.endswith("Did you mean 'router.py.j2'? Available: router.py.j2, test.py.j2.")


def test_missing_template_without_close_match(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"a.j2": ""})
    with pytest.raises(TemplateNotFoundError, match=r"\. Available: a\.j2\.$"):
        templates.render("zzzzzz", {})


def test_missing_template_lists_at_most_ten(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {f"t{i:02}.j2": "" for i in range(12)})
    with pytest.raises(TemplateNotFoundError, match=r"t09\.j2, \.\.\. \(2 more\)\.$"):
        templates.render("zzzzzz", {})


def test_missing_template_in_an_empty_directory(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {})
    with pytest.raises(TemplateNotFoundError, match=r"It contains no templates"):
        templates.render("a.j2", {})


def test_missing_included_template_is_named(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"outer.j2": "{% include 'inner.j2' %}"})
    with pytest.raises(TemplateNotFoundError, match=r"template 'inner.j2' not found"):
        templates.render("outer.j2", {})


def test_from_directory_requires_an_existing_directory(tmp_path: Path) -> None:
    with pytest.raises(TemplateError, match=r"template directory .* does not exist"):
        Templates.from_directory(tmp_path / "nope")


def test_names_lists_templates_including_subdirectories(tmp_path: Path) -> None:
    templates = _templates(tmp_path, {"b.j2": "", "sub/a.j2": ""})
    assert templates.names() == ["b.j2", "sub/a.j2"]


def test_from_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    package = tmp_path / "jw_fixture_pkg"
    (package / "templates").mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "templates" / "a.j2").write_text("from {{ where }}\n")
    monkeypatch.syspath_prepend(tmp_path)
    templates = Templates.from_package("jw_fixture_pkg")
    assert templates.render("a.j2", {"where": "package"}) == "from package\n"
    assert repr(templates) == "Templates(package 'jw_fixture_pkg', directory 'templates')"


def test_from_package_missing_package() -> None:
    with pytest.raises(TemplateError, match=r"can't load templates from package 'jw_no_such_pkg'"):
        Templates.from_package("jw_no_such_pkg")


def test_from_package_missing_directory() -> None:
    with pytest.raises(TemplateError, match=r"directory 'no_templates_here'"):
        Templates.from_package("joinwright", "no_templates_here")


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("{{ 1 + 'a' }}", r"^template 'a' failed: TypeError: "),
        ("{{ leave() }}", r"^template 'a' failed: SystemExit: 3$"),
    ],
)
def test_a_template_that_fails(tmp_path: Path, source: str, message: str) -> None:
    (tmp_path / "a").write_text(source)

    def leave() -> None:
        sys.exit(3)

    with pytest.raises(TemplateError, match=message):
        Templates.from_directory(tmp_path).render("a", {"leave": leave})
