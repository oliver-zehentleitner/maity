# Public pages

## A visitor's public page stands in the landing's frame, the app's bar only where the frame cannot be read

**Id:** 6d168e98-d442-4a3a-bd1c-57158eeeb273
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-tp97v64vpy5z (PR 3 of 4: "the dashboard's visitor views with the same header and footer instead of the small bar"); the designer's approved mockups and README ("one website frame for every signed-out page", maintainer's approval in group chat seq 118113, 2026-11-12); `web/js/visitor.js`, 2026-11-13
**See:** shell.md#the-frames-stylesheets-are-switched-on-only-where-the-sign-in-or-registration-stands-signed-out-its-header-and-footer-beside-the-apps — e9ddc07e-71c0-47c7-bd12-6a7e4d2c35f0 — as of 2026-11-13

Signed out, a public page the dashboard draws (`js/visitor.js`: a person, an agent, an
organisation, a project and its views, a card) draws its content, then enters the frame with
`M.siteChrome.enter(path, null, { next: path })`, as "not found" does. The landing page's header
and footer stand around it, the app's bar is hidden, and the frame's footer takes the product
line's place. The header's **Sign in** carries `?next=` to the page, the model's own query kept,
as the bar's sign-in link did. The content is wrapped as the hub's stored pages are
(`section.stored-page > .wrap`), so it takes their look in the landing's tokens from
`public-pages.css`. The app's bar with its sign-in link is still drawn first and shows only where
`GET /site/chrome` fails. Signed in, a non-member's view is unchanged: that is the signed-in
frame, a later card.

**Reason:** a visitor moves between the hub's pages (`/explore`, a stored page with `?as=public`,
the sign-in) and the dashboard's at the same addresses. With the small bar they lost the
landing's navigation and had no footer at all, so one site looked like two. The frame was already
built for the sign-in, so the visitor's page reuses it rather than a third design.

**Rejected alternatives:**
- The app's small bar (brand, Sign in, theme), as before: no navigation and no footer, the reason
  for the card.
- The frame with the dashboard's own content styles: the content would keep the app's look
  between the landing's header and footer, unlike the stored pages it stands beside.
- A Sign in without `?next=`: the visitor would land on their own start after signing in, not on
  the page they were reading.

## A visitor's project page has the mockup's hero, band and tab bar; their rules are one stylesheet of the dashboard, loaded with the frame's

**Id:** ceca5e16-eb8f-4936-b15d-c4e75333959c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-9482zxza3gs3 and the lead's cut of it (PR 1: the parts that need no new data; the shared rules into web/css once, for the person and agent pages too); the designer's approved mockup (project.html, pp.css, README points 3, 5 and 8; the maintainer's approval in group chat seq 118113, 2026-11-12); `web/js/visitor.js`, `web/js/site-chrome.js`, `web/css/public-sections.css`, 2026-11-14
**See:** public-pages.md#a-visitors-public-page-stands-in-the-landings-frame-the-apps-bar-only-where-the-frame-cannot-be-read — 6d168e98-d442-4a3a-bd1c-57158eeeb273 — as of 2026-11-14

Signed out, a project's page and its views (`js/visitor.js`) open with the dark page hero of the
landing (`section.phero.hero.dz`): the crumb `owner / slug`, the project's tile, the title and, on
the Overview, the state chip, the about text, the hero's buttons, the project's links as one row
and who is online. The Overview adds a band of figures; every view then has the views as a bar
across the page (`nav.ptabs`), and the view itself stands under it in the stored pages' look.

- The tile is the project's first letter, as the hub's `/explore` draws it (`monogram` in
  `public_projects.py`, mirrored in the dashboard): projects have no picture.
- The members figure is the project's `members` (§16.9, the Team tab's count, those it names and
  those it only counts; since part 2, tsk-h822960mytm9 brought the field); the other figures are
  `statistics.totals`. A figure that is 0 or `null` is left out.
- "Try it" goes where the header's call to action goes (the frame model's `header.cta`, the
  landing hero's primary button), filled in once the frame is read: where the header has none,
  neither has the hero.
- A tab's own answer has no state, about, links or figures, so its hero has the crumb, the tile
  (from the slug), the slug, "Try it" and Report; the Overview's parts are not read a second
  time for it. "Try it" and Report stay on every view: the README (point 10) puts every tab under
  the same project hero, and Report stands under the title of every public page (§16.8).
- The about text's Markdown can use the dashboard's own tokens, which the dark zone does not set:
  `--surface-2` under a fenced code block (`.md-code`) and its Copy button, `--ok` for "Copied".
  The hero maps them to dark values. Inline code gets no ground there (the about text is
  `.sub.about`, not `.md`, so `.md code` does not apply): it stays on the hero's ground in the
  text's muted colour, which passes on the dark zone.

