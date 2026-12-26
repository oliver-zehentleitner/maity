"""The registration's link page (docs/api.md §2.7.1 steps 5 and 6), outside the API, on the
public host only.

The mail's link proves the mailbox, the form proves the person who asked: the password
chosen at registration, the handle, the display name and, when the instance has terms,
their acceptance. A `GET` changes nothing and sets only the form cookie, since mail
scanners open links before the human does; the account is made by the `POST`, which needs
the form field next to that cookie and a `Sec-Fetch-Site` of `same-origin`. A link that
does not work is one page, `not_found`, never saying why (§18.6).
"""

from __future__ import annotations

import hmac
import secrets
from html import escape
from typing import Any, NamedTuple
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import Connection, select

from maity_hub import (
    catalog,
    clock,
    landing,
    link_frame,
    models,
    registration,
    registration_accounts,
    registration_mail,
    visitor_language,
)
from maity_hub import tables as t
from maity_hub.auth import sessions
from maity_hub.auth.caller import SESSION_COOKIE, require_secure_transport
from maity_hub.codes import digest
from maity_hub.deps import engine_of, origin_of, settings_of
from maity_hub.errors import ApiError, rate_limited
from maity_hub.frame import FrameInputs, frame_inputs
from maity_hub.mail import address as addresses
from maity_hub.notifications import tokens
from maity_hub.routes.auth import LOGIN_BY_ADDRESS, end_presented, set_session_cookies

page_router = APIRouter()

FORM_COOKIE = "maity_form"
FORM_PATH = "/mail/register"
FORM_FOR = 600  # seconds the form cookie lives
BODY_MAX = 8192
# "Register again" (tsk-pxc5cx4hgb0y): a refused password, an expired or voided link leave the
# person no way forward on this page, while a new registration of the address works (§2.7.1,
# the newest link replaces the earlier one). The address goes to the sign-up page in a short
# cookie its script reads and removes, never in the sign-up page's address.
AGAIN_COOKIE = "maity_register_again"
AGAIN_PATH = "/register"
AGAIN_FOR = 600  # seconds: long enough to follow the link, gone soon after
# The handle's syntax (`models.HANDLE_PATTERN`) as an HTML `pattern`: the page has no script
# (§16.7.5), so the browser's own check and the door's stylesheet show the rule while it is typed.
# The browser anchors a `pattern` itself and compiles it with the `v` flag, where a bare `-` in a
# class is a syntax error that drops the check: hence no `^…$`, and `\-`.
HANDLE_PATTERN = models.HANDLE_PATTERN.removeprefix("^").removesuffix("$").replace("-]", "\\-]")
# What the form asks beside the password: everything for a registration of §2.7.1.
ASKS_ALL = frozenset({"handle", "display_name", "terms"})


def asks_of(row: Any, terms: dict[str, str] | None, handle_refused: bool = False) -> frozenset[str]:
    """What the form asks of this pending registration. A provider sign-up's page took the
    handle, the display name and the terms already (§2.11.3): its completion asks for the
    password again, for a new handle only when the chosen one is taken at completion, and for
    the terms only when the instance's version is no longer the one that page accepted (§2.7.2).
    Such a registration is told by its handle: its identity may have been stripped (§2.11.1)."""
    if row.handle is None:
        return ASKS_ALL
    asks = {"handle"} if handle_refused else set()
    if terms is not None and terms["version"] != row.terms_version:
        asks.add("terms")
    return frozenset(asks)


def _frame_read(request: Request) -> FrameInputs:
    with engine_of(request).begin() as conn:
        return frame_inputs(conn)


def _html(
    frame: FrameInputs,
    request: Request,
    body: str,
    title: str,
    status: int = 200,
    *,
    lang: str = "en",
) -> HTMLResponse:
    """The page in the landing page's header and footer around the door (§16.7.5), as the mail
    link pages are, with their headers (`link_frame.HEADERS`): the token is in the address and
    the form holds a password, so nothing that carries either may leak in a `Referer` or sit in
    a cache; the door's policy lets the form post only to this page."""
    return link_frame.framed(frame, request, lang, title, body, status)


