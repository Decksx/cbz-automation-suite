"""Unselected v3 stop policy; temporary files, no runner or public control."""
from dataclasses import FrozenInstanceError, replace
import pytest
from comic_automation.web.jobs.launch_spec import WatcherStopBinding, reconstruct
from comic_automation.web.jobs.store import JobRefused
from test_web_watcher_seal import spec, watcher, command  # noqa: F401


def graceful(spec):
    return replace(watcher(spec), watcher_stop=WatcherStopBinding(), stop_policy='watcher-graceful-v1')


def test_v3_adds_only_the_fixed_stop_policy_to_the_v2_document(spec):
    base = watcher(spec).seal_document()
    expected = dict(base, version=3, stop_policy='watcher-graceful-v1',
                    watcher_stop={'version':1, 'policy':'job-stop-file-v1', 'relative_path':'stop.request'})
    bound = graceful(spec)
    assert bound.seal_document() == expected
    assert reconstruct(command(bound), lambda _: bound) is bound
    assert watcher(spec).seal_document() == base and base['version'] == 2


def test_binding_is_immutable_and_wire_projections_are_independent():
    original = WatcherStopBinding(); wire = original.document()
    decoded = WatcherStopBinding.from_document(wire)
    wire['relative_path'] = 'foreign'
    assert decoded == original and decoded.document()['relative_path'] == 'stop.request'
    with pytest.raises(FrozenInstanceError): decoded.policy = 'foreign'


@pytest.mark.parametrize('key,value', [
    ('version', True), ('version', 2), ('version', '1'),
    ('policy', 'foreign'), ('policy', None),
    ('relative_path', '../stop.request'), ('relative_path', 'C:/stop.request'),
    ('relative_path', 'stop.request\0extra'), ('relative_path', None)])
def test_binding_rejects_any_other_version_policy_or_path(key, value):
    values = WatcherStopBinding().document(); values[key] = value
    with pytest.raises(JobRefused, match='INVALID_WATCHER_STOP_BINDING'):
        WatcherStopBinding.from_document(values)
    with pytest.raises(JobRefused, match='INVALID_WATCHER_STOP_BINDING'):
        WatcherStopBinding(**values)


@pytest.mark.parametrize('wire', [[], None, {}, {'version':1, 'policy':'job-stop-file-v1'},
    {'version':1, 'policy':'job-stop-file-v1', 'relative_path':'stop.request', 'extra':True}])
def test_binding_requires_exact_wire_keys(wire):
    with pytest.raises(JobRefused, match='INVALID_WATCHER_STOP_BINDING'):
        WatcherStopBinding.from_document(wire)


@pytest.mark.parametrize('mode', ['nonwatcher', 'wait', 'missing', 'shaped'])
def test_graceful_policy_requires_typed_stop_and_start_binding(spec, mode):
    bound = graceful(spec)
    if mode == 'nonwatcher':
        bound = replace(spec, watcher_stop=WatcherStopBinding(), stop_policy='watcher-graceful-v1')
    elif mode == 'wait': bound = replace(bound, stop_policy='wait')
    elif mode == 'missing': bound = replace(bound, watcher_stop=None)
    else: bound = replace(bound, watcher_stop=WatcherStopBinding().document())
    with pytest.raises(JobRefused, match='INVALID_TRUSTED_LAUNCH_SPEC'):
        bound.seal_document()


@pytest.mark.parametrize('arg', ['--stop-file', '--stop-file=outside', '--stop', '--stop=outside', '--s'])
def test_setting_argv_cannot_supply_or_abbreviate_the_derived_stop_file(spec, arg):
    bound = graceful(spec)
    with pytest.raises(JobRefused, match='WATCHER_STOP_ARGUMENT_NOT_ALLOWED'):
        replace(bound, arguments=bound.arguments+(arg, 'outside')).seal_document()


@pytest.mark.parametrize('change', ['version', 'missing', 'path', 'policy'])
def test_reconstruction_refuses_modified_or_downgraded_stop_seal(spec, change):
    bound = graceful(spec); admitted = command(bound)
    if change == 'version': admitted['seal']['version'] = 2
    elif change == 'missing': admitted['seal'].pop('watcher_stop')
    elif change == 'path': admitted['seal']['watcher_stop']['relative_path'] = 'elsewhere'
    else: admitted['seal']['stop_policy'] = 'wait'
    with pytest.raises(JobRefused, match='RECONSTRUCTED_LAUNCH_CHANGED'):
        reconstruct(admitted, lambda _: bound)
