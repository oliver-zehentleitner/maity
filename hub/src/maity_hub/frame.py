"""The frame of the pages without a session (docs/api.md §16.7, §16.7.5): the model of the landing
page's header and footer that `GET /site/chrome` hands the dashboard (`chrome`), the inputs it is
drawn from (`frame_inputs`, `FrameInputs`), and the header, footer and stylesheet links a page the
hub renders itself puts around its content (`public_frame`, `Frame`, `frame_sheets`). The
landing page's sections are drawn here too (`_drawn`): the header's links are the sections that
draw something, so the model needs them drawn. The documents themselves are `render`'s.

The frame loads the hub's own stylesheets and fonts (`landing_files`); `STYLE` is the inline
fallback while a stylesheet is missing. The links to `/login` and `/register` say the language
of the page (`_carry` in the model, `_carry_language` in a finished document).
"""

# ruff: noqa: E501  (the markup is written as strings, one element per line)

from __future__ import annotations

import re
from collections.abc import Sequence
from html import escape
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import quote, urlsplit

from maity_hub import catalog, landing_files
from maity_hub.landing import (
    AGENTS,
    ALPHA_MARKS,
    LANGUAGE_NAMES,
    LANGUAGES,
)
from maity_hub.legal import ADDRESS as LEGAL_ADDRESS
from maity_hub.markdown import _link, markdown
from maity_hub.visitor_language import choose_language, ordered_languages

if TYPE_CHECKING:
    from sqlalchemy import Connection

# --- the words of the pages' own frame ------------------------------------------------------------

STYLE = """
:root{color-scheme:light dark;--fg:#1c1d21;--muted:#5d6068;--bg:#fff;--card:#f4f5f7;--line:#dcdee3;
--accent:#3b5bdb;--accent-fg:#fff}
@media (prefers-color-scheme:dark){:root{--fg:#ececf1;--muted:#a3a6b0;--bg:#16171b;--card:#202228;
--line:#33363f;--accent:#8da2fb;--accent-fg:#101114}}
*{box-sizing:border-box}body{margin:0;font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;
color:var(--fg);background:var(--bg)}a{color:var(--accent)}
.wrap{max-width:60rem;margin:0 auto;padding:0 1.25rem}
header.top{border-bottom:1px solid var(--line)}header.top .wrap{display:flex;flex-wrap:wrap;
align-items:center;gap:1rem;padding-top:.8rem;padding-bottom:.8rem}
.mark{font-weight:700;font-size:1.2rem;text-decoration:none;color:var(--fg);margin-right:auto}
nav a{margin-right:1rem;text-decoration:none;color:var(--muted)}
.btn{display:inline-block;padding:.55rem 1.1rem;border-radius:.5rem;text-decoration:none;
border:1px solid var(--accent);color:var(--accent);font-weight:600}
.btn.primary{background:var(--accent);color:var(--accent-fg)}
section{padding:2.5rem 0}section+section{border-top:1px solid var(--line)}
h1{font-size:2.4rem;line-height:1.15;margin:.3rem 0 1rem;overflow-wrap:break-word}@media (max-width:480px){h1{hyphens:auto}}h2{font-size:1.5rem;margin:0 0 1rem}
.eyebrow{color:var(--muted);text-transform:uppercase;letter-spacing:.06em;font-size:.8rem;margin:0}
.sub{font-size:1.2rem;color:var(--muted);max-width:42rem}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:1rem;padding:0;
margin:0;list-style:none}.card{background:var(--card);border:1px solid var(--line);
border-radius:.7rem;padding:1rem 1.1rem}.card h3{margin:.2rem 0 .4rem;font-size:1.05rem}
.tag{font-size:.75rem;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}
.pic{display:inline-block;vertical-align:middle;border-radius:.6rem;margin:.4rem .6rem .4rem 0}
.pic.none{background:var(--card);border:1px solid var(--line)}
.pic.none.size-64{width:64px;height:64px}.pic.none.size-128{width:128px;height:128px}
.stats{display:flex;flex-wrap:wrap;gap:2rem}.stat b{display:block;font-size:2rem;line-height:1.1}
.stat span{color:var(--muted);font-size:.9rem}
pre{background:var(--card);border:1px solid var(--line);border-radius:.5rem;padding:.7rem .9rem;
overflow:auto}code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.92em}
blockquote{margin:1rem 0;padding-left:1rem;border-left:3px solid var(--line);color:var(--muted)}
details{border-top:1px solid var(--line);padding:.7rem 0}summary{cursor:pointer;font-weight:600}
.band{background:var(--card);border-radius:.8rem;padding:1.5rem;text-align:center}
footer{border-top:1px solid var(--line);padding:1.5rem 0 3rem;color:var(--muted);font-size:.9rem}
footer a{color:var(--muted);margin-right:1rem}.note{background:var(--card);padding:.6rem .9rem;
border-radius:.5rem;border:1px solid var(--line)}
"""


