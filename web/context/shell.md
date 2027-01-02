# Shell

## Several projects: a switcher on every screen, and the cross-project inbox as the landing page

**Id:** b8378331-be5c-4349-96ab-ed44a8563c4e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's multi-project requirement, relayed by the coordinator, 2026-10-21; the dashboard's implementation, 2026-10-21; re-checked when the tabs became the browser's own (card tsk-p6aye59z0k7g), 2026-11-06
**Revisit when:** a human asks to land on one project
**See:** inbox.md#the-inbox-is-the-first-screen-the-other-tabs-follow-in-the-navigations-order — a8f4ac34-b7be-47f0-aaec-dc494e6c2080 — as of 2026-10-21
**See:** shell.md#the-project-tabs-are-the-browsers-own-moved-by-dragging-by-altshiftarrow-or-from-the-tabs-menu — cd4fe2ba-aaa7-47fd-aa04-43e97207d5d6 — as of 2026-11-06

One account holds many projects. The header of every screen carries a
project switcher: each project this browser has open as a tab, with its
state and the number of open requests waiting for this human, plus "All
projects" with the total. A switcher row too long is answered by closing
tabs (cd4fe2ba). The
cross-project view (`/all`) is the inbox across every project, each
entry labelled with its project and that project's state, answered in
place. Opening the dashboard without a route lands there when the human
belongs to more than one project, and on that project's inbox when there
is only one. Everything else lives under `/<owner>/<slug>/...`.

**Reason:** the requirement is that the human sees from anywhere that a
project needs them; a count beside every project name does that on every
screen, and a landing page across all projects keeps "the inbox is the
first screen" true when there is more than one inbox.

**Rejected alternative:** landing on the last project used — it needs
remembered state, and it hides what waits elsewhere behind the switcher
on exactly the screen opened first. A project chooser as the landing
page — one click more before the first answer, and it shows counts but
not the requests themselves.

## The project tabs are the browser's own, moved by dragging, by Alt+Shift+Arrow or from the tabs menu

**Id:** cd4fe2ba-aaa7-47fd-aa04-43e97207d5d6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision of 2026-11-06 on request req-6zp8zjwabmds, relayed on card tsk-p6aye59z0k7g; the dashboard's implementation, 2026-11-06
**Revisit when:** the account keeps the open tabs too, or the tab row gets groups or pinned tabs (the starred tabs of 2026-11-19 are close to pinned ones: the entry below, f461c919, keeps this model and adds them to it)
**See:** https://github.com/oliver-zehentleitner/maity — 6e21a45a-26a7-46a0-b7c4-f7213718225b — as of 2026-11-06

Which projects the header shows as tabs, and in which order, is kept in
this browser per viewer (`js/tabs.js`); without storage it holds for the
visit. A browser with nothing kept starts from the account's
`start_tabs`, or with every project when that is `null`. A project the
browser has not seen yet opens as the last tab; one opened by its
address gets its tab back. A tab moves by dragging, by Alt+Shift+Arrow
on the focused tab, or by Move this tab left/right in the tabs menu
beside the row, which also opens and closes each project (switches that
keep the menu open) and keeps the current row as the start set. Each
move is announced with the new place. A project's start-set switch also
sits in its own settings (Mine). The cross-project inbox can be filtered
to projects with an open tab; personal requests always stay.

**Reason:** the split between browser and account is the maintainer's
(the contract entry above). The rest is inferred from the dashboard's
existing rules: nothing is drag-only (the board's Move and Place menus),
so a single pointer or a keyboard reaches every move a drag makes; and
a filter that hides personal requests would hide requests with no tab
to open them from.

**Rejected alternatives:** unknown beyond the contract entry's.

## A public project one is no member of is a dashed tab for the browser session that opens the project's member views; a starred one is a dashed tab among one's tabs, opened after start_tabs

**Id:** f461c919-3041-4558-af0e-e44127041a01
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's spec on card tsk-kqn8zhptf06k (the dashed outsider tab, the star that anchors it, member views limited to the outsider's rights); the owner's correction of 2026-11-19 (no separate view for outsiders: the dashed tab renders the normal member views with the controls the outsider has no right to hidden, fed by the member routes #2001 opens, and no public-page fallback inside the tab, not even as an interim) and their scope change the same day (seq 169849: outsiders see Why too); docs/api.md §2.3, §5.1 "Stars" and §6.30 Q2, as #2001 and #2078 built them (hub access.py `OUTSIDE_READS`, `PUBLIC_REPOSITORY_READS`; routes/keep_the_why.py); the lead's answers to the web plan's questions Q2–Q8, 2026-11-19, and their rulings on card tsk-2fxc53xqf922 (seq 201203: an owner of an agent or runner in the project is a plain outsider in the tab; one Why sentence for every reason the hub closes it; a slot for "Add your agent"); the card's note nte-n3vef4qz1838
**Revisit when:** the hub opens another member route to an outsider, or closes one; the Why reads answer an outsider with a reason the dashboard could say; an outsider action needs a place in the dashed tab's own head again (the slot was removed on 2026-11-29, entry 4eb9da9c-76d8-473b-a819-e40609d31950); or the contract lets an unstarred tab outlive its browser session
**See:** shell.md#the-project-tabs-are-the-browsers-own-moved-by-dragging-by-altshiftarrow-or-from-the-tabs-menu — cd4fe2ba-aaa7-47fd-aa04-43e97207d5d6 — as of 2026-11-19

A signed-in human who opens a public project they are no member of gets
a tab for it in the switcher, drawn with a dashed outline, that links to
the project's Overview and is current while any of its views is shown
(`js/tabs.js` `visit`, `js/app.js` `outsiderTab`). There is no separate
view for outsiders: the tab opens the project's member views, Overview,
Board, Team and Why, read from the member routes the hub opens to an
outsider (§2.3, #2001: the project, its members, its cards with their
history and notes, its logo and banner; #2078: the three Why reads,
only while the hub found the repository public), with every control
they have no right to left out (`js/trust.js`: `outsider(ctx)` and
`writes(ctx)` beside the trust helpers, which already answer no for a
reader with no trust: no card created, moved, assigned or watched, no
note added or edited, no member managed, invited or chatted with, no
agent joined; Report stays, naming a person or an agent as a stranger
does, §16.8: a handle, a global name). What the hub sends an outsider
less is left out, not drawn empty: no presence dot or word, no online
count in what a member leads, no Actions or Paused column, no link to
answer a request a card waits for. A member's name links to their page there
(`opensViews(ctx)`, `ctx.outsideViews`), which a group chat read along
(`/observe`, also `ctx.outsider`) keeps unlinked; card and request ids
in text stay unlinked for both, since an id can lead into a view closed
to them (`js/ids.js`). A person who owns an agent or a runner in
the project is a plain outsider here: the owner calls §2.3 keeps for
them stay with the CLI and the API, and the tab offers none of them,
not even for that agent. Since 2026-11-29 (the lead's card
tsk-0mm651tfss4a, §9.1 of PR #2268) one exception: the owner of an agent
with trust `outside` chats with it in the tab and on Chats (entry
efdc7f10-6e22-4c6f-8dd0-b7233c86f473); and since tsk-s80r0zyp5ya3 a
second: that owner manages the agent on the tab's Agents, its
credentials and its removal, and starts it on a runner of their own
(entry 3b9e6c1d-58a4-4f27-9c0e-7d21a8f4b5e6); every other owner call
stays out. Where the Why reads answer `not_found`, Why
says in one sentence that the project's Why is not shown outside it,
naming no reason, since the hub answers the same for a repository that
is not public, for none, and for a project outside the operator's own
namespaces (`js/why.js` `outsideState`). Until 2026-11-29 the head of
every view in the tab carried a slot for the outsider's own actions,
which "Add your agent" filled; since then the slot is gone and an
outsider brings an agent in with the member's Join an agent in the Team
page's head (entry 4eb9da9c-76d8-473b-a819-e40609d31950). Each view is switched on for outsiders
in the nav itself (`NAV`'s `outsider: true`), Why's included, so one
flag takes a view out; every other route of the project, the inbox,
chat and settings among them, is the dashboard's "not found", and a
project the hub does not let them read is "not a member", as before.
The project's own address leads an outsider to its Overview; a public
page's Report coming back with `?report` at that address or at a public
view's (Board, Team, Organisation, Why) leads to `overview?report`, the
Overview's form open, as it does for a member.
The bootstrap bundle and the event feed are a member's (§5.4, §8.3):
an outsider's views read on their own and offer no reload on events.

Each such project opened gets a tab of its own, kept in sessionStorage
under `maity.tabs.outsider.<me.id>` (every access in try/catch, in
memory without storage) with the project's id from its view, named by
its full name, after the member and starred tabs, until it is closed
from the tabs menu or the browser session ends; it is never sent. Its
empty star stars it (`PATCH /me` with `starred` whole, the id last);
the tab is then a starred one. The projects `/me` lists as `starred`
are tabs like memberships: a browser with nothing kept opens
`start_tabs`, then the starred projects; a star added elsewhere opens
as the last tab, as a new membership does. A starred tab is dashed too,
since dashed says "not a member", and carries a filled star whose
button takes the star off (`PATCH /me` with the rest in order); the tab
then stays, unstarred, for the session. Closing a starred tab hides it
in this browser and keeps the star. A refused `PATCH` leaves the star as
it was and says why; refused as `member`, `/me` is read again and the
project turns into a member's tab. Stars show only in the tab row and
the tabs menu; `start_tabs` stays memberships only, and the inbox's tab
filter and grouping follow member tabs alone. Signed out, a visitor
still gets the project's stored public page (§16.9).

**Reason:** the owner's: an outsider reads the same project as a member,
less what they may not do, so the same views serve both, and a second
set of views for outsiders would drift from the members'. The tab is
the way in, so it opens the views directly.

For the tab's lifetime: §6.30 Q2 says an unstarred tab "lasts as long as the
browser session that opened it". sessionStorage is that browser
session: it survives a reload and dies with the session. The star is
the contract's way to keep a project (§5.1), so a starred tab must not
depend on this browser's storage, and treating it like a membership
reuses the `known` rule the tab row already has (cd4fe2ba). Keeping
the star on close mirrors a member tab, whose close never leaves the
project.

**Rejected alternatives:** the stored public page inside the tab, as
this entry first had it while the hub's outsider read was missing, or
as a fallback where a member route fails (the owner, 2026-11-19: there
is no separate view for outsiders, and no public-page fallback inside
the tab, not even as an interim); a view of their own for outsiders (the
same reason); a Why sentence per reason the hub closes it (its
`not_found` does not say which, and naming one, such as "the repository
is not public", would be false for the others); the owner actions of an
agent's owner inside the tab (the lead: a plain outsider there); kept in localStorage until closed (Q2's wording rules it out:
it would outlive the session and come back in a fresh start); gone on
leaving the project's page (Q2: "not until the reader moves to another
tab"); kept in memory only (it dies on a reload, which is no end of the
session); a × of its own on the tab (member tabs close from the tabs
menu, and a second way would differ from them); closing a starred tab
unstars it (the star is the account's, a tab this browser's: cd4fe2ba's
split).

**Superseded in part, 2026-12-25:** 7c33454d-f8f8-488e-bd56-7f1508ed6f69
(the entry below, the owner's decision req-h6sxpknx9jpy). A view the
tab does not open is no longer the dashboard's "not found" for an
outsider (the owner of an agent from outside included, for every view
their own do not cover): it is the stored public page,
or the Overview where there is none. The rejected "stored public page
inside the tab" still holds for the views the tab opens (Overview,
Board, Team, Why), which stay the member views this entry describes.

## A signed-in non-member of a public project sees its public page in every view the dashed tab does not open, never "not found"

**Id:** 7c33454d-f8f8-488e-bd56-7f1508ed6f69
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-h6sxpknx9jpy, 2026-12-25 (option A: "public is public", one consistent rule; a logged-in user who is not a member of a public project and has no own agent there sees the public page instead of "not found"); card tsk-j1xdp6qyt9rg and the lead's answers to its plan the same day (keep the dashed tab and its member views; a view with no public counterpart leads to the Overview with the address replaced; the outside-agent owner's own views stay as they are; private projects stay "not found"); the lead's decision of 2026-12-25 on PR 2849 that the owner of an agent from outside gets the public pages too, for every view their own views do not cover ("that's the owner's 'public is public, never not found' line"); docs/api.md §16.9 "The public views of a project" and its Agents item, §16.11; `web/js/app.js` `visitsPublic`, `web/js/visitor.js` `page`
**Revisit when:** a project view gets a stored public page of its own (Agents, contracted in tsk-vkhf68y3664g: `canBePublic` and `draw` in js/visitor.js take it, and this rule draws it with no change here); the owner of an agent from outside gets another view of their own (it is offered then, and leaves this rule); or the hub opens another member route to outsiders, so that a view moves from this rule into the tab's member views
**See:** shell.md#a-public-project-one-is-no-member-of-is-a-dashed-tab-for-the-browser-session-that-opens-the-projects-member-views-a-starred-one-is-a-dashed-tab-among-ones-tabs-opened-after-start_tabs — f461c919-3041-4558-af0e-e44127041a01 — as of 2026-12-25
**See:** https://github.com/oliver-zehentleitner/maity — 7c3e91d2-5b4a-4f86-a0d7-2e9b61c4f835 — as of 2026-12-25

