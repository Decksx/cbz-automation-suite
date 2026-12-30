"""M6b default destinations use policy while argv keeps Tk's omissions.

Only temporary paths are statted. The real parser factory is extracted alone
from source and evaluated with temporary constants, avoiding watcher imports
and all production configuration paths, scans, workers and process creation.
"""
import argparse
import ast
from pathlib import Path

import pytest

from comic_automation.web.argv import emit_argv, resolve_params
from comic_automation.web.path_policy import PathRefused
from comic_automation.web.tool_schema import load_registry
from comic_automation.web.watcher_paths import check_watcher_paths

TOOL = load_registry()["watcher"]


# The media-naming registry is a ``fixed`` parameter: the console supplies it
# from configuration (ConsoleConfig.fixed_values), never the browser. These
# tests supply the same default a LaunchRegistry without configuration uses.
from comic_automation.web import argv as _argv
from comic_automation.web.launch_registry import DEFAULT_NUMBER_STYLE_REGISTRY

FIXED = {"naming.number_style_registry": DEFAULT_NUMBER_STYLE_REGISTRY}
# Always emitted last: the registry is the watcher schema's final parameter.
REGISTRY_ARGS = ["--number-style-registry", DEFAULT_NUMBER_STYLE_REGISTRY]


def build_argv(tool, supplied, fixed=FIXED):
    return _argv.build_argv(tool, supplied, fixed)


def resolve_params(tool, supplied, fixed=FIXED):
    return _argv.resolve_params(tool, supplied, fixed)
KEYS = ("resolver_comix_root", "resolver_manga_root",
        "resolver_quarantine_root", "ai_decensor_archive_dir")


@pytest.fixture
def inputs(tmp_path):
    roots = {role: tmp_path / role for role in ("library", "quarantine", "decensor_archive")}
    for root in roots.values():
        root.mkdir()
    defaults = {key: roots[TOOL.param(key).get("role")] / key for key in KEYS}
    for path in defaults.values():
        path.mkdir()
    # Compile only this factory, with every global constant redirected to tmp.
    # If its implementation gains a new dependency, fail rather than import the
    # real watcher or silently read its configuration.
    source = Path(__file__).parents[2] / "scripts" / "cbz_watcher.py"
    fn = next(n for n in ast.parse(source.read_bytes()).body
              if isinstance(n, ast.FunctionDef) and n.name == "build_argument_parser")
    namespace = dict(argparse=argparse, Path=Path,
                     SERIES_RESOLVER_ROOTS={"comix": defaults[KEYS[0]], "manga": defaults[KEYS[1]]},
                     SERIES_RESOLVER_QUARANTINE_ROOT=defaults[KEYS[2]],
                     SERIES_RESOLVER_THRESHOLD=.95,
                     AI_DECENSOR_ARCHIVE_DIR=defaults[KEYS[3]])
    for name in ("QUARANTINE_ROOT", "PROCESSING_ROOT", "REVIEW_ROOT", "CAMELIA_ROOT",
                 "CAMELIA_PYTHON", "AI_DECENSOR_BACKUP_DIR", "DEFAULT_REGISTRY"):
        namespace[name] = tmp_path / name
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(source), "exec"), namespace)
    parser = namespace["build_argument_parser"]()
    return parser, defaults, {role: (str(p),) for role, p in roots.items()}


def test_real_parser_defaults_are_checked_without_emitting_or_mutating(inputs):
    parser, defaults, roots = inputs
    values = resolve_params(TOOL, {"ai_decensor": True})
    before = dict(values)
    calls = []
    def lstat(path):
        import os
        # Reject unexpected path trees before I/O, allowing fixture ancestors.
        candidate = Path(path)
        assert any(candidate == p or candidate in p.parents for p in defaults.values())
        calls.append(candidate)
        return os.lstat(path)
    result = check_watcher_paths(TOOL, values, parser, roots, lstat=lstat)
    assert values == before and result == before and result is not values
    for key, path in defaults.items():
        assert path in calls, key
        assert result[key] is None
        assert TOOL.param(key).emit.flag not in emit_argv(TOOL, result)
        assert getattr(parser.parse_args(emit_argv(TOOL, result)[2:]), key) == path


