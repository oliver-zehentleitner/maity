"""Public pages (docs/api.md §16.9): the store of what the hub rendered, and the answer to a
visitor.

A page is a row of `public_page`, the HTML as it is served; taking a page off is deleting its row,
in the transaction that changed the input. The app shell's route asks `answer` first for every
`GET` that is no hub path: a stored page for a visitor without a session (or one who asks for
`?as=public`), else the shell, and the shell for every address while the instance serves no pages
(`MAITY_PUBLIC_PAGES`). Nothing here sets a cookie.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from html import escape, unescape
from typing import Any, Protocol

from fastapi import Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import Connection, Engine, delete, insert, literal, select

from maity_hub import clock, render, worker_runs
from maity_hub import tables as t
from maity_hub.auth import caller as auth_caller
from maity_hub.config import Settings
from maity_hub.db import xact_lock
from maity_hub.deps import engine_of, origin_of, settings_of
from maity_hub.errors import not_found, rate_limited
from maity_hub.landing import PUBLIC_CACHE
from maity_hub.mail.address import take_lock
from maity_hub.ratelimit import Limiter

log = logging.getLogger(__name__)

# `img-src 'self'` for the pictures of this hub a stored page shows (§6.10, §16.9).
CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'"
# A stored page in its frame (§16.7.5), and `/explore` in the same frame: the landing page's
# stylesheets, fonts and its one script (landing.js, the theme switch; req-q34v0gr2rbw2) from
# this host as well. The stored pages carry
# no inline style (the shell's policy refuses it, tsk-8fk897a9tan8); 'unsafe-inline' stays for the
# maintenance banner put around them.
FRAMED_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; "
    "img-src 'self'; base-uri 'none'; frame-ancestors 'none'"
)
# The rate limit of the badge, for the static page only (§16.9, §6.20): its own budget per
# source address, since a page is as cheap to serve as a badge.
BY_ADDRESS = Limiter(60, 60, name="public_pages.BY_ADDRESS")


# The version of the pages' HTML this hub renders, stored in front of each row's `inputs` as
# `f<FORMAT>:<digest>` (a row without it is format 1, before the dashboard's design, §16.9). A
# row of a later format is never replaced by this process, and a row of an earlier one is
# rendered again (`refresh`; hub/context/public-pages.md). 2: the project pages in the dashboard's
# design; 3: the person and agent pages as well; 4: the crumb of a project's page, `owner / slug`,
# as two links (tsk-d0ktrdakakhp).
FORMAT = 4
# What `public_page.inputs` holds (hub/src/maity_hub/tables.py).
INPUTS_LENGTH = 64


def format_of(inputs: str | None) -> int:
    """The format a stored row's `inputs` names: 1 where it names none."""
    head, sep, _ = (inputs or "").partition(":")
    if sep and head.startswith("f") and head[1:].isdigit():
        return int(head[1:])
    return 1


def stamped(digest: str) -> str:
    """The `inputs` of a row this hub writes: its format, then the digest of the page's inputs,
    cut to what the column holds (`public_page.inputs`, 64 characters; 61 hex digits of a
    sha256 still tell a change from none)."""
    head = f"f{FORMAT}:"
    return head + digest[: INPUTS_LENGTH - len(head)]


def etag_of(body: str) -> str:
    return '"' + hashlib.sha256(body.encode()).hexdigest() + '"'


