"""The watcher schema (M6b contract, comic #237) against the real parser and the Tk GUI.

M6b exposes exactly Tk's watcher options: the series resolver set and the AI
decensor set. For every generated case the argv must be accepted by
``scripts.cbz_watcher.build_argument_parser`` with the expected namespace, and
must equal, token for token and in order, what Tk's ``_build_command`` emits
for the same choices. The parser is called directly; no watcher runs.

The contract's deliberate divergences from Tk are pinned too: Tk silently
de-duplicates repeated stages, the console refuses them; values for a switched
off option are refused rather than dropped. This PR adds the schema only, so
the watcher must stay out of the launchable set until the M6b backend lands.
"""
from __future__ import annotations

import math
import sys

import pytest

from apps import cbz_gui
from comic_automation.web.argv import ArgvError, build_argv, resolve_params
from comic_automation.web.jobs.store import JobRefused
from comic_automation.web.launch_registry import SUPPORTED_TOOLS, LaunchRegistry
from comic_automation.web.tool_schema import load_registry
from scripts.cbz_watcher import build_argument_parser

TOOL = load_registry()["watcher"]
STAGES = TOOL.param("ai_decensor_models").get("choices")
COMIX, MANGA, QUAR, ARCHIVE = r"D:\Lib\Comix", r"D:\Lib\Manga", r"D:\Lib\_q", r"E:\originals"

# The eleven flags Tk's watcher branch can emit (apps/cbz_gui.py, _build_command).
TK_FLAGS = {
    "--series-resolver", "--resolver-comix-root", "--resolver-manga-root",
    "--resolver-quarantine-root", "--resolver-threshold", "--resolver-refresh",
    "--resolver-normalize-apostrophes", "--ai-decensor", "--ai-decensor-model",
    "--ai-decensor-archive-dir", "--ai-decensor-reprocess",
}


def _cases():
    yield "defaults", {}
    yield "resolver off", {"series_resolver": False}
    for threshold in (0.95, 0.97, 0.99, 0, 1):
        yield f"threshold={threshold}", {"resolver_threshold": threshold}
    for key in ("resolver_refresh", "resolver_normalize_apostrophes"):
        yield f"{key}", {key: True}
    yield "resolver paths", {"resolver_comix_root": COMIX, "resolver_manga_root": MANGA,
                             "resolver_quarantine_root": QUAR}
    yield "decensor default stage", {"ai_decensor": True}
    for stage in STAGES:
        yield f"stage={stage}", {"ai_decensor": True, "ai_decensor_models": [stage]}
    yield "four stages reversed", {"ai_decensor": True, "ai_decensor_models": list(reversed(STAGES))}
    yield "decensor extras", {"ai_decensor": True, "ai_decensor_archive_dir": ARCHIVE,
                              "ai_decensor_reprocess": True}
    yield "decensor without resolver", {"series_resolver": False, "ai_decensor": True,
                                        "ai_decensor_models": ["mosaic", "white_bars"]}


CASES = list(_cases())


@pytest.mark.parametrize("name,params", CASES, ids=[c[0] for c in CASES])
def test_the_watchers_own_parser_reads_back_the_values(name, params):
    argv = build_argv(TOOL, params)
    assert argv[:2] == ["-m", "scripts.cbz_watcher"]
    ns = build_argument_parser().parse_args(argv[2:])
    values = resolve_params(TOOL, params)
    resolver, decensor = values["series_resolver"], values["ai_decensor"]
    assert ns.series_resolver is resolver
    assert ns.ai_decensor is decensor
    if resolver:
        assert ns.resolver_threshold == values["resolver_threshold"]
        assert ns.resolver_refresh is values["resolver_refresh"]
        assert ns.resolver_normalize_apostrophes is values["resolver_normalize_apostrophes"]
        for key in ("resolver_comix_root", "resolver_manga_root", "resolver_quarantine_root"):
            if values[key] is not None:
                assert str(getattr(ns, key)) == values[key]
    # Stage order is meaningful (Camelia runs them in sequence) and must survive.
    assert ns.ai_decensor_models == (values["ai_decensor_models"] if decensor else None)
    if decensor and values["ai_decensor_archive_dir"] is not None:
        assert str(ns.ai_decensor_archive_dir) == values["ai_decensor_archive_dir"]


class _Var:
    def __init__(self, value):
        self._value = value

    def get(self):
        return self._value


def _tk_command(values: dict) -> list[str]:
    """Drive Tk's real builder with the same choices. A blank Tk folder field
    emits nothing, which is how an omitted (None) console path is expressed."""
    stages = list(values["ai_decensor_models"]) + ["None"] * (4 - len(values["ai_decensor_models"]))
    launcher = cbz_gui.CBZLauncherApp.__new__(cbz_gui.CBZLauncherApp)
    launcher._option_vars = {
        "series_resolver": _Var(values["series_resolver"]),
        "resolver_comix_root": _Var(values["resolver_comix_root"] or ""),
        "resolver_manga_root": _Var(values["resolver_manga_root"] or ""),
        "resolver_quarantine_root": _Var(values["resolver_quarantine_root"] or ""),
        "resolver_threshold": _Var(repr(values["resolver_threshold"]) if isinstance(values["resolver_threshold"], float)
                                   else str(values["resolver_threshold"])),
        "resolver_refresh": _Var(values["resolver_refresh"]),
        "resolver_normalize_apostrophes": _Var(values["resolver_normalize_apostrophes"]),
        "ai_decensor": _Var(values["ai_decensor"]),
        **{f"ai_decensor_stage_{i + 1}": _Var(stage) for i, stage in enumerate(stages)},
        "ai_decensor_archive_dir": _Var(values["ai_decensor_archive_dir"] or ""),
        "ai_decensor_reprocess": _Var(values["ai_decensor_reprocess"]),
    }
    tk_tool = next(t for t in cbz_gui.TOOLS if t["id"] == "watcher")
    return launcher._build_command(tk_tool)


