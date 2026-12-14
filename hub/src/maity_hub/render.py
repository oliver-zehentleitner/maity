"""The pages the hub renders itself as static HTML (docs/api.md §16.7, §16.7.1, §16.7.5, §16.9):
the landing page, the legal pages, the other pages in the landing page's frame (a mail link's
door, the join page, `/explore`, a stored public page around its content) and the stored public
pages themselves.

The frame's pages load the hub's own stylesheets and fonts (`landing_files`,
`frame.frame_sheets`), all the same for every instance and none of them needed to read a page;
the landing page, and a framed page whose policy allows it, also the landing page's one script.
No page has a script of its own. `frame.STYLE` is the inline fallback while a stylesheet is
missing. Each route answers with its own policy (`routes/pages.py`, `public_pages.FRAMED_CSP`,
`DOOR_CSP`). Everything the operator wrote is text: it is escaped, and the Markdown is turned
into elements by the small renderer of `markdown`. The frame around the pages, its model and the
landing page's sections are `frame`'s; the visitor's language is chosen by `visitor_language`.
"""

# ruff: noqa: E501  (the markup is written as strings, one element per line)

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Callable
from html import escape, unescape
from typing import Any
from urllib.parse import quote

from maity_hub import catalog, landing_files
from maity_hub.frame import (
    STYLE,
    Frame,
    FrameInputs,
    _button,
    _carry_language,
    _drawn,
    _frame,
    _landing_footer,
    _model,
    _on_page,
    _site_header,
    public_frame,
)
from maity_hub.landing import LANGUAGE_NAMES
from maity_hub.legal import ADDRESS as LEGAL_ADDRESS
from maity_hub.markdown import markdown
from maity_hub.visitor_language import ordered_languages


def icon_link() -> str:
    """The tab's icon of every page the hub draws itself: Maity's own mark (the dashboard's
    `brand/favicon.svg`, served under `/assets/landing/` so a hub without a dashboard directory
    has it too), never a project's or an instance's logo (tsk-zm9q07tmsrc5). Empty for a hub
    built without the file."""
    address = landing_files.url("brand/favicon.svg")
    if address is None:
        return ""
    return f'<link rel="icon" href="{escape(address, quote=True)}" type="image/svg+xml">'


def _document(
    *,
    lang: str,
    title: str,
    description: str,
    head: str,
    body: str,
    languages: list[str],
    style: str = STYLE,
    icon: bool = True,
) -> str:
    alternates = "".join(
        f'<link rel="alternate" hreflang="{escape(tag)}" href="?lang={escape(tag)}">'
        for tag in languages
        if len(languages) > 1
    )
    meta = f'<meta name="description" content="{escape(description, quote=True)}">'
    return (
        f'<!doctype html><html lang="{escape(lang)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(title)}</title>{meta if description else ''}{head}{alternates}"
        f"{icon_link() if icon else ''}"
        f"{f'<style>{style}</style>' if style else ''}</head><body>{_carry_language(body, lang)}</body></html>"
    )


_SWITCH = re.compile(r'(<a href=")(\?lang=[A-Za-z-]+)(")')


SOCIAL_IMAGE = "/assets/brand/og-image-team.png"


def carry_origin(html: str, variant: str, campaign: str | None, public_url: str) -> str:
    """Every link to `/register` on this host, a path or this hub's own address, carries the
    visitor's origin, `v` and (for a known campaign) `c`, so the registration knows where they
    came from (§16.7.2); the visible language switch keeps the campaign (not the `alternate`
    links of the head, which are for search engines). The page is otherwise as it was: nothing
    set in the browser."""
    origin = f"v={variant}" + (f"&amp;c={campaign}" if campaign else "")
    here = re.escape(escape(public_url.rstrip("/"), quote=True))
    pattern = re.compile(rf'href="((?:{here})?/register)((?:\?[^"#]*)?)((?:#[^"]*)?)"')

    def register(found: re.Match[str]) -> str:
        joined = "&amp;" if found.group(2) else "?"
        return f'href="{found.group(1)}{found.group(2)}{joined}{origin}{found.group(3)}"'

    html = pattern.sub(register, html)
    if campaign:
        html = _SWITCH.sub(
            lambda found: f"{found.group(1)}{found.group(2)}&amp;c={campaign}{found.group(3)}", html
        )
    return html