def _target_lock(conn: Connection, name: str) -> None:
    """Hold the lock of one target's pages (`public_page:{kind}:{target_id}`) until the
    transaction ends, on every engine (tsk-pwqhg0d0tznn, hub/context/public-pages.md): a render
    that read the target before a takedown writes its page before the takedown's delete, never
    after it. PostgreSQL: the advisory lock of `xact_lock`. MySQL/MariaDB, where `xact_lock` is
    a no-op and one process still renders from several threads: the target's row of
    `public_page_lock`, locked `FOR UPDATE`. The row is looked for first, since it exists for
    every target rendered before: one locking read, without the failed insert in a savepoint
    (and the shared lock its duplicate check takes) of `take_lock`, which makes only a row not
    there yet, as it makes the per-address lock's. Released at commit or rollback, never left
    on a pooled connection; a wait past `innodb_lock_wait_timeout` fails the transaction (1205,
    not retried), which then rolls back: it writes nothing and takes no stored page off.
    SQLite: nothing to take, it writes one transaction at a time."""
    if conn.dialect.name in ("mysql", "mariadb"):
        key = hashlib.sha256(name.encode()).hexdigest()
        held = conn.execute(
            select(t.public_page_lock.c.digest)
            .where(t.public_page_lock.c.digest == key)
            .with_for_update()
        ).first()
        if held is None:
            take_lock(conn, t.public_page_lock, key)
        return
    xact_lock(conn, name)


def put(
    conn: Connection,
    *,
    path: str,
    kind: str,
    target_id: str,
    body: str,
    inputs: str,
    lastmod: datetime,
    view: str,
    data: dict[str, Any],
    indexed: bool = True,
) -> None:
    """Store the page of `path`, replacing the one there."""
    conn.execute(delete(t.public_page).where(t.public_page.c.path == path))
    conn.execute(
        insert(t.public_page).values(
            path=path,
            kind=kind,
            target_id=target_id,
            body=body,
            etag=etag_of(body),
            inputs=inputs,
            lastmod=lastmod,
            rendered_at=clock.now(),
            view=view,
            data=data,
            indexed=indexed,
        )
    )


def get(conn: Connection, path: str) -> Any | None:
    return conn.execute(select(t.public_page).where(t.public_page.c.path == path)).first()


def remove(conn: Connection, kind: str, target_id: str) -> int:
    """Delete the pages of one target (a person, a project and all its views, …)."""
    found = conn.execute(
        delete(t.public_page).where(
            t.public_page.c.kind == kind, t.public_page.c.target_id == target_id
        )
    )
    return int(found.rowcount)


def clear(conn: Connection) -> int:
    """Delete every page: the next render starts from the inputs as they are."""
    return int(conn.execute(delete(t.public_page)).rowcount)


def _robots(page: Any) -> dict[str, str]:
    """A page kept out of search says so in its header as well as in its HTML (§16.9)."""
    return {} if page.indexed else {"X-Robots-Tag": "noindex"}


