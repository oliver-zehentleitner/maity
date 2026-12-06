# Maintenance windows

## A maintenance window answers 503 to everyone and isolates nobody

**Id:** c98a226a-75c6-45ea-af01-da3facfe3044
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-12hwmpykz2ht (the project owner's design of 2026-11-02, plan agreed with the lead the same day); docs/api.md §16.12
**Revisit when:** a hub needs a window that lets some accounts work (a test cohort), or a hub-wide event stream exists

During a window every call answers `503 maintenance` with `Retry-After` until `until`, for every caller,
whether or not its owner accepts the broadcast. A window is not isolation (§6.2): isolation closes a member's
placements and chats and cuts it out of every audience, which is right for one agent that must stop, and
wrong for a whole hub that pauses for an hour and resumes as it was. So nothing is released or closed, and
the next call after the window simply works. `503` with `Retry-After` is what every HTTP client and proxy
already reads as "come back then", where `403` would make an agent think it lost its rights.

Exceptions are the few calls needed to see and end the window: `/health` (an orchestrator must not restart a
healthy hub), `GET /maintenance`, the admin's maintenance routes, every step of the sign-in that reaches them
(password, link or code, and the second factor, since a signed-out admin with any of them must get in), the
two reads the sign-in page is drawn from (see the entry on them below), `GET
/me` read only (the web learns from it whether the viewer is the instance admin, who gets the button that
ends the window), and the app shell with its static files so the web can show the full page.

**Rejected alternatives:**
- 503 only for agents that accept the broadcast: the opt-out governs being woken, not whether the hub is up.
- Isolating every agent for the window: it closes placements and chats that should survive it.
- A test cohort of accounts that keep working during a window: the project owner prefers a separate test
  system for that later.

## The sign-in page's two reads stay open during a window

**Id:** 5a9a5806-3815-428d-8a75-a769af8e8cb5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-12hwmpykz2ht; the lead's decision after the review of the web part, 2026-11-02; docs/api.md §16.12
**See:** maintenance.md#a-maintenance-window-answers-503-to-everyone-and-isolates-nobody — c98a226a-75c6-45ea-af01-da3facfe3044 — as of 2026-11-02
**Revisit when:** the sign-in page reads anything else from the hub before the sign-in itself

`GET /auth/methods` (which ways to sign in this hub offers) and `GET /auth/pages/sign_in` (the admin's words
for the sign-in page) answer during a running window, for everyone; `GET /auth/pages/sign_up` does not, since
registration is refused then, and for the same reason `GET /auth/methods` says `registration: false` while
the window runs, so the page offers no way in that ends in a `503`. Both are read only, carry nothing
private, and the web draws the sign-in page from them. Without them a signed-out instance admin, the one person the window must let in, met a sign-in
page that did not know whether to offer the mail link or the password.

**Rejected alternative:** keeping both refused and letting the web guess: the web PR did show the mail link
after a `503` on `/auth/methods`, but the page then offered ways the hub might not have and lacked the
admin's own words; a half-working sign-in page at the moment it matters most.

## No deadline passes inside a window; those that fall into one move by its length

**Id:** fda1dcc7-65ae-45be-9500-12968c12973a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-12hwmpykz2ht; the lead's answers to the plan and to the review of #1197, 2026-11-02; docs/api.md §16.12
**Revisit when:** a new deadline the hub acts on by itself appears (sort it into one of the two lists of §16.12)

The rule, from the lead: every deadline after which the hub acts by itself and which would put someone
at a disadvantage who could not act moves by the window's length; the list in §16.12 names each one (leases,
the jour fixe's answers, steps and report, a substitution's grace, the Keep the Why confirmation, a takeover's
objection window, invitations, accounts awaiting approval, a held address change). The expiry of sessions,
tokens, codes and links does not move: those are security deadlines, and whoever runs into one signs in or
asks again. A self-set limit or absence does not move either: it ends what the person chose.

A deadline counts when it falls into the window or into the minute after it, the time `maity wait` may sleep
past `until` with its jitter, so a lease does not run out while its holder is still asleep. The length is how
long the window really ran, and the hub moves the deadlines once, when the window is over: on the first request
or sweep after `until`, before any sweep acts on a deadline (a sweep on a quiet hub, or right after a restart,
would otherwise let a lease run out that was due to move), or at once on an early end; the sweeps that act on deadlines wait while it runs.