def landing_document(
    setting: dict[str, Any],
    lang: str,
    *,
    public_url: str,
    legal: dict[str, Any],
    stats: dict[str, Any] | None,
    preview: bool = False,
    variant: str | None = None,
    social_image: bool = True,
) -> str:
    """The landing page in `lang` (a missing field falls back to the default language's page).

    Its look is the hub's own code (`landing_assets/`, §16.7, "Progressive enhancement"): the
    stylesheet and the fonts it names, a script that only adds motion and the theme switch, and
    the design's pictures inline. Every word of the operator's is escaped text; the page reads
    completely without the script and without the stylesheet."""
    # A variant has pages of its own, and a language it lacks falls back to its own page in the
    # default language, never to the main page's (§16.7.2).
    pages: dict[str, Any] = setting["variants"][variant]["pages"] if variant else setting["pages"]
    tags = ordered_languages(pages, setting["default_language"])
    default = pages.get(setting["default_language"]) or pages[tags[0]]
    page = pages.get(lang) or default
    words = catalog.section("frame", lang)
    drawn = _drawn(page, words, stats)
    # Header and footer come from the frame's model, the one `GET /site/chrome` hands the
    # dashboard (§16.7.5); on the page itself a header link jumps to its section.
    model = _frame(setting, legal, lang, drawn, tags)
    nav = "".join(
        f'<a href="{escape(_on_page(item["href"]), quote=True)}">{escape(item["label"])}</a>'
        for item in model["header"]["nav"]
    )
    cta = _button(model["header"]["cta"], "btn-primary") if model["header"]["cta"] else ""
    banner = (
        f'<div class="preview-note"><div class="wrap">{escape(words["preview"])}</div></div>'
        if preview
        else ""
    )
    header = _site_header(model, nav, cta, words["theme"])
    body = "".join(html for _, _, html in drawn)
    footer = _landing_footer(model)
    sheet, script = landing_files.url("landing.css"), landing_files.url("landing.js")
    origin = escape(public_url.rstrip("/"), quote=True)
    head = f'<link rel="canonical" href="{origin}/">' + _social_tags(
        page["title"], page.get("description") or "", origin, social_image
    )
    if variant:  # a variant is for a link; search engines index the main page only (§16.7.2)
        head += '<meta name="robots" content="noindex">'
    if sheet:
        head += f'<link rel="stylesheet" href="{escape(sheet, quote=True)}">'
    if script:
        head += f'<script src="{escape(script, quote=True)}" defer></script>'
    return _document(
        lang=lang,
        title=page["title"],
        description=page.get("description") or "",
        head=head,
        body=banner + header + f"<main>{body}</main>" + footer,
        languages=tags,
        style="" if sheet else STYLE,
    )


def _social_tags(title: str, description: str, origin: str, image: bool) -> str:
    """What a link preview shows of the landing page; the image's address must be whole, and
    a hub without a dashboard has no `/assets/` to serve it from."""
    said = (
        f'<meta property="og:description" content="{escape(description, quote=True)}">'
        if description
        else ""
    )
    return (
        '<meta property="og:type" content="website">'
        f'<meta property="og:title" content="{escape(title, quote=True)}">{said}'
        + (
            f'<meta property="og:image" content="{origin}{SOCIAL_IMAGE}">'
            '<meta name="twitter:card" content="summary_large_image">'
            if image
            else '<meta name="twitter:card" content="summary">'
        )
    )