def answer(
    request: Request, inside_shell: Callable[[str, render.Frame | None], bytes | None] | None = None
) -> Response | None:
    """The stored page of the request's path for a visitor, or None for the shell. A visitor
    is a request without a live session, or one made with `?as=public` (§16.9). Without that
    query the page comes inside the app shell (`inside_shell`, which is given the page's body and
    the landing page's header and footer for this visitor, `_shell_frame`: part of the served
    HTML, so a visitor without script reads the same links and layout; tsk-d0ktrdakakhp), so the
    dashboard takes over at the same address; `?as=public` is the page on its own in the frame
    of §16.7.5 under `FRAMED_CSP`, and bare under `CSP` only for a stored document of another
    shape."""
    if not settings_of(request).public_pages:
        return None
    path = request.url.path
    with engine_of(request).begin() as conn:
        page = get(conn, path)
        # The same address with a slash at the end, as a hand or a mail client may write it.
        bare = path.rstrip("/") if page is None and path.endswith("/") else ""
        if bare and get(conn, bare) is None:
            return None
        if page is None and not bare:
            return None
        if request.query_params.get("as") != "public" and auth_caller.has_live_session(
            conn, request.cookies
        ):
            return None
    if bare:
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"{bare}{query}", status_code=308)
    assert page is not None
    # A visitor gets the small 503 page while a window runs, bare or inside the shell (§16.12):
    # a crawler reads the status, not what the app would draw.
    from maity_hub import maintenance

    window = maintenance.window_now(engine_of(request))
    if window is not None and window["state"] == "running":
        return maintenance.refusal_page(
            window,
            maintenance.cached_frame(engine_of(request)),
            request.headers.get("accept-language"),
        )
    wait = BY_ADDRESS.hit(origin_of(request).limit_key)
    if wait:
        raise rate_limited(wait)
    shelled = None
    if inside_shell is not None and request.query_params.get("as") != "public":
        parts = _shell_frame(request, page.body)
        filled, frame = parts if parts is not None else (page.body, None)
        shelled = inside_shell(filled, frame)
    if shelled is not None:
        # The shell's files change with a deploy: its digest is part of the tag.
        tag = '"' + hashlib.sha256(shelled).hexdigest() + '"'
        candidates = request.headers.get("if-none-match", "").split(",")
        # The frame's words follow `?lang` and the reader's language, so the answer varies by both.
        wrapped = {
            "Cache-Control": PUBLIC_CACHE,
            "ETag": tag,
            "Vary": "Cookie, Accept-Language",
            **_robots(page),
        }
        if any(c.strip() == "*" or c.strip().removeprefix("W/") == tag for c in candidates):
            return Response(status_code=304, headers=wrapped)
        if request.method == "HEAD":
            return Response(media_type="text/html", headers=wrapped)
        return Response(shelled, media_type="text/html", headers=wrapped)
    framed = _in_frame(request, page.body)
    if framed is not None:
        # The frame is put around the stored page now (§16.7.5): the landing page's setting,
        # the legal pages, the counters, the visitor's language and the stylesheets' digests
        # all change the answer, so its tag is that of the bytes served, banner included.
        served = maintenance.with_banner(framed, window)
        tag = etag_of(served)
        headers = {
            "Cache-Control": PUBLIC_CACHE,
            "ETag": tag,
            "Vary": "Cookie, Accept-Language",
            "Content-Security-Policy": FRAMED_CSP,
            "X-Content-Type-Options": "nosniff",
            **_robots(page),
        }
    else:
        # The banner of an upcoming window is part of the answer, and so of its tag: a cache
        # holding the page from before (or after) the window gets it again, not a 304.
        served = maintenance.with_banner(page.body, window)
        tag = maintenance.etag(page.etag, window)
        headers = {
            "Cache-Control": PUBLIC_CACHE,
            "ETag": tag,
            "Vary": "Cookie",
            "Content-Security-Policy": CSP,
            "X-Content-Type-Options": "nosniff",
            **_robots(page),
        }
    candidates = request.headers.get("if-none-match", "").split(",")
    if any(c.strip() == "*" or c.strip().removeprefix("W/") == tag for c in candidates):
        return Response(status_code=304, headers=headers)
    if request.method == "HEAD":
        return Response(media_type="text/html", headers=headers)
    return HTMLResponse(served, headers=headers)


def _language_query(request: Request, extra: list[tuple[str, str]] | None = None) -> str:
    """The query the footer's language links keep, as `js/site-chrome.js` does: every pair
    the request already has, including repeated keys, except `lang` itself (each link then
    sets `lang=`). `extra` is added first for a key the request does not already carry
    (`as=public` on a stored page served in the frame)."""
    from urllib.parse import quote

    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for key, value in request.query_params.multi_items():
        if key == "lang":
            continue
        pairs.append((key, value))
        seen.add(key)
    if extra:
        pairs = [(key, value) for key, value in extra if key not in seen] + pairs
    return "&".join(f"{quote(key, safe='')}={quote(value, safe='')}" for key, value in pairs)


def _in_frame(request: Request, body: str) -> str | None:
    """The stored page in the frame of the pages without a session (§16.7.5), from the frame's
    inputs as they are now; None for a stored page of another shape, served bare."""
    with engine_of(request).begin() as conn:
        return render.stored_in_frame(
            body,
            inputs=render.frame_inputs(conn),
            lang=request.query_params.get("lang"),
            accept_language=request.headers.get("accept-language"),
            query=_language_query(request, extra=[("as", "public")]),
        )


