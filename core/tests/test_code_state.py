"""Tests for the code capture: the commit and the patch of uncommitted changes (decision 0004)."""

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from bulwark_core.adapter import Capabilities, Seeded
from bulwark_core.code_state import (
    DirtySubmoduleError,
    NestedRepositoryError,
    NotAGitCheckoutError,
    _decode_path,
    _scan_status,
    capture_code_state,
)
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


@pytest.fixture(scope="session")
def _repo_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The plain repo, built once per session. Tests never get this folder, only a copy."""
    root = tmp_path_factory.mktemp("repo_template") / "repo"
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


@pytest.fixture
def repo(_repo_template: Path, tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    shutil.copytree(_repo_template, root)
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
    # A clone does not copy the repo's own settings, so it needs the same line-ending rule.
    git(repo, "clone", "-q", "-c", "core.autocrlf=false", str(repo), str(clone))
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
        capabilities=Capabilities(can_pause=True, fixed_step=True, seeded=Seeded.YES),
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


_SUBMODULE_TEMPLATES: dict[str, Path] = {}
_SUBMODULE_BASE: list[Path] = []


@pytest.fixture(autouse=True, scope="session")
def _submodule_template_folder(tmp_path_factory: pytest.TempPathFactory) -> None:
    """Gives `make_submodule_repo` a session folder to build its templates in."""
    _SUBMODULE_BASE[:] = [tmp_path_factory.mktemp("submodule_templates")]


def _build_submodule_template(base: Path, name: str) -> Path:
    inner = base / "inner"
    inner.mkdir()
    git(inner, "init", "-q", "-b", "main")
    (inner / "f.txt").write_bytes(b"one\n")
    git(inner, "add", "-A")
    git(inner, "commit", "-q", "-m", "inner")
    top = base / "top"
    top.mkdir()
    git(top, "init", "-q", "-b", "main")
    git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), name)
    git(top, "commit", "-q", "-m", "top")
    return top


def make_submodule_repo(tmp_path: Path, name: str = "sub") -> Path:
    """A repo with one submodule. Built once per name, and every call gets its own copy."""
    if name not in _SUBMODULE_TEMPLATES:
        base = _SUBMODULE_BASE[0] / f"t{len(list(_SUBMODULE_BASE[0].iterdir()))}"
        base.mkdir()
        _SUBMODULE_TEMPLATES[name] = _build_submodule_template(base, name)
    top = tmp_path / "top"
    shutil.copytree(_SUBMODULE_TEMPLATES[name], top)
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


def test_file_with_a_name_that_is_not_utf8_is_captured(repo: Path) -> None:
    try:
        (repo / os.fsdecode(b"caf\xe9.txt")).write_bytes(b"latin one\n")
    except (OSError, UnicodeError):
        pytest.skip("this file system refuses a name that is not UTF-8")
    if not any(b"\xe9" in entry for entry in os.listdir(os.fsencode(repo))):
        pytest.skip("this file system rewrote the name")
    state = capture_code_state(repo)
    assert b"caf\\351.txt" in state.diff  # git quotes the byte as an octal escape
    assert b"latin one" in state.diff


def test_status_with_a_non_utf8_name_is_read_without_an_error(tmp_path: Path) -> None:
    out = b"? caf\xe9.txt\x001 .M S.M. 160000 160000 160000 aa bb sub\x00"
    assert _scan_status(out, tmp_path) == (["sub"], [])


def test_non_utf8_submodule_path_is_named_by_its_bytes(tmp_path: Path) -> None:
    out = b"1 .M S.M. 160000 160000 160000 aa bb caf\xe9\x00"
    assert _scan_status(out, tmp_path) == ([_decode_path(b"caf\xe9")], [])


def test_rename_original_path_is_not_an_entry(repo: Path) -> None:
    old = "1 x Sabc y"  # reads as a dirty submodule entry if taken as an entry of its own
    (repo / old).write_bytes(b"content that is long enough to be a rename\n" * 5)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "old name")
    git(repo, "mv", old, "renamed.txt")
    assert b"renamed.txt" in capture_code_state(repo).diff


def test_rename_original_path_is_skipped_in_status_bytes(tmp_path: Path) -> None:
    rename = b"2 R. N... 100644 100644 100644 aa bb R100 new.txt\x001 x Sabc y\x00"
    assert _scan_status(rename, tmp_path) == ([], [])
    plus = rename + b"1 .M S.M. 160000 160000 160000 aa bb sub\x00"
    assert _scan_status(plus, tmp_path) == (["sub"], [])


def make_nested_repo(top: Path, name: str = "inner") -> Path:
    inner = top / name
    inner.mkdir()
    git(inner, "init", "-q", "-b", "main")
    (inner / "f.txt").write_bytes(b"one\n")
    git(inner, "add", "-A")
    git(inner, "commit", "-q", "-m", "inner")
    return inner


def test_unregistered_nested_repo_is_refused_by_name(repo: Path) -> None:
    inner = make_nested_repo(repo)
    (inner / "f.txt").write_bytes(b"two\n")
    with pytest.raises(NestedRepositoryError, match="inner is a git repository"):
        capture_code_state(repo)


def test_clean_unregistered_nested_repo_is_refused_too(repo: Path) -> None:
    make_nested_repo(repo)
    with pytest.raises(NestedRepositoryError):
        capture_code_state(repo)


def test_nested_repo_deep_in_an_untracked_folder_is_refused(repo: Path) -> None:
    (repo / "outer").mkdir()
    make_nested_repo(repo / "outer")
    with pytest.raises(NestedRepositoryError, match="outer/inner"):
        capture_code_state(repo)


def test_ignored_nested_repo_is_not_refused(repo: Path) -> None:
    make_nested_repo(repo, "runs")  # runs/ is in .gitignore
    assert capture_code_state(repo).diff == b""


def test_untracked_folder_without_a_git_entry_is_not_a_nested_repo(repo: Path) -> None:
    (repo / "plain").mkdir()
    (repo / "plain" / "x.txt").write_bytes(b"x\n")
    assert b"plain/x.txt" in capture_code_state(repo).diff


def test_nested_repo_whose_git_is_a_file_is_refused(repo: Path, tmp_path: Path) -> None:
    inner = repo / "inner"
    inner.mkdir()
    git(inner, "init", "-q", "-b", "main", "--separate-git-dir", str(tmp_path / "gitdir"))
    assert (inner / ".git").is_file()
    (inner / "f.txt").write_bytes(b"one\n")
    with pytest.raises(NestedRepositoryError, match="inner is a git repository"):
        capture_code_state(repo)


@pytest.mark.skipif(os.name == "nt", reason="Windows file names are always valid text")
def test_stray_byte_in_a_name_is_kept_exactly_on_posix() -> None:
    assert os.fsencode(_decode_path(b"caf\xe9")) == b"caf\xe9"


def test_stray_byte_in_a_name_never_raises() -> None:
    assert "caf" in _decode_path(b"caf\xe9")


def test_untracked_entry_without_a_trailing_slash_is_not_a_nested_repo(tmp_path: Path) -> None:
    (tmp_path / "link" / ".git").mkdir(parents=True)  # what a symlink to a repository shows
    assert _scan_status(b"? link\x00", tmp_path) == ([], [])
    assert _scan_status(b"? link/\x00", tmp_path) == ([], ["link"])


def test_untracked_symlink_to_a_repo_outside_the_tree_is_captured(
    repo: Path, tmp_path: Path
) -> None:
    other = make_nested_repo(tmp_path, "other")
    try:
        os.symlink(other, repo / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this system does not allow a symlink")
    assert b"link" in capture_code_state(repo).diff


def _wrong_git_environment(tmp_path: Path) -> dict[str, str]:
    """Every variable the capture clears, set to a value that would change what it records."""
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    (other / "x.txt").write_bytes(b"other\n")
    git(other, "add", "-A")
    git(other, "commit", "-q", "-m", "other")
    empty = tmp_path / "empty"
    empty.mkdir()
    return {
        "GIT_INDEX_FILE": str(tmp_path / "wrong-index"),
        "GIT_DIR": str(other / ".git"),
        "GIT_COMMON_DIR": str(other / ".git"),
        "GIT_WORK_TREE": str(other),
        "GIT_IMPLICIT_WORK_TREE": "0",
        "GIT_PREFIX": "wrong/",
        "GIT_OBJECT_DIRECTORY": str(empty),
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(empty),
        "GIT_GRAFT_FILE": str(tmp_path / "wrong-grafts"),
        "GIT_SHALLOW_FILE": str(tmp_path / "wrong-shallow"),
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_REPLACE_REF_BASE": "refs/wrong/",
        "GIT_DIFF_OPTS": "--unified=0",
        "GIT_CONFIG": str(tmp_path / "wrong-config"),
    }


def test_the_callers_git_variables_never_change_what_is_captured(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_dirty(repo)
    crlf = b"a" + bytes([13, 10]) + b"b" + bytes([13, 10])
    (repo / "crlf.txt").write_bytes(crlf)
    # A replace ref changes what `HEAD` reads as, unless `GIT_NO_REPLACE_OBJECTS` hides it.
    first = git(repo, "rev-parse", "HEAD").decode().strip()
    git(repo, "commit", "-q", "--allow-empty", "-m", "second")
    git(repo, "replace", "HEAD", first)
    expected = capture_code_state(repo)
    assert b"+a" + crlf[1:3] in expected.diff  # the line end survived as CR LF
    for name, value in _wrong_git_environment(tmp_path).items():
        monkeypatch.setenv(name, value)
    assert capture_code_state(repo) == expected


def test_a_foreign_index_does_not_hide_a_registered_submodule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    top = make_submodule_repo(tmp_path)
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "wrong-index"))
    assert capture_code_state(top).diff == b""


def test_config_the_caller_passes_in_the_environment_still_applies(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Git's own submodule code keeps these too, and `safe.directory` can only be set this way.
    crlf = b"a" + bytes([13, 10]) + b"b" + bytes([13, 10])
    (repo / "crlf.txt").write_bytes(crlf)
    assert b"+a" + crlf[1:3] in capture_code_state(repo).diff
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.autocrlf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")
    assert b"+a" + crlf[1:3] not in capture_code_state(repo).diff
    monkeypatch.delenv("GIT_CONFIG_COUNT")
    assert b"+a" + crlf[1:3] in capture_code_state(repo).diff
    # `git -c name=value` reaches a hook as `GIT_CONFIG_PARAMETERS`.
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.autocrlf'='true'")
    assert b"+a" + crlf[1:3] not in capture_code_state(repo).diff