def legal_document(
    *,
    page: str,
    lang: str,
    title: str,
    source: str,
    version: str | None,
    current: str | None,
    languages: list[str],
    inputs: FrameInputs,
    public_url: str,
) -> str:
    """One legal page in one language: its text and its version; no list of earlier versions.
    `version` is `None` for a draft; `current` is the served version when this is an earlier one.
    Header and footer are the landing page's, from the frame's model (§16.7.5), in the design of
    `landing_assets/public-pages.css`; the footer lists the page's own languages. The counters of
    `inputs` decide whether a `stats` section is a header link."""
    legal = inputs.legal
    words = catalog.section("frame", lang)
    stamp = words["draft"] if version is None else words["as_of"].format(version=version)
    address = f"/{LEGAL_ADDRESS[page]}"
    older = (
        f'<p class="note">{escape(words["older"].format(version=version, current=address))}</p>'
        if current is not None and version is not None and version != current
        else ""
    )
    model = _model(inputs, lang, None)
    model["footer"]["languages"] = (
        [{"tag": tag, "name": LANGUAGE_NAMES.get(tag, tag)} for tag in languages]
        if len(languages) > 1
        else []
    )
    frame = public_frame(model, lang)
    # The legal pages that are set, this one marked; a draft's own page is there before it is set.
    toc = "".join(
        f'<a href="/{target}?lang={escape(lang, quote=True)}"'
        + (' aria-current="page"' if key == page else "")
        + f">{escape(words[key])}</a>"
        for key, target in LEGAL_ADDRESS.items()
        if legal["pages"].get(key) or key == page
    )
    banner = f'<p class="note">{escape(words["preview"])}</p>' if version is None else ""
    body = (
        frame.header + f'<main><div class="legal-page"><div class="wrap">'
        f'<nav class="legal-toc" aria-label="{escape(words["legal"], quote=True)}">{toc}</nav>'
        f"{banner}<h1>{escape(title)}</h1>"
        f'<p class="eyebrow">{escape(stamp)}</p>{older}{markdown(source)}</div></div></main>'
        + frame.footer
    )
    head = f'<link rel="canonical" href="{escape(public_url.rstrip("/"), quote=True)}{address}">'
    return _document(
        lang=lang,
        title=title,
        description="",
        head=head + frame.head,
        body=body,
        languages=languages,
        style=frame.style,
    )


# A door page (below) has no script and no inline style but the fallback when the landing
# page's stylesheets are missing; its policy allows exactly that fallback by its hash. The
# token of a mail link is in the address, so the page posts only to itself and is never framed.
DOOR_CSP = (
    "default-src 'none'; style-src 'self' 'sha256-"
    + base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
    + "'; font-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; "
    "frame-ancestors 'none'"
)


def framed_document(
    *,
    section: str,
    page: Callable[[str, dict[str, str]], tuple[str, str]],
    canonical: str,
    inputs: FrameInputs,
    lang: str | None,
    accept_language: str | None,
) -> str:
    """A public page the hub renders itself in the frame of §16.7.5: the landing page's header
    and footer around the page, in the design of `public-pages.css`. The page is in the frame's
    language where the catalog's `section` has words in it, else in English. The footer keeps
    the landing page's language switch, as the landing footer is drawn 1:1 on every signed-out
    page: its links (`?lang=…`) reopen this page in that language. The header keeps the landing
    page's light/dark switch with its script, as a stored page's frame does, so the page's
    policy is `public_pages.FRAMED_CSP`. `page(lang, words)` gives the title and the content
    (HTML of escaped text and elements) in that language."""
    model = _model(inputs, lang, accept_language)
    chosen = model["language"] if catalog.speaks(section, model["language"]) else "en"
    title, content = page(chosen, catalog.section(section, chosen))
    frame = public_frame(model, chosen, theme=True)
    return _document(
        lang=chosen,
        title=title,
        description="",
        head=f'<link rel="canonical" href="{escape(canonical, quote=True)}">' + frame.head,
        body=frame.header + f"<main>{content}</main>" + frame.footer,
        languages=[one["tag"] for one in model["footer"]["languages"]],
        style=frame.style,
    )


def door_document(
    *,
    lang: str,
    title: str,
    content: str,
    inputs: FrameInputs,
    accept_language: str | None,
) -> str:
    """A page a mail link opens, in the frame of the pages without a session (§16.7.5): the
    landing page's header and footer, between them the door of `public-pages.css` (the dark
    panel with its art, the form's column with `content`), as the dashboard draws `/login`.
    No product line: the frame's footer stands in its place, as on the framed `/login`
    (req-5k1gvfsmcg9k). The footer has no language switch, since the page's language is the
    person's, not the address's. `content` is HTML of escaped text and elements."""
    model = _model(inputs, lang, accept_language)
    model["footer"]["languages"] = []
    frame = public_frame(model, lang)
    # The panel without a pitch, as the dashboard draws it for its own pages of this kind
    # (web/js/auth-pages.js, door()): public-pages.css shows the art large, and hides the panel
    # at phone width.
    body = (
        frame.header + '<main><div class="door-page">'
        '<aside class="door-panel" aria-hidden="true"></aside>'
        f'<section class="door-form"><div>{content}</div></section></div></main>' + frame.footer
    )
    return _document(
        lang=lang,
        title=title,
        description="",
        head=frame.head,
        body=body,
        languages=[],
        style=frame.style,
    )