@pytest.mark.parametrize("name,params", CASES, ids=[c[0] for c in CASES])
def test_the_argv_equals_the_tk_gui_token_for_token(name, params):
    tk = _tk_command(resolve_params(TOOL, params))
    assert tk[0] == sys.executable
    assert build_argv(TOOL, params) == tk[1:]


def test_the_schema_defaults_are_tks_defaults():
    """The parity cases compare builders on the same values, so they can't
    notice a default drifting. Tk's own option defaults are the witness here
    (folder defaults excepted: the console omits blank paths and lets the
    watcher keep its parser default, per the contract)."""
    tk = {o["key"]: o.get("default") for o in next(t for t in cbz_gui.TOOLS if t["id"] == "watcher")["options"]}
    schema = {p.key: p.raw.get("default") for p in TOOL.params}
    for key in ("series_resolver", "resolver_refresh", "resolver_normalize_apostrophes",
                "ai_decensor", "ai_decensor_reprocess"):
        assert schema[key] is tk[key], key
    assert schema["resolver_threshold"] == float(tk["resolver_threshold"])
    assert schema["ai_decensor_models"] == [tk["ai_decensor_stage_1"]]
    assert all(tk[f"ai_decensor_stage_{i}"] == "None" for i in (2, 3, 4))
    for key in ("resolver_comix_root", "resolver_manga_root", "resolver_quarantine_root",
                "ai_decensor_archive_dir"):
        assert schema[key] is None and TOOL.param(key).get("optional") is True


def test_tk_falls_back_to_black_bars_and_so_does_the_console():
    values = resolve_params(TOOL, {"ai_decensor": True})
    values["ai_decensor_models"] = []          # every Tk stage left at "None"
    assert _tk_command(values)[-2:] == ["--ai-decensor-model", "black_bars"]
    assert build_argv(TOOL, {"ai_decensor": True})[-2:] == ["--ai-decensor-model", "black_bars"]


def test_the_schema_exposes_exactly_the_tk_flags_and_omits_cli_only_options():
    flags = {p.emit.flag for p in TOOL.params}
    assert flags == TK_FLAGS
    parser_flags = {opt for action in build_argument_parser()._actions for opt in action.option_strings}
    # Options the parser has but Tk never passes keep the watcher's own defaults.
    omitted = parser_flags - TK_FLAGS - {"-h", "--help"}
    assert {"--stop-file", "--number-style", "--number-style-registry", "--processing-root",
            "--review-root", "--quarantine-root", "--camelia-root", "--camelia-python",
            "--ai-decensor-backup-dir", "--readiness-stall-minutes", "--readiness-hold-root"} == omitted


@pytest.mark.parametrize("params,message", [
    # Deliberate divergence: Tk would silently keep one copy of a repeated stage.
    ({"ai_decensor": True, "ai_decensor_models": ["mosaic", "mosaic"]}, "repeats a choice"),
    ({"ai_decensor": True, "ai_decensor_models": []}, "at least 1"),
    # Five stages from four distinct choices must repeat one, so the uniqueness
    # check refuses first; the schema's max of 4 states the contract's limit
    # but is implied, not independently reachable.
    ({"ai_decensor": True, "ai_decensor_models": STAGES + ["black_bars"]}, "repeats a choice|at most 4"),
    ({"ai_decensor": True, "ai_decensor_models": ["None"]}, "unknown choices"),
    ({"resolver_threshold": 1.01}, "at most 1"),
    ({"resolver_threshold": -0.1}, "at least 0"),
    ({"resolver_threshold": True}, "finite number"),
    ({"resolver_threshold": math.nan}, "finite number"),
    ({"resolver_threshold": math.inf}, "finite number"),
    ({"resolver_threshold": "0.95"}, "finite number"),
    # Values for a switched-off option are refused, not dropped.
    ({"series_resolver": False, "resolver_refresh": True}, "applies only when"),
    ({"series_resolver": False, "resolver_comix_root": COMIX}, "applies only when"),
    ({"ai_decensor_models": ["mosaic"]}, "applies only when"),
    ({"ai_decensor_reprocess": False}, "applies only when"),
    # Never browser-selectable in M6b.
    ({"stop_file": r"C:\stop"}, "unknown parameters"),
    ({"number_style_registry": r"C:\r.json"}, "unknown parameters"),
    ({"watch_folder": r"C:\elsewhere"}, "unknown parameters"),
])
def test_values_the_watcher_schema_forbids_are_refused(params, message):
    with pytest.raises(ArgvError, match=message):
        build_argv(TOOL, params)


def test_an_inactive_parameter_still_resolves_its_default_for_the_seal():
    values = resolve_params(TOOL, {"series_resolver": False})
    assert values["resolver_threshold"] == 0.95 and values["resolver_refresh"] is False
    assert build_argv(TOOL, {"series_resolver": False}) == ["-m", "scripts.cbz_watcher"]


def test_the_watcher_is_listed_but_not_launchable_until_the_m6b_backend():
    # This PR adds the schema only. Preview and runs go through
    # LaunchRegistry.tool(), which must still refuse the watcher.
    assert "watcher" not in SUPPORTED_TOOLS
    registry = LaunchRegistry({})
    assert "watcher" in registry.tools
    with pytest.raises(JobRefused, match="UNKNOWN_TOOL"):
        registry.tool("watcher")
