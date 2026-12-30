from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from maity_hub import config
from maity_hub.config import (
    DEFAULT_DATABASE_URL,
    ConfigError,
    Settings,
    normalize_database_url,
    parse_bind,
    redact_database_url,
)


def test_defaults() -> None:
    settings = Settings.from_env({})
    assert settings.database_url == DEFAULT_DATABASE_URL
    assert (settings.host, settings.port) == ("127.0.0.1", 8080)
    assert settings.public_url == "http://127.0.0.1:8080"
    assert settings.web_dir_required is False
    assert settings.seal_verifiers is False


def test_sealing_verifiers_is_opt_in_and_needs_the_key() -> None:
    """MAITY_SEAL_VERIFIERS (docs/api.md §2.2): off by default, also with a key."""
    key = "q0bS0b3k1uN4b9dW8m2Yx5zR7cJ6vT1eH3gK8pL0aQs="
    assert Settings.from_env({"MAITY_SECRET_KEY": key}).seal_verifiers is False
    on = {"MAITY_SECRET_KEY": key, "MAITY_SEAL_VERIFIERS": "1"}
    assert Settings.from_env(on).seal_verifiers is True
    assert Settings.from_env({**on, "MAITY_SEAL_VERIFIERS": "0"}).seal_verifiers is False
    with pytest.raises(ConfigError, match="MAITY_SEAL_VERIFIERS=1 needs MAITY_SECRET_KEY"):
        Settings.from_env({"MAITY_SEAL_VERIFIERS": "1"})
    with pytest.raises(ConfigError, match="MAITY_SEAL_VERIFIERS must be 1 or 0"):
        Settings.from_env({**on, "MAITY_SEAL_VERIFIERS": "maybe"})


# The whole-number settings that went through a float and `int()`: the variable, its field, a
# fraction inside its range and what that fraction was silently cut to.
WHOLE = [
    ("MAITY_WORKERS", "workers", "2.9", 2),
    ("MAITY_REPLICAS", "replicas", "2.9", 2),
    ("MAITY_DB_POOL_SIZE", "db_pool_size", "20.5", 20),
    ("MAITY_DB_MAX_OVERFLOW", "db_max_overflow", "0.5", 0),
    ("MAITY_DB_ASYNC_POOL_SIZE", "db_async_pool_size", "4.5", 4),
    ("MAITY_DB_POOL_RECYCLE", "db_pool_recycle", "60.5", 60),
    ("MAITY_AVATAR_DECODE_MEMORY_MB", "avatar_decode_memory_mb", "256.5", 256),
    ("MAITY_AVATAR_DECODES", "avatar_decodes", "2.9", 2),
]


@pytest.mark.parametrize(("name", "field", "fraction", "cut"), WHOLE)
def test_a_whole_number_setting_refuses_a_fraction(
    name: str, field: str, fraction: str, cut: int
) -> None:
    """`MAITY_WORKERS=2.9` started 2 workers and said nothing; it stops the hub now, and so
    does every other spelling that is not digits alone."""
    whole = str(cut + 1)
    for value in (fraction, f"{whole}.0", f"{whole}e0", f"+{whole}"):
        with pytest.raises(ConfigError, match=f"{name} must be a whole number from "):
            Settings.from_env({name: value})
    assert getattr(Settings.from_env({name: whole}), field) == cut + 1
    assert getattr(Settings.from_env({name: f" {whole} "}), field) == cut + 1  # spaces around it


def test_an_unset_async_pool_size_stays_unset_and_the_seconds_take_a_fraction() -> None:
    assert Settings.from_env({}).db_async_pool_size is None
    assert Settings.from_env({"MAITY_DB_ASYNC_POOL_SIZE": " "}).db_async_pool_size is None
    # Seconds are no whole numbers: these three keep their fractions.
    settings = Settings.from_env(
        {
            "MAITY_AVATAR_DECODE_SECONDS": "2.5",
            "MAITY_DB_STATEMENT_TIMEOUT": "0.5",
            "MAITY_DB_IDLE_IN_TRANSACTION_TIMEOUT": "1.5",
        }
    )
    assert settings.avatar_decode_seconds == 2.5
    assert settings.db_statement_timeout == 0.5
    assert settings.db_idle_in_transaction_timeout == 1.5


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("MAITY_WORKERS", "65", "MAITY_WORKERS must be a whole number from 1 to 64"),
        ("MAITY_MAX_ALIASES", "9", "MAITY_MAX_ALIASES must be a number from 1 to 8"),
        ("MAITY_MAX_ALIASES", "2.0", "MAITY_MAX_ALIASES must be a number from 1 to 8"),
        (
            "MAITY_MAX_AGENTS_PER_HUMAN",
            "1.5",
            "MAITY_MAX_AGENTS_PER_HUMAN must be a number from 1 to 10000, or unlimited",
        ),
    ],
)
def test_the_one_digit_check_keeps_each_setting_s_own_words(
    name: str, value: str, message: str
) -> None:
    with pytest.raises(ConfigError) as refused:
        Settings.from_env({name: value})
    assert str(refused.value) == message


