import inspect

import pytest

from joinwright import errors


def _error_classes() -> list[type[BaseException]]:
    return [
        cls
        for _, cls in inspect.getmembers(errors, inspect.isclass)
        if issubclass(cls, BaseException)
    ]


@pytest.mark.parametrize("cls", _error_classes(), ids=lambda cls: cls.__name__)
def test_every_error_derives_from_joinwright_error(cls: type[BaseException]) -> None:
    assert issubclass(cls, errors.JoinwrightError)


def test_all_errors_are_exported() -> None:
    assert sorted(errors.__all__) == sorted(cls.__name__ for cls in _error_classes())


def test_errors_carry_an_optional_hint() -> None:
    error = errors.ConflictError("it exists", hint="Move it.")
    assert str(error) == "it exists"
    assert error.hint == "Move it."
    assert errors.PlanError("bad").hint is None


def test_generator_failed_error_has_a_location() -> None:
    error = errors.GeneratorFailedError("failed", generator="g", location="g.py, line 1, in g")
    assert (error.generator, error.location, error.hint) == ("g", "g.py, line 1, in g", None)
    assert errors.GeneratorFailedError("failed", generator="g").location is None
