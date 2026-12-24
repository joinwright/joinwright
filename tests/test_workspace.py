import os
import stat
import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from joinwright import FileChange
from joinwright import _workspace as workspace_module
from joinwright._workspace import Workspace, normalize_newlines
from joinwright.errors import InvalidPathError, WorkspaceError, WriteError

needs_posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")


def _project_files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


# --- construction and reading ------------------------------------------------------------


def test_root_must_be_an_existing_directory(tmp_path: Path) -> None:
    with pytest.raises(WorkspaceError, match=r"project directory .* does not exist"):
        Workspace(tmp_path / "missing")
    (tmp_path / "file").write_text("")
    with pytest.raises(WorkspaceError, match=r"does not exist"):
        Workspace(tmp_path / "file")


def test_root_is_resolved(tmp_path: Path) -> None:
    assert Workspace(tmp_path / "." / "").root == tmp_path.resolve()


def test_missing_file_reads_as_none(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    assert workspace.read("a.txt") is None
    assert not workspace.exists("a.txt")


def test_reads_lazily_and_caches(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one\n")
    workspace = Workspace(tmp_path)
    (tmp_path / "a.txt").write_text("two\n")  # not read yet, so the new content is seen
    assert workspace.read("a.txt") == "two\n"
    (tmp_path / "a.txt").write_text("three\n")
    assert workspace.read("./a.txt") == "two\n"


def test_paths_are_validated(tmp_path: Path) -> None:
    with pytest.raises(InvalidPathError, match=r"escapes"):
        Workspace(tmp_path).read("../outside.txt")


def test_directory_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    with pytest.raises(WorkspaceError, match=r"'pkg' is a directory"):
        Workspace(tmp_path).read("pkg")


def test_non_utf8_file_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "latin1.txt").write_bytes("caf\xe9\n".encode("latin-1"))
    with pytest.raises(WorkspaceError, match=r"'latin1.txt' is not valid UTF-8 .* at byte 3"):
        Workspace(tmp_path).read("latin1.txt")


@needs_posix
def test_unreadable_file_is_an_error(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("x")
    secret.chmod(0)
    try:
        if os.access(secret, os.R_OK):  # pragma: no cover - only when running as root
            pytest.skip("running as root; permissions are not enforced")
        with pytest.raises(WorkspaceError, match=r"could not read 'secret.txt'"):
            Workspace(tmp_path).read("secret.txt")
    finally:
        secret.chmod(0o644)


# --- symlinks --------------------------------------------------------------------------


@needs_posix
def test_symlink_out_of_the_project_is_rejected(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "outside.txt").write_text("secret\n")
    (project / "link.txt").symlink_to(tmp_path / "outside.txt")
    (project / "dirlink").symlink_to(tmp_path)
    workspace = Workspace(project)
    with pytest.raises(InvalidPathError, match=r"outside the project"):
        workspace.read("link.txt")
    with pytest.raises(InvalidPathError, match=r"outside the project"):
        workspace.write("dirlink/new.txt", "x")


@needs_posix
def test_symlink_inside_the_project_is_followed_and_kept(tmp_path: Path) -> None:
    (tmp_path / "real.txt").write_text("old\n")
    (tmp_path / "link.txt").symlink_to("real.txt")
    workspace = Workspace(tmp_path)
    assert workspace.read("link.txt") == "old\n"
    workspace.write("link.txt", "new\n")
    workspace.commit()
    assert (tmp_path / "link.txt").is_symlink()
    assert (tmp_path / "real.txt").read_text() == "new\n"


# --- writing in memory ----------------------------------------------------------------


def test_write_is_in_memory_until_commit(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.write("a/b.txt", "hello\n")
    assert workspace.read("a/b.txt") == "hello\n"
    assert workspace.exists("a/b.txt")
    assert _project_files(tmp_path) == {}
    assert workspace.changes() == [FileChange("a/b.txt", None, "hello\n")]


def test_changes_are_sorted_and_skip_unchanged_files(tmp_path: Path) -> None:
    (tmp_path / "same.txt").write_text("same\n")
    (tmp_path / "edit.txt").write_text("old\n")
    workspace = Workspace(tmp_path)
    workspace.write("z.txt", "z\n")
    workspace.write("same.txt", "same\n")
    workspace.write("edit.txt", "new\n")
    workspace.read("unread-but-loaded.txt")
    assert [change.path for change in workspace.changes()] == ["edit.txt", "z.txt"]


def test_writing_back_the_original_content_is_no_change(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("a\n")
    workspace = Workspace(tmp_path)
    workspace.write("a.txt", "b\n")
    workspace.write("a.txt", "a\n")
    assert workspace.changes() == []


def test_parent_that_is_a_file_on_disk_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "a").write_text("")
    with pytest.raises(WorkspaceError, match=r"can't create 'a/b/c.txt': its parent 'a' is a file"):
        Workspace(tmp_path).write("a/b/c.txt", "")


def test_parent_that_is_a_file_in_the_plan_is_an_error(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.write("a", "")
    with pytest.raises(WorkspaceError, match=r"its parent 'a' is a file"):
        workspace.write("a/b.txt", "")


def test_parent_directory_on_disk_is_fine(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    workspace = Workspace(tmp_path)
    workspace.read("a/x.txt")  # loads a missing sibling entry
    workspace.write("a/b.txt", "")
    assert workspace.exists("a/b.txt")


def test_file_where_the_plan_already_created_a_directory_is_an_error(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.read("a/missing.txt")
    workspace.write("a/b.txt", "")
    with pytest.raises(WorkspaceError, match=r"the plan already creates 'a/b.txt' inside it"):
        workspace.write("a", "")


def test_file_change_kind() -> None:
    assert FileChange("a", None, "x").kind == "create"
    assert FileChange("a", "x", "y").kind == "modify"
    assert FileChange("a", "x", None).kind == "delete"


# --- newlines and encoding ---------------------------------------------------------------


def test_crlf_file_is_read_as_lf_and_written_back_as_crlf(tmp_path: Path) -> None:
    (tmp_path / "win.txt").write_bytes(b"one\r\ntwo\r\n")
    workspace = Workspace(tmp_path)
    assert workspace.read("win.txt") == "one\ntwo\n"
    workspace.write("win.txt", "one\ntwo\nthree\n")
    workspace.commit()
    assert (tmp_path / "win.txt").read_bytes() == b"one\r\ntwo\r\nthree\r\n"


def test_crlf_in_written_text_is_normalized(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.write("new.txt", "a\r\nb\n")
    assert workspace.read("new.txt") == "a\nb\n"
    workspace.commit()
    assert (tmp_path / "new.txt").read_bytes() == b"a\nb\n"


def test_mixed_newlines_use_the_first_style_when_changed(tmp_path: Path) -> None:
    (tmp_path / "mixed.txt").write_bytes(b"a\nb\r\nc\n")
    workspace = Workspace(tmp_path)
    workspace.write("mixed.txt", "a\nb\nc\nd\n")
    workspace.commit()
    assert (tmp_path / "mixed.txt").read_bytes() == b"a\nb\nc\nd\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [("a\r\nb", "a\nb"), ("a\r\r\nb", "a\nb"), ("a\rb\r", "a\rb\r"), ("\n\r\n", "\n\n")],
)
def test_normalize_newlines(text: str, expected: str) -> None:
    assert normalize_newlines(text) == expected
    assert normalize_newlines(expected) == expected


def test_lone_carriage_returns_are_kept(tmp_path: Path) -> None:
    (tmp_path / "cr.txt").write_bytes(b"a\rb\n")
    workspace = Workspace(tmp_path)
    assert workspace.read("cr.txt") == "a\rb\n"


def test_utf8_bom_and_non_ascii_text_are_preserved(tmp_path: Path) -> None:
    (tmp_path / "bom.txt").write_bytes("﻿café\n".encode())
    workspace = Workspace(tmp_path)
    workspace.write("bom.txt", workspace.read("bom.txt") + "naïve\n")  # type: ignore[operator]
    workspace.commit()
    assert (tmp_path / "bom.txt").read_bytes() == "﻿café\nnaïve\n".encode()


_text = st.lists(st.text(alphabet="ab \té\r", max_size=5), max_size=6).map("\n".join)


@given(text=_text, crlf=st.booleans())
def test_newline_style_round_trips(
    tmp_path_factory: pytest.TempPathFactory, text: str, crlf: bool
) -> None:
    root = tmp_path_factory.mktemp("roundtrip")
    newline = "\r\n" if crlf else "\n"
    original = f"first{newline}"
    (root / "f.txt").write_bytes(original.encode())
    workspace = Workspace(root)
    content = "first\n" + normalize_newlines(text)
    workspace.write("f.txt", content)
    workspace.commit()
    assert (root / "f.txt").read_bytes() == content.replace("\n", newline).encode()


# --- committing ---------------------------------------------------------------------------


def test_commit_writes_changes_and_creates_directories(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_text("keep\n")
    workspace = Workspace(tmp_path)
    workspace.write("a/b/c.txt", "c\n")
    workspace.write("keep.txt", "kept\n")
    workspace.commit()
    assert _project_files(tmp_path) == {"a/b/c.txt": b"c\n", "keep.txt": b"kept\n"}
    assert workspace.changes() == []


def test_commit_leaves_no_temporary_files(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.write("a.txt", "a\n")
    workspace.commit()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.txt"]


def test_commit_with_no_changes_does_nothing(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.commit()
    assert list(tmp_path.iterdir()) == []


@needs_posix
def test_commit_keeps_permissions_of_existing_files(tmp_path: Path) -> None:
    script = tmp_path / "run.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o750)
    workspace = Workspace(tmp_path)
    workspace.write("run.sh", "#!/bin/sh\necho hi\n")
    workspace.commit()
    assert stat.S_IMODE(script.stat().st_mode) == 0o750


@needs_posix
def test_new_files_get_default_permissions(tmp_path: Path) -> None:
    umask = os.umask(0o022)
    try:
        workspace = Workspace(tmp_path)
        workspace.write("new.txt", "x\n")
        workspace.commit()
    finally:
        os.umask(umask)
    assert stat.S_IMODE((tmp_path / "new.txt").stat().st_mode) == 0o644


def test_failure_while_staging_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "existing.txt").write_text("old\n")
    workspace = Workspace(tmp_path)
    workspace.write("existing.txt", "new\n")
    workspace.write("new/dir/file.txt", "x\n")
    workspace.write("z.txt", "z\n")
    real_write_temp = workspace_module._write_temp

    def fail_on_z(target: Path, data: bytes) -> Path:
        if target.name == "z.txt":
            raise OSError("disk full")
        return real_write_temp(target, data)

    monkeypatch.setattr(workspace_module, "_write_temp", fail_on_z)
    with pytest.raises(WriteError, match=r"could not write 'z.txt': disk full. No project files"):
        workspace.commit()
    assert _project_files(tmp_path) == {"existing.txt": b"old\n"}
    assert not (tmp_path / "new").exists()


def test_failure_while_writing_a_temp_file_removes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_fdopen(fd: int, mode: str) -> None:
        os.close(fd)
        raise OSError("no space")

    workspace = Workspace(tmp_path)
    workspace.write("a.txt", "a\n")
    monkeypatch.setattr(os, "fdopen", broken_fdopen)
    with pytest.raises(WriteError, match=r"no space"):
        workspace.commit()
    assert list(tmp_path.iterdir()) == []


def test_failure_while_replacing_reports_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = Workspace(tmp_path)
    workspace.write("a.txt", "a\n")
    workspace.write("b.txt", "b\n")
    real_replace = os.replace

    def fail_on_b(src: Path, dst: Path) -> None:
        if Path(dst).name == "b.txt":
            raise OSError("busy")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_on_b)
    with pytest.raises(WriteError, match=r"busy. 1 of 2 changed files were written"):
        workspace.commit()
    assert _project_files(tmp_path) == {"a.txt": b"a\n"}


# --- files that change during a run (ADR-0036) ------------------------------------------


@pytest.mark.parametrize(
    "path, now",
    [
        ("a.txt", b"mine\n"),
        ("a.txt", b"a\r\n"),  # only the line ending
        ("a.txt", None),
        ("new/dir/b.txt", b"mine\n"),
        ("gone.txt", b"mine\n"),
        ("gone.txt", None),
    ],
)
def test_a_file_that_changed_since_it_was_read_stops_the_commit(
    tmp_path: Path, path: str, now: bytes | None
) -> None:
    (tmp_path / "a.txt").write_bytes(b"a\n")
    (tmp_path / "gone.txt").write_bytes(b"gone\n")
    workspace = Workspace(tmp_path)
    workspace.write("a.txt", "new\n")
    workspace.write("new/dir/b.txt", "b\n")
    workspace.delete("gone.txt")
    if now is None:
        (tmp_path / path).unlink()
    else:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(now)
    before = _project_files(tmp_path)
    with pytest.raises(WriteError) as error:
        workspace.commit()
    assert str(error.value) == f"{path} changed while joinwright was running."
    assert error.value.hint == "Nothing was written. Run it again."
    assert _project_files(tmp_path) == before
    assert (tmp_path / "new").exists() == path.startswith("new")


def test_a_file_that_became_a_directory(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.write("a.txt", "a\n")
    workspace.write("b.txt", "b\n")
    (tmp_path / "a.txt").mkdir()
    (tmp_path / "b.txt").mkdir()
    with pytest.raises(WriteError, match=r"^a.txt and b.txt changed while"):
        workspace.commit()


def test_a_file_that_is_only_read_or_was_written_before_is_no_change(tmp_path: Path) -> None:
    (tmp_path / "read.txt").write_text("a\n")
    (tmp_path / "a.txt").write_bytes(b"a\r\n")
    workspace = Workspace(tmp_path)
    workspace.read("read.txt")
    (tmp_path / "read.txt").write_text("mine\n")
    for text in ("b\n", "c\n"):
        workspace.write("a.txt", text)
        workspace.commit()
    workspace.delete("a.txt")
    workspace.commit()
    assert _project_files(tmp_path) == {"read.txt": b"mine\n"}


# --- the same file through several paths ------------------------------------------------


def test_real_path_normalizes_and_resolves_links(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    assert workspace.real_path("./a//b.txt") == "a/b.txt"
    if sys.platform != "win32":
        (tmp_path / "real.txt").write_text("")
        (tmp_path / "link.txt").symlink_to("real.txt")
        assert workspace.real_path("link.txt") == "real.txt"


@needs_posix
def test_link_and_target_share_one_entry(tmp_path: Path) -> None:
    (tmp_path / "real.txt").write_text("old\n")
    (tmp_path / "link.txt").symlink_to("real.txt")
    workspace = Workspace(tmp_path)
    workspace.write("link.txt", "new\n")
    assert workspace.read("real.txt") == "new\n"
    workspace.write("real.txt", "newer\n")
    assert workspace.read("link.txt") == "newer\n"
    assert workspace.changes() == [FileChange("real.txt", "old\n", "newer\n")]


@needs_posix
def test_new_file_through_a_directory_link_is_tracked_by_real_path(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").symlink_to("real")
    workspace = Workspace(tmp_path)
    workspace.write("alias/x.txt", "x\n")
    assert workspace.read("real/x.txt") == "x\n"
    assert workspace.changes() == [FileChange("real/x.txt", None, "x\n")]
    workspace.commit()
    assert (tmp_path / "real" / "x.txt").read_text() == "x\n"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows reports long names differently")
@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("a" * 300, r"^path 'a+' is too long for this file system$"),
        ("new/" + "a" * 300, r"^path 'new/a+' has a name, 'a+', that is too long for this"),
        ("a" * 300 + "/b.py", r"^path 'a+/b.py' has a name, 'a+', that is too long for this"),
    ],
)
def test_names_too_long_for_the_file_system(tmp_path: Path, path: str, message: str) -> None:
    workspace = Workspace(tmp_path)
    for call in (workspace.read, workspace.has_file, lambda path: workspace.write(path, "")):
        with pytest.raises(InvalidPathError, match=message) as exc_info:
            call(path)
        assert exc_info.value.hint == "Use a shorter name."


def test_a_name_as_long_as_is_allowed_can_be_written(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    workspace.write("a" * 255, "x")
    workspace.commit()
    assert [path.name for path in tmp_path.iterdir()] == ["a" * 255]
