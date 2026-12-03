"""The pages the hub renders itself as static HTML (docs/api.md §16.7, §16.7.1, §16.7.5, §16.9):
the landing page, the legal pages, the other pages in the landing page's frame (a mail link's
door, the join page, `/explore`, a stored public page around its content) and the stored public
pages themselves.

The frame's pages load the hub's own stylesheets and fonts (`landing_files`, `frame_sheets`),
all the same for every instance and none of them needed to read a page; the landing page, and a
framed page whose policy allows it, also the landing page's one script. No page has a script of
its own. `STYLE` is the inline fallback while a stylesheet is missing. Each route answers with
its own policy (`routes/pages.py`, `public_pages.FRAMED_CSP`, `DOOR_CSP`). Everything the
operator wrote is text: it is escaped, and the Markdown is turned into elements by the small
renderer below, which knows exactly the constructs the validator allows
(`landing.markdown_problem`): headings, paragraphs, emphasis, lists, quotes, fenced code and
links whose target passes `landing.safe_target`.
"""

# ruff: noqa: E501  (the markup is written as strings, one element per line)

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Callable, Iterable
from html import escape, unescape
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import quote, urlsplit

from maity_hub import catalog, landing_files
from maity_hub.landing import (
    AGENTS,
    ALPHA_MARKS,
    FENCE,
    LANGUAGE_NAMES,
    LANGUAGES,
    safe_target,
)
from maity_hub.legal import ADDRESS as LEGAL_ADDRESS

if TYPE_CHECKING:
    from sqlalchemy import Connection

# --- the visitor's language (§16.7) ----------------------------------------------------------


def ordered_languages(pages: Iterable[str], default: str) -> list[str]:
    """The languages of a setting in one fixed order, the default first and the rest
    alphabetically: never the order a database keeps the keys in (PostgreSQL's jsonb sorts them,
    MySQL's JSON does too), so the language bar, `hreflang`, the fallback page and the choice of
    a language when nothing matches are the same on every database (§16.7)."""
    return sorted(pages, key=lambda tag: (tag != default, tag))


def offered_match(tag: str, offered: list[str]) -> str | None:
    """The offered language a lowercase `Accept-Language` tag asks for: itself, or one with its
    primary subtag (`zh-CN` reads `zh-Hans`). Traditional Chinese is not served Simplified: such a
    reader goes on to the next language asked for."""
    if tag.startswith(("zh-hant", "zh-tw", "zh-hk", "zh-mo")):
        return None
    primary = tag.split("-")[0]
    for one in offered:
        if one.lower() == tag or one.lower().split("-")[0] == primary:
            return one
    return None


def choose_language(
    offered: list[str], default: str, query: str | None, accept_language: str | None
) -> str:
    """`?lang=` if offered, else the best match of `Accept-Language` among the offered
    languages, else the default language; the default itself only when it is offered."""
    best = best_language(offered, query, accept_language)
    if best is not None:
        return best
    return default if default in offered else (offered[0] if offered else default)


# `Accept-Language` is read only this far: the parts wholly within its first characters, at most
# so many, each tag at most the 35 characters BCP 47 asks every implementation to support. The
# work per request then depends on these limits, not on the header's size (§16.7): nothing past
# them is copied, split or converted.
ACCEPT_CHARS = 1024
ACCEPT_PARTS = 20
TAG_MAX = 35


def accept_parts(accept_language: str | None) -> list[str]:
    """The parts of an `Accept-Language` the hub reads: those wholly within its first
    `ACCEPT_CHARS` characters, at most `ACCEPT_PARTS`. A part the limit cuts is not read."""
    header = accept_language or ""
    if len(header) <= ACCEPT_CHARS:
        return header.split(",", ACCEPT_PARTS)[:ACCEPT_PARTS]
    # One character more: a comma there means the last part read ends at the limit.
    return header[: ACCEPT_CHARS + 1].split(",")[:-1][:ACCEPT_PARTS]


def best_language(offered: list[str], query: str | None, accept_language: str | None) -> str | None:
    """`?lang=` if offered, else the best match among the parts of `Accept-Language` the hub
    reads (`accept_parts`), else nothing."""
    if query in offered:
        return str(query)
    ranked: list[tuple[float, int, str]] = []
    for position, part in enumerate(accept_parts(accept_language)):
        tag, _, rest = part.strip().partition(";")
        if len(tag.strip()) > TAG_MAX:
            continue
        weight = 1.0
        if rest.strip().startswith("q="):
            try:
                weight = float(rest.strip()[2:])
            except ValueError:
                weight = 0.0
        match = offered_match(tag.strip().lower(), offered)
        if match is not None and weight > 0:
            ranked.append((-weight, position, match))
    return sorted(ranked)[0][2] if ranked else None