def _shell_frame(request: Request, body: str) -> tuple[str, render.Frame] | None:
    """The landing page's header and footer for a stored page that comes inside the app shell
    (tsk-d0ktrdakakhp): from the frame's inputs as they are now and in the visitor's language
    (`?lang`, else the reader's), as `_in_frame` makes them for `?as=public`, so the shell's
    first byte already holds the links a visitor needs and `js/site-chrome.js` only takes
    them over. None for a stored page of another shape. Three differences from `_in_frame`'s:
    Sign in comes back to this page (`?next=`, as the dashboard's header link does, §16.7.5);
    a link that is a bare query (the footer's languages) is this page's own path first, which
    the shell's `<base href="/assets/">` would otherwise lead into `/assets/`, and it keeps the
    page's other query (`report=`, and so on), as `js/site-chrome.js` does; and the theme
    switch is in the header visible and disabled, without `landing.js`, which the shell must
    not load (its own script draws a working switch). Each served element carries
    `data-served-path` of this page, so a later drawing can rewrite the route's links if
    the chrome read fails after a move. The returned body is `body` with the
    hero's call-to-action slot filled from the model, a plain link, so a visitor without
    script can follow it."""
    from urllib.parse import quote

    tagged = render.STORED_LANG.search(body)
    if tagged is None:
        return None
    with engine_of(request).begin() as conn:
        inputs = render.frame_inputs(conn)
    model = render.chrome(
        inputs.setting,
        inputs.legal,
        lang=request.query_params.get("lang"),
        accept_language=request.headers.get("accept-language"),
        stats=inputs.stats,
    )
    path = request.url.path
    sign_in = model["header"]["sign_in"]
    if sign_in is not None and sign_in["href"].split("?")[0].split("#")[0] == "/login":
        address, _, place = sign_in["href"].partition("#")
        joiner = "&" if "?" in address else "?"
        sign_in["href"] = f"{address}{joiner}next={quote(path, safe='')}" + (
            f"#{place}" if place else ""
        )
    # The theme switch stands in the header, without landing.js (the shell has its own
    # script), visible and disabled, so a visitor without script still has the layout slot
    # and no focusable control that does nothing.
    frame = render.public_frame(
        model,
        unescape(tagged["lang"]),
        theme=True,
        theme_script=False,
        query=_language_query(request),
    )
    own = escape(path, quote=True)
    frame = frame._replace(footer=frame.footer.replace('href="?', f'href="{own}?'))
    attr = f' data-served-path="{own}"'
    frame = frame._replace(
        header=frame.header.replace("<header ", f"<header{attr} ", 1),
        footer=frame.footer.replace("<footer ", f"<footer{attr} ", 1),
    )
    return render.with_hero_cta(body, model), frame