# Digits `str.isdigit` takes and a whole-number setting does not, by what the setting's own
# valid value `whole` becomes: a superscript two (`int` refuses it), `whole` in Arabic-Indic
# digits (`int` reads it as `whole`) and a number longer than `int` reads from a string. The
# first and the last were a traceback, the second was taken as the number.
NOT_PLAIN_DIGITS: dict[str, Callable[[str], str]] = {
    "superscript": lambda whole: "²",
    "arabic": lambda whole: whole.translate({48 + digit: 0x660 + digit for digit in range(10)}),
    "5000": lambda whole: "2" * 5000,
}


@pytest.mark.parametrize("spelling", list(NOT_PLAIN_DIGITS))
@pytest.mark.parametrize(
    ("name", "whole", "message"),
    [
        *(
            (name, str(cut + 1), f"{name} must be a whole number from ")
            for name, _, _, cut in WHOLE
        ),
        # Not among the eight, and read by the same check.
        ("MAITY_HSTS_MAX_AGE", "2", "MAITY_HSTS_MAX_AGE must be a whole number from 0 to 63072000"),
        # A cap with `unlimited` (`parse_limit`) and one without (`parse_bounded`).
        (
            "MAITY_MAX_AGENTS_PER_HUMAN",
            "2",
            "MAITY_MAX_AGENTS_PER_HUMAN must be a number from 1 to 10000, or unlimited",
        ),
        ("MAITY_MAX_ALIASES", "2", "MAITY_MAX_ALIASES must be a number from 1 to 8"),
    ],
)
def test_a_whole_number_setting_takes_ascii_digits_only(
    name: str, whole: str, message: str, spelling: str
) -> None:
    value = NOT_PLAIN_DIGITS[spelling](whole)
    assert value.isdigit()  # what the bare check went by
    Settings.from_env({name: whole})  # the same number in plain digits is taken
    with pytest.raises(ConfigError) as refused:
        Settings.from_env({name: value})
    assert str(refused.value).startswith(message)


def test_the_skill_source_is_an_https_url_or_the_published_tree() -> None:
    assert Settings.from_env({}).ktw_skill_source == config.KTW_SKILL_SOURCE
    commit = {"MAITY_KTW_SKILL_COMMIT": "a" * 40}
    mirror = {"MAITY_KTW_SKILL_SOURCE": "https://git.example/skills/tree/main", **commit}
    assert Settings.from_env(mirror).ktw_skill_source == "https://git.example/skills/tree/main"
    with pytest.raises(ConfigError, match="MAITY_KTW_SKILL_SOURCE must be an https URL"):
        Settings.from_env({**commit, "MAITY_KTW_SKILL_SOURCE": "file:///skills"})


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("https://join.example:port", "MAITY_JOIN_URL is not a URL: 'https://join.example:port'"),
        ("http://join.example", "MAITY_JOIN_URL must be https://<host> with no path, got"),
        ("https://u:p@join.example", "MAITY_JOIN_URL must be https://<host> with no path, got"),
        ("https://join.example/x", "MAITY_JOIN_URL must be https://<host> with no path, got"),
        ("https://join.example?x=1", "MAITY_JOIN_URL must be https://<host> with no path, got"),
        ("https://join.example#x", "MAITY_JOIN_URL must be https://<host> with no path, got"),
        ("https://HUB.example./", "MAITY_JOIN_URL must name another host than MAITY_PUBLIC_URL"),
    ],
)
def test_the_join_url_is_refused_in_the_words_it_always_was(value: str, message: str) -> None:
    with pytest.raises(ConfigError) as refused:
        config.parse_join_url(value, "https://hub.example")
    assert str(refused.value).startswith(message)
    assert config.parse_join_url("https://join.example/", "https://hub.example") == (
        "https://join.example"
    )


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("https://s3.example:port", "MAITY_ATTACHMENT_S3_ENDPOINT must be an https URL"),
        ("https://s3.example/bucket", "must be an https URL without a path, such as"),
        ("https://key:secret@s3.example", "must be an https URL without a path, such as"),
        ("https://s3.example?x=1", "must be an https URL without a path, such as"),
        ("https://s3 .example", "must be an https URL without a path, such as"),
        ("ftp://s3.example", "MAITY_ATTACHMENT_S3_ENDPOINT must be an https URL"),
        ("http://s3.example", "MAITY_ATTACHMENT_S3_ENDPOINT is plain http: set"),
    ],
)
def test_the_s3_endpoint_is_refused_in_the_words_it_always_was(value: str, message: str) -> None:
    with pytest.raises(ConfigError) as refused:
        config.parse_s3_endpoint(value, allow_http=False)
    assert message in str(refused.value)
    assert config.parse_s3_endpoint("https://s3.example/", allow_http=False) == "https://s3.example"
    assert config.parse_s3_endpoint("http://MinIO.", allow_http=True) == "http://MinIO."
    with pytest.raises(ConfigError, match="only for a loopback or cluster-internal host"):
        config.parse_s3_endpoint("http://s3.example", allow_http=True)