def _message(
    frame: FrameInputs,
    request: Request,
    title: str,
    text: str,
    status: int,
    lang: str = "en",
) -> HTMLResponse:
    return _html(
        frame, request, f"<h1>{escape(title)}</h1><p>{escape(text)}</p>", title, status, lang=lang
    )


def _dead(frame: FrameInputs, request: Request) -> HTMLResponse:
    """Invalid, expired, used or voided: one page, `not_found`, never which (§18.6). Nobody is
    known here, so it is in the browser's language, as the sign-in link's dead page (§16.7.5)."""
    lang = visitor_language.choose_language(
        list(landing.LANGUAGES), "en", None, request.headers.get("accept-language")
    )
    words = catalog.section("register_page", lang)
    body = f"<h1>{escape(words['dead'])}</h1><p>{escape(words['dead'])}</p>" + _again(
        words, words["again_dead"], None, button=True
    )
    return _html(frame, request, body, words["dead"], 404, lang=lang)


def _again(
    words: dict[str, str], sentence: str, next_path: str | None, *, button: bool = False
) -> str:
    """The way forward when this link cannot make the account: the sign-up page, with the
    sentence that says why that works (the newest mail's link replaces the earlier one). A
    button where it is the page's only way on, a link under the password the form refused,
    where typing it again is the other. The registration's `next` goes along where it is more
    than the start page, so an invitation's sign-up stays one (§3.4); the frame adds `?lang=`."""
    href = AGAIN_PATH
    if (
        next_path
        and next_path != "/"
        and next_path.startswith("/")
        and not next_path.startswith("//")
    ):
        href += "?next=" + quote(next_path, safe="/")
    look = ' class="btn btn-secondary"' if button else ""
    return (
        f'<p class="hint register-again-why">{escape(sentence)}</p>'
        f'<p class="register-again"><a{look} href="{escape(href)}">'
        f"{escape(words['again'])}</a></p>"
    )


def _set_again_cookie(response: Response, request: Request, address: str) -> None:
    """The address for the sign-up page's field: readable by its script, which removes it, sent
    only to `/register`, and gone after ten minutes. The person saw the address on this page."""
    response.set_cookie(
        AGAIN_COOKIE,
        quote(address, safe=""),  # percent-encoded: a cookie value with no quotes to strip
        max_age=AGAIN_FOR,
        path=AGAIN_PATH,
        secure=origin_of(request).tls,
        httponly=False,
        samesite="strict",
    )


def _humans_only(request: Request) -> None:
    if request.headers.get("authorization"):  # an agent's or a runner's credential
        raise ApiError(403, "forbidden", "only a person registers", {"reason": "humans_only"})


def _pending(conn: Connection, request: Request, token: str) -> tuple[Any, dict[str, Any]] | None:
    """The pending registration the link names, when the link still works: signed by the
    hub, not expired, not used or voided, and its nonce the one the registration kept."""
    payload = tokens.read(settings_of(request).mail.signing_key, token)
    if payload is None or payload.get("p") != "register":
        return None
    row = conn.execute(
        select(t.pending_registration).where(t.pending_registration.c.id == payload.get("i"))
    ).first()
    if (
        row is None
        or row.voided_at is not None
        or row.expires_at <= clock.now()
        or payload.get("x") != int(row.expires_at.timestamp())
        or not row.nonce_hash
        or not hmac.compare_digest(digest(str(payload.get("n"))), row.nonce_hash)
    ):
        return None
    return row, payload


def _terms(conn: Connection, request: Request) -> dict[str, str] | None:
    hub = settings_of(request)
    env = hub.registration or registration.RegistrationEnvironment()
    found = registration.resolve(
        conn, env, registration.mail_ready(conn, hub), hub.public_url
    ).value("terms")
    return found if isinstance(found, dict) else None


