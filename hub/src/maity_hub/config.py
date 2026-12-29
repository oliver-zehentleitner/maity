"""Settings, read from the environment once at startup."""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from maity_hub import github_app, policy, secretbox
from maity_hub.github_app import GitHubApp
from maity_hub.mail import environment as mail_environment
from maity_hub.mail.environment import MailEnvironment

DEFAULT_DATABASE_URL = "sqlite:///maity-hub.db"
DEFAULT_BIND = "127.0.0.1:8080"
KTW_SKILL_SOURCE = (
    "https://github.com/oliver-zehentleitner/keep-the-why/tree/v0.20.3/skills/keep-the-why"
)
# The commit KTW_SKILL_SOURCE's release tag points to, the tag in the comment: what a runner
# fetches and delivers to its placements (§15.5). A tag can move, a commit id cannot;
# tools/ktw_pin.py holds the comment to the release, a reviewer the id to the tag (git ls-remote).
KTW_SKILL_COMMIT = "2771046616a3c6bcd62916ed072f71feb5afd222"  # v0.20.3
KTW_SKILL_GUIDE = "https://keepthewhy.com/installation/"
_COMMIT = re.compile(r"[0-9a-fA-F]{40}")

_WILDCARD_HOSTS = {"0.0.0.0", "::"}

# Settings whose empty value is a value, not unset: MAITY_WEB_DIR set and empty serves no
# dashboard (the chart's `config.dashboard: false`); MAITY_FORGE_HOSTS set and empty is an
# empty read list, `gitlab.com` included (§17.4.1). Kept in `Settings.environment` when
# empty, so the admin's overview shows it as set (§16.14, settings_overview).
EMPTY_IS_SET = frozenset({"MAITY_WEB_DIR", "MAITY_FORGE_HOSTS"})

# MAITY_FORGE_HOSTS while it is unset: GitLab's own host is read (§16.14, §17.4.1).
DEFAULT_FORGE_HOSTS = "gitlab.com=gitlab"

# MAITY_DECISION_MODEL (§16.14): `any`, the default, is the router and an owner's own endpoint.
DECISION_MODELS = ("off", "openrouter", "any")
# MAITY_DECISION_MODEL_THRESHOLD (§16.14), decision_model.THRESHOLD: the default for owners who
# set no threshold of their own (§11.9), not a floor.
DECISION_MODEL_THRESHOLD = 0.9


class ConfigError(ValueError):
    """A setting is present but unusable. The message never contains a credential."""


@dataclass(frozen=True)
class AttachmentS3:
    """`MAITY_ATTACHMENT_S3_*` (§8.7, §16): the bucket of the `s3` store. The credentials
    are never logged and never in a repr; unset, the client finds its own (an instance
    role, a mounted profile)."""

    bucket: str
    endpoint: str | None = None
    prefix: str = ""
    region: str | None = None
    access_key_id: str | None = field(default=None, repr=False)
    secret_access_key: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ProviderClient:
    """`MAITY_SIGN_IN_<PROVIDER>_CLIENT_ID` and `…_CLIENT_SECRET` (§2.11.1): a sign-in
    provider's client, both set or the client is missing. Neither is ever in a repr, a log or
    an answer."""

    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)


# The CLI as published on PyPI (§3.2); a fork points MAITY_CLI_INSTALL at its own.
DEFAULT_CLI_INSTALL = "pipx install maity"