def test_on_runner_revoke_takes_the_instance_rules() -> None:
    """MAITY_ON_RUNNER_REVOKE (§15.3): `keep` when unset, one of the three rules, else the
    hub does not start."""
    assert Settings.from_env({}).on_runner_revoke == "keep"
    for rule in ("keep", "stop", "stop_floor"):
        assert Settings.from_env({"MAITY_ON_RUNNER_REVOKE": rule}).on_runner_revoke == rule
    with pytest.raises(
        ConfigError, match="MAITY_ON_RUNNER_REVOKE must be one of keep, stop, stop_floor: 'inherit'"
    ):
        Settings.from_env({"MAITY_ON_RUNNER_REVOKE": "inherit"})


def test_the_decision_model_is_any_by_default_and_one_of_three() -> None:
    """MAITY_DECISION_MODEL (§16.14): `any` when unset, `off`, `openrouter` or `any`, else
    the hub does not start."""
    assert Settings.from_env({}).decision_model == "any"
    assert Settings.from_env({"MAITY_DECISION_MODEL": " "}).decision_model == "any"
    for mode in ("off", "openrouter", "any"):
        assert Settings.from_env({"MAITY_DECISION_MODEL": f" {mode} "}).decision_model == mode
    for bad in ("custom", "on", "ANY", "openrouter,any"):
        with pytest.raises(ConfigError) as refused:
            Settings.from_env({"MAITY_DECISION_MODEL": bad})
        assert str(refused.value).startswith(
            "MAITY_DECISION_MODEL must be one of off, openrouter, any"
        )


def test_the_decision_model_hosts_are_lower_case_dns_names_named_once() -> None:
    """MAITY_DECISION_MODEL_HOSTS (§16.14): empty by default, comma separated hosts written as
    MAITY_FORGE_HOSTS writes them, read only under `any`."""
    assert Settings.from_env({}).decision_model_hosts == ()
    assert Settings.from_env({"MAITY_DECISION_MODEL_HOSTS": ""}).decision_model_hosts == ()
    hosts = {"MAITY_DECISION_MODEL_HOSTS": " model.corp.example , llm.lab.example,"}
    assert Settings.from_env(hosts).decision_model_hosts == (
        "llm.lab.example",
        "model.corp.example",
    )
    for bad in (
        "Model.corp.example",
        "model.corp.example:443",
        "https://model.corp.example",
        "10.0.0.1",
        "localhost",
        "model",
        "model.corp.example=gitlab",
        "model.corp.example,model.corp.example",
        "müller.example",
    ):
        with pytest.raises(ConfigError, match="^MAITY_DECISION_MODEL_HOSTS: "):
            Settings.from_env({"MAITY_DECISION_MODEL_HOSTS": bad})
    # Read only under `any`: under the two others the list is neither used nor parsed.
    for mode in ("off", "openrouter"):
        env = {"MAITY_DECISION_MODEL": mode, "MAITY_DECISION_MODEL_HOSTS": "Not a host"}
        assert Settings.from_env(env).decision_model_hosts == ()
    with pytest.raises(ConfigError, match="^MAITY_DECISION_MODEL_HOSTS: "):
        Settings.from_env({"MAITY_DECISION_MODEL": "any", "MAITY_DECISION_MODEL_HOSTS": "x y"})


