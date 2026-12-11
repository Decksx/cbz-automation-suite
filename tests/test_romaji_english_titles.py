"""Long romaji + English names are shortened to the English main title.

David's 2026-12-09 decision: a name such as
"Ato no Matsuri ~...~ After the Festival ~...~ Part 1" is named
"After the Festival Part 1", the romaji main title goes to ComicInfo
<LocalizedSeries> and the full original into <Notes>. The splitter is a
heuristic, so most tests here pin the cases where it must *not* act.
"""

from pathlib import Path

import pytest

from scripts import cbz_core


ATO = (
    "Ato no Matsuri ~Gakuensai no Jinx wa Boku ja Nakute Aitsu to Kanojo o "
    "Musubitsukeru~ After the Festival ~The School Festival Jinx Ends Up "
    "Bringing Her and Him Together Instead of Me~ Part 1"
)


def test_the_reported_title_keeps_the_english_main_title_and_its_part():
    split = cbz_core.split_romaji_english_title(ATO)
    assert split is not None
    assert split.english_main == "After the Festival"
    assert split.romaji_main == "Ato no Matsuri"
    assert split.tail == "Part 1"
    assert cbz_core.sanitize(ATO) == "After the Festival Part 1"


@pytest.mark.parametrize("name, expected", [
    # No tildes: the cut falls between "Hanashi" and the English sentence.
    ("Boku wa Junyuuka ni Kakatte Bonyuu o Nonde Kenkou ni Narimashita. "
     "The Story of How I Went to the Breastfeeding Department",
     "The Story of How I Went to the Breastfeeding Department"),
    # A name the romaji half used, right before the cut, belongs to the
    # English title too.
    ("Deisui Shita Fujiwara Chika ni Warui Koto o Suru Hanashi Chika Fujiwara "
     "Has a Very Bad Night",
     "Chika Fujiwara Has a Very Bad Night"),
    # Hyphenated honorifics stay one word.
    ("Tasukete Ageru Koto o Kiitekureru Koharu-chan Koharu-chan Who'll Do "
     "Anything You Ask",
     "Koharu-chan Who'll Do Anything You Ask"),
    # A bare hyphen between the halves is a separator, not a hyphenated word.
    ("Anenie Life-Boku no Onanie wa Ane no Mono-Big Sis Masturbation Life-My "
     "Masturbation Right Belongs to My Older Step Sister",
     "Big Sis Masturbation Life-My Masturbation Right Belongs to My Older Step Sister"),
])
def test_long_pairs_are_shortened_to_the_english_title(name, expected):
    assert cbz_core.shorten_romaji_english_title(name) == expected


def test_a_short_subtitle_is_kept_because_it_tells_chapters_apart():
    # Every chapter of this series has the same main title; only the
    # subtitle differs, so dropping it would give them all one name.
    names = [
        "Anal wa Seiki ja Arimasen!! ~Seto Nagisa no Baai~ The anus is not a "
        "sex organ!! ~Seto Nagisa's Chapter~",
        "Anal wa Seiki ja Arimasen!! ~Tokubetsu Hen~ The anus is not a sex "
        "organ!! ~Special Chapter~",
    ]
    assert [cbz_core.shorten_romaji_english_title(n) for n in names] == [
        "The anus is not a sex organ!! ~Seto Nagisa's Chapter~",
        "The anus is not a sex organ!! ~Special Chapter~",
    ]


@pytest.mark.parametrize("name", [
    # Under the length floor: short names are not the problem.
    "Konna Ii Koto. This is Nice 1",
    # A series plus a chapter title is not a translation pair; splitting it
    # would give every chapter its own series.
    "Tsuma ga Kanpekisugiru node, Chotto Ran Shite Ii desu ka Ch. 15.1 "
    "I'm Home and Welcome Back",
    "Gifu to Doukyou Suru ni Natta Shiawase na Shinkon Seikatsu o Okuro Hazu "
    "datta no ni Ch. 2 Now Living With My Father-In-Law",
    # Character names followed by English: no particle, so the names are
    # not a romaji title and nothing is a translation of anything.
    "Uzumaki Naruto Haruno Sakura Hyuuga Hinata Uchiha Sasuke Hatake Kakashi "
    "Fight Together in the Final Battle of the Great War",
    # All English.
    "The Little Brother Has Begun to Think That Taking Care of His "
    "Stepsister's Problems is His Responsibility",
    # All romaji.
    "Kounai de Ichiban Kawaikute Ichiban Oppai ga Dekakute Ichiban Okazu ni "
    "Sareteru Ichiban Sukebe na Etou-san",
    # Native script belongs to shorten_mixed_original_title.
    "後の祭り Ato no Matsuri ~Gakuensai no Jinx wa Boku ja Nakute~ After the "
    "Festival ~The School Festival Jinx Ends Up Bringing Her~",
])
def test_names_the_splitter_is_unsure_about_are_left_alone(name):
    assert cbz_core.split_romaji_english_title(name) is None
    assert cbz_core.shorten_romaji_english_title(name) == name