def read(request: Request, path: str) -> Response:
    """`GET /public/pages/{path}`: the `data` stored with the page, the same for everyone. The
    session and the credentials of the request are never looked at (§16.9)."""
    if not settings_of(request).public_pages:
        raise not_found()
    wait = BY_ADDRESS.hit(origin_of(request).limit_key)
    if wait:
        raise rate_limited(wait)
    with engine_of(request).begin() as conn:
        page = get(conn, f"/{path}")
    if page is None or page.view is None:
        raise not_found()
    payload = json.dumps(
        {"path": page.path, "kind": page.view, "data": page.data},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    tag = etag_of(payload)
    headers = {
        "Cache-Control": PUBLIC_CACHE,
        "ETag": tag,
        "X-Content-Type-Options": "nosniff",
    }
    candidates = request.headers.get("if-none-match", "").split(",")
    if any(c.strip() == "*" or c.strip().removeprefix("W/") == tag for c in candidates):
        return Response(status_code=304, headers=headers)
    return Response(payload, media_type="application/json", headers=headers)


# --- the engine: rendering again and taking off --------------------------------------------


@dataclass(frozen=True)
class Page:
    """One rendered address: the HTML, a digest of the inputs it was made from, when those
    inputs last changed (the `lastmod` of the sitemap, not the time of a render), and what a
    visitor's dashboard reads of it: `view`, the `kind` of the answer, and `data` (§16.9)."""

    path: str
    body: str
    inputs: str
    lastmod: datetime
    view: str
    data: dict[str, Any]
    indexed: bool = True  # false: `noindex` and out of the sitemap (§16.9)


def page(
    hub: Settings,
    path: str,
    title: str,
    content: str,
    inputs: Sequence[str],
    view: str,
    data: dict[str, Any],
    *,
    indexed: bool = True,
    styled: bool = False,
) -> Page:
    """The `Page` of one address from its `content` (the kinds' common ending): the document in
    the frame's markup with the canonical link on the hub's public address, `lastmod` now, and
    `inputs` as the digest of what the page was made from: `path`, the `inputs` given (what
    shows in the page besides its `content`, the name for one) and `content`, joined by NUL.
    `styled` is for a page not in the dashboard's design (`render.page_document`)."""
    digest = hashlib.sha256("\x00".join((path, *inputs, content)).encode())
    return Page(
        path=path,
        body=render.page_document(
            lang="en",
            title=title,
            canonical=f"{hub.public_url.rstrip('/')}{path}",
            content=content,
            indexed=indexed,
            styled=styled,
        ),
        inputs=digest.hexdigest(),
        lastmod=clock.now(),
        view=view,
        data=data,
        indexed=indexed,
    )


class Targets(Protocol):
    """Which targets of a kind exist, by id in order; with `among`, only those of these ids,
    by the same rule: a keyed read for one candidate instead of the whole list."""

    def __call__(self, conn: Connection, among: Collection[str] | None = None) -> list[str]: ...


def only(column: Any, among: Collection[str] | None) -> tuple[Any, ...]:
    """The condition `targets` adds for `among`: none without it."""
    return () if among is None else (column.in_(list(among)),)


@dataclass(frozen=True)
class Kind:
    """A kind of page: how to render the pages of one target (a person, a project, …), and
    which targets exist. `render` returns no page for a target that is not public."""

    name: str
    render: Callable[[Connection, Settings, str], list[Page]]
    targets: Targets
    # The pages of other kinds that show this target (a person on the pages of their
    # projects): `touch` renders them again with it, `(kind, target_id)` each.
    dependents: Callable[[Connection, str], list[tuple[str, str]]] | None = None
    # What the worker fetches before its renders, outside any transaction: a render itself
    # never touches the network.
    prepare: Callable[[Engine, Settings], None] | None = None


KINDS: dict[str, Kind] = {}
_hub: Settings | None = None
_RENDERS = "public_pages.after_commit"


def register(kind: Kind) -> None:
    if kind.name in KINDS:
        raise ValueError(f"public page kind {kind.name} is registered twice")
    KINDS[kind.name] = kind


def configure(hub: Settings | None) -> None:
    """The settings `touch` reads: the write paths do not carry them."""
    global _hub
    _hub = hub


def serving() -> bool:
    """Whether this process serves public pages (`MAITY_PUBLIC_PAGES`), as `touch` reads it:
    false before any settings are configured, so a reader that asks fails closed."""
    return _hub is not None and _hub.public_pages


def refresh(
    conn: Connection, hub: Settings, kind: str, target_id: str, *, fresh: bool = False
) -> None:
    """Render the pages of one target again, in the caller's transaction. A page whose inputs
    are the digest stored is left as it is (its ETag and `lastmod` stay); one whose inputs
    changed is replaced, as is one an earlier version rendered (`FORMAT`); one that is no
    longer rendered is deleted, and so is every page of the target when a later version
    rendered one of them, which this process never replaces. A render that fails takes
    the target's pages off: nothing stale is served for the sake of a bug. A render over
    `public_pages_render_seconds` writes nothing and keeps the pages stored, which no removal
    can be in since `touch` deleted them first; at a start (`fresh`), over a row of an earlier
    format and for a page it no longer makes it deletes them as a failed one. `fresh`: also
    replaced when only the HTML differs, as after a new version rendering the same inputs
    (`startup`). Under a lock per target (`_target_lock`), so two processes or threads rendering
    it together (every pod at its start, a change, the worker and the snapshot thread) write it
    one after the other, and a takedown waits for a render that read the target before it."""
    _target_lock(conn, f"public_page:{kind}:{target_id}")
    existing = {
        row.path: row
        for row in conn.execute(
            select(
                t.public_page.c.path,
                t.public_page.c.body if fresh else literal(None).label("body"),
                t.public_page.c.inputs,
                t.public_page.c.view,
                t.public_page.c.data,
                t.public_page.c.indexed,
                t.public_page.c.lastmod,
            ).where(t.public_page.c.kind == kind, t.public_page.c.target_id == target_id)
        )
    }
    if any(format_of(row.inputs) > FORMAT for row in existing.values()):
        # A later version of the hub rendered this target: its pages are never replaced by an
        # earlier one's, nor kept while this one would not take a removal off them. Off, then;
        # the later version renders the target first, as every target without a stored page.
        log.info("the public pages of %s %s are a later version's; taken off", kind, target_id)
        remove(conn, kind, target_id)
        return
    started = time.monotonic()
    try:
        with conn.begin_nested():
            rendered = KINDS[kind].render(conn, hub, target_id)
    except Exception:
        log.exception("rendering the public pages of %s %s failed; taken off", kind, target_id)
        remove(conn, kind, target_id)
        return
    took = time.monotonic() - started
    if took > hub.public_pages_render_seconds:
        # Over the limit: none of this render's pages is written (§16.9). Its target keeps
        # the page of its last render within the limit, which can only lack what came since:
        # a change that takes anything off a page deleted it before this render (`touch`).
        # Not at a start (`fresh`) and not over a row of an earlier format, since nothing
        # rendered under an earlier state is served; nor a page the render no longer makes
        # (hub/context/public-pages.md 5fef8a4f). A render that makes none of the stored
        # paths keeps no page, so it is logged as taken off.
        gone = existing.keys() - {page.path for page in rendered}
        kept = (
            not fresh
            and bool(existing)
            and gone != existing.keys()
            and all(format_of(row.inputs) == FORMAT for row in existing.values())
        )
        if kept:
            outcome = "the last page kept"
        elif existing:
            outcome = "taken off"
        else:
            outcome = "not stored until a render within the limit"
        log.warning(
            "rendering the public pages of %s %s took %.1f s, over the limit of %d s; %s",
            kind,
            target_id,
            took,
            hub.public_pages_render_seconds,
            outcome,
        )
        if not kept:
            remove(conn, kind, target_id)
            return
        if gone:
            conn.execute(delete(t.public_page).where(t.public_page.c.path.in_(gone)))
        return
    for page in rendered:
        stored = existing.get(page.path)
        inputs = stamped(page.inputs)
        # A row of an earlier format has other `inputs`, so it is rendered again.
        same_inputs = stored is not None and stored.inputs == inputs
        if (
            stored is None
            or not same_inputs
            or (stored.view, stored.data, stored.indexed) != (page.view, page.data, page.indexed)
            or (fresh and stored.body != page.body)
        ):
            put(
                conn,
                path=page.path,
                kind=kind,
                target_id=target_id,
                body=page.body,
                inputs=inputs,
                # `data` alone changing is nothing a crawler reads: the sitemap's date stays.
                lastmod=stored.lastmod if stored is not None and same_inputs else page.lastmod,
                view=page.view,
                data=page.data,
                indexed=page.indexed,
            )
    gone = existing.keys() - {page.path for page in rendered}
    if gone:
        conn.execute(delete(t.public_page).where(t.public_page.c.path.in_(gone)))


def touch(
    conn: Connection,
    kind: str,
    target_id: str,
    *,
    removal: bool = True,
    dependents: bool = True,
    others: Callable[[], Sequence[tuple[str, str]]] | None = None,
) -> None:
    """An input of the target's pages changed, in the transaction that changed it. A change
    that takes anything off a page (`removal`, the default) renders it again at once under
    either mode; under `on_change` so does every other change; under `interval` a new entry or
    a count waits for the next run (§16.9). Nothing happens while the instance serves no
    pages. `dependents=False` renders the target's own pages only, for a change that no other
    page shows: a project's dependents are every card page of the project, too many to render
    while the caller holds the project row (hub/context/public-pages.md 721bcdfa). `others`, when
    given, lists the dependents in place of the kind's own, read only when pages are rendered:
    those a change of one member reaches (`public_projects.member_dependents`, fe966f9c)."""
    from maity_hub import events

    hub = _hub
    if hub is None or not hub.public_pages:
        return
    if not (removal or hub.public_pages_render == "on_change"):
        return
    of_kind = KINDS[kind].dependents if dependents else None
    pages = list(others()) if others else of_kind(conn, target_id) if of_kind else []
    targets = [(kind, target_id), *pages]
    if not events.in_transaction(conn):  # a caller with a plain `engine.begin()`
        if removal:
            # Off before the render, as below: a render over the limit keeps what is stored
            # (`refresh`), and nothing stored may hold what this change took off.
            for other, other_id in sorted(set(targets)):
                _target_lock(conn, f"public_page:{other}:{other_id}")
                remove(conn, other, other_id)
        for other, other_id in targets:
            refresh(conn, hub, other, other_id)
        return
    if removal:
        # Off in the writer's transaction, so nothing removed is served for a moment; the
        # render follows the commit. Under the target's lock, so a render of it that is still
        # running writes its page before this delete, not after it; in one order, so two writers
        # cannot each wait for the other.
        for other, other_id in sorted(set(targets)):
            _target_lock(conn, f"public_page:{other}:{other_id}")
            remove(conn, other, other_id)
    _render_after_commit(conn, hub, targets)


def _render_after_commit(conn: Connection, hub: Settings, targets: list[tuple[str, str]]) -> None:
    """Render `targets` once the caller's `events.transaction` has committed, each in a
    transaction of its own, so no render runs while the writer holds its locks: a project's
    row, and on SQLite the database's one write lock. Each target once per transaction."""
    from maity_hub import events

    scratch = events.scratch(conn)
    queued: dict[tuple[str, str], None] | None = scratch.get(_RENDERS)
    if queued is None:
        queued = scratch[_RENDERS] = {}
        engine = conn.engine
        pending = queued

        def render() -> None:
            for other, other_id in pending:
                with engine.begin() as fresh:
                    refresh(fresh, hub, other, other_id)

        events.on_commit(conn, render)
    for target in targets:
        queued.setdefault(target, None)


def render_all(
    engine: Engine,
    hub: Settings,
    stop: worker_runs.Stopping | None = None,
    *,
    fresh: bool = False,
    budget: float | None = None,
) -> list[tuple[str, str]]:
    """Every page of every kind from the inputs as they are now: the targets that exist are
    rendered again, the pages of targets that no longer exist are deleted (`fresh`: see
    `refresh`). With a `budget` in seconds, the targets not reached within it are not
    rendered: their pages are deleted, and they are returned."""
    started = time.monotonic()
    skipped: list[tuple[str, str]] = []
    for kind in KINDS.values():
        with engine.begin() as conn:
            ids = kind.targets(conn)
        for target_id in ids:
            if stop is not None and stop.is_set():
                return skipped
            if budget is not None and time.monotonic() - started > budget:
                skipped.append((kind.name, target_id))
                continue
            with engine.begin() as conn:
                refresh(conn, hub, kind.name, target_id, fresh=fresh)
        with engine.begin() as conn:
            stored = set(
                conn.execute(
                    select(t.public_page.c.target_id).where(t.public_page.c.kind == kind.name)
                ).scalars()
            )
            # The targets as they are now, not the pass's own list: one that turned public
            # meanwhile has its page from `on_change`, which this must not delete.
            gone = stored - set(kind.targets(conn))
        # Each candidate is decided again under the lock `refresh` and `touch` take, in a
        # transaction of its own that holds no other lock: on PostgreSQL a target can be
        # switched off and on again between the reads above (READ COMMITTED), its new page
        # rendered after the commit. A render that held the lock has committed when this reads
        # again; one that waits for it renders after this delete. One lock at a time, because a
        # writer may take several targets' locks in an order of its own across its transaction
        # (an organisation's suspension touches its projects one after the other, each with its
        # cards), and a batch held here could close a cycle with it.
        for target_id in sorted(gone):
            with engine.begin() as conn:
                _target_lock(conn, f"public_page:{kind.name}:{target_id}")
                if not kind.targets(conn, [target_id]):  # keyed: one candidate, not every target
                    remove(conn, kind.name, target_id)
    if skipped:
        with engine.begin() as conn:
            for kind_name, target_id in skipped:
                remove(conn, kind_name, target_id)
        log.warning(
            "%d public page targets were not rendered within %.0f s; taken off until rendered",
            len(skipped),
            budget,
        )
    return skipped


def startup(engine: Engine, hub: Settings) -> None:
    """When the instance serves pages, every page is rendered again before this process serves
    any, so nothing made under an earlier state is (§16.9). Page by page, never cleared first:
    the other processes and pods serving meanwhile find the old page or the new one, never
    none (hub/context/replicas.md, "Several workers per pod"). No further target is taken up
    after `public_pages_startup_seconds`: the pages of the targets not reached by then are
    deleted, and a worker renders them first. A target taken up before still waits for its
    lock and renders to the end, so this does not bound the start. The worker's first pass
    renders every target without a stored page, so it does not matter which process did the
    start (with `MAITY_WORKERS` above 1, the supervisor's parent, which runs no worker)."""
    configure(hub)
    if not hub.public_pages:
        return
    with engine.begin() as conn:  # a kind this version no longer renders
        conn.execute(delete(t.public_page).where(t.public_page.c.kind.not_in(list(KINDS))))
    render_all(engine, hub, fresh=True, budget=hub.public_pages_startup_seconds)


def _unrendered(conn: Connection, kind: Kind) -> list[str]:
    """The targets of `kind` without a stored page: the ones the start did not reach, in
    whichever process it ran, and the ones that are not public."""
    stored = set(
        conn.execute(
            select(t.public_page.c.target_id).where(t.public_page.c.kind == kind.name)
        ).scalars()
    )
    return [target_id for target_id in kind.targets(conn) if target_id not in stored]


class Worker:
    """Renders every page again every `public_pages_interval_hours`: the safety net under
    `on_change`, the way new entries and counts arrive under `interval` (§16.9)."""

    def __init__(self, engine: Engine, hub: Settings, interval: float | None = None) -> None:
        self.engine = engine
        self.hub = hub
        self.interval = hub.public_pages_interval_hours * 3600.0 if interval is None else interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not self.hub.public_pages:
            return
        self._thread = threading.Thread(target=self._run, name="maity-public-pages", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _prepare(self) -> list[Kind]:
        kinds = [kind for kind in KINDS.values() if kind.prepare is not None]
        for kind in kinds:
            assert kind.prepare is not None
            kind.prepare(self.engine, self.hub)
        return kinds

    def _run(self) -> None:
        # What a kind prepares lives in this process's memory, and the start cleared its pages:
        # every process reads once, outside the pass that only one replica of them claims.
        try:
            # What the start did not reach; a kind that prepares renders every target below.
            for kind in [kind for kind in KINDS.values() if kind.prepare is None]:
                with self.engine.connect() as conn:
                    missing = _unrendered(conn, kind)
                for target_id in missing:
                    if self._stop.is_set():
                        return
                    with self.engine.begin() as conn:
                        refresh(conn, self.hub, kind.name, target_id, fresh=True)
            for kind in self._prepare():
                with self.engine.connect() as conn:
                    ids = kind.targets(conn)
                for target_id in ids:
                    with self.engine.begin() as conn:
                        refresh(conn, self.hub, kind.name, target_id)
        except Exception:
            log.exception("preparing the public pages failed")
        while not self._stop.wait(self.interval):
            try:
                with worker_runs.claim(
                    self.engine, "public-pages", self.interval, self._stop
                ) as held:
                    if held is not None:
                        self._prepare()
                        render_all(self.engine, self.hub, held)
            except Exception:
                log.exception("rendering the public pages again failed")