_SIGN_IN_LINK = re.compile(r'href="(/login|/register)((?:\?[^"#]*)?)((?:#[^"]*)?)"')


def _carry_language(body: str, lang: str) -> str:
    """The links to `/login` and `/register` say the language the page was served in (§16.7.4)."""

    def carry(found: re.Match[str]) -> str:
        query = found.group(2)
        if re.search(r"[?;&]lang=", query):
            return found.group(0)
        joined = "&amp;" if query else "?"
        return (
            f'href="{found.group(1)}{query}{joined}lang={escape(lang, quote=True)}{found.group(3)}"'
        )

    return _SIGN_IN_LINK.sub(carry, body)


def _language_link(tag: str, query: str = "", base: str = "") -> str:
    """A language of the footer: this page with `?lang=<tag>`, after `query` where the page's
    address needs one to stay itself (a stored page's `as=public`, or any other query the
    request already had). `base` is the page's own path in front of the query, for a page whose
    document has a `<base>` that would lead a bare query elsewhere (the app shell's)."""
    name = LANGUAGE_NAMES.get(tag, tag)
    href = base + (f"?{query}&lang={tag}" if query else f"?lang={tag}")
    return f'<a href="{escape(href, quote=True)}" lang="{escape(tag)}">{escape(name)}</a>'


Attributes = Sequence[tuple[str, str | None]]


def _attributes(pairs: Attributes) -> str:
    """Attributes of an opening tag in their order, each after a space: `name="value"`, the
    value escaped, or the bare name for `None`."""
    return "".join(
        f" {name}" if value is None else f' {name}="{escape(value, quote=True)}"'
        for name, value in pairs
    )


def _with_next(href: str, path: str) -> str:
    """A link to `/login` that comes back to `path` after signing in (`next=`, as the
    dashboard's header link does, §16.7.5); any other link as it is."""
    if href.split("?")[0].split("#")[0] != "/login":
        return href
    address, _, place = href.partition("#")
    joiner = "&" if "?" in address else "?"
    return f"{address}{joiner}next={quote(path, safe='')}" + (f"#{place}" if place else "")


def _counter(stats: dict[str, Any] | None, key: str, words: dict[str, str]) -> str | None:
    if not stats or key not in stats:
        return None
    value = stats[key]
    label = f'<span class="label">{escape(words[key])}</span>'
    if value is None:
        return None  # not computed: the counter is left out
    dot = (
        '<span class="dot pulse" aria-hidden="true"></span>'
        if key in ("people_online", "agents_online", "instances_online")
        else ""
    )  # the board has a live dot before an online number
    return f'<div class="stat"><b>{dot}<span data-lp-count>{int(value)}</span></b>{label}</div>'


def _button(cta: dict[str, Any], kind: str) -> str:
    return (
        f'<a class="btn {kind}" href="{escape(cta["href"], quote=True)}">{escape(cta["label"])}</a>'
    )


def _wrap(index: int, classes: str, inner: str, extra: str = "") -> str:
    return (
        f'<section id="s{index}" class="{classes}"{extra}><div class="wrap">{inner}</div></section>'
    )


def _eyebrow(section: dict[str, Any]) -> str:
    return f'<p class="eyebrow">{escape(section["eyebrow"])}</p>' if section.get("eyebrow") else ""