The rules (`.phero`, `.band`/`.stats5`, `.ptabs`, `.sec-h`, `.mgrid`/`.mcard`, `.prgrid`/`.pr`, …)
are `public-sections.css`, one file for the project, person and agent pages (the hub's
`/assets/landing/public-sections.css` since tsk-zhyqdtt5v59c, 2026-11-15; `web/css/` before).
It is the hub's third frame sheet (§16.7.5): `js/site-chrome.js` links it in `SHEETS` behind
`landing.css` and `public-pages.css` the first time the frame is entered and switches it on and off
with them; `index.html` no longer names it. A name the dashboard's `app.css` also
uses (`.dot`) is scoped to the part that draws it. Signed in, a non-member's view is unchanged.

**Reason:** the rules build on the landing's tokens and classes (`.hero`, `.dz`, `.wrap`, `.btn`,
`.stat`), which exist only while the frame's stylesheets are on; loaded after them, the same
selectors win without `!important`, and off the frame nothing of the app can be restyled. One
file keeps the person and agent pages that follow on the same rules instead of copies.

**Rejected alternatives:**
- The rules in `css/app.css`: they would apply signed in too, where the landing's tokens are
  absent, and load before `landing.css`, which then wins every rule of equal weight.
- The rules in the hub's `public-pages.css`: the hub's stored pages do not draw these parts yet,
  and the lead asked for them in `web/css`; the shared `.sec` and `.pmark` stay there, used by
  `/explore`.
- A link in `index.html` that stays where it is and always on: before the frame's stylesheets in
  the cascade, and on in the signed-in app.
- A `<link>` the frame adds by its own name: the shell versions only the files `index.html` names
  (and lists `brand/`, `js/i18n/`, `vendor/` for scripts), so it would be named without a version.

**Revisit when:** the hub's stored pages (`?as=public`) draw the same hero and band, so the rules
belong with `public-pages.css`; or the signed-in frame gets the same look.

## A visitor's project page shows twelve team cards and eight faces, a letter where no picture is, merges as cards and decisions as lines