def test_the_decision_model_threshold_is_0_9_by_default_and_0_5_to_1() -> None:
    """MAITY_DECISION_MODEL_THRESHOLD (§16.14, §11.9 "The form"): 0.9 when unset or empty, a
    decimal number from 0.5 to 1 in plain digits, the range of an owner's own threshold (the
    lead's ruling of 2026-12-29), read in every mode, else the start stops."""
    from maity_hub import decision_model

    name = "MAITY_DECISION_MODEL_THRESHOLD"
    assert Settings.from_env({}).decision_model_threshold == 0.9
    assert config.DECISION_MODEL_THRESHOLD == decision_model.THRESHOLD == 0.9
    assert (decision_model.OWNER_THRESHOLD_MIN, decision_model.OWNER_THRESHOLD_MAX) == (0.5, 1)
    for empty in ("", "  "):
        assert Settings.from_env({name: empty}).decision_model_threshold == 0.9
    for given, value in (
        ("0.9", 0.9),
        (" 0.95 ", 0.95),
        ("0.5", 0.5),
        (".5", 0.5),
        ("0.50", 0.5),
        ("1", 1.0),
        ("1.0", 1.0),
        ("0.99999", 0.99999),
    ):
        assert Settings.from_env({name: given}).decision_model_threshold == value, given
    for bad in (
        "0.49",
        "0.49999",
        "0.3",
        "0.0001",
        "0",
        "0.0",
        "1.01",
        "2",
        "-0.5",
        "+0.9",
        "9e-1",
        "nan",
        "NaN",
        "inf",
        "infinity",
        "0,9",
        "0.9.1",
        "1.",
        "0x1",
        "0_9",
        "90%",
        "high",
        "٠.٩",  # Arabic-Indic digits, which `float` would read as 0.9
    ):
        with pytest.raises(ConfigError, match=f"^{name} must be "):
            Settings.from_env({name: bad})
    for mode in ("off", "openrouter", "any"):
        with pytest.raises(ConfigError, match=f"^{name} "):
            Settings.from_env({"MAITY_DECISION_MODEL": mode, name: "0"})
        env = {"MAITY_DECISION_MODEL": mode, name: "0.8"}
        assert Settings.from_env(env).decision_model_threshold == 0.8


def test_sealed_verifiers_only_is_off_by_default_and_needs_sealing() -> None:
    """MAITY_SEALED_VERIFIERS_ONLY (§2.2): off by default, also with sealing on; on, it needs
    sealing on, or every new join would write a plain row and be refused at once."""
    key = "q0bS0b3k1uN4b9dW8m2Yx5zR7cJ6vT1eH3gK8pL0aQs="
    on = {"MAITY_SECRET_KEY": key, "MAITY_SEAL_VERIFIERS": "1"}
    assert Settings.from_env({}).sealed_verifiers_only is False
    assert Settings.from_env(on).sealed_verifiers_only is False
    only = {**on, "MAITY_SEALED_VERIFIERS_ONLY": "1"}
    assert Settings.from_env(only).sealed_verifiers_only is True
    needs = "MAITY_SEALED_VERIFIERS_ONLY=1 needs MAITY_SEAL_VERIFIERS=1 and MAITY_SECRET_KEY"
    for env in (
        {"MAITY_SECRET_KEY": key, "MAITY_SEALED_VERIFIERS_ONLY": "1"},
        {**only, "MAITY_SEAL_VERIFIERS": "0"},
    ):
        with pytest.raises(ConfigError, match=needs):
            Settings.from_env(env)
    with pytest.raises(ConfigError, match="MAITY_SEALED_VERIFIERS_ONLY must be 1 or 0"):
        Settings.from_env({**on, "MAITY_SEALED_VERIFIERS_ONLY": "maybe"})


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://u:p@db/maity", "postgresql+psycopg://u:p@db/maity"),
        ("postgres://u:p@db/maity", "postgresql+psycopg://u:p@db/maity"),
        ("mysql://u:p@db/maity", "mysql+pymysql://u:p@db/maity"),
        ("mariadb://u:p@db/maity", "mariadb+pymysql://u:p@db/maity"),
        ("postgresql+psycopg://u@db/m", "postgresql+psycopg://u@db/m"),
        ("sqlite:///hub.db", "sqlite:///hub.db"),
    ],
)
def test_database_url_gets_the_shipped_driver(url: str, expected: str) -> None:
    assert normalize_database_url(url) == expected