@pytest.mark.parametrize("key", KEYS)
def test_each_omitted_active_default_must_be_inside_its_own_role(inputs, key, tmp_path):
    parser, _, roots = inputs
    outside = tmp_path / "outside"
    # No filesystem call should be needed for an outside-role refusal.
    parser.set_defaults(**{key: outside})
    with pytest.raises(PathRefused) as exc:
        check_watcher_paths(TOOL, resolve_params(TOOL, {"ai_decensor": True}), parser, roots)
    assert exc.value.code == "PATH_OUTSIDE_ROOTS:" + TOOL.param(key).get("role")
    assert exc.value.key == key


@pytest.mark.parametrize("key,other_role", [
    (key, role) for key in KEYS
    for role in ("library", "quarantine", "decensor_archive")
    if role != TOOL.param(key).get("role")
])
@pytest.mark.parametrize("mode", ["default", "explicit"])
def test_an_existing_destination_in_another_role_is_refused(inputs, key, other_role, mode):
    """An outside-every-root path cannot prove role separation. This path is
    valid for another configured role, so accepting the union of roots fails
    for every exposed path key, for omitted defaults and explicit values."""
    from comic_automation.web.path_policy import check_path
    parser, _, roots = inputs
    wrong = Path(roots[other_role][0]) / "cross_role"
    wrong.mkdir()
    assert check_path(str(wrong), other_role, roots[other_role],
                      must_exist=True, kind="dir") == str(wrong)
    params = {"ai_decensor": True}
    if mode == "default":
        parser.set_defaults(**{key: wrong})
    else:
        params[key] = str(wrong)
    with pytest.raises(PathRefused) as exc:
        check_watcher_paths(TOOL, resolve_params(TOOL, params), parser, roots)
    assert exc.value.code == "PATH_OUTSIDE_ROOTS:" + TOOL.param(key).get("role")
    assert exc.value.key == key


@pytest.mark.parametrize("bad", [None, "", "relative", True])
def test_an_unavailable_or_invalid_default_is_not_treated_as_omission(inputs, bad):
    parser, _, roots = inputs
    parser.set_defaults(resolver_comix_root=bad)
    with pytest.raises(PathRefused) as exc:
        check_watcher_paths(TOOL, resolve_params(TOOL, {}), parser, roots)
    assert exc.value.key == "resolver_comix_root"


def test_inactive_defaults_are_never_looked_up_or_statted(inputs):
    parser, _, roots = inputs
    def forbidden(*args, **kwargs):
        pytest.fail("inactive path was inspected")
    parser.get_default = forbidden
    assert check_watcher_paths(TOOL, resolve_params(TOOL, {"series_resolver": False}),
                               parser, roots, lstat=forbidden, listdir=forbidden)


def test_an_explicit_path_overrides_an_invalid_default_and_preserves_others(inputs):
    parser, defaults, roots = inputs
    parser.set_defaults(resolver_comix_root=None)
    path = defaults["resolver_comix_root"]
    values = resolve_params(TOOL, {"resolver_comix_root": str(path / ".." / path.name)})
    checked = check_watcher_paths(TOOL, values, parser, roots)
    assert checked["resolver_comix_root"] == str(path)
    argv = emit_argv(TOOL, checked)
    assert argv[argv.index("--resolver-comix-root") + 1] == str(path)
    assert "--resolver-manga-root" not in argv


@pytest.mark.parametrize("fault,expected", [("missing", "PATH_MISSING"), ("file", "PATH_KIND:dir"),
                                            ("denied", "PATH_INDETERMINATE")])
def test_default_destinations_retain_existence_kind_and_permission_checks(inputs, fault, expected):
    parser, defaults, roots = inputs
    path = defaults["resolver_comix_root"]
    if fault == "missing":
        path.rmdir()
    elif fault == "file":
        path.rmdir()
        path.write_text("fixture")
    def lstat(value):
        import os
        if fault == "denied" and Path(value) == path:
            raise PermissionError("fixture")
        return os.lstat(value)
    with pytest.raises(PathRefused) as exc:
        check_watcher_paths(TOOL, resolve_params(TOOL, {}), parser, roots, lstat=lstat)
    assert exc.value.code == expected and exc.value.key == "resolver_comix_root"


def test_maintenance_cannot_be_routed_through_the_watcher_default_policy(inputs):
    parser, _, roots = inputs
    with pytest.raises(ValueError, match="Watcher schema"):
        check_watcher_paths(load_registry()["maintenance"], {}, parser, roots)