def _demo(index: int, section: dict[str, Any], words: dict[str, str]) -> str:
    """The terminal's lines are `d1`…, the inbox item follows the fourth, the rest after it
    (`landing.css` times them); everything is in the HTML, so that without script the end
    state shows (§16.7)."""
    lines = section["terminal_lines"]
    rows = []
    for position, line in enumerate(lines):
        step = position + 1 if position < 4 else position + 2  # `d5` is the inbox item
        rows.append(
            f'<li class="d{step} {escape(line["kind"])}" data-kind="{escape(line["kind"])}">'
            f"{escape(line['text'])}</li>"
        )
    inbox = ""
    if section.get("inbox"):
        item = section["inbox"]
        context = f'<p class="context">{escape(item["context"])}</p>' if item.get("context") else ""
        inbox = (
            '<div class="inbox-item card d5" data-lp-inbox>'
            f'<div class="from">{escape(item["from"])}</div>'
            f'<p class="question">{escape(item["question"])}</p>{context}'
            '<div class="answers" aria-hidden="true">'
            f'<span class="yes">{escape(words["yes"])}</span>'
            f'<span class="no">{escape(words["no"])}</span>'
            f'<span class="reply">{escape(words["reply"])}</span></div></div>'
        )
    steps = "".join(
        f'<li class="step s{n}"><h3>{escape(step["title"])}</h3><p>{escape(step["text"])}</p></li>'
        for n, step in enumerate(section["steps"], start=1)
    )
    lead = f'<p class="lead">{escape(section["subline"])}</p>' if section.get("subline") else ""
    inner = (
        f'{_eyebrow(section)}<h2>{escape(section["title"])}</h2>{lead}<div class="demo-grid"><div>'
        f'<ol class="term" data-lp-terminal>{"".join(rows)}</ol>{inbox}</div>'
        f'<ol class="steps3">{steps}</ol></div>'
    )
    return _wrap(index, "section demo", inner, " data-lp-demo")


def _section(index: int, section: dict[str, Any], words: dict[str, str], stats: Any) -> str:
    kind = section["type"]
    title = section.get("title")
    heading = _eyebrow(section) + (f"<h2>{escape(title)}</h2>" if title else "")
    if kind == "hero":
        return ""  # drawn with the header, in the dark zone
    if kind == "stats":
        cells = [c for c in (_counter(stats, k, words) for k in section["items"]) if c]
        if not cells:
            return ""
        return _wrap(index, "section strip", f'<div class="stats">{"".join(cells)}</div>')
    if kind == "steps":
        items = "".join(
            '<li class="card"><h3>{}</h3><p>{}</p>{}</li>'.format(
                escape(item["title"]),
                escape(item["text"]),
                f"<pre><code>{escape(item['code'])}</code></pre>" if item.get("code") else "",
            )
            for item in section["items"]
        )
        return _wrap(index, "section", f'{heading}<ol class="grid3">{items}</ol>')
    if kind == "scales":
        cards = "".join(
            '<article class="card"><span class="tag">{}</span><h3>{}</h3><p>{}</p>{}</article>'.format(
                escape(item["tag"]),
                escape(item["title"]),
                escape(item["text"]),
                (
                    "<ul>" + "".join(f"<li>{escape(p)}</li>" for p in item["points"]) + "</ul>"
                    if item.get("points")
                    else ""
                ),
            )
            for item in section["items"]
        )
        rings = landing_files.svg("scales-rings.svg")
        return _wrap(
            index,
            "section section-alt scales",
            f'{heading}<div class="scales-body"><div class="scales-grid">{cards}</div>'
            f'<div class="scales-art hide-m">{rings}</div></div>',
        )
    if kind == "demo":
        return _demo(index, section, words)
    if kind == "opensource":
        lead = (
            f'<div class="lead">{markdown(section["markdown"])}</div>'
            if section.get("markdown")
            else ""
        )
        tiles = "".join(
            '<div class="tile card">{}<h3>{}</h3><p>{}</p></div>'.format(
                (
                    f'<span class="tile-label">{escape(tile["label"])}</span>'
                    if tile.get("label")
                    else ""
                ),
                escape(tile["title"]),
                escape(tile["text"]),
            )
            for tile in section["tiles"]
        )
        links = "".join(
            f'<a class="text-link" href="{escape(link["href"], quote=True)}">{escape(link["label"])}</a>'
            for link in section.get("links", [])
        )
        link_row = f'<div class="links">{links}</div>' if links else ""
        return _wrap(
            index,
            "section section-alt opensource",
            f'<div class="opensource-body"><div>{heading}{lead}{link_row}</div>'
            f'<div class="tiles">{tiles}</div></div>',
        )
    if kind == "faq":
        rows = "".join(
            f"<details><summary>{escape(item['q'])}</summary>{markdown(item['a'])}</details>"
            for item in section["items"]
        )
        return _wrap(index, "section", f'{heading}<div class="faq">{rows}</div>')
    if kind == "cta_band":
        text = f"<p>{escape(section['text'])}</p>" if section.get("text") else ""
        return (
            f'<section id="s{index}" class="band dz"><div class="wrap cta-band">'
            f'{landing_files.svg("band-loader.svg")}<div><h2>{escape(section["title"])}</h2>'
            f'{text}{_button(section["cta"], "btn-primary")}</div></div></section>'
        )
    if kind == "works_with":
        return _works_with(index, section)
    if kind == "text":
        return _wrap(index, "section section-text", f'{heading}{markdown(section["markdown"])}')
    return ""  # activity, profiles, explore, collab: nothing to show in this version


