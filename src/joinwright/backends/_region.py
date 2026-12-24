"""The region edit backend: :class:`~joinwright.ops.ReplaceRegion` in any text file
(ADR-0021).

It handles every file type (``extensions = ("*",)``), and is asked after the backends for
the file's type, which don't apply ``ReplaceRegion``. It doesn't parse the file: the
engine checks the result with the file type's backend, if there is one.
"""

from pathlib import PurePosixPath

from joinwright._plan import Operation
from joinwright.backends._cutting import cut_lines
from joinwright.errors import ConflictError, PlanError
from joinwright.ops._region import MARKER, Comment, ReplaceRegion, marker

__all__ = ["RegionBackend", "comment_for", "has_markers"]

_HASH = (
    ".py .pyi .sh .bash .zsh .fish .ps1 .rb .pl .r .toml .yaml .yml .cfg .ini .conf .env"
    " .properties .tf .tfvars .hcl .nix .cmake .mk .txt .gitignore .dockerignore"
    " .gitattributes .editorconfig .containerfile .dockerfile"
)
_SLASHES = (
    ".js .mjs .cjs .jsx .ts .mts .cts .tsx .go .rs .java .kt .kts .scala .swift .c .h .cc"
    " .cpp .hpp .cs .dart .php .groovy .gradle .proto .zig .scss .less .jsonc"
)
_SYNTAX: dict[str, Comment | None] = {
    **dict.fromkeys(_HASH.split(), "#"),
    **dict.fromkeys(_SLASHES.split(), "//"),
    **dict.fromkeys([".sql", ".lua", ".hs", ".elm"], "--"),
    **dict.fromkeys([".tex", ".erl"], "%"),
    **dict.fromkeys([".clj", ".el", ".lisp"], ";"),
    **dict.fromkeys(
        [".html", ".htm", ".xhtml", ".xml", ".svg", ".md", ".markdown", ".vue"], ("<!--", "-->")
    ),
    ".css": ("/*", "*/"),
    ".rst": "..",
    ".json": None,  # no comments
}
_NAMES: dict[str, Comment] = dict.fromkeys(
    [
        "Dockerfile",
        "Containerfile",
        "Makefile",
        "makefile",
        "GNUmakefile",
        "Procfile",
        "Gemfile",
        "Rakefile",
        "Vagrantfile",
        "Justfile",
        "justfile",
        "CODEOWNERS",
    ],
    "#",
)


def comment_for(path: str) -> Comment | None:
    """The comment syntax of ``path``'s type, or ``None`` if joinwright doesn't know it.

    Raises:
        PlanError: for a JSON file, which can't have comments.
    """
    name = PurePosixPath(path).name
    if name in _NAMES:
        return _NAMES[name]
    suffix = PurePosixPath(path).suffix.lower() or name.lower()  # .gitignore has no suffix
    if suffix in _SYNTAX and _SYNTAX[suffix] is None:
        raise PlanError(
            f"ReplaceRegion {path!r}: JSON has no comments, so a JSON file can't have"
            " marked regions",
            hint="Edit it with SetKey or AppendToArray.",
        )
    return _SYNTAX.get(suffix)


