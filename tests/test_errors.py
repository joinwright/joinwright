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