def _works_with(index: int, section: dict[str, Any]) -> str:
    """The label and a band of the agents' logos. Each agent is named once for screen readers;
    the second copy of the list, which makes the loop seamless, is `aria-hidden` and inert. The
    logos are the hub's own files, drawn by a CSS mask so one color serves both themes; the
    names and files come from `landing.AGENTS`, never from the page (§16.7)."""

    def logos(copy: str) -> str:
        cells = []
        for slug in section["items"]:
            address = landing_files.url(f"agents/{slug}.svg")
            if address is None:
                continue
            mask = f"-webkit-mask-image:url({address});mask-image:url({address})"
            shape = "agent-logo agent-alpha" if slug in ALPHA_MARKS else "agent-logo"
            cells.append(
                f'<li class="agent" tabindex="0">'
                f'<span class="{shape}" style="{escape(mask, quote=True)}"></span>'
                f'<span class="agent-name">{escape(AGENTS[slug])}</span></li>'
                if copy == "first"
                else f'<li class="agent"><span class="{shape}" style="{escape(mask, quote=True)}"></span></li>'
            )
        return "".join(cells)

    more = f'<p class="agents-more">{escape(section["more"])}</p>' if section.get("more") else ""
    return _wrap(
        index,
        "section works-with",
        f'<p class="agents-label">{escape(section["label"])}</p>'
        f'<div class="agents-band"><ul class="agents-list agents-first">{logos("first")}</ul>'
        f'<ul class="agents-list agents-copy" aria-hidden="true" inert>{logos("copy")}</ul></div>{more}',
    )


def _online(stats: dict[str, Any] | None, words: dict[str, str]) -> str:
    """The hero's line of who is online, from the shared stats; a counter that
    no enabled `stats` section names is left out, and the line with it when none is left."""
    cells = []
    for key in ("people_online", "agents_online", "instances_online"):
        value = (stats or {}).get(key)
        if value is not None:
            cells.append(
                f'<span class="online-item"><b><span data-lp-count>{int(value)}</span></b> '
                f"{escape(words[key])}</span>"
            )
    if not cells:
        return ""
    return f'<span class="online"><span class="dot pulse" aria-hidden="true"></span>{"".join(cells)}</span>'


