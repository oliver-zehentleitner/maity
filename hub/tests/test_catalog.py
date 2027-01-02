"""The hub's words (`catalog`, `words/<lang>.json`, §6.2): English complete, the rest true to it."""

from __future__ import annotations

import json
import re
import string
from pathlib import Path

import pytest

from maity_hub import catalog, languages, registration_mail
from maity_hub.auth import email_links

WORDS = Path(catalog.__file__).with_name("words")
WEB_WORDS = Path(__file__).resolve().parents[2] / "web" / "i18n"


def _file(tag: str) -> dict[str, str]:
    words: dict[str, str] = json.loads((WORDS / f"{tag}.json").read_text(encoding="utf-8"))
    return words


def _fields(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field}


@pytest.mark.wheel
def test_every_language_of_the_portal_has_its_file() -> None:
    assert {path.stem for path in WORDS.glob("*.json")} == set(languages.INTERFACE)


@pytest.mark.parametrize("tag", languages.INTERFACE)
def test_a_translation_has_english_keys_and_placeholders(tag: str) -> None:
    # Every interface language has its file (the test above), so none is skipped here.
    english = _file("en")
    for key, text in _file(tag).items():
        assert key in english, key
        assert re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", key), key
        assert text.strip(), key
        assert _fields(text) == _fields(english[key]), key


@pytest.mark.parametrize("tag", languages.INTERFACE)
def test_the_experiment_notice_has_one_copy_the_registration_pages(tag: str) -> None:
    # docs/api.md §5.1 "Experiment notice": only the registration page (hub) shows it, so the
    # hub's catalog holds the one text; the dashboard's catalog (web) keeps no copy that could
    # drift from it.
    web: dict[str, str] = json.loads((WEB_WORDS / f"{tag}.json").read_text(encoding="utf-8"))
    assert _file(tag)["register_page.experiment"].strip()
    assert not [key for key in web if key.startswith("experiment.")]


def test_a_key_without_a_translation_reads_in_english(monkeypatch: pytest.MonkeyPatch) -> None:
    # Every language is on its way to complete, so this stands in for one that is not yet.
    partial = {"frame.sign_in": "Connexion"}
    real = catalog._file
    monkeypatch.setattr(catalog, "_file", lambda tag: partial if tag == "fr" else real(tag))
    catalog._section.cache_clear()
    assert catalog.section("factor", "fr") == catalog.section("factor", "en")
    assert catalog.section("frame", "fr")["sign_in"] == "Connexion"
    catalog._section.cache_clear()  # not to leave the stand-in for the next test


@pytest.mark.parametrize("tag", ["xx", "../en", None, 5])
def test_a_tag_outside_the_portal_reads_in_english(tag: object) -> None:
    assert catalog.section("frame", tag) == catalog.section("frame", "en")


def test_the_loader_only_opens_interface_catalogs() -> None:
    for tag in languages.INTERFACE:
        assert catalog._file(tag) == _file(tag)
    assert catalog._file("./en") == {}


def test_a_missing_file_uses_english(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(catalog._FILES, "fr", tmp_path / "missing.json")
    catalog._file.cache_clear()
    catalog._section.cache_clear()
    try:
        assert catalog.section("frame", "fr") == catalog.section("frame", "en")
        assert not catalog.speaks("frame", "fr")
    finally:
        catalog._file.cache_clear()
        catalog._section.cache_clear()


def test_speaks_says_whether_a_section_has_its_own_words() -> None:
    assert catalog.speaks("frame", "ja")
    assert catalog.speaks("factor", "de")
    assert not catalog.speaks("frame", "xx")


@pytest.mark.parametrize(
    ("language", "opening", "line"),
    [
        ("en", "Hello Ada,", "Or enter this code in the browser where you asked for it: 123456"),
        ("de", "Hallo Ada,", "Oder gib diesen Code in dem Browser ein"),
    ],
)
def test_the_sign_in_mail_reads_as_it_did(language: str, opening: str, line: str) -> None:
    body = email_links.mail_body(
        language=language,
        display_name="Ada",
        link="https://x/l",
        requested_at="now",
        browser=None,
        system="Linux",
        address="1.2.3.4",
        code="123456",
    )
    assert body.startswith(opening) and line in body and "https://x/l" in body


@pytest.mark.parametrize(
    ("asked", "language"),
    [
        ("zh-CN", "zh-Hans"),
        ("zh-hans", "zh-Hans"),
        ("zh-Hans", "zh-Hans"),
        ("zh-TW, de", "de"),
        ("de-AT", "de"),
        ("xx, de;q=0.5", "de"),
        ("xx", "en"),
        (None, "en"),
    ],
)
def test_a_language_is_matched_as_on_the_public_pages(asked: str | None, language: str) -> None:
    assert registration_mail.language_of(asked, "frame") == language


def test_values_with_braces_stay_as_they_are() -> None:
    body = email_links.mail_body(
        language="en",
        display_name="{evil}",
        link="https://x/l",
        requested_at="now",
        browser="b",
        system="s",
        address="a",
        code=None,
    )
    assert "Hello {evil}," in body


@pytest.mark.parametrize("path", sorted(WORDS.glob("*.json")), ids=lambda path: path.name)
def test_a_catalog_names_each_key_once(path: Path) -> None:
    # json.loads keeps the last value of a repeated key without a word, so a merge that
    # leaves a key twice passes the checks above and a later edit of the first copy is lost.
    repeated: list[str] = []

    def unique(pairs: list[tuple[str, str]]) -> dict[str, str]:
        seen: set[str] = set()
        for key, _ in pairs:
            if key in seen:
                repeated.append(key)
            seen.add(key)
        return dict(pairs)

    json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    assert not repeated, f"{path.name}: {repeated}"


@pytest.mark.parametrize("tag", languages.INTERFACE)
def test_oauth_pages_name_the_dashboard_place_of_linked_accounts(tag: str) -> None:
    web: dict[str, str] = json.loads((WEB_WORDS / f"{tag}.json").read_text(encoding="utf-8"))
    place = " → ".join(
        web[key] for key in ("account.title", "menu.security", "account.security.sign_in")
    )
    words = _file(tag)
    for key in ("oauth.address_has_account", "oauth.no_account", "oauth.no_address"):
        assert place in words[key], (tag, key, words[key])
