"""M4b §1 path allowlist: every refusal code, against real folders and a real junction."""
import os
import subprocess
import sys

import pytest

from comic_automation.web import path_policy as pp
from comic_automation.web.path_policy import PathRefused, check_path, check_paths
from comic_automation.web.tool_schema import load_registry

windows = pytest.mark.skipif(os.name != "nt", reason="Windows path and junction semantics")


def junction(link, target):
    """A directory junction, which a standard (non-admin) Windows account can create."""
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


@pytest.fixture
def lib(tmp_path):
    root = tmp_path / "Library"
    (root / "Series").mkdir(parents=True)
    (root / "Series" / "Book.cbz").write_bytes(b"x")
    other = tmp_path / "Other"
    other.mkdir()
    return root, other


def code(call):
    with pytest.raises(PathRefused) as exc:
        call()
    return exc.value.code


@windows
def test_a_folder_under_its_root_passes_and_is_normalised(lib):
    root, _ = lib
    value = str(root / "Series" / ".." / "Series")
    assert check_path(value, "library", (str(root),), must_exist=True, kind="dir") == str(root / "Series")


@windows
def test_case_only_differences_pass(lib):
    root, _ = lib
    assert check_path(str(root / "SERIES"), "library", (str(root),), must_exist=True)


@pytest.mark.parametrize("value", ["relative\\path", "\\rooted\\no\\drive", "X:drive-relative",
                                   "\\\\?\\C:\\device", "\\\\.\\pipe\\x", "\\\\server-only"])
def test_non_windows_absolute_spellings_are_refused(value):
    assert code(lambda: check_path(value, "library", ("C:\\",))) == "PATH_NOT_ABSOLUTE"


@pytest.mark.parametrize("value", ["", "C:\\a\x00b", "C:\\a\nb", "C:\\book.cbz:stream", 5, None])
def test_invalid_values_and_alternate_data_streams_are_refused(value):
    assert code(lambda: check_path(value, "library", ("C:\\",))) == "PATH_INVALID"


@pytest.mark.parametrize("tail", ["Series.", "Series ", "Series\\Book.cbz.",
                                  # Not on disk yet, so only the spelling rule can catch it:
                                  # Windows would create 'New' for a tool told 'New.'.
                                  "New.", "New "])
def test_trailing_dot_or_space_is_an_alias(lib, tail):
    root, _ = lib
    assert code(lambda: check_path(str(root) + "\\" + tail, "library", (str(root),))) == "PATH_ALIAS"


@windows
def test_outside_every_root_is_refused(lib):
    root, other = lib
    assert code(lambda: check_path(str(other), "library", (str(root),))) == "PATH_OUTSIDE_ROOTS:library"
    # A sibling whose name merely starts with the root's name is not under it.
    sibling = root.parent / (root.name + "-evil")
    sibling.mkdir()
    assert code(lambda: check_path(str(sibling), "library", (str(root),))) == "PATH_OUTSIDE_ROOTS:library"


def test_an_empty_role_refuses_every_value():
    assert code(lambda: check_path("C:\\anything", "readiness_hold", ())) == "PATH_ROLE_EMPTY:readiness_hold"


@windows
def test_a_junction_under_a_root_is_refused_even_to_another_allowed_root(lib):
    root, other = lib
    junction(root / "Jump", other)
    assert code(lambda: check_path(str(root / "Jump"), "library", (str(root), str(other)))) == "PATH_REPARSE_REFUSED"


@windows
def test_a_junction_back_to_the_same_spelling_is_still_refused(lib):
    root, _ = lib
    junction(root / "Loop", root / "Series")
    assert code(lambda: check_path(str(root / "Loop" / "Book.cbz"), "library", (str(root),))) == "PATH_REPARSE_REFUSED"


@windows
def test_a_configured_root_that_is_a_junction_refuses(lib, tmp_path):
    root, _ = lib
    alias_root = tmp_path / "AliasRoot"
    junction(alias_root, root)
    assert code(lambda: check_path(str(alias_root / "Series"), "library", (str(alias_root),))) == "PATH_REPARSE_REFUSED"


@windows
def test_a_short_name_alias_is_refused(lib):
    root, _ = lib
    # 8.3 generation may be disabled on the volume, so the listing is simulated:
    # the parent lists only the long name, and the caller spelled a short one.
    def listdir(path):
        return ["SeriesLongName"] if os.path.normcase(path) == os.path.normcase(str(root)) else os.listdir(path)

    def lstat(path):
        return os.lstat(str(root / "Series")) if path.upper().endswith("SERIES~1") else os.lstat(path)

    assert code(lambda: check_path(str(root / "SERIES~1"), "library", (str(root),),
                                   listdir=listdir, lstat=lstat)) == "PATH_ALIAS"


@windows
def test_an_unreadable_component_is_indeterminate(lib):
    root, _ = lib

    def lstat(path):
        if path.endswith("Series"):
            raise PermissionError("denied")
        return os.lstat(path)

    assert code(lambda: check_path(str(root / "Series"), "library", (str(root),), lstat=lstat)) == "PATH_INDETERMINATE"


@windows
def test_must_exist_and_kind(lib):
    root, _ = lib
    assert code(lambda: check_path(str(root / "Missing"), "library", (str(root),), must_exist=True)) == "PATH_MISSING"
    book = str(root / "Series" / "Book.cbz")
    assert code(lambda: check_path(book, "library", (str(root),), must_exist=True, kind="dir")) == "PATH_KIND:dir"
    assert check_path(book, "library", (str(root),), must_exist=True, kind="file") == book


@windows
def test_check_paths_normalises_only_path_parameters_of_the_maintenance_tool(lib):
    root, _ = lib
    tool = load_registry()["maintenance"]
    values = {"root": str(root / "Series" / ".." / "Series"), "dry_run": True, "workers": "8"}
    checked = check_paths(tool, values, {"library": (str(root),)})
    assert checked == {"root": str(root / "Series"), "dry_run": True, "workers": "8"}
    with pytest.raises(PathRefused):
        check_paths(tool, {"root": str(root.parent)}, {"library": (str(root),)})
