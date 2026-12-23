"""Operations: declarative changes a plan makes to a project."""

from joinwright.ops.code import AppendToList, InsertInto, Position
from joinwright.ops.config import AddDependency, AppendToArray, ConfigValue, SetKey
from joinwright.ops.files import CreateFile, CreateOnce, Render
from joinwright.ops.imports import AddImport
from joinwright.ops.region import Comment, ReplaceRegion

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