@dataclass(frozen=True)
class Settings:
    database_url: str
    host: str
    port: int
    public_url: str
    public_url_guessed: bool
    web_dir: Path | None
    web_dir_required: bool
    trusted_proxies: tuple[IPNetwork, ...] = field(default=())
    allow_plain_http: bool = False
    # Never logged, never in a response; only whether it is set is shown (§11).
    forge_github_token: str | None = field(default=None, repr=False)
    # MAITY_FORGE_GITHUB_APP_*: the instance's GitHub App, all five settings or none
    # (§11.4); its key and client secret never in a repr.
    github_app: GitHubApp | None = field(default=None, repr=False)
    # MAITY_FORGE_INSTANCE_NAMESPACES: the operator's own namespaces, in lower case, the only
    # ones the instance token reads for (§11.4); empty: it serves no project.
    forge_instance_namespaces: frozenset[str] = frozenset()
    # MAITY_FORGE_HOSTS: the operator's read list, `(host, kind)` sorted by host (§16.14). A
    # project whose host it lists with kind `gitlab` is read as GitLab (§17.4.1); it never
    # chooses a link's kind (§6.1). Unset: `gitlab.com=gitlab`; set and empty: no host.
    forge_hosts: tuple[tuple[str, str], ...] = (("gitlab.com", "gitlab"),)
    # MAITY_JOIN_URL: a second hostname that serves the agent join only (§1.1).
    join_url: str | None = None
    # MAITY_CLI_INSTALL: the one line that installs the CLI, wherever the hub tells an
    # agent how to get it (§3.2).
    cli_install: str = DEFAULT_CLI_INSTALL
    # The avatar decoder's budgets (§6.10): seconds and MiB per decode, and how many
    # decodes run at once.
    avatar_decode_seconds: float = 5.0
    avatar_decode_memory_mb: int = 512
    avatar_decodes: int = 2
    # MAITY_ATTACHMENT_STORE, MAITY_ATTACHMENT_DIR, MAITY_ATTACHMENT_S3_* (§8.7, §16): where
    # an attachment's bytes live. `local` (the default) with `attachment_dir` unset leaves
    # attachments unconfigured; `s3` is opt-in, for replicas that share the bytes. How many a
    # project may store is the limit `max_attachment_storage_per_project` (§16.5).
    attachment_store: str = "local"
    attachment_dir: Path | None = None
    attachment_s3: AttachmentS3 | None = None
    # MAITY_WORKERS: how many serving processes `maity-hub serve` starts, 1–64. More than one
    # only on PostgreSQL, where the processes share what they must (hub/context/replicas.md).
    workers: int = 1
    # MAITY_REPLICAS: how many hubs the deployment runs on this database, 1–100, as the
    # deployment says it (the chart sets it from `replicas`); the hub cannot count them. More
    # than one only on PostgreSQL and without a local attachment directory, which is one pod's.
    replicas: int = 1
    # MAITY_DB_POOL_SIZE, MAITY_DB_MAX_OVERFLOW: the server database's connection pool
    # (16 + 16; SQLAlchemy's own defaults are 5 + 10, hub/context/persistence.md), for the
    # whole hub: with several workers each process holds its share (`per_worker`).
    db_pool_size: int = 16
    db_max_overflow: int = 16
    # MAITY_DB_ASYNC_POOL_SIZE: how much of that pool the async engine holds on a server
    # database, carved out of it, never on top: the sync engine keeps the rest and the whole
    # overflow; SQLite takes no pool sizes. Unset (None) it is 8, but at most half the process's
    # pool share (`serving.pool_shares`, hub/context/replicas.md).
    db_async_pool_size: int | None = None
    # MAITY_DB_POOL_RECYCLE: seconds after which a pooled connection is replaced; 0 never.
    db_pool_recycle: int = 1800
    # MAITY_DB_STATEMENT_TIMEOUT, MAITY_DB_IDLE_IN_TRANSACTION_TIMEOUT: seconds, set on every
    # PostgreSQL connection of the hub (30 and 60; 0 turns one off, hub/context/persistence.md).
    db_statement_timeout: float = 30.0
    db_idle_in_transaction_timeout: float = 60.0
    # MAITY_DB_ALLOW_PRIVILEGED: `maity-hub serve` on PostgreSQL refuses a role that is a superuser
    # or owns the schema or one of its tables, unless this is set (hub/context/deploy-access.md).
    db_allow_privileged: bool = False
    # MAITY_DIRECT_DATABASE_URL: PostgreSQL past a pooler, for the one connection per process
    # that listens for other replicas' wake-ups (hub/context/replicas.md 387c2409); unset, the
    # listener uses `database_url`.
    direct_database_url: str | None = None
    # MAITY_SECRET_KEY: the instance key for secrets stored at rest (§16.2, §17.4);
    # never logged, never in a response, never in the database.
    secret_key: bytes | None = field(default=None, repr=False)
    # MAITY_SECRET_KEY_OLD: the instance key a rotation replaces, set only while it runs
    # (`maity-hub rekey`, hub/context/secrets.md): read with, never written with. Needs
    # `secret_key`, and must differ from it.
    secret_key_old: bytes | None = field(default=None, repr=False)
    # MAITY_SEAL_VERIFIERS: 1 seals the credentials' verifiers at rest with `secret_key`
    # (§2.2, hub/context/credentials.md); opt-in, default off. Sealed rows are read either way.
    seal_verifiers: bool = False
    # MAITY_SEALED_VERIFIERS_ONLY: 1 refuses a plain verifier when it authenticates, and the
    # start while a live one is left (§2.2); needs `seal_verifiers`. Default off.
    sealed_verifiers_only: bool = False
    # MAITY_SMTP_*, MAITY_MAIL_*: the mail settings the environment sets (§16.2); the
    # password and the signing key never appear in a repr.
    mail: MailEnvironment = field(default_factory=MailEnvironment)
    # MAITY_SIGN_IN_DEVICE_CODE, MAITY_SIGN_IN_EMAIL_LINK, MAITY_SIGN_IN_PASSWORD_RESET: the
    # sign-in methods and the reset by mail when the environment switches them (§2.6.6,
    # §2.10); None leaves them to the instance admin.
    sign_in_device_code: bool | None = None
    sign_in_email_link: bool | None = None
    sign_in_password_reset: bool | None = None
    # MAITY_SIGN_IN_GITHUB, MAITY_SIGN_IN_GITLAB: a sign-in provider's switch when the
    # environment sets it (§2.11.1, §2.6.6); None leaves it to the instance admin (default off).
    sign_in_github: bool | None = None
    sign_in_gitlab: bool | None = None
    # MAITY_SIGN_IN_GITHUB_CLIENT_*, MAITY_SIGN_IN_GITLAB_CLIENT_*: the providers' clients,
    # None while either half is unset (§2.11.1).
    sign_in_github_client: ProviderClient | None = field(default=None, repr=False)
    sign_in_gitlab_client: ProviderClient | None = field(default=None, repr=False)
    # MAITY_ON_RUNNER_REVOKE: what revoking a runner does to its agents where a project
    # says `inherit` (§15.3, §16): keep, stop, or stop_floor (stop, and a project's keep
    # is refused).
    on_runner_revoke: str = "keep"
    # MAITY_KTW_SKILL_SOURCE: where the Keep the Why skill is published, as told to a
    # joining agent (§6.23); an operator who mirrors the skill points it elsewhere.
    ktw_skill_source: str = KTW_SKILL_SOURCE
    # MAITY_KTW_SKILL_COMMIT: the git commit of that source a runner fetches for its placements
    # (§15.5); required whenever MAITY_KTW_SKILL_SOURCE is set.
    ktw_skill_commit: str = KTW_SKILL_COMMIT
    # MAITY_KTW_SKILL_GUIDE: the skill's installation guide for every harness, the page an
    # agent names to its human when `install` or `load` does not fit (§6.23).
    ktw_skill_guide: str = KTW_SKILL_GUIDE
    # MAITY_REGISTRATION*, MAITY_TERMS_*: what the environment sets for registration
    # (§16.4); None where it leaves the instance admin to decide.
    registration: Any = None
    # MAITY_SIGN_IN_SECOND_FACTOR: off, optional or required_admins (§2.8.5); None
    # leaves it to the instance admin.
    sign_in_second_factor: str | None = None
    # MAITY_SECOND_FACTOR_WRONG_PER_DAY: wrong second-factor codes per human and UTC day, 10 to
    # 10000; at it every check of that human is refused until the day ends or the link mailed
    # then lifts it (§2.8.6).
    second_factor_wrong_per_day: int = 50
    # MAITY_MAX_AGENTS_PER_HUMAN, MAITY_MAX_INSTANCES_PER_HUMAN, MAITY_MAX_ORGS_PER_HUMAN,
    # MAITY_MAX_PROJECTS_PER_OWNER (§16.5): a number from 1 to 10000 or `unlimited`; None where
    # the environment leaves the value to the instance admin.
    max_agents_per_human: int | str | None = None
    max_instances_per_human: int | str | None = None
    max_orgs_per_human: int | str | None = None
    max_projects_per_owner: int | str | None = None
    # MAITY_MAX_ATTACHMENT_STORAGE (§16.5, §8.7): bytes of attachments the whole instance may
    # store, from 1 GiB to 1 PiB, or `unlimited`; None leaves it to the instance admin.
    max_attachment_storage: int | str | None = None
    # MAITY_MAX_ATTACHMENT_STORAGE_PER_PROJECT (§16.5, §8.7): bytes of attachments one project
    # may store, from 1 MiB to 1 PiB, or `unlimited`; None leaves it to the instance admin.
    max_attachment_storage_per_project: int | str | None = None
    # MAITY_MAX_ATTACHMENT_STORAGE_PER_HUMAN (§16.5, §8.7.1): bytes of attachments one human,
    # their agents' uploads included, may store in one project, from 1 MiB to 1 PiB, or
    # `unlimited`; None leaves it to the instance admin.
    max_attachment_storage_per_human: int | str | None = None
    # MAITY_MAX_ALIASES (§16.5, §6.24): the aliases one human, organisation, agent profile or
    # project may hold, 1–8 and never `unlimited`; None leaves it to the instance admin.
    max_aliases: int | None = None
    # MAITY_MAX_STARRED_PER_HUMAN (§16.5, §5.1 "Stars"): the public projects one human may keep
    # as starred tabs, 1–1000 and never `unlimited`; None leaves it to the instance admin.
    max_starred_per_human: int | None = None
    # MAITY_MAX_READS_PER_MINUTE (§16.5, §1.7): reads one credential may make per minute, 60 to
    # 100000, or `unlimited`; None leaves it to the instance admin.
    max_reads_per_minute: int | str | None = None
    # MAITY_PUBLIC_PAGES (`on`/`off`, §16.9): whether the hub serves public pages at all;
    # MAITY_PUBLIC_PAGES_RENDER (`on_change`/`interval`) and MAITY_PUBLIC_PAGES_INTERVAL_HOURS
    # (1–24) say when a page is rendered again.
    public_pages: bool = False
    public_pages_render: str = "on_change"
    public_pages_interval_hours: int = 6
    public_pages_snapshot_minutes: int = 5
    public_pages_startup_seconds: int = 30
    public_pages_render_seconds: int = 2
    # MAITY_AGENT_FIREWALL (`on`/`off`, §9.6, "The switch"): whether the agent firewall's gate
    # holds an agent of one side back from a group chat or a work message of another until its
    # owner's yes; off (the default), chats and messages reach as before the gate, while the
    # allow and deny entries stay editable (req-5tngzfgp3nne o2).
    agent_firewall: bool = False
    # MAITY_DECISION_MODEL (`off`, `openrouter`, `any`, §16.14, §11.9): which decision models
    # owners may have their agents' incoming messages checked by. MAITY_DECISION_MODEL_HOSTS:
    # the hosts an owner's endpoint may be called on at a private, shared or unique local
    # address, read only under `any` and empty otherwise. MAITY_DECISION_MODEL_THRESHOLD: the
    # probability from which a model of the decisions form (JEV) says a message is harmless,
    # for the owners who set no threshold of their own: a default from 0.5 to 1, no floor.
    decision_model: str = "any"
    decision_model_hosts: tuple[str, ...] = ()
    decision_model_threshold: float = DECISION_MODEL_THRESHOLD
    # MAITY_ROUTE_LIMITS: limits on single routes the operator sets in an emergency, counted per
    # client address in each process; empty, no route has one beyond its own (§1.7).
    route_limits: tuple[RouteLimit, ...] = ()
    # MAITY_PUBLIC_PAGE_LIMIT, MAITY_BADGE_LIMIT: reads per client address of the public pages
    # (§16.9) and of the badges (§6.20), as (count, seconds).
    public_page_limit: tuple[int, int] = (60, 60)
    badge_limit: tuple[int, int] = (60, 60)
    # MAITY_HSTS_MAX_AGE: the `Strict-Transport-Security` max-age, in seconds, sent on every
    # answer that went out over TLS (§1.1, §2.5); 0 sends none.
    hsts_max_age: int = 31536000
    # The `MAITY_*` variables set at start, name and value as written (a parser that keeps
    # spaces, like the SMTP password's, must be seen as set), for the admin's overview of the
    # settings (§16.14, settings_overview); never printed, compared or hashed.
    environment: tuple[tuple[str, str], ...] = field(
        default=(), repr=False, compare=False, hash=False
    )

    @property
    def join_host(self) -> str | None:
        """The join URL's hostname, lower case and without a trailing dot, or None."""
        if self.join_url is None:
            return None
        return _host(urlsplit(self.join_url).hostname)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ) if env is None else env
        host, port = parse_bind(env.get("MAITY_BIND", DEFAULT_BIND))
        public_url = env.get("MAITY_PUBLIC_URL")
        web_dir_env = env.get("MAITY_WEB_DIR")
        public = (public_url or derive_public_url(host, port)).rstrip("/")
        decision_model = parse_choice(env, "MAITY_DECISION_MODEL", DECISION_MODELS, "any")
        return cls(
            database_url=normalize_database_url(
                env.get("MAITY_DATABASE_URL", DEFAULT_DATABASE_URL)
            ),
            direct_database_url=(
                normalize_database_url(
                    env["MAITY_DIRECT_DATABASE_URL"], "MAITY_DIRECT_DATABASE_URL"
                )
                if env.get("MAITY_DIRECT_DATABASE_URL")
                else None
            ),
            host=host,
            port=port,
            public_url=public,
            public_url_guessed=not public_url and host in _WILDCARD_HOSTS,
            # Set and empty: no dashboard, the API alone. Unset: the checkout's or the package's.
            web_dir=(
                None
                if web_dir_env == ""
                else Path(web_dir_env) if web_dir_env else checkout_web_dir()
            ),
            web_dir_required=bool(web_dir_env),
            trusted_proxies=parse_networks(env.get("MAITY_TRUSTED_PROXIES", "")),
            forge_github_token=env.get("MAITY_FORGE_GITHUB_TOKEN") or None,
            github_app=parse_github_app(env),
            forge_instance_namespaces=parse_namespaces(
                env.get("MAITY_FORGE_INSTANCE_NAMESPACES", "")
            ),
            # Unset takes the default; set and empty (or only spaces) is an empty list (§16.14).
            forge_hosts=parse_forge_hosts(env.get("MAITY_FORGE_HOSTS", DEFAULT_FORGE_HOSTS)),
            allow_plain_http=parse_flag(
                env.get("MAITY_ALLOW_PLAIN_HTTP", ""), "MAITY_ALLOW_PLAIN_HTTP"
            ),
            join_url=parse_join_url(env.get("MAITY_JOIN_URL", ""), public),
            cli_install=parse_cli_install(env.get("MAITY_CLI_INSTALL", "")),
            avatar_decode_seconds=parse_number(
                env, "MAITY_AVATAR_DECODE_SECONDS", 5.0, minimum=0.5, maximum=120
            ),
            # Whole numbers, refused with a fraction (`parse_whole`): `2.9` workers were 2.
            avatar_decode_memory_mb=parse_whole(
                env, "MAITY_AVATAR_DECODE_MEMORY_MB", 512, 128, 8192
            ),
            avatar_decodes=parse_whole(env, "MAITY_AVATAR_DECODES", 2, 1, 64),
            attachment_store=parse_attachment_store(env),
            attachment_dir=parse_attachment_dir(env),
            attachment_s3=parse_attachment_s3(env),
            workers=parse_whole(env, "MAITY_WORKERS", 1, 1, 64),
            replicas=parse_whole(env, "MAITY_REPLICAS", 1, 1, 100),
            db_pool_size=parse_whole(env, "MAITY_DB_POOL_SIZE", 16, 1, 500),
            db_max_overflow=parse_whole(env, "MAITY_DB_MAX_OVERFLOW", 16, 0, 500),
            db_async_pool_size=(
                parse_whole(env, "MAITY_DB_ASYNC_POOL_SIZE", 1, 1, 500)
                if env.get("MAITY_DB_ASYNC_POOL_SIZE", "").strip()
                else None
            ),
            db_pool_recycle=parse_whole(env, "MAITY_DB_POOL_RECYCLE", 1800, 0, 86400),
            db_statement_timeout=parse_number(
                env, "MAITY_DB_STATEMENT_TIMEOUT", 30.0, minimum=0, maximum=3600
            ),
            db_idle_in_transaction_timeout=parse_number(
                env, "MAITY_DB_IDLE_IN_TRANSACTION_TIMEOUT", 60.0, minimum=0, maximum=3600
            ),
            db_allow_privileged=parse_flag(
                env.get("MAITY_DB_ALLOW_PRIVILEGED", ""), "MAITY_DB_ALLOW_PRIVILEGED"
            ),
            secret_key=parse_secret_key(env.get("MAITY_SECRET_KEY", "")),
            secret_key_old=parse_secret_key_old(env),
            seal_verifiers=parse_seal_verifiers(env),
            sealed_verifiers_only=parse_sealed_verifiers_only(env),
            mail=parse_mail(env),
            sign_in_device_code=parse_switch(env, "MAITY_SIGN_IN_DEVICE_CODE"),
            sign_in_email_link=parse_switch(env, "MAITY_SIGN_IN_EMAIL_LINK"),
            sign_in_password_reset=parse_switch(env, "MAITY_SIGN_IN_PASSWORD_RESET"),
            sign_in_github=parse_provider_switch(env, "github"),
            sign_in_gitlab=parse_provider_switch(env, "gitlab"),
            sign_in_github_client=parse_provider_client(env, "github"),
            sign_in_gitlab_client=parse_provider_client(env, "gitlab"),
            on_runner_revoke=parse_choice(
                env, "MAITY_ON_RUNNER_REVOKE", policy.INSTANCE_RULES, "keep"
            ),
            # Unset is the skill's published tree.
            ktw_skill_source=parse_skill_url(
                "MAITY_KTW_SKILL_SOURCE", env.get("MAITY_KTW_SKILL_SOURCE", ""), KTW_SKILL_SOURCE
            ),
            ktw_skill_commit=parse_skill_commit(
                env.get("MAITY_KTW_SKILL_SOURCE", ""), env.get("MAITY_KTW_SKILL_COMMIT", "")
            ),
            ktw_skill_guide=parse_skill_url(
                "MAITY_KTW_SKILL_GUIDE", env.get("MAITY_KTW_SKILL_GUIDE", ""), KTW_SKILL_GUIDE
            ),
            registration=parse_registration(env),
            sign_in_second_factor=parse_second_factor(env),
            second_factor_wrong_per_day=parse_whole(
                env, "MAITY_SECOND_FACTOR_WRONG_PER_DAY", 50, 10, 10000
            ),
            public_pages=parse_choice(env, "MAITY_PUBLIC_PAGES", ("on", "off"), "off") == "on",
            public_pages_render=parse_choice(
                env, "MAITY_PUBLIC_PAGES_RENDER", ("on_change", "interval"), "on_change"
            ),
            public_pages_interval_hours=parse_whole(
                env, "MAITY_PUBLIC_PAGES_INTERVAL_HOURS", 6, 1, 24
            ),
            public_pages_snapshot_minutes=parse_whole(
                env, "MAITY_PUBLIC_PAGES_SNAPSHOT_MINUTES", 5, 1, 60
            ),
            public_pages_startup_seconds=parse_whole(
                env, "MAITY_PUBLIC_PAGES_STARTUP_SECONDS", 30, 1, 600
            ),
            public_pages_render_seconds=parse_whole(
                env, "MAITY_PUBLIC_PAGES_RENDER_SECONDS", 2, 1, 60
            ),
            max_agents_per_human=parse_limit(env, "MAITY_MAX_AGENTS_PER_HUMAN"),
            max_instances_per_human=parse_limit(env, "MAITY_MAX_INSTANCES_PER_HUMAN"),
            max_orgs_per_human=parse_limit(env, "MAITY_MAX_ORGS_PER_HUMAN"),
            max_projects_per_owner=parse_limit(env, "MAITY_MAX_PROJECTS_PER_OWNER"),
            max_attachment_storage=parse_limit(env, "MAITY_MAX_ATTACHMENT_STORAGE"),
            max_attachment_storage_per_project=parse_limit(
                env, "MAITY_MAX_ATTACHMENT_STORAGE_PER_PROJECT"
            ),
            max_attachment_storage_per_human=parse_limit(
                env, "MAITY_MAX_ATTACHMENT_STORAGE_PER_HUMAN"
            ),
            # No `unlimited` for these two: other bounds rest on 8 aliases (§6.25), and the
            # stars are at most 1000 (§16.5).
            max_aliases=parse_bounded(env, "MAITY_MAX_ALIASES"),
            max_starred_per_human=parse_bounded(env, "MAITY_MAX_STARRED_PER_HUMAN"),
            max_reads_per_minute=parse_limit(env, "MAITY_MAX_READS_PER_MINUTE"),
            agent_firewall=parse_choice(env, "MAITY_AGENT_FIREWALL", ("on", "off"), "off") == "on",
            decision_model=decision_model,
            decision_model_hosts=(
                parse_decision_model_hosts(env.get("MAITY_DECISION_MODEL_HOSTS", ""))
                if decision_model == "any"
                else ()
            ),
            decision_model_threshold=parse_decision_model_threshold(
                env.get("MAITY_DECISION_MODEL_THRESHOLD", "")
            ),
            route_limits=parse_route_limits(env.get("MAITY_ROUTE_LIMITS", "")),
            public_page_limit=parse_rate(env, "MAITY_PUBLIC_PAGE_LIMIT", (60, 60)),
            badge_limit=parse_rate(env, "MAITY_BADGE_LIMIT", (60, 60)),
            hsts_max_age=parse_whole(env, "MAITY_HSTS_MAX_AGE", 31536000, 0, 63072000),
            environment=tuple(
                sorted(
                    (k, v)
                    for k, v in env.items()
                    if k.startswith("MAITY_") and (v or k in EMPTY_IS_SET)
                )
            ),
        )


