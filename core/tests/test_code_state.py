"""Tests for the code capture: the commit and the patch of uncommitted changes (decision 0004)."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from bulwark_core.code_state import DirtySubmoduleError, NotAGitCheckoutError, capture_code_state
from bulwark_core.runs import Distribution, read_run, start_run

GIT = shutil.which("git") or "git"


def git(repo: Path, *args: str, check: bool = True) -> bytes:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k == "GIT_EXEC_PATH"}
    done = subprocess.run(  # noqa: S603
        [GIT, "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        capture_output=True,
        check=check,
        env=env,
    )
    return done.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    (root / "a.txt").write_bytes(b"one\ntwo\n")
    (root / "b.txt").write_bytes(b"keep\n")
    (root / "bin.dat").write_bytes(bytes(range(256)))
    (root / ".gitignore").write_bytes(b"runs/\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    return root


def make_dirty(root: Path) -> None:
    (root / "a.txt").write_bytes(b"one\nTWO\n")  # staged below
    git(root, "add", "a.txt")
    (root / "b.txt").write_bytes(b"changed\n")  # unstaged
    (root / "new.txt").write_bytes(b"untracked\n")  # untracked
    (root / "bin.dat").write_bytes(bytes(reversed(range(256))))  # binary
    (root / "runs").mkdir()
    (root / "runs" / "ignored.txt").write_bytes(b"ignored\n")


def test_clean_tree_gives_commit_and_empty_diff(repo: Path) -> None:
    state = capture_code_state(repo)
    assert state.commit == git(repo, "rev-parse", "HEAD").decode().strip()
    assert len(state.commit) == 40
    assert state.diff == b""


def test_dirty_tree_with_untracked_file_is_one_patch_that_applies(
    repo: Path, tmp_path: Path
) -> None:
    make_dirty(repo)
    index_before = git(repo, "status", "--porcelain=v2")
    staged_before = git(repo, "diff", "--cached", "--name-only")
    state = capture_code_state(repo)
    patch = state.diff
    # The patch holds staged, unstaged, untracked and binary changes, and not the ignored folder.
    assert b"a/a.txt" in patch
    assert b"a/b.txt" in patch
    assert b"new.txt" in patch
    assert b"bin.dat" in patch
    assert b"ignored.txt" not in patch
    # The real index is untouched: the untracked file is still untracked, b.txt still unstaged.
    assert git(repo, "status", "--porcelain=v2") == index_before
    assert git(repo, "diff", "--cached", "--name-only") == staged_before
    assert b"new.txt" not in staged_before
    # A fresh checkout of the commit plus the patch gives the same files, binary included.
    clone = tmp_path / "clone"
    git(repo, "clone", "-q", str(repo), str(clone))
    git(clone, "checkout", "-q", state.commit)
    (tmp_path / "p.diff").write_bytes(patch)
    git(clone, "apply", "--binary", str(tmp_path / "p.diff"))
    for name in ("a.txt", "b.txt", "new.txt", "bin.dat"):
        assert (clone / name).read_bytes() == (repo / name).read_bytes()
    assert not (clone / "runs").exists()


def test_user_diff_settings_do_not_change_the_patch(repo: Path) -> None:
    make_dirty(repo)
    plain = capture_code_state(repo).diff
    git(repo, "config", "diff.external", "false")  # an external tool would blank `git diff`
    git(repo, "config", "diff.noprefix", "true")
    git(repo, "config", "diff.mnemonicPrefix", "true")
    assert capture_code_state(repo).diff == plain
    assert b"a/a.txt" in plain


def test_capture_from_a_subfolder_sees_the_whole_tree(repo: Path) -> None:
    sub = repo / "sub"
    sub.mkdir()
    (repo / "top.txt").write_bytes(b"top\n")
    state = capture_code_state(sub)
    assert b"top.txt" in state.diff
    assert state.commit == git(repo, "rev-parse", "HEAD").decode().strip()


def test_not_a_checkout_is_refused(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(NotAGitCheckoutError):
        capture_code_state(plain)
    with pytest.raises(NotAGitCheckoutError, match="not a folder"):
        capture_code_state(tmp_path / "missing")


def test_checkout_with_no_commit_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "empty"
    root.mkdir()
    git(root, "init", "-q")
    with pytest.raises(NotAGitCheckoutError):
        capture_code_state(root)


def test_captured_state_feeds_a_run_record(repo: Path, tmp_path: Path) -> None:
    make_dirty(repo)
    state = capture_code_state(repo)
    folder, _ = start_run(
        tmp_path / "out",
        run="20261128-213455-3fa9c1",
        game="g",
        pack=Distribution("p", "1"),
        core=Distribution("c", "1"),
        map="m",
        seed=1,
        settings={},
        commit=state.commit,
        diff=state.diff,
    )
    record = read_run(folder)
    assert record.code.commit == state.commit
    assert record.code.diff is not None
    assert record.code.diff.sha256 == hashlib.sha256(state.diff).hexdigest()
    assert (folder / "code.diff").read_bytes() == state.diff


def test_missing_git_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(NotAGitCheckoutError, match="git is not installed or not on PATH"):
        capture_code_state(tmp_path)


def make_submodule_repo(tmp_path: Path, name: str = "sub") -> Path:
    inner = tmp_path / "inner"
    inner.mkdir()
    git(inner, "init", "-q", "-b", "main")
    (inner / "f.txt").write_bytes(b"one\n")
    git(inner, "add", "-A")
    git(inner, "commit", "-q", "-m", "inner")
    top = tmp_path / "top"
    top.mkdir()
    git(top, "init", "-q", "-b", "main")
    git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), name)
    git(top, "commit", "-q", "-m", "top")
    return top


def test_clean_submodule_is_a_clean_tree(tmp_path: Path) -> None:
    top = make_submodule_repo(tmp_path)
    assert capture_code_state(top).diff == b""


def test_dirty_submodule_is_refused_by_name(tmp_path: Path) -> None:
    top = make_submodule_repo(tmp_path)
    (top / "sub" / "f.txt").write_bytes(b"two\n")
    with pytest.raises(
        DirtySubmoduleError,
        match=re.escape(
            "submodule sub has uncommitted changes or untracked files that code.diff cannot "
            "hold. Commit or clean them, then start the run again."
        ),
    ):
        capture_code_state(top)


def test_submodule_with_an_untracked_file_is_refused(tmp_path: Path) -> None:
    top = make_submodule_repo(tmp_path)
    (top / "sub" / "new.txt").write_bytes(b"new\n")
    with pytest.raises(DirtySubmoduleError, match="sub"):
        capture_code_state(top)


def test_submodule_at_a_new_commit_shows_in_the_patch(tmp_path: Path) -> None:
    top = make_submodule_repo(tmp_path)
    sub = top / "sub"
    (sub / "f.txt").write_bytes(b"two\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "move")
    state = capture_code_state(top)
    assert b"Subproject commit" in state.diff
    assert b"sub" in state.diff


def test_renamed_file_beside_a_clean_submodule_is_not_refused(tmp_path: Path) -> None:
    top = make_submodule_repo(tmp_path)
    (top / "a.txt").write_bytes(b"content that is long enough to be a rename\n" * 5)
    git(top, "add", "-A")
    git(top, "commit", "-q", "-m", "a")
    git(top, "mv", "a.txt", "b.txt")
    assert b"b.txt" in capture_code_state(top).diff


def test_dirty_submodule_that_was_moved_is_refused(tmp_path: Path) -> None:
    top = make_submodule_repo(tmp_path)
    git(top, "mv", "sub", "moved")
    (top / "moved" / "f.txt").write_bytes(b"two\n")
    with pytest.raises(DirtySubmoduleError, match="submodule moved has"):
        capture_code_state(top)


def test_dirty_submodule_path_with_a_space_is_named_whole(tmp_path: Path) -> None:
    top = make_submodule_repo(tmp_path, "my sub")
    (top / "my sub" / "f.txt").write_bytes(b"two\n")
    with pytest.raises(DirtySubmoduleError, match="submodule my sub has"):
        capture_code_state(top)