def join_document(
    *,
    title: str,
    content: str,
    note: str,
    inputs: FrameInputs,
    accept_language: str | None,
) -> str:
    """The join page (§3.2) in a browser on the public host, in the frame of §16.7.5: the
    landing page's header and footer around the page's text in the legal pages' column, in
    English like the page. No language switch: the page has one language. `content` and `note`
    are HTML of escaped text and elements; the join host keeps its own page, as it serves none
    of the frame's stylesheets (§1.1)."""
    model = _model(inputs, "en", accept_language)
    model["footer"]["languages"] = []
    frame = public_frame(model, "en")
    body = (
        frame.header + '<main><div class="legal-page join-page"><div class="wrap">'
        f'{content}<p class="note">{note}</p></div></div></main>' + frame.footer
    )
    return _document(
        lang="en",
        title=title,
        description="",
        head=frame.head,
        body=body,
        languages=[],
        style=frame.style,
    )


# A stored public page (§16.9) as `page_document` wrote it: its title, description, canonical
# link and robots line in the head, its content in `<main class="wrap">`. The app shell takes
# the same parts out (shell.py), and so does the frame below.
STORED_PAGE = re.compile(
    r"<title>(?P<title>.*?)</title>(?P<meta><meta name=\"description\"[^>]*>)?"
    r"(?P<canonical><link rel=\"canonical\"[^>]*>)(?P<robots><meta name=\"robots\"[^>]*>)?.*"
    r"<main class=\"wrap\">(?P<main>.*)</main></body>",
    re.DOTALL,
)
STORED_LANG = re.compile(r'<html lang="(?P<lang>[^"]*)">')


_EMPTY_CTA_SLOT = '<span class="cta-slot"></span>'


def with_hero_cta(html: str, model: dict[str, Any]) -> str:
    """Fill the hero's empty call-to-action slot from the frame's model (tsk-d0ktrdakakhp):
    the same link `js/visitor.js` puts there, a plain `<a>` in the served HTML, so a visitor
    without script can follow it. Unchanged when the landing page has no CTA or the page has
    no slot (a person, an agent, an organisation). The label is `frame.hero_try` in the
    frame's language; the address is the header's CTA."""
    cta = (model.get("header") or {}).get("cta")
    if not cta or _EMPTY_CTA_SLOT not in html:
        return html
    label = catalog.section("frame", model.get("language") or "en")["hero_try"]
    filled = (
        '<span class="cta-slot">'
        f'<a class="btn btn-primary" href="{escape(cta["href"], quote=True)}">{escape(label)}</a>'
        "</span>"
    )
    return html.replace(_EMPTY_CTA_SLOT, filled)


def stored_page_frame(
    page_lang: str,
    *,
    inputs: FrameInputs,
    lang: str | None,
    accept_language: str | None,
    query: str,
    in_shell_at: str | None = None,
) -> tuple[dict[str, Any], Frame]:
    """The frame's model and the frame around a stored page in `page_lang`, in the visitor's
    language (`?lang`, else the reader's): the one place both ways of serving a stored page
    build it. `?as=public` (`stored_in_frame`): the landing page's header and footer with its
    theme switch and script. Inside the app shell (`in_shell_at`, the page's path;
    `public_pages._shell_frame`, tsk-d0ktrdakakhp): the theme switch visible and disabled
    without `landing.js`, which the shell must not load; Sign in comes back to this page;
    the footer's language links start with its path, since the shell's `<base href="/assets/">`
    would lead a bare query into `/assets/`; and header and footer carry the ids
    `js/site-chrome.js` draws them under and `data-served-path` of this page, so a later
    drawing can rewrite the route's links if the chrome read fails after a move. `query` is
    the state the footer's language links keep."""
    model = _model(inputs, lang, accept_language)
    if in_shell_at is None:
        return model, public_frame(model, page_lang, theme=True, query=query)
    frame = public_frame(
        model,
        page_lang,
        theme=True,
        theme_script=False,
        query=query,
        base=in_shell_at,
        attributes=[("data-served-path", in_shell_at)],
        sign_in_next=in_shell_at,
        site_ids=True,
    )
    return model, frame