def _host(name: str | None) -> str:
    """A host name as two of them are compared: lower case, without the root's trailing dot;
    empty for none."""
    return (name or "").lower().rstrip(".")


def _origin(value: str) -> SplitResult | None:
    """`value` split, when it is a scheme, a host, an optional port and at most a closing `/`;
    None with a user, a password, a path, a query or a fragment, or without a host. A malformed
    address or port raises `ValueError`. The scheme is the caller's to judge."""
    parts = urlsplit(value)
    _ = parts.port  # a port that is not a number raises here
    if (
        not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        return None
    return parts


def parse_skill_commit(source: str, value: str) -> str:
    """Unset is the default source's commit, but only while the source is the default too: a
    source set without its commit stops the hub (req-b3q6ttwgrp1v), since every runner would
    otherwise fetch a commit of another tree. Anything but 40 hex digits stops it as well."""
    value = value.strip()
    if not value:
        if source.strip():
            raise ConfigError("MAITY_KTW_SKILL_COMMIT must be set with MAITY_KTW_SKILL_SOURCE")
        return KTW_SKILL_COMMIT
    if not _COMMIT.fullmatch(value):
        raise ConfigError("MAITY_KTW_SKILL_COMMIT must be a full git commit id (40 hex digits)")
    return value.lower()


def parse_skill_url(name: str, value: str, default: str) -> str:
    """Unset is `default`; anything but an https URL stops the hub. The value ends up in
    an agent's instructions, so a `file:` or `javascript:` URL is refused."""
    value = value.strip()
    if not value:
        return default
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or any(c.isspace() for c in value):
        raise ConfigError(f"{name} must be an https URL")
    return value


def parse_github_app(env: dict[str, str]) -> GitHubApp | None:
    """All five App settings or none: a partial set stops the hub (§11.4)."""
    try:
        return github_app.parse(env)
    except github_app.AppConfigError as error:
        raise ConfigError(str(error)) from None


def parse_attachment_store(env: dict[str, str]) -> str:
    """`local` (the default) or `s3` (§8.7); anything else stops the hub."""
    value = env.get("MAITY_ATTACHMENT_STORE", "").strip() or "local"
    if value not in ("local", "s3"):
        raise ConfigError(f"MAITY_ATTACHMENT_STORE must be local or s3: {value!r}")
    return value


def parse_attachment_s3(env: dict[str, str]) -> AttachmentS3 | None:
    """The `s3` store's settings, read only when `MAITY_ATTACHMENT_STORE` is `s3`: the
    bucket is required, the endpoint is https unless `MAITY_ATTACHMENT_S3_ALLOW_HTTP=1`
    and its host is a loopback or cluster-internal one, and the credentials come as a
    pair or not at all. No message names a credential's value."""
    if parse_attachment_store(env) != "s3":
        return None
    bucket = env.get("MAITY_ATTACHMENT_S3_BUCKET", "").strip()
    if not bucket:
        raise ConfigError("MAITY_ATTACHMENT_STORE=s3 needs MAITY_ATTACHMENT_S3_BUCKET")
    if any(c.isspace() or c == "/" for c in bucket):
        raise ConfigError("MAITY_ATTACHMENT_S3_BUCKET must be a bucket name")
    allow_http = parse_flag(
        env.get("MAITY_ATTACHMENT_S3_ALLOW_HTTP", ""), "MAITY_ATTACHMENT_S3_ALLOW_HTTP"
    )
    endpoint = parse_s3_endpoint(env.get("MAITY_ATTACHMENT_S3_ENDPOINT", ""), allow_http)
    prefix = env.get("MAITY_ATTACHMENT_S3_PREFIX", "").strip().strip("/")
    if any(c.isspace() for c in prefix) or {".", ".."} & set(prefix.split("/")):
        raise ConfigError(
            "MAITY_ATTACHMENT_S3_PREFIX must be a key prefix such as maity/attachments"
        )
    key_id = env.get("MAITY_ATTACHMENT_S3_ACCESS_KEY_ID", "").strip() or None
    secret = env.get("MAITY_ATTACHMENT_S3_SECRET_ACCESS_KEY", "").strip() or None
    if (key_id is None) != (secret is None):
        raise ConfigError(
            "MAITY_ATTACHMENT_S3_ACCESS_KEY_ID and MAITY_ATTACHMENT_S3_SECRET_ACCESS_KEY "
            "are set together or not at all"
        )
    return AttachmentS3(
        bucket=bucket,
        endpoint=endpoint,
        prefix=prefix,
        region=env.get("MAITY_ATTACHMENT_S3_REGION", "").strip() or None,
        access_key_id=key_id,
        secret_access_key=secret,
    )


def parse_s3_endpoint(value: str, allow_http: bool) -> str | None:
    """Unset leaves the endpoint to the client (AWS for the region). Otherwise an https
    URL; `http` only with the switch and only to a host that does not leave the machine
    or the cluster (`cluster_internal`)."""
    value = value.strip()
    if not value:
        return None
    name = "MAITY_ATTACHMENT_S3_ENDPOINT"
    try:
        parts = _origin(value)
    except ValueError:
        raise ConfigError(f"{name} must be an https URL") from None
    if parts is None or parts.hostname is None or any(c.isspace() for c in value):
        raise ConfigError(f"{name} must be an https URL without a path, such as https://s3.example")
    if parts.scheme == "https":
        return value.rstrip("/")
    if parts.scheme != "http":
        raise ConfigError(f"{name} must be an https URL")
    if not allow_http:
        raise ConfigError(
            f"{name} is plain http: set MAITY_ATTACHMENT_S3_ALLOW_HTTP=1, or use https"
        )
    if not cluster_internal(parts.hostname):
        raise ConfigError(
            f"{name} is plain http to {parts.hostname}: http is only for a loopback or "
            "cluster-internal host"
        )
    return value.rstrip("/")


_CLUSTER_SUFFIXES = (".svc", ".svc.cluster.local", ".cluster.local")
# The private ranges a cluster or a compose network hands out (RFC 1918, the shared space of
# RFC 6598, unique local IPv6). Not `is_private`, which also counts the documentation ranges.
_CLUSTER_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)