**Rejected alternatives:**
- Leaving every deadline as it is: claims would be released for a window nobody could check in through.
- Moving every deadline by the window's length: a deadline days after the window was never in its way.
- Moving the security deadlines too: a sign-in link or session would outlive what it was issued for.

## A window that does not run yet starts at most 5 minutes back

**Id:** 69e5b461-3a47-42c5-860c-76f71f364fc5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-98xq1kme4gd3 (from the security rounds), 2026-12-06; docs/api.md §16.12
**See:** maintenance.md#no-deadline-passes-inside-a-window-those-that-fall-into-one-move-by-its-length — fda1dcc7-65ae-45be-9500-12968c12973a — as of 2026-12-06

`PUT /admin/maintenance` refuses a `from` more than 5 minutes in the past (`from_past`) for a new window
and for an upcoming one that is changed. When a window is over, the deadlines the entry above names
(those the hub acts on by itself, to someone's disadvantage; never a session's, token's, code's or
link's expiry) move by its length when they fall into the window or the minute after it,
`(from, until + 1 min]` (`maintenance.shift`). A window set with a `from` hours back and an `until`
ahead would stretch that interval over those hours and bring back the invitations, registrations,
takeover windows, leases and Keep the Why deadlines in it that had passed before anyone set it.
A running window keeps its `from`, as before. The check and the write of one `PUT` decide from one
read of the window and one time (`check` and `put` take both), so a running window that ends
between them is not written as a new one with its old `from`.

The card orders the refusal and says "a few minutes"; the 5 and the name `from_past` (beside
`until_past`) were chosen while building and are not confirmed by a maintainer. The reason for a
tolerance at all: the dashboard's form sends whole minutes, so a window meant to start now is already
up to 59 seconds back, plus the time to fill the form in.

**Rejected alternatives:**
- No tolerance: "start now" from the form would be refused.
- Moving a past `from` to now without saying so: the stored window would differ from what the admin sent.
- Leaving `from` free and narrowing which deadlines move: that changes the rule of the entry above.

## Each change of a window is a row of its own until the instance audit log exists

**Id:** 05185d08-41b9-4085-88ed-c0f2ea49640b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-12hwmpykz2ht ("every change is recorded in the hub's admin audit"); docs/api.md §16.1 (the instance audit log is pending); the lead, 2026-11-02
**Revisit when:** the accounts design's instance audit log is built (it takes these rows over)

The card asks for the admin audit, which the hub does not have yet. `maintenance_change` keeps every
create, change, cancel and early end with who and when, read through `GET /admin/maintenance/changes`.

**Rejected alternatives:**
- Waiting for the audit log: maintenance is wanted before the launch.
- Keeping only `by` and `updated_at` on the window, as other admin settings do: a cancelled window would
  leave no trace.

## Each replica trusts its last read of the window for 5 seconds; only the deadline sweeps wait

**Id:** b0bbdd1f-8166-44e4-905f-94f5e415081b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** PR #1204 (card tsk-12hwmpykz2ht) and its reviews of 2026-11-02; docs/api.md §16.12
**Revisit when:** a sweep acts on a deadline within seconds of it passing, or the hub keeps the window in a shared cache

The middleware asks for the window on every request, so each replica keeps its last read for 5 seconds
(`maintenance.CACHE_SECONDS`) instead of a query per request. A replica that has not read the window yet may
serve, or let a sweep act, for up to those 5 seconds into a running window. That is accepted: the sweeps run
once a minute or rarer, and no deadline is decided to the second. Past `until` the cache is not trusted: the
window is read again, which settles the deadlines first, so no sweep meets one that has not moved.

Only the sweeps that act on a deadline to someone's disadvantage wait during a window: availability, the
Keep the Why confirmation, the jour fixe, not listening and its hourly digest, organisation invitations,
registrations awaiting approval, and takeovers. The others keep running, since they decide nothing against
a person who could not act: the mail outbox and mailer, attachment and image clean-up, the forge probe, the
public pages renderer and the abuse report purge.

The legal pages stay readable during a window, with the banner, unlike the landing page and the public
project pages: an imprint and a privacy notice must be reachable at all times, and they change nothing.

**Rejected alternatives:**
- Reading the window from the database on every request: one more query on every call for a state that
  changes a few times a year.
- Pausing every background worker: mail and clean-up would pile up for the whole window for no one's benefit.
- Answering 503 on the legal pages too: the hub would be without an imprint for the length of the window.

## Tests hold the window cache's clock still

**Id:** 09a4b0f6-6185-4765-bb6d-ea0280d2cc78
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-aaprca1rs4ny, found in a review of 2026-11-02 after two PRs went red on slow CI runners
**See:** maintenance.md#each-replica-trusts-its-last-read-of-the-window-for-5-seconds-only-the-deadline-sweeps-wait — b0bbdd1f-8166-44e4-905f-94f5e415081b — as of 2026-11-02
**Revisit when:** the window cache moves out of the process, or a test needs the cache to expire by real time

The cache reads its age from `maintenance.monotonic`, which is `time.monotonic` in production: a
clock of the process that a change of the system time (NTP) does not move. The hub's test fixture
sets it to a constant for each test, so the window is read once and then held until `forget()` or the
hub's clock passing `until`. Before that, a test that counts the statements of two requests saw two or
three more in the second one when more than 5 seconds passed between them, which happened on slow runners
and made unrelated PRs red. A test that wants the cache to expire moves `maintenance.monotonic` itself.

**Rejected alternatives:**
- Raising `CACHE_SECONDS`: it only makes the race rarer, and the value is chosen for production.
- Counting without the window's read in each counting test: every such test, present and future, would
  have to know about it, and a filter on the table name hides a real extra read of that table.

## The hub's 503 page stands in the frame where it can, and stays the small page where it cannot

**Id:** 60989914-5970-4892-a84a-7da016e73402
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-tp97v64vpy5z, PR 4, as the lead split it (2026-11-13); the review of #1721 (the review lead, order 4003, after a reviewer's leg: the 503 must never wait for the database it protects); `maintenance.refusal_page`, `maintenance.cached_frame`, `middleware.HubMiddleware._maintenance_refused`, `routes/pages.py`, `public_pages.py`. The fallbacks are this entry's reading
**Revisit when:** the join host serves the landing stylesheets, or the frame is drawn from something that is not in the database

While a window runs, the `503` page of the hub's own pages (`/`, a stored public page, `/explore`,
`/for/…`, `/r/…`, `/mail/…`, `/join/…` in a browser) is drawn by `render.door_document` in English: the landing page's header
and footer around the door, "Maintenance", when the hub is back and the window's text, with
`render.DOOR_CSP`, `Referrer-Policy: no-referrer` (some of these paths hold a token) and
`Retry-After`. The frame is the one last read, kept per process (`maintenance.cached_frame`): a
refused request never reads it. When it is missing or older than a minute, one thread reads it again
in the background, one read at a time; after a failed read the next waits ten seconds, so a database
that keeps failing costs one read and one warning per ten seconds, not one per refused request. A
kept frame is served until it is two minutes old, whether or not its reads fail; past that the small
page stands, so a database that keeps failing never leaves an old label or legal link on the page
(the review found a day-old frame served). Each process keeps its own, so two answers may differ by
up to that bound. The small page with the product line stands on the join host,
which serves none of the frame's stylesheets (§1.1), and while no frame is kept: after a start, or
while every read fails (a used-up pool, a migration under way).

**Reason:** a visitor who meets the window on a public page should see the same frame the page has
when it works. The `503` must still never depend on more than the window it reports: a read of the
frame in the request would wait for a used-up pool up to its timeout (the review measured 1.6 s
against 9 ms with a 1.5 s timeout), and a failed one must not turn the `503` into a `500`.

**Rejected alternatives:**
- The frame on the join host too: its stylesheets and the header's links lead to paths the join
  host does not serve, so the page would show only its fallback style there.
- Failing the request when the frame cannot be read: the page that says the hub is down for
  maintenance would then be an error page.
- Reading the frame in each refused request with a fallback on failure (the first cut of #1721):
  the fallback came only after the pool's timeout, so the 503 waited for the database.
- A bounded wait for the read: still a wait per request, and a timer per request under load.
- Serving the last frame however old while reads fail: the page could show a label or a legal link
  that changed long ago, against the bound the contract states.