def _terms_field(hub: Any, nonce: str, terms: dict[str, str] | None) -> str:
    """The version the person saw, signed together with the registration's nonce (§2.7.2)."""
    if terms is None:
        return ""
    return tokens.make(hub.mail.signing_key, {"p": "terms", "n": nonce, "v": terms["version"]})


def _seen_terms(hub: Any, nonce: str, signed: str) -> str | None:
    found = tokens.read(hub.mail.signing_key, signed) if signed else None
    if found is None or found.get("p") != "terms" or found.get("n") != nonce:
        return None
    version = found.get("v")
    return version if isinstance(version, str) else None


def _form(
    frame: FrameInputs,
    request: Request,
    words: dict[str, str],
    *,
    lang: str,
    address: str,
    form_value: str,
    terms: dict[str, str] | None,
    terms_field: str,
    given: dict[str, str],
    errors: dict[str, str],
    notice: str | None = None,
    again: str | None = None,
    status: int = 200,
    asks: frozenset[str] = ASKS_ALL,
) -> HTMLResponse:
    """The completion form: the password always, and of the handle, the display name and the
    terms those in `asks` (a provider registration's page asks only what it lacks, §2.11.3)."""

    def error(name: str, hints: tuple[str, ...] = ()) -> tuple[str, str]:
        """The field's error under it, and the attributes that tie the field to it and to its
        hints."""
        problem = errors.get(name)
        described = " ".join(((f"{name}-error",) if problem else ()) + hints)
        tied = (' aria-invalid="true"' if problem else "") + (
            f' aria-describedby="{described}"' if described else ""
        )
        if not problem:
            return "", tied
        return f'<p class="error" id="{name}-error" role="alert">{escape(problem)}</p>', tied

    def row(name: str, label: str, kind: str, extra: str = "", hints: tuple[str, ...] = ()) -> str:
        shown = "" if kind == "password" else escape(given.get(name, ""))
        message, tied = error(name, hints)
        return (
            f'<label for="{name}">{escape(label)}</label>'
            f'<input id="{name}" name="{name}" type="{kind}" value="{shown}" required '
            f"{extra}{tied}>{message}"
        )

    box = ""
    if terms is not None and "terms" in asks:
        message, tied = error("terms")
        box = (
            '<p class="check"><label>'
            f'<input name="terms_accepted" type="checkbox" value="1"{tied}> '
            f"<span>{escape(words['terms'].format(url=terms['url'], version=terms['version']))}"
            "</span></label></p>" + message
        )
    body = (
        f"<h1>{escape(words['title'])}</h1>"
        f'<p class="intro">{escape(words["intro"].format(address=address))}</p>'
        + (f'<p class="note" role="alert">{escape(notice)}</p>' if notice else "")
        + '<form method="post">'
        + row("password", words["password"], "password", 'autocomplete="current-password"')
        + (again or "")
        # The rule beside the field, and a word while what is typed breaks it (an upper-case
        # letter first of all): the door's stylesheet shows `handle-check` for an invalid,
        # non-empty field, since the page has no script. Nothing is lower-cased for the person.
        + (
            row(
                "handle",
                words["handle"],
                "text",
                'autocomplete="username" autocapitalize="none" spellcheck="false" maxlength="31" '
                f'pattern="{HANDLE_PATTERN}" placeholder=" "',
                ("handle-rule",),
            )
            + f'<p class="hint" id="handle-rule">{escape(words["handle_rule"])}</p>'
            + f'<p class="hint handle-check" id="handle-check">{escape(words["handle_lower"])}</p>'
            if "handle" in asks
            else ""
        )
        + (
            row("display_name", words["display_name"], "text", 'autocomplete="name"')
            if "display_name" in asks
            else ""
        )
        + f'<p class="note">{escape(words["public"])}</p>'  # §2.7.1, profiles are public
        + box
        # §2.7.1 step 5, §5.1 "Experiment notice": above the button, terms or not; it asks for
        # nothing of its own.
        + f'<p class="experiment-notice" role="note">{escape(words["experiment"])}</p>'
        + f'<input type="hidden" name="form" value="{escape(form_value)}">'
        + (
            f'<input type="hidden" name="terms_seen" value="{escape(terms_field)}">'
            if "terms" in asks
            else ""
        )
        + f'<button type="submit" class="btn btn-primary">{escape(words["button"])}</button></form>'
    )
    return _html(frame, request, body, words["title"], status, lang=lang)