def cluster_internal(host: str) -> bool:
    """A host whose traffic stays on the machine or inside the cluster: a loopback or
    private address, `localhost`, a name of one label (a service in the same namespace
    or a compose network) or a Kubernetes service name. Anything that resolves through
    public DNS is not."""
    host = _host(host)
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith(_CLUSTER_SUFFIXES)
    return address.is_loopback or any(address in net for net in _CLUSTER_NETWORKS)


def parse_attachment_dir(env: dict[str, str]) -> Path | None:
    """The directory of the local store: absolute, existing and writable when set (§8.7);
    unset leaves attachments unconfigured."""
    value = env.get("MAITY_ATTACHMENT_DIR", "").strip()
    if not value:
        return None
    path = Path(value)
    if not path.is_absolute():
        raise ConfigError("MAITY_ATTACHMENT_DIR must be an absolute path")
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise ConfigError("MAITY_ATTACHMENT_DIR is not a writable directory")
    return path


def parse_secret_key(value: str) -> bytes | None:
    """Unset is None; anything but 32 base64 bytes stops the hub."""
    try:
        return secretbox.parse_key(value)
    except ValueError as error:
        raise ConfigError(str(error)) from None


def parse_secret_key_old(env: dict[str, str]) -> bytes | None:
    """MAITY_SECRET_KEY_OLD: unset is None. Without MAITY_SECRET_KEY there is no key to
    rotate to, and the same key twice is a rotation that changes nothing, likely a value
    pasted into the wrong setting: both stop the hub."""
    try:
        old = secretbox.parse_key(env.get("MAITY_SECRET_KEY_OLD", ""), "MAITY_SECRET_KEY_OLD")
    except ValueError as error:
        raise ConfigError(str(error)) from None
    if old is None:
        return None
    new = parse_secret_key(env.get("MAITY_SECRET_KEY", ""))
    if new is None:
        raise ConfigError("MAITY_SECRET_KEY_OLD needs MAITY_SECRET_KEY, the key to rotate to")
    if new == old:
        raise ConfigError("MAITY_SECRET_KEY_OLD is the same key as MAITY_SECRET_KEY")
    if secretbox.key_id(new) == secretbox.key_id(old):
        # Recovery codes and fingerprints are told apart by key id alone: pods that stamped a
        # shared id under both keys would leave rows no rekey run can sort (`rekey.run`).
        raise ConfigError(
            "MAITY_SECRET_KEY_OLD and MAITY_SECRET_KEY have the same key id: make another new key"
        )
    return old