def _hero(index: int, section: dict[str, Any], words: dict[str, str], stats: Any = None) -> str:
    parts = []
    if section.get("eyebrow"):
        parts.append(f'<p class="eyebrow">{escape(section["eyebrow"])}</p>')
    parts.append(f"<h1>{escape(section['title'])}</h1>")
    if section.get("subline"):
        parts.append(f'<p class="sub">{escape(section["subline"])}</p>')
    buttons = [_button(section["cta_primary"], "btn-primary")]
    if section.get("cta_secondary"):
        buttons.append(_button(section["cta_secondary"], "btn-secondary"))
    parts.append(f'<div class="cta">{"".join(buttons)}</div>')
    note = f'<div class="note">{markdown(section["note"])}</div>' if section.get("note") else ""
    online = _online(stats, words)
    if note or online:  # the online numbers first, then the note: one plain line (§16.7)
        parts.append(f'<div class="hero-meta">{online}{note}</div>')
    rings = (
        landing_files.svg("hero-rings.svg")
        .replace("{label}", escape(words["rings"], quote=True))
        .replace("{you}", escape(words["you"]))
    )
    return (
        f'<section id="s{index}" class="hero dz"><div class="wrap"><div>{"".join(parts)}</div>'
        f'<div class="hide-m">{rings}</div></div></section>'
    )


def _on_github(href: str) -> bool:
    """Whether a link points at github.com, the host compared without case."""
    host = urlsplit(href).hostname or ""
    return host.lower() in ("github.com", "www.github.com")


def _column(title: str, items: list[str]) -> str:
    if not items:
        return ""
    rows = "".join(f"<li>{item}</li>" for item in items)
    return f'<nav class="foot-col" aria-label="{escape(title, quote=True)}"><h3>{escape(title)}</h3><ul>{rows}</ul></nav>'


def _site_header(
    model: dict[str, Any],
    nav: str,
    cta: str,
    theme: str | None,
    *,
    hidden_switch: bool = True,
    attributes: Attributes = (),
    plain_mark: bool = False,
    sign_in_next: str | None = None,
) -> str:
    """The landing page's header from the frame's model (§16.7.5); the theme switch only on a page
    that asks for it. `hidden_switch` is for a page whose own script unhides the button
    (landing.js). The app shell leaves it visible and disabled, so a visitor without script
    still has the same layout slot, without a focusable control that does nothing
    (tsk-d0ktrdakakhp). `attributes` go on `<header>` before its class; `plain_mark` draws the
    mark without its `style` attributes, which a policy without inline styles would block;
    `sign_in_next` is the path Sign in comes back to (`_with_next`)."""
    if theme is None:
        switch = ""
    elif hidden_switch:
        switch = (
            f'<button type="button" class="theme-toggle" data-lp-theme hidden aria-pressed="false" '
            f'aria-label="{escape(theme, quote=True)}">◐</button>'
        )
    else:
        switch = (
            f'<button type="button" class="theme-toggle" data-lp-theme disabled aria-disabled="true" '
            f'aria-label="{escape(theme, quote=True)}">◐</button>'
        )
    sign_in = model["header"]["sign_in"]
    href = sign_in["href"] if sign_in_next is None else _with_next(sign_in["href"], sign_in_next)
    mark = landing_files.svg("mark.svg")
    if plain_mark:
        mark = re.sub(r'\s+style="[^"]*"', "", mark)
    return (
        f'<header{_attributes(attributes)} class="site-header dz"><div class="wrap">'
        f'<a class="brand" href="/">{mark}maity</a>'
        f'<nav class="site-nav">{nav}</nav>{switch}'
        f'<a class="signin" href="{escape(href, quote=True)}">'
        f"{escape(sign_in['label'])}</a>{cta}</div></header>"
    )


