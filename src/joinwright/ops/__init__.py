"""Operations: declarative changes a plan makes to a project."""

from joinwright.ops._code import AppendToList, InsertInto, Position
from joinwright.ops._config import AddDependency, AppendToArray, ConfigValue, SetKey
from joinwright.ops._files import CreateFile, CreateOnce, Render
from joinwright.ops._imports import AddImport
from joinwright.ops._region import Comment, ReplaceRegion

__all__ = [
    "AddDependency",
    "AddImport",
    "AppendToArray",
    "AppendToList",
    "Comment",
    "ConfigValue",
    "CreateFile",
    "CreateOnce",
    "InsertInto",
    "Position",
    "Render",
    "ReplaceRegion",
    "SetKey",
]