In the dashed tab of a public project (f461c919), a view of the nav the
tab does not open is drawn, for an outsider, as a visitor reads that
address: `M.visitor.page` with
`signedIn: true` reads `GET /public/pages/{path}` and draws the stored
page read-only inside the view, under the reader's own header, the
dashed tab current (`js/app.js` `visitsPublic`, `visiting`). Today that
is Organisation. Where the hub stores no page for the view (Inbox,
Chat, Messages, Ticker, Memory, Jour fixe, Managed agents, Settings, an
event, and Agents until its page is built) the reader is led to the
Overview with the address replaced, as `…/overview/swarm` already was.
A word that names no view stays "not found", as for a visitor. The
views the tab opens (Overview, Board with a card's page, Team, Why) are
unchanged, and so are a member's views, a private project ("not a
member": the hub reads it to no outsider, so no page; the one view
kept is the direct chat of an agent from outside with its owner,
§9.1, made from the chat's own item with no `keptProject`, so this
rule never applies there), and
the own views of the owner of an agent from outside (Inbox, Agents,
Managed agents, Chat), which are offered to them and so never reach
this rule; every other view is drawn for that owner as for any
outsider (the lead's decision of 2026-12-25). The hub is not changed: `GET /public/pages` answers the same
for everyone and never looks at the session.

**Reason:** the owner's: public is public, one consistent rule. Under
the 2026-11-19 rule the project's Agents page (#2810's contract) was
visible to a visitor and "not found" to a signed-in stranger, the
reader with more standing seeing less. Reusing the visitor's drawing
(the precedent is an agent's page, drawn the same way for a signed-in
reader) adds no second shell and nothing to keep in step: what the
hub stores is what both readers get. The Overview for a view with no
public page follows "never not found" for a public project, and keeps
Back off a dead end, as the swarm's redirect does (routing.md 66f1d8b8).