# --- Markdown ----------------------------------------------------------------------------------

# In a link a failed try gives characters back only to runs that cannot take them: the title starts
# with a space or a tab, which the target cannot hold, and neither holds the closing `)`; the
# spaces before the target, which the title's own leading space could also take, are taken whole
# (`*+`). A link's target and title hold no `[`, stay on their line and are at most LINK_MAX
# characters each (§16.7), so what one `[` reads ends at the next `[`, and the work grows with the
# text's length.
LINK_MAX = 2048
_INLINE = re.compile(
    r"`(?P<code>[^`\n]+)`"
    rf"|\[(?P<text>[^\[\]\n]*)\]\([ \t]*+(?P<target>[^)\[\s]{{0,{LINK_MAX}}})(?:[ \t][^)\[\n]{{0,{LINK_MAX}}})?\)"
    r"|(?P<bare>https://[^\s<>()]+)"
    r"|\*\*(?P<strong>[^*\n]+)\*\*"
    r"|\*(?P<em>[^*\n]+)\*"
    r"|(?<![A-Za-z0-9])_(?P<em2>[^_\n]+)_(?![A-Za-z0-9])"
)
# A heading's marks; its text is found by string operations (`_heading`), not by a pattern.
_HEADING = re.compile(r" {0,3}(#{1,6})\s")
_QUOTE = re.compile(r"^ {0,3}>\s?(.*)$")
_BULLET = re.compile(r"^ {0,3}[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^ {0,3}\d{1,9}[.)]\s+(.*)$")


def _heading(line: str) -> tuple[int, str] | None:
    """The level and text of an ATX heading line: the marks, at least one space, the text, and
    any closing run of `#` and the spaces around it dropped."""
    found = _HEADING.match(line)
    if found is None:
        return None
    text = line[found.end(1) :].strip().rstrip("#").rstrip()
    return len(found.group(1)), text


# Quotes nest at most this deep, as in the dashboard (web/js/markdown.js): the lines of a ninth
# quote are a paragraph in the eighth, without their own `>`; any deeper `>` stays text.
QUOTE_DEPTH = 8


def _link(text: str, target: str, *, me: bool = False, ugc: bool = False) -> str:
    if not safe_target(target):  # the validator refused these; a stored page never has one
        return escape(text)
    # A public page's words are its owner's, not the operator's: no endorsement (§16.9).
    rel = "nofollow ugc" if ugc else "noopener me" if me else "noopener"
    return f'<a href="{escape(target, quote=True)}" rel="{rel}">{escape(text)}</a>'


def inline(text: str, *, ugc: bool = False) -> str:
    out: list[str] = []
    last = 0
    for found in _INLINE.finditer(text):
        out.append(escape(text[last : found.start()]))
        last = found.end()
        if found["code"] is not None:
            out.append(f"<code>{escape(found['code'])}</code>")
        elif found["target"] is not None:
            out.append(_link(found["text"] or found["target"], found["target"], ugc=ugc))
        elif found["bare"] is not None:
            url = found["bare"]
            trailing = ""
            while url and url[-1] in ".,;:!?'\"":
                trailing = url[-1] + trailing
                url = url[:-1]
            out.append(_link(url, url, ugc=ugc) + escape(trailing))
        elif found["strong"] is not None:
            out.append(f"<strong>{escape(found['strong'])}</strong>")
        else:
            out.append(f"<em>{escape(found['em'] or found['em2'])}</em>")
    out.append(escape(text[last:]))
    return "".join(out)