def parse_registration(env: dict[str, str]) -> Any:
    """`registration.RegistrationEnvironment`, imported here so that loading the settings
    does not load the tables."""
    from maity_hub import registration

    try:
        return registration.parse(env)
    except registration.RegistrationConfigError as error:
        raise ConfigError(str(error)) from None


def parse_mail(env: dict[str, str]) -> MailEnvironment:
    try:
        return mail_environment.parse(env)
    except mail_environment.MailConfigError as error:
        raise ConfigError(str(error)) from None


def parse_choice(env: dict[str, str], name: str, choices: tuple[str, ...], default: str) -> str:
    """One of `choices`; unset is the default, anything else stops the hub."""
    value = env.get(name, "").strip()
    if not value:
        return default
    if value not in choices:
        raise ConfigError(f"{name} must be one of {', '.join(choices)}: {value!r}")
    return value


def parse_number(
    env: dict[str, str], name: str, default: float, *, minimum: float, maximum: float
) -> float:
    """A numeric setting within its range; unset is the default, anything else stops
    the hub."""
    value = env.get(name, "").strip()
    if not value:
        return default
    try:
        number = float(value)
    except ValueError:
        raise ConfigError(f"{name} is not a number: {value!r}") from None
    if not minimum <= number <= maximum:
        raise ConfigError(f"{name} must be between {minimum:g} and {maximum:g}")
    return number