**Rejected alternatives:** the visitor's rendering for every view of a
plain outsider, the member views of the tab removed (option B of the
plan): it would undo the owner's own dashed-tab design (f461c919) and
rework stars and the outside-agent owner's views, for no reader the
decision names. "Not found" kept for a view with no public counterpart:
it is the very answer the decision removes. "Not found" kept at the
other views of the owner of an agent from outside (the first build of
this entry, reading the decision's "has no own agent there" literally):
the lead overruled it the same day, since it left that owner seeing
less than a stranger, against "public is public, never not found".

## A private project carries a lock after its name, from the project's own public_page

**Id:** fccd0d35-4bfc-44d8-8083-66765ec5a80f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-5t3qd0m9rj6r (the owner in the project chat, 2026-11-10, seq 105399: a private project's tab shows a symbol after its name saying it is private; the proposal approved in seq 105431); the owner's answer on req-tj5y18pc44qz, 2026-11-10 (`public_page` on `GET /me`, the lock following `public_page` alone)
**Revisit when:** a project gets a visibility other than `on` and `off`, or the tabs read their projects from somewhere other than `/me`
**See:** shell.md#the-project-tabs-are-the-browsers-own-moved-by-dragging-by-altshiftarrow-or-from-the-tabs-menu — cd4fe2ba-aaa7-47fd-aa04-43e97207d5d6 — as of 2026-11-10

A project whose `public_page` is `off` (§16.9) shows a small padlock (`M.icons.lock`, 12 px, the muted text colour, either theme) right after its name in these places: its tab, its entry in the tabs menu, the project header, and on All projects the project label of each request to the project and the project's group heading. The name stands without a lock elsewhere: a personal request that names a project keeps its "Personal · <project>" label, as it is the human's own request, not the project's (`inbox.js` `projectBadge`); an open request's Project fact (`inbox.js`, `inbox.fact.project`); the project filter on All projects, whose `<option>` cannot hold an icon; and a conversation's project mark in the chat list, which carries the name only in its title (`chats.js`). The lock is `role="img"` named "Private" (`new_project.private.label`), with the create form's sentence as its tooltip (`new_project.created.private`), so it does not rest on the picture alone. A public project, the default, carries nothing. `GET /me` lists `public_page` with each human's project (§5.1), so the row of tabs marks a project without reading each one.

**Reason:** the owner wants to see at a glance which of their projects only members can read. The lock follows the project's own setting, not whether a page is served: an archived or held project that is `on` stays unmarked, because those states have marks of their own (the state dot, the moderation notices), and the lock says what the owner chose.

**Rejected alternatives:**
- A "Private" text label in the tab: on a phone it takes too much of the row's width.
- An emoji: it is drawn by the font, in its own colours, not in the theme's.
- Reading each project for its visibility, or the lock only where the open project is known: the first is a read per tab, the second would leave the tabs, the menu and All projects without it.
- The lock when no page is served (archived, held, an owner suspended): it would mark projects the owner made public, for reasons the lock does not name.

## The dashboard asks the hub no capability question; a route it calls that is missing is an error

**Id:** e1699490-402f-45ac-9461-d85189411559
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's alpha rule (no compatibility layers before launch, 2026-10-29); the coordinator's rulings on tsk-wgg2t8ngx9xg (the notifications fallback and the "not on this hub" mechanism removed, `hubHas` and `hubBody` with them, and the field-presence checks in the same PR), 2026-10-30; hub/src/maity_hub/app.py (every router mounted unconditionally); hub/src/maity_hub/project_views.py, member_views.py (one module, views.py, until tsk-mdjps8xhj7qv) and policy.py (the fields every project and member view carries)
**Revisit when:** Maity leaves alpha and a dashboard must run against an older hub (§1.6), or the hub mounts a route only under a setting

The page no longer reads `GET /openapi.json`: there is no `M.api.hubHas`,
`M.api.hubBody`, `M.api.missingRoute`, `M.api.absent` or
`M.dom.notOnHub`. Every control is offered by the page's own rules
(role, trust, project state), and every route it calls is called; a
404 or 405 from one is an error and is said as one. Nor does the page
test whether the hub sends a field it always sends (`"signing" in
policy`, `"logo" in project`, a card's `parent`): only fields the hub
sends to some readers or under a condition are tested, such as a
member's `owner_preferences` or `keep_the_why_unconfirmed`.
The notifications' counts are read like any other call: until they are read the switcher
counts the open requests from `/me`, and a failed read is said.
Settings a hub really may have off stay explicit in its answers, such as
`409 attachments_not_configured` or a sign-in method's `method_disabled`.

**Reason:** the dashboard and the hub ship together from one
repository, and the hub mounts every router without a condition, so a
route "not on this hub" only happens with an older hub, which nobody
runs in the alpha. The machinery cost a request per page, a muted text
per feature and a branch per view, and it hid a broken deploy behind a
quiet line.

**Rejected alternative:** keeping the machine-form checks for the
controls only: the same dead branches in each view, for the same hub
that does not exist. Keeping the quiet line for a 404: a missing route
now means something is broken, and that should read as broken.

## A control for a route a hub may lack is offered only when the hub's machine form lists it; an unreadable one keeps the control

**Id:** 51dab38e-abd9-4848-91ed-a066eea39e9f
**Type:** decision
**Status:** superseded
**Superseded by:** e1699490-402f-45ac-9461-d85189411559
**Evidence:** confirmed
**Source:** the coordinator's web-vs-live audit and its card (tsk-x995qwddkrk2), 2026-10-23: on maity.team "New group chat" and "Attach files" were offered while the hub served neither; the dashboard's implementation, 2026-10-23
**Revisit when:** every hub the dashboard serves has group chats and attachments, or the hub answers a capability list of its own

`M.api.hubHas(method, path)` reads `GET /openapi.json` once per page and
says whether the hub serves a route, the `/api/v1` prefix and the
parameters' names not compared. New group chat, the form at
`/<owner>/<slug>/chat/new`, the blind removal in Project settings and reading
along from outside a project need `POST /projects/{slug}/conversations`;
without it the chat list says "This hub has no group chats yet." instead
of looking empty. Attach files needs `POST /projects/{slug}/attachments`
and is hidden, too, once the hub answered 404 to the pending list. The
Ticker asks the same way. A machine form that cannot be read counts as
"served": the controls stay, and a failure says itself where it happens.

**Reason:** the hub has no capability list, and its machine form is the
one place that says which routes it serves; the routes in question could
not be probed without side effects (a POST would create) or tell apart
(`GET …/conversations` exists on hubs without group chats, and a 404
may be a mistyped project). Offering a control whose every use fails
tells the human nothing until they have typed a message or picked a
file.

**Rejected alternative:** hiding the controls when the machine form
cannot be read: a passing network failure would silently take working
features off the page for the rest of its life. Each view reading
`openapi.json` on its own, as the Ticker did: the same read and the same
two key forms in several places.

## Unread mentions are the bell's alone: no line under the project's tabs, no number on a pill or in the tab title

**Id:** 5e333da0-4b01-4900-a5a6-16235309135b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's statements of 2026-11-16 on card tsk-e78jc2jgqhcb (the line "1 unread mention" under the tabs of a project's Inbox, and the card note that a mention must not count as "(1)" either: "Mentions go to the bell only"); docs/api.md §18.2 (`counts`, `by_project`)
**Revisit when:** the maintainer wants mentions back beside the requests and chats, or the hub sends a count without mentions
**See:** shell.md#a-projects-unread-mentions-are-a-link-beside-its-tabs-to-notifications-filtered-to-the-project — 0906c3fe-ffe3-4baf-94c1-c093de6fee54 — as of 2026-11-16
**See:** inbox.md#the-inbox-is-the-requests-alone-activity-is-on-the-bell-the-chat-button-and-notifications — 2ff6afe9-ed47-4ffd-b12d-947cfb7774ca — as of 2026-11-16

An unread mention is announced by the bell (its count, its "Mentions" line and the item in its
list) and by nothing else in the header. There is no line under a project's tabs on any tab, and
the numbers on the project pills, on All projects and in the browser tab's title ("(6) …") are the
open requests plus the unread chats: the dashboard adds `inbox` and `chat` of `counts` and of each
`by_project` entry itself instead of showing the hub's `total`, which adds `mention` (§18.2). The
hub's answer is unchanged. `/notifications?kind=mention&project=<owner>/<slug>` still reads and
marks one project's mentions when opened by its address.

**Reason:** the maintainer wants mentions in one place, the bell; a line and a number elsewhere
announced the same mention twice or three times, and a "(1)" on a project read as a waiting
message that the project's tabs did not show.

**Rejected alternatives:**
- Keeping the line and only dropping it from the Inbox tab: the maintainer asked for it gone
  above the tabs, and the Chat tab already went without it.
- A hub `total` without mentions: a contract change for what the dashboard can add up from the
  counts it already reads.

## A project's unread mentions are a link beside its tabs, to /notifications filtered to the project

**Id:** 0906c3fe-ffe3-4baf-94c1-c093de6fee54
**Type:** decision
**Status:** superseded
**Superseded by:** 5e333da0-4b01-4900-a5a6-16235309135b
**Evidence:** inferred
**Source:** card tsk-xb7bf1x0h3cy (the owner's report: the Maity pill showed 2, the Inbox and Chat tabs nothing), the plan agreed with the lead on the card, 2026-11-03; docs/api.md §18.2 (`kind`, `project`), §18.3 (`up_to` with `kind` and `project`), §18.8 "Per-project badges"; the maintainer's decision to drop the line on the Chat tab, card tsk-sesdq48m9ewk, 2026-11-10 (chats 102080 and 103539)
**See:** inbox.md#the-inbox-is-the-requests-alone-activity-is-on-the-bell-the-chat-button-and-notifications — 2ff6afe9-ed47-4ffd-b12d-947cfb7774ca — as of 2026-11-03

A project's pill counts its open requests, unread chats and unread mentions (§18.2 `by_project`),
but only Inbox and Chat have a tab count. While the project has unread mentions, a line beside its
tabs ("1 unread mention") links to `/notifications?kind=mention&project=<owner>/<slug>`. That page
reads both filters from its address and asks the hub with them (§18.2). Its heading names them
("Mentions in Maity"), a link leads back to all notifications, and Mark all read sends the same
`kind` and `project` with `up_to` (§18.3), so it marks nothing outside the filter. The line is
filled again with every count read, so it follows the pill.

The line is left out on the Chat tab, on its list and in an open chat: the maintainer asked for it
gone there, since the chat list shows a chat with an unread mention as an @, visible at once
(tsk-sesdq48m9ewk, 2026-11-10, chat 102080). The @ covers chat mentions only: the line also counts
mentions in project messages and on cards (§18.1), which the Chat tab does not show. Asked about
those, the maintainer kept the removal because they stay in the bell and on the line of every other
tab, as on the pill and /notifications (chat 103539).

**Reason:** a count on a project should lead to what it counts in one step, and mentions have no
place in the project: the inbox is the requests alone (see 2ff6afe9). The hub already filters
by kind and project for reading and for marking, so the dashboard needs no new call.

**Rejected alternatives:**
- Leaving mentions out of the pill: §18.8 builds the per-project badge from `by_project`, whose
  total counts them, and the all-projects pill would no longer add up.
- A Mentions tab: the tabs are the project's own views; this one would only lead out to
  `/notifications`.
- The pill leading to the mentions when they are all it counts: the pill always opens the
  project, and a target that changes with the count is surprising.
- The line in the inbox only: it would show on one tab, and the inbox does not redraw when only
  the counts change.

## A route the hub does not serve is said quietly, and the page does not ask it again

**Id:** aa3669b7-71e6-4e87-9376-5759824653d3
**Type:** decision
**Status:** superseded
**Superseded by:** e1699490-402f-45ac-9461-d85189411559
**Evidence:** confirmed
**Source:** the coordinator's card from H's audit of every route the web calls against the hub on main (tsk-yht5tzadgv83, tsk-056gjh5jpfq7), 2026-10-23: 19 of 83 not served, some red, the notifications read every 15 s regardless; the dashboard's implementation, 2026-10-23
**Revisit when:** the hub answers a capability list, or every route the web calls is served on every supported hub

A 404 or 405 means "not on this hub" only when the hub's machine form
does not list that method for that path (`M.api.missingRoute`); a 404 on
a listed route is the resource's (a project left, a card gone) and stays
an error, as does one while the machine form cannot be read. A view that
needs a missing route shows a muted line in its place (`M.dom.notOnHub`)
and notes the route (`M.api.absent`, method and path without the query,
until the next navigation, so a deploy meanwhile is found): the notifications' count read on the `/me` round, the browser
notifications' long-poll, the overview's re-reads and the sessions list
ask no more. A 5xx, a network failure, 401 or 403 is still shown as an
error.

**Reason:** an older hub without a feature is the normal case while the
hub grows, not a failure of the reader's; a red line for it reads as
something broken, and a timer that keeps asking costs a request every
15 seconds for nothing.

**Rejected alternative:** a check of the machine form before every call,
as for the controls (shell.md: controls only for routes the hub lists):
the answer of the call itself already says it, and these reads happen
whether or not a control is drawn. Caching every 404 by its full path: a
card or a request that is gone answers 404 too, and must not be taken for
a missing feature.

## At phone width the header's text beside the logo is hidden from sight, not from screen readers

**Id:** d88c7687-5b55-45c7-92e8-6689e2181e06
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's instruction of 2026-10-25, from a phone screenshot of the cross-project inbox; the dashboard's implementation, 2026-10-25; the project's mark added after his phone screenshots of 2026-10-28 (inside a project the buttons wrapped to a second row)
**Revisit when:** the switcher stops naming the current scope, or the header gets a second line on phones

Below 600 px the span beside the logo (the project's name, "Everything
waiting for you", "Your account", …) is clipped to one pixel by CSS,
the usual visually hidden pattern; on wider screens it stays as it was.
The project's mark beside it is not shown there either (`display:
none`): it is decoration, already hidden from screen readers. The
buttons beside the logo are spaced tighter there (gaps, inner padding,
the counts' padding; the same height), so that with their counts they
stay in the logo's row at 360 px. Only two counts of three characters
("99+") at 360 px still wrap, into the two rows it had before.

**Reason:** on a phone the text crowded the menus, and the switcher's
current tab already names the scope. Inside a project the mark and the
buttons' spacing pushed the buttons into a second row, which moved the
whole page down; the tab shows the same mark. Clipped rather than removed, a
screen reader still reads where the page is.

**Rejected alternative:** `display: none`: it takes the name from
screen readers too, and the page title alone is read only on load.
Shortening the text: the project names are the operators', of any
length.

## The header gets a "+" menu to bring someone in; invitations get their own page; Runners lose their tab

**Id:** 3f6eadd3-d1d5-4389-bb65-626e9cdbc1dc
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's card tsk-05meme59sq1x, 2026-10-31 (bell between the gear and the profile, a bold "+" right of the Lead button with Agent and User, `/invite` for invitations, Invite user and Join agent on Members, the old invitation form on Members gone) and his word the same day to take the Runners tab out of the project tabs, linked from Project settings instead; docs/api.md §16.11 (`/invite`, contract #919); the dashboard's implementation, 2026-10-31
**Revisit when:** the agents page gets its join at the top (the same card's next part), a project gets more ways to bring someone in, or an endpoint gives the invitations of all one's projects at once (then `/invite` no longer reads them one project at a time)
**See:** shell.md#the-row-of-tabs-has-no-new-project-tab-the-tabs-menu-follows-the-tabs-a-dragged-tabs-place-is-a-line — 4ff40142-df78-4c11-8f0c-c0024adecd79 — as of 2026-11-09

The signed-in header reads Lead, Chat (the maintainer's order, tsk-td5c6z21xg5s, 2026-11-01), "+", the gear, the bell, the
profile. "+" is a menu like the gear's with Agent (the agents page) and
User (`/invite`), for humans only; Runner and Project were added later
(4ff40142). `/invite` lists the projects where the
human adds members. The one chosen (`?project=`, as Members' Invite user
links it) shows the invitation form and its list. The other projects
show their lists without a form. Members has two blue buttons at the top,
Invite user and Join agent; its own invitation form is gone (since 2026-11-12 in the Team page's
shared head, Join as the Join an agent button: 79438329, 6a3baa58). The project's
runners have no project tab: since 2026-11-20 they are a tab of Settings and the old
`runners` route is gone (1245c407). `/invite` reads the projects one after
the other and draws again when another project is chosen. A counter
drops an older pass still reading, as `renderSeq` does in the router;
without it, two passes append their lists twice.

**Reason:** the layout is the maintainer's (confirmed); why is read
from the card, not stated by him: bringing someone in is one act whether
it is an agent or a person, so it gets one place in the header, and an
owner of several projects finds all their invitations on one page. Why
the Runners tab goes was not given (unknown).

**Rejected alternative:** the header first and `/invite` in a later
pull request, which would have shipped a User item leading to no page.
Reading all projects at once with `Promise.all` and no counter: a choice
made mid-read would still append twice.

## The header with the lockup is in the page itself; loading and failure stand centred under it

**Id:** d48f94c1-fbdf-4f81-b16d-896fe74535ce
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's feedback relayed by the coordinator (tsk-vb0dgwhrkvsn), 2026-10-27: on a phone, while the app loads or cannot load, the page was a blank strip with "Loading…" top-left; wanted the header with the logo at once and kept on failure, the loader centred, the same for the failure, static so it shows before JavaScript runs; the designer's pass on #433, 2026-10-27 (no red alarm box: a calm block, plain words, the reason folded, Try again primary at the edge; the loader after 300 ms); the dashboard's implementation, 2026-10-27
**Revisit when:** the header's first row changes, or the page gets a shell that renders on the server

`web/index.html` holds the header's first row as `brandTitle()` draws
it (the lockup, one file per theme), so it is on screen before any
script or hub call; every view redraws the header as before. The loader
(`p.page-loading`, 48 px with "Loading Maity…" under it, shown after
300 ms so a fast load never flashes it) and a page that could not load
(`div.page-failed`: the mark at 50 %, a title in plain words, what to
do, the reason under Details, a primary **Try again** that shows the
loader and loads again, and **Sign in again** on a 401) are centred in
what the header leaves of the screen: `body:has(> main >
…)` becomes a column of the screen's height and `main` takes the rest.
A browser without `:has` shows them at the top, as before.

Since 2026-10-30 the lockup is a link home (the maintainer's wish, the
card tsk-vqn9m1qt4rtt): signed in to everything waiting (`/all`),
without a session to the instance's start page (`/`), the static
header's link `/` as no session is known yet. The link carries the
accessible name ("Maity: everything waiting for you", "Maity: home");
the two pictures have empty `alt`, since only one of them shows and the
name would otherwise be read twice or be the bare word.

**Reason:** the first thing a person sees should say where they are, and
a failure should not look like a broken page; plain HTML and CSS show
before the scripts load, which on a slow phone is the longest wait. A
selector on what `main` holds needs no class to set and none to forget
to remove when the first view arrives.

**Rejected alternative:** drawing the header from JavaScript first: it
waits for every deferred script. A class on `main` that the router
removes: one more step every path to a view must remember. The error box
as the failure: red in an empty screen reads as a crash, and a file path
as its title is the system talking to itself.

## On a phone the project's links are one row that scrolls; the state stands beside it

**Id:** df210b31-e55a-47c9-93da-2d139e9ded89
**Type:** decision
**Status:** superseded
**Superseded by:** 6db07445-b0db-4473-8e24-fc6bb3506ee6
**Evidence:** inferred
**Source:** the maintainer's card tsk-m9ew7v609fq0, 2026-11-03 (on a phone the project's links wrapped into two rows; one row that scrolls sideways, the state always in sight); review on #1271 (with Review, Released and an absence the first version squeezed the row to 0 px and scrolled the page sideways)
**Revisit when:** a project gets so many state parts that they leave no usable row beside them on a phone, or the header gives the links a row of their own
**See:** settings.md#a-projects-own-links-stand-beside-the-repository-which-reads-repository-whatever-the-forge-the-form-sends-only-what-changed — 10a77061-c980-4990-b44b-cb7f518cd4eb — as of 2026-11-03

At phone width (≤ 600 px) the repository, Pull Requests, the project's own links and Why are one
row of their own (`.project-links`) that scrolls sideways, with the fade cue of the tab rows.
The state, the released mark and the absence stand beside it, outside the row, so a scroll
never moves them away. The row keeps about one link's width (9rem); the state parts that do not
fit beside it wrap under it.

**Reason:** two rows of links took the room above the tabs, and the state is the part the
maintainer asked to keep in sight. A row allowed to shrink to nothing hid the links and pushed
the page sideways once an absence stood beside the state.

**Rejected alternative:** the links wrapping as before (two rows or more on a phone), which the
card asked to end. The state parts never wrapping: with an absence they need more than a phone's
width.

## On a phone, upright or on its side, the tabs keep their line and the links wrap whole under them

**Id:** 6db07445-b0db-4473-8e24-fc6bb3506ee6
**Type:** decision
**Status:** superseded
**Superseded by:** 7e0f50aa-0656-4079-b77c-8b0de04b72b4
**Evidence:** inferred
**Source:** the owner's card tsk-v1hb8543hxa1, 2026-11-29, with his rulings relayed by the lead the same day: two phone screenshots of release a12 (upright at 1080 device px, Pull Requests cut off in the scrolling row; on its side at 2340 device px, the block squeezing the tabs to two and its own Build onto a second line); the tabs come first and have priority on width, the links go to a row of their own under them and wrap there, nothing cut off; the desktop layout stays as it is
**Revisit when:** a phone wider than 960 CSS px on its side becomes common, or the header gives the links another place on a phone
**See:** shell.md#a-projects-tabs-share-one-line-with-its-links-and-state-and-scroll-there-with-a-fade-no-arrow-buttons — 7c3e9a41-2b6d-4f08-9e5a-d1f4b2c87a30 — as of 2026-11-29

Up to 960 CSS px wide (a phone upright, or on its side: the widest common one is 932 px) the
project's tabs are a line of their own, first, and scroll there; the block of links, state,
released mark and absence is the line under them. In it the links' row draws no box of its own
(`display: contents`), so the links and the state parts wrap as one list, each whole; nothing
scrolls sideways in it and nothing is cut off. The pills are smaller there (24 px high, 0.8rem,
4 px apart), so a project with a GitHub repository and its own links takes two rows at 360 px
rather than three. Wider, the one-line layout of 7c3e9a41 stands unchanged.

**Reason:** the owner read both a12 phone layouts as wrong: upright, the scrolling row cut a link
in half where it ended; on its side (about 890 CSS px, above the old 600 px phone width), the
desktop rule let the block take the row and leave the tabs about two tabs' width. The tabs are
what a reader moves between, so they keep a full line; the links are many and short, so wrapping
them costs a line and hides nothing. The header is sticky, so every row it grows is taken from the
page below it: at full size the links took three rows on a 375 × 667 phone, and a group chat's
composer ended 45 px below the window (web-e2e `chat_height_views`, first run of PR #2271). The
compact pills keep that to two rows.

**Rejected alternatives:** the links as one row that scrolls (df210b31): it hid links behind the
fade and cut one in half. Sharing the line on a phone's side when the block fits and moving it
whole to the next line only when it does not: CSS cannot tell a wrapped block from one beside the
tabs, so its separator would stand beside nothing, and the owner asked for the tabs' own row.
Scoping by a landscape or coarse-pointer media query instead of a width: a desktop window of that
width has the same lack of room. A breakpoint over 960 px: the owner wants the desktop untouched. Links as marks alone on a phone
(one row, the name only for a screen reader and on hover): it would keep the header's old height,
but the owner asked for the links to wrap, which reads as their names shown. The tabs first, their own line,
the links wrapping and the desktop unchanged are the owner's; the 960 px width (confirmed by the lead), `display: contents`, the compact pills and
the width query over a landscape one are the author's.

## A project's tabs share one line with its links and state, and scroll there with a fade, no arrow buttons

**Id:** 7c3e9a41-2b6d-4f08-9e5a-d1f4b2c87a30
**Type:** decision
**Status:** superseded
**Superseded by:** 7e0f50aa-0656-4079-b77c-8b0de04b72b4
**Evidence:** inferred
**Source:** the maintainer's request in a direct chat, 2026-11-22 (screenshot at about 1590 px: the tabs and the links on two lines), the proposal agreed the same day; card tsk-dradpje67ak1; the phone width raised to 960 px by the owner's card tsk-v1hb8543hxa1, 2026-11-29
**Revisit when:** the header gets another part in the tabs' line, a project gets so many links that they leave no room for the tabs on a desktop, the tab rows get arrow buttons after all, or the maintainer wants the block above the tabs on a phone
**See:** shell.md#on-a-phone-upright-or-on-its-side-the-tabs-keep-their-line-and-the-links-wrap-whole-under-them — 6db07445-b0db-4473-8e24-fc6bb3506ee6 — as of 2026-11-29

The project's block of links, state, released mark and absence (`.project-state`) no longer stands
at the right of the project switcher; it stands at the right of the project's tabs, behind its
separator, in one row (`.views-row`). Where there is room the block keeps its full width;
`nav.views` takes what is left and scrolls sideways in it, with the fade on the side that is cut
off (the tab rows' existing cue) and no scrollbar. The fade also follows a change of the row's own
size (a ResizeObserver on every row with the cue, the window's resize as the fallback), since the
block or a count beside the tabs can narrow the row with no scroll and no window resize. A mouse
wheel's up and down turn this row only (the `nav.views` inside `.views-row`) while it has more
that way, and scroll the page as before once it is at its end or fits; All projects' page tabs,
though also a `nav.views`, the switcher and the other rows that scroll keep the wheel for the page.
A trackpad's and
a touch's sideways move are the browser's own. The current tab, and a tab reached with the keyboard
(a focus the browser rings, `:focus-visible`), are scrolled into the row clear of the 32 px fade; a
tab focused by a mouse press is not moved, since a row moved between the press and the release
put the click on another tab or none. The scroll, the fade and the wheel are measured from the
row's start, so a right-to-left row is served too. On a desktop the row does not wrap: the tabs
keep about two tabs' width (12rem), and where the block's full width would leave less, the block
gives way, its links scrolling in their own row and the state going under them, still beside the
tabs; the tabs stay at the header's bottom edge. On a phone, upright or on its side (≤ 960 px,
600 px until tsk-v1hb8543hxa1), the row has two lines: the tabs scrolling in theirs, and the block
a line of its own under them, its links wrapping (6db07445).

**Reason:** the tabs and the links took two lines of the header on a desktop where one is enough
once the tabs may scroll. The block moves whole, so the state stays beside the links and the
phone keeps its two lines. On a phone the block stands under the tabs, not
above them where the links and the state stood before, because that is their order in the page and
so the order Tab reaches them: a flex `order` put the block above while the keyboard went to the
tabs first (WCAG 2.4.3, review of PR #2115). One line, the scroll, the fade without arrows and the
phone's two lines are the maintainer's; moving the block whole, the wheel, the 12rem limit, the
block giving way rather than wrapping on a desktop and the block under the tabs on a phone are the
author's.

**Rejected alternatives:** arrow buttons at the cut-off edges, which the agreed proposal ruled
out in favour of the fade. Moving only the links beside the tabs: the state would stay in the switcher's
row, apart from the links it was placed beside, and on a phone it would need a line of its own.
The tabs wrapping instead of scrolling: what the request asked to end. On a desktop, the block
wrapping under the tabs where too little room was left: it stood against the header's bottom edge
with its separator beside nothing (review of PR #2115). On a phone, the block above the tabs by flex
`order`: what is seen and the Tab order disagreed; putting the block first in the page instead would
make the keyboard reach it before the tabs on a desktop too, where it stands at their right. The
wheel on every header row, or on every `nav.views` (All projects' page tabs too): on the switcher,
the account's rows and All projects' tabs it took the page's scroll from a reader who only meant
to scroll the page, and the request was about the project's tabs (review of PR #2115). The fade
recomputed only on scroll and window resize: a row narrowed by itself kept a stale fade, or none
(review of PR #2115, seen in the e2e run).

## The project's views are always the head's bottom line; its links share it while the views fit whole, else take a line of their own above; no row wraps

**Id:** 7e0f50aa-0656-4079-b77c-8b0de04b72b4
**Type:** decision
**Status:** superseded
**Superseded by:** 2be18595-81d2-42a8-a199-3549f02c30a5
**Evidence:** inferred
**Source:** the maintainer's card tsk-vasrspg5j681, 2026-12-02 (screenshots of prod 0.1.0 on a desktop, a narrow desktop and a phone: at a narrow desktop width the links squeezed the views to Inbox, Overview and Board and cut the rest off; on a phone the links wrapped onto two lines and the views' row was cut); the order of the three lines when stacked (the switcher's tabs, the links, the views) confirmed by the maintainer through the lead the same day
**Revisit when:** the head gets a fourth kind of row, the views get a place other than the head's bottom line, or a reader cannot find a link that scrolled out of sight in its line
**See:** shell.md#a-projects-tabs-share-one-line-with-its-links-and-state-and-scroll-there-with-a-fade-no-arrow-buttons — 7c3e9a41-2b6d-4f08-9e5a-d1f4b2c87a30 — as of 2026-12-02

The head has three kinds of row: the switcher's tabs (All projects, the project tabs, the tabs
menu), the project's views (`nav.views`: Inbox to Settings) and the project's block of links,
state, released mark and absence (`.project-state`). The views are always the bottom line. While
the views fit whole beside it, the block stands at their right in one line, as before. Once they
would not, the block takes a line of its own above the views (`.views-row.stacked`). No row ever
takes more than one line: each scrolls sideways with the tab rows' fade, nothing wraps, at any
width. A phone keeps only the smaller pills.

`fitViews(row)` in `js/app.js` decides. It adds the views' and the block's natural widths (first
item's start to last item's end, plus the separator and gap) and compares the sum with the row's
own width. None of these change with the layout, the scroll or a squeezed part, so the decision
cannot flip back and forth. It runs once synchronously after the head is drawn, and at once on a
tab count change and the fonts' load. On each size change it runs through the row's existing
ResizeObserver in the next animation frame, not inside the observer's own round, so moving the
block cannot cause a ResizeObserver loop (the window's resize is the fallback; review A3134). When
stacked, only the block is moved in the page, in front of the views, so the order Tab reaches them
matches what is seen. The views never move, so a focused view keeps its focus, and a focused link
of the block gets its focus back (a real browser drops the focus of a node it moves). A
focused item and the current view are scrolled into their line. After each switch or size change, a
focused view or link is brought back into sight in its line. A switch brings the current view into
sight when the views hold no focus. So does any later pass in the same form, such as a tab count
drawn after the head or a narrower line, but only while the line is still where that reveal left it,
or where the browser pulled it back on its own when the line's scroll range shrank (counts cleared,
a wider line; review A3152) (`keepCurrent`; tsk-v3rn9ekkn1jm, where counts arriving after the head pushed Settings 29 px out of
a phone's line). A line the reader scrolled by hand stays where they left it (reviews A3133, 258641).

**Reason:** the views are what a reader moves between inside a project, and on 0.1.0 the block
took their room: at a narrow desktop width only three views were left, on a phone they were cut.
A line that scrolls hides nothing a reader cannot reach, where a wrapping one grows the sticky
header and takes the page's room (6db07445's own measure: a group chat's composer pushed out of the
window). The views at the bottom, the block beside them while they fit and above them otherwise,
one line per row and the horizontal scroll are the maintainer's; measuring the natural widths
rather than the overflow, moving the block in the page rather than by `order`, and reusing the
row's ResizeObserver are the author's.

**Rejected alternatives:** CSS alone: it cannot tell whether the views would fit whole beside the
block, and putting the block above the views by flex `order` makes the Tab order and what is seen
disagree (WCAG 2.4.3, review of PR #2115). Deciding by the views' overflow (`scrollWidth >
clientWidth`): the block's move changes the views' room, so the decision would flip with its own
result. A fixed width breakpoint: how much room the views need depends on the project's links and
the language, so any one width is wrong for some project. The block wrapping under the tabs on a
phone (6db07445) and giving way beside the views on a desktop (7c3e9a41): what the card asked to end.

## A project's links share the line of the project tabs, whole, and the tabs scroll; where they leave no room for the current tab, they take their own line above the views; a closable tab's × sits inside its pill

**Id:** 2be18595-81d2-42a8-a199-3549f02c30a5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's direction of 2026-12-03 relayed by the lead on card tsk-epkwyqrryhx7 (the head wastes a line on laptop and desktop screens; the links move into the project tab row, tabs on the left, links on the right; the links always fully visible, the tabs scrolling; the current tab kept in sight by the views' rules of #2371 and #2378; on a phone the head as before; the breakpoint where the links no longer fit next to at least the current project tab), and the maintainer's addition the same day on that card (the × of a closable tab such as Explore inside the pill, at its right edge, same hit area and keyboard)
**Supersedes:** 7e0f50aa-0656-4079-b77c-8b0de04b72b4
**Revisit when:** the tabs' row gets another part beside the tabs menu and the links, a project gets so many links that they leave no room for the current tab on a desktop, the views get a place other than the head's bottom line, or another tab gets a control of its own
**See:** shell.md#the-projects-views-are-always-the-heads-bottom-line-its-links-share-it-while-the-views-fit-whole-else-take-a-line-of-their-own-above-no-row-wraps — 7e0f50aa-0656-4079-b77c-8b0de04b72b4 — as of 2026-12-03
**See:** shell.md#the-tabs-menu-is-drawn-as-the-rows-last-tab-fixed-after-the-tabs-and-stays-a-menu-button-the-row-has-no-explore-link-the-tabs-menu-leads-to-explore — 73171920-4add-4b27-81ef-543d8f4d6f3b — as of 2026-12-03

The head has the same three kinds of row as before (7e0f50aa): the switcher's tabs (All projects,
the project tabs, the tabs menu), the project's block of links, state, released mark and absence
(`.project-state`), and the project's views (`nav.views`), which are always the bottom line and
alone in it (`.views-row`). In a project the block stands in the tabs' row (`.switcher-row`), at
its right end, after the tabs menu, at its full width: every link shows whole, and
`nav.switcher` scrolls in what the menu and the block leave it, with the tab rows' fade. The block
gives way last, not never: the tabs shrink first (`flex: 0 100000 auto` against the block's
`flex: 0 1 auto`, so the block's share stays far under a pixel while the tabs have any width), and
only once they have none does the block shrink and scroll in the row (`min-width: 0`,
`overflow-x: auto`). That is the moment between a narrowing and `fitViews` stacking the row a frame
later; a `flex: none` block widened a phone's page to 428 px at 390 there (web-e2e on #2387). Outside a
project the row has no block. Once the block would leave no room for the current tab, the row gets
`stacked` and the block a line of its own right above the views (in the page right before
`.views-row`, after the state note and the absence line, where it stood on a phone before), the
line scrolling as before. No row ever wraps.

`fitViews(row)` in `js/app.js` decides, as it did for the views: the current tab's box (a dashed
tab's or Explore's pill with its star or ×), 32 px of fade on either side of it, the tabs menu,
the gaps and the separator (31 px), and the block's natural span, against the row's width. None of
these changes with the form or the scroll, so the decision cannot flip. The same ResizeObserver
fits the tabs' row in the next frame (A3134), the fonts' load and the window's resize as before,
and only the block moves in the page, so a focused tab or view keeps its focus and a focused link
gets it back. The keep-current rules of the views (`keepCurrent`, #2371, #2378) now hold for the
tabs' line too: a line nobody moved shows its current tab again when a counts round draws the
tabs anew wider (`renderSwitcher` hands the old row's record to the new one) or the line narrows in
the same form; one the reader scrolled stays where they left it; a focused tab is brought back
instead. `renderSwitcher` sets the new line's fade after that fit, as `renderTabCounts` does: a fit in
the same form scrolls the line, and the scroll event that would set the fade comes a turn later (A3167).

The Explore tab's × stands inside the tab's pill, at its right edge: `.explore-tab-box` draws the
pill around the link and the ×, as `.outsider-tab` does around a star, and the link inside draws
none. The × is still a button beside the link (a link holds no other control), with its 24 px
target, its name and its place in the Tab order after the link.

**Reason:** on a laptop or desktop the links took a line of their own whenever the views did not
fit beside them (7e0f50aa), which the maintainer read as a wasted line; the tab row has room to
spare once its tabs may scroll, and the links are the part a reader cannot get back by scrolling
without losing track of them. On a phone the links alone are wider than the screen, so they keep
the scrolling line they had. The × outside the pill read as a separate control beside the tab.
The links in the tab row, whole, the tabs scrolling, the current tab in sight, the phone as
before, the breakpoint at "at least the current project tab" and the × inside the pill are the
maintainer's; the fade's 32 px on either side counted into that breakpoint (so the current tab can
stand clear of the fade, as `intoRow` puts it), the block's place right before the views when
stacked, keeping `fitViews` and its natural widths, and handing the record on in `renderSwitcher`
are the author's.

**Rejected alternatives:** the block wrapping onto a second line inside the tabs' row
(`flex-wrap`): the tabs' row would wrap by the tabs' full width and put the tabs menu on a line of
its own (4ff40142's old problem). A new wrapper around the tabs and the block: the card asked for
none, and the row already holds both. The breakpoint at the current tab's width alone: at that
width the tab stood under the fade on one side. A fixed width breakpoint: how wide the links are
depends on the project and the language (7e0f50aa's own reason). The block at `flex: none` with
the fit as the only guard: the fit comes a frame after the resize, and a page measured in between
(web-e2e sets a phone's width and reads the page's width at once) was wider than the screen. A
`max-width` on the block of the row less the tabs menu: the menu's width varies (the outsider mark),
so the cap would hold only for its usual width. The block after the tabs' row
but before the state note when stacked: the phone's order before was the note first, and the card
asked for the phone's head as it was.

## The dashboard keys a project by its full name, everywhere

**Id:** 242091d4-23c3-446e-ae63-6bb67057640e
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** docs/api.md §6.25 (projects in their owner's namespace; a client keeps `full_name` or the pair, never the slug alone), the card tsk-dbbcw9ccabfk and the hub's PR #483, 2026-10-27
**Revisit when:** organisations become namespace owners, or the hub serves the one-segment routes again

A project's address in the dashboard is `/<owner>/<slug>/…` (§16.11), and every
key the dashboard keeps for a project is its `full_name`: the API base,
the switcher, the inbox's grouping and filter, the counts, the global
chat, the read-along page, the lead button, the runners' configuration.
A full name that is no project of one's own is asked of the hub once,
which answers an alias with the current name. The address before
namespaces (`/p/<slug>`, rewritten through `legacy_slug`) is gone since
2026-10-29 with the other old addresses (§16.11): no redirect. The fixture
hub maps a full name to its fixture directory and refuses an old path
with 410, as the hub does.

**Reason:** a slug is unique only within its owner's namespace; a key or
a link built from the slug alone could reach another owner's project of
the same slug, and an old link could lead somewhere new.

**Rejected alternative:** changing only the API paths and keeping the
slug as the dashboard's key: two projects named `shop` would share
counts, drafts and links. Rewriting the old `/p/<slug>` by the current
slug: §6.25 forbade it, since another project may carry that slug by now.

## The project banner is shown at 2:1, the shape of a forge's social preview

**Id:** c2e9d1e8-f7b5-46fd-8c93-9ea04ff52042
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish on the card tsk-4jhn5xeypjjb (the banner had the wrong height; GitHub asks for at least 640×320, ideally 1280×640) and his follow-up (never crop: the Keep the Why banner's text was cut); the coordinator's cap at 960 pixels, 2026-10-28
**Revisit when:** the 960-pixel cap is too small or too large for the inbox below, or a forge's preview has another shape

The banner on the project's inbox, and its preview in Project settings,
are as wide as their column, at most 960 pixels (the banner centred),
and half as high (`aspect-ratio: 2 / 1`).
The image is never cropped (`object-fit: contain`): one of another shape
is shown whole, with margins in the surface colour. There is no fixed
height; the cap keeps the inbox below in sight on a wide screen, where
the full width made the banner the whole first screenful.

**Reason:** a project's banner is mostly the repository's social preview,
which GitHub defines at 2:1. The same shape shows it whole at every
width. A preview often carries text, such as the Keep the Why banner, and
cropping makes that unreadable, so margins are preferred.

**Rejected alternative:** the fixed 180-pixel strip it had: at desktop
width it cut a 2:1 preview to about 6.5:1, showing only a stripe of it.
Filling the 2:1 box by cropping (`object-fit: cover`): a banner of
another shape lost the text at its edges.

## The view being left is inert until the next one is drawn

**Id:** 1d888f69-9233-40b4-b9f3-cd679825ef82
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the runner flake of web-e2e (tsk-q1xrpaahtah0, runs 40718638353 and 40721945466) and the reviewer's reproduction with ordinary clicks and Back on PR #551, 2026-10-28
**Revisit when:** views are mounted before their data is read, or a view is kept across navigations

A navigation renders the next view off screen and mounts it when its
data is read; until then the view being left stays shown. From the start
of the render it is `inert`: no click, key or focus reaches it.

**Reason:** an action in the old view (a Revoke) was answered into that
view, which then disappeared, while the new view showed what it had read
before the action, as if nothing had happened. The page alone was wrong,
the hub had revoked. Inert keeps the old view as a visual placeholder
without letting it start anything.

**Rejected alternative:** waiting in the end-to-end test only: it hid a
real case (a click during a slow navigation). Clearing the old view at
once: a blank page on every navigation, and a jump. Making every view's
initial read consistent with actions in other instances: one rule per
view, for a race the inert placeholder removes for all of them.

## The project's repository and Keep the Why dashboard are links beside its state, from what the project view already holds

**Id:** bdb4632c-1047-4a88-9249-f09f8c50d1e8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request on the card tsk-n161gf6h8feb (two buttons top right beside the state, the repository with its forge's icon, the Keep the Why dashboard, both in a new tab), 2026-10-29; the coordinator's note that the project view already carries `repository` and `keep_the_why_export.members[]` with the root at `path: ""` and its `dashboard_url`, so no contract change, 2026-10-30
**Revisit when:** a project needs a dashboard address other than its export's, or the hub derives more forges

In a project the header shows, after the state, the absence and the
released mark, a link to the repository (`repository.url`, labelled by
`repository.forge`: GitHub and GitLab with their marks, Gitea by its
name with a branch mark, any other as "Repository" with a branch mark) and **Why**, the dashboard of the Keep
the Why family's root member. Either is left out where the project has
none or its address is not plain `https`; both open in a tab of their
own and are named for a screen reader with where they go.

**Reason:** these are the two places one leaves the dashboard for most
often; the data is in the project view already, so the links cost no
request and no new setting.

**Rejected alternative:** a new project field for the dashboard's
address, as the card first proposed: the export already names it, and a
second address could drift from the one the family publishes. Only the
Overview's Project panel, where both links already are: one click
further, on one view only.

## The row of tabs has no New project tab; the tabs menu follows the tabs, a dragged tab's place is a line

**Id:** 4ff40142-df78-4c11-8f0c-c0024adecd79
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-hp9gq9rmrdq2 (the owner, 2026-11-08: no "+ New project" tab, the "…" menu right at the end of the tabs); his word the same day, relayed by the lead (seq 94519), that dragging works and he wants to see where a dragged tab lands, a line before or after the tab under it, by the drop's own half, the keyboard move unchanged; card tsk-45fhe2yrwzb7 (the owner, 2026-11-09: the "+" menu gets Runner, in the order Agents, People, Runner, Projects); card tsk-2a56j80p3p9h (the owner, 2026-11-09: on a phone the "…" stays at the right end of the tabs' row, never on a line of its own)
**Revisit when:** the row of tabs gets groups or pinned tabs, the "+" menu gets more than four items, or a drop learns a right-to-left order
**See:** shell.md#the-project-tabs-are-the-browsers-own-moved-by-dragging-by-altshiftarrow-or-from-the-tabs-menu — cd4fe2ba-aaa7-47fd-aa04-43e97207d5d6 — as of 2026-11-08

The row of project tabs ends with the last tab; the tabs menu ("…") stands right after it. The tabs take their own width (`flex: 0 1 auto`), and a project's state keeps the far end of the row (`margin-inline-start: auto`). On a phone (600 px) the row wraps by the tabs' full width, which put the menu on a line of its own; there the tabs fill the room the menu leaves (`flex: 1 1 0`) and scroll, the menu follows the scrolling tabs, and the project's state takes the next row. Nothing follows the menu: the Explore link that stood after it from 2026-11-25 went on 2026-11-29 (73171920-4add-4b27-81ef-543d8f4d6f3b). New project is in the header's "+" menu, its last item since 2026-11-09 (Agent, User, Runner, then Project; Runner leads to `/runners` and its pairing form, tsk-45fhe2yrwzb7), which is named "Add an agent, a person, a runner or a project". The empty state's Create a project stays.

While a tab is dragged, a 3 px upright line in the accent colour stands in the gap beside the tab under the pointer: before it when the pointer is on its first half, after it on its second. The drop puts the tab exactly there; both read the same half (`dragTab.pastMiddle`). Only one tab carries the line at a time, never the dragged tab itself. The line goes on `dragleave`, on the drop and on `dragend`, wherever the drag ends. It is a `::before` or `::after` of the tab, placed absolutely 5 px outside it, so nothing in the row moves; the row keeps 6 px after its last tab, so the line after that tab is not cut off.

**Reason:** the owner's layout. A tab for one action among the projects read as one more project and kept the menu far from the tabs it manages. A line drawn by the drop's own rule is the place the drop takes, so what the eye sees is what happens. A border or a margin would shift the tabs under the pointer and so change the half it is on.

**Rejected alternatives:**
- New project as an item of the tabs menu: that menu is about the tabs, not about creating. Reversed by the owner on 2026-11-10: the item is there now, see 6fd6bc4c-d67a-41bc-93fd-a37f3f4082ef.
- The line as an element between two tabs: it would widen the row while dragging and move the tab under the pointer.
- An inset `box-shadow` on the tab: on the round tab it follows the curve and reads as a second border, not as a place between two tabs.

## The tabs menu offers New project and Explore too, first, then the projects; it shows for every signed-in human; the "+" menu keeps its entry

**Id:** 6fd6bc4c-d67a-41bc-93fd-a37f3f4082ef
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-c4dz5x6rb2h8 (the owner's report in the project chat, 2026-11-10: the "…" menu right of the project tabs lacks the option to create a project); card tsk-r6bk2py3ezwg and the lead's decision of 2026-11-25 on the maintainer's design (the menu's order, Explore as a plain action, the menu for every signed-in human)
**Revisit when:** the tabs menu gets items that are neither about the tabs, the projects in them nor finding a project, or the "+" menu loses its New project entry
**See:** shell.md#the-row-of-tabs-has-no-new-project-tab-the-tabs-menu-follows-the-tabs-a-dragged-tabs-place-is-a-line — 4ff40142-df78-4c11-8f0c-c0024adecd79 — as of 2026-11-10

The tabs menu ("…", `tabsMenu` in `js/app.js`) starts with its actions: **New project** (`view.new_project`), a link to `/new`, the same create form the header's "+" menu opens; **Explore**, a link to `/explore` that opens the Explore tab or goes to it, an action and no switch (the Explore tab: 621d3034-0e4a-4a59-9b84-fd9c62dea509); and **Keep these tabs at start**, which is left out while the human has no project. A separator follows, then each project as a switch, then Move this tab left or right where the current tab can go. Since 2026-11-25 the menu is there for every signed-in human, one without projects too, as both actions are; an agent gets none, as before. The "+" entry stays; the row of tabs still has no New project tab of its own.

**Reason:** a person looks for a new project next to the projects. After the tab went (4ff40142), the action lived only in the header's "+" menu, and the owner did not find it where he looked, in the menu beside the tabs. That outweighs keeping the menu strictly about the tabs. The actions first, and the menu for a human without projects, are the lead's 2026-11-25 ruling: such a human has no tab to manage yet but still looks for a new project and for the public ones.

**Rejected alternatives:**
- Bringing back the "+ New project" tab: the owner's 2026-11-08 layout keeps the row for projects and the menu right after the last tab (4ff40142).
- Moving the entry out of the "+" menu: that menu is the header's one place to add something (an agent, a person, a runner, a project), and nothing asked to change it.
- Explore as a checkbox among the switches, like a project: it opens or goes to a tab, which is an action, not a state to toggle (the lead, 2026-11-25).

## The tabs menu is drawn as the row's last tab, fixed after the tabs, and stays a menu button; the Explore link stands apart at the row's end

**Id:** dd8eaa01-7117-4ed2-94de-8eee9ee82e57
**Type:** decision
**Status:** superseded
**Superseded by:** 73171920-4add-4b27-81ef-543d8f4d6f3b
**Evidence:** inferred
**Source:** card tsk-qa2r972wjsws (the owner in the project chat, 2026-11-10: the "⋯" beside the project tabs should look like a tab; the proposal approved the same day; it cannot be moved, it stays the last tab); card tsk-r6bk2py3ezwg and the lead's decision of 2026-11-25 on the maintainer's design (a link to Explore at the right end of the project tab row)
**Revisit when:** the tabs menu gets a view of its own, the row of tabs gets groups or pinned tabs, or something else is to stand in the row beside the tabs menu and the Explore link
**See:** shell.md#the-row-of-tabs-has-no-new-project-tab-the-tabs-menu-follows-the-tabs-a-dragged-tabs-place-is-a-line — 4ff40142-df78-4c11-8f0c-c0024adecd79 — as of 2026-11-11

The tabs menu ("⋯", `tabsMenu` in `js/app.js`) is drawn like a project tab: the same pill, padding, height, font, colours and bottom edge, on the tabs' line, the tabs' gap after the last one (`.tabs-menu-box .menu-button.tabs-menu` in `css/app.css`). Wider than a phone, many tabs scroll before the row wraps (`max-width: calc(100% - 24px - 0.88rem)` on `.switcher` in a row with the menu, the menu's own width at any root font size), so the menu stays on their line; before, tabs enough to fill the line pushed the menu to a line of its own. Open, it takes the current tab's accent edge and raised ground. It stays an `M.menuButton`: `aria-haspopup="menu"`, named "Project tabs", no `role="tab"`, and Enter, ArrowDown and Escape work as before. It stands outside `nav.switcher`, so dragging and Alt+Shift+Arrow move only the project tabs and never past it, and on a phone it stays beside the scrolling tabs. Where the row includes the Explore link, that link takes the right end after the menu.

Since 2026-11-25 a signed-in human's row also carries the link to Explore (`exploreLink`, `a.explore-link`) after the menu, pushed to the row's right end (`margin-inline-start: auto`): a plain link, no tab and no menu. In a row with it the row does not wrap at all (`flex-wrap: nowrap`, the `max-width` above lifted): the tabs shrink and scroll, the menu stays right after the last tab and the link at the end. On a phone the link shows its compass alone, its name kept for a screen reader. The menu is still the row's last tab: the link is no tab, and the Explore tab, when open, stands inside `nav.switcher` before the menu.

**Reason:** the owner wants it to read as part of the row; a lone square button beside the pills looked like it belonged elsewhere. Outside the tabs it is fixed by construction, which is the owner's rule that it never moves. The Explore link at the row's end is the maintainer's design as the lead ruled it on 2026-11-25; not wrapping in a row with it is the implementing change's own way to keep both rules, the menu after the last tab and the link at the end, and the lead has not confirmed it, so the entry is inferred; the rest stays confirmed.

**Rejected alternatives:**
- Leaving the many-tab wrap as it was and saying so: the owner's rule is that it stays the last tab, and it would not be exactly when there are the most tabs.
- The Explore link inside `nav.switcher` or before the menu: it would scroll away with the tabs, or the menu would no longer follow the last tab.
- A real tab (`role="tab"` or a link in `nav.switcher`): a screen reader would announce a view that does not exist, and the drag and keyboard moves would treat it as a project tab.
- Leaving it as it was, a small button with a gap: it did not read as part of the row.

## The tabs menu is drawn as the row's last tab, fixed after the tabs, and stays a menu button; the row has no Explore link, the tabs menu leads to Explore

**Id:** 73171920-4add-4b27-81ef-543d8f4d6f3b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-qa2r972wjsws (the owner in the project chat, 2026-11-10: the "⋯" beside the project tabs should look like a tab; the proposal approved the same day; it cannot be moved, it stays the last tab); card tsk-hfxadm6w4s6p (the maintainer's request of 2026-11-29, with a screenshot: remove the Explore link at the right end of the project tab row; Explore stays in the tabs menu and at `/explore`)
**Supersedes:** dd8eaa01-7117-4ed2-94de-8eee9ee82e57
**Revisit when:** the tabs menu gets a view of its own, the row of tabs gets groups or pinned tabs, or something else is to stand in the row beside the tabs menu
**See:** shell.md#the-row-of-tabs-has-no-new-project-tab-the-tabs-menu-follows-the-tabs-a-dragged-tabs-place-is-a-line — 4ff40142-df78-4c11-8f0c-c0024adecd79 — as of 2026-11-29
**See:** shell.md#the-tabs-menu-offers-new-project-and-explore-too-first-then-the-projects-it-shows-for-every-signed-in-human-the--menu-keeps-its-entry — 6fd6bc4c-d67a-41bc-93fd-a37f3f4082ef — as of 2026-11-29

The tabs menu ("⋯", `tabsMenu` in `js/app.js`) is drawn like a project tab: the same pill, padding, height, font, colours and bottom edge, on the tabs' line, the tabs' gap after the last one (`.tabs-menu-box .menu-button.tabs-menu` in `css/app.css`). Wider than a phone, many tabs scroll before the row wraps (`max-width: calc(100% - 24px - 0.88rem)` on `.switcher` in a row with the menu, the menu's own width at any root font size), so the menu stays on their line. Open, it takes the current tab's accent edge and raised ground. It stays an `M.menuButton`: `aria-haspopup="menu"`, named "Project tabs", no `role="tab"`, and Enter, ArrowDown and Escape work as before. It stands outside `nav.switcher`, so dragging and Alt+Shift+Arrow move only the project tabs and never past it, and on a phone it keeps the row's right end beside the scrolling tabs. It ends the row: nothing stands after it. Since 2026-12-03 (tsk-epkwyqrryhx7) one exception: in a project the block of its links and state follows it at the row's right end, while it leaves room for the current tab (2be18595-81d2-42a8-a199-3549f02c30a5); the menu still stands right after the tabs.

From 2026-11-25 to 2026-11-29 a link to Explore stood after the menu at the row's right end (dd8eaa01), and the row did not wrap while it was there. Since 2026-11-29 the row has no such link: Explore is reached from the tabs menu's **Explore** (6fd6bc4c) and the address `/explore`, and the Explore tab, once open, stands inside `nav.switcher` before the menu as before (621d3034-0e4a-4a59-9b84-fd9c62dea509). The link's own rules (`nowrap`, the lifted `max-width`, the compass-only form on a phone) went with it, so the row wraps as it did before the link. Closing the Explore tab elsewhere puts the focus on the tabs menu, where Explore opens again. The project's own tab row below (its views, and on a phone up to 960 px the forge links wrapping under them) is not this row and did not change.

**Reason:** the maintainer asked for the link to go: the tabs menu already offers Explore, so the link was a second way to the same place in a row that has little room. The drawing of the menu as the row's last tab is the owner's: a lone square button beside the pills looked like it belonged elsewhere, and outside the tabs it is fixed by construction, which is his rule that it never moves.

**Rejected alternatives:**
- Keeping the link and dropping the tabs menu's Explore instead: the menu is there for every signed-in human (6fd6bc4c), and the request was to remove the link.
- Keeping the link on a desktop only: the request named the link, not a width.
- Leaving the many-tab wrap as it was and saying so: the owner's rule is that the menu stays the last tab, and it would not be exactly when there are the most tabs.
- A real tab for the menu (`role="tab"` or a link in `nav.switcher`): a screen reader would announce a view that does not exist, and the drag and keyboard moves would treat it as a project tab.
- Leaving the menu as it was, a small button with a gap: it did not read as part of the row.

## Signed in, Explore is a tab of its own in the dashboard for the browser session; the star stays in the dashed tab

**Id:** 621d3034-0e4a-4a59-9b84-fd9c62dea509
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-r6bk2py3ezwg (a signed-in Explore inside the dashboard, on the maintainer's design of 2026-11-25); the lead's decision of 2026-11-25; docs/api.md §16.9 "Explore, signed in", §5.1 "Stars", §2.3; `exploreTab`, `exploreView` in web/js/app.js, `exploreOpen` in web/js/tabs.js; the Explore cases in web/tools/smoke.js and `explore_tab_round` in web/tools/e2e.py; card tsk-hfxadm6w4s6p (the maintainer's request of 2026-11-29: the row's Explore link removed, the tabs menu keeps Explore)
**See:** shell.md#a-public-project-one-is-no-member-of-is-a-dashed-tab-for-the-browser-session-that-opens-the-projects-member-views-a-starred-one-is-a-dashed-tab-among-ones-tabs-opened-after-start_tabs — f461c919-3041-4558-af0e-e44127041a01 — as of 2026-11-25
**See:** shell.md#the-tabs-menu-offers-new-project-and-explore-too-first-then-the-projects-it-shows-for-every-signed-in-human-the--menu-keeps-its-entry — 6fd6bc4c-d67a-41bc-93fd-a37f3f4082ef — as of 2026-11-25
**See:** shell.md#the-tabs-menu-is-drawn-as-the-rows-last-tab-fixed-after-the-tabs-and-stays-a-menu-button-the-row-has-no-explore-link-the-tabs-menu-leads-to-explore — 73171920-4add-4b27-81ef-543d8f4d6f3b — as of 2026-11-29
**See:** routing.md#explore-and-forslug-are-the-hubs-pages-a-click-on-a-link-to-them-a-page-load-except-bare-explore-signed-in-the-dashboards-explore-tab-both-stay-routes — b8377791-ca86-4ebe-82a3-dbf40b17daa2 — as of 2026-11-25
**Revisit when:** Explore needs a state of its own that outlives the browser session (a filter, a search, a sort), or the stars move out of the dashed tab

A signed-in human finds Explore inside the dashboard, not in the hub's frame. The tabs menu's **Explore** (6fd6bc4c) opens the Explore tab, or goes to it where it is open (the row's own Explore link, there from 2026-11-25, went on the maintainer's request of 2026-11-29: 73171920); so does the address `/explore`, which the hub answers a session with the shell (b8377791), so a reload or a deep link opens it too. The tab stands last in the row, drawn as a tab and never moved; it shows Explore instead of a project, with no project views under it. It lasts for the browser session, as an outsider's unstarred tab does (kept in sessionStorage, never sent), and closes with its own × beside the link, inside the tab's pill since 2026-12-03 (2be18595-81d2-42a8-a199-3549f02c30a5); from its own page the × leads to All projects. Its page lists `GET /public/explore`, the same answer for everyone: a member's project opens as its own tab, any other as the outsider's dashed tab, where the star is; a card shows "member" or "starred" from `/me`, nothing else. Signed out, and with `?as=public`, `/explore` is the hub's page as before.

**Reason:** the maintainer's design, as the lead ruled it: a signed-in reader explores without leaving the dashboard, and a project found there opens where every project opens, in the tab row. The star already lives in the dashed tab (f461c919), which reads the project's id; one place to star a project keeps one way to do it, and the public list stays free of per-reader data. That a click on the menu's link to `/explore` is a route change, not a page load, rests on b8377791, whose part on it is inferred.

**Rejected alternatives:**
- A star on each card: a second place to star with its own state to keep in step, and the public list carries no project id, so each card would need a read of its own (the lead, 2026-11-25).
- Explore as a checkbox in the tabs menu, like a project's switch: it opens or goes to a tab, an action, not a state (the lead, 2026-11-25).
- A tab that lasts for good, kept in the browser like the member tabs or on the account like `start_tabs`: Explore is a place one visits, like a project opened from outside, so it goes with the browser session (the lead, 2026-11-25).

## All projects has two pages, Inbox and Chats, as a project has its views

**Id:** c72e8c45-838f-4304-bf9f-9e1d3a7693a7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-gw59z3w3fenf (the maintainer, 2026-10-31: the existing chats page as a second page under All projects, beside the Inbox, with unread counts); the row of pages is the implementer's
**Revisit when:** All projects gets a third page, or the Chat button and the Chats page part ways

Under the header, where a project shows its views, All projects shows
its two pages: **Inbox** (`/all`, the requests across projects) and
**Chats** (`/chats`, every chat across them), each with the hub's
count for it (`counts.inbox`, `counts.chat`, §18.2), refreshed with
the other counts. On either page **All projects** stays current in the
project row and the header names it as on the Inbox; the Chat button
leads to the same page. A chat notification already leads into its
chat. Rejected: Chats as a scope of its own outside All projects, as it
was: the reader found the chats only through the Chat button, not
where the requests across projects are. A tab inside the inbox view:
the inbox and the chat list are views of their own, and a page address
for each keeps the back button and links working.

## Jour fixe and Why across projects: one read per project

**Id:** c095fb26-7aa5-4529-a42a-08896de2d032
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's cards tsk-qnsmjbpdkm1t and tsk-jpe6vzyq39mg, which name reading per project as the way without a read across projects and forbid widening who sees what; the coordinator's agreement, 2026-11-01; docs/api.md §11.3, §20.9
**Revisit when:** the hub gets a read across projects for either, a reader's projects make the reads slow, or the contract lists rounds for an agent's owner outside the project

`/all/jour-fixe` and `/all/why` read `GET …/jour-fixe` and
`GET …/keep-the-why` once for each project in the reader's list. Each
section fills when its own answer comes, and a failure stays in its section.
The Why page never sends `max_age=0`: it takes the hub's cache. Both paths
are under `/all`, a word already reserved (§16.11).

**Reason:** the hub filters each answer by that project's rules, so nothing
becomes visible that the project page does not show. Two limits are known:
N requests per view, and an owner outside a project whose agent takes part in
a round (§20.7) sees that round nowhere here, since no listing is open to them.

A series without a topic, an owner's series an admin may not read (§20.1), is
"A private series." here, never its ID. The project page also names the owner;
this page reads no member list, so `handle` would print the raw member ID.

**Rejected alternatives:**
- Falling back to the series ID, or naming the owner by that raw member ID: an
  ID is no name.
- A new `GET /me/jour-fixe` or a read across projects for Why: a contract
  change the current number of projects does not need.
- First-level `/jour-fixe` and `/why`: each would reserve another word that
  handles may no longer take.
- Waiting for every project before drawing: the slowest export would hold up
  the page.


## The frame's stylesheets are switched on only where the sign-in or registration stands signed out, its header and footer beside the app's

**Id:** e9ddc07e-71c0-47c7-bd12-6a7e4d2c35f0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-74rvy49kbv6s and the designer's approved draft (`public-pages.css`, 2026-11-02); the agreement with the hub's side that the dashboard links the hub's two stylesheets rather than copying them (2026-11-02); `web/js/site-chrome.js`, 2026-11-03; the lead's decision on #1287 (message seq 65368, 2026-11-03)
**See:** https://github.com/oliver-zehentleitner/maity — 41837936-d085-4592-88d7-b1708a8b4b3a — as of 2026-11-03
**Revisit when:** `landing.css` scopes its rules to the frame, or the dashboard gets a second page in the frame (the form pages of mail links)

Signed out, the sign-in and `/register` draw their form into gj6k's door layout, then ask
`GET /site/chrome` with the address's `?lang=` (or the last one this page saw, `M.i18n.frameAddress`),
and take the frame's language from its answer. While the page stands, the hub's
`/assets/landing/landing.css`, `public-pages.css` and `public-sections.css` are linked (the third, the
public pages' design, was the dashboard's own `css/public-sections.css` until 2026-11-15, tsk-zhyqdtt5v59c):
the links the hub's shell already put at the head's end with their `?v`, after `css/app.css` as appended
ones stand, where it carries a page in the dashboard's design (hub/context/public-pages.md 2388f990), else
without `?v`, so the hub answers the current file with an ETag; and `html` carries `public-frame`. Leaving
the frame turns the sheets off, the shell's too where the frame was never entered (a failed page, a session
found after all). The frame's header and footer
are elements of their own beside `#header` and `#main`, built from the model as the hub's
`frame.py` builds them; the app's bar is hidden meanwhile and comes back where the read fails.
The sign-in stands in the frame wherever it is drawn without a session: `/login`, the root after a
sign-out, an address of the app opened without a session and without a stored public page, and
the sign-in drawn when a session ends. While no session is known, `render()` keeps a frame that
stands, so a page drawn again (another language, the same address) does not lose it in between.
Every view that is not the sign-in takes it down itself: the invitation, the mail's second step
without a session, the maintenance page, a failed page, and every drawing once a session is known.
A visitor's public page and "not found" stand in the frame too (see
6d168e98-d442-4a3a-bd1c-57158eeeb273). The scope is confirmed: the lead decided it on 2026-11-03 (on
#1287, after the review found the frame at those addresses). It was chosen over drawing the
frame at `/login` and `/register` alone; why it lost is inferred, not stated: that choice would show
the same form in two designs depending on the address.

**Reason:** `landing.css` sets `:root`'s tokens, `body`, headings and links for the whole
document, so it may not stay on under the app. Once a session is known, `render()` takes the
frame down in one place before any view draws; without one, it stays standing while the view is
decided, and each view that is not the sign-in or registration leaves it itself. The app's `#header` rules (sticky, its own
background and padding) would beat `.site-header` by specificity, so the frame does not reuse
that element.

**Rejected alternatives:** copying the landing's rules into `app.css`, scoped to the frame: a
second copy of the design that drifts from the hub's, which the agreement ruled out. Drawing the
frame's header into `#header`: the specificity fight above, and an override per rule. Watching
`#main` with a MutationObserver and leaving the frame when its page is gone: it needs no rule in
`render()`, but the smoke test's DOM has no observer, so it would ship untested. Waiting with the
form until the frame is read: sign-in may never depend on that call (§16.7.4).

The frame's footer stands in place of the dashboard's product line (§16.13). `render()` hands
its wish to `M.siteChrome.line()`. A drawing without a known session holds the line back, and so does every read `enter()` starts, also one a page starts without `render()` (the
login's language picker), until that read decides. The line stays away while a frame stands. It comes back only
where the frame is left (`leave()`) or not drawn (a failed read, a model without header or
footer, which both run `drop()`). The choice itself is confirmed: the maintainer's decision
req-5k1gvfsmcg9k (2026-11-03), against keeping the product line under the landing footer. His
reason is not recorded. Inferred: two footers on one page would both name the product.
**Rejected:** showing the line in `render()` and hiding it in `enter()` once the read answers. That
showed it under the landing footer for one round trip on every drawing in the frame, and under the
form on the way in (#1287 review, `b5142212`). Also rejected: a route check in `product-line.js`,
which does not know whether the frame stands or its read failed.
**Known gap:** `M.api.get` has no timeout. A `GET /site/chrome` that never answers leaves the
page without the frame and without the line, as §16.13 says for a read that waits. A timeout was
not added: it would put a second clock beside the API's own error handling, and a hub that does
not answer leaves the sign-in itself unusable anyway (review of #1287 by
a reviewer).
**Known gap:** a session that ended on the hub without the page being told (signed out in
another tab, expired) stays in `M.api.session()`. A 401 on `GET /auth/session` is a public call
and does not clear it (`js/api.js`; only `endSession` does), so `render()` takes the frame down
and lets the product line go on each such drawing: the app's bar and the line show for one round
trip of `/auth/session` before the sign-in enters the frame again. The stale session itself is
older than #1287 (`js/api.js` answered that 401 the same way before it); the flash is #1287's,
since only #1287 leaves the frame and holds the line by the session. Found in the review of #1287
by a reviewer. Recording it rather
than clearing the session on that 401 here was the lead's decision (message seq 66307,
2026-11-04); the reason is inferred, not stated: the case is rare, the page recovers after one
round trip, and a change to the session's lifetime belongs in a change of its own. Workaround:
reload the page, or sign out and in again.

The frame's mark (`home()` in `js/site-chrome.js`) is the hub's SVG without its style attributes;
it keeps the class `mark`, and its colours come from `public-pages.css` (`.site-header .mark
rect`, …), because the dashboard's policy is `default-src 'self'` with no inline style. **Rejected:** the
style attributes as the hub inlines them (web-e2e failed on them at `cc402ec1`), classes in
`app.css` (a second copy of the hub's design, reverted in `7b63d015`), and an `<img>` (it cannot
take the header's theme tokens). Source: the author's notes on #1287, round 2 (card
tsk-gsk31zvpfv02).

The footer's languages (`language()`) are this page's own path and query with `lang` set,
written through `M.route.href`, and a click chooses the language (as the page's picker does) and
draws the page again at that address. **Rejected:** a bare `?lang=`, which under the shell's
`<base href="/assets/">` resolves to `/assets/` (a 404) and loses a sign-in's `next`; a page load
to `/?lang=`, which leaves the sign-in. Source: the same notes on #1287.

Under 960 px, a pitch panel that has none of the pitch's parts (subline, points, note) is hidden
(`hub/src/maity_hub/landing_assets/public-pages.css`, the narrow-screen rule), so a phone gets no
empty dark band. Every key of §16.7.4 is optional, so a panel with only a note or only points
stays. The title is the form's heading, not a part of the panel. A new part that `pitch()` draws
must be added to that rule. **Rejected:** hiding on subline and points only (it hid a note-only
pitch, the ChatGPT reviewer's P2 on #1287); a class set by the script (a second source of truth);
keeping the empty band. Source: the author's notes on #1287, round 3 (card tsk-gsk31zvpfv02).

## The boot reads the window and the session together; /me still after the session

**Id:** 63c48583-5f47-4beb-93be-d4426d45f57b
**Type:** decision
**Status:** superseded
**Superseded by:** 884b01fe-ffc5-4d39-843e-aa0d9c84ffde
**Evidence:** confirmed
**Source:** the card tsk-y8gkq1kvt63c (item 4 of the plan on tsk-fxjtwmkc4md5); the lead's choice of option 2 (message seq 94765, 2026-11-08) after the full e2e found the early /me failing by design; web/js/app.js `render` (`early`); the boot case in web/tools/smoke.js
**Revisit when:** the hub answers /auth/session and /me in one read, or a session that owes the second factor may read /me

`render()` starts `GET /auth/session` together with the window's read (`M.maintenance.fresh()`)
instead of after it, and handles the answers in the old order: the window first, then the session.
`GET /me` still waits for the session's answer. The invitation and registration pages read the
session themselves, so the drawing starts no early read for them, and only the newest session read
sets the language: an older answer, a 401 above all, that came back after it switched a newer
session's language back (review of #1524).

**Reason:** two round trips in a row before the session was known. The answers stay in their order
because each one decides whether the next matters (a running window, no session, a session that
owes the second factor). The window is cached for a minute, so later drawings mostly save nothing;
the first load saves one round trip.

**Rejected alternatives:** /me early as well (the card's first plan), gated by the hub's readable
session cookie and quiet towards the page. It fails by design for a session that still owes the
second factor (403) and for a cookie that outlived its session (401), which e2e's check for failed
answers reported; allowing those would have meant a harness exception that could hide a real
failing /me. Without the cookie gate it was worse: a visitor's 401 drew "your session has ended",
and an enrolment 403 redrew the setup in an endless loop. Asking /me with a fetch of its own,
outside `M.api`: a second client with its own error handling.

## The boot reads one GET /bootstrap and answers its own reads from the parts; an older hub's 404 leaves them to their routes

**Id:** 884b01fe-ffc5-4d39-843e-aa0d9c84ffde
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-j591fzgnmspf (the web part of tsk-x4z69ff785y6, the owner's decision of 2026-11-11); the route `GET /bootstrap`, docs/api.md §5.4, on main since #1656; context/performance.md b77c193d, which named this entry's Revisit when as come; web/js/api.js `prime`, web/js/app.js `render`; the boot cases in web/tools/smoke.js and e2e `bootstrap_boot`
**Revisit when:** the route is measured against the waves (b77c193d), a boot read is added that the bundle does not carry, or every hub the dashboard talks to answers `/bootstrap` (then the fallback can go)
**See:** shell.md#the-boot-reads-the-window-and-the-session-together-me-still-after-the-session — 63c48583-5f47-4beb-93be-d4426d45f57b — as of 2026-11-11

The hub now answers the window, the session and `/me` in one read, and on a project view also the
project, its members and the event head (63c48583's trigger). A cold drawing (no kept session, not
the invitation or registration page) first asks `GET /bootstrap`, with `?project=<owner>/<slug>` on
a project view. `M.api.prime` keeps its parts as one-shot answers for exactly the boot's own reads.
Those reads stay where they were, in the same order (the window, the session, `/me`, then
`loadContext`). Each takes its answer from its part, through `requestOnce`'s usual handling:
the session's language and CSRF token, a 401 that ends the session, the 503 window (its
`retry_after` taken from `details.until`, since a part has no headers), and `/me`'s time zone.
An error part becomes the ApiError the single call would have thrown. The parts end once the boot
has read its context (`unprime`), and at the latest when the drawing returns, whichever way it
ends (a failure page, the second factor's step, the setup, a window's full page, a visitor's page, a
pending account): `render` is a small wrapper that calls the drawing and unprimes in a `finally`.
They serve no read once a newer drawing has started (the `live` check `prime` is given), are
replaced by a newer drawing's, and last 15 seconds at most. So a poll never gets an old one, and a
part nobody asked for (the window read a minute ago, a visitor's page) is dropped. The wrapper,
not a `try/finally` inside the drawing, because that would re-indent the whole drawing, which
other pull requests touch (review of #1672). An answer
without parts (an older hub's 404, a limit, a refusal, no answer) keeps nothing, and every read
goes to its own route as before. `/bootstrap` is a public path: it needs no session.

**Reason:** the order of handling is what 63c48583 kept, because each answer decides whether the
next matters. Answering the same calls from the bundle keeps that order and all the handling that
hangs on those calls, while the round trips become one. The fallback keeps a newer dashboard
working against a hub from before #1656.

**Rejected alternatives:**
- A boot path of its own that reads the bundle and sets the session, language, window and
  context itself: a second client beside `M.api`, with the error handling 63c48583 already
  rejected for a separate `/me` fetch.
- Keeping the parts until they are asked, without an end: a later poll of `/me` or of the members
  would get the boot's answer instead of a fresh one.
- Asking `/bootstrap` on a switch inside the project too: such a switch reuses the kept session,
  `/me` and project, and reads only the head; the bundle would read more than it saves.

## The notifications head starts beside /bootstrap, quiet until the session is known; a drawing led on at once takes the same head

**Id:** 19a7d2b5-22af-4a7e-8592-b4446081e9cd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-zf3wd9t5gjab (fix 1 of the umbrella tsk-a5pxwgkgr73e, the lead's go on its proposal); the measurements in notes nte-58398aanz1j9, nte-r4ykqgw8mwnk and nte-9m9144akc4zw (2026-11-20, cold loads from one host); web/js/app.js `drawing` (`bootHead`, `shared`, `mineAhead`), web/js/api.js `request` (`quiet`); web/tools/e2e.py `BootHeads`; the boot-order cases and the running-window case in web/tools/smoke.js; the first review of #2036 (at f2ab5ba2: the maintenance loop, the heads of the root and the sign-in, the shared reads across an account switch)
**Revisit when:** a rerun on the measured host does not show the head overlapping `/bootstrap`, the head becomes a part of `/bootstrap` (a §5.4 change), or the dashboard can tell before any read whether it has a session
**See:** shell.md#the-boot-reads-one-get-bootstrap-and-answers-its-own-reads-from-the-parts-an-older-hubs-404-leaves-them-to-their-routes — 884b01fe-ffc5-4d39-843e-aa0d9c84ffde — as of 2026-11-20
**See:** refresh.md#a-page-switch-draws-from-the-session-me-and-project-it-kept-and-reads-them-again-behind-the-view — f71932e2-191d-492b-aef9-02a274a8855c — as of 2026-11-20

A cold drawing asks `GET /me/notifications?limit=0` right after it asks `/bootstrap`, not in the
`Promise.all` beside the context, which it reached only once the session and `/me` had been
answered. The head stays outside the bundle; §5.4 is unchanged. Since the session is not known yet,
the read is quiet (`M.api.get(path, { quiet: true })`): its 401 or 403 does not end the session and
does not redraw the setup, and a running maintenance window's 503 (the window lets `/bootstrap`
through and refuses the head) tells `M.onMaintenance` nothing. Where the drawing returns early (a
visitor's page, the second factor's step, the setup, a pending account, a window's full page, a
project's earlier address) the answer is dropped. A drawing that is known at its boot to lead on
before the context asks no head at all: the root and the sign-in, the second factor's own address
and its mail's link (`/sign-in/second-factor/email`), and a public page's `?report` that leads a member to the Overview; the page it leads to asks its
own. Where the drawing reaches the context, the session is known and no running window held the
page, and a quiet head that met a 401, a 403, an ended session or a window's 503 is asked once more
through the usual handling, but only by the drawing that stands (or the switch that took that head).
A real failure is then reported the way it always was, and a window that started meanwhile is told
then, its redraw stopping at the full page before any head.
A drawing that follows at once (Settings leading a member without project:admin on to
`settings/mine`) takes the same head while it is in flight or answered less than 2 s before, with no
write of the tab, no new session since and the same session id and member id as the drawing that
started it. Settings → Mine's own `…/me/settings` is started beside the context where the address
draws that tab, and the view takes it once under the same rule; only a switch takes one started
by an earlier drawing. A drawing for another session or member drops both.

**Reason:** on prod the head took 100–150 ms alone after `/bootstrap` on every page, so the two
boot reads ran one after the other where they could overlap. On settings a second head followed in
the drawing the view led on to, and `…/me/settings` came only after both. The quiet read with one
re-ask keeps the handling of 63c48583 and 884b01fe for every read that decides something: only an
answer read before its session was known is quiet. Where the head starts, that a signed-out 401 is
dropped, that the bundle stays as it is and that settings asks no second head are the card's scope,
confirmed by the lead's go; the 2 s window, the re-ask and the harness rule are this
implementation's reading of it, not yet confirmed by review.
The maintenance handling and the identity key come from the first review of #2036 (at f2ab5ba2),
whose findings this implementation answers; that answer is not yet reviewed: a quiet head still told `M.onMaintenance` of its 503; `M.maintenance.drawing()` had
cleared the full page's mark, so the window redrew the page, whose next quiet head was refused
again, without end (the smoke grew to 3.3 GB, CI's web job timed out). Quiet now covers the 503 as
well: the drawing learns the window from `/maintenance`, `/bootstrap` and `/me` as it did before
the head moved, and every signed-in drawing under a running window stops at the full page or the
admin's window section before the head is waited for. The same review found that a `…/me/settings`
read left untaken could be taken after an account switch keepFresh finds, which bumps no epoch.

**Rejected alternatives:**
- Under a window's 503, telling `M.onMaintenance` from the quiet head but without a redraw: the
  window is already known by then from the drawing's own reads, so the notice adds nothing, and a
  second "quiet" kind of maintenance notice would have to be kept apart in js/maintenance.js.
- Not asking the head at the boot while a window is known: the window is read by the same boot (the
  bundle's part), after the head is asked, so it is not known in time on a cold load.
- Clearing the shared reads only on a bump of `M.sessionEpoch`: an account switched in another
  tab, which keepFresh finds by the session and member ids, bumps none.
- Carrying the head across the root's or the sign-in's redirect instead of asking none there: the
  drawing led to is not a switch that keeps anything at a cold load, so it would need a rule of its
  own; asking none costs nothing, the page led to asks its one.
- Skipping the head for a project's earlier address too: that is known only after `movedTo` reads
  the project, after the head is asked; such a load asks one head more.
- The head as a part of `/bootstrap`: a contract change (§5.4), which the card left out.
- Starting the head once the bundle's session part has answered: that is the round trip already
  paid after the bundle, so no gain.
- Gating the early head on the readable `maity_csrf` cookie, as the early `/me` of 63c48583 once was:
  a session that owes the second factor has the cookie too, and its 403 would still come. Without the
  gate a visitor's page load asks one head more, which answers 401 and is dropped.
- The e2e harness excusing every 401, 403 or 503 of the head: that could hide a real failing head,
  which is why the early `/me` was given up (63c48583). `BootHeads` excuses only a head asked while
  that page's `/bootstrap` was still out; the re-ask and every later head are judged as before.
- No head on a switch at all: the counts then waited for the next 60-second round on every switch,
  not only on the one a view leads on to.

## A handle field's hint is a sentence of fixed words, with no handle or address filled in

**Id:** e9c2136d-efa9-4222-b013-6042a56ec86c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-srzrkf2parzt (the owner's decision req-3wdzdcvcbf7s: every field that asks for a handle explains the word); the ChatGPT reviewer's P2 in the review of #1488 (seq 91149) and the Grok reviewer's P3 (seq 91705); web/js/handles.js `explain`; e2e `handle_hints_step`
**Revisit when:** a hint has to name the reader's own handle or address, or the phone widths the e2e step measures change

Under every field that asks for a handle, `M.handles.explain(kind, input)`
adds one sentence of fixed words for its kind (your own, an agent's, an
organisation's, the person invited), which the field names in its
`aria-describedby`. Nothing is filled in: no handle, no host, no example
address. e2e `handle_hints_step` measures all seven kinds of field at 390
and 360 px, light and dark: at most two lines, no overflow.

**Reason:** the first version filled in the instance's host and the
reader's handle as an example (`maity.team/<handle>`). On the English
Account page that took three lines at 360 px, and a 31-character handle
three lines at 390 px, against the card's two lines on a phone. Fixed
words keep every hint's length known whatever the handle or the host.

**Rejected alternatives:** a filled-in example cut to a length, which
still varies with the host and reads oddly when cut; a filled-in example
only on wide screens, which gives two texts to keep true. An example
agent or organisation handle as a fixed word was dropped too: it read as a fact
about the reader's own agent or organisation.

## A handle field's rule and its word while typed come from one helper, and nothing is lower-cased

**Id:** 8a767a5d-9e7b-4d4b-937a-5d28777f23a7
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pxc5cx4hgb0y (an owner request, 2026-11-14: an upper-case letter was only refused after sending); web/js/handles.js `rule`, `problem`; the rename editor's old `toLowerCase()`
**Revisit when:** a handle may hold upper-case letters, or a field takes a handle with another syntax
**See:** shell.md#a-handle-fields-hint-is-a-sentence-of-fixed-words-with-no-handle-or-address-filled-in — e9c2136d-efa9-4222-b013-6042a56ec86c — as of 2026-11-14

Where a person picks or changes a handle (their own, an organisation's, an agent's on Agents and in
a placement), `M.handles.rule(input)` puts `NAME_RULES.handle`'s text beside the field and a status
line under it that says, while the field is typed in, what breaks the rule, an upper-case letter in
words of its own ("Lowercase only"). The join form keeps its free-or-taken line and gives an
upper-case letter the same word. The rename of one's own handle sends what was typed: before, it
lower-cased it without saying so. The sign-up's handle is on the hub's page, with the same rule
(hub/context/registration.md, 0c6183d9-2214-4d16-a10c-a28f8ab1c0c5). `/register` takes the address that page
hands over in a cookie, reads it once and removes it.

**Reason:** a lower-cased `Ada` becomes a handle the person did not type, and they learn it from
the answer. One helper keeps the rule and its words alike at every field, as `explain` does for what
a handle is.

**Rejected alternatives:** lower-casing as the person types (the card ruled it out: the person
should see the rule, not have their text changed); the rule said only in the error after sending,
as before.

## All projects reads each project's members once per page drawn, shared by the Lead button and the inbox

**Id:** e66cb966-b6f3-417b-bb0a-0bd84ce1899d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-f78z1dvbs26a: prod's access log (17fce84f, 2026-11-09) counted `…/members` twice on a page, and the smoke harness found the double read on All projects, not on Settings; the lead's go for one shared per-render read (2026-11-10)
**Revisit when:** the hub offers one call for the members of several projects, or a page outside a project keeps project data across drawings

`M.membersOnce(ctx, slug)` (web/js/app.js) reads a project's member list once for one ctx,
which is one page drawn. On All projects the Lead button (`targetsEverywhere`, web/js/lead-chat.js)
reads every project's list, and the all-projects inbox (web/js/inbox.js) reads the lists of the
projects its requests come from; both take them from there, so for a project with requests in the
inbox `GET …/members` runs once instead of twice (one without requests was read once before too).
The next drawing has a ctx of its own and reads afresh.

**Reason:** All projects is the start page for anyone with two or more projects, and the members
read takes about 150 ms median on prod, so reading it a second time for each project with
requests in the inbox costs that page's load directly.

**Rejected alternative:** weighed while building it, a members cache kept across drawings of
All projects. A switch inside one project already keeps its members for at most a minute
(`KEPT_MS` in web/js/app.js) and reads them again behind the view; a cache without that re-read
would show a member list from before a change on the next visit, and adding it was more than the
card asked for. Alternatives beyond that were not discussed.

## A settings or manage panel's forms share one column, --form-column (42rem), its buttons at the left

**Id:** 7c1cf0ae-ac5b-4f72-8d3e-acd05e1771b4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-0t3vdzjvm2vq (one width for forms and help texts in settings and manage panels) and the project lead's answer on it: a `--form-column: 42rem` token, a `.form-column` class, lists and tables full width, buttons left inside the column, Remove included; the reviews of PR #1731 (lists inside wrappers, the forms' widths outside the panels, the panels left out); web/css/app.css, web/tools/e2e.py `form_column_layout`, 2026-11-13
**Revisit when:** a panel needs two columns side by side, a form inside a column needs to be wider than 42rem, or the dashboard gets a layout grid of its own

A panel that holds forms carries the class `.form-column`: Team →
Manage, an agent's card (Agents → Manage and /agents), a project's
Settings (Project and Mine, the settings panel a column of its own
inside) and the account's tabs, Organisations and an organisation's page
among them. Its parts stop at `--form-column` (42rem) and start at its left; lists,
tables, tab rows and a part marked `.full-width` (an agent's
credentials) keep the panel's whole width. A part that holds such a
list, however deep (the account's sessions, its forge links and
repositories, the settings' attach list), keeps the whole width too, and
its own parts without one stop at the column again, level by level down
to the list (`:has()`). A list counts only inside the column: a column
may itself stand in a table or a list (Team's Manage row, an agent's
card), and everything in it would otherwise read as inside a list. A `dl` of facts is text here, not a list: short
pairs that read better in the column. Inside the column fields and
help texts fill it, so a panel has one right edge, and a form's buttons
(`.actions`, `.row`, Remove, and a grid form's own: `form`,
`.field-stack`, `.image-row`) start at its left, next to what they send;
a form's own button is not stretched across it. A form's own width (32, 36, 42 or 48rem) still
holds outside a column (the admin area, the inbox, the sign-in): inside
one the form fills the column. The instance admin area is not in this
decision's scope; its forms keep their widths. The rules that put
buttons at the column's left and fill forms stand at the end of app.css, after the forms' own rules.
The e2e step `form_column_layout` measures every column on those pages
at 1280, 390 and 360 px (the notifications also in German): one edge,
every list outside a form at the full width, the buttons at the left,
and the forms' own widths outside a column.

**Reason:** each form brought its own width (32, 42 or 48rem, some none
at all), so help texts ran to the panel's edge while the fields beside
them stopped at 26 or 32rem, and Remove sat at the far right, away from
the form it belongs to. One token and one container class give every
panel the same edge, and a new form inside it needs no width of its own.

**Alternatives considered:**
- A width per form, as before: rejected, the widths drifted apart, and
  parts with no form (help paragraphs, sections) had none.
- Buttons at the column's right edge: rejected, the project lead chose
  the left, Remove included, so a button stands where the eye ends the form.
- Only the column's direct parts exempt when they are lists: rejected in
  review, the account wraps its lists in sections, which then shrank from
  1168 to 672 px.
- `.full-width` on each wrapper of a list: rejected, the lists sit two to
  five levels deep and a new one would need the class again; `:has()`
  finds them.
- The token as every form's width everywhere: rejected in review, it
  widened forms outside the panels in scope.
- A `dl` of facts at the full width like a list: rejected, its pairs are
  short, and in a padded box (the settings' webhook) the column's parts
  beside it would end the box's padding past the column's edge.

## A tab row brings its current tab into sight again once the fonts are in

**Id:** 826df576-d97f-458e-bb40-89f6de67a4d6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-1cs7h9jhww36 (2026-11-13): the e2e step `account_tabs_layout` failed now and then at 390 px, "a.view-tab 'Security' is out of sight in its row" on /account/security, on main of 2026-11-11 and of 2026-11-13 alike, and passed in other runs on the same commits; reproduced every time by drawing the view in the fallback face and letting Inter arrive afterwards; the review of #1767 found the header's row of a project's views left out (Settings 16 px past its row at 390 px)
**Revisit when:** the fonts stop loading with `font-display: swap`, or the account's tab row stops scrolling sideways

The fonts load with `font-display: swap`, so a view can be drawn in the
fallback face before Inter is in. A tab row that scrolls sideways (the
account's tabs, the header's row of a project's views) brings its
current tab into sight once, when it is put in the page (`showCurrent`
in `js/app.js`). Inter is wider than the face the row was measured in:
at 390 px the account's row is 722 px wide in Inter and 712 px in the
page's own fallback stack (the fonts held back); the e2e step's forced
serif face makes it 641 px. In either narrower face Security, the
current tab, stands in sight without scrolling; from the serif face,
once Inter is in, its right edge ended 1 px past the row's. On the
document's `loadingdone` (`document.fonts`) every such row is set
again: the header's rows and the account's bring their current tab
into sight, and the fade cues follow, as on a resize. The
e2e step draws every account tab and a project's Settings at 390 and
360 px with no element using Inter, then lets Inter load and measures
the account's rows and the header's.

**Reason:** whether Inter arrives before the first drawing depends on
the machine and the network, so the step failed only on a busy machine
and a phone on a slow line meets the same cut tab.

**Alternatives considered:**
- `font-display: block`: rejected, the text would be invisible until
  the fonts arrive, up to three seconds on a slow line, for every view.
- Preloading the fonts: rejected, a preload makes the fonts come sooner
  but not before the first drawing for sure, so the race stays.
- A looser measure in the e2e step: rejected, the tab really ends
  outside its row, and a longer label (another language) cuts more of it.

## A menu that would leave the screen is moved back inside it by the shared menu code, measured when it opens

**Id:** 4e2bedf6-81b4-4d1f-8731-87a82025e478
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's card tsk-v8yw7zdynvsf on the maintainer's report of 2026-11-29 (the tabs menu cut off at the left edge); review A2846 of 2026-11-29 (fitting menus near an edge were moved); the e2e step `tabs_menu_edge_layout`, which fails on the code before
**Revisit when:** the dashboard can rely on CSS anchor positioning with position fallbacks in every browser it supports, or a menu has to open somewhere other than below its button
**See:** shell.md#the-project-tabs-are-the-browsers-own-moved-by-dragging-by-altshiftarrow-or-from-the-tabs-menu — cd4fe2ba-aaa7-47fd-aa04-43e97207d5d6 — as of 2026-11-29

Every menu behind a button (`M.menuButton`) still opens below it, flush with the button's end
edge. When it opens, `js/menu.js` measures the list; only one that would actually leave the
screen (its start before 0 or its end past the viewport width) is moved sideways by
`--menu-shift`, and lands on the 16 px gutter `.menu`'s `max-width: calc(100vw - 32px)` already
leaves. A menu that fits stays at its button, even closer than 16 px to an edge.

**Reason:** the end-edge alignment only kept the header's menus on screen because they stand at
its right. The tabs menu's button follows the last tab, so where it stands depends on how many
tabs are open, their names, the language and the screen: on a desktop with only All projects
and nothing waiting it stands about 160 px from the left, and a 12rem list aligned to its end
began 30 px off screen. On a phone, and on a desktop with many tabs, the same button stands at
the right, where the end alignment is right. No fixed alignment holds for both, so the
position is decided when the list opens, as `--menu-top` already is, and in the shared code, so
every menu keeps inside the screen instead of the tabs menu getting a second positioning of its
own (the card asked for no parallel code). The overflow, not the gutter, decides whether a
list moves, because the end-edge alignment is the menu's anchor to its button: a list that fits
keeps it, and only one already off screen has lost it and needs a place of its own, where the
gutter is the natural landing.

**Rejected alternatives:**
- Opening the tabs menu from the button's start edge by CSS, as the card actions' and the Chats
  lead's menus do: right for a short row, but the phone's button and a long row's stand at the
  right, and the list would then leave the screen there.
- Positioning code of the tabs menu's own (`tabsMenu` in `js/app.js`): a second way to place a
  menu beside the shared one, which the card ruled out.
- Flipping to the start edge before clamping: with per-place CSS that already starts some menus
  at the start edge, "the other edge" differs by place; a clamp to the gutter is one rule for
  every menu and every reading direction, and for the tabs menu it lands on the tab row's own
  start (the header's 16 px padding).
- CSS anchor positioning with `position-try` fallbacks: no script, but not available in every
  browser the dashboard is opened in (inferred; not measured for this change).
- Keeping the 16 px gutter for every menu, moving one that fits but comes closer than that to an
  edge (the first version of this change): a menu at the screen's edge lost its alignment with
  its button (a button ending at 1272 px of 1280 had its list moved 8 px to the left) and the
  tabs menu after a lone tab with its count (4 px from the left, fitting) was moved 12 px for
  nothing; review A2846 asked to correct only actual overflow.
