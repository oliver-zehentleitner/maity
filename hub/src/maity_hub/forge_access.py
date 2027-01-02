"""Which source reads a project's repository (docs/api.md §11.4).

The first that covers it, decided per project:

1. the namespace owner's installation of the instance's GitHub App: the forge names an
   installation for the repository, and it is one of the owner's links;
2. the namespace owner's own token: a read of the repository with it answers;
3. the operator's token, only for a project in one of the operator's own namespaces
   (`MAITY_FORGE_INSTANCE_NAMESPACES`) and only for a repository the forge reports public.

Only the namespace owner's grants count, and only while the owner has confirmed the URL
the project carries (`repository_owner_confirmed`): no co-admin can point a project at
another of the owner's private repositories and have it read with the owner's access.

The choice is kept per project for at most 10 minutes, keyed by everything it depends
on (the URL, the owner, the confirmation, the owner's links and token). A change of any
of them chooses again at once, and so does a refused read. Forge reads happen without
a database connection held.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, select, update

from maity_hub import (
    bounded,
    clock,
    errors,
    events,
    forge,
    forge_links,
    github_app,
    namespace,
    secretbox,
    shared_budget,
    wakeups,
    write_guard,
)
from maity_hub import tables as t
from maity_hub.github_app import GitHubApp
from maity_hub.notifications import records

log = logging.getLogger(__name__)

KEEP_SECONDS = forge.PUBLIC_SECONDS


@dataclass(frozen=True)
class _Facts:
    """What the choice depends on, read in one short transaction."""

    repository_url: str | None
    owner_id: str  # the human whose grants count: who confirmed (§11.4), "" while nobody did
    confirmed: bool
    links: tuple[forge_links.Link, ...]  # with their status and owner checks
    token: tuple[str, Any, bytes] | None  # (status, set_at, sealed)
    namespace: str  # the project's namespace by its current handle, in lower case
    # The project's `settings.repository_forge` as `(host, kind)`, or None (§6.1): it only
    # tells a GitLab host the operator does not list (`host_not_listed`, §17.4.1).
    forge_setting: tuple[str, str] | None = None
    # A GitLab project's token as `(generation, last_result, set_by)`, never the token
    # (§17.4.1): a token set, replaced, rejected or removed chooses again at once.
    project_token: tuple[str, str | None, str] | None = None
    # For a GitLab project, `forge_project_tokens.grant`'s answer on the rows read here, in the
    # same connection: None when the token may be used, else its refusal. The choice decides
    # by it alone, so it is never cached under facts it was not decided on. Empty off GitLab.
    gitlab_refusal: str | None = ""

    def key(self, base: forge.Forge) -> tuple[Any, ...]:
        digest = forge.token_digest(base.token)
        token = None if self.token is None else self.token[:2]
        return (
            self.repository_url,
            self.owner_id,
            self.confirmed,
            self.links,
            token,
            digest,
            self.namespace,
            self.forge_setting,
            self.project_token,
            self.gitlab_refusal,
        )


class ForgeAccess:
    """The grants the hub knows, for `Forge.for_project`."""

    def __init__(
        self,
        engine: Engine,
        app: GitHubApp | None,
        secret_key: bytes | None,
        instance_namespaces: frozenset[str] = frozenset(),
        forge_hosts: tuple[tuple[str, str], ...] = (),
    ) -> None:
        self.engine = engine
        self.app = app
        self.secret_key = secret_key
        self.instance_namespaces = instance_namespaces
        # MAITY_FORGE_HOSTS (§16.14): which hosts are read as GitLab (§17.4.1).
        self.forge_hosts = forge_hosts
        self._lock = threading.Lock()
        # project id -> (when chosen, what it depended on, the reader, kept until): a choice
        # that rests on a link on a forge organisation is kept no longer than that link's
        # owner check (§11.4): until 10 minutes after its last success while it serves, until
        # its next check is due while it does not.
        self._chosen: OrderedDict[
            str, tuple[float, tuple[Any, ...], forge.Forge, datetime | None]
        ] = OrderedDict()
        # repository -> (when found, the App's installation that covers it): the stand-in for
        # the lookup while the App's own budget is spent (`_installation_of`).
        self._installations: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def reader(
        self, project_id: str, base: forge.Forge, *, spend: Callable[[], None] | None = None
    ) -> forge.Forge:
        """`spend`, when given, is called right before the choice first needs an outbound call
        (the App's installation, an installation's token, a read with the owner's token), at
        most once per call of a caller that wraps it so, and never when a kept choice answers.
        What it raises (a caller's limit) ends the choice: nothing has been asked of the forge
        and nothing is kept."""
        facts = self._facts(project_id)
        key = facts.key(base)
        kept = self._kept(project_id, key)
        if kept is not None:
            return kept
        try:
            # Omit spend when unused so a 3-argument patch of `_choose` keeps working.
            chosen, until = (
                self._choose(project_id, facts, base, spend=spend)
                if spend is not None
                else self._choose(project_id, facts, base)
            )
        except forge.ForgeUnavailableError:
            # The forge did not answer the choice: a reader without a token, whose reads
            # fail as unavailable (or read a public repository anonymously); kept for
            # nothing, so the next read chooses again. Where the grants hold a link on a forge
            # organisation it carries that link's "no answer", so that §11.3 does not answer an
            # export such a link may have read from its cache meanwhile (review A2545 #5).
            organisation = any(link.organisation for link in facts.links)
            unanswered = errors.ORG_UNANSWERED if organisation else None
            return forge.Forge(
                None, project_id=project_id, owner_reason=unanswered, choice_unanswered=True
            )
        if any(link.organisation for link in facts.links):
            chosen = dataclasses.replace(chosen, org_grants=True)
        with self._lock:
            entry = (time.monotonic(), key, chosen, until)
            bounded.put(self._chosen, project_id, entry, CHOSEN_KEPT)
        self._note_via(project_id, chosen.via)
        return chosen

    def _kept(self, project_id: str, key: tuple[Any, ...]) -> forge.Forge | None:
        with self._lock:
            kept = self._chosen.get(project_id)
        if (
            kept is not None
            and kept[1] == key
            and time.monotonic() - kept[0] < KEEP_SECONDS
            and (kept[3] is None or clock.now() < kept[3])
        ):
            return kept[2]
        return None

    def kept_reader(self, project_id: str, base: forge.Forge) -> forge.Forge | None:
        """The project's reader while a choice is kept for it, else None: asks the database for
        what the choice depends on, never the forge or the App."""
        return self._kept(project_id, self._facts(project_id).key(base))

    def _note_via(self, project_id: str, via: str | None) -> None:
        """What the choice found, here and for the other replicas (83da2bfa). The row of a project
        may be locked by the very request that reads: then it is skipped, not waited for, and the
        next choice writes it. A value shown is not worth a request."""
        _note_via(project_id, via)
        if self.engine is None or self.engine.dialect.name != "postgresql":
            return
        p, stored = t.project.c, via or NO_SOURCE
        try:
            with self.engine.begin() as conn:
                write_guard.exempt(conn)
                free = (
                    select(p.id)
                    .where(p.id == project_id, p.probe_via.is_distinct_from(stored))
                    .with_for_update(skip_locked=True)
                )
                conn.execute(update(t.project).where(p.id.in_(free)).values(probe_via=stored))
        except shared_budget.DOWN:
            log.warning("the probe's source could not be stored", exc_info=True)

    def not_covered(self, project_id: str) -> None:
        """The operator's token found the repository not public: nothing reads it now."""
        self._note_via(project_id, None)

    def refused(self, reader: forge.Forge, error: forge.ForgeUnavailableError | None) -> None:
        """A read with an owner's grant was refused: choose again on the next read."""
        if reader.project_id is None:
            return
        with self._lock:
            self._chosen.pop(reader.project_id, None)
            if reader.granted == "app" and reader.repository is not None:
                self._installations.pop(reader.repository, None)
        refused_token = error is not None and error.status == 401
        if reader.granted == "owner_token" and refused_token and reader.grant is not None:
            self._token_rejected_owner(*reader.grant)
        elif (
            reader.granted == "app"
            and error is not None
            and error.status in (401, 403)
            and not error.rate_limited
        ):
            self._app_refused(reader.project_id, reader.installation_id)

    # --- the choice ----------------------------------------------------------------------

    def _facts(self, project_id: str) -> _Facts:
        with self.engine.connect() as conn:
            project = conn.execute(
                select(
                    t.project.c.id,
                    t.project.c.repository_url,
                    t.project.c.owner_id,
                    t.project.c.owner_org_id,
                    t.project.c.repository_owner_confirmed,
                    t.project.c.repository_confirmed_by,
                    t.project.c.settings,
                ).where(t.project.c.id == project_id)
            ).one()
            handle = namespace.current_handle(conn, project.owner_id) or ""
            grants = grants_of(project)
            links = tuple(forge_links.Link.of(row) for row in forge_links.rows(conn, grants))
            token = conn.execute(
                select(t.forge_token).where(t.forge_token.c.human_id == grants)
            ).first()
            c = t.forge_project_token.c
            project_token = conn.execute(
                select(c.generation, c.last_result, c.set_by).where(c.project_id == project_id)
            ).first()
            gitlab_refusal = (
                self._gitlab_refusal(conn, project, project_token)
                if forge.gitlab_project(project.repository_url, self.forge_hosts)
                else ""
            )
        return _Facts(
            project.repository_url,
            grants,
            bool(project.repository_owner_confirmed),
            links,
            None if token is None else (token.status, token.set_at, token.token_sealed),
            handle.lower(),
            _forge_setting(project.settings),
            (
                None
                if project_token is None
                else (project_token.generation, project_token.last_result, project_token.set_by)
            ),
            gitlab_refusal,
        )

    def _gitlab_refusal(self, conn: Connection, project: Any, token: Any) -> str | None:
        """`grant`'s answer for a GitLab project, on the project row `_facts` read, in its
        connection: None when the token may be used, else the refusal. A token that is not the
        one `_facts` read (replaced or removed between the two reads) is `no_grant`: no reader is
        ever chosen, and kept, under facts that do not hold it."""
        from maity_hub import forge_project_tokens  # it imports this module

        try:
            granted = forge_project_tokens.grant(conn, self.secret_key, project)
        except forge_project_tokens.NoGrant as refused:
            return refused.reason
        if token is None or granted.generation != token.generation:
            return "no_grant"
        return None

    def _choose(
        self,
        project_id: str,
        facts: _Facts,
        base: forge.Forge,
        *,
        spend: Callable[[], None] | None = None,
    ) -> tuple[forge.Forge, datetime | None]:
        """The reader, and until when it may be kept at most (None: KEEP_SECONDS only)."""
        if facts.repository_url is None:
            return base, None
        # Off GitHub no GitHub token is ever sent (§6.1, §11). A GitLab host the operator does
        # not list is never read (`host_not_listed`); a GitLab project is read only with its
        # own project token (§17.4.1), `no_grant` or `token_rejected` without a usable one.
        if forge.kind_of(facts.repository_url) != "github":
            setting = (
                None
                if facts.forge_setting is None
                else dict(zip(("host", "kind"), facts.forge_setting, strict=True))
            )
            reason = forge.gate_reason(facts.repository_url, self.forge_hosts, setting)
            if reason is None and forge.gitlab_project(facts.repository_url, self.forge_hosts):
                return self._gitlab(project_id, facts), None
            return self._refusing(project_id, reason or "no_grant"), None
        repository = forge.repository_of(facts.repository_url).lower()
        owner_reason: str | None = None
        until: datetime | None = None
        has_grant = any(link.status != "removed" for link in facts.links) or (
            facts.token is not None and facts.token[0] == "active"
        )
        if facts.confirmed:
            via_app, owner_reason, until, served, installation_id = (
                self._by_app(facts, repository, spend=spend)
                if spend is not None
                else self._by_app(facts, repository)
            )
            if via_app is not None:
                bound = self._bound(
                    project_id, repository, "app", via_app, installation_id=installation_id
                )
                # only a link on a forge organisation keeps its grant for a time (`_by_org_link`),
                # and what it read is kept only while it serves still (review A2585 P2-1)
                still = (
                    None
                    if served is None
                    else self._still_serves(served, project_id, facts.repository_url)
                )
                bound = dataclasses.replace(bound, serves_until=until, still_serves=still)
                return bound, until
            # A link that serves nothing is not the project's source: the choice goes on with
            # the owner's token, then the operator's where it may serve (§11.4).
            via_token, token_reason = (
                self._by_token(facts, repository, spend=spend)
                if spend is not None
                else self._by_token(facts, repository)
            )
            if via_token is not None:
                grant = (facts.owner_id, _digest(facts.token[2])) if facts.token else None
                bound = self._bound(project_id, repository, "owner_token", via_token, grant)
                return bound, until
            owner_reason = owner_reason or token_reason
        elif has_grant:
            owner_reason = "unconfirmed"
        if base.token is None or facts.namespace not in self.instance_namespaces:
            # The operator's token serves the operator's own namespaces only (§11.4): any
            # other project is read through its owner's grant or not at all.
            return self._refusing(project_id, owner_reason or "no_grant"), until
        # The operator's token, which checks on every read that the repository is public;
        # when it is not, the owner's reason says more than "private".
        instance = forge.Forge(
            base.token, project_id=project_id, access=self, owner_reason=owner_reason
        )
        return instance, until

    def _by_app(
        self,
        facts: _Facts,
        repository: str,
        *,
        spend: Callable[[], None] | None = None,
    ) -> tuple[str | None, str | None, datetime | None, forge_links.Link | None, int | None]:
        """An installation token when the owner's linked installation covers the
        repository; else None and the reason it no longer does, if it once did; until
        when the answer may be kept, for a link whose state changes with time; the link
        on a forge organisation the token rests on, if it does; and the installation id."""
        if self.app is None or not facts.links:
            return None, None, None, None, None
        if spend is not None:
            spend()  # the App's first question to the forge
        installation_id, stand_in = self._installation_of(repository)
        mine = [link for link in facts.links if link.installation_id == installation_id]
        if installation_id is None or not mine:
            return None, None, None, None, None  # any other installation of the App is never tried
        token, reason, until, served = self._by_link(mine[0])
        if stand_in is not None:
            # An installation that stands in for the lookup ends it: whatever rests on it is
            # kept, and what it read answered, no longer than that.
            until = stand_in if until is None else min(until, stand_in)
        return token, reason, until, served, installation_id

    def _by_link(
        self, link: forge_links.Link
    ) -> tuple[str | None, str | None, datetime | None, forge_links.Link | None]:
        """What `_by_app` answers for the link that names the repository's installation."""
        assert self.app is not None
        installation_id = link.installation_id
        if link.organisation:
            return self._by_org_link(link)
        if link.status == "removed":
            return None, "installation_removed", None, None
        if link.status == "suspended" and not forge_links.retry_due(link):
            # retried at most every 10 minutes (§11.4)
            until = link.checked_at + forge_links.CHECK_EVERY
            return None, "installation_suspended", until, None
        if link.status != "active":  # only a new mint says it is back, not a token held before
            github_app.drop_token(self.app.app_id, installation_id)  # a kept refusal stays
        try:
            token = self.app.token(installation_id)
        except github_app.InstallationGoneError as gone:
            self._gone(link, gone.state)
            return None, f"installation_{gone.state}", None, None
        if link.status != "active":
            with events.transaction(self.engine) as conn:
                forge_links.set_status(conn, link.id, "active")
                # A recovery, as on the listing: what another process kept of a refused mint
                # goes too; the token just minted stays.
                wakeups.forget_refusal_everywhere(conn, self.app, installation_id)
        return token, None, None, None

    def _installation_of(self, repository: str) -> tuple[int | None, datetime | None]:
        """The App's installation that covers `repository` (`GitHubApp.installation_of`). While
        the App's own budget is spent (§11.4) the lookup cannot be made: the installation this
        process last found for the repository, at most `INSTALLATION_KEPT` ago, stands in for it,
        so a spent JWT budget does not stop a project whose installation token is held from
        reading. Everything after it is as for a fresh answer: the link must name that
        installation, its status and owner check apply, and the forge refuses the installation
        token for a repository the installation no longer covers (the choice is then made again
        on the next read). Any other failure, and a spent budget with nothing known, is the
        lookup's own error, as it was. With the installation, until when it stands in (None for
        a fresh answer): what is chosen by it is kept no longer."""
        assert self.app is not None
        try:
            found = self.app.installation_of(repository)
        except forge.ForgeUnavailableError as error:
            if not error.rate_limited:
                raise
            with self._lock:
                known = self._installations.get(repository)
            if known is None or time.monotonic() - known[0] >= INSTALLATION_KEPT:
                raise
            left = INSTALLATION_KEPT - (time.monotonic() - known[0])
            return known[1], clock.now() + timedelta(seconds=left)
        with self._lock:
            if found is None:
                self._installations.pop(repository, None)
            else:
                bounded.put(self._installations, repository, (time.monotonic(), found), CHOSEN_KEPT)
        return found, None

    def _by_org_link(
        self, link: forge_links.Link
    ) -> tuple[str | None, str | None, datetime | None, forge_links.Link | None]:
        """A link on a forge organisation (§11.4): checked first when its owner check is due,
        then a token only while it serves, kept until 10 minutes after its last success; else
        the reason, kept for the project's readers apart from a user account's (`errors.ORG_*`),
        until its next check is due. The row is read anew here, whatever the choice read
        before it, so a link unlinked or replaced meanwhile serves nothing (A2585 P2-1)."""
        assert self.app is not None
        if forge_links.due(link) and (held := forge.source_retry_at(self.app.source)) is not None:
            # The check starts with the App's own calls (`installation`, a mint), which a spent
            # budget refuses: claiming it first would burn the 10 minutes of its cadence for
            # every replica on a check that cannot be made, and its "no answer" would send
            # the choice on to the owner's or the operator's token. Nothing is claimed, no
            # source changes: the reader is left without a token, kept for nothing, and the
            # check is made when the budget is back.
            raise forge.ForgeUnavailableError(
                "the App's rate limit is spent until " + held.isoformat(),
                rate_limited=True,
                retry_at=held,
            )
        row = forge_links.refresh(self.engine, self.app, link)
        if row is None:
            return None, errors.ORG_REMOVED, None, None
        link = forge_links.Link.of(row)
        if forge_links.serves(link):
            try:
                token = self.app.token(link.installation_id)
            except github_app.InstallationGoneError as gone:
                self._gone(link, gone.state)
                return None, errors.ORG_REASONS_BY_STATUS[gone.state], None, None
            assert link.owner_ok_at is not None  # `serves` says so
            return token, None, link.owner_ok_at + forge_links.CHECK_EVERY, link
        reason = errors.ORG_REASONS_BY_STATUS.get(link.status, errors.ORG_UNANSWERED)
        if link.status == "removed":
            return None, reason, None, None  # never checked again: nothing to keep it until
        return None, reason, link.checked_at + forge_links.CHECK_EVERY, None

    def _still_serves(
        self, link: forge_links.Link, project_id: str, repository_url: str | None
    ) -> Callable[[], bool]:
        """Whether the link serves the project still, both rows read now. The link's as `serves`
        asks: gone, another human's or no longer serving, it does not. The project's as `_facts`
        and `_choose` ask: still confirmed, still the URL the choice read, its grants
        (`grants_of`) still the link human's. A move, or an owner who stops being one, ends the
        grants and leaves the link as it is (review A2595 P2-1). Plain reads, no lock."""

        def ask() -> bool:
            with self.engine.connect() as conn:
                row = forge_links.current(conn, link)
                project = conn.execute(
                    select(
                        t.project.c.repository_url,
                        t.project.c.owner_id,
                        t.project.c.owner_org_id,
                        t.project.c.repository_owner_confirmed,
                        t.project.c.repository_confirmed_by,
                    ).where(t.project.c.id == project_id)
                ).first()
            return (
                row is not None
                and forge_links.serves(row)
                and project is not None
                and bool(project.repository_owner_confirmed)
                and project.repository_url == repository_url
                and grants_of(project) == link.human_id
            )

        return ask

    def _gone(self, link: forge_links.Link, state: str) -> None:
        """A mint the forge refused: the link's status, and no token of it held anywhere. Exempt
        from the calling request's write guard, as `forge_links.refresh` is (review A2545 #2):
        the write is the link human's, whose `account_lock` `set_status` takes first."""
        assert self.app is not None
        with events.transaction(self.engine) as conn:  # its forgets run again after the commit
            write_guard.exempt(conn)
            forge_links.set_status(conn, link.id, state)
            wakeups.forget_token_everywhere(conn, self.app, link.installation_id)

    def _by_token(
        self, facts: _Facts, repository: str, *, spend: Callable[[], None] | None = None
    ) -> tuple[str | None, str | None]:
        """The owner's token when a read of the repository with it answers."""
        if facts.token is None or self.secret_key is None:
            return None, None
        status, _, sealed = facts.token
        if status != "active":
            return None, "token_rejected"
        try:
            token = secretbox.open_either(  # either key during a rotation
                self.secret_key, f"forge_token:{facts.owner_id}", sealed
            ).decode()
        except secretbox.SealedError:
            return None, None
        probe = forge.Forge(token, granted="owner_token", repository=repository)
        if spend is not None:
            spend()  # a read with the owner's token
        try:
            found = probe.read_repository(repository)
        except forge.ForgeUnavailableError as error:
            if error.status == 401:
                self._token_rejected_owner(facts.owner_id, _digest(sealed))
                return None, "token_rejected"
            if isinstance(error, forge.NotCoveredError) or (
                error.status == 403 and not error.rate_limited
            ):
                return None, None
            raise
        return (token, None) if found is not None else (None, None)

    def _bound(
        self,
        project_id: str,
        repository: str,
        granted: str,
        token: str,
        grant: tuple[str, str] | None = None,
        *,
        installation_id: int | None = None,
    ) -> forge.Forge:
        return forge.Forge(
            token,
            granted=granted,
            repository=repository,
            project_id=project_id,
            grant=grant,
            installation_id=installation_id,
            access=self,
        )

    def _refusing(self, project_id: str, reason: str) -> forge.Forge:
        return forge.Forge(None, refused=reason, project_id=project_id, access=self)

    def _gitlab(self, project_id: str, facts: _Facts) -> forge.Forge:
        """A GitLab project's reader (§17.4.1): its project token as `owner_token` while
        `forge_project_tokens.grant` gave one on the very rows `_facts` read (no second read
        between the facts and the choice that is kept under them), else a reader refusing with
        grant's reason. The reader holds no token and refuses every GitHub read
        (`forge_not_github`): each of its GitLab reads asks the grant again before every
        request (`gitlab_probe.Reader`)."""
        from maity_hub import gitlab_probe  # it imports this module

        if facts.gitlab_refusal is not None or facts.repository_url is None:
            reason = facts.gitlab_refusal or "no_grant"
            return forge.Forge(None, refused=reason, project_id=project_id, access=self)
        reader = gitlab_probe.Reader(
            self.engine, self.secret_key, project_id, facts.repository_url, self.forge_hosts
        )
        return forge.Forge(
            None,
            granted="owner_token",
            refused="forge_not_github",
            project_id=project_id,
            access=self,
            gitlab=reader,
        )

    # --- a token the forge refused ---------------------------------------------------------

    def _token_rejected_owner(self, owner_id: str, sealed_digest: str) -> None:
        """The forge refused this owner's token: `rejected` until it is replaced, and the
        owner's account record once (§11.4). Only the very token that was refused: one
        replaced since, or the token of whoever owns the project now, stays as it is."""
        with events.transaction(self.engine) as conn:  # its forgets run again after the commit
            write_guard.exempt(conn)
            # The owner's account lock first, shared, before the token's row: the record locks
            # the owner's row, and a deletion of the account takes the lock exclusively before
            # anything else, so the two run one after the other (`write_guard.share`).
            write_guard.share(conn, owner_id)
            row = conn.execute(
                select(t.forge_token).where(t.forge_token.c.human_id == owner_id).with_for_update()
            ).first()
            if row is None or row.status == "rejected":
                return
            if _digest(row.token_sealed) != sealed_digest:
                return  # replaced while the refused read was under way
            conn.execute(
                update(t.forge_token)
                .where(t.forge_token.c.human_id == owner_id)
                .values(status="rejected", checked_at=clock.now())
            )
            records.forge_access_changed(conn, owner_id, "owner_token", "token_rejected", row.login)
            forge_links.forget_reads_of(conn, owner_id)

    def _app_refused(self, project_id: str, installation_id: int | None) -> None:
        """A 401/403 on an App installation token: drop the cached installation token and
        forget the project's reads here and on every replica. Exempt from the calling
        request's write guard, as `_gone` and `_token_rejected_owner` are."""
        with events.transaction(self.engine) as conn:
            write_guard.exempt(conn)
            if self.app is not None and installation_id is not None:
                wakeups.forget_token_everywhere(conn, self.app, installation_id)
            wakeups.forget_repository_everywhere(conn, project_id)


def _digest(sealed: bytes) -> str:
    """Names one stored token without holding it: a replacement is sealed anew."""
    return hashlib.sha256(sealed).hexdigest()


# `project.probe_via` when the last choice found no source; NULL there: no choice yet
NO_SOURCE = "none"
# project id -> the source the last choice found (§6.1 `probe_via`). The one process there is on
# SQLite and MariaDB reads it here, as replicas read `project.probe_via`; on PostgreSQL this
# stands in until that is written.
_last_via: OrderedDict[str, str | None] = OrderedDict()
_via_lock = threading.Lock()
# Projects whose source is known. One dropped shows the default below until its next
# read chooses again, which the probe does within its interval.
VIA_KEPT = 4096
INSTALLATION_KEPT = 3600.0  # how long a found installation stands in for a spent App budget
CHOSEN_KEPT = 1024  # the readers kept per project; an older one is chosen anew


def _note_via(project_id: str, via: str | None) -> None:
    with _via_lock:
        bounded.put(_last_via, project_id, via, VIA_KEPT)


def note_via(conn: Connection, project_id: str, via: str | None) -> None:
    """The project's source as a write in `conn` has just made it (a GitLab project's token
    set or removed, §17.4.1), stored with that write and noted here, so a view shows it
    before the next choice. The caller holds the project's lock. Stored only where a choice
    stores it too (PostgreSQL, `ForgeAccess._note_via`): elsewhere the stored value would
    outlive the next choice, which notes it in this process alone."""
    if conn.dialect.name == "postgresql":
        stored = via or NO_SOURCE
        conn.execute(update(t.project).where(t.project.c.id == project_id).values(probe_via=stored))
    _note_via(project_id, via)


def grants_of(project: Any) -> str:
    """The human whose grants count for the project (§11.4): the namespace owner's for a
    project of a human; for one of an organisation the owner who confirmed it, and nobody's
    ("") while none did."""
    grants: str = project.repository_confirmed_by or (
        project.owner_id if project.owner_org_id is None else ""
    )
    return grants


def grant_still_serves(conn: Connection, project: Any, granted: str) -> bool:
    """Whether the grant kind (`owner_token` or `app`) that read a cached Keep the Why family
    still serves for `project` as stored in the database (never calls the forge). Used by
    project views so a replica whose forget notice has not arrived never serves a revoked
    family."""
    if not project.repository_owner_confirmed:
        return False
    grants = grants_of(project)
    if not grants:
        return False
    if granted == "owner_token":
        row = conn.execute(
            select(t.forge_token.c.status).where(t.forge_token.c.human_id == grants)
        ).first()
        return row is not None and row.status == "active"
    if granted == "app":
        now = clock.now()
        return any(forge_links.serves(link, now) for link in forge_links.rows(conn, grants))
    return False


def org_link_serves_nothing(conn: Connection, project: Any) -> bool:
    """Whether the grants that count for the project (§11.4: the confirming owner's, the
    namespace owner's for a project of a human) hold a link on a forge organisation that serves
    nothing as stored: `not_admin`, `suspended`, `removed`, or its success 10 minutes old. Read
    from the database alone, never the forge, for a view that must not wait on a read; it
    cannot tell which installation the repository rests on, so any such link counts."""
    grants = grants_of(project)
    if not grants:
        return False
    links = conn.execute(
        select(t.forge_link).where(
            t.forge_link.c.human_id == grants,
            t.forge_link.c.account_type == forge_links.ORGANISATION,
        )
    )
    now = clock.now()
    return any(not forge_links.serves(link, now) for link in links)


def instance_serves(conn: Connection, fg: forge.Forge, owner_id: str) -> bool:
    """Whether `fg`'s operator token reads for a project of this namespace owner (§11.4). A
    reader that knows no grants (tests) reads for every project, as `for_project` does."""
    if fg.token is None:
        return False
    if fg.access is None:
        return True
    return serves(fg.access.instance_namespaces, namespace.current_handle(conn, owner_id))


def _forge_setting(settings: Any) -> tuple[str, str] | None:
    """The project's `settings.repository_forge` (§6.1) as `(host, kind)`, None unless it
    names both as strings."""
    value = settings.get("repository_forge") if isinstance(settings, dict) else None
    if not isinstance(value, dict):
        return None
    host, kind = value.get("host"), value.get("kind")
    return (host, kind) if isinstance(host, str) and isinstance(kind, str) else None


def serves(namespaces: frozenset[str], handle: str | None) -> bool:
    """Whether the operator's token reads for a project of the namespace with this current
    handle: one of the operator's own (`MAITY_FORGE_INSTANCE_NAMESPACES`, §11.4)."""
    return handle is not None and handle.lower() in namespaces


def hosts_of(fg: forge.Forge) -> tuple[tuple[str, str], ...]:
    """The operator's read list (`MAITY_FORGE_HOSTS`) the reader's choice knows; none for a
    reader that knows no grants (tests)."""
    return () if fg.access is None else tuple(fg.access.forge_hosts)


def probe_via(
    project_id: str,
    url: str | None,
    stored: str | None,
    instance: bool,
    hosts: tuple[tuple[str, str], ...] = (),
) -> str | None:
    """`repository.probe_via` (§6.1): the source the project's last choice found; before
    any, the operator's token when it serves the project (`instance`: the hub holds one and
    the project is in one of the operator's own namespaces). `stored` is the project's
    `probe_via`, so this asks neither the forge nor the database, and a view can show it.
    A GitLab project (its host on `hosts` as `gitlab`, §17.4.1) has one source, its own
    token: `owner_token` while the last choice found it, else None; never the operator's."""
    if forge.gitlab_project(url, hosts):
        found = stored if stored is not None else _last_via.get(project_id)
        return "owner_token" if found == "owner_token" else None
    if forge.kind_of(url) != "github":
        return None
    if stored is not None:
        return None if stored == NO_SOURCE else stored
    return _last_via.get(project_id, "instance" if instance else None)