def markdown(source: str, *, ugc: bool = False, depth: int = 0) -> str:
    """The HTML of a Markdown text; fenced code is text, a block is one element. With `ugc`
    every link is `rel="nofollow ugc"`, as on the public pages (§16.9). `depth` is the number of
    quotes around the text."""
    lines = source.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []
    index = 0

    def flush() -> None:
        if paragraph:
            out.append("<p>" + inline("\n".join(paragraph), ugc=ugc).replace("\n", "<br>") + "</p>")
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        opened = FENCE.match(line)
        if opened and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
            flush()
            mark = re.escape(opened.group(1)[0])
            close = re.compile(rf"^ {{0,3}}{mark}{{{len(opened.group(1))},}}\s*$")
            body: list[str] = []
            index += 1
            while index < len(lines) and not close.match(lines[index]):
                body.append(lines[index])
                index += 1
            index += 1  # past the closing fence (or the end: code to the end)
            out.append("<pre><code>" + escape("\n".join(body)) + "</code></pre>")
            continue
        if not line.strip():
            flush()
            index += 1
            continue
        heading = _heading(line)
        if heading:
            flush()
            level, text = heading
            out.append(f"<h{level}>{inline(text, ugc=ugc)}</h{level}>")
            index += 1
            continue
        if _QUOTE.match(line):
            flush()
            quoted: list[str] = []
            while index < len(lines) and (quote := _QUOTE.match(lines[index])):
                quoted.append(quote.group(1))
                index += 1
            if depth < QUOTE_DEPTH:
                inner = markdown("\n".join(quoted), ugc=ugc, depth=depth + 1)
                out.append("<blockquote>" + inner + "</blockquote>")
            else:
                written = "\n".join(part.strip() for part in quoted)
                out.append("<p>" + inline(written, ugc=ugc).replace("\n", "<br>") + "</p>")
            continue
        for pattern, tag in ((_BULLET, "ul"), (_NUMBER, "ol")):
            if pattern.match(line):
                flush()
                items: list[str] = []
                while index < len(lines) and (item := pattern.match(lines[index])):
                    items.append(f"<li>{inline(item.group(1), ugc=ugc)}</li>")
                    index += 1
                out.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
                break
        else:
            paragraph.append(line.strip())
            index += 1
    flush()
    return "\n".join(out)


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


def _language_link(tag: str, query: str = "") -> str:
    """A language of the footer: this page with `?lang=<tag>`, after `query` where the page's
    address needs one to stay itself (a stored page's `as=public`, or any other query the
    request already had)."""
    name = LANGUAGE_NAMES.get(tag, tag)
    href = f"?{query}&lang={tag}" if query else f"?lang={tag}"
    return f'<a href="{escape(href, quote=True)}" lang="{escape(tag)}">{escape(name)}</a>'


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
    model: dict[str, Any], nav: str, cta: str, theme: str | None, *, hidden_switch: bool = True
) -> str:
    """The landing page's header from the frame's model (§16.7.5); the theme switch only on a page
    that asks for it. `hidden_switch` is for a page whose own script unhides the button
    (landing.js). The app shell leaves it visible and disabled, so a visitor without script
    still has the same layout slot, without a focusable control that does nothing
    (tsk-d0ktrdakakhp)."""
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
    return (
        '<header class="site-header dz"><div class="wrap">'
        f'<a class="brand" href="/">{landing_files.svg("mark.svg")}maity</a>'
        f'<nav class="site-nav">{nav}</nav>{switch}'
        f'<a class="signin" href="{escape(sign_in["href"], quote=True)}">'
        f"{escape(sign_in['label'])}</a>{cta}</div></header>"
    )


def _landing_footer(model: dict[str, Any], *, on_landing: bool = True, query: str = "") -> str:
    """Columns as the design has them, drawn from the frame's model (§16.7.5): the platform,
    open source, the legal pages and the social links; below them the operator's line and the
    language switch (§16.7). On the landing page itself a link to one of its sections is its
    fragment alone; on any other page it leads to the landing page."""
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
        + " ".join(_language_link(one["tag"], query) for one in footer["languages"])
        + "</p>"
        if footer["languages"]
        else ""
    )
    return (
        f'<footer class="site-footer"><div class="wrap"><div class="foot-cols">{columns}</div>'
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
    # Here, not at the top: landing_stats reads the public projects, which render pages here.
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
    nothing (tsk-d0ktrdakakhp). `query` goes before `lang=` in the footer's language links."""
    nav = "".join(
        f'<a href="{escape(item["href"], quote=True)}">{escape(item["label"])}</a>'
        for item in model["header"]["nav"]
    )
    cta = _button(model["header"]["cta"], "btn-primary") if model["header"]["cta"] else ""
    switch = catalog.section("frame", model["language"])["theme"] if theme else None
    include_script = theme if theme_script is None else theme_script
    header = _site_header(model, nav, cta, switch, hidden_switch=include_script)
    footer = _landing_footer(model, on_landing=False, query=query)
    mark = landing_files.svg("mark.svg")
    header = header.replace(mark, re.sub(r'\s+style="[^"]*"', "", mark), 1)
    if model["language"] != lang:
        header = header.replace("<header ", f'<header lang="{escape(model["language"])}" ', 1)
        footer = footer.replace("<footer ", f'<footer lang="{escape(model["language"])}" ', 1)
    sheets = _frame_sheet_urls()
    head = frame_sheets()
    script = landing_files.url("landing.js") if include_script else None
    if script:
        head += f'<script src="{escape(script, quote=True)}" defer></script>'
    return Frame(header, footer, head, "" if all(sheets) else STYLE)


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
    model = _model(inputs, lang, accept_language)
    frame = public_frame(model, page_lang, theme=True, query=query)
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