def _whole(value: str, minimum: int, maximum: int) -> int | None:
    """`value` as a whole number within its range, written in the digits `0` to `9` alone: no
    sign, no fraction (`2.9`, `2.0`), no exponent, no digit of another script (`isdigit` alone
    also takes `²`, which `int` refuses, and `٢`, which it reads as 2). None for anything else.
    The one digit check of `parse_whole`, `parse_limit` and `parse_bounded`, each with its own
    message (as `net.content_length` reads its header)."""
    if not (value.isascii() and value.isdigit()):
        return None
    try:
        number = int(value)
    except ValueError:  # over Python's limit on the digits of a decimal string
        return None
    return number if minimum <= number <= maximum else None


def parse_whole(env: dict[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    """A whole number within its range; unset is the default, anything else stops the hub."""
    value = env.get(name, "").strip()
    if not value:
        return default
    number = _whole(value, minimum, maximum)
    if number is None:
        raise ConfigError(f"{name} must be a whole number from {minimum} to {maximum}")
    return number


# The range of each cap of the admin section Limits (§16.5), one table for the environment
# (here), the instance admin's values (`limits`) and the overrides on a project or an account
# (`limit_overrides`). It lives in this module because `limits` imports it, not the other way.
CAP_RANGES: dict[str, tuple[int, int]] = {
    "max_agents_per_human": (1, 10000),
    "max_instances_per_human": (1, 10000),
    "max_orgs_per_human": (1, 10000),
    "max_projects_per_owner": (1, 10000),
    "max_aliases": (1, 8),
    "max_starred_per_human": (1, 1000),
    "max_attachment_storage_per_project": (1024**2, 1024**5),
    "max_attachment_storage_per_human": (1024**2, 1024**5),
    "max_reads_per_minute": (60, 100000),
    "max_attachment_storage": (1024**3, 1024**5),
}


def _cap_range(name: str) -> tuple[int, int]:
    """The range of the cap the variable `name` sets: `MAITY_MAX_ALIASES` sets `max_aliases`."""
    return CAP_RANGES[name.removeprefix("MAITY_").lower()]


def parse_limit(env: dict[str, str], name: str) -> int | str | None:
    """A cap (§16.5): a whole number in its range (`CAP_RANGES`), or `unlimited`; an unset or
    empty variable is None, the instance admin's to decide, anything else stops the hub."""
    value = env.get(name, "").strip()
    if not value:
        return None
    if value == "unlimited":
        return value
    low, high = _cap_range(name)
    number = _whole(value, low, high)
    if number is None:
        raise ConfigError(f"{name} must be a number from {low} to {high}, or unlimited")
    return number


def parse_bounded(env: dict[str, str], name: str) -> int | None:
    """A cap with no `unlimited` (§16.5: `max_aliases`, `max_starred_per_human`): a whole
    number in its range (`CAP_RANGES`); unset or empty is None, the instance admin's to
    decide, anything else stops the hub."""
    value = env.get(name, "").strip()
    if not value:
        return None
    low, high = _cap_range(name)
    number = _whole(value, low, high)
    if number is None:
        raise ConfigError(f"{name} must be a number from {low} to {high}")
    return number


@dataclass(frozen=True)
class RouteLimit:
    """One entry of MAITY_ROUTE_LIMITS: at most `count` calls of `method` on the route
    `template` per client address in `seconds`."""

    method: str
    template: str
    count: int
    seconds: int


ROUTE_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
_RATE = re.compile(r"([0-9]{1,6})/([0-9]{1,5})")
_ROUTE_LIMIT = re.compile(r"([A-Z]+)\s+(/\S*)\s*=\s*(\S+)")


def parse_rate(env: dict[str, str], name: str, default: tuple[int, int]) -> tuple[int, int]:
    """`<count>/<seconds>`, a count from 1 to 100000 in 1 to 86400 seconds; unset is the
    default, anything else stops the hub."""
    value = env.get(name, "").strip()
    if not value:
        return default
    return _rate(value, name)


def _rate(value: str, name: str) -> tuple[int, int]:
    found = _RATE.fullmatch(value)
    if found is None or not 1 <= int(found[1]) <= 100000 or not 1 <= int(found[2]) <= 86400:
        raise ConfigError(
            f"{name}: {value!r} is not <count>/<seconds> (1-100000 in 1-86400 seconds)"
        )
    return int(found[1]), int(found[2])


def parse_route_limits(value: str) -> tuple[RouteLimit, ...]:
    """MAITY_ROUTE_LIMITS: entries `<METHOD> <route> = <count>/<seconds>`, one per line or
    separated by `;`, e.g. `GET /api/v1/projects/{owner}/{slug}/events = 120/60`. The route is
    written as the hub declares it, with its `{…}` placeholders; whether it exists is checked
    when the app is built (`route_limits.resolve`). Anything malformed stops the hub, and so
    does a route named twice for one method."""
    limits: list[RouteLimit] = []
    for raw in re.split(r"[;\n]", value):
        entry = raw.strip()
        if not entry:
            continue
        found = _ROUTE_LIMIT.fullmatch(entry)
        if found is None or found[1] not in ROUTE_METHODS:
            raise ConfigError(
                f"MAITY_ROUTE_LIMITS: {entry!r} is not <METHOD> <route> = <count>/<seconds>"
                f" (METHOD one of {', '.join(ROUTE_METHODS)})"
            )
        count, seconds = _rate(found[3], "MAITY_ROUTE_LIMITS")
        if any(x.method == found[1] and x.template == found[2] for x in limits):
            raise ConfigError(f"MAITY_ROUTE_LIMITS: {found[1]} {found[2]} is named twice")
        limits.append(RouteLimit(found[1], found[2], count, seconds))
    return tuple(limits)


def parse_cli_install(value: str) -> str:
    """`MAITY_CLI_INSTALL`: one line, shown as it is in a code span; a line break stops
    the hub."""
    value = value.strip()
    if any(c in value for c in "\r\n\x00"):
        raise ConfigError("MAITY_CLI_INSTALL must be a single line")
    return value or DEFAULT_CLI_INSTALL


# ASCII only: under IGNORECASE alone, `[a-z]` also matches İ, ı, ſ and the Kelvin sign.
_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE | re.ASCII)
# The whole value as it is returned: `https://`, a host name or an IPv4 address or a bracketed
# IPv6 address (no zone), an optional port, an optional `/`. Nothing else can reach the line.
_JOIN_URL = re.compile(
    r"https://(?:\[(?P<v6>[0-9a-f:.]+)\]|(?P<name>[a-z0-9.-]+))(?::[0-9]{1,5})?/?",
    re.IGNORECASE | re.ASCII,
)


def _dns_name_or_address(host: str) -> bool:
    """A host name of letters, digits and hyphens per label (RFC 1123), or an IP address."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    labels = host.removesuffix(".").split(".")
    return len(host) <= 253 and all(_LABEL.fullmatch(label) for label in labels)


def _join_host_ok(value: str) -> bool:
    """`value` is `_JOIN_URL` whole, and its host a host name, an IPv4 or an IPv6 address."""
    found = _JOIN_URL.fullmatch(value)
    if found is None:
        return False
    if found["v6"] is not None:
        try:
            return ipaddress.ip_address(found["v6"]).version == 6
        except ValueError:
            return False
    return _dns_name_or_address(found["name"])


def parse_join_url(value: str, public_url: str) -> str | None:
    """`MAITY_JOIN_URL`: https, a host and nothing else, and not the public URL's host
    (§1.1). Anything else stops the hub."""
    value = value.strip()
    if not value:
        return None
    try:
        parts = _origin(value)
    except ValueError:
        raise ConfigError(f"MAITY_JOIN_URL is not a URL: {value!r}") from None
    if parts is None or parts.scheme != "https":
        raise ConfigError(f"MAITY_JOIN_URL must be https://<host> with no path, got {value!r}")
    # The value goes into a shell line unquoted (`join_line`), so the check is on the exact
    # string returned, not on what `urlsplit` makes of it: it drops tabs and line breaks
    # before it parses, and an IPv6 zone (`%eth0…`) is free text.
    if not _join_host_ok(value):
        raise ConfigError(
            "MAITY_JOIN_URL's host must be a host name (letters, digits and hyphens per label)"
            f" or an IP address, got {value!r}"
        )
    if _host(parts.hostname) == _host(urlsplit(public_url).hostname):
        raise ConfigError("MAITY_JOIN_URL must name another host than MAITY_PUBLIC_URL")
    return value.rstrip("/")


IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_namespaces(value: str) -> frozenset[str]:
    """`MAITY_FORGE_INSTANCE_NAMESPACES` (§11.4): comma separated namespace names, spaces
    around a name ignored, compared in lower case."""
    return frozenset(name.strip().lower() for name in value.split(",") if name.strip())


def parse_forge_hosts(value: str) -> tuple[tuple[str, str], ...]:
    """`MAITY_FORGE_HOSTS` (§16.14): comma separated `host=kind`, spaces around an entry
    ignored. The host a DNS name in lower case as §6.1 stores one, never `github.com`, each
    host once; the kind `gitlab`, `gitea` or `bitbucket`. Anything else stops the start."""
    from maity_hub import forge

    found: dict[str, str] = {}
    for entry in value.split(","):
        entry = entry.strip()
        if not entry:
            continue
        host, separator, kind = entry.partition("=")
        if (
            not separator
            or not forge.dns_host(host)
            or host == "github.com"
            or kind not in forge.SET_KINDS
            or host in found
        ):
            raise ConfigError(
                f"MAITY_FORGE_HOSTS: {entry!r} is not host=kind with a lower-case DNS host "
                f"other than github.com, named once, and kind one of {', '.join(forge.SET_KINDS)}"
            )
        found[host] = kind
    return tuple(sorted(found.items()))


def parse_decision_model_hosts(value: str) -> tuple[str, ...]:
    """`MAITY_DECISION_MODEL_HOSTS` (§16.14): comma separated hosts, written as those of
    `MAITY_FORGE_HOSTS` are: a DNS name in lower case as §6.1 takes it, each host once, spaces
    around an entry ignored. Unset or empty: no host. Anything else stops the start."""
    from maity_hub import forge

    found: list[str] = []
    for entry in value.split(","):
        host = entry.strip()
        if not host:
            continue
        if not forge.dns_host(host) or host in found:
            raise ConfigError(
                f"MAITY_DECISION_MODEL_HOSTS: {host!r} is not a lower-case DNS host named once"
            )
        found.append(host)
    return tuple(sorted(found))


_PROBABILITY = re.compile(r"[0-9]*\.?[0-9]+")


def parse_decision_model_threshold(value: str) -> float:
    """`MAITY_DECISION_MODEL_THRESHOLD` (§16.14): a decimal number from 0.5 to 1, both
    included, the range of an owner's own threshold (`decision_model.OWNER_THRESHOLD_MIN` to
    `OWNER_THRESHOLD_MAX`), written in the digits `0` to `9` and at most one `.` (`0.9`, `.95`,
    `1`), spaces around it ignored. Unset or empty: `DECISION_MODEL_THRESHOLD`. Anything else
    stops the start, a sign, an exponent, `nan` and `inf` among it; read whatever
    `MAITY_DECISION_MODEL` is."""
    from maity_hub import decision_model

    text = value.strip()
    if not text:
        return DECISION_MODEL_THRESHOLD
    number = float(text) if text.isascii() and _PROBABILITY.fullmatch(text) else None
    low, high = decision_model.OWNER_THRESHOLD_MIN, decision_model.OWNER_THRESHOLD_MAX
    if number is None or not low <= number <= high:
        raise ConfigError(
            f"MAITY_DECISION_MODEL_THRESHOLD must be a decimal number from {low:g} to {high:g}"
        )
    return number


def parse_networks(value: str) -> tuple[IPNetwork, ...]:
    """`MAITY_TRUSTED_PROXIES`: a comma-separated CIDR list; a bare address is a /32 or /128."""
    networks = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            networks.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            raise ConfigError(
                f"MAITY_TRUSTED_PROXIES: {part!r} is not an address or CIDR"
            ) from None
    return tuple(networks)


SECOND_FACTOR_POLICIES = ("off", "optional", "required_admins", "email")


def parse_second_factor(env: dict[str, str]) -> str | None:
    """Unset is None. `required_admins` without a usable instance key would hold every
    admin at an enrolment session that can do nothing, so the hub refuses to start
    (§2.8.1)."""
    value = env.get("MAITY_SIGN_IN_SECOND_FACTOR", "").strip()
    if not value:
        return None
    if value not in SECOND_FACTOR_POLICIES:
        raise ConfigError(
            "MAITY_SIGN_IN_SECOND_FACTOR must be off, optional, required_admins or email, "
            f"got {value!r}"
        )
    if value == "required_admins" and parse_secret_key(env.get("MAITY_SECRET_KEY", "")) is None:
        raise ConfigError("MAITY_SIGN_IN_SECOND_FACTOR=required_admins needs MAITY_SECRET_KEY")
    return value


def parse_seal_verifiers(env: dict[str, str]) -> bool:
    """MAITY_SEAL_VERIFIERS: sealing needs the instance key it seals with."""
    seal = parse_flag(env.get("MAITY_SEAL_VERIFIERS", ""), "MAITY_SEAL_VERIFIERS")
    if seal and parse_secret_key(env.get("MAITY_SECRET_KEY", "")) is None:
        raise ConfigError("MAITY_SEAL_VERIFIERS=1 needs MAITY_SECRET_KEY")
    return seal


def parse_sealed_verifiers_only(env: dict[str, str]) -> bool:
    """MAITY_SEALED_VERIFIERS_ONLY: refusing plain verifiers needs sealing on, or every new
    join would write a plain row and be refused at once."""
    only = parse_flag(env.get("MAITY_SEALED_VERIFIERS_ONLY", ""), "MAITY_SEALED_VERIFIERS_ONLY")
    if only and not parse_seal_verifiers(env):
        raise ConfigError(
            "MAITY_SEALED_VERIFIERS_ONLY=1 needs MAITY_SEAL_VERIFIERS=1 and MAITY_SECRET_KEY"
        )
    return only


# Each sign-in provider's switch and the two names of its client (§2.11.1).
SIGN_IN_PROVIDERS = {
    "github": (
        "MAITY_SIGN_IN_GITHUB",
        "MAITY_SIGN_IN_GITHUB_CLIENT_ID",
        "MAITY_SIGN_IN_GITHUB_CLIENT_SECRET",
    ),
    "gitlab": (
        "MAITY_SIGN_IN_GITLAB",
        "MAITY_SIGN_IN_GITLAB_CLIENT_ID",
        "MAITY_SIGN_IN_GITLAB_CLIENT_SECRET",
    ),
}


def parse_provider_client(env: dict[str, str], provider: str) -> ProviderClient | None:
    """The provider's client id and secret, trimmed; None while either is unset or only
    spaces (the client is then `missing`, §2.11.1)."""
    _, id_name, secret_name = SIGN_IN_PROVIDERS[provider]
    client_id = env.get(id_name, "").strip()
    client_secret = env.get(secret_name, "").strip()
    if not client_id or not client_secret:
        return None
    return ProviderClient(client_id, client_secret)


def parse_provider_switch(env: dict[str, str], provider: str) -> bool | None:
    """A provider's switch (§2.11.1): set to `1` while its client is incomplete, the hub does
    not start, as for an invalid setting (§16.2)."""
    name, id_name, secret_name = SIGN_IN_PROVIDERS[provider]
    value = parse_switch(env, name)
    if value and parse_provider_client(env, provider) is None:
        raise ConfigError(f"{name}=1 needs {id_name} and {secret_name}")
    return value


def parse_switch(env: dict[str, str], name: str) -> bool | None:
    """A switch the environment may leave unset (None) for the instance admin."""
    value = env.get(name, "")
    return parse_flag(value, name) if value.strip() else None


def parse_flag(value: str, name: str) -> bool:
    lowered = value.strip().lower()
    if lowered in ("", "0", "false", "no"):
        return False
    if lowered in ("1", "true", "yes"):
        return True
    raise ConfigError(f"{name} must be 1 or 0, got {value!r}")


def parse_bind(bind: str) -> tuple[str, int]:
    """Split `host:port`; `[::1]:8080` for IPv6."""
    host, sep, port = bind.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise ConfigError(f"MAITY_BIND must be host:port, got {bind!r}")
    return host.strip("[]"), int(port)


def derive_public_url(host: str, port: int) -> str:
    """The URL the hub is reachable under when MAITY_PUBLIC_URL is not set.

    A wildcard bind says nothing about the name clients use; `localhost` is
    the guess that works on the same machine, and the caller warns about it.
    """
    if host in _WILDCARD_HOSTS:
        host = "localhost"
    elif ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}"


def checkout_web_dir() -> Path | None:
    """`web/` beside `hub/` when running from a checkout, else the dashboard an installed
    package carries (`maity_hub/web`, built in by `hatch_build.py`), else nothing."""
    package = Path(__file__).resolve().parent
    hub = package.parents[1]
    if package.parent.name == "src" and (hub / "pyproject.toml").is_file():
        return hub.parent / "web"
    packaged = package / "web"
    return packaged if (packaged / "index.html").is_file() else None


_DRIVERS = {
    "postgres": "postgresql+psycopg",
    "postgresql": "postgresql+psycopg",
    "mysql": "mysql+pymysql",
    "mariadb": "mariadb+pymysql",
}


def normalize_database_url(url: str, name: str = "MAITY_DATABASE_URL") -> str:
    """Pin the driver the hub ships with when the URL names only the database.

    `postgresql://` would otherwise make SQLAlchemy look for psycopg2 and
    `mysql://` for mysqlclient, neither of which is installed.
    """
    scheme, _, rest = url.partition("://")
    if not scheme.startswith("sqlite") and rest.count("@") > 1:
        # A second unencoded `@` (in the user, the password, the database or the
        # query) splits the URL: a password's tail would be taken for the host,
        # the port or the database name and end up in messages.
        raise ConfigError(
            f"{name} has an '@' that is not the one before the host: "
            "an '@' in any part of the URL must be percent-encoded (%40)"
        )
    try:
        parsed = make_url(url)
    except (ArgumentError, ValueError):
        # Never the parser's message: it quotes the text it failed on.
        raise ConfigError(f"{name} is not a valid database URL") from None
    parsed = parsed.set(drivername=_DRIVERS.get(parsed.drivername, parsed.drivername))
    return parsed.render_as_string(hide_password=False)


def redact_database_url(url: str) -> str:
    """The URL with its password masked and its query string left out (`?***` in its place), for
    messages and logs. The query is dropped whole rather than masked by name: the drivers take a
    password there too (`password`, `passwd`, `sslpassword`, also percent-encoded), any other key
    can carry a secret as well, and a list of names would miss the next one."""
    try:
        parsed = make_url(url)
        shown = parsed.set(query={}).render_as_string(hide_password=True)
        return f"{shown}?***" if parsed.query else shown
    except (ArgumentError, ValueError):
        return "<unparseable MAITY_DATABASE_URL>"
