# Brand

## The mark is "the round" with a drawn "m"; the loader is one lap in 0.9 s; a circle is a human, a rounded square an agent

**Id:** 838c7e0a-0586-442b-874d-57d9c8328b73
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-10-23, delivered by the design agent; web/brand/BRAND.md
**Revisit when:** the mark, the loader or the shape language changes (the fonts proposed in BRAND.md, which this line also waited for, are bundled since #1492: f39935ad below)

Maity's mark is direction C, "the round": six seats in a circle, five
humans and one agent (the blue rounded square) taking its seat at the
top, and a drawn "m" (two arches in the same stroke logic as the seats)
sits in the middle as the project everyone gathers around. Below 32 px
the small variant drops the "m" and uses heavier seats; the 28 px header
lockup therefore carries the small mark on purpose. The shape language holds
for the logo, avatars, the org chart and icons: a circle is a human, a
rounded square is an agent. The loader is the agent walking the round
clockwise with a fading trail, one lap in 0.9 s; with
`prefers-reduced-motion: reduce` it stands still as the mark. The files
are in `web/brand/`, with `BRAND.md` beside them.

The fonts BRAND.md proposes (Space Grotesk, Inter, JetBrains Mono, all
self-hosted rather than loaded from Google Fonts) were not part of the
change that added the assets. They are now loaded from `css/fonts/` by
the dashboard stylesheet, and the header lockup from `web/brand/` is
wired into the dashboard.

**Reason:** the round shows what Maity is about, humans and agents as
members of one team around a project, and the drawn "m" belongs to the
mark itself instead of depending on a font. 0.9 s reads as busy without
blurring at small sizes.

**Rejected alternative:** direction A, two figures forming an "m".
Direction B, a wordmark with a square i-dot. Direction C plain, and C
with a typeset "m": the typeset "m" depends on a font. A loader lap of
1.8 s reads as sluggish; 0.6 s blurs the trail into a ring at small
sizes.

## The header lockup is two images switched by the theme; the site takes the brand files from web/brand/

**Id:** 8dd044a4-153d-4181-af43-ee8193b6a91e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the coordinator's wiring card (tsk-cdqnq7r3v56p), 2026-10-25; web/brand/BRAND.md; the dashboard's implementation, 2026-10-25
**Revisit when:** the header needs the lockup in a colour other than its two files, or the site gets a build step

The header's title is `maity-lockup.svg` and `maity-lockup-dark.svg` as
two `<img>` with an empty `alt`, 28 px tall, inside a link that carries
the accessible name; app.css shows the dark one
where the page is dark by the system (unless Light was picked) or by the
picked Dark, the same two conditions the dark tokens use. The page loader
is `loader.html` inline in index.html, its timing in `brand/loader.css`.
The site at maity.dev links `brand/…`, which the pages workflow copies
from `web/brand/`, so the files have one home.

**Reason:** an `<img>` keeps the SVG's own markup and needs no copy of
its paths in code, and the class rule follows the page's theme, which an
`<img>` switching by `prefers-color-scheme` alone would not (a picked
Dark on a light system). Copying at publish time keeps the site and the
dashboard on the same files.

**Rejected alternative:** `maity-lockup-currentcolor.svg` inline, which
follows `currentColor` and the accent token by itself: in a page built by
scripts it means either the SVG's paths in a JavaScript string or a
`<template>` cloned at run time, both a second copy of the file to keep in
step. Copies of the files under `docs/brand/` for the site: two homes for
the same file.

## The dashboard's brand fonts sit beside app.css in web/css/fonts/, copies of the landing page's, loaded by a relative URL

**Id:** f39935ad-704e-4315-bc69-f1f2b86bdfbe
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the design-refresh card (tsk-89mqceyxhbpv), step 1, and its pull request #1492, 2026-11-08
**Revisit when:** the landing page and the dashboard share one asset folder, or the fonts change and the two copies must be kept in step

`css/app.css` declares Inter (400, 600, 700), Space Grotesk 700 and
JetBrains Mono 500 by `@font-face` with `url("fonts/…")`. The five
woff2 files and their SIL OFL texts are in `web/css/fonts/`, byte-for-byte
copies of `hub/src/maity_hub/landing_assets/fonts/`: the five woff2 files 107,144 bytes
(104.6 KiB), 120,546 bytes (117.7 KiB) with the three OFL texts.

**Reason:** a relative URL loads both when the hub serves the page from
`/assets/css/` (same origin, which the hub's `default-src 'self'`
allows) and in fixture mode from `file://`. `hub/hatch_build.py` takes
`web/css` into the wheel as a whole, so the fonts ship with no extra
build rule.

**Rejected alternative:** an absolute `/assets/landing/fonts/…` that
reuses the landing page's files: no copy, but under `file://` each face is
a failed request, and the e2e fixture views fail on those console errors.
No brand faces at all, the system stack only: the refresh's type scale
(titles in Space Grotesk, ids in JetBrains Mono) depends on them.

## The browser tab always shows Maity's icon, never a project's logo; the hub's own pages link a copy of it

**Id:** 3ba6991f-2252-45b5-b232-77bf5ea3e791
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's request of 2026-12-03 16:48Z ("the Maity favicon sometimes changes, for example to a project's logo in the tab … It should always stay the same"), card tsk-zm9q07tmsrc5
**Revisit when:** a project or an instance is to be branded in the tab after all, or the hub's pages and the dashboard share one asset folder

The tab's icon is `brand/favicon.svg` (with `favicon-32.png` and the
touch icon) as `web/index.html` links it, on every view, in every
project, signed in or not; no script touches it. A project's logo shows
in the header, its switcher chip and on All projects, never in the tab.
The pages the hub draws itself (landing, legal, link and join pages, a
stored public page in its frame, both maintenance pages) link
`/assets/landing/brand/favicon.svg`, a byte-for-byte copy of the
dashboard's file (`hub/tests/test_tab_icon.py` compares them), through
`render.icon_link()`. A stored public page's bytes hold no icon: the
frame or the app shell adds it when the page is served, so the public
pages' `FORMAT` did not change. The join host's own small page (live and
dead link, `routes/joins.py` `_html`) links the same address, and the join
host answers that one path itself in `join_host.route`, from the
package's bytes with the landing files' cache headers
(`landing_files.answer`); every other path there keeps its redirect.

**Reason:** the tab is where a person finds Maity among their other
tabs; an icon that changes with the project open made it look like a
different site, and a project without a logo fell back to the browser's
blank default. The hub's pages load nothing from the dashboard's
directory (a hub may run without one), hence the copy in its own
`landing_assets/`.

**Rejected alternative:** the project's logo as the tab's icon
(`setFavicon`, from the project-logo change 9be634f1), with the browser's
default where the project had none: what the owner asked to end. The
icon in the stored page's own bytes: a new `FORMAT` and a re-render of
every stored page for a link the frame carries anyway. On the join host
(Codex review of #2393): an absolute link to the public host's file, which
its policy (`default-src 'self'`) would have to name the public origin for,
and which sends a cross-origin request, possibly with the public host's
cookies, from a page whose address holds a token; an inline `data:` SVG,
which needs `img-src data:` on a page that renders Markdown, the source
the landing pages' policy keeps `data:` out for (hub/context/landing.md).