def test_shortening_is_a_fixpoint_of_sanitize():
    once = cbz_core.sanitize(ATO)
    assert cbz_core.sanitize(once) == once


def _backend_unavailable(text):
    return None, None


def _backend_reads_romaji_as_japanese(text):
    # What CI's live backend did on 2026-12-11 (comic #231): "Ato no
    # Matsuri" detected as Japanese and translated. Everything else is
    # left as English.
    if text == "Ato no Matsuri":
        return "After the Festival", "ja"
    return text, "en"


@pytest.mark.parametrize("backend", [_backend_unavailable, _backend_reads_romaji_as_japanese])
def test_parse_and_comicinfo_keep_the_romaji_and_the_original(monkeypatch, backend):
    # The backend is pinned both ways: the test previously used whatever
    # the network returned, and only failed when the live backend happened
    # to translate the romaji LocalizedSeries on the second pass.
    monkeypatch.setattr(cbz_core, "_run_googletrans", backend)
    path = Path(r"C:\library\comix") / ATO / (ATO + ".cbz")
    parsed = cbz_core.parse_comic_name(
        path, library_root=Path(r"C:\library\comix"), display_tokens=True)
    assert parsed.filename == "After the Festival Part 1.cbz"
    assert parsed.localized_series == "Ato no Matsuri"
    assert parsed.romaji_english_original == ATO

    xml, changed = cbz_core.update_comicinfo_xml("<ComicInfo></ComicInfo>", parsed)
    assert changed
    assert "<LocalizedSeries>Ato no Matsuri</LocalizedSeries>" in xml
    assert f"Original Title: {ATO}" in xml
    assert "Original LocalizedSeries" not in xml
    # Written once: a second pass over its own output changes nothing.
    assert cbz_core.update_comicinfo_xml(xml, parsed) == (xml, False)


@pytest.mark.parametrize("backend", [_backend_unavailable, _backend_reads_romaji_as_japanese])
def test_a_distinct_incoming_localized_series_is_kept_in_notes(monkeypatch, backend):
    # Review finding on #233 (codex-lead and connector): skipping the
    # translation must not drop an existing native-script LocalizedSeries.
    # It goes to <Notes> before the romaji replaces it, with or without a
    # backend, and the next pass over that output changes nothing.
    monkeypatch.setattr(cbz_core, "_run_googletrans", backend)
    path = Path(r"C:\library\comix") / ATO / (ATO + ".cbz")
    parsed = cbz_core.parse_comic_name(
        path, library_root=Path(r"C:\library\comix"), display_tokens=True)
    xml, changed = cbz_core.update_comicinfo_xml(
        "<ComicInfo><LocalizedSeries>後の祭り</LocalizedSeries></ComicInfo>", parsed)
    assert changed
    assert "<LocalizedSeries>Ato no Matsuri</LocalizedSeries>" in xml
    assert "Original LocalizedSeries: 後の祭り" in xml
    assert cbz_core.update_comicinfo_xml(xml, parsed) == (xml, False)


def test_a_localized_series_the_parser_does_not_own_is_still_translated(monkeypatch):
    # The skip is scoped to the romaji split: an existing LocalizedSeries on
    # an ordinary name keeps the pre-existing translate-and-note behaviour.
    monkeypatch.setattr(cbz_core, "_run_googletrans", _backend_reads_romaji_as_japanese)
    parsed = cbz_core.parse_comic_name(Path(r"C:\in") / "Plain Series 001.cbz")
    assert parsed.localized_series is None
    xml, changed = cbz_core.update_comicinfo_xml(
        "<ComicInfo><LocalizedSeries>Ato no Matsuri</LocalizedSeries></ComicInfo>", parsed)
    assert changed
    assert "<LocalizedSeries>After the Festival</LocalizedSeries>" in xml
    assert "Original LocalizedSeries: Ato no Matsuri" in xml


def test_without_the_shorten_rule_nothing_is_split_or_recorded():
    rules = cbz_core.ALL_RULES - {"shorten_original_titles"}
    parsed = cbz_core.parse_comic_name(
        Path(r"C:\in") / (ATO + ".cbz"), rules=rules)
    assert parsed.stem == ATO
    assert parsed.localized_series is None
