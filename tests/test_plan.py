import dataclasses

import pytest

from joinwright import Operation, Plan, ops
from joinwright.errors import InvalidPathError, PlanError


def test_plan_stores_ops_as_a_tuple() -> None:
    op = ops.CreateFile("a.txt", "a\n")
    plan = Plan([op])
    assert plan.ops == (op,)
    assert plan.templates is None


def test_plan_rejects_items_that_are_not_operations() -> None:
    with pytest.raises(PlanError, match=r"plan item 1 is not an operation: 'oops'"):
        Plan([ops.CreateFile("a.txt", ""), "oops"])  # type: ignore[list-item]


def test_plan_is_frozen() -> None:
    plan = Plan([])
    with pytest.raises(dataclasses.FrozenInstanceError):
        plan.ops = ()  # type: ignore[misc]


def test_create_file_normalizes_and_validates_its_path() -> None:
    assert ops.CreateFile("./a//b.txt", "").path == "a/b.txt"
    with pytest.raises(InvalidPathError):
        ops.CreateFile("../b.txt", "")


def test_create_file_rejects_non_text_content() -> None:
    with pytest.raises(PlanError, match=r"CreateFile 'a.bin': content must be a str, not bytes"):
        ops.CreateFile("a.bin", b"\x00")  # type: ignore[arg-type]


def test_ops_are_operations_and_hashable() -> None:
    create = ops.CreateFile("a.txt", "a")
    render = ops.Render("t.j2", "b.txt", name="x")
    assert isinstance(create, Operation)
    assert isinstance(render, Operation)
    assert len({create, ops.CreateFile("a.txt", "a"), render}) == 2


def test_render_collects_context_keywords() -> None:
    render = ops.Render("t.j2", "./out.txt", name="invoices", count=2)
    assert render.template == "t.j2"
    assert render.path == "out.txt"
    assert dict(render.context) == {"name": "invoices", "count": 2}
    assert render == ops.Render("t.j2", "out.txt", name="invoices", count=2)


def test_render_context_may_use_the_names_template_and_path() -> None:
    render = ops.Render("t.j2", "out.txt", template="inner", path="p")
    assert dict(render.context) == {"template": "inner", "path": "p"}


def test_render_context_is_a_read_only_copy() -> None:
    context: dict[str, object] = {"name": "a"}
    render = ops.Render("t.j2", "out.txt", **context)
    context["name"] = "b"
    assert render.context["name"] == "a"
    with pytest.raises(TypeError):
        render.context["name"] = "c"  # type: ignore[index]


@pytest.mark.parametrize("template", ["", None])
def test_render_requires_a_template_name(template: object) -> None:
    with pytest.raises(PlanError, match=r"template must be a non-empty str"):
        ops.Render(template, "out.txt")  # type: ignore[arg-type]


def test_render_validates_its_path() -> None:
    with pytest.raises(InvalidPathError, match=r"absolute"):
        ops.Render("t.j2", "/out.txt")


def test_a_list_in_a_plan_says_how_to_add_its_operations() -> None:
    with pytest.raises(PlanError, match=r"plan item 0 is not an operation") as exc_info:
        Plan([[ops.CreateFile("a", "")]])  # type: ignore[list-item]
    assert exc_info.value.hint == (
        "To add the operations of another list, put a * before it: [ops.CreateFile(...), *more]."
    )