def _set_form_cookie(response: Response, request: Request, value: str) -> None:
    response.set_cookie(
        FORM_COOKIE,
        value,
        max_age=FORM_FOR,
        path=FORM_PATH,
        secure=origin_of(request).tls,
        httponly=True,
        samesite="strict",
    )


@page_router.get("/mail/register/{token}")
def register_page(token: str, request: Request) -> Response:
    _humans_only(request)
    hub = settings_of(request)
    require_secure_transport(origin_of(request), hub.allow_plain_http)
    with engine_of(request).begin() as conn:
        frame = frame_inputs(conn)
        found = _pending(conn, request, token)
        if found is None:
            return _dead(frame, request)
        row, payload = found
        terms = _terms(conn, request)
    form_value = secrets.token_urlsafe(24)
    lang = registration_mail.language_of(row.interface_language or row.language, "register_page")
    page = _form(
        frame,
        request,
        catalog.section("register_page", lang),
        lang=lang,
        address=row.address,
        form_value=form_value,
        terms=terms,
        terms_field=_terms_field(hub, str(payload["n"]), terms),
        given={},
        errors={},
        asks=asks_of(row, terms),
    )
    _set_form_cookie(page, request, form_value)
    return page


def _read_form(raw: bytes) -> dict[str, str]:
    parsed = parse_qs(raw.decode("utf-8", errors="replace"), keep_blank_values=True)
    return {name: values[0] for name, values in parsed.items() if values}


def _session_cookies(
    response: Response, request: Request, session_id: str, csrf: str, device: str | None
) -> None:
    """The cookies of a completed sign-in, as the login sets them, and the form cookie gone."""
    set_session_cookies(response, request, session_id, csrf, device)
    response.delete_cookie(
        FORM_COOKIE,
        path=FORM_PATH,
        secure=origin_of(request).tls,
        httponly=True,
        samesite="strict",
    )


class Outcome(NamedTuple):
    done: registration_accounts.Completion
    row: Any
    payload: dict[str, Any]
    terms: dict[str, str] | None
    device: str | None  # the device cookie's new value, when this browser needs one
    frame: FrameInputs  # the frame of the pages without a session (§16.7.5)


def _names(hub: Any, row: Any, payload: dict[str, Any], fields: dict[str, str]) -> dict[str, Any]:
    """The handle, the display name and the terms the completion goes by: the form's, or for a
    provider sign-up (§2.11.3) what its page took, unless this form asked again (`asks_of`)."""
    signed = fields.get("terms_seen", "")
    seen = _seen_terms(hub, str(payload["n"]), signed)
    if row.handle is None:
        return {
            "handle": fields.get("handle", "").strip(),
            "display_name": fields.get("display_name", "").strip(),
            "terms_seen": seen,
            "terms_accepted": fields.get("terms_accepted") == "1",
        }
    return {
        "handle": fields["handle"].strip() if "handle" in fields else (row.handle or ""),
        "display_name": row.display_name or "",
        # The version the sign-up page accepted, unless this form showed the terms anew.
        "terms_seen": seen if signed else row.terms_version,
        "terms_accepted": fields.get("terms_accepted") == "1" if signed else True,
    }