def stored_in_frame(
    stored: str,
    *,
    inputs: FrameInputs,
    lang: str | None,
    accept_language: str | None,
    query: str = "as=public",
) -> str | None:
    """A stored public page in the frame of §16.7.5, put around it when it is served: the
    landing page's header and footer in the visitor's language (`?lang`, else the reader's),
    the stored content between them as it was stored, never parsed again. The content keeps
    its own language, and the frame says its own where that differs. The frame is the landing
    page's in full (the maintainer's decision req-q34v0gr2rbw2): the footer's language switch,
    whose links (`?as=public&lang=`) change the frame's language and never the content's, and
    the header's light/dark switch with the landing page's script. `query` is the state the
    footer's language links keep (`as=public` and any other pair the request already had).
    No `hreflang` links: the page
    exists in one language, its content's. None when `stored` is not of the shape
    `page_document` writes: the caller serves it bare."""
    found = STORED_PAGE.search(stored)
    tagged = STORED_LANG.search(stored)
    if found is None or tagged is None:
        return None
    page_lang = unescape(tagged["lang"])
    model, frame = stored_page_frame(
        page_lang, inputs=inputs, lang=lang, accept_language=accept_language, query=query
    )
    # The stored head parts are already escaped; only the title passes `_document`'s escape.
    head = (found["meta"] or "") + found["canonical"] + (found["robots"] or "") + frame.head
    main = with_hero_cta(framed_main(found["main"]), model)
    return _document(
        lang=page_lang,
        title=unescape(found["title"]),
        description="",
        head=head,
        body=frame.header + f"<main>{main}</main>" + frame.footer,
        languages=[],
        style=frame.style,
    )


# A page in the dashboard's design (`public_design`) draws its own sections across the page: a
# project's view, or a person's or an agent's page (`profile-view`).
_DESIGNED = re.compile(r'<section class="view-visitor public-view(?: profile-view)?"')


def designed(main: str) -> bool:
    """Whether a stored page's content is in the dashboard's design (§16.9): the structure the
    dashboard draws over it, styled by the frame's stylesheets alone."""
    return _DESIGNED.match(main) is not None


def framed_main(main: str) -> str:
    """The stored content as `<main>` holds it in the frame: a page in the dashboard's design as
    it is, where the dashboard puts it too; any other in the stored pages' column."""
    if designed(main):
        return main
    return f'<div class="stored-page"><div class="wrap">{main}</div></div>'


# --- a public page (§16.9) --------------------------------------------------------------------

DESCRIPTION_MAX = 160
_TAG = re.compile(r"<[^>]*>")


def text_of(html: str) -> str:
    """The text of rendered HTML, one space between its words."""
    return " ".join(unescape(_TAG.sub(" ", html)).split())


# The report link's paragraph (`report_link`): no part of a page's description (§16.9).
# The report control, and a letter drawn beside a name (`aria-hidden`): no words of the page's
# own for its description.
_REPORT_LINK = re.compile(
    r'<p class="report-(?:link|row)">.*?</p>(?:<div class="report-slot"></div>)?'
    r'|<(span|i) [^>]*aria-hidden="true"[^>]*>[^<]*</\1>'
)


def report_link(path: str) -> str:
    """The link under a public page's title to report what it shows (docs/api.md §16.9, "A report
    link"; §16.8): to the sign-in, whose way back is the same address with `?report`, where the
    dashboard opens its report form. The same for every reader; it names nothing the page does not.
    """
    back = quote(f"{path}?report", safe="")
    return f'<p class="report-link"><a href="/login?next={back}" rel="nofollow">Report</a></p>'


def page_document(
    *,
    lang: str,
    title: str,
    canonical: str,
    content: str,
    indexed: bool = True,
    styled: bool = True,
) -> str:
    """A public page: its own `<title>`, a `<meta name="description">` from the first 160
    characters of its text (cut first, then escaped), the Report link left out, and the absolute
    canonical link (§16.9); `indexed=False` adds `noindex`. `content` is the HTML of the page's
    body, already made of escaped text and elements. `styled=False` leaves out the inline
    stylesheet: a page in the dashboard's design (`public_design`) is styled by the frame's
    stylesheets only; the organisation pages keep `STYLE` for now."""
    description = text_of(_REPORT_LINK.sub("", content))[:DESCRIPTION_MAX]
    robots = "" if indexed else '<meta name="robots" content="noindex">'
    return _document(
        lang=lang,
        title=title,
        description=description,
        head=f'<link rel="canonical" href="{escape(canonical, quote=True)}">{robots}',
        body=f'<main class="wrap">{content}</main>',
        languages=[],
        style=STYLE if styled else "",
        # The stored bytes carry no tab icon: the frame (`stored_in_frame`) and the app shell
        # put Maity's around the page when it is served, so the icon is no part of `FORMAT`.
        icon=False,
    )
