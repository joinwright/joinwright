import shutil
import subprocess
from pathlib import Path

import pytest

from joinwright import FileChange, Plan, anchors, execute, ops
from joinwright._diff import unified_diff
from joinwright.testing import assert_snapshot
from tests.conftest import SNAPSHOTS

_MODULE = "".join(f"line {i}\n" for i in range(1, 13))


def test_no_changes_is_an_empty_diff() -> None:
    assert unified_diff([]) == ""
    assert unified_diff([FileChange("same.txt", "a\n", "a\n")]) == ""


def test_created_file() -> None:
    diff = unified_diff([FileChange("app/new.py", None, "a = 1\nb = 2\n")])
    assert_snapshot(diff, SNAPSHOTS / "diff_create.diff")


def test_deleted_file() -> None:
    diff = unified_diff([FileChange("old.txt", "bye\n", None)])
    assert_snapshot(diff, SNAPSHOTS / "diff_delete.diff")


def test_modified_file_with_context() -> None:
    after = _MODULE.replace("line 2\n", "line 2\nline 2.5\n").replace("line 11\n", "LINE 11\n")
    diff = unified_diff([FileChange("module.txt", _MODULE, after)])
    assert_snapshot(diff, SNAPSHOTS / "diff_modify.diff")


def test_context_lines_are_configurable() -> None:
    after = _MODULE.replace("line 6\n", "line six\n")
    diff = unified_diff([FileChange("module.txt", _MODULE, after)], context=1)
    assert_snapshot(diff, SNAPSHOTS / "diff_context_1.diff")


def test_missing_newline_at_end_of_file() -> None:
    changes = [
        FileChange("adds.txt", "no newline", "no newline\nnow\n"),
        FileChange("removes.txt", "a\n", "a\nb"),
    ]
    assert_snapshot(unified_diff(changes), SNAPSHOTS / "diff_no_newline.diff")


def test_files_are_ordered_by_path() -> None:
    changes = [
        FileChange("z.txt", None, "z\n"),
        FileChange("a/b.txt", "1\n", "2\n"),
        FileChange("a.txt", None, "a\n"),
    ]
    assert_snapshot(unified_diff(changes), SNAPSHOTS / "diff_ordering.diff")


def test_empty_new_file_has_only_headers() -> None:
    assert unified_diff([FileChange("empty.txt", None, "")]) == ("--- /dev/null\n+++ b/empty.txt\n")


# Characters str.splitlines() treats as line breaks, but git and patch don't.
_ODD = "form\ffeed\nlone\rcr\nvertical\vtab\nnext\x85line\nline\u2028separator\n"


def test_only_newline_splits_lines() -> None:
    after = _ODD.replace("vertical", "VERTICAL")
    diff = unified_diff([FileChange("odd.txt", _ODD, after)])
    assert_snapshot(diff, SNAPSHOTS / "diff_odd_line_breaks.diff")
    assert "No newline" not in diff
    assert diff.count("\n") == 3 + 5 + 1  # headers, five context/removed lines, one added


def test_last_line_without_newline_keeps_odd_characters() -> None:
    diff = unified_diff([FileChange("f.txt", None, "a\fb")])
    assert diff.endswith("@@ -0,0 +1 @@\n+a\fb\n\\ No newline at end of file\n")


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@needs_git
def test_diff_with_odd_line_breaks_applies_with_git_apply(tmp_path: Path) -> None:
    (tmp_path / "odd.txt").write_bytes(_ODD.encode())
    after = _ODD.replace("lone", "LONE") + "end\fno newline"
    (tmp_path / "change.patch").write_bytes(
        unified_diff([FileChange("odd.txt", _ODD, after)]).encode()
    )
    subprocess.run(["git", "apply", "change.patch"], cwd=tmp_path, check=True, capture_output=True)
    assert (tmp_path / "odd.txt").read_bytes() == after.encode()


@needs_git
def test_diff_applies_with_git_apply(tmp_path: Path) -> None:
    (tmp_path / "module.txt").write_text(_MODULE)
    (tmp_path / "old.txt").write_text("bye\n")
    (tmp_path / "tail.txt").write_text("x\ny")
    changes = [
        FileChange("module.txt", _MODULE, _MODULE.replace("line 4\n", "")),
        FileChange("old.txt", "bye\n", None),
        FileChange("new/file.txt", None, "hello\n"),
        FileChange("tail.txt", "x\ny", "x\nz\n"),
    ]
    patch = tmp_path / "change.patch"
    patch.write_text(unified_diff(changes))
    subprocess.run(
        ["git", "apply", str(patch)],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    assert (tmp_path / "module.txt").read_text() == _MODULE.replace("line 4\n", "")
    assert not (tmp_path / "old.txt").exists()
    assert (tmp_path / "new/file.txt").read_text() == "hello\n"
    assert (tmp_path / "tail.txt").read_text() == "x\nz\n"


def test_crlf_files_are_diffed_with_crlf_content_lines() -> None:
    change = FileChange("m.py", "a\nb\n", "a\nc\n", "\r\n")
    assert unified_diff([change]) == ("--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,2 @@\n a\r\n-b\r\n+c\r\n")
    no_newline = FileChange("m.py", "a", "b", "\r\n")
    assert unified_diff([no_newline]) == (
        "--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-a\n\\ No newline at end of file\n"
        "+b\n\\ No newline at end of file\n"
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_edit_diffs_apply_with_git(tmp_path: Path, newline: str) -> None:
    original = newline.join(["import os", "", "x = 1", ""])
    (tmp_path / "m.py").write_bytes(original.encode())
    plan = Plan(
        [
            ops.AddImport("m.py", "sys"),
            ops.InsertInto("m.py", anchors.Module(), "y = 2"),
            ops.CreateFile("new.txt", "hi\n"),
        ]
    )
    result = execute(plan, tmp_path, dry_run=True)
    (tmp_path / "change.patch").write_bytes(result.diff.encode())
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "apply", "change.patch"], cwd=tmp_path, check=True)
    expected = newline.join(["import os", "import sys", "", "x = 1", "y = 2", ""])
    assert (tmp_path / "m.py").read_bytes() == expected.encode()
    assert (tmp_path / "new.txt").read_bytes() == b"hi\n"