**Id:** d0565716-aca3-48f1-8168-4752e733ca3a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-9482zxza3gs3, part 2 (the parts that needed tsk-h822960mytm9's data, #1816); the designer's approved mockup (project.html: twelve cards, "All 29 members →", nine faces and "+12", PR cards over a decision list; README points 3, 5 and 6; the maintainer's approval in group chat seq 118113, 2026-11-12); docs/api.md §16.9 (`people`, `agents`, `members`, `ticker[].merge`, `online.named` with `picture`); `web/js/visitor.js`, 2026-11-15
**See:** public-pages.md#a-visitors-project-page-has-the-mockups-hero-band-and-tab-bar-their-rules-are-one-stylesheet-of-the-dashboard-loaded-with-the-frames — ceca5e16-eb8f-4936-b15d-c4e75333959c — as of 2026-11-15

Signed out, a project's Overview (`js/visitor.js`) draws under the tab bar two sections across the
page, in the mockup's section style: **Team** and **Recently merged**. The hero's **Right now**
shows who is online as faces.

- Team: the people, then the agents, in the hub's order, the first 12 as cards (picture, name,
  `@handle`, role chip, an agent's harness, a dot while the member is in `online.named`). The line
  beside the heading counts the listed people and agents; the link "All N members →" leads to the
  Team tab and names `members`, so a member the page only counts is there too.
- Right now: the first 8 of `online.named` as a stack of faces, each a link to the member's page
  named by its `aria-label`, then "+N" for the rest of the named.
- A picture is the public address the hub sends, asked at the size it serves (`?s=64` for the
  stack's 30 px, `?s=128` for a card's 44 px). Where the hub sends none (a person whose profile is
  off), the address is not the hub's own, or the image does not load, the face is the member's
  first letter, the same rule as the project's tile. A person is round, an agent a rounded square.
- Recently merged: the ticker's `merge` entries as pull request cards from `merge`'s fields
  (number, "Merged", time, title, author, areas), each a link to the pull request; every other
  entry (a decision) as a line in a list under the cards. Without a merge the heading reads
  "Recently". All entries the hub sends are drawn: §16.9 caps them at 20 of the last 7 days, the
  sentence under the heading says so.
- Signed in, a non-member's view keeps its lists: `public-sections.css` is off there.

**Reason:** the mockup shows 12 cards and a stack of 9 faces in a hero panel that must not wrap on a
phone (8 faces + "+N" fit 390 px); a page of 30 cards would push what happened lately far down,
and the Team tab already lists everyone. The letter keeps a card the same size whatever the
profile says, and needs no account id, which the generated identicon would (§6.10). The hub sends
merge facts as fields so that no client parses `text`.

**Rejected alternatives:**
- The dashboard's identicon (`M.avatar`) as the placeholder: it is built from a member id the
  public data does not carry, and would differ from the hub's own pages.
- Every member as a card: long for a team of agents, and the Team tab is one click away.
- Merges and decisions mixed in one list, as before: the mockup splits them, a merge has facts a
  decision has not.
- Restyling the Board, Team, Organisation and Why tabs in the same PR (README point 10): the Team
  tab's answer carried no pictures, and the lead asked for small PRs; done in part 3
  (703f091b-fa40-47f9-9c02-b0a8036ea48f).

**Revisit when:** the Team tab's answer carries pictures (it can then draw the same cards), or the
ticker's limit of 20 changes.

## A visitor's person and agent pages have the mockup's hero, band and cards; a missing picture is the letter, the networks are built as the hub builds them

**Id:** ef3a254d-6ab5-419a-9dd1-cda1f9381821
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-2t7efzj1p8zt (the person page without tabs, the agents as cards; the owner's picture null while the owner's profile is off drawn as a placeholder; the stored first paint changed as little as possible, the hub's skeleton rendering of these pages a later PR); the designer's approved mockup (overview.png, README-public-pages.md); docs/api.md §16.9 (`person`, `agent`); `web/js/visitor.js`, `web/css/public-sections.css`, 2026-11-15
**See:** public-pages.md#a-visitors-project-page-shows-twelve-team-cards-and-eight-faces-a-letter-where-no-picture-is-merges-as-cards-and-decisions-as-lines — d0565716-aca3-48f1-8168-4752e733ca3a — as of 2026-11-15

Signed out, a person's page (`/<handle>`) and an agent's page (`/<owner>/agents/<handle>`)
(`js/visitor.js`) stand in the landing's frame as a project's page does, with the same
stylesheet (`/assets/landing/public-sections.css`, the hub's since tsk-zhyqdtt5v59c,
`section.profile-view`):

- Hero (`section.uhero.hero.dz`): the 128 px picture (96 px on a phone, stacked above the name),
  the crumb Person or Agent, the h1, a meta line (`@handle`, Online, member since). A person's
  bio, website and networks as chips (`.socs`); an agent's "Agent of" its owner with the owner's
  22 px picture, and its harness and model as facts (`dl.facts`). The Report link under them.
- Band: the figures of the last 30 days, three for a person, four for an agent (with handovers).
  A 0 is drawn, as the mockup draws it; a figure the hub does not send is left out.
- The public projects as tile cards with the role (`.pgrid`, three columns, one on a phone); on a
  person's page the agents as the project page's member cards (picture, roles, harness).
- A picture the hub sends as null (the person's own, or an agent's owner while the owner's
  public profile is off) is the first letter, the project page's rule.
- A network link is built in the SPA by the same rules as the hub's stored page
  (`person_links.address` in `hub/src/maity_hub/person_links.py`: github, gitlab, x, mastodon `@user@host`, bluesky, linkedin;
  discord as text), `rel="me nofollow"`.
- Signed in, a non-member's view keeps its lists.

The classes are a contract: since PR 4 of tsk-zhyqdtt5v59c (2026-11-16) the hub stores these pages
in the same structure (`public_design.profile`, from the same `data`), so the shell's first paint is
this page and the drawing over it keeps its place; smoke compares the drawing with the hub's
skeletons (`web/tools/public-skeletons.json`, kinds `person` and `agent`). Until then the stored
first paint was left as is, in its simpler column.

**Reason:** one look for all public pages, light and dark, desktop and phone, from the stylesheet
the project page already loads. A 0 on a person's band says "nothing this month", which is a
fact about the person; on a project's band an empty figure was hidden because a project has more
figures than room. The letter keeps the owner line and the hero the same size whatever the
profile says and needs no account id. Building the network addresses in the client needs no
contract change: §16.9 sends the handles, and the hub's stored page already has the rules.

**Rejected alternatives:**
- The hub sending finished network URLs in `social`: a contract change for addresses both sides
  can build from the handle; open if a network's address rule ever becomes non-trivial.
- Hiding a 0 on the profile band as on the project's: the mockup draws it, and three or four
  figures always fit.
- Redesigning the stored first paint in the same PR: the hub's skeleton rendering was planned as
  its own PR that copies this markup (it landed as PR 4 of tsk-zhyqdtt5v59c); changing it twice
  would have collided.
- The dashboard's identicon as placeholder: see d0565716-aca3-48f1-8168-4752e733ca3a.

**Revisit when:** §16.9's `social` changes shape, or the network rules of
`person_links.py` change (the hub's stored page and this view build the links the same way).

## A visitor's Board, Team, Organisation and Why tabs are sections across the page in the Overview's style, their content unchanged

**Id:** 703f091b-fa40-47f9-9c02-b0a8036ea48f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-9482zxza3gs3, part 3 (the lead's cut, seq 134942 and 135122: the tabs in the section style, with the members' pictures in the Organisation tab by the Team tab's rule, seq 135036); the designer's approved mockup's README, point 10 ("their content stays as it is today … drawn in the same section style (cards, chips). They are not mocked separately"); docs/api.md §16.9 (`team`, `organisation` with `picture`); `web/js/visitor.js`, `web/css/public-sections.css`, 2026-11-15
**See:** public-pages.md#a-visitors-project-page-shows-twelve-team-cards-and-eight-faces-a-letter-where-no-picture-is-merges-as-cards-and-decisions-as-lines — d0565716-aca3-48f1-8168-4752e733ca3a — as of 2026-11-15

Signed out, each of a project's Board, Team, Organisation and Why tabs (`js/visitor.js`) draws one
section across the page under the tab bar (`section.sec.tab-sec`), as the Overview's Team and
Recently merged do: an h2 with the tab's name and a line beside it, then the tab's parts. A card's
own page keeps the stored pages' column.

- Board: the same columns (the app's grid, sideways on a phone; the empty board's focusable region
  kept), each a panel; a column's name is an h3 and a card's title an h4 under the section's h2; a
  card's label a chip. The line counts the cards shown.
- Team: every member the tab names as the Overview's card (picture or letter, name, `@handle`,
  role chip), the people first, then the agents; those it only counts as their number beside a
  role chip. No online dot and no harness: the tab's answer has neither, and the Overview's cards
  are one click away.
- Organisation: the same tree and the same rule against a line back to a node already drawn, each
  node a small card (a 30 px picture or letter, name, `@handle`, role chip) that links the member's
  page; a node the page does not name is only its role chip, in a dashed box. The lines to those
  who report to a node are a border at their left, indented less on a phone.
- Why: the entries' count beside the heading; the family as cards with the name's first letter
  (the project tile's rule), each a link to its published dashboard where one is safe; what needs
  attention as lines with its status as a chip. An unread Why says so in the section.
- Whether a member is an agent is read from its page, `/<owner>/agents/<handle>`, as the hub builds
  it; the Team and Organisation answers carry no other mark.
- Signed in, a non-member's view keeps its lists and headings: `public-sections.css` is off
  there, and `framed` is false.

**Reason:** the README asks for the tabs in the same section style without a mockup of their own and
with their content unchanged, so each tab reuses the Overview's parts (the section head, `.mgrid`
and `.mcard`, the faces, the chips, the `.dec` lines) instead of new shapes; a reader moving
between the tabs sees one page. Pictures in the Organisation tab come from its own answer, by the
Team tab's rule, so the tab needs no second read.

**Rejected alternatives:**
- The tabs in the stored pages' narrow column, restyled there: the Overview's sections run across
  the page and the bar above both is as wide as the window; a narrow column under it read as a
  different page.
- The Organisation as a drawn chart (boxes side by side joined by lines): a wide team would scroll
  sideways on a phone; the indented tree, as the signed-in Organisation tab (`js/org.js`) draws
  it, keeps the hub's order and wraps.
- Telling an agent from a person by `trust` in the Team tab's answer: `trust` is the membership's
  trust level, not a kind, and the Organisation's answer has none.
- New words for the lines beside the headings: the Overview's ("3 people and 26 agents"), the
  board's "N cards" and the Why's "N entries" exist in every language already.

**Revisit when:** the mockup draws these tabs itself, or the Team or Organisation answer gains
presence or a harness.

## A public page the dashboard draws ends without the Maity product line, also after the stored page is replaced

**Id:** 36e40c17-5478-4316-b878-6485163064f3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision req-3safqb9endvh on the web P3 roll-up (tsk-gsk31zvpfv02, 2026-11-20): no, a replaced public page does not show the Maity app footer, public pages keep their own footer; card tsk-qss8nj3bh5zz; headless Chrome against a local hub on main 25afebdd2
**Revisit when:** a signed-in reader of a public page gets the landing's frame too, or the product line's rule in §16.13 changes

When the dashboard draws a public page (`js/visitor.js`: a person, an agent, a project and its
views, a card), the product line (§16.13) is off for that drawing, whoever reads it. Before, it
was off only for the first drawing of a stored page the hub put into `<main>`
(`data-public-page`). On main 25afebdd2, signed out, a stored public page whose `GET /site/chrome`
failed showed no product line on load, but an in-app move to its Board tab brought the product
line back under the public page; signed in, an outsider's view of a public page ended with it.
`render()` decides the line anew for each drawing, so the next view that is no public page gets
it back.

**Reason:** a public page is the operator's site with its own footer, the frame's, and the
product line belongs to the app. The first drawing was the only one that knew the stored page
had been served.

**Rejected alternatives:** unknown; the decision names none.