def _complete(request: Request, token: str, fields: dict[str, str]) -> Outcome | None:
    """The completion in its own transaction, which commits what a refusal leaves behind
    (a wrong password counted, a pending registration voided)."""
    hub = settings_of(request)
    origin = origin_of(request)
    addresses.prepare(engine_of(request), hub.secret_key)  # before the locks' transaction
    with engine_of(request).begin() as conn:
        found = _pending(conn, request, token)
        if found is None:
            return None
        row, payload = found
        env = hub.registration or registration.RegistrationEnvironment()
        names = _names(hub, row, payload, fields)
        done = registration_accounts.complete(
            conn,
            lambda c: registration.resolve(c, env, registration.mail_ready(c, hub), hub.public_url),
            row.id,
            password=fields.get("password", ""),
            **names,
            source=origin.address,
            secret_key=hub.secret_key,
            user_agent=request.headers.get("user-agent"),
        )
        device = None
        if done.kind == "created":
            assert done.human_id is not None
            # A browser that holds a session, of any human, loses it (§2.6.5, session
            # fixation); it is a sign-in, so this browser is known to the human now.
            end_presented(conn, request.cookies.get(SESSION_COOKIE))
            device = sessions.remember_device(
                conn, done.human_id, request.cookies.get(sessions.DEVICE_COOKIE)
            )
        return Outcome(done, row, payload, _terms(conn, request), device, frame_inputs(conn))


@page_router.post("/mail/register/{token}")
async def register_complete(token: str, request: Request) -> Response:
    _humans_only(request)
    hub = settings_of(request)
    require_secure_transport(origin_of(request), hub.allow_plain_http)
    if request.headers.get("sec-fetch-site") != "same-origin":
        raise ApiError(403, "csrf_mismatch", "the form is submitted from its own page")
    raw = await request.body()
    if len(raw) > BODY_MAX:
        raise ApiError(413, "payload_too_large", "the form is too large")
    fields = _read_form(raw)
    cookie = request.cookies.get(FORM_COOKIE, "")
    if not cookie or not hmac.compare_digest(
        cookie.encode("utf-8", "replace"), fields.get("form", "").encode("utf-8", "replace")
    ):
        raise ApiError(403, "csrf_mismatch", "the form is not the one the page gave")
    # Shared with the login (§2.7.3); off the loop.
    wait = await run_in_threadpool(LOGIN_BY_ADDRESS.hit, origin_of(request).limit_key)
    if wait:
        raise rate_limited(wait)
    result = await run_in_threadpool(_complete, request, token, fields)
    if result is None:
        return _dead(await run_in_threadpool(_frame_read, request), request)
    done, row, payload, terms, device, frame = result
    lang = registration_mail.language_of(row.interface_language or row.language, "register_page")
    words = catalog.section("register_page", lang)
    if done.kind == "created":
        assert done.session_id is not None and done.csrf is not None and done.next is not None
        response = RedirectResponse(done.next, status_code=303)
        _session_cookies(response, request, done.session_id, done.csrf, device)
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
    if done.kind == "gone":
        return _dead(frame, request)
    if done.kind == "closed":
        return _message(frame, request, words["title"], words["closed"], 403, lang)
    if done.kind == "later":
        return _message(frame, request, words["title"], words["later"], 503, lang)
    given = {
        # A provider sign-up's handle refused at completion is shown as its page chose it.
        "handle": fields.get("handle", row.handle or ""),
        "display_name": fields.get("display_name", ""),
    }
    errors: dict[str, str] = {}
    notice = None
    status = 400
    again = None
    if done.kind == "wrong_password":
        errors["password"] = words["error_password"]
        again = _again(words, words["again_password"], row.next)
    elif done.kind == "invalid":
        errors = {name: words.get(f"error_{name}_{why}", why) for name, why in done.fields.items()}
        typed = fields.get("handle", "").strip()
        if done.fields.get("handle") == "invalid" and typed != typed.lower():
            errors["handle"] = words["handle_lower"]  # what the field said while it was typed
    elif done.kind == "terms_changed":
        notice, status = words["terms_changed"], 409  # the page asks again, unchecked
    page = _form(
        frame,
        request,
        words,
        lang=lang,
        address=row.address,
        form_value=fields.get("form", ""),
        terms=terms,
        terms_field=_terms_field(hub, str(payload["n"]), terms),
        given=given,
        errors=errors,
        notice=notice,
        again=again,
        status=status,
        asks=asks_of(row, terms, handle_refused="handle" in errors),
    )
    if again is not None:
        _set_again_cookie(page, request, row.address)
    return page