class RegionBackend:
    """Applies :class:`~joinwright.ops.ReplaceRegion` to any text file."""

    name = "region"
    extensions = ("*",)

    def supports(self, op: Operation) -> bool:
        """Return whether ``op`` is a :class:`~joinwright.ops.ReplaceRegion`."""
        return isinstance(op, ReplaceRegion)

    def validate(self, source: str, path: str) -> None:
        """Any text will do: the file type's backend, if there is one, checks the rest."""

    def identity(self, op: Operation) -> str | None:
        """The region, so the manifest can update its content in place."""
        return f"region {op.region_id!r}" if isinstance(op, ReplaceRegion) else None

    def remove(self, source: str, op: Operation) -> str:
        """Return ``source`` without the region, its markers and the blank line above it."""
        assert isinstance(op, ReplaceRegion)
        lines = source.splitlines(keepends=True)
        begin, end = _span(op, *_markers(lines, op.region_id))
        return "".join(cut_lines(lines, begin, end + 1))

    def apply(self, source: str, op: Operation) -> str:
        """Return ``source`` with the region's content set, or the region added.

        Raises:
            ConflictError: if the region has other content (unless ``op.replace``), or its
                markers are missing one end or are there more than once.
            PlanError: if the region must be added and the file's comment syntax isn't
                known, or the file is JSON.
        """
        assert isinstance(op, ReplaceRegion)
        known = comment_for(op.path)  # JSON is an error even with markers or a comment
        comment = op.comment or known
        lines = source.splitlines(keepends=True)
        begins, ends = _markers(lines, op.region_id)
        if not begins and not ends:
            return _add(source, op, comment)
        begin, end = _span(op, begins, ends)
        line = lines[begin]
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        current = "".join(_dedent(text, indent) for text in lines[begin + 1 : end])
        if current == op.content:
            return source
        if current.strip() and not op.replace:
            raise ConflictError(
                f"ReplaceRegion {op.path!r}: region {op.region_id!r} (lines {begin + 1} to"
                f" {end + 1}) has other content, and joinwright won't replace content it"
                " didn't write",
                hint=f"Empty region {op.region_id!r} in {op.path}, or change its content to"
                " the generator's, and run again.",
            )
        new = [indent + text if text.strip() else text for text in _lines(op.content)]
        return "".join([*lines[: begin + 1], *new, *lines[end:]])


def has_markers(source: str, region_id: str) -> bool:
    """Whether the markers of a region are in ``source``."""
    begins, ends = _markers(source.splitlines(keepends=True), region_id)
    return bool(begins and ends)


def _markers(lines: list[str], region_id: str) -> tuple[list[int], list[int]]:
    begins: list[int] = []
    ends: list[int] = []
    for number, line in enumerate(lines):
        match = MARKER.search(line)
        if match is not None and match["id"] == region_id:
            (ends if match["end"] == "END" else begins).append(number)
    return begins, ends


def _span(op: ReplaceRegion, begins: list[int], ends: list[int]) -> tuple[int, int]:
    where = f"ReplaceRegion {op.path!r}: region {op.region_id!r}"
    hint = f"Fix the markers of region {op.region_id!r} in {op.path} and run again."
    if len(begins) > 1 or len(ends) > 1:
        numbers = ", ".join(str(number + 1) for number in sorted([*begins, *ends]))
        raise ConflictError(
            f"{where} is marked more than once (lines {numbers}), so joinwright can't tell"
            " which to change",
            hint=hint,
        )
    if not ends or (begins and ends[0] < begins[0]):
        raise ConflictError(
            f"{where} has a BEGIN marker on line {begins[0] + 1} but no END marker after it",
            hint=hint,
        )
    if not begins:
        raise ConflictError(
            f"{where} has an END marker on line {ends[0] + 1} but no BEGIN marker before it",
            hint=hint,
        )
    return begins[0], ends[0]


def _dedent(line: str, indent: str) -> str:
    if not line.strip():
        return line.lstrip(" \t")  # a blank line, with or without its newline
    return line.removeprefix(indent)


def _lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def _add(source: str, op: ReplaceRegion, comment: Comment | None) -> str:
    """``source`` with the region added at ``op.position``, set apart by a blank line."""
    if comment is None:
        kind = PurePosixPath(op.path).suffix or PurePosixPath(op.path).name
        raise PlanError(
            f"ReplaceRegion {op.path!r}: joinwright doesn't know the comment syntax of"
            f" {kind!r} files, so it can't add the markers of region {op.region_id!r}",
            hint=f"Pass comment= to ReplaceRegion, e.g. comment='#', or add the markers"
            f" to {op.path} by hand.",
        )
    block = f"{marker(comment, False, op.region_id)}\n{op.content}"
    block += f"{marker(comment, True, op.region_id)}\n"
    if op.position == "end":
        if source and not source.endswith("\n"):
            source += "\n"
        apart = "\n" if source.strip() and not source.endswith("\n\n") else ""
        return source + apart + block
    head = ""
    if source.startswith(("#!", "<?xml")):  # a shebang or XML declaration stays first
        head, _, source = source.partition("\n")
        head += "\n"
    apart = "\n" if source.strip() and not source.startswith("\n") else ""
    return head + block + apart + source
