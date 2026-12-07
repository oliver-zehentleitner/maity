# Refresh

## The dashboard reads the project's events with wait=0 on an interval, not with the long-poll

**Id:** 264c1452-2cc4-4518-b1fb-85e901a09aa2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §8.2 (readable and wake-relevant sets) and §8.3 (one long-poll per session), 2026-10-21
**Revisit when:** the hub offers a cookie session a stream of its readable set, or one long-poll per tab

A project view starts at the head (`GET /projects/{slug}/events?after=latest&wait=0`,
read together with the project and its members, before the view's own
data) and then reads `after=<cursor>&wait=0` every 5 seconds (15 since
6cb02c3d-063d-473b-b86b-8f8324c11f14), page by
page. An event from someone else of a kind the view shows offers a
reload instead of replacing the view; a request event re-reads `/me` at
once; a chat event of the open conversation fetches its new messages.
Presence emits no event, so the Agents view re-reads it every 30 seconds
and updates it in place; the chat's list of conversations re-reads
`/conversations` on every chat event in the feed and, together with
`/members` for presence, every 30 seconds, one read at a time (a refresh
asked for during a read runs once more after it). `/me` is still read every 60 seconds (15 until
2026-10-28, see 6cb02c3d-063d-473b-b86b-8f8324c11f14) for the counts of every project, which no single project's
feed carries. A panel that offers members (the join panel's instances
and the team's limit) reads them again when it opens, and a view that
reads the members again sets the list, the index by id and the names
together (`M.withMembers`): an instance limit raised in the rulebook was
offered only after a reload (the maintainer's report, tsk-pj6n7sxertx5).

**Reason:** `wait=0` returns the readable set, which for an owner or
admin is every event of the project; the long-poll returns the
wake-relevant set only, which leaves out the admin's see-all, so the
owner's board would never hear of a card an agent claimed that was not
addressed to them. A session holds one long-poll, so a second tab, or
the cross-project view next to a project view, would end the first with
`superseded`. The contract offers a cookie session polling "with `wait=0`
every few seconds"; five is the value chosen here.

**Rejected alternative:** one long-poll per cookie session, for its
lower latency and fewer calls — the two gaps above. Polling each
resource of the open view (the chat's messages, the board's tasks) on
its own interval, as before — one call per view and interval instead of
one feed, and nothing for the views that have no cheap "after" query.

## Notification counts ride on the 60-second /me read; browser notifications long-poll their own endpoint, and only after the human turned them on

**Id:** e849f49d-bbdf-462c-972d-a67e7f6740e6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the notifications contract (docs/api.md §18, PR #160) and the coordinator's card for the dashboard's part (tsk-vxz496gfw81s), 2026-10-22; the dashboard's implementation, 2026-10-22; the page not waiting for the counts, PR #1582 (tsk-hyfqc0sp2bvc)
**Revisit when:** the hub offers a push channel without an open tab, or personal requests get a view of their own
**See:** refresh.md#the-dashboard-reads-the-projects-events-with-wait0-on-an-interval-not-with-the-long-poll — 264c1452-2cc4-4518-b1fb-85e901a09aa2 — as of 2026-10-22
**See:** https://github.com/oliver-zehentleitner/maity — d2d3356f-7a73-4e77-ac7c-3e04b07c2517 — as of 2026-10-22

The badges and the tab title come from one read of
`GET /me/notifications?limit=0`, made with the existing interval `/me`
read (60 seconds since 6cb02c3d-063d-473b-b86b-8f8324c11f14) and after every answer: the counts and `by_project` for the switcher
and the tabs. The bell reads its latest 20 only when it opens.
An item's link is built from its `target`, never from its `url`. A hub
that answers 404 leaves the page as it was, with no bell. Any other
failure is said in the notice and stops nothing.

The read a page starts when it is drawn (the boot's head, or a
switch's, shell.md) does not hold that page up (tsk-hyfqc0sp2bvc). It
runs beside the page's own reads. The page draws with the counts read
so far, or /me's open requests before the first read. The header (the
switcher, Chat, the bell, the tabs) follows when it answers, and the
title once the drawing has named its page. Awaiting it with the page's
own reads was the way before: when this was decided the read took
about 2 s on prod, and every page waited that long; the hub has made
it far cheaper since, and the boot asks it beside `/bootstrap`, but a
switch still waited for its own. Reads now overlap, so one that
answers after a later counts answer keeps nothing (notify.js). Before
`sessions_rev` is known, the banner's sessions are read once that read
answered, under the rev it brought, not once before it and again
after. The inbox (All projects' and a project's) still reads its
list only after that read answered; its header does not wait. Its
inbox count starts from those counts, and a later difference is a
change. Counts that answer after the list was read would start it at
requests the list does not show, which then are neither drawn nor
offered; counts from an earlier page, or /me's `open_requests`, would
offer a change that is none (§18.2's inbox also counts personal
requests). Where that read fails, the count starts from what was read
before, as it did when every page waited. A failure that comes late is
said in the same notice.

Browser notifications run only when the account wants them and the
browser allows them. They use the long-poll `?after=<position>&wait=55`,
starting from a `limit=0` head read when the loop starts (on, after a
setting changed, after another tab had the slot), so nothing from before
pops up at once, and each answer's `next_after` passed back unchanged as
the next start,
which §18.2 gives a session beside its events long-poll. A `superseded`
answer means another tab took that slot, so this tab waits five
minutes; the item id as tag stops a second display. A quick empty
answer gets a 30-second pause. The browser's permission is asked only
in the change handler of the switch.

**Reason:** a separate interval for counts would be a second clock
beside `/me`, and the inbox already reads `/me` for the same numbers. The
events decision above (`wait=0` instead of the long-poll) holds because
the events long-poll leaves out the admin's see-all. The notifications
long-poll does not have that gap: it carries exactly what notifies this
human, so its lower latency costs nothing. Building links from `target`
keeps the dashboard's routes in the dashboard: a `url` names the hub's
public address, which a page opened elsewhere may not share. Asking the
browser on a click is the only time a browser reliably shows the
prompt, and it is the human's own decision to be asked.

**Rejected alternative:** counting the per-project badges from the
newest 50 items, as this page did against the contract's first round:
the numbers were too low whenever more than 50 were unread, and the hub
now counts per project itself (`by_project`). Reading the bell's items
on every poll: they are shown only when the bell is open. Showing
browser notifications from the `/me` poll (every 15 seconds then, 60
now): that late, and every open tab would show them. Asking for permission when the
page loads: browsers block or suppress prompts without a click, and a
prompt nobody asked for is what people learn to deny.

## A sign-in or address alert is never marked read by opening it or by Mark all read

**Id:** 4c95abfb-95af-4c4d-85e0-6fb1cddfd79f
**Type:** decision
**Status:** superseded
**Superseded by:** 643600cd-dd61-4291-85d7-025e322f4c81
**Evidence:** confirmed
**Source:** docs/api.md §2.6.5 and §18.3 (marking a `session_created` item read gives the reported session good standing); the coordinator's ruling on the review of the dashboard's notifications (PR #194), 2026-10-23
**Revisit when:** the hub lets the bell confirm a sign-in itself, or §2.6.5 changes who may mark a security item
**See:** account.md#sessions-say-what-this-session-may-not-do-before-it-is-tried-and-this-was-me-is-the-only-way-a-sign-in-is-confirmed — 561b77f6-2a12-4352-aa50-36a8aa773fbe — as of 2026-10-23
**See:** refresh.md#notification-counts-ride-on-the-60-second-me-read-browser-notifications-long-poll-their-own-endpoint-and-only-after-the-human-turned-them-on — e849f49d-bbdf-462c-972d-a67e7f6740e6 — as of 2026-10-23

In the bell, opening an item marks it read, except an item of kind
`security`: a new sign-in or an address change. It stays unread and
links to the account's sessions, where **This was me** confirms it.
**Mark all read** leaves it too, as the hub does for `up_to`, and is not
offered when such alerts are all that is unread; the panel says where
they are confirmed. Re-checked when the sessions view came (2026-10-23):
the rule stands, the bell only links to it.

**Reason:** marking a sign-in alert read from an allowed session is what
gives the reported session good standing (§2.6.5): it may then end the
human's other sessions and approve address changes. A click to see what
the alert is about is not a confirmation; it would let a session signed
in by someone with access to the human's mail confirm itself through the
human's curiosity.

**Rejected alternative:** marking every opened item read, security ones
included, as the bell did at first: one click on the alert would confirm
the sign-in.


## The restricted-access set's notice is a project's setting, read by a read mark, though its target says `settings`

**Id:** aefe70f5-509b-47ea-9768-02623c68016a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.4 ("When the set changes without the setting": the notice links to the project's restricted-access setting), §18.1 and §19 (the notice goes to the humans in the set); the review of #1448 (2026-11-07), which found that such a member was led to a page without the setting; the hub's notification item for `restricted_changed` (`hub/src/maity_hub/notifications/items.py`, target `{type: "settings", id: "restricted_access"}`); card tsk-g8ts5vxhj1md, 2026-11-06
**Revisit when:** the hub gives the set's notice a target type of its own, or another notice points at a project's setting

The bell treats a target `{type: "settings"}` as one's own notification
settings: it links to `/account/notifications` and never reads as read by
opening or Mark all read, because the hub's `mail_disabled` notice there
is an open matter. The restricted-access set's notice carries the same
type with `id: "restricted_access"`, and is an ordinary notice about a
project: the bell links it to that project's settings and lets a read mark
read it, as any notice. `notify.js` tells the two apart by the id.

The notice also reaches members in the set who may not change the setting
(§19). The project's settings send such a member to `settings/mine`, and
that page shows them the setting to read (`js/app.js`): its mode, that they
are in the set, and the set and the count, which the hub serves to every
member in the set (§6.1 "Reading the setting"). One link then works for both
kinds of reader, and only a human with `project:admin` changes the setting.

**Reason:** read as one's own settings, the set's notice would open the
wrong page and stay unread for 30 days, since no matter of the human's
closes it. The contract says what the notice links to, not which target
type it carries, and the hub already ships that target.

**Rejected alternatives:**
- A target type of its own from the hub (for example `project_settings`):
  cleaner, but a hub change for one notice whose meaning the id already
  carries, and the dashboard would still need this rule until a deploy.
- A link of its own for members who may not administer the project (a
  route only for the read-only setting): a second address for the same
  setting, and the bell would have to know the reader's rights. The
  existing redirect to `settings/mine` already sends exactly those members
  there.


## The bell pins the unread security alerts, and Mark all read takes them only after asking

**Id:** 643600cd-dd61-4291-85d7-025e322f4c81
**Type:** decision
**Status:** superseded
**Superseded by:** 09f74f56-7c6c-4d94-a499-ef804b022f3a
**Evidence:** inferred
**Source:** docs/api.md §2.6.5 ("This was me" its own call), §18.2 (`pinned`), §18.3 (`include_security`, `skipped`) and §18.8 (the dashboard's part), contract PR #1230; the bell card tsk-0kz8v1ff5sgf, 2026-11-03
**Revisit when:** the hub confirms a sign-in by anything but its own call, or `pinned` changes what it holds
**See:** refresh.md#a-sign-in-or-address-alert-is-never-marked-read-by-opening-it-or-by-mark-all-read — 4c95abfb-95af-4c4d-85e0-6fb1cddfd79f — as of 2026-11-03
**See:** account.md#sessions-say-what-this-session-may-not-do-and-a-sign-in-is-confirmed-by-its-own-call — 0d50b2d4-2841-4510-a204-90d3aa574927 — as of 2026-11-03

The bell shows the hub's `pinned` block above the latest items: every unread
security alert, each once, with **This was me** for a sign-in this session may
confirm (`POST /auth/sessions/{id}/confirm`) and **Mark read** for the rest it may
mark. The list below leaves the pinned ids out. Opening a security alert still marks
nothing. **Mark all read** is offered whenever anything is unread; with alerts pinned
it first asks, listing them and saying that reading confirms nothing, and then sends
`include_security: true`. What the hub leaves in `skipped` is named with its reason,
and the panel stays open. A filter button reads the unread ones alone (`unread=true`).

**Reason:** since the confirmation is its own call, reading an alert no longer gives a
session good standing, so the bell may clear security alerts. A sign-in alert is still
the one item that must not be missed, so it stands on top whatever the page, and
clearing it in bulk is a choice the human makes knowingly.

**Revisit triggered (2026-11-04):** contract PR #1331 takes `session_created` out of the bell, so
`pinned` no longer holds sign-ins and the pinned block has no This was me; a sign-in shows in the
"Current sessions" box of the Notifications page instead (docs/api.md §18.8, root
`context/notifications.md`, entry feb34f93-e450-4c29-abc2-b525f20e7bb7). The Mark read and
Mark all read part for `email_address_changed` stays. The dashboard PR of card tsk-0baaez2895sb
resolves this entry.

**Rejected alternatives:** keeping security alerts out of Mark all read, as before: they
could only be cleared one by one, and the bell stayed lit. Marking them without asking:
one click would clear a sign-in alert nobody looked at. Showing pinned alerts in the list
as well: the same alert twice in a panel of twenty.

## The bell pins security alerts but no sign-in; the Notifications page lists the current sessions, read again when sessions_rev moves

**Id:** 09f74f56-7c6c-4d94-a499-ef804b022f3a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.6.5 ("A sign-in is no notification"), §18.2 (`sessions_rev`) and §18.8, contract PR #1331; card tsk-0baaez2895sb, 2026-11-04
**Revisit when:** the hub pins a sign-in again, or `sessions_rev` stops moving on a session record
**See:** refresh.md#the-bell-pins-the-unread-security-alerts-and-mark-all-read-takes-them-only-after-asking — 643600cd-dd61-4291-85d7-025e322f4c81 — as of 2026-11-04
**See:** account.md#sessions-say-what-this-session-may-not-do-and-a-sign-in-is-confirmed-by-its-own-call — 0d50b2d4-2841-4510-a204-90d3aa574927 — as of 2026-11-04

What the earlier entry says about the pinned block and Mark all read stands for the
security alerts the hub still pins: an address change, a second factor, forge access.
Each gets **Mark read** where this session may mark it, and Mark all read asks first and
sends `include_security: true`. A sign-in is in none of it: the pinned block has no
**This was me**, and nothing in the bell links to a session. The Notifications page shows
a small "Current sessions" box instead: the active sessions, newest first, five and a
count of the rest, this session and the unconfirmed ones marked, a link to Security →
Sessions, no buttons. It reads `GET /auth/sessions` when the page opens and again only
when the `sessions_rev` the bell knows (from a counts answer or the long-poll) differs from
the value it last read with; a failed read is tried again on the bell's next change. The
mail sign-in banner is built again on the same change, at once, not only in the 60-second
counts round.

**Reason:** the contract makes a sign-in no notification, so a pinned sign-in with a
confirm button would show something the hub no longer sends. `sessions_rev` is the one
signal the counts already carry that a session began or ended; reading the session list
on every counts round would cost a request each 60 seconds per tab for an answer that
rarely changes.

**Rejected alternatives:** reading the sessions on every counts round: it works without
`sessions_rev`, at one more request per round per tab. Keeping **This was me** in the
box: the maintainer asked for a small field that shows, not one that acts; confirming
stays in Security → Sessions and on the banner.

## A device code is followed with wait=0 every 2 seconds on both devices, not with its long-poll

**Id:** e977fe7b-e4f3-4214-a498-8117180a8265
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.6.2 (`GET /auth/device-codes/{id}` and `GET /auth/device-login`, `?wait=0–55`); the dashboard's implementation, 2026-10-25
**Revisit when:** a code's 5 minutes need a quicker answer than 2 seconds, or the hub limits how often these are read

The signed-in device reads `GET /auth/device-codes/{id}?wait=0` and the
new device `GET /auth/device-login?wait=0` every 2 seconds, one read at a
time, on the page's own timers; a countdown by the hub's clock runs
beside them. The reads stop at a terminal state, and the timers end with
the page, the login page's included.

**Reason:** a held request would outlive the page that made it: leaving
Sign in another device, or signing in, would leave a 55-second request
open with nothing to receive it, while the dashboard's timers already
stop on every navigation. Two seconds is within what a human notices
while looking from one device to the other, and a code lives 5 minutes.

**Rejected alternative:** the contract's `wait=55`, for the quickest
answer and fewer reads: it needs cancelling held requests on navigation,
which the dashboard does nowhere else. The 5-second interval of the event
feed: noticeably slow while someone holds a phone waiting.

## Successful replies of an ended session are obsolete too

**Id:** 81f718f0-eab0-4ec1-8a26-80ac142c2e06
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Revisit when:** the client gains a shared request lifecycle or session renewal

Ending the session invalidates its outstanding authenticated replies and
blocks further authenticated calls locally. A successful session check
after sign-in opens the gate again; public sign-in and invitation routes
remain available throughout.

**Reason:** stopping timers and ignoring late 401s does not stop a held
successful list page from asking for its next page after sign-out. The
coordinator confirmed this follow-up after the held-page reproduction.

**Rejected alternative:** relying on timer disposal and the late-401
guard alone: neither prevents a successful old reply from continuing
work, including after another session has signed in.

## A hidden tab reads nothing on its intervals; /me every 60 seconds, events every 15

**Id:** 6cb02c3d-063d-473b-b86b-8f8324c11f14
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the load finding of 2026-10-28 on the card tsk-yek3wssk08dq (three hours at the proxy: `/me` 2657 and `/auth/sessions` 2606 requests, roughly every 4 seconds over the open tabs, on a hub with one vCPU); the dashboard's implementation, 2026-10-28
**Revisit when:** the hub offers the counts as a stream a cookie session can hold, or the counts' latency is reported as too slow
**See:** refresh.md#the-dashboard-reads-the-projects-events-with-wait0-on-an-interval-not-with-the-long-poll — 264c1452-2cc4-4518-b1fb-85e901a09aa2 — as of 2026-10-28

The `/me` round (`/me`, the notification counts and, while the banner
stands or `sessions_rev` moved, the banner's session list) runs every 60 seconds, not
15. A tab whose `document.visibilityState` is `hidden` skips it, along
with the project's events and the chat lists (every 30 seconds, a
project's and `/chats`). The project's events are read every 15 seconds
instead of 5. A tab shown again after a skipped `/me` round or event read
reads it within 5 seconds, once; the events from the cursor. Its chat
lists catch up at the next 30-second round. Actions and events still
re-read `/me` at once. `/chats`, which has no project feed, reads the
notification counts (`/me/notifications?limit=0`, not `/me`) every 15
seconds while it is shown. Those counts bring a reply in the open chat
at once only where they move: a message from someone else to a party or
participant. A group chat read along as an agent's owner moves no count
(§9.3), so while one is open, each counts read refreshes it anyway;
one's own message from another tab moves none either and comes with the
30-second round.

**Reason:** the 15-second round in every open tab was a large share of
the hub's load: each round with an unread sign-in alert also read the
session list. A hidden tab shows nothing that the round would update, so
its reads were pure cost. Since the round runs only in tabs that are
shown, a browser in practice asks once, not once per tab. Sixty seconds
is the bound the finding asked for. The event read with `wait=0` every
5 seconds in each open project page was the largest share. It stays
`wait=0` for the reasons of 264c1452 (a long-poll returns only the
wake-relevant set, one long-poll per session), now every 15 seconds: a
change made by someone else shows up to 15 seconds late, and one's own
changes show at once from the answer. Counts that matter at once (a
request answered, a request event in the open project) are re-read by
the event, not by the interval.

**Rejected alternative:** one read per browser through a
`BroadcastChannel` between tabs. It is more code and a shared state
between tabs, for the case of several tabs shown at once, which the
visibility check does not cover. Re-reading the banner's sessions only
when the count of unread alerts changes: the banner must go when its
session ends elsewhere with the count unchanged, which only a read finds.

## A page switch draws from the session, /me and project it kept, and reads them again behind the view

**Id:** f71932e2-191d-492b-aef9-02a274a8855c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-hn2wa8a7e2eq (measured waterfalls of a page switch) and the owner's choice of what to build from that report, 2026-11-06
**Revisit when:** the hub offers a session, /me and the project in one read, or the dashboard gains a shared request cache
**See:** refresh.md#the-dashboard-reads-the-projects-events-with-wait0-on-an-interval-not-with-the-long-poll — 264c1452-2cc4-4518-b1fb-85e901a09aa2 — as of 2026-11-06
**See:** shell.md#the-view-being-left-is-inert-until-the-next-one-is-drawn — 1d888f69-9233-40b4-b9f3-cd679825ef82 — as of 2026-11-06

A change of the address inside the dashboard draws the next view from
`/auth/session`, `/me` and, inside the same project, its project and
members as the last drawing read them, for at most 60 seconds. The
project's event head is read again every time, before the view's data.
Behind the drawn view the same four reads are made again. A change in
who is signed in, the second step, the memberships with their trust and
role, a maintenance window or one's own limit draws the view again from
what was read; a 401 of the session check draws the page afresh. Counts,
members and the project only refresh what is kept for the next switch,
and only the read behind the drawing that stands does, whether it
answers or fails: an older one answering or failing first would leave
the current one nothing to compare. A project entered from outside is
kept as that drawing read it, so the next switch inside it waits for
neither. Any
write of the tab (a POST, PATCH, PUT or DELETE through `M.api`), a
sign-out, an ended session, a refresh and a maintenance change drop what
is kept. While the next view loads, the view being left is also
`aria-busy` and dimmed, and a bar above it, in the page's top padding,
shows the click was taken.

**Reason:** every switch read the session, then /me, then the project's
reads, then the view's data, one after another: four round trips before
anything showed (694 ms for the board at 150 ms latency, more on prod).
Keeping the first three leaves two. That the owner chose this is
confirmed; the 60 seconds, the fields that draw again and dropping on
writes are this implementation's reading of what must stay as fresh as
before, not yet confirmed by review.

**Rejected alternative:** reusing the previous view's event cursor as
well, for one round trip: events between that cursor and the new view's
read would be offered as a reload of what the view already shows.
Redrawing on any difference in /me or the members: the counts and
presence move all the time, so nearly every switch would be drawn twice.
Keeping until the next read without a time limit: a membership changed
by someone else would stand until something else read /me.

## A tab's presence for the mail hold: a timer a minute after its last call, only against a hub

**Id:** 4c11cdf5-5f3f-4e9a-a6cd-cba0496e5aa9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.4 (`POST /me/presence`), §18.5; the hub's decision in hub/context/notifications.md (59e31f20-6e15-4827-866d-ec17444e7efb); web/js/presence.js, web/js/app.js
**Revisit when:** the dashboard gets a live connection that every tab holds, or the hub's two minutes or ten calls a minute change, or `localStorage` is replaced by a shared store for such state

`js/presence.js` sends `POST /me/presence` from a human's dashboard while the tab is visible and
had pointer, key, wheel, scroll or focus input within ten minutes: at once when it starts or
becomes present again, then a minute after its last call. It starts after `/me` for a human
whose account does not wait for approval, and only in API mode (`start` decides); a sign-out and
an ended session stop it. Its call is no write for the page-switch cache (f71932e2): `M.onWrite`
is not told. A hidden or idle tab sends nothing: a hidden one drops its timer at once, an idle
one at its next tick. The time of the last call is kept in `localStorage`
(`maity-presence-sent`, removed on stop), so the session's tabs and page loads in this browser
share the minute: a tab whose session called within it, from this tab, another or an earlier
load, waits for that minute instead of calling again. That is best effort, not a lock: two tabs
that read the time at the same moment both call, each still at most once a minute, and the hub
writes once. A kept time later than now (the clock was set back since) counts as no call: kept,
it would hold every tab of the session silent until the clock caught up with it.

**Reason:** the hub counts a session present for two minutes after a write and writes at most
once a minute, so a call a minute after the last lands while the last write's two minutes still
run, unless the timer is held back by most of a minute (§18.5 counts 1 to 2 minutes after the
last call); a fixed 60-second interval started at load would not, after a hidden spell, keep
that distance to the last call. Waiting out the minute keeps tabs, reloads and a tab switched
back and forth from spending the ten calls a minute the hub allows (§1.7): the first version
counted per tab, and the browser e2e, which loads several pages a minute in one session, got
`429` on the call (#1678, CI run of 2026-11-11). The hub would write nothing for those calls
anyway. Fixture mode has no hub that holds mail.

**Rejected alternative:** the dashboard's 60-second `/me` read as the signal: it runs while the
tab is visible whether or not anyone uses it, and it writes `last_seen_at` (§2.4), which
presence must not. `setInterval` like the other refresh rounds: see Reason. A last call kept per
tab only: see Reason. Sending only while `hold_while_online` is on: the tab would read the
settings first, and with the switch off the hub holds nothing anyway.

## An open page learns of a new deploy from a header on every answer and offers a reload, never forcing one

**Id:** d499ba75-c622-45da-842b-a897fae5fbd0
**Type:** decision
**Status:** superseded
**Superseded by:** 9d7aee6c-ba64-49e8-96e8-b5fe51521d55
**Evidence:** confirmed
**Source:** the card tsk-y19gcsk731aa (from tsk-7jhpzrvsnzm3: a fix already live did not reach a project owner whose tab still ran the old JavaScript); the design proposal on the card and the maintainer's approval of it, 2026-11-16 (req-t44nh4e278ee); docs/api.md §1.1 `Maity-Web-Version` and §16.11
**See:** refresh.md#a-hidden-tab-reads-nothing-on-its-intervals-me-every-60-seconds-events-every-15 — 6cb02c3d-063d-473b-b86b-8f8324c11f14 — as of 2026-11-16
**Revisit when:** the dashboard gets a reading that keeps a connection open (a stream), or a reload is reported to have lost a reader's input

The hub sends the dashboard's version on every `/api/v1/` answer as
`Maity-Web-Version`, and the shell carries the same value as a meta
element. The value changes only when a file of the dashboard changes,
so a hub release that leaves the dashboard as it was asks no one to
reload. `js/api.js` compares the header of each answer with the page's
own value, in the same place where it reads `Maity-Server-Time`. When
they differ, the page shows a quiet band offering a reload and a "Later"
that hides it for that version in this tab. The page never reloads by
itself, and an input that nothing keeps over a reload asks before the
page is left.

**Reason:** a tab that stays open after a deploy keeps running the old
JavaScript until it is reloaded, so a fix that is already live can miss
the person it was for. The check costs no request: the page reads `/me`
every 60 seconds while it is shown, and a tab shown again reads within 5
seconds (6cb02c3d). Tying the value to the dashboard's files and not to
the hub's version keeps the band away after a release that did not
touch them. Offering instead of forcing keeps what a reader is typing.

**Rejected alternatives:**
- A `/version` route read on a timer of its own: requests that the
  answers the page already reads make unnecessary, and one more interval
  for a hidden tab to skip.
- The hub's `version` from `GET /health`: it also changes with a
  release that leaves the dashboard as it was, and the band would ask
  for a reload that brings nothing.
- A service worker that notices the new files: it would need a worker
  script for the page, and it takes on caching that the hub's
  `Cache-Control` and `?v=` already settle (§16.11).

## A reload after a deploy asks first by a simple rule: a text field typed into that still holds text, or a chat draft

**Id:** 9d7aee6c-ba64-49e8-96e8-b5fe51521d55
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-y19gcsk731aa and its approved design (req-t44nh4e278ee, 2026-11-16); the review of #1900, in which each round of tracking unsent input completely found new gaps across the dashboard; the lead's call to keep the rule simple and its wording, 2026-11-16; docs/api.md §1.1 `Maity-Web-Version` and §16.11
**See:** refresh.md#a-hidden-tab-reads-nothing-on-its-intervals-me-every-60-seconds-events-every-15 — 6cb02c3d-063d-473b-b86b-8f8324c11f14 — as of 2026-11-16
**Revisit when:** the dashboard gets a reading that keeps a connection open (a stream), or a reload is reported to have lost input that mattered

The hub sends the dashboard's version on every `/api/v1/` answer as
`Maity-Web-Version`, and the shell carries the same value as a meta
element. The value changes only when a file of the dashboard changes.
`js/api.js` compares the header of each answer with the page's own
value. When they differ, a quiet band offers a reload, and "Later"
hides it for each version it was chosen for. The page never reloads by
itself.

Before the reload the person clicked, the page asks "You have unsent
input. Reload anyway?" when any text field (an input, a textarea, a
contenteditable), in a form or not, that the person typed into (a
trusted `input` event) still holds text, or when a chat draft that is
not blank is kept (`js/chat.js` names its drafts through `holds`).
This is a simple rule, not a complete one. It asks in some cases where
nothing would be lost (a form closed or cancelled with its text still in
place, a setting saved that stays in its field): an extra question
costs a click. It misses some cases (a field a redraw replaced with
the text carried over, a field the page filled in that the person
cleared, a choice in a select or a box): the reload is still one the
person chose themselves.

**Reason:** a tab that stays open after a deploy keeps running the old
JavaScript until it is reloaded, so a fix that is already live can miss
the person it was for. The check costs no request: the page reads `/me`
every 60 seconds while it is shown, and a tab shown again reads within 5
seconds (6cb02c3d). Tying the value to the dashboard's files and not to
the hub's version keeps the band away after a release that did not
touch them. Offering instead of forcing keeps what a person is typing,
and the question before the reload catches the common case, typed text.

**Rejected alternatives:**
- A `/version` route read on a timer of its own: requests that the
  answers the page already reads make unnecessary, and one more interval
  for a hidden tab to skip.
- The hub's `version` from `GET /health`: it also changes with a
  release that leaves the dashboard as it was, and the band would ask
  for a reload that brings nothing.
- A service worker that notices the new files: it would need a worker
  script for the page, and it takes on caching that the hub's
  `Cache-Control` and `?v=` already settle (§16.11).
- A field's value against its `defaultValue`, or against the one noted
  at its first focus: values a form sets itself counted as typed, and
  an asynchronous sending reset or kept the mark at the wrong moment
  (#1900, review).
- Complete per-view tracking, every page naming what it keeps
  (drafts, edits by row, editors drawn anew): rejected, too wide for
  the benefit; each round of review found more places, and the
  reload is a click the person makes on purpose.

## The banners' reads start before the page's view, and the sign-in banner reads the ended sessions only for an approval it cannot trace

**Id:** 6c656522-4e27-4f29-9854-4edae2d3548f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the cards tsk-qw08c8ds214g (the board's serial chain) and tsk-g776fdyg6ekc (the ended sessions on every page), from the page-load measurement under tsk-a5pxwgkgr73e (nte-6t6wyf3dna2d, nte-jkgy6vtpvgst); the lead's go for every page, 2026-11-20; docs/api.md §2.6.5 (`GET /auth/sessions`, `?ended=true`, `approved_by`)
**See:** refresh.md#the-bell-pins-security-alerts-but-no-sign-in-the-notifications-page-lists-the-current-sessions-read-again-when-sessions_rev-moves — 09f74f56-7c6c-4d94-a499-ef804b022f3a — as of 2026-11-20
**Revisit when:** a banner needs something from the page's view before it can read, the hub says in the active list whether an approver's chain is still live, or ops' rerun on the maintainer's machine shows no gain

The page's `render()` starts the two banners' reads (the sign-in banner's sessions,
`js/sessions.js` `bannerSessions`, and the factor banner's `GET /auth/second-factor`,
`js/factor-banner.js` `warm`) right after the boot and before the view runs. The banners
are still drawn after the view, from those reads. The factor banner keeps its rules: no
read while "Later" holds for this session, and none ahead of Security, which reads afresh
anyway. A `sessions_rev` that moved while the view ran makes the sign-in banner read its
sessions again rather than draw from the earlier read.

The sign-in banner reads `GET /auth/sessions`, the active sessions. It reads the ended
ones too (`?ended=true`) only when an active session's `approved_by` names a session that
is not among them. That is the one case in which an ended session shows in the banner: an
ended mail sign-in stays up while a session it approved, directly or through ended ones in
between, is still active. Every other ended session leaves the banner as it is. The
Security → Sessions list, the bell's pinned alerts and the Notifications page keep reading
the ended ones where they show or judge them.

The cost of the fallback: while an active session's approver has ended (at most 30
days: the approved session itself lives no longer, `SESSION_ABSOLUTE` in
`hub/src/maity_hub/auth/caller.py`), every build of the sign-in banner makes two calls
instead of one, on every page and on each of its 60-second rebuilds. A render superseded
while its view runs has already read the active sessions; the read is dropped unused.

**Reason:** the board's reads took about 1.2 s cold, and both banners' reads waited
for all of them, though they depend on nothing the page reads. They were half of the
board's fourth wave. The ended sessions are 16–18 kB on every page for a banner that
needs them only for that one chain. The fallback keeps the banner exactly as it was, the
chain case included.

**Rejected alternatives:**
- Starting the reads only on the board: `render()` is shared, the reads and their count
  stay the same, and every page gains (the lead chose every page).
- Dropping `?ended=true` from the banner altogether: an ended mail sign-in whose approved
  session is still active would lose its banner, which §2.6.5 keeps.
- Making the banners' reads part of `/bootstrap`: a contract change, which is not in
  these cards.

## The team views keep a read for one drawing, and the write that changes it drops it

**Id:** eb167a08-2394-45a6-856d-491c7f133725
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-2f0xe9mgft0c (finding 26 of the web clean-up audit, tsk-3jt5w07yskb6: repeated reads on the team and agents views; its risk, stale data after a save), 2026-12-05, and the review of its PR (a failed read kept, a project context not dropped), 2026-12-05; web/js/agents-page.js, web/js/invitations.js, web/js/app.js `M.membersOnce`/`M.membersAgain`
**See:** refresh.md#a-page-switch-draws-from-the-session-me-and-project-it-kept-and-reads-them-again-behind-the-view — f71932e2-191d-492b-aef9-02a274a8855c — as of 2026-12-05
**Revisit when:** one of these views gains a write that does not go through the path named here, an event feed on /agents or /invite, or the dashboard gains a shared request cache

Four reads are kept for one drawing of a view and dropped by the write that changes them:

- **/agents, the members of each project** (`M.membersOnce`): the list's draw reads them, and a
  row opened takes them from there instead of reading them again. Every later draw follows a
  save, a deletion, a profile made or a join, and reads them anew (`M.membersAgain`); a
  revocation's recount does the same, and a join made or withdrawn makes the next join panel in
  that project read them anew. A read that fails is not kept. Each project's context that the
  open rows' instances are drawn in is kept with them and dropped by the same writes (a later
  draw, a recount), or a renamed agent would keep its old handle there and an agent joined since
  would show as a bare id; a context that could not be read is not kept either.
- **A project's Agents page, the other projects' members**: read once for the page. A save
  there reads this project's members only; it cannot change another project's rows.
- **/agents/placements, `GET /runners`**: read once for all sections. Nothing on the tab
  writes runners; its actions write placements, which each section reads again.
- **/invite, each project's context and its two panels** (with the form, a list only):
  choosing a project again draws them from there. A create or a revoke in one panel drops every
  other panel kept for the project (`changed` names the writing panel; a form dropped since may
  be the writer, and the form kept in its place then shows an old list). A panel whose invitations read failed (at first, or after a create or
  a revoke) says so and is not kept: the panel catches that failure to show it, so it tells the
  page (`failed`), which drops that panel only, never a newer one made since; choosing the
  project again reads anew, as it did before the panels were kept. The same holds for a form
  whose project roles could not be read (`M.trust.projectRoles` keeps no failed read: the
  pickers keep the built-in roles, the next ask reads again). A write may answer after another
  project was chosen: the project's revision moves, and where the writing panel is not what the
  page shows or is drawing for that project, the page draws again, so a create shows in the list
  and a revoke in the form; a panel a draw waited for while the revision moved is not shown.
  The one-time link of a create (§3.4) is the exception to "drawn again shows it": the list
  never shows it. Every form hands its links to the page (`issued`), which keeps them per
  project, in the page's closure only, until the page is left; the project's form the page shows
  holds all of them, one block with its own copy control per link (`M.invite.showIssued`), and
  a form drawn again shows them again. A revoke of an invitation drops its link. Otherwise a
  create from a form whose list read failed, answering after the project was chosen away and
  back, rendered the only copy of the link into a form no longer in the page (review of PR
  #2433, round 3); and with two creates out at once (one from that form, one from the form
  made in its place) one link was lost, because a single slot per project kept only the last,
  the form showed one link at a time, and a link shown in place vanished when the other
  create's write dropped and redrew that form (round 4). Making creates wait for each other
  across a project's forms was the alternative; keeping every link is what the creator needs.
  The person may type in the form while a create is out (round 5). So the project's form the
  page shows is not dropped by another panel's write: it stays and reads its list again in place
  (`M.invite.relist`), and a draw the page makes by itself puts the focus back into the same form
  it took out. The answer clears a field only while it still holds what was sent, and it moves
  the focus to the link only from the sending button or from nowhere (the body, or a control a
  redraw took away); focus put elsewhere, into the note being typed say, stays. Dropping and
  redrawing that form cleared the note typed in it and threw the focus to the link's heading.
  Kept in place, the form can have two reads of its list out at once (its own after its create or
  revoke, and the page's read again), so only its newest read draws or reports a failure (round
  6): an older answer settling last put back a list without the newer invitation, or a failure
  over a good list that then dropped the sound form. A write settling after the page was left
  reads no list again for the page and focuses nothing out of the page.

**Reason:** each of these was read again for every row opened, every section, every save or
every choice, with nothing new to show. A cache that the writes on the same page drop, and
that the next drawing does not inherit, keeps each view as fresh after one's own save as
before. A change made elsewhere (another tab, another person) shows when the view is drawn
again, as it did for the reads that were already kept per drawing.

**Rejected alternatives:**
- Dropping the kept reads on any write of the tab (`M.onWrite`, as the page-switch cache
  does): `M.membersOnce` also serves the inbox, the Lead button and Chat access, whose behaviour
  after their own writes would change with it; and a placement's Stop would drop the runners
  that no placement write changes. Naming the write per cache keeps each rule visible where
  the cache is.
- Keeping nothing (the state before): the repeated reads finding 26 counted.

## One helper keeps the page-switch reads and the shared reads, each under its own terms; the two banners' reads stay outside it

**Id:** 330ef007-03d2-4adf-968b-bc7ac2b22c67
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-1tycam88t3j4 (audit round 4, tsk-hgnbapyw7hnh: one rule implemented several ways; its proposal, one helper for all four kept reads), 2026-12-07; web/js/app.js `keepRead`/`takeable`, `startBannerReads`/`renderBanner`; web/js/factor-banner.js
**See:** refresh.md#a-page-switch-draws-from-the-session-me-and-project-it-kept-and-reads-them-again-behind-the-view — f71932e2-191d-492b-aef9-02a274a8855c — as of 2026-12-07
**See:** shell.md#the-notifications-head-starts-beside-bootstrap-quiet-until-the-session-is-known-a-drawing-led-on-at-once-takes-the-same-head — 19a7d2b5-22af-4a7e-8592-b4446081e9cd — as of 2026-12-07
**See:** refresh.md#the-banners-reads-start-before-the-pages-view-and-the-sign-in-banner-reads-the-ended-sessions-only-for-an-approval-it-cannot-trace — 6c656522-4e27-4f29-9854-4edae2d3548f — as of 2026-12-07
**Revisit when:** another early or kept read is added to the shell, a banner's read gains an age, write-counter or epoch term, or the factor banner's read is tied to the session

What a drawing keeps for a later one in `web/js/app.js` is one record built by `keepRead` and
judged by `takeable`: this tab's write counter and the session's epoch as they stood when it
was kept, an age against the record's own `ttl`, and, where asked for, the session and member
the standing drawing drew for. Two uses share it and keep their own terms: the page-switch
cache (`kept`: 60 s from the moment it was kept, no session-and-member term) and the shared
reads (the notifications head and a view's read started ahead: 2 s from the answer, with no
age while in flight, never taken once failed, bound to the session and member).

The sign-in banner's early sessions read and the factor banner's kept read are not built by it.

**Reason:** the two uses that share the helper already tested the same kind of terms (a write
counter, the epoch, an age) in two places with two spellings; one rule makes a term added to
one visible for the other. The two banners' reads differ in kind, so putting them under
`takeable` would change what the page does:

- The sign-in banner's early read stands on `sessions_rev` alone. It has no age, write or
  epoch term, and a failed early read is handed on to the banner as it is; `takeable`
  refuses a failed read, so the banner would read a second time.
- The factor banner's read is dropped only by a write whose path moves the second factor, not
  by any write of the tab; its minute is counted on the hub's clock from when the read was
  asked, not from its answer; and a new session epoch does not drop it.

The card asked for no change in behaviour (the same requests, the same moment of reuse or
refetch), which decided between the two.

**Rejected alternatives:**
- One helper for all four, as the card proposed, with every term optional (age or none,
  write counter or write path, epoch or none, failed taken or not): each call would switch
  most of it off, and the helper would state no rule any more, only four sets of flags.
- Unifying the terms themselves (one window, any write drops everything): a banner read more
  often, and a change of when each read is reused. Each of the terms was set with its own
  reason in the entries cited above.
- Leaving the two records and their two tests as they were: the state the audit named.

Not looked into here: the factor banner's kept read has no term for the session or member.
Whether a sign-out and a sign-in as another person within its minute can draw from the
earlier read is unknown.