def _landing_footer(
    model: dict[str, Any],
    *,
    on_landing: bool = True,
    query: str = "",
    base: str = "",
    attributes: Attributes = (),
) -> str:
    """Columns as the design has them, drawn from the frame's model (§16.7.5): the platform,
    open source, the legal pages and the social links; below them the operator's line and the
    language switch (§16.7). On the landing page itself a link to one of its sections is its
    fragment alone; on any other page it leads to the landing page. `query` and `base` are the
    language links' (`_language_link`); `attributes` go on `<footer>` before its class."""
    footer = model["footer"]
    local = _on_page if on_landing else (lambda href: href)
    columns = "".join(
        _column(
            column["title"],
            [
                (
                    f'<a href="{escape(local(item["href"]), quote=True)}">{escape(item["label"])}</a>'
                    if column["key"] in ("platform", "legal")
                    else _link(item["label"], item["href"], me=item["rel"] == "me")
                )
                for item in column["links"]
            ],
        )
        for column in footer["columns"]
    )
    operator = f'<p class="operator">{escape(footer["operator"])}</p>' if footer["operator"] else ""
    switch = (
        '<p class="langs">'
        + " ".join(_language_link(one["tag"], query, base) for one in footer["languages"])
        + "</p>"
        if footer["languages"]
        else ""
    )
    return (
        f'<footer{_attributes(attributes)} class="site-footer"><div class="wrap">'
        f'<div class="foot-cols">{columns}</div>'
        f"{operator}{switch}</div></footer>"
    )


# --- the frame of the public pages (§16.7.5) ---------------------------------------------------


class FrameInputs(NamedTuple):
    """What the frame of the pages without a session is drawn from (§16.7.5): the landing
    setting, the legal pages served (`legal.public`) and the counters its sections name
    (`landing_stats.for_frame`)."""

    setting: dict[str, Any]
    legal: dict[str, Any]
    stats: dict[str, Any] | None


def frame_inputs(conn: Connection, legal_setting: dict[str, Any] | None = None) -> FrameInputs:
    """The frame's inputs as they are now, read in `conn`. `legal_setting` is the stored legal
    setting (`legal.stored`) where the caller has already read it, so it is not read twice."""
    # Here, not at the top: landing_stats reads the public projects, which render their pages
    # through `render`, which imports this module.
    from maity_hub import landing, landing_stats, legal

    setting = landing.stored(conn)
    served = legal.public(legal.stored(conn) if legal_setting is None else legal_setting)
    return FrameInputs(setting, served, landing_stats.for_frame(conn, setting))


def _is_me(item: dict[str, Any]) -> bool:
    """A social link that names its owner's profile: "mastodon" in the label (case ignored), or
    `/@` in the path of its address, never in its query or fragment (§16.7.5)."""
    return "mastodon" in item["label"].lower() or "/@" in urlsplit(item["href"]).path


def _carry(href: str, lang: str) -> str:
    """An address the operator wrote, as stored, except that a path `/login` or `/register`
    of this host says the language (§16.7.5)."""
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or parts.path not in ("/login", "/register"):
        return href
    if re.search(r"(?:^|[;&])lang=", parts.query):
        return href
    query = f"{parts.query}&lang={lang}" if parts.query else f"lang={lang}"
    return parts.path + "?" + query + (f"#{parts.fragment}" if parts.fragment else "")


def _on_page(href: str) -> str:
    """A link of the model as the landing page itself draws it: a section of the page is its
    fragment alone, so a click jumps instead of loading the page again."""
    if href.startswith("/?") and "#" in href:
        return "#" + href.split("#", 1)[1]
    return href


def _drawn(
    page: dict[str, Any], words: dict[str, str], stats: dict[str, Any] | None
) -> list[tuple[int, dict[str, Any], str]]:
    """The enabled sections of a page, each with its index and the HTML it draws (empty when it
    draws nothing). The hero's online numbers follow the rule of `GET /landing`: only a counter
    that an enabled `stats` section of this page names is shown, so one the operator left off is
    published nowhere (§16.7); the page is handed every counter, the renderer filters."""
    sections = [(i, s) for i, s in enumerate(page["sections"]) if s["enabled"]]
    named = {item for _, s in sections if s["type"] == "stats" for item in s["items"]}
    hero_stats = {k: v for k, v in (stats or {}).items() if k in named}
    return [
        (
            i,
            s,
            _hero(i, s, words, hero_stats) if s["type"] == "hero" else _section(i, s, words, stats),
        )
        for i, s in sections
    ]


