"""Pure wire guards: invalid transport values never reach argparse or native I/O."""
import copy
import json

import pytest

from comic_automation.web.watcher_defaults import checked_arguments, checked_parsed


VALID = {
    'resolver_comix_root': 'C:/fixture/comix',
    'resolver_manga_root': 'C:/fixture/manga',
    'resolver_quarantine_root': None,
    'ai_decensor_archive_dir': 'C:/fixture/archive',
    'series_resolver': True,
    'resolver_refresh': False,
    'resolver_normalize_apostrophes': False,
    'ai_decensor': True,
    'ai_decensor_reprocess': False,
    'resolver_threshold': .95,
    'ai_decensor_models': ['mosaic', 'black_bars'],
}


@pytest.mark.parametrize('value', [[], ['--series-resolver'] * 128, ['x' * 8192]])
def test_valid_argument_boundaries_preserve_input(value):
    assert checked_arguments(value) is value


@pytest.mark.parametrize('value', [
    None, (), [1], ['--series-resolver'] * 129,
    ['--resolver-comix-root', 'C:/fixture/a\0b'],
    ['--resolver-comix-root', 'x' * 8193],
    ['--resolver-comix-root', 'a' * 7990, '--resolver-manga-root', 'b' * 7990],
])
def test_argument_guards_refuse_without_a_parser(value):
    # Repeated flags and path options are parser-valid shapes. These calls go
    # directly to the guard, so a later argparse error cannot hide its removal.
    with pytest.raises(ValueError, match='^arguments$'):
        checked_arguments(value)


def test_encoded_argument_budget_is_independent_of_item_and_count_bounds():
    value = ['a' * 7990, 'b' * 7990, 'c' * 30]
    assert len(value) < 128 and max(map(len, value)) <= 8192
    assert len(json.dumps(value, ensure_ascii=True)) > 16000
    with pytest.raises(ValueError, match='^arguments$'):
        checked_arguments(value)


@pytest.mark.parametrize('threshold', [0, 1, 0.0, 1.0, .95])
@pytest.mark.parametrize('models', [None, ['black_bars'], ['mosaic', 'black_bars', 'white_bars', 'transparent_black']])
def test_valid_parsed_boundaries_preserve_input(threshold, models):
    value = copy.deepcopy(VALID)
    value.update(resolver_threshold=threshold, ai_decensor_models=models)
    assert checked_parsed(value) is value


@pytest.mark.parametrize('key,replacement', [
    ('extra', None),
    *[(key, 1) for key in ('series_resolver', 'resolver_refresh',
        'resolver_normalize_apostrophes', 'ai_decensor', 'ai_decensor_reprocess')],
    *[('resolver_threshold', value) for value in (True, False, None, '0.95', -1, 2, float('nan'), float('inf'))],
    *[('ai_decensor_models', value) for value in (['bogus'], [], ['mosaic'] * 5, 'mosaic', [1])],
    *[(key, value) for key in ('resolver_comix_root', 'resolver_manga_root',
        'resolver_quarantine_root', 'ai_decensor_archive_dir') for value in (1, 'x\0y', 'x' * 8193)],
])
def test_each_parsed_mutation_refuses_independently(key, replacement):
    value = copy.deepcopy(VALID)
    value[key] = replacement
    with pytest.raises(ValueError):
        checked_parsed(value)


@pytest.mark.parametrize('missing', list(VALID))
def test_missing_parsed_keys_refuse_as_shape_errors(missing):
    value = copy.deepcopy(VALID)
    del value[missing]
    with pytest.raises(ValueError, match='^parsed shape$'):
        checked_parsed(value)


@pytest.mark.parametrize('value', [None, [], list(VALID.items())])
def test_parsed_requires_an_object(value):
    with pytest.raises(ValueError, match='^parsed shape$'):
        checked_parsed(value)
