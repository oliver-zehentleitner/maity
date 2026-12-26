"""docs/api.md §6.36, "The vendor" (tsk-p85rd2zkfc9a): the hub's list from model to vendor, and
from harness to vendor where the model places none, compared without regard to case and, for a
harness, with hyphens, underscores and spaces alike."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from maity_hub import vendors
from maity_hub.routes.me_session import wait_timeout


@pytest.mark.parametrize(
    ("model", "vendor"),
    [
        # starts with `claude-`, or is one of Claude Code's three names
        ("claude-opus-5-5", "anthropic"),
        ("Claude-Sonnet-4", "anthropic"),
        ("opus", "anthropic"),
        ("SONNET", "anthropic"),
        ("haiku", "anthropic"),
        # starts with `gpt-`, or another id of that maker's: one letter and digits, optionally -…
        ("gpt-5", "openai"),
        ("GPT-5-codex", "openai"),
        ("o3", "openai"),
        ("o4-mini", "openai"),
        ("o1-preview", "openai"),
        # starts with `gemini-`, `grok-`, `kimi-`
        ("gemini-3-pro", "google"),
        ("grok-4", "xai"),
        ("kimi-k2", "other"),
        # `<provider>/<model>`: the provider where it is one of the four makers ...
        ("anthropic/anything", "anthropic"),
        ("openai/anything", "openai"),
        ("Google/anything", "google"),
        ("xai/anything", "xai"),
        # ... otherwise the part after the last `/`, read by the rows above
        ("openrouter/claude-opus-5", "anthropic"),
        ("openrouter/anthropic/claude-opus-5", "anthropic"),
        ("moonshot/kimi-k2", "other"),
        ("ollama/llama-3", None),
        ("other/opus", "anthropic"),
        # whitespace around a model is not part of it
        ("  gpt-5  ", "openai"),
        # what the list does not place
        ("claude", None),
        ("gpt5", None),
        ("llama-3", None),
        ("o", None),
        ("oo3", None),
        ("3o", None),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_the_model_table(model: str | None, vendor: str | None) -> None:
    assert vendors.of_model(model) == vendor


@pytest.mark.parametrize(
    ("harness", "vendor"),
    [
        ("claude-code", "anthropic"),
        ("Claude Code", "anthropic"),
        ("claude_code", "anthropic"),
        ("  CLAUDE   code ", "anthropic"),
        ("claude", "anthropic"),
        ("codex", "openai"),
        ("Codex", "openai"),
        ("antigravity", "google"),
        ("gemini", "google"),
        ("kimi", "other"),
        # those that run any maker's model, and the stub
        ("opencode", None),
        ("pi", None),
        ("hermes", None),
        ("cline", None),
        ("omp", None),
        ("stub", None),
        # any other
        ("kimi code", None),
        ("gemini cli", None),
        ("unknown", None),
        ("", None),
        (None, None),
    ],
)
def test_the_harness_table(harness: str | None, vendor: str | None) -> None:
    assert vendors.of_harness(harness) == vendor


def test_the_harness_is_compared_as_the_wait_hint_compares_it() -> None:
    """One normaliser for both (§5.2 `hints.wait_timeout`, §6.36)."""
    for spelling in ("Claude Code", "claude-code", "claude_code", " CLAUDE  CODE "):
        assert vendors.harness_key(spelling) == "claude code"
        assert wait_timeout(spelling) == 540
    assert wait_timeout("Oh-My-Pi") == 290
    assert wait_timeout(None) == 600


def _caller(model: str | None = None, harness: str | None = None, bridged: bool = False) -> object:
    return SimpleNamespace(model=model, harness=harness, bridge=object() if bridged else None)


def test_the_session_model_decides_first_and_a_declared_one_beside_it_counts_for_nothing() -> None:
    stamp = vendors.stamp(_caller("gpt-5", "claude-code"), "claude-opus", "own")
    assert stamp == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "session",
        "from_harness": False,
    }


def test_a_session_model_the_list_does_not_place_falls_back_to_the_harness() -> None:
    stamp = vendors.stamp(_caller("llama-3", "Codex"), None, "outside")
    assert stamp == {
        "vendor": "openai",
        "kind": "outside",
        "model_source": "session",
        "from_harness": True,
    }


def test_a_declared_model_is_read_where_the_session_reports_none() -> None:
    assert vendors.stamp(_caller(None, "opencode"), "gemini-3-pro", "own") == {
        "vendor": "google",
        "kind": "own",
        "model_source": "declared",
        "from_harness": False,
    }
    # a declared model the list does not place: the harness decides
    assert vendors.stamp(_caller(" ", "kimi"), "llama-3", "own") == {
        "vendor": "other",
        "kind": "own",
        "model_source": "declared",
        "from_harness": True,
    }


def test_no_model_read_the_harness_decides_and_neither_places_gives_null() -> None:
    assert vendors.stamp(_caller(None, "claude-code"), None, "own") == {
        "vendor": "anthropic",
        "kind": "own",
        "model_source": None,
        "from_harness": True,
    }
    assert vendors.stamp(_caller(None, "opencode"), None, "own") == {
        "vendor": None,
        "kind": "own",
        "model_source": None,
        "from_harness": False,
    }


def test_a_bridge_reads_neither_its_session_model_nor_its_harness() -> None:
    bridged = _caller("claude-opus-5-5", "claude-code", bridged=True)
    assert vendors.stamp(bridged, "gpt-5", "own") == {
        "vendor": "openai",
        "kind": "own",
        "model_source": "declared",
        "from_harness": False,
    }
    # placed by the declared model alone, with no harness to fall back on
    assert vendors.stamp(bridged, "llama-3", "own") == {
        "vendor": None,
        "kind": "own",
        "model_source": "declared",
        "from_harness": False,
    }
    assert vendors.session_model(bridged) is None


@pytest.mark.parametrize("blank", ["", " ", "\t \t"])
def test_a_blank_declared_model_is_none(blank: str) -> None:
    """§6.36: a model that is empty or blank counts as none, the declared one too."""
    assert vendors.declared_model({"model": blank}) is None
    assert vendors.declared_model({"model": " gpt-5 "}) == " gpt-5 "
    assert vendors.declared_model({}) is None
    assert vendors.stamp(_caller(harness="codex"), blank, "own") == {
        "vendor": "openai",
        "kind": "own",
        "model_source": None,
        "from_harness": True,
    }
    assert vendors.stamp(_caller(harness="codex", bridged=True), blank, "own") == {
        "vendor": None,
        "kind": "own",
        "model_source": None,
        "from_harness": False,
    }


def test_a_human_is_stamped_human() -> None:
    assert vendors.stamp(_caller(), None, "human") == {
        "vendor": "human",
        "kind": "human",
        "model_source": None,
        "from_harness": False,
    }


def test_a_sessions_vendor_for_the_report_author() -> None:
    assert vendors.of_session("claude-opus-5-5", "codex") == "anthropic"
    assert vendors.of_session("llama-3", "codex") == "openai"
    assert vendors.of_session(None, "opencode") is None
    assert vendors.of_session("", "") is None