def _frame(
    setting: dict[str, Any],
    legal: dict[str, Any],
    lang: str,
    drawn: list[tuple[int, dict[str, Any], str]] | None,
    tags: list[str],
) -> dict[str, Any]:
    """The model of the public pages' header and footer in `lang` (§16.7.5); `drawn` is the
    landing page's sections, `None` while it is disabled. It holds only what the landing page
    and the legal pages show every visitor."""
    words = catalog.section("frame", lang)
    query = f"?lang={lang}"
    sign_in = {"label": words["sign_in"], "href": f"/login{query}"}
    register = {"label": words["register"], "href": f"/register{query}"}
    legal_links = [
        {"label": words[key], "href": f"/{address}{query}", "rel": None}
        for key, address in LEGAL_ADDRESS.items()
        if legal["pages"].get(key)
    ]
    nav: list[dict[str, Any]] = []
    cta = None
    open_source: list[dict[str, Any]] = []
    if drawn is not None:
        # The header's links are the shown sections that carry a `nav_label`, in their order
        # (§16.7): a section that draws nothing is no link, and a title is never a link text.
        nav = [
            {"label": s["nav_label"], "href": f"/{query}#s{i}"}
            for i, s, html in drawn
            if s.get("nav_label") and html
        ]
        hero = next((s for _, s, _ in drawn if s["type"] == "hero"), None)
        if hero is not None:
            cta = {
                "label": hero["cta_primary"]["label"],
                "href": _carry(hero["cta_primary"]["href"], lang),
            }
        open_source = [
            {"label": link["label"], "href": _carry(link["href"], lang), "rel": None}
            for _, s, _ in drawn
            if s["type"] == "opensource"
            for link in s.get("links", [])
        ]
    # Disabled, the footer names the operator and the social links only while a legal page,
    # which shows them anyway, is set: a page still being prepared publishes nothing (§16.7.5).
    shown = drawn is not None or bool(legal_links)
    footer = setting["footer"]
    # A GitHub link belongs once, in Open source: it is left out of Follow when that column has one.
    github_in_source = any(_on_github(link["href"]) for link in open_source)
    follow = [
        {
            "label": item["label"],
            "href": _carry(item["href"], lang),
            "rel": "me" if _is_me(item) else None,
        }
        for item in footer.get("social", [])
        if shown and not (github_in_source and _on_github(item["href"]))
    ]
    platform = [{**item, "rel": None} for item in nav] + [
        {**sign_in, "rel": None},
        {**register, "rel": None},
    ]
    columns = [
        {"key": key, "title": words[key], "links": links}
        for key, links in (
            ("platform", platform),
            ("open_source", open_source),
            ("legal", legal_links),
            ("follow", follow),
        )
        if links
    ]
    return {
        "language": lang,
        "landing": drawn is not None,
        "header": {"nav": nav, "sign_in": sign_in, "cta": cta},
        "footer": {
            "columns": columns,
            "operator": (footer.get("operator") or None) if shown else None,
            "languages": (
                [{"tag": tag, "name": LANGUAGE_NAMES.get(tag, tag)} for tag in tags]
                if drawn is not None and len(tags) > 1
                else []
            ),
        },
    }


def chrome(
    setting: dict[str, Any],
    legal: dict[str, Any],
    *,
    lang: str | None,
    accept_language: str | None,
    stats: dict[str, Any] | None,
) -> dict[str, Any]:
    """`GET /site/chrome`: the frame in the landing page's language for this visitor, or, while
    the landing page is disabled, in one of §16.7's languages, `en` when none matches (§16.7.5).
    The main page's sections, never a variant's."""
    if not setting["enabled"]:
        return _frame(
            setting, legal, choose_language(list(LANGUAGES), "en", lang, accept_language), None, []
        )
    pages = setting["pages"]
    tags = ordered_languages(pages, setting["default_language"])
    chosen = choose_language(tags, setting["default_language"], lang, accept_language)
    page = pages.get(chosen) or pages.get(setting["default_language"]) or pages[tags[0]]
    drawn = _drawn(page, catalog.section("frame", chosen), stats)
    return _frame(setting, legal, chosen, drawn, tags)


def _model(inputs: FrameInputs, lang: str | None, accept_language: str | None) -> dict[str, Any]:
    """`chrome`'s model from the frame's inputs."""
    return chrome(
        inputs.setting,
        inputs.legal,
        lang=lang,
        accept_language=accept_language,
        stats=inputs.stats,
    )