def test_bind_parsing() -> None:
    assert parse_bind("0.0.0.0:9000") == ("0.0.0.0", 9000)
    assert parse_bind("[::1]:8080") == ("::1", 8080)
    with pytest.raises(ConfigError):
        parse_bind("8080")


@pytest.mark.parametrize(
    ("bind", "public_url", "guessed"),
    [
        ("127.0.0.1:8080", "http://127.0.0.1:8080", False),
        ("[::1]:8080", "http://[::1]:8080", False),
        ("0.0.0.0:8080", "http://localhost:8080", True),
        ("[::]:9000", "http://localhost:9000", True),
        ("hub.internal:80", "http://hub.internal:80", False),
    ],
)
def test_public_url_derived_from_the_bind(bind: str, public_url: str, guessed: bool) -> None:
    settings = Settings.from_env({"MAITY_BIND": bind})
    assert (settings.public_url, settings.public_url_guessed) == (public_url, guessed)


def test_an_explicit_public_url_is_never_a_guess() -> None:
    settings = Settings.from_env(
        {"MAITY_BIND": "0.0.0.0:8080", "MAITY_PUBLIC_URL": "https://hub.example"}
    )
    assert (settings.public_url, settings.public_url_guessed) == ("https://hub.example", False)


@pytest.mark.wheel
def test_the_dashboard_default_is_the_checkouts_or_the_packages() -> None:
    web_dir = Settings.from_env({}).web_dir
    if Path(config.__file__).resolve().parent.parent.name == "src":
        assert web_dir == Path(__file__).resolve().parents[2] / "web"
    else:  # an installed wheel carries the dashboard itself
        assert web_dir == Path(config.__file__).resolve().parent / "web"
    assert web_dir is not None and (web_dir / "index.html").is_file()


def test_redaction_masks_the_password() -> None:
    url = normalize_database_url("postgresql://maity:pw@db/maity")
    assert redact_database_url(url) == "postgresql+psycopg://maity:***@db/maity"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://maity@db/maity?password=s3cret-q",
        "postgresql://maity@db/maity?PASSWORD=s3cret-q",
        "postgresql://maity@db/maity?pass%77ord=s3cret-q",
        "postgresql://maity@db/maity?sslmode=require&sslpassword=s3cret-q",
        "postgresql://maity@db/maity?passfile=/run/s3cret-q",
        "mariadb://maity@db/maity?passwd=s3cret-q",
        "mariadb://maity@db/maity?password=s3cret-q&password=s3cret-q",
        "postgresql://maity:pw@db/maity?options=-c%20password%3Ds3cret-q",
    ],
)
def test_redaction_leaves_the_query_string_out(url: str) -> None:
    """The drivers take a password in the query string too, under several names and in
    percent-encoded forms, and any other key can carry a secret; the redaction shows none of the
    query, only that there was one."""
    shown = redact_database_url(normalize_database_url(url))
    assert shown.endswith("@db/maity?***"), shown
    assert "s3cret" not in shown and "pass" not in shown.lower()


def test_redaction_of_a_url_without_a_query_adds_no_mark() -> None:
    assert redact_database_url("sqlite:///maity-hub.db") == "sqlite:///maity-hub.db"


def test_public_url_loses_its_trailing_slash() -> None:
    assert Settings.from_env({"MAITY_PUBLIC_URL": "https://hub.example/"}).public_url == (
        "https://hub.example"
    )


def test_an_installed_package_serves_the_dashboard_it_carries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package = tmp_path / "site-packages" / "maity_hub"
    package.mkdir(parents=True)
    monkeypatch.setattr(config, "__file__", str(package / "config.py"))
    assert config.checkout_web_dir() is None  # a package without the dashboard: API only
    (package / "web").mkdir()
    (package / "web" / "index.html").write_text("<!doctype html>")
    assert config.checkout_web_dir() == package / "web"


@pytest.mark.wheel
def test_the_wheel_carries_the_dashboard_from_web() -> None:
    import ast

    hub = Path(__file__).resolve().parents[1]
    tree = ast.parse((hub / "hatch_build.py").read_text())
    (bundled,) = (
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "BUNDLED"
    )
    web = {k: v for k, v in bundled.items() if v.startswith("maity_hub/web")}
    assert "maity_hub/web/index.html" in web.values()
    for source in web:
        assert (hub.parent / source).exists(), source
        assert not {"fixtures", "tools", "context"} & set(Path(source).parts)