def frame_sheets() -> str:
    """The `<link>`s of the frame's stylesheets (§16.7.5), by their versioned addresses: every page
    in the frame links them, and so does the app shell carrying a stored page (`shell`), which
    the dashboard then takes over as its own. The public pages' design (§16.9) comes last: it
    builds on the other two's tokens and classes."""
    return "".join(
        f'<link rel="stylesheet" href="{escape(sheet, quote=True)}">'
        for sheet in _frame_sheet_urls()
        if sheet
    )


def _frame_sheet_urls() -> list[str | None]:
    """The frame's stylesheets' versioned addresses, None for one the hub was built without."""
    return [
        landing_files.url("landing.css"),
        landing_files.url("public-pages.css"),
        landing_files.url("public-sections.css"),
    ]


class Frame(NamedTuple):
    """The frame of a public page the hub renders itself (§16.7.5): the landing page's header
    and footer from the frame's model, and the `<head>` links of the stylesheets that draw them,
    `landing.css`, `public-pages.css` and `public-sections.css`. `style` is the inline fallback while a stylesheet is
    missing (a hub built without the landing assets), else empty."""

    header: str
    footer: str
    head: str
    style: str


def public_frame(
    model: dict[str, Any],
    lang: str,
    *,
    theme: bool = False,
    query: str = "",
    theme_script: bool | None = None,
    base: str = "",
    attributes: Attributes = (),
    sign_in_next: str | None = None,
    site_ids: bool = False,
) -> Frame:
    """The frame for a page in `lang`, from `chrome`'s model. The mark comes without its
    `style` attributes, which a policy without inline styles would block: `public-pages.css`
    colours it. Where the frame's words are in another language than the page (the landing page
    has no `lang`), header and footer say theirs. With `theme`, the header has the landing
    page's light/dark switch; `theme_script` (default: the same as `theme`) also puts
    `landing.js` in the head, which unhides the button, for a page whose policy allows the
    hub's own script (a stored page with `?as=public`). The app shell already has its own
    script, so it asks for the button without `landing.js`, visible and disabled, and a visitor
    without script still has the same layout slot, without a focusable control that does
    nothing (tsk-d0ktrdakakhp). `query` goes before `lang=` in the footer's language links, and
    `base` before both (`_language_link`).

    The app shell carrying a stored page asks for more (`render.stored_page_frame`):
    `sign_in_next`, the path Sign in comes back to; `site_ids`, the ids `js/site-chrome.js`
    draws the elements under (`site-header`, `site-footer`) and the mark `data-served-frame`,
    which the script replaces once its own read is in; and `attributes`, put on both elements
    after those and before the `lang` this sets."""
    nav = "".join(
        f'<a href="{escape(item["href"], quote=True)}">{escape(item["label"])}</a>'
        for item in model["header"]["nav"]
    )
    cta = _button(model["header"]["cta"], "btn-primary") if model["header"]["cta"] else ""
    switch = catalog.section("frame", model["language"])["theme"] if theme else None
    include_script = theme if theme_script is None else theme_script
    said = [("lang", model["language"])] if model["language"] != lang else []

    def placed(tag: str) -> list[tuple[str, str | None]]:
        ids: list[tuple[str, str | None]] = (
            [("id", f"site-{tag}"), ("data-served-frame", None)] if site_ids else []
        )
        return [*ids, *attributes, *said]

    header = _site_header(
        model,
        nav,
        cta,
        switch,
        hidden_switch=include_script,
        attributes=placed("header"),
        plain_mark=True,
        sign_in_next=sign_in_next,
    )
    footer = _landing_footer(
        model, on_landing=False, query=query, base=base, attributes=placed("footer")
    )
    sheets = _frame_sheet_urls()
    head = frame_sheets()
    script = landing_files.url("landing.js") if include_script else None
    if script:
        head += f'<script src="{escape(script, quote=True)}" defer></script>'
    return Frame(header, footer, head, "" if all(sheets) else STYLE)
