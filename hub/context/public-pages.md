# Public pages

How the hub stores and serves the pages a search engine can read (`docs/api.md` §16.9).

## A public page is a row of `public_page`, served by the app shell's route

**Id:** 1e42dae2-4d67-4f1d-80b7-b2bb4aecfc3b
**Type:** decision
**Status:** superseded
**Superseded by:** 70c80e4f-bf45-430d-beb2-7abbab2c8e4c
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 and §16.11; the coordinator's answer of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5 (the stored page is a row in the database)
**Revisit when:** the pages grow so large or so many that a row per page is the wrong place, or a page has to be served from the join host

`public_page` holds one row per address: the HTML as it is served, its ETag, a digest of the inputs it
was made from and when they last changed. A page that stops being public is a deleted row
(`public_pages.remove`, `clear`), in the transaction that changed the input, so the next request already
gets the app shell. `ShellRoute` asks `public_pages.answer` before it serves the shell for a `GET` or a
`HEAD` that is no hub path: a stored page for a request without a live session or with `?as=public`,
else the shell. While `MAITY_PUBLIC_PAGES` is off, nothing is looked up. The page answers `Cache-Control:
public, max-age=60`, its ETag (`304` on a match), the CSP of the static pages and `Vary: Cookie`, never
a cookie; the shell of the same addresses carries `Vary: Cookie` too. The middleware lets a non-hub path
choose public caching while pages are on, and only the page's answer asks for it (the shell stays
`no-cache`). The page's rate limit is its own budget per source address, of the badge's size, taken
only when a page is served. The join host sends a page's address on to the same path on the public host.

**Reason:** one row per page makes taking a page off one `DELETE` in the same transaction, and every
replica of the hub serves the same page; the route that already answers every other address is the one
place where "page or shell" can be decided without a second catch-all.

**Rejected alternatives:**
- Files on disk: deleting a file is not part of the database transaction that changed the input, so a
  page could outlive it, and replicas would need a shared volume.
- A router of its own with `/{path:path}`: registered before the `/assets` mount it would shadow the
  dashboard's files, and after the shell route it would never match.
- Rendering at request time: the contract stores the page and renders it again on change or on an
  interval, so the cost of a crawler stays one read.
- Sharing the badge's budget: the contract gives the pages the badge's size, and one visitor's pages
  and badges would then spend the same budget.

## A page is rendered again in the transaction that changed its input, by a registry of kinds

**Id:** b7a13a49-7c56-49d6-bc18-4622b21d0077
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("How the pages are made", "Removing something is never left to the interval"); the plan of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5
**Revisit when:** a page kind needs inputs no write path can name, or the renders of one transaction become too slow to run inside it

Its Revisit-when condition fired (the renders became too slow to run inside the writer's transaction):
narrowed by deafb243-f385-4108-8de4-81fc8f9a7872, only the removal stays in the writer's transaction and the
render follows the commit.

Each kind of page (a person, a project and its views, an agent, an organisation) registers how to render the
pages of one target and which targets exist (`public_pages.Kind`). The write paths that change an input call
`public_pages.touch(conn, kind, target_id)` in their own transaction. `touch` renders the target again at once
when the change takes anything off a page (`removal`, the default) under either mode, and under `on_change`
every change does; under `interval` a new entry or a count (`removal=False`) waits for the next run. Where
and when that render runs, and the time limits on it, are entry deafb243 below. A
render that finds the inputs' digest unchanged leaves the row alone, so the ETag and the sitemap's `lastmod`
move with the inputs and not with the safety net. A render that fails takes the target's pages off (in a
savepoint, so the writer's own transaction goes on) instead of leaving a stale page. At start the hub renders
all again before it serves any, taking up no further target after its startup budget (deafb243); a worker
repeats `render_all` every `MAITY_PUBLIC_PAGES_INTERVAL_HOURS`. The settings `touch` reads are set once at startup
(`public_pages.configure`), because the write paths do not carry them. The sitemap lists the stored rows
with their `lastmod` and becomes an index with `/sitemap-<n>.xml` parts above 50,000 URLs or 50 MB;
`robots.txt` closes every reserved first segment of §16.11 (as `/word/` and `/word`, so that a handle
`word-x` stays open, the legal pages too) while pages are on, and names the sitemap only while it lists a URL;
the parts of a sitemap are cached like it and are not served on the join host.

**Reason:** the contract wants the removal in the transaction that changed the input, which only the writer
can give; a registry keeps each kind's rendering next to its inputs and gives the writers one call to make.

**Rejected alternatives:**
- Rendering only by the interval worker: a page that has to go would outlive its input for hours.
- Rendering on request and caching: the contract stores the page, and the first crawler after a change
  would pay for the render.
- Each write path rendering its own pages: the same decision about `on_change`, `interval` and failure in
  twenty places.
- Touching with the settings passed through every call: the writers (a profile, a card, a membership) have
  no reason to know the hub's settings.

## A touched page is taken off in the writer's transaction and rendered after its commit; one render has a time limit, and a start takes up no target after its budget

**Id:** deafb243-f385-4108-8de4-81fc8f9a7872
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-qzvb0c0abm3a (hardening asked for by the maintainer, 2026-11-04; the maintainer's yes to rendering outside the write transaction and to "page off" at a start the same day); the lead's answers on the card's plan (2026-11-04: dependents off with the target, 30 s and 2 s as settings, the contract sentence in the same change); `docs/api.md` §16.9; `public_pages.touch`, `_render_after_commit`, `refresh`, `render_all`, `startup`, `Worker._run`, `_unrendered`; `events.scratch`, `events.on_commit`; the review of #1364 (several workers per pod, a removal racing a render on PostgreSQL)
**See:** public-pages.md#a-page-is-rendered-again-in-the-transaction-that-changed-its-input-by-a-registry-of-kinds — b7a13a49-7c56-49d6-bc18-4622b21d0077 — as of 2026-11-04
**See:** public-pages.md#a-card-event-renders-only-the-projects-own-page-and-only-when-it-may-take-a-ticker-item-off — 721bcdfa-9464-4b57-b885-a1455f5adbb8 — as of 2026-11-04
**Revisit when:** a writer needs its page rendered before its answer returns, a render needs the writer's uncommitted state, or one target's render legitimately takes longer than `MAITY_PUBLIC_PAGES_RENDER_SECONDS`

Inside an `events.transaction`, `touch` no longer renders. A change that takes anything off a page deletes the
pages of the target and of its dependents in the writer's transaction, so nothing removed is served for a
moment, and every touched target is queued in the transaction's `events.scratch`, each once. After the commit,
`events.on_commit` renders each in a transaction of its own, in the same request, so the page is back when the
answer arrives. A write that rolls back renders nothing, and its deletions roll back with it. A `touch` from a
plain `engine.begin()` (no `on_commit` there) renders in that transaction as before. `refresh` treats a render of
one target that takes longer than `MAITY_PUBLIC_PAGES_RENDER_SECONDS` (default 2) as a failed one: logged, the
pages deleted (refined by 5fef8a4f-da8e-478a-9161-fd057d5dbf09: an overlong render is logged and stored like
any other; only a failed one is deleted). A starting process takes up no further target after `MAITY_PUBLIC_PAGES_STARTUP_SECONDS` (default
30), and the pages of the targets not reached by then are deleted. The check comes before a target's transaction
and lock, so a target taken up before the budget ends is rendered all the same: it may first wait for its lock
while another process renders it, and a running render cannot be interrupted from another thread; the render
limit judges a render only once it ends. The budget therefore does not bound the whole start: listing the
targets, those waits, the last render and the deletions come on top, and a render or a lock wait that hangs has
no bound at all. The Helm chart's startup probe waits up to 60 seconds (`deploy/helm/maity-hub/values.yaml`,
`probes.startup`); an operator sizes it from the start observed under load, with a margin. Each worker's first pass renders every target that has
no stored page, before its prepared kinds, whichever process did the start: with `MAITY_WORKERS` above 1 the
start runs in the supervisor's parent, which runs no worker and hands nothing to the spawned workers. A
removal takes the per-target lock that `refresh` takes before it deletes, the targets in one order, so a render
of the same target that is still running writes its page before the delete and not after it. On PostgreSQL the
writer waits for the renders and removals of its targets that hold or wait for that lock before it: a render as
long as it runs, a removal until its writer's transaction ends (SQLite writes one transaction at a time anyway).

**Reason:** CPython holds the interpreter lock while a render runs, and a render inside the writer's transaction
also held what that transaction holds: the project row, and on SQLite the database's one write lock, so every
other write waited for it. A start that renders every page before it serves can outlast its startup probe, and
a process killed there starts again in the same state. Deleting in the transaction keeps what §16.9 asks of a
removal; only the render, which shows the state after the change, moves after the commit.

**Rejected alternatives:**
- A queue rendered by the worker thread: the answer would come before the page, and every test and client that
  reads the page after a write would have to wait for it.
- Rendering after the commit without deleting first (721bcdfa's rejected form): a removal would stay on the
  page until the render, and a failed render would leave it there.
- Deleting only the target's own pages on a removal, not its dependents: a removed name would stay on a card
  page until that page is rendered again.
- Stopping a render that runs too long: a running render cannot be interrupted from another thread; the limit
  can only judge it once it ends.
- Keeping the targets the start skipped in the starting process's memory for its worker: with several workers
  per pod the start runs in the parent, and module state does not survive a spawn, so those pages stayed off
  until the first interval pass. Handing the list on through the environment or a file was rejected too (a
  worker the supervisor starts again would read a stale list), and so was a table (a second record of what
  the missing rows already say).
- Deleting without the per-target lock and accepting the window: on PostgreSQL a render already running when
  a removal commits wrote the removed content back until the removal's own render ended.

## A render over its time limit is logged and stored like any other; only a failed render is deleted

**Id:** 5fef8a4f-da8e-478a-9161-fd057d5dbf09
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-5xbagm60s4ds (CI flake on #2315: a project render on PostgreSQL took 2.1 s, its page was deleted and the request got the app shell); the plan on that card and the lead's go (2026-12-01: the limit raised only in the test settings, the contract sentence in the same change); the review of #2326 that found removals seen only at render time, and the lead's choice of storing the slow render (2026-12-01); `docs/api.md` §16.9; `public_pages.refresh`
**See:** public-pages.md#a-touched-page-is-taken-off-in-the-writers-transaction-and-rendered-after-its-commit-one-render-has-a-time-limit-and-a-start-takes-up-no-target-after-its-budget — deafb243-f385-4108-8de4-81fc8f9a7872 — as of 2026-12-01
**Revisit when:** the render limit has to bound something a page shows (a render that could return part of its pages, or one that runs outside the target's lock), or slow renders need to be seen elsewhere than in the log

This refines deafb243's render limit. `refresh` still judges a render against `MAITY_PUBLIC_PAGES_RENDER_SECONDS`
(default 2, unchanged), but a render over it no longer counts as a failed one: it is logged as a WARNING ("…
over the limit of 2 s; stored") and its pages are written as any render's are, a page it no longer makes
deleted, a row of an earlier `FORMAT` replaced. That holds at a start (`fresh`) as well, and for a target with no
stored page. A render that raises is still deleted until a later render succeeds. `touch` is unchanged: its
plain `engine.begin()` branch renders in place, without deleting first.

**Reason:** the render returns every page or raises, so a slow render's output is complete; it read the current
state under the target's lock (a removal waiting on that lock deletes after it, as after a fast render); and the
limit exists for the interpreter lock and the locks a render holds (deafb243), a cost that is spent once the
render has ended. Deleting or keeping frees nothing then. Deleting serves the app shell until the next touch,
snapshot or worker pass, up to six hours for a quiet project, which #2315's flake showed. At a start the slow
render is this version's render of the state now, so storing it serves nothing from an earlier state; whether a
slow start render should rather keep deleting was left to the lead to overrule.

**Rejected alternatives:**
- Keeping the last page stored within the limit (this entry's first form, in the same pull request): unsafe,
  because some removals are found only by the render and no writer touches with `removal=True` for them: a Why
  export withdrawn or a later read with fewer attention items or family members (`why_data`), a harness replaced
  or cleared (`me_session`, `removal=False`), and what ages out by the clock (the Board's closed window, the
  ticker's seven days, who is online, the 30-day statistics). The kept page went on showing them.
- Targeted fixes beside keeping (an unreadable Why treated as a takedown, the harness touched with
  `removal=True`): they miss the fewer-items case and everything that ages by the clock, and under `interval` a
  harness change would render at once each time.
- Deleting on a timeout as before: safe, but a slow runner or a busy moment takes the public page off and a
  visitor gets the app shell, the problem the card was opened for.
- Keeping only when nothing was withdrawn and no removal-like change happened: a render cannot tell; it takes a
  flag set by each renderer or a diff against the stored data per view, and any source nobody flags is kept, so
  the rule fails open.
- Raising the limit itself: a real slowdown in production would no longer be logged; the limit is raised only in the test settings
  (`hub/tests/conftest.py`), and its behaviour is tested on a clock of its own.

## A test that deletes stored pages keeps the pages worker from running

**Id:** 783a0bd6-0bcc-439c-8fcc-1ff3737ec4fa
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the review of pull request #2069, 2026-11-21 (a flaky `assert 201 == 404` in `hub/tests/test_reports_public.py`), reproduced with a late first worker pass; `public_pages.startup`, `Worker._run`, `_unrendered`
**See:** public-pages.md#a-touched-page-is-taken-off-in-the-writers-transaction-and-rendered-after-its-commit-one-render-has-a-time-limit-and-a-start-takes-up-no-target-after-its-budget — deafb243-f385-4108-8de4-81fc8f9a7872 — as of 2026-11-21

A test that deletes stored pages to model "not served" keeps the pages worker from running
(`public_pages.Worker.start` patched to a no-op before the first app is built), and builds no
pages app after the delete. Every app with pages on renders, at its start (`startup`), the
pages of the targets it takes up within `public_pages_startup_seconds`, and starts
`public_pages.Worker`, whose first pass renders every target without a stored page; either can
bring the deleted page back, the worker's pass at a moment the test does not control.

**Reason:** a first pass that runs late on a loaded runner turned a filing the test expected to
be refused into an accepted one.

**Rejected alternative:** deleting the pages again before each assertion: the worker can still
render them between the delete and the read.

## A person's page exists by their choice, and `touch` is called wherever that can change

**Id:** 833b0f1f-5dad-43c8-b7e6-a22cdaa26c9f
**Type:** decision
**Status:** superseded
**Superseded by:** 3da2d551-c8a5-420d-b777-b3be88121199
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("A person's page", "What is never served"); the review of the engine step (#723) on a process without the app
**Revisit when:** a person can be shown on the page of a project they are a member of (step 4), a second place sets `public_profile`, or a handle can be renamed (#523): the rename is one more path that must `touch` the person, or the page stays under the old handle

The kind `person` renders `/{handle}` for a human with `public_profile` on, an active account, no
suspension, not deleted and no hold of moderation on the profile (`public_people.served`); the page has the
display name, the handle and the bio as text, escaped. `PATCH /me` (a human only, an agent is `humans_only`) sets
`public_profile` and `public_bio` and touches the page in the same transaction; `public_bio` is plain text of
at most 280 characters, `plain_text.plain` with nothing kept since tsk-meba3dzxhg3z (plain-text.md)
(`control_character`, `too_long`), an empty text clears it. The account deletion also clears `public_profile` and `public_bio` (§2.9: the profile is deleted with the person), so no personal text stays in the tombstone and `targets` no longer lists the person. The paths that take a page away or bring one back call `touch` as well:
`moderation.apply` for the account it concerns (a hold, a suspension, a dismissal), `moderation.unsuspend`,
the approval of a registration, and the account deletion. A process without the app (`maity-hub account unsuspend`) calls `public_pages.configure` first, for the
reason in the entry below.

**Reason:** the page is the person's, so the one switch is theirs; every other way the page can become wrong
(an account that is suspended or gone) is a transition the hub itself makes, and each of them names the page in
its own transaction. The bio refuses control characters and bidirectional overrides and isolates because on a
public page they could reorder or hide text to make one person's words read as another's.

**Rejected alternatives:**
- Deriving `public_profile` from a project's page: a person who is in no public project would have no
  page, and the choice would not be theirs.
- Keeping the bio in the settings JSON of the account: the length and character rules are a column's job and
  the bio is read on every render.
- Rendering a person's page for any member of a public project: the contract shows members by their own
  choice only.

## Every active account has a page and an open project names its members; `public_profile` decides how much the page shows

**Id:** 3da2d551-c8a5-420d-b777-b3be88121199
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-02, relayed by the lead on card tsk-my5gvj4warte (the card's body and the lead's answers on it); for who is online, the maintainer's answer the same day (request req-jkqzzy638k10): yes in principle, but a person must be able to turn their online status off in the settings; contract `docs/api.md` §2.7.1, §6.22, §6.27, §16.9
**Revisit when:** a person needs to work in an open project without being named there, or a profile that is off should keep a visitor from its page altogether
**See:** https://github.com/oliver-zehentleitner/maity — 038e685e-62bb-4f21-be5d-ab4a58b9c444 — as of 2026-11-02

It supersedes 833b0f1f, whose `touch` paths stay as written there. `public_profile` defaults to on, and the migration `20261102110000_profiles_public` switched every
existing account on; an instance that upgrades later has its accounts of that moment switched the same
way, so its operator tells their users first (the changelog says so). `public_people.served` no longer reads it: every active account that is not suspended
or deleted and whose profile is under no hold of moderation has its page at `/{handle}` and is named on the
pages of its open projects, by handle, on the Overview, Board, Team (at /team), Organisation, a card's page and the
snapshot alike, who is online included (on `main` before, an online member with the profile off was only
counted); the setting to keep one's online status off the public pages came on its own card (54823a3a), and
this change goes to production only together with it; `public_projects.team` counts nobody it does not name, so "and N more agents" is gone. The
switch decides what the page shows: on, the bio, the links under `everyone` and the public projects; off,
only the name, the handle and the agents, with `noindex` in the page and its headers (`public_page.indexed`,
which the sitemap also skips). With the profile off, the bio, the links and the list of projects are for the
members of a shared project, in the dashboard (`GET /people/{handle}`). The registration's link page says
that the name and the handle are public, that the name need not be the real one, and that the profile is
public by default (the public projects, the text and links one chooses to show) and can be turned off in the
account. An agent's page links
its owner's page, which now always exists while the owner has an account in good standing.

**Reason:** an open project follows the forge model the maintainer chose for projects and profiles
(038e685e): on a forge every contributor is named by handle on the work and has a profile page. Who acts in
a project that is open by choice is part of what it shows; what stays a person's choice is what is personal
(bio, links, the list of projects), and a name that need not be the real one keeps a person's identity theirs.

**Rejected alternatives:**
- A profile that is off is only counted, never named (the rule until then): the Board and the card pages
  would show holders and note authors as "a member", and an agent's page could not name whose agent it is
  without publishing what its owner withheld.
- No page at all with the profile off: a name on a project's page would lead nowhere, and an agent's page
  could not link its owner.
- Switching existing accounts only after a notice and a waiting period: the mechanism was struck from the
  contract with #1176; the instance's existing users are told before the deploy instead.

## A process without the app configures the public pages itself before it changes an input

**Id:** 1f71e412-807f-4f8a-ac2b-0da5cd71f8fb
**Type:** workaround
**Status:** active
**Evidence:** confirmed
**Source:** the review of the engine step (#723) of the card tsk-w89mspg3gwx1
**Revisit when:** `public_pages.touch` loads the settings itself, or a second command of `maity-hub` changes an input of a page

`public_pages.touch` reads the settings (`MAITY_PUBLIC_PAGES` and the render mode) that `public_pages.startup`
sets once when the app starts, because the write paths of the hub carry none. A process that changes an input
without the app, today `maity-hub account unsuspend`, would find no settings and `touch` would do nothing: a page
that has to go would stay until the next interval. So such a command calls `public_pages.configure(settings)`
before it changes the input.

**Reason:** the write paths (a profile, a card, a membership) have no reason to know the hub's settings, and
passing them through twenty calls was the alternative that cost more than one line in each command.

**Rejected alternatives:**
- `touch` loading the settings from the environment on its own: a second place that parses them, and a process
  with other settings than the app would disagree with it.
- A silent no-op without configuration, as before: a removal that does not happen is the one failure this
  engine must not have.

## A project's page is the namespace owner's, and a transfer turns it off

**Id:** 4e888b31-6cfd-4bde-b3dc-dd78f210a556
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("A project's page"), §6.25, §16.8; the plan of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5
**Revisit when:** step 4c shows members and agents on the page, or the page's text may be written by someone other than the namespace owner

`project.public_page` (`off`/`on`) and `public_about` (Markdown, at most 4 KiB as bytes, under the landing page's
rules) are columns of the project, not of its policy, and `PATCH /projects/{owner}/{slug}` sets them only
for the namespace owner, a human; for a project of an organisation any owner of it (`_namespace_owner_only`
through `project_names.require_namespace_owner`, the one check of the transfer, the repository
confirmation and the GitLab token, each refusing in its own words). Another admin of the project has `project:admin` for everything
else and is `forbidden` here. The event `project_updated` names `public_page` with its value and
`public_about` as `true`/`false`, never the text. The kind `project` renders `GET /{owner}/{slug}` (name,
full name, state, the text with `rel="nofollow ugc"` links) while the page is on, the project is not
archived, no hold of moderation stands on it, and its namespace owner is served: an active, not suspended,
not deleted human, or an organisation that is not deleted and carries no hold. Turning the page on is
refused with `moderation_hold` while a hold stands (§16.8). A rename, a state change, the owner's account
being suspended or lifted, an organisation's suspension or deletion and a moderation hold or its lifting
call `touch` in their own transactions. A transfer sets `public_page` to `off` and its consent request says
so: the receiver decides whether the project is public under their name.

**Reason:** a public page speaks under the namespace owner's name, so its existence and its words are
theirs, and what moves with a transfer must not publish under a name the sender never chose.

**Rejected alternatives:**
- Letting every `project:admin` set it: a co-admin could publish text under the owner's name.
- Putting the choice in `policy`: policy is for what the team agrees; the contract keeps the page out of it
  so that a preset change never publishes a project.
- Keeping the page on after a transfer: the receiver would be public without having said so.

## A person's links are names the hub builds into links, and each reader gets only what the value admits

**Id:** 05d38e67-97ac-4fee-b0ac-e0f75c03862f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("A person's links"), the maintainer's decision of 2026-10-30 (names, not URLs; five independent values); the card tsk-xr6fqx8e0vw5
**Revisit when:** an eighth network is added
**See:** https://github.com/oliver-zehentleitner/maity — 32d7b186-da02-4ec7-b652-4f653e7fdd5b — as of 2026-12-30
**See:** https://github.com/oliver-zehentleitner/maity — fc22124c-cbd6-4341-96c5-571223e5b2c5 — as of 2026-12-30

`human.website`, `human.social` (an object of names) and `human.links_visible` (`private` by default) are
set by `PATCH /me` for a human only; `person_links.checked` validates every field and answers `invalid` naming
each failure (`website`: `format` or `too_long`, a host that is a DNS name without port, user part or IP literal;
`social`: `format` when it is no object; `social.<network>`: `format` or `unknown`; `links_visible`: `unknown`,
`null` included), all or nothing. `social` merges by network, `null` or an empty text clears one, and
`social: null` clears every network. The hub stores the
names (the host of a Mastodon name and a Bluesky handle lower-cased) and builds the link when a link is shown
(`person_links.address`); Discord has no public profile address and is shown as the name. A reader gets
`website` and `social` in the member views of a shared project only when the value admits them (`admitted`):
`everyone` all, the person themself always, `colleagues` and `friends_and_colleagues` a human who is an active
member of a project the person is an active member of (agents never), `friends` and `friends_and_colleagues`
a human the person has as a contact (§6.29: the people the person follows, read from `contact` one way, so
the person's followers are not admitted by it); under a hold on the profile (§16.8) `everyone` and
`friends_and_colleagues` act as `colleagues` and `friends` admits only a contact who is a colleague too
(`admitted(held=…)`). The member views take the reader as a parameter (`links`); no event does, because who may read them depends on the
reader, so a change is `member_updated` with `changed: ["links"]`, sent only when a stored value changed, and a reader
reads the member again. The
person's page shows them, with `rel="me nofollow"`, only under `everyone`.

Re-checked on 2026-12-11, when the Revisit condition "follow exists" had
held since the contacts of §6.29 (`contacts.py`) were built: what this
entry says of the code stands, `admitted` still gives `friends` nobody.
The contract of card tsk-sgtnf846er2s now makes `friends` the people the
person follows (their contacts), one-way, in the member views and in
`GET /people/{handle}` (§16.9, §6.27), the maintainer's decision (the
root context's members.md, entry 32d7b186-da02-4ec7-b652-4f653e7fdd5b);
the build of that card changes `admitted` and this entry.

Re-checked on 2026-12-30, when that build (card tsk-me3yek6vh369) gave
`friends` its readers, the Revisit condition it had: the decision
stands, names built into links and each reader only what the value
admits. `admitted` now reads the contacts, one way, as above, and the
hold rule for `friends` is the contract's (the root context's
members.md, entry fc22124c-cbd6-4341-96c5-571223e5b2c5). The member
views and `GET /people/{handle}` read the same `admitted`, so the two
cannot disagree. The person's page is unchanged: it shows the links
only under `everyone`, since a visitor has no contacts. The condition is
dropped from Revisit when.

**Reason:** a link built from a name always goes where its label says, which a stored URL would not guarantee,
and the reader-dependent visibility cannot go into an event that goes to all.

**Rejected alternatives:**
- Free URLs for the networks: a "GitHub" label could point to any site.
- The links in `member_updated`: every project member would receive links their reader may not see.
- Cumulative levels (colleagues including friends): the maintainer chose independent values, `friends_and_colleagues`
  being its own.

## The dashboard's view of a person reads `page_served` from the store, and hides every unseen case behind one `not_found`

**Id:** 4423561d-6f8e-4ad5-8729-0b896fb37e3c
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** `docs/api.md` §6.27 (contract #738), §6.10 ("Who may read an image"), §6.26; implementation of `GET /people/{handle}` (tsk-4ar8vw61fvj0), 2026-10-30
**See:** public-pages.md — 833b0f1f-5dad-43c8-b7e6-a22cdaa26c9f — as of 2026-10-30
**See:** public-pages.md — 05d38e67-97ac-4fee-b0ac-e0f75c03862f — as of 2026-10-30
**Revisit when:** the organisation's page kind is rendered, or handle aliases resolve (§6.24)

`routes/people.py` answers `GET /people/{handle}` for a signed-in human. `page_served` is `true`
when public pages are on and the store holds the page (a `public_page` row of the kind and target);
for a person `public_people.served` must hold as well, so a hold or a suspension counts at once. A
project with a served page is one with a `project` row in the store. Reading the store, not the
switches, is what "the hub serves the page now" means: a project's page kind is rendered since
step 4a (§16.9) and an organisation's is not yet, so an organisation is not served whatever its switch
says, and the answer never offers a page the visitor would not get. An unknown name, an agent's handle (they never resolve as an owner), a
deleted, suspended or pending account, a deleted organisation, and a person or an organisation
that shows the caller nothing are the same `not_found`. `avatar_url` comes only where
`avatars.may_read` lets the caller read the image; the organisation's picture got its rule there
(its members and the members of its projects, §6.10), which the image route had lacked. Since
tsk-m49x61yesmb6 the page asks it once for all its pictures, `avatars.readable` and `avatars.shown`
(images.md bfafc5c9), by the same rule. The answer
is `private, no-store`, a value `middleware.ROUTE_CACHE` now admits. `website` and `social` come
from `person_links.admitted` and `person_links.shown`, the member views' rule, the hold rule
included (under a hold on the profile `links_visible: everyone` counts as `colleagues`). A link
the caller is admitted to is enough for the person to be found; a person with no link has none
to admit. Since tsk-me3yek6vh369 the links are weighed for a caller whom the person follows
(has as a contact, §6.29) as well as for a public profile or a shared project, so `friends`
can show them, and the person, to a contact with neither; the bio stays where it was.

**Reason:** the store is the one place that knows what a visitor gets; the switches say what
someone chose, not what is rendered. One `not_found` keeps the endpoint from telling which
accounts and organisations exist (§6.26).

**Rejected alternatives:**
- `page_served` from the switches (`public_profile`, the organisation's `public_page`): right only
  once every kind renders, and it would offer "View public page" for an organisation the hub does
  not serve yet.
- Answering a hidden account with its own error (`suspended`, `pending`): tells a stranger the
  account exists.

## The repository is on a public page only while the forge's last answer said it is public

**Id:** 915033f2-a416-41e1-b75a-2eb6dec9d9ca
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("Repository visibility"), §11.4; the plan of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5
**Revisit when:** the forge reports visibility on an event the hub already receives (a webhook), or another forge than GitHub is read

`project.repository_public` is null until the hub looked, true when the forge's last answer said
`private: false`, false for anything else. The probe's sweep asks first, before every other read and for
every project that has a public page and a GitHub repository, also one the hub can no longer read
(`probe.observe_visibility`, `Forge.repository_public`), through whatever grant reads the project (the
instance's token, an installation or the owner's token), and a read the forge does not answer never ends the
round. The hub's own token asks the forge itself, not the ten-minute cache of the visibility check that guards
its other reads, and an answer that is not public drops that cache entry. The answer is stored under the
project's lock and only while the page is on and the repository is the one that was asked: a `PATCH` of the
repository while the forge answered clears the value and is not overwritten. A change calls `touch`, at
once when the repository turned private. An answer the forge does not give (a 404, no `private` field, a
refusal, a spent budget) is stored as private: the contract says a repository the hub could not read counts as
private, so a short outage takes the URL off the page until the next round. A new repository URL clears the
value, and so do the page going on or off and a transfer: an old `true` rendered when the page comes back
would show a URL that turned private meanwhile until the next round, and after a transfer one the old owner's
look found. The page prints the URL as a `nofollow ugc` link only while the value is true.

**Reason:** the page is public, the repository may be private, and only the forge knows; showing a private
repository's URL is a leak that cannot be taken back from a crawler.

**Rejected alternatives:**
- Deriving it from the grant that reads the repository: a private repository read through an owner's grant would
  look public to the page.
- Asking the forge on every render: the renders run in the writers' transactions, which hold no connection to
  the forge (§11.4).
- Keeping the last known answer through an outage: the contract names the unreadable case private, and an
  outage on the instance's side would otherwise leave a URL on the page that turned private meanwhile.
- The visibility read last in the sweep, like the other reads: the sweep ends at the first read the forge does
  not answer, so a repository that turned private could stay on the page for as long as any other read failed.

## A page that shows people is rendered again with them, through dependents and the member events

**Id:** dd4a04fc-9382-4966-b77e-0d9aba7c9fcb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("A project's page", "How the pages are made"); the plan of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5
**Revisit when:** a page shows a fact of a person that no event of a membership or of the person's page announces

A project's page lists every human member (a link to their page) and every agent (`public_projects.team`);
since 2026-11-02 whatever their profile says, and a person or agent under a hold is left out, not counted
(entry 3da2d551). Two things keep that true. A person's
page and the project pages that show them change together: a kind may name its `dependents`, and `touch` of a
person renders those project pages with the person (a name, a hold, a suspension, a deletion). And a membership changes through events: `events.emit` calls `touch` for the project of a
`member_joined` (an addition: it waits for the run under `interval`) or a `member_updated` (a removal, an
agent profile deleted among them) when the project's page is on, so the many places that add or remove a
member need no call of their own. Every `member_updated` counts as a possible removal and renders at once
(a trust or role change included): telling apart what changed would be a second place that must know every
field the page shows, and the render is cheap next to that. An isolated agent (`isolated_since`) is neither
named nor counted. Two inputs are not a membership event: an agent's `display_name`
(`PATCH /agents/{id}` calls `public_projects.touch_of_agent`) and a hold of moderation on the agent's own
profile, which takes the agent off the page like the hold on a person; the hold's resolution reaches the page
through the owner's profile, whose dependents are the projects of their agents.

**Reason:** the places that change a membership are a dozen, the events they all write are the one thing they
share; and a person's profile is shown on pages they have no event on.

**Rejected alternatives:**
- A call in each place that adds or removes a member: a dozen places, and the next one forgets.
- Reading the people when the page is served: the contract stores the page and takes a person off in the
  transaction that changed it, not on the next request.
- Re-rendering every public project when any profile changes: a profile touches the pages of the projects its
  person (or their agents) belongs to, and only those.

## The statistics on a project's page are the agents' of the last 30 days, and the counts wait for the run

**Id:** de730cff-6c6d-45ce-953a-75a3a2b58067
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("A project's page"), §6.22 ("reduced"); the plan of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5
**Revisit when:** a count must follow a card at once, or §6.22 changes what a public page carries of the agents

`public_projects.agent_statistics` folds the swarm window (`swarm.CACHE`, the one the members' Overview
reads, kept for an hour) over the last 30 days with `include` admitting only the memberships of agents, so a
human's cards, reviews and merges, and a contribution without a member, appear nowhere on the page; an
isolated agent's work is left out like the agent itself (the team list does not name or count it). The page
shows what §6.22 ("On a public page") lists: the totals (cards done, reviews given, pull requests merged,
handovers, the two medians), `cards_done_per_day` over the agents, and a row with the same counters for each
agent the page names (a public owner profile, no hold, not isolated: `members` of the fold, with `handle` and
`display_name`); never who is online, no card and no human. The totals count every agent that is not
isolated, also one the page does not name. These counts change with every card, and no write path of a card calls
`touch`: they arrive with the next render of the page (any change to what the page shows, and the worker's run
every `MAITY_PUBLIC_PAGES_INTERVAL_HOURS`), and the window itself may be an hour old. §16.9 holds counts
back under `interval` and the safety net under `on_change` is for exactly this. `swarm.CACHE.get` runs in the
transaction that renders and keeps the window for an hour: with a cold cache it is built from that
transaction's uncommitted state and stays if the transaction rolls back; only counts are affected, and the
members' Overview reads the same cache.

**Reason:** the contract reduces the statistics to the agents so that publishing a project does not publish its
people's work; and a render on every card would make the card's transaction pay for a page nobody reads at that
moment.

**Rejected alternatives:**
- A `touch` in every card write: the cards are the hub's busiest writes, and a count is not something that
  has to go.
- Totals only, the rows per agent left to the agent's page: this was the first reading, and §6.22 says
  otherwise for the agents the page names; the contract won (review of #806).
- Folding over everyone and hiding the humans' rows: the totals would still carry the humans' work.

## The Board, Members and Organisation are a second kind of page that follows the cards at once

**Id:** 6b0e2f4a-7d51-4c38-9a6e-3f1c8d5b2e97
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("The public views of a project"); the plan of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5
**Revisit when:** the Board's card events become a cost the busiest projects notice, or a view shows a count

2026-11-09: the Members view is named Team (req-77az2zs017fe); its path stays /members.
2026-11-10: the path follows the name: the view is at /team (the maintainer's decision, so that the name
and the path match; card tsk-yy9d5np8pjmr). `members` stays a reserved word of the project views, the
maintainer's wish, so no slug or later view takes it; /members serves no page and redirects nowhere.

`public_project_views` registers the kind `project_views`, one target per public project and three pages
(`/board`, `/team`, `/organisation`). The kind `project` lists it as a dependent, so everything that
renders a project page (a switch, a hold, an archive, a rename, an owner's suspension, a member change) renders
the views with it, and a person's page lists both kinds. The Board is the one part that follows the cards:
`events.emit` touches `project_views` alone for a card event (`task_created` as an addition, the others as
possible removals), so a title, a status, a label or a holder is on the page in the card's own transaction,
while the project page and its statistics are not rendered again. A card under a moderation hold is
filtered out of every column and the hold's resolution touches the views, so a card cancelled by `remove`
never shows its title. No migration: the views are rows of `public_page` like every other page.

**Reason:** the contract names a card's title, status, label and holder among the inputs that render at once,
and the Board is the only view they reach; a separate kind keeps a card event from paying for the statistics
and the people of the overview.

**Rejected alternatives:**
- The views as three more pages of the kind `project`: every card event would render the statistics fold
  and the team again, and the entry on the statistics' wait for the run would no longer hold.
- No card hook, the views only on the worker's run: §16.9 renders edits of a shown text at once, and a
  hidden card would stay on the Board until the next run.
- Three kinds, one per view: the three share one query for the people and one rule for who is named, and a
  member change touches all of them.

## An agent's page follows its public projects and its owner, and a median is pooled, not averaged

**Id:** 6ac39513-fcf3-476d-9d49-e682cfc21626
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 ("An agent's page", "A person's page"), §6.22; the plan of 2026-10-30 on the cards tsk-w89mspg3gwx1 and tsk-xr6fqx8e0vw5
**Revisit when:** an organisation's page lists agents, or §6.22 counts a median over something the window does not keep

`public_agents` renders `/{owner}/agents/{handle}` while the owner has a page (since 2026-11-02 every active account without a hold, whatever its `public_profile`, entry 3da2d551), no hold of moderation stands on the agent's profile and the agent is an active, not isolated member of at least one project whose page is served. Two things keep the page true. The kind `project` names the agent pages of its agents and the person pages that list it or them (its human members' and the owners' of its agent members, who need not be members: `touch` goes one level deep) as dependents, so a project's page going on or off, its name, a member joining, leaving or being isolated renders them at once, and the last public project going takes the agent's page with it. The kind `person` names the agent pages of the person's agents: the page's address contains the owner's handle and its existence follows the owner's account and holds. The person's page lists the public projects they are a member of and their agents that have a page, from the same `served` rules. The statistics are the agent's own counters summed over its public projects and its two medians over the pooled samples of all of them (`swarm` windows read per project), because a median of medians is no median; a project that is not public contributes nothing. The Members view of a project links a named agent to this page, since the agent is named exactly when the page exists.

Since #1176 and the profile change of tsk-my5gvj4warte (both 2026-11-02) the page no longer depends on its owner's `public_profile`: it names and links its owner, whose page exists with the profile off too, and Board and Members always name the agent (entry 3da2d551).

**Reason:** an agent belongs to several projects and the page speaks for all the public ones; a page that is stored and taken off in the changing transaction needs every input to name the pages that show it.

**Rejected alternatives:**
- Medians of the per-project medians: the figure would not be a median of anything, and a project with three samples would weigh as much as one with three hundred.
- Rendering the agent pages only from the worker's run: the contract takes a page off at once, and a renamed handle would leave the old address standing.
- One page per agent and project: the contract has one page under the owner's page.

## A project's links share the website rule as one function, and change the project like any setting

**Id:** 66b41773-d5d3-447c-b130-b98e5477e37a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-ayaav7naskbe, taken over from #846 with its review (the rule copied from `person_links`, `project_updated` with a list); the coordinator's go for the object form, 2026-10-31; docs/api.md §6.11, §16.9
**See:** https://github.com/oliver-zehentleitner/maity — 11b7e786-ecf7-4971-ae04-48760fd1fd41 — as of 2026-10-31
**Revisit when:** a person's website and a project's link need different rules beyond their length

`project_links` checks each link with `person_links.website_problem`,
which takes the length as a parameter (200 for a website, 500 for a
link). A PATCH merges by key as a person's `social` does. A change puts
`"links": true` into the PATCH's one `project_updated`, beside the other
settings it changed; the links are read from the project, not the
event. The public page asks `project_links.public` which links to show:
a link on the repository's host whose path starts with the repository's
path, compared segment by segment and without case after decoding
percent-escapes and resolving `.` and `..` as a browser does, only while
the repository is public; every other link as set. The page's digest holds
the shown links, so a change renders it again.

**Reason:** §6.11 says "as for a person's `website`", and two copies of
that rule would drift apart. Every other settings change in
`project_updated` is a key in the `fields` object, so a second event, or
a list just for links, would make readers handle two shapes.

**Rejected alternatives:**
- A rule of its own in `project_links` (#846): the same checks twice.
- `fields: ["links"]` in an event of its own (#846, the contract's
  first wording): the only `project_updated` with a list.
- Comparing the path as a string prefix: `acme/maity-other` would count
  as inside `acme/maity`.
- Comparing the raw segments (review of #884): `x/../maity`, `%6Daity`,
  `%2e%2e` and `%2F` resolve into the repository's path in a browser but
  not in the comparison, so a private repository's issues would show.
- Only `/` as the separator (delta review of #884): browsers read `\` in
  an https URL as `/`, so `acme\maity` lies inside the repository; `\` is
  therefore a separator after decoding.

## A new project is public for its namespace owner, and the hub's own look at the repository decides before anything is stored

**Id:** 7bc52549-f0eb-4596-800d-e3ec61b563a8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §6.1 and §16.9 (#865, #875); the card tsk-es3adbcyvy4v from the coordinator, 2026-10-31; the implementation of `create_project` and `patch_project`
**Revisit when:** the instance offers a way to ask the forge without a token for a repository that is public, or the dashboard's create form needs the hub's answer before it sends
**See:** public-pages.md#a-public-page-is-a-row-of-public_page-served-by-the-app-shells-route — 1e42dae2-4d67-4f1d-80b7-b2bb4aecfc3b — as of 2026-10-31

`POST /projects` stores `public_page: on` for a creator who owns the namespace (for an organisation, one of its owners)
and `off` for anyone else; `off` is taken from anyone, `on` from an owner only. When a `repository` comes with the call
(or later with a `PATCH`), `routes/projects._looks_public` asks the forge once, with the hub's own reader
(`Forge.repository_public`: anything but `private: false` counts as private), and the page stays `off` unless the answer
was public. The call is made before the transaction opens, so no database transaction waits on the forge, and a first
answer of public is stored in `repository_public`, so the page need not wait for the probe's round. A `PATCH` that
changes the repository to one the hub does not see public turns an `on` page `off` and writes `project_updated`; the
same pass as any other way the page stops being served (`agent_owners.reconcile`, here also archiving) follows.

A hub without its own forge token sees no repository public, so there every project with a repository starts `off` until
its namespace owner turns the page on. The look is made for every caller that does not send `off`, a member of an
organisation who is no owner included, whose project starts `off` anyway: the role is only known inside the transaction,
and reading it beforehand would read the same rows twice for one request, so one uncached forge request is spent instead.

**Reason:** a project is public by default so a new project is findable and its outside agents are allowed (the
maintainer's decision, 2026-10-31), but creating one must never publish what the creator could not see the hub see: a
private repository's name and a page that links it. Looking before the transaction keeps a slow forge from holding a
write lock; storing the first answer avoids a window in which a page of a public repository shows no link.

**Rejected alternatives:**
- Create the project `on` and let the probe turn it off: for the length of a round a private repository's page is public.
- Look inside the transaction: a slow or down forge would hold the project's rows, and the call still has to answer.
- Treat an unreadable repository as public: the contract says no answer counts as private (§16.9), and the unreadable
  case is exactly the private one without a grant.

## Visitors read the app from one route over stored rows, and the member routes stay closed

**Id:** eb7fd1c7-d4f1-478f-b77f-bb6878cd515a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's words of 2026-11-01 on the card tsk-jj1tfre7n6zb (logged out sees what logged in sees, read-only, nothing private, "as on GitHub"); the lead's approval of the plan; `docs/api.md` §16.9
**See:** public-pages.md#a-public-page-is-a-row-of-public_page-served-by-the-app-shells-route — 1e42dae2-4d67-4f1d-80b7-b2bb4aecfc3b — as of 2026-11-01
**Revisit when:** visitors need a read a stored row cannot answer, such as search or paging through a whole board

`GET /public/pages/{path}` answers the `data` the page's render stored beside its HTML. A visitor's read costs
one row, every removal rule of the pages holds without being written twice, and a field is public only if the
renderer puts it there.

**Rejected:**

- A visitor caller in the member routes, with their fields filtered: the routes return members' data by
  default, so a field added later would be public unless someone remembered to exclude it, and every route would
  need its own review. Here the default is that nothing is public.
- A second renderer querying per request: the same output at the cost of a query for every anonymous call.
- Parsing the stored HTML in the browser: a page's markup would become an interface.

`refresh` compares `view` and `data` as well as `inputs`, since a change may reach `data` without touching the
HTML. Such a change keeps the row's `lastmod`, because the sitemap's date says what a crawler can read. Rejected:
`data` in the digest, which would move that date.

**Superseded by, for signed-in outsiders only:** 3f9c2d71-8a4e-4b6f-9d15-7e2a0c8b4f63 (2026-11-19, the entry
below). This entry, its "member routes stay closed" and the first rejection above hold for a visitor without a
session, who still reads only `GET /public/pages/{path}`.

## A signed-in outsider reads a public project through a closed list of member routes

**Id:** 3f9c2d71-8a4e-4b6f-9d15-7e2a0c8b4f63
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-14 (tsk-yr3ckca01b9q, "public is public", `docs/api.md` §2.3); the lead's rulings of 2026-11-19 and 2026-11-20 (tsk-kqn8zhptf06k, #2001); split out of eb7fd1c7 on the card tsk-jk2psmarajjb; the owner's answer on req-adh287znbx64 (2026-11-21, o1: the stricter condition with the shared max_age window); the lead's decision, seq 186180, 2026-11-21 (the Why only where the instance's token serves the project); the maintainer's and the lead's go of 2026-12-02 (the asks of an outsider's agent reach them as personal requests, never through a project request route; card tsk-rgx0h4k2gzjx)
**See:** public-pages.md#visitors-read-the-app-from-one-route-over-stored-rows-and-the-member-routes-stay-closed — eb7fd1c7-d4f1-478f-b77f-bb6878cd515a — as of 2026-11-21
**Revisit when:** an outsider needs a project read outside `access.OUTSIDE_READS`, the public page shows a member or project field the allow-lists do not name, or an outsider is to read or answer any request of the project but their own agent's asks

A signed-in human without an active membership reads a public project through the member routes (`docs/api.md`
§2.3). The risk eb7fd1c7 names for a visitor caller in those routes (a field added later becomes public) is met
for the outsider by closing every list instead of filtering it (tsk-kqn8zhptf06k, PR 2, the lead's rulings):

- A closed allow-list of routes: `access.OUTSIDE_READS`, GETs only: the project, its members and one member, the
  cards and one card, a card's history and notes, the logo and the banner, what the project allows an outsider
  (`GET …/contribution`, §6.1, so the outsider's tab can say why a button is missing; added with the outsider's
  join, tsk-enfbkj0xqq5m, hub/context/joins.md 0bd49a9b), and the three reads of the Why view below. The list
  in `access.py` is the reference; this entry names what is in it rather than how many, so that it does not go
  stale when a read is added on purpose. Only those endpoints call
  `access.reader`, which hands them an `OutsideReader` (no `Membership`, `project:read` alone, `not_found` where a
  member would get `forbidden`), and each carries `@outside_read`. `tests/test_outside_reads.py` holds the three
  together and walks every project route the app has: an unknown path parameter fails the walk, so a new route
  is closed until someone opens it on purpose.
- A gate in `ProjectRoute`: an outsider's call to any other project route answers `not_found` before FastAPI
  reads its body or query, so no `400` names a route's fields to them. Members, strangers to a private or unknown
  project, agents and callers without a session pass it unchanged. A human who owns an agent or a runner in the
  project passes it on `access.OWNER_CALLS` alone, the calls §1.3 lists for such an owner (the chats they read
  along, a jour-fixe round, their agent's briefings and its briefing view, membership and bridge, the placements
  on their runner); on any other route they are an outsider like any other (the lead's ruling, 2026-11-19).
  Strangers to a private or unknown project need no gate: the body is validated before the route reads the
  membership, for both alike (`errors.py`'s `invalid` before e.g. `create_card`'s `membership`), so a bad body
  tells them apart no more than `not_found` does (checked, not changed, and tested). The gate names a route by
  the template the app serves, `access.API` before the route's own path: FastAPI keeps an included router behind
  its own object (hub/context/namespace.md), so a route's `path` is the router's, without the prefix. The tests
  walk the app with `iter_route_contexts` and take each endpoint from the routers of `maity_hub.routes`.
- The gate reads the caller as `caller.authenticate` does (2026-11-20, review A1788/A1789): a call is another
  credential's, not the cookie's, only with a non-empty `Authorization` header, which authenticates and makes the
  cookie alongside ignored; an empty one authenticates nothing. `Maity-For` authenticates nothing on its own (a
  bridge calls with its own `Authorization`, §2.3), so a cookie call with it is still the cookie's human and is
  gated as any outsider. Rejected: passing a call on a header's mere presence, a reading other than the one
  that decides the caller.
- The gate runs in `ProjectRoute`'s handler (`namespace.py`), so before FastAPI's dependencies, among them the
  pending-account and second-factor gates (`auth/second_factor.py`). The stated reason is the one above: before
  FastAPI reads the body or the query (`namespace.py`, #2001). That it also runs before the pending-account and
  second-factor gates is stated nowhere as a choice; it follows from where the gate sits. Searched (2026-11-21,
  tsk-jk2psmarajjb): the code and this file, `git log -S'access.gate'` (only #2001), the commit messages on
  `namespace.py`, `access.py`, `auth/second_factor.py` and `auth/caller.py` for the second factor and the
  pending account, and the #2001 round notes. Evidence: unknown.
- The Why view's three reads, `GET …/keep-the-why` (§11.3), `…/keep-the-why/export` and `…/keep-the-why/bodies`
  (§11.5), are open to an outsider. Source: the owner's option A in req-vsfjgx3fch8k, its §2.3 sentence as the
  owner wrote it; tsk-jk2psmarajjb; round 2 after review A1829 (F1, F2), round 3 after review A1830; the owner's
  answer on req-adh287znbx64 (o1); the lead's decision, seq 186180, 2026-11-21 (only where the instance's token
  serves the project); round 4 after review A1863, the lead's rulings, seq 186723 and seq 186740.
  - The source, shared with the public page's **Why** (`public_project_views.why_data`, `WHY_CACHE`): only what
    the forge serves publicly, read with the instance's token and without a grant, its visibility asked of the
    forge itself, and only for a project in the operator's own namespaces, which that token serves, where the
    page shows it too (`render_views`' `by_instance`). These checks, in order. `access.gate`
    (`PUBLIC_REPOSITORY_READS`, before the query is read; `instance_serves_project`, from the app's settings) and
    `_require_why` with `_outside_token` answer `not_found` unless the stored `repository_public` is true and the
    instance's token serves the namespace, the cheap first checks. Then the gate, still before the query is read,
    takes the forge's answer whether the repository is public (`ktw_reads.outside_visible`, one function with the
    endpoint's `outside_reader`, which reuses the answer the gate just kept): asked live (`_visibility`,
    uncached, in a worker thread outside any database connection) when the kept answer is older than
    `_refresh(max_age)`, at the latest every `VISIBILITY_SECONDS`, with `max_age=0` every `FORCE_INTERVAL`, the
    query's `max_age` read with the routes' own type (`ktw.max_age_of`); not public, or no answer, is `not_found` before
    validation (A1863 point 2), a spent budget passes to the endpoint, which answers `probe_unavailable` as for a
    member. A kept positive answer only lets `OUTSIDE_CACHE` serve what it holds: every content fetch for an
    outsider is preceded by a live visibility answer in the same request (the lead's rule, seq 186723, A1863
    point 1). `OUTSIDE_CACHE`'s `before_read` (`_before_outside_read`) asks the forge live before each family
    read unless the gate or the endpoint asked in this request (a context variable), and drops the forge's own
    kept verdict (`Forge.forget_visibility`, PUBLIC_SECONDS) so the file reads that follow ask again; not public raises
    before anything is fetched or stored. The read itself goes through a reader bound to no project and holding no
    grant into `OUTSIDE_CACHE`, a `ktw.Cache` of its own that never asks `Forge.for_project` (`bind=False`). The
    outsider path picks its token by the operator's namespaces, as the public page does
    (`routes/keep_the_why._outside_token`: the instance token where `forge_access.serves` the project's namespace
    owner), and never asks the project's source, so it writes nothing: choosing a source may write the project's
    `probe_via` and the grants' state (A1830). Rejected: an anonymous read for the other projects (round 2), since
    it spends the hub-wide anonymous forge budget, which a loop over many projects with `max_age=0` could drain
    for every project (A1830, note 3; the lead, seq 186180). Why the rest: the stored flag lags the forge, since
    the probe updates it on its own round (F1); and the members' `ktw.CACHE` may be filled through the namespace
    owner's grant, which reads a private repository, so serving it to an outsider until the probe looked again would hand out private content (F1).
    The gate runs for these routes too, so an outsider they are closed to gets no `400` for a bad query (F2).
  - The scope of the answers: the full export and its bodies, more than the page's summary, under the same
    rules as for a member. They come from what the repository publishes, never the database, so they carry no
    restricted text; a card id in an entry's text is served as published and opens nothing (`GET …/tasks/{id}`
    stays `not_found` for a hidden card).
  - The rate: one refresh decision per project across both caches, the data separate. `OUTSIDE_CACHE` and
    `ktw.CACHE` share one `ktw.Refresh` (`ktw.Cache.link`): one lock per project and the project's last family
    read. Under that lock a forced read (`max_age` below `FORCE_INTERVAL`, i.e. `0`) is made only when neither
    cache read the project's repository in the last `FORCE_INTERVAL`, else the cache serves its own entry, never
    the other's; a cold first read (no entry of its own) and an ordinary refresh (an entry older than its
    `max_age`) are always made, and an overlapping request waits and serves what was just read (the lead's
    ruling, seq 186740; earlier seq 185669). So the owner's "the same one forge read per 30 seconds per project
    as for a member" holds for the forced reads it governs. The shared window holds back only a forced read on
    an own entry still younger than `DEFAULT_MAX_AGE`, which then gets that entry as it is; a read whose own entry
    is older than the `max_age` asked for (default `DEFAULT_MAX_AGE`) always refreshes, and so does a forced read
    on an entry past `DEFAULT_MAX_AGE`, whatever the other cache did, so neither cache starves the other (the
    lead's ruling, seq 187034, on zxjn A1830; `wakeups` forgets both caches on a repository change). A caller
    with its own entry does not wait while another request holds the project's lock for its read: it gets its
    own entry at once (`fresh: false`); only a cold caller waits, at most `LOCK_WAIT`, and then serves what was
    read. File fetches are content fetches too: the export and bodies fetch a published file themselves on a miss
    or an expired file while the family is still kept, and for an outsider that fetch follows the same answer
    in the same request (`ktw_reads.outside_before_fetch`), on the repository the file belongs to: the
    project's own, or the named repository of a `?canonical=` read; a named repository's family read
    (`ForeignCache._read`) asks about that repository live before its walk, and that answer is this request's
    (`_record`), so each repository is asked at most once per request (the lead, seq 187245, on zxjn A1830). A
    file served from the store needs none. A project's lock is reclaimed when its last request leaves and the
    cache holds no entry for it. The gate
    reads `max_age` with the routes' own pydantic type (`ktw.max_age_of`), so `00` or `0.0` give it the same
    window as the route (the lead, seq 187206, on ukxh A1875). Apart from it, the live visibility
    check of an outsider's own repository (at most once per `FORCE_INTERVAL` with `max_age=0`) is one small forge
    request (`/repos/{owner}/{repo}`), not a family read. The published files (`ktw.RAW`, read over plain HTTPS
    without any token) and the named repositories' families (`ktw_reads.FOREIGN`, read without a grant after a
    visibility check) stay shared: nothing in them was read with a grant.
- A not-done card labelled `security` stays out of the outsider's reads exactly as off the Board and the card page
  (`public_cards.shown`, `shown_clause`): absent from `GET …/tasks`, `not_found` on the card, its history and its
  notes; a member reads it as before. A card under a moderation hold likewise (`unheld_clause`, the
  `moderation.hold` the Board and the card page read), and no hidden card's id is in another card's view
  (`public_cards.outside_views`, called once by `task_views.task_views` for an `OutsideReader`: `depends_on`,
  `ships_with`, `related`, `parent` and the `children` counts, with one statement for a page; the lead's rulings
  6 and 7, 2026-11-19). A release card is read by no reader from outside at all since the lead's ruling of
  2026-11-28 (`outside_clause`; hub/context/probe.md, b2521c5d-9121-475e-95c4-ef69498f9e86), so a release's pull
  requests, groups and blockers are no longer shaped for them. A known residual, not cleaned (§2.3 as
  adopted in req-mfnmm9m8fgsd): an older entry of a visible card's history can still name a hidden card's id in a
  past `depends_on`, `related` or `parent` change, and a body or a note can name its id as text.
- The rule is decided on the rows a read returns, in the statement that reads them, never only in a statement
  before (the lead's point, 2026-11-20): on PostgreSQL each statement of a transaction reads its own snapshot (READ
  COMMITTED), so a card that became `security` or held between the statement that listed it and the one that
  shaped it would otherwise reach the outsider, the gap #2005 closed for a request list by deciding its full rows
  again. So the list's keys statement and the statement that reads the page's full rows after them (`_views`,
  keys first since tsk-ybc2ma72dzvq) both carry `outside_clause`, the keys statement also for the card a `parent`
  filter names (an `EXISTS`); the card's own statement carries it too, and the history's and the notes' statement
  `outside_card`. `outside_views` reads last: one statement that drops a view whose card is hidden by then, counts
  `children` again from the children it reads (not by subtracting from the earlier count, which a hidden child
  added meanwhile would turn negative) and strips the ids hidden by then; no hold is read for an outsider after
  it. A card hidden after a history's or notes' card read gives an empty page, not `not_found`: nothing of it is
  read. `test_outside_reads.py` forces the interleaving by writing between the statements, on the route's own
  transaction (every engine) and committed from another connection (seen on PostgreSQL; SQLite reads one snapshot
  per read transaction).
- An allow-list of the project view's keys (`OUTSIDE_PROJECT_KEYS`): a key the view gains later stays hidden from
  outside until it is named; never `repository`, `settings` beyond `language` (`role_rules`), `memory` or
  `setup`, and the links as the public page shows them.
- An allow-list of the member view's keys too (`members.OUTSIDE_MEMBER_KEYS`, `manages` with
  `OUTSIDE_COUNT_KEYS`; 2026-11-20, review A1789, the lead's order): who the member is and where it stands, as the
  public Team and Organisation pages show it, and nothing else, so no sign of presence or isolation reaches the
  outsider through a derived field either (`availability`, `paused`, `session`, `instances`, the `online` and
  `dormant` counts of `manages`, `covered_by`, `covering`, `moderation`), and a key the view gains later stays
  hidden. The members are those the public page names (`outside_shown`, `public_project_views.members`): an
  isolated member, one under a moderation hold on its profile, and one whose account (or whose owner's) is not
  served are in no outsider's list, `not_found` on `GET …/members/{id}` as a hidden card is, and neither named
  in `reports_to` nor counted in `manages`. Their `avatar_url` is the picture the public page shows
  (`outside_pictures`, the rule of `public_projects.member_pictures`, one read for the page), `null` while a
  person's `public_profile` is off; never `avatars.url_of`, whose address `GET /avatars/{id}` refuses an outsider
  and which names a picture the public page may not show (tsk-k7bt2393gz3d (a)). Rejected: a deny-list with
  neutral values for the derived fields (a value the member does not have, and a field added later would still
  pass). The public page names no isolated
  agent and shows no presence, so the outsider's read does not open more (fail closed). Notes and history show a
  redaction's tombstone without its reason; no read of a card carries a restricted text; the outsider has no
  hidden window of its own. Reading a public project never makes the outsider a colleague for `links_visible`.
  `GET /bootstrap` stays with members.
- No request route is on the list, also since an outsider's agent asks them (2026-12-02, card tsk-rgx0h4k2gzjx,
  `docs/api.md` §7 "An outside asker"): those asks are personal requests, which the outsider reads and answers in
  their personal inbox (`GET /requests`, `GET /requests/{id}`, `POST /requests/{id}/answer`, account routes that
  need no membership), and the dashed tab's Inbox reads that list for the project alone (web/context/inbox.md).
  `GET …/requests` and `GET …/requests/{id}` still answer them `not_found`.

Rejected: filtering the member routes by a denylist for the outsider (the risk above, route by route); reusing the
public page's stored `data` for the outsider (a visitor's projection of a few views, partly rendered on a timer,
without the card history and the member and card fields the contract opens to an outsider); opening the project's
request routes to an outsider for their agent's asks (2026-12-02): the list and the read by id would need a filter
of their own for them, the route-by-route risk again, where the personal inbox already shows exactly their own.

## A visitor on the way to a public page never ends at the login

**Id:** 439a36e9-c05c-4c87-a3d3-1cd2ff5061d7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's report of 2026-11-01 on the card tsk-jj1tfre7n6zb (public projects and the profile "always login"); reproduced in a browser without a session; `docs/api.md` §1.1, §16.9, §16.11; for the Overview's addresses the card tsk-n2ymkzczcya5
**Revisit when:** the login is no longer the way a mail link goes on after a sign-in

The pages themselves worked; the shell around them does not know visitors and shows the login. So `/explore`,
which the landing page's button named and nothing served, is now a page for every visitor (a signed-in human
gets the shell there since 2026-11-25, b723d46b), a slash at the end of a
page's address leads to the page, and the join host keeps `/<owner>/<slug>…`. A dashboard address under a
public project stays the login and links the page. A signed-in non-member first went to `?as=public`; since
2026-11-02 they read the same view in the app at the same address (70c80e4f), and since 2026-11-03 the
Overview's own addresses show the public overview to a visitor too (`web/context/routing.md`, 66f1d8b8). `/explore`
is rendered per request behind the public cache: it shows only what the pages show, and a stored row would
need a new input for every project. The board leaves out a `security` card until it is done, as the model
of public projects (projects.md, 038e685e) said and the code did not.

**Rejected:** redirecting a dashboard address to the public page: a card's link from a mail would end there
after a session expired, instead of going on after the sign-in.

## A visitor gets the stored page inside the app shell, and `?as=public` the bare page

**Id:** 70c80e4f-bf45-430d-beb2-7abbab2c8e4c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's words of 2026-11-01 on the card tsk-jj1tfre7n6zb (logged out sees what logged in sees, read-only); the plan the lead approved
**See:** public-pages.md#a-public-page-is-a-row-of-public_page-served-by-the-app-shells-route — 1e42dae2-4d67-4f1d-80b7-b2bb4aecfc3b — as of 2026-11-02
**Revisit when:** the shell's scripts grow slow enough that the page's text is what most visitors read

A public address now serves the shell with the row's title, description, share tags, canonical link and text
placed in it, so a crawler and a reader without scripts still read the page and the dashboard takes over at the same address.
The row, its removal and the sitemap stay as they were; a page is still a row, and the decision between page and
shell still falls in the shell's route. A failed read of `data` leaves the page's text standing instead of the login.
The marker on the shell counts for the first drawing only; a later visit to the login inside the same load is the
login, not this page. Superseded for `?as=public` by c0868c32 (2026-11-12): it answers the page in the frame of the
pages without a session, no longer bare. The answer inside the shell is unchanged.

**Rejected:** a separate address for the app view (two addresses for one thing, as a forge has one); a script tag in
the stored page alone (the bare page's policy allows no script, and the row would hold the shell's file names).

## Inside the shell the stored page waits invisible for the dashboard's page, at most 3 s

**Id:** 6fae1f6f-c1c2-46b2-9d72-03efbfea5417
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-777vkhtzmq6f (the maintainer saw the old layout for about a second on prod after the redesign of tsk-9482zxza3gs3, 2026-11-15); the lead's choice of 2026-11-15 between the options the card's coder put
**See:** public-pages.md#a-visitor-gets-the-stored-page-inside-the-app-shell-and-aspublic-the-bare-page — 70c80e4f-bf45-430d-beb2-7abbab2c8e4c — as of 2026-11-15
**Revisit when:** the organisation pages are rendered in the dashboard's design too, or the dashboard's first view of a public page takes longer than about 3 s

The redesign drew a signed-out public page in the dashboard only (`web/js/visitor.js`), while the stored row,
which the shell carries for crawlers and readers without scripts, kept the plain layout. A visitor saw that
layout first and the page in its frame after the reads of the first view. `page_in_shell` now puts the row's
text in a `.hub-page` that `web/css/app.css` keeps invisible; the first view replaces it. Where nothing replaces
it (no script, or a failed read keeps the hub's page), it shows after 3 s, by a CSS delay that needs no script.
3 s lies above the first view's usual time (about a second on prod) and below a wait a reader would take for
a broken page. The text stays in the HTML, so a crawler reads what it read before. The price is an empty area
for that moment instead of the flash.

**Rejected:** the hub rendering the new design itself, so the first paint is the final page (the design twice,
in Python and in the dashboard, kept in step), for now: the maintainer chose it on 2026-11-15 as its own card,
tsk-zhyqdtt5v59c, and this delay is the fix until it lands; the stored
page shown in the landing's stylesheets at once (a project's page would still change from the stored layout to
the hero, and the dashboard's frame adds and removes those stylesheets itself); hiding it with no time limit (a
page whose script fails would stay empty).

Since PR 3 of tsk-zhyqdtt5v59c (2026-11-15) this holds only for a page not yet in the dashboard's design;
one in it stands in the shell at once (2388f990). Since PR 4 of that card (2026-11-16) the person and agent
pages are in that design too, so the wait is left for the organisation pages alone; this entry's first
trigger fired for the person and agent pages and was narrowed to the organisation pages.

## A page in the dashboard's design stands in the shell at once

**Id:** 2388f990-a551-4e46-ba59-a24540facba7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's agreement to the plan of card tsk-zhyqdtt5v59c (PR 3 of 4, 2026-11-15); contract `docs/api.md` §16.9 ("the frame's stylesheets (§16.7.5) linked there too") and §16.7.5; `shell.page_in_shell`, `frame.frame_sheets`, `render.designed`, `web/js/site-chrome.js` (`sheets`); `hub/tests/test_public_pages.py`, `web/tools/e2e.py` (`public_first_paint_round`), `web/tools/smoke.js` (the skeleton comparison)
**See:** public-pages.md#the-hub-renders-the-public-project-pages-in-the-dashboards-design-as-a-pure-function-of-their-data-one-stylesheet-home-a-format-guard — 5262b6b7-c4bf-472e-9a05-06f1a139a177 — as of 2026-11-15
**See:** public-pages.md#inside-the-shell-the-stored-page-waits-invisible-for-the-dashboards-page-at-most-3-s — 6fae1f6f-c1c2-46b2-9d72-03efbfea5417 — as of 2026-11-16

Once the hub stores a page in the dashboard's design (5262b6b7), the shell carries it as the first paint instead
of hiding it: `page_in_shell` leaves out the `.hub-page` wrapper for such a page, links the frame's three
stylesheets by their versioned addresses at the head's end, after the dashboard's own sheets where
`site-chrome.js` appends them too, and marks the root `public-frame`, as `site-chrome.js` does when it enters
the frame. The dashboard then takes those links over instead of adding its own (it adds one only where the head
has none for that file), so each sheet loads once; leaving the frame, even before it ever entered it, turns the
shell's links off with its own, since landing.css styles the whole document. It draws the same structure over
the page; smoke compares that structure with the hub's skeletons, element by element. A page not in that design
keeps the 3 s wait of 6fae1f6f: since PR 4 of the card (2026-11-16), when the person and agent pages joined the
design (`public_design.profile`), only the organisation pages. `render.designed` knows a page of that design by
its opening, the project views' `view-visitor public-view` or the profiles' `view-visitor public-view profile-view`.

**Rejected:** dropping the wait for every page at once (the person, agent and organisation pages were then
still in the old layout, so they would have flashed again; the organisation pages still are); the dashboard asking for the sheets
without `?v` as before, beside the shell's versioned links (each sheet loaded twice, and the rules of two
copies applied in turn).

## The public Why is a stored row, an exception to "the export stays in memory"

**Id:** aed779e9-be9c-40d2-a7ea-217cee06e470
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's decision of 2026-11-02 on the card tsk-jj1tfre7n6zb
**Revisit when:** the export's read must reach every replica at once, which a read per process does not do

The view keeps counts, the family's links and attention titles of a public repository in `public_page`, beside
the other views. Its export is read ahead of the interval render with the instance's token alone, in a cache of
its own, because the members' cache may have read with an owner's grant. A render stays off the network, as it
runs in a transaction. The price is a view up to one interval old; a repository turning private empties it with
the look that finds it. Each replica holds its own read and only one renders a pass, so a render with no read, or
an older one by `observed_at`, keeps the stored view instead of emptying it, and every process reads once at start.
A failed read keeps it too, as a failure says nothing about the export; a read that finds the repository names no
export any more empties it.

**Rejected:** answering `why` at request time from the memory cache: §11.3 would stay untouched, but the route
would need a rule for the one kind without a row, and search engines would lose the page.

## The stored public Why names its repository and is kept only for the current one

**Id:** 3d16a8b6-8125-446d-8d4a-2ae31e826e78
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 "Why"; the plan the lead agreed on the card tsk-7zwnra89t5a3 (seq 206930); review A2470 (the guard for a project with no repository); `public_project_views.why_data`
**See:** public-pages.md#the-public-why-is-a-stored-row-an-exception-to-the-export-stays-in-memory — aed779e9-be9c-40d2-a7ea-217cee06e470 — as of 2026-11-24
**Revisit when:** `public_page` gets columns per view, or a migration touches the stored Why rows anyway

The view's data carries `repository_url`, the repository its export was read from, and `why_data` keeps a stored view
only while the project names a repository and it is that one. A process with no read of the current repository (a
restart, a switch to another public repository) shows nothing until it reads it. A view stored before the field names
none and is kept by no process.

**Reason:** aed779e9 lets a process without its own read keep the stored view, which after a repository change would
show the old repository's counts and titles under the new one. Comparing on read covers every way the repository
changes and every restart, and needs no migration.

**Rejected alternatives:**
- A column for the repository on `public_page`: it needs a migration for one view's data.
- Clearing the stored view in the project PATCH that changes the URL: it misses a process that restarts with no read,
  and any other path that changes the repository.

## An organisation's page reads none of its members

**Id:** 3f7a9d24-6c1e-4b58-9e02-7d41c8a5b6f3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9; the build on the card tsk-jj1tfre7n6zb

`render_org` does not query `org_member`, so a mistake there cannot name one. An organisation without a page has no
row, which makes a private organisation and an unknown handle the same `not_found`. A project moved to another
owner has its page turned off rather than appearing under the new one unasked.

**Rejected:** a list of the organisation's members with public profiles: §16.9 says who belongs to it is not public.

## A card has its own page at its dashboard address, with its text

**Id:** e3bcdf82-e7f1-447d-becd-43171c8cd513
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer to req-0qvbrqwddkc6 of 2026-11-02 (a card's text public, as an issue on a forge); the plan the lead approved on tsk-1g5f436h6ez1
**See:** public-pages.md#a-visitor-gets-the-stored-page-inside-the-app-shell-and-aspublic-the-bare-page — 70c80e4f-bf45-430d-beb2-7abbab2c8e4c — as of 2026-11-02
**Revisit when:** card writes grow slow enough that a render per write shows

A card of a project with a public page is a third kind of page, `card`, at `/{owner}/{slug}/tasks/{id}`, the address
a member opens, and the Board links each id to it. It carries the title, status, label, the holder as the Board
names them, and the body as Markdown without raw HTML (`ugc`, as the project's About). A `security` card has a page
only once it is `done`, a held card none; the moderation paths and every card event call `touch` for it, as they do
for the Board, so the page follows the card in the same transaction. History, requests and links stay out. The notes
were left out at first, as the side that could be widened while the maintainer had not decided; they followed the
same day (see the next entry). Naming the holder as the Board does ties the page to the holder's profile: a person's
change renders the card pages held by them or their agents (`pages_of_member`), and an agent's name or a membership
change renders the project, whose dependents are all its cards.
Every card of the project has a page, also a closed one older than the Board's 30 days or beyond its limit: an
issue stays at its address after it is closed, and a link from a mail or a commit must not break when the card
leaves the Board.

**Rejected:**
- The text on the Board itself: the Board would carry up to 200 bodies per column, and a card would have no address
  to link from a mail or a commit.
- Rendering every card of the person's projects on a profile change, as a project's `touch` would: most of those
  cards do not name the person.
- Pages only for the cards the Board lists: a card would lose its address 30 days after it closed.
- A separate public address such as `/{owner}/{slug}/cards/{id}`: two addresses for one card, against the rule
  that a public page has the address a member opens (§16.11).

## A card's notes are public on its page, as comments under an issue

**Id:** 9e1bb9f3-01aa-4629-82ff-74d340febbd7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-02 on tsk-1g5f436h6ez1 (notes in open projects are public; memory stays private and holds what is sensitive); the plan the lead put on tsk-3w6mf8v40jeh
**See:** public-pages.md#a-card-has-its-own-page-at-its-dashboard-address-with-its-text — e3bcdf82-e7f1-447d-becd-43171c8cd513 — as of 2026-11-02
**Revisit when:** a card's notes grow long enough that its page needs paging

The card's page lists its notes oldest first, each with its author named as the Board names a holder, its date, its
state once resolved, and its body as Markdown without raw HTML. A redacted note keeps its place and shows as removed;
neither its text nor the redaction's reason is published, since a reason may repeat what was removed. A resolved
note shows its state but not its `resolution` (who, when, why): the reason is written to the note's author and
the card's people, as a redaction's is, and the state alone says what became of the note. A note's own
events (`note_added`, `note_resolved`, `note_edited`) and its redaction call `touch` for the card, and an author's profile change
reaches the page through the person's dependents, as a holder's does. Notes have no moderation target of their own:
they follow the card's hold and the `security` rule with it.
An edited note shows its new text with "edited by", the editor named as an author is, the date and the edit's reason;
the old text is gone with the render in the same transaction (`context/cards.md` 0e6b3b31). Unlike a redaction's
reason, an edit's reason is published: the maintainer decided it is shown with the edit mark to every reader, and its
writer knows that, while a redaction's reason is written for the members (2026-11-02, tsk-bj9yb4d8f2cg).

**Rejected:**
- Only open notes: an incorporated or dismissed note is part of the discussion an issue keeps, and the page would
  change meaning when a note is resolved.
- Showing a redacted note's reason: it is written for the members and may name what was removed.

## A public project shows a snapshot of its ticker and who is online, rendered on a timer, never live

**Id:** 65c0167c-f61c-419a-9506-8d9453edd482
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-02 on tsk-hsq3ns8ryd7d (visitors see what is happening as a snapshot, no live connection; humans shown online too); the plan the lead approved on that card
**See:** public-pages.md#a-card-has-its-own-page-at-its-dashboard-address-with-its-text — e3bcdf82-e7f1-447d-becd-43171c8cd513 — as of 2026-11-02
**Revisit when:** the load test of the live ticker for visitors has run

The project's page carries the newest ticker items a visitor may read and who is online, decided in the hub per
item by the card page's rule: a merge only from a repository last seen public and only when every linked card has a
page; a decision only on such a card; deploys, releases, notes, renames and jour fixe reports never, since their
text names what the card rule does not cover. `public_snapshot.Worker` renders every public project page again every
`MAITY_PUBLIC_PAGES_SNAPSHOT_MINUTES` under one `worker_runs` claim; presence is read at that moment. A card change
that may take a ticker item off renders the project page at once, so a removal never waits for the timer; a new
item waits for it. Who is online is counted as the names are shown: a member the page does not name (a profile
under a hold, a person who keeps their online status off) is not counted either, since a count beside the names
would point at them; the contract always said so, and the hub counted them until the online switch's change. Until 2026-11-24 a decision's text kept
the card's title from the moment it was decided, since a ticker item is stored text, and a later rename did not change it;
since then the page builds the text from the card as it is now (the entry on a decision's current title, below).

The load grows with the page cache, not with connections: a visitor reads a stored row behind the public cache and
reloads to see more, and the hub's cost is one render per project per interval, whatever the number of visitors.
`data.online.as_of` changes with every render and is stored with it, while the HTML, its ETag and the sitemap's date
change only with what the page shows.

Because that render repeats for every public project on the timer, its reads are per page, not per item (card
tsk-8bckx5n50193, audit round 6; the prod load test of 2026-12-03 found the nodes' CPU the limit). The holds on all
the members' and agent owners' profiles are one read (`public_people.held_profiles`, `in_standing` for the account
columns); the agents' public projects one read and `served_of` once (`public_agents.memberships_of`); their latest
sessions one read (`latest_sessions`); the cards of every ticker event scanned one read plus one of their holds
(`public_snapshot._Cards`), the decision's current title taken from those rows; and who is online is judged on the
membership rows `members` read (`Person.row`), not read again. The person page's agents use the same helpers. On
SQLite, one project page with 3 members, agents and ticker items of each kind took 59 statements and with 12 took 136;
batched, 41 for both. A person page with 3 and with 12 agents took 37 and 118; batched, 15. The pages are byte for
byte what the per-item reads rendered: `tests/test_public_render_cost.py` pins their digests, taken at 046a4d3b,
and fails on the per-item form for the counts. `latest_sessions` is the hub's first window function
(`row_number() OVER (PARTITION BY agent …)`, on SQLite 3.25+, PostgreSQL and MariaDB 10.2+): reading every
session of every agent and keeping the newest in Python grows with the agents' history, and a query per agent was
the cost being removed. Across `chunks.CHUNK` batches of memberships the newer of two firsts wins in Python, by
(`started_at`, id), which only differs from the database's order on equal start times. `public_people.served` and
`latest_session` for one stay as single reads: the people route and several tests fake `moderation.hold`, and
`served_of` is `served` for many by the same columns. Reusing the membership rows means who is online is as of the
members read, a moment earlier in the same render, which the shared read already decides for who is named.

**Rejected:**
- A live connection for visitors (a stream or polling the ticker): its load grows with every open tab, and it waits
  for a load test.
- Rendering on every ticker item and presence change: presence changes all the time, and every agent's heartbeat
  would render a page.

## A card event renders only the project's own page, and only when it may take a ticker item off

**Id:** 721bcdfa-9464-4b57-b885-a1455f5adbb8
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** production incident of 2026-11-03 after the deploy of `634f0f60`: `lock_project` waits on the maity project ended in statement timeouts (57014, 503); the holder was idle in transaction with in_state 0 s while its age grew, its last statement the `moderation_hold` read of a card page's render; the lead's go on this fix the same day; the review of #1277 (the member events as a follow-up, card tsk-2k10yf9w7kzw)
**See:** public-pages.md#a-public-project-shows-a-snapshot-of-its-ticker-and-who-is-online-rendered-on-a-timer-never-live — 65c0167c-f61c-419a-9506-8d9453edd482 — as of 2026-11-03
**See:** public-pages.md#a-page-is-rendered-again-in-the-transaction-that-changed-its-input-by-a-registry-of-kinds — b7a13a49-7c56-49d6-bc18-4622b21d0077 — as of 2026-11-03
**Revisit when:** the API can set the `security` label or move a card out of `done`, or another input of the ticker's card rule appears

`events.emit` holds the project row (`lock_project` is its first statement). For a card event of a public project
it renders the Board and the card's own page as before, and the project's page only when the event may take a
ticker item off: a label change, or a status change of a `security` card (`_hides_ticker_entries`, the two inputs
of `public_cards.shown`; a hold is `moderation.apply`'s). That render is `touch(..., dependents=False)`: the
project's own page, none of its dependents, since only that page shows the ticker. Everything else reaches the
page with the snapshot worker. Through the API this render does not happen today: `security` is not a label the
API sets, and `done` has no way out; the rule guards imported cards and a later change of either.

**Reason:** from the ticker's change on, every card event except a creation called `touch(conn, "project", …)`
with its default `removal`, which renders the project's page and every dependent at once: the views, the org,
the agent and person pages, and every card page of the project. On a project with many cards each claim,
report or edit made hundreds of short queries inside the transaction that holds the project row, and every other
write to the project waited behind it. Single-server setups are affected the same way; nothing here is opt-in.

**Rejected alternatives:**
- Rendering the project page with its dependents on every card event (the state before): the incident above.
- Dropping the at-once render and leaving every card change to the snapshot worker: a removal from a public page
  never waits for a timer (`docs/api.md` §16.9), and a hold or an imported `security` card still needs it.
- Rendering after the commit, outside the lock: the removal belongs to the transaction that changed the input
  (b7a13a49), and a second transaction after the commit could fail and leave the page stale. Taken up since in
  a form that answers both (deafb243): the removal still deletes the pages in the writer's transaction, and
  only the render follows the commit.

The member events take the same path with one filter (tsk-2k10yf9w7kzw): a `member_updated` whose `changed`
fields are all in `events.UNSHOWN_MEMBER_FIELDS` renders nothing. These are the language (one event per project of
the person, each under that project's row), the line consent, and a dormant instance or outage policy, which only
change who is online and so wait for the snapshot. Every other member change, a join, and an update that names no
`changed` fields still renders the project page with its dependents, since a member's name stands on the card
pages they hold; narrowed since to the card pages that name the member (fe966f9c-3557-4473-a0d6-14aa4d714a43).
Rejected: naming the fields a page shows instead (an allowlist), because a field added later
would silently leave a stale name on a public page; a field missing from the list only costs a render.

## A public decision entry shows its card's current title, and a title edit renders the page

**Id:** 36da28f1-a262-4e25-a93d-b087baa386d3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.9 "Recently"; the plan the lead agreed on the card tsk-7zwnra89t5a3 (seq 206930); `ticker.decision_text`, `public_snapshot._text`, `events._hides_ticker_entries`
**See:** public-pages.md#a-public-project-shows-a-snapshot-of-its-ticker-and-who-is-online-rendered-on-a-timer-never-live — 65c0167c-f61c-419a-9506-8d9453edd482 — as of 2026-11-24
**See:** public-pages.md#a-card-event-renders-only-the-projects-own-page-and-only-when-it-may-take-a-ticker-item-off — 721bcdfa-9464-4b57-b885-a1455f5adbb8 — as of 2026-11-24

The public snapshot builds a decision entry's text again from its card as it is now (`ticker.decision_text`, the one
function the ticker item's stored text also comes from); a merge keeps its stored text, the forge's own title. A
`task_updated` with `title` among its fields renders the project's own page at once, like a label change, so an old
title is not served until the next snapshot. The members' ticker keeps its stored text. This replaces what 65c0167c
had left so, where a rename did not reach the page.

**Reason:** a title is edited to fix it, sometimes because it said too much; the public page should not keep what the
card no longer says.

**Rejected alternative:** dropping the decision entry from the page when the card's title changes: the decision itself
would vanish from Recently for a change of wording.

## A member change takes off and renders only the card pages that name that member

**Id:** fe966f9c-3557-4473-a0d6-14aa4d714a43
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-m65g76c979jk: on maity.team on 2026-11-12, `DELETE /agents/{id}?cascade=true` took 56.86 s in the maintainer's browser, its `Server-Timing` 31,871 statements and 44.7 s in the database (relayed by the lead in seq 118556); measured locally with public pages on, every card of the project added 17 statements to the delete (5 cards 412, 20 cards 667), and none with this change (330 for both); the lead's go for a set-based fix with the same result (seq 118556); `public_cards.render_card` names only the claim holder, the notes' authors and their latest editors
**See:** public-pages.md#a-card-event-renders-only-the-projects-own-page-and-only-when-it-may-take-a-ticker-item-off — 721bcdfa-9464-4b57-b885-a1455f5adbb8 — as of 2026-11-12
**See:** public-pages.md#a-page-that-shows-people-is-rendered-again-with-them-through-dependents-and-the-member-events — dd4a04fc-9382-4966-b77e-0d9aba7c9fcb — as of 2026-11-12
**Revisit when:** a card page shows a member in another way than as holder, note author or note editor (an assignee, a mention, a reviewer)

A `member_joined` or shown `member_updated` of a public project still touches the project's page with its
dependents, but the dependents are `public_projects.member_dependents`: the views, the organisation, the
agent and person pages as before, and of the card pages only those that name the member under any membership
the principal held in the project (`public_cards.naming`: claim holder, note author, latest note editor; the
editor is in JSON, so the project's few edited notes are matched in Python, as for a person's cards).
`events.emit` hands that list to `public_pages.touch` as `others`, read only when pages are rendered at all.
A removal and an isolation give the member's cards back (`isolation.release_claims`) before their event, so
the holder is no longer there to be found: a card that left `in_progress` or `blocked` (back to its status
before the block, isolation.md, tsk-swb2jdknx6ev) is rendered by its own status event, and one that kept its
status (`review`, `open`) is touched by `isolation.tell_released` after the
member's event, under the project lock that event took (a review found the gap on #1700; a test holds both).
Every page that named the member is still taken off in the writer's transaction and rendered after its commit;
every other card page is left as it is, since it shows nothing of the member. A test holds the statement
count of a profile's deletion independent of the project's cards.

**Reason:** a project's dependents include every card page, so each member change in a public project locked,
deleted and re-rendered every card page of the project in the request: with about 1,850 card pages the
deletion of one agent profile sent 31,871 statements, and the same held for every removal, join and shown
change of a member. 721bcdfa had already taken card events off this path; its last paragraph kept the member
events on it because a member's name stands on the card pages they hold, which is true only of those pages.

**Rejected alternatives:**
- Removing all dependents in one statement and rendering them in the background: a removal would no longer
  be back when the answer arrives (deafb243), and most of those pages never changed.
- Leaving the card pages to the snapshot worker for member changes: a removed name would stay on a card page
  until the run, which §16.9 does not allow for a removal.
- Narrowing by the `changed` fields of the event: 721bcdfa rejected an allowlist of shown fields, and the cost
  is in the number of pages, not in which field changed.

## The cards that name a member are found by one pair of readers, each caller keeping its own selection

**Id:** 955cf355-ba91-43a9-85a5-3b4363056049
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-qq4y8kw23jrz, point 10 of the clean-up audit of rendering and stored public pages (tsk-hgnbapyw7hnh, read at 80647565) and the lead's go for a local implementation of 2026-11-27; review A2805 of 2026-11-28 (statement counts when mine is not empty, and when the editor's project mapping is read); `public_cards.naming`, `public_projects.pages_of_member`
**See:** public-pages.md#a-member-change-takes-off-and-renders-only-the-card-pages-that-name-that-member — fe966f9c-3557-4473-a0d6-14aa4d714a43 — as of 2026-11-27
**Revisit when:** a card page names a member in a further way (an assignee, a reviewer), or a membership's project is made to agree with its card's project by a constraint

`public_cards.naming` (the card pages to take off and render for one member's change) and
`public_projects.pages_of_member` (the same for a person) each had their own queries for the cards whose page names
a membership: as claim holder, as the author of a note, or as the latest editor of a note. They now share two
readers in `public_cards`: `held_or_noted_by` and `edited_by`. The two callers do not share one membership-id
strategy: `naming` still freezes its membership ids once, and `pages_of_member` still freezes mine for the editor
while holder and author re-read memberships. That is not the same as when the editor's project mapping is read,
which is described with `pages_of_member` below.

`naming` reads the principal's memberships in the one project, active or not, and returns if that set is empty.
The same ids then go to the holder, the authors and the latest editors of that project's cards. A frozen
collection is cut at `chunks.CHUNK`. On a one-chunk set this is one statement when empty (the membership read)
and four when not (ids, holder, authors, edited notes).

`pages_of_member` keeps the former order of statements: the public projects first, then mine (the person's and
their agents' active memberships in a project with a page), then the editors of cards in those projects, then
holder and author. The membership selection for the editor is still frozen at mine, as it already was. The
project mapping that filters the edit scan is not read at the same moment as before: the former editor SQL
re-read `project_id` for those frozen membership ids during the edit scan. The new code reads `id` and
`project_id` together in the mine statement and uses those stored project ids, even on a one-chunk set. Neither
the former subquery nor the new mine read re-checks active, owner or project visibility at that point. A normal
membership removal keeps the row and its `project_id` (it only clears `active`), and no supported project move
or hard deletion was found, so the lists agree on unchanged data; this is a documentation distinction, not a
change of which pages are selected. Holder and author take a SELECT of the person's active memberships (any
project) as a subquery, re-evaluated in each of those two statements as the former joins were, for cards of a
project with a page. There is no frozen holding set and no extra statement to load one. When mine is not empty
the statement count is four plus one edited-notes statement per distinct-project chunk: five on a one-chunk set
(projects, mine, one edited-notes read, holder, authors), and nine when ten distinct projects are cut at
`CHUNK=2`. When mine is empty the edited-notes read is skipped, so the path is four statements; the former
query always ran that read and was five.

`edited_by` matches the editor in Python from one read of the edited notes for a given card filter; a further
membership chunk does not scan the notes again, a further project chunk (the card filter) does.

When an IN list is split into more than one chunk, each chunk is a new statement and, under PostgreSQL READ
COMMITTED, a new snapshot, where the former query used one statement and one snapshot for the whole list.
For `naming` that is a further holder statement and a further author statement per extra membership chunk
(the edited notes stay one read). For `pages_of_member` that is a further edited-notes statement per extra
project-id chunk (holder and author stay one statement each, with no bound list). No membership read happens
between those chunks: `naming`'s ids are already frozen, and `pages_of_member`'s editor project ids already
come from the mine rows. A concurrent change of a card or a note between those chunks can make a later chunk
see a different world than an earlier one. The default `chunks.CHUNK` is 500, so this window only opens when a principal has hundreds of memberships
in one project (`naming`) or a person is in hundreds of public projects (the editor's project list). It is
accepted because an uncut IN list hits the engine's limit on bound parameters, and a window of the same class
already stood between the successive statements of both former callers (holder then author; mine then edited
notes then holder then author). A test holds the ordered statement kinds and the counts with a lowered CHUNK,
and the bound-parameter cap on a fresh SQLite connection.

The result is the same list as before on an unchanged data set, in the same order (naming sorted, the person's
pages the projects first and the cards by id); the pages that need a render, the order and the public routes are
unchanged. The existing removal query-count gates are unchanged.

**Reason:** the two copies of the queries and of the JSON scan could drift: a removal of a member's pages depends on
`naming` finding every card that names them, and a person's pages on `pages_of_member`, so a rule changed in one
place would leave a name on a public page or render pages for nothing, and nothing would fail. The editor stays a
Python match of one read of the edited notes, since the JSON comparison is not portable in SQL across the engines
and a read per membership or per chunk of membership ids would scan every edited note again. `naming` still
freezes its ids once, as it already did, so a concurrent removal cannot make its later statements see a different
set than the first read. `pages_of_member` still freezes the editor's membership selection at mine, as it already
did, and still lets holder and author re-read memberships, as its former joins did. The editor's project ids now
come from that same mine read, rather than from a second lookup of `project_id` for the frozen ids during the
edit scan, which is the distinction above. The IN lists are cut at `chunks.CHUNK` so a person with many agent
memberships does not pass the engine's limit on bound parameters (`mine` was such a list, and `naming`'s frozen
ids can be, once former rows of the same principal are counted). A first cut on this card froze a holding set for `pages_of_member` as well and described that as
what both callers already did; that was inaccurate for this caller, whose former holder and author joins
re-read memberships in each statement, and it added a sixth statement and moved those two snapshot boundaries.
The hybrid form restores that caller's former order, and the one-chunk cost when mine is not empty (five
statements). A test holds these statement counts, the ordered kinds, and the former lists.

**Rejected alternatives:**
- One list of membership ids for both callers, as the audit proposed first: the person's queries do not select the
  same way for holder or author as for editor (a membership of theirs in a project without a page still names a
  card of a project with one, the editor only counts in a project with a page and for that project's cards), and the
  card's project is not implied by a membership id, since the tables do not tie a holder, an author or an editor to
  the card's project. With the data the hub writes the two selections agree; a test holds the shared form to the
  former queries on a world where they differ, so that unifying them is a decision of its own.
- Passing the memberships as a subquery in both callers, including `naming`: it moved `naming`'s snapshot
  (each statement would re-read memberships) and raised the empty path from one statement to three. A
  concurrent removal could then make `naming` disagree with its former result.
- Freezing a holding set for `pages_of_member` as well (the first cut after the subquery form): it moved the
  holder and author snapshot boundaries (those statements no longer re-evaluated memberships as the former
  joins did) and raised the one-chunk non-empty path from five statements to six.
- Comparing the editor in SQL with the engine's JSON operators: the three engines differ, and the page's own rule
  (`render_card`) reads the JSON in Python.
- Folding the cards each caller already hands to `_dependents` into the same change: the card is only the shared
  collection; which pages a change touches, snapshot batching and Explore stay as they are.

## A person can keep their online status off the public pages; their projects' pages then neither name nor count them

**Id:** 54823a3a-96be-4484-9689-8059201b1bb3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer of 2026-11-02 on request req-jkqzzy638k10 (an open project may name who is online, but a person must be able to turn that off in the settings); the maintainer's answer the same day on request req-dv6p6588avjn (option b: a project's page neither names nor counts a person who turned it off, the instance-wide counts still count them); the lead's choices on card tsk-my5gvj4warte the same day (the switch covers the person only, not their agents), which the maintainer approved; the maintainer's answers of 2026-11-03 on requests req-h6z5ddvkeest (the registration note names the switch) and req-yv0z4eq2pwk2 (`people_online` keeps counting, and the account says so); contract `docs/api.md` §16.9 ("Online on public pages")
**See:** public-pages.md#a-public-project-shows-a-snapshot-of-its-ticker-and-who-is-online-rendered-on-a-timer-never-live — 65c0167c-f61c-419a-9506-8d9453edd482 — as of 2026-11-02
**Revisit when:** the maintainer wants the switch to cover a person's agents, wants `people_online` to leave them out after all, or a project's page gets another count of who is online

`human.public_presence` (default `true`) is set in Your account next to `public_profile`. While it is `false` the
snapshot's Online on the person's projects leaves them out entirely: no name, and not in `online.humans`. The
landing page's `people_online` still counts them: it covers the whole instance and names no project; the badge
counts agents only. Turning the switch off takes the person off at once, as every
removal from a public page is; turning it on waits for the next snapshot. The switch never covers the person's
agents: an agent is public work, named by its handle like everywhere else on the page. Since the switch starts on,
the note under the display name at registration says so before the account exists, beside the public profile
(the maintainer's decision on request req-h6z5ddvkeest, 2026-11-03, card tsk-en9mm6x2v3s0).

Known and left so: the landing page's number and the sum of the project pages' numbers can differ by the people who
turned the switch off. On an instance with a single public project whose landing page shows `people_online` (a
self-hosted instance, typically), that difference is at most the number of members online with the switch off
(exactly that when every human of the instance is a member of that project), and when there is exactly one it can
be that person; the two numbers are computed on different timers, which blurs it but does not
close it (found in the review of the contract). The maintainer decided on 2026-11-03 (request req-yv0z4eq2pwk2)
that `people_online` keeps counting them, and that the note under the switch in the account says so: the start
page's number still counts you, without your name (card tsk-en9mm6x2v3s0).

**Rejected:**
- Counted, not named: "humans online" minus the names shown is exactly the one person who turned it off, however
  many members a project has (found in the review of the contract); the maintainer chose to leave them out of the
  count instead.
- Leaving the person out of the instance-wide counts as well: no project is named there, so nothing points at
  anyone, and the landing page would need a filter of its own.
- A second switch for the person's agents: not wanted now; the lead puts it to the maintainer.

## The hub's own signed-out pages take their frame from one function, and `/explore` is in the frame's language

**Id:** cb025c0e-ce40-4638-bd81-e8034e3e66e7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-tp97v64vpy5z (step 2 of tsk-zp0vqj9wm37x), the lead's build order of 2026-11-12 ("one shared signed-out frame … from the shared parts in render.py, not copied per page") and the lead's go on the plan for its first pull request; the started branch agent-d/kg22-explore-layout, taken over; contract `docs/api.md` §16.7.5, §16.9
**See:** https://github.com/oliver-zehentleitner/maity — 41837936-d085-4592-88d7-b1708a8b4b3a — as of 2026-11-12

`frame.public_frame(model, lang)` builds the header, the footer, the stylesheet links and the inline fallback of
a page the hub renders itself, from the model of `chrome`. The legal pages, the mail link pages and `/explore` use
it; `render.framed_document` puts a page's content in it. The following pull requests put the stored public pages
on the same frame. `/explore` takes its words from the catalogue's `explore` section in the model's language,
and English where the catalogue has no words in that language; the frame then says its own `lang`.

**Reason:** the frame's rules already live once in `chrome` (scope.md, 41837936). The parts each page added
around it (the header's links, the button, the two stylesheets and their fallback, and on the mail link pages the
mark without its `style` attributes) were copied into each page, and a page the next card adds would have copied
them again. The legal pages now drop the mark's `style` attributes as well; `public-pages.css` colours it, so they
look the same. A page whose
words come from the catalogue can follow the reader's language like the frame around it, so the two say the same
language.

**Rejected alternatives:**
- One copy of the header and footer code per page (the state before for the legal and mail link pages): the copies
  drift. A change to the mark or to the stylesheets would have to be made in every page.
- `/explore` in English, with the frame forced to English to match (the first cut on the started branch): a
  German reader then left a German landing page for an English frame. With the words in the catalogue there was
  no reason left to keep it.

## The frame's inputs are read by one function in frame.py, and `public, max-age=60` is one constant in landing.py

**Id:** f166b81e-19a2-4f8c-be2e-9388781b1d9e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-tnetc5fgr7pm (the clean-up audit tsk-hgnbapyw7hnh, area 11, items 1, 2 and 4), 2026-11-30; the function moved from render.py to frame.py with the split of card tsk-chrdtzp67af0 (audit item 16), 2026-11-30; `frame.frame_inputs`, `frame.FrameInputs`, `link_frame.framed`, `landing.PUBLIC_CACHE`; `hub/tests/test_frame_headers.py`
**See:** public-pages.md#the-hubs-own-signed-out-pages-take-their-frame-from-one-function-and-explore-is-in-the-frames-language — cb025c0e-ce40-4638-bd81-e8034e3e66e7 — as of 2026-11-30
**See:** public-pages.md#a-stored-public-page-gets-its-frame-when-it-is-served-not-when-it-is-rendered — c0868c32-a98a-46d9-ab65-f6ad9583848a — as of 2026-11-30

What a page in the frame is drawn from (the landing setting, the legal pages served, the counters its sections
name) is read by `frame.frame_inputs(conn)` into one `frame.FrameInputs`; every framed page reads it there (the
mail and registration link pages, the join page, `/explore`, the legal pages and their preview, a stored page in
and outside the shell, `GET /site/chrome`, the maintenance page's kept frame), and the documents of `render` take
`inputs` instead of three arguments. The function imports `landing`, `landing_stats` and `legal` inside its body.
`legal_setting` takes the stored legal setting where the caller has read it already for the page itself (a legal
page and its preview), so it is read once, in the order it was read before. The registration link page answers
through `link_frame.framed` with the link pages' headers (`no-store` among them). The one value
`public, max-age=60` that a route may choose for a visitor is `landing.PUBLIC_CACHE`.

**Reason:** the same three reads stood in eight places, with a NamedTuple of their own in the registration page
and a dict in the maintenance module, and each new framed page would have copied them again. `render` was where
the documents that take the inputs are, and every caller imported it already; since render.py was split, the
function sits in `frame` beside the model it feeds (`chrome`, `_model`), which `render` imports. The imports are
local because `landing_stats` imports `public_projects`, which imports `render`, which imports `frame`, so an
import at the top would be a cycle.
`landing.py` is the lowest module that every user of the cache value already imports; `public_pages`, the more
obvious home, imports `render`, which imports `landing`, so `landing` cannot import it.

**Rejected alternatives:**
- `frame_inputs` in `landing.py`: `legal` imports `landing`, so the same local import would be needed, and
  `landing` is the module of the landing setting, not of the frame drawn from it.
- A module of its own for the frame's inputs alone: `public_pages` imports `render` at the top and would need the
  same local import there; nothing gained over the module of the frame's model (`render` then, `frame` now).
- Keeping the copies (the registration page's `Frame`, `maintenance.frame_of`'s dict, the reads inline in each
  route): the drift the audit named; a page added later copies the reads once more.

## Three shipped assets still name `render` for what is now `frame`'s, so that no page's bytes change

**Id:** f16e5fbb-b865-408a-bde5-99b7dbf0b467
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the split of card tsk-chrdtzp67af0 (PR #2310), whose bar is byte parity of the public HTML; Codex review A3178 of #2310 at bdc77b33 (2026-12-03), which measured the framed HTML, the door and the shell differing from base after comment edits in these files, and identical once the asset versions were put back; `frame._frame_sheet_urls`, `shell.versioned`
**See:** landing.md#the-landing-pages-look-is-the-hubs-own-files-served-from-the-package-under-their-digest-the-page-reads-without-them — 7c22ec9b-0c71-4079-998e-a0900d395ac1 — as of 2026-12-03
**See:** serving.md#the-shell-names-the-dashboards-files-by-version-and-that-request-is-cached-for-good — d427747e-e7f1-4226-a624-5284f8d61103 — as of 2026-12-03
**Revisit when:** a change has to touch one of these files for another reason; it fixes the comment in the same change

Since render.py was split, three comments in shipped files still name `render` for code that is now in
`frame.py`: `hub/src/maity_hub/landing_assets/public-sections.css` says `render.public_frame` (now
`frame.public_frame`), `web/js/api.js` says `hub/src/maity_hub/render.py _frame` (now `frame.py`'s `_frame`),
and `web/js/site-chrome.js` says the frame's model is in `hub/src/maity_hub/render.py` (now `frame.py`). They are
left as they are.

**Reason:** each file's URL carries a version of its content: the frame's stylesheets by `?v=<digest>`
(`frame._frame_sheet_urls`), embedded in a framed stored page and the mail door, and the dashboard's scripts by
`shell.versioned`, embedded with the dashboard's version in the shell. A comment edit changes those pages' bytes,
and the split was to change none.

**Rejected alternatives:**
- Fixing the comments in the split (bdc77b33): the framed pages, the door and the shell no longer matched base
  byte for byte (review A3178); reverted.

## A stored public page gets its frame when it is served, not when it is rendered

**Id:** c0868c32-a98a-46d9-ab65-f6ad9583848a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-tp97v64vpy5z (PR 2 of 4), the lead's go of 2026-11-12 on the serve-time frame and its three
conditions (the stored page stays untrusted data inside the frame, the cache tag covers the frame, the contract says
the frame is applied when the page is served); contract `docs/api.md` §16.7.5, §16.9
**See:** https://github.com/oliver-zehentleitner/maity — cb025c0e-ce40-4638-bd81-e8034e3e66e7 — as of 2026-11-12

`public_pages.answer` puts `frame.public_frame` around a stored page when it answers `?as=public`
(`render.stored_in_frame`). The row of `public_page` keeps the page as `page_document` wrote it. The frame takes
the title, the description, the canonical link and the content out of it by the pattern the app shell already uses
(`render.STORED_PAGE`), and inserts the content unparsed. The answer's `ETag` is the digest of the bytes served,
not the stored row's tag. The policy adds `'self'` for the frame's stylesheets and fonts. A row of another shape
is served bare, as before.

**Reason:** the frame changes with the landing page, the legal pages, the counters, the reader's language and a
deploy of the stylesheets. None of these is an input of a stored page. Applied when served, the frame has one
source, and no page is rendered again for it.

**Rejected alternatives:**
- The frame in the stored page, at render time: every change to the landing page, the legal pages or the counters
  would have to render every stored page again. The frame's language would also be fixed when the page is rendered,
  not chosen by the reader.
- The stored row's tag (with the banner) as the `ETag`: a changed frame would answer `304` to a cache holding
  the old one.

## A stored page carries no inline style: the per-day bars are an SVG sized by attributes, the placeholder a class

**Id:** a08a0c0d-ded2-483c-b509-19bfe49c3705
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-8fk897a9tan8; the lead's instructions of 2026-11-13: an SVG or classes, a hub test against
`style=`, the end-to-end run listening on every stored page, the policy not loosened; found by the Report run of
tsk-w0g9d128wgma; contract `docs/api.md` §16.9 ("The picture"), §16.11
**See:** public-pages.md — c0868c32-a98a-46d9-ab65-f6ad9583848a — as of 2026-11-13

A stored page's body is served three ways: bare, in the frame (`?as=public`), and for a visitor without the query
inside the app shell (`shell.page_in_shell`), until the dashboard draws the page. The first two answer under the
pages' own policy, which allows inline style. The shell answers under the dashboard's `default-src 'self'`, which
refuses it. So the "Cards done per day" bars (`public_projects._per_day_html`, a `<span style>` per day) and the
placeholder of a person without a picture (`public_people.picture_html`) were not drawn there. The bars are now
one `<svg>` whose `<rect>`s take their height, place and colour from attributes, each day's text in its `<title>`.
The placeholder is `pic none size-<side>`, with the sizes in `frame.STYLE` and `public-pages.css`
(`public_people.PICTURE_SIDES`). `test_no_stored_page_carries_an_inline_style` reads every row of `public_page`.
The end-to-end round `stored_pages_policy_round` opens every page the sitemap lists, plus a person's agents
pages, at both addresses, and fails on any refusal.
Since 2026-11-15 (5262b6b7) a project's stored page is in the dashboard's design, which draws no per-day bars:
the SVG has left it, and the rule (no inline style, the guard and the run) holds for that design as before.
Since PR 4 of tsk-zhyqdtt5v59c (2026-11-16) the person and agent pages are in that design too: a missing
picture is the dashboard's letter (`public_design.face`), and `picture_html` with its `pic none` class is gone.

**Reason:** the shell's policy is the dashboard's and protects it. A page that renders the same everywhere without
an exception in that policy is the fix that cannot come back by a new inline style; the test guards the store, the
run guards what a browser refuses.

**Rejected alternatives:**
- `'unsafe-inline'` or the styles' hashes in the shell's policy: it would loosen the dashboard's own policy for
  markup it does not need, and a hash breaks with every bar height (the lead: do not loosen the policy).
- A class per bar height (`h-1` to `h-41`): 41 rules in two stylesheets for what an SVG attribute says directly.
- Leaving the shell's copy unstyled because the dashboard redraws the page: the copy is what a reader without
  script, or before the script, and a crawler sees.

## A stored page's frame has the landing page's theme switch and language row

**Id:** 3ebf3861-2939-45c2-a459-1949ddcf1cef
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-8mkezms3h9xh; the maintainer's decision req-q34v0gr2rbw2 (2026-11-13): the stored pages' frame
and the landing page's are to be identical, the language row and the theme switch both; contract `docs/api.md`
§16.9
**See:** public-pages.md — c0868c32-a98a-46d9-ab65-f6ad9583848a — as of 2026-11-13

`render.stored_in_frame` builds the frame with `public_frame(..., theme=True, query="as=public")`: the header's
`[data-lp-theme]` button, the landing page's one script (`landing.js`, which does nothing else without the landing
page's elements), and the footer's language row, whose links are `?as=public&lang=<tag>`. A language there changes
the frame only; the stored page keeps the language it was rendered in. `FRAMED_CSP` gains `script-src 'self'`, no
inline script. `test_the_frame_has_the_landing_pages_theme_switch_and_language_row` compares the controls with the
landing page's; the end-to-end `stored_page_layout` clicks the switch and reads the row.

**Reason:** a reader moving from the start page to a project's or a person's page should find the same header and
footer, not a frame with two controls missing. The script is the landing page's own file, served by this hub, so
the policy admits only `'self'`.

**Rejected alternatives:**
- The frame without a language row and without script, as built first (c0868c32): one language on the page, the
  content's, and the pages' policy without script. It lost to the decision that the two frames be identical.
- The language row leading to `?lang=` alone: the link would drop `as=public` and a signed-in reader would land in
  the app instead of the page they were reading.

## A project's page data names its members with picture, role and harness; a new picture renders it at once

**Id:** 0e401fc9-0080-4289-8488-cb4a6fb5ad8f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-h822960mytm9 and the lead's go on its shape (2026-11-14) (the data part of the approved mockups' design, its gap list against main
8b7db15f); the mockups' README, point 3 ("add picture and harness to the project data, from the same source") and
point 5; contract `docs/api.md` §16.9
**See:** public-pages.md — 3ebf3861-2939-45c2-a459-1949ddcf1cef — as of 2026-11-14

`public_projects.team_details` adds to each entry of `people` and `agents` the membership's role and, for an
agent, the harness; `render_project` adds the picture, read once for the page with the other members' (entry
`5fc710f7-f9c3-4622-91bb-146baab12f57`, below). The picture follows the member's own page: a person's only
while `public_profile` is on, an agent's always. The role is the one the Team tab shows, and the harness is `public_agents.latest_session` over the
agent's page's projects, the value its own page shows. `online.named` and the agent page's `owner` take the
picture by the same rule. `members` is the length of the Team tab's list, both the members it names and those it only
counts, and stands next to `statistics`, not inside it. Each ticker entry gets `merge`: `{pr, title, author,
areas}` read from the event's own facts, or `null`. `avatars._touch_page` renders, besides the owner's page, every
public project page with the member (`public_projects.pages_with_picture`) and, for a person, their agents'
pages, through `others`, so no card page is rendered for it. The Team and Organisation tabs' `data` take the
picture by the same rule (`public_projects.member_pictures`, one call per render of the views,
`public_project_views.shown_pictures`; tsk-9482zxza3gs3), and `pages_with_picture` names the views with the page.
`test_public_page_data.py` holds the shapes and the renders.

**Reason:** the design draws a team of avatar cards, a "Right now" stack and an "Agent of [picture] name" line.
Without these fields it would need a second request per member, or would parse `text`. A picture follows the rule
of the page that already publishes it, so the data makes nothing public that was not public before. Its address
answers `not_found` from a change on, so every stored `data` that names it is rendered again at once. A session
start (`routes/me_session.py`) renders the agent's public project pages again only when it changes the harness
their data shows (`removal=False`, `dependents=False`): agents resume often, and a render of every such page per
resume costs the public routes their load. Since the harness comes from all of the agent's public projects, a
project's dependents also hold the other public project pages of its agents (`_shared_agent_pages`): one leaving
the public set renders them at once, so none keeps a harness from a session it no longer counts (review P2,
2026-11-14).

**Rejected alternatives:**
- `members` inside `statistics`: that object is §6.22's, reduced, and the count is not one of its counters.
- Rendering the project pages again at every session start, for the harness: a render per resume, most of them
  for no change (the lead's condition, 2026-11-14).
- Leaving the harness to the snapshot worker alone: the page would show the old harness for up to
  `MAITY_PUBLIC_PAGES_SNAPSHOT_MINUTES`, while the agent's own page shows the new one at once.
- Touching the person's page with its dependents for a new picture: those include every card page that names them,
  and no card page shows a picture.

## The hub renders the public project pages in the dashboard's design, as a pure function of their data; one stylesheet home; a format guard

**Id:** 5262b6b7-c4bf-472e-9a05-06f1a139a177
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's choice on req-nsstqtq7za1t (2026-11-15) and the lead's agreement to the plan of card tsk-zhyqdtt5v59c (PR 2 of 4, and PR 4 for the person and agent pages); contract `docs/api.md` §16.9 and §16.7.5 as changed by PR 1 of that card; `public_design.page`, `public_design.profile`, `public_pages.FORMAT`, `public_pages.refresh`, `render.stored_in_frame`, `landing_assets/public-sections.css`; `hub/tests/test_public_skeletons.py`, `hub/tests/test_public_page_format.py`
**See:** public-pages.md#visitors-read-the-app-from-one-route-over-stored-rows-and-the-member-routes-stay-closed — eb7fd1c7-d4f1-478f-b77f-bb6878cd515a — as of 2026-11-15
**See:** public-pages.md#a-stored-page-carries-no-inline-style-the-per-day-bars-are-an-svg-sized-by-attributes-the-placeholder-a-class — a08a0c0d-ded2-483c-b509-19bfe49c3705 — as of 2026-11-15
**Revisit when:** the dashboard gets a build step that could run one template on both sides, or the organisation pages are redesigned and join `public_design`

The stored pages of a project (Overview, Board, Team, Organisation, Why) and of a card are HTML in the
structure `web/js/visitor.js` draws for a visitor without a session: the same elements, classes, order,
`data-kind` and static `aria` attributes, English words from `web/i18n/en.json` under the same keys
(`public_design.WORDS`). Each renderer builds the page's `data` first, then the HTML with
`public_design.page(kind, data, path)`, which reads nothing else; `inputs` stays the digest of the rendered
content. These pages carry no `<style>` (`page_document(styled=False)`): their look is the frame's stylesheets
only. `public-sections.css` moved from the dashboard to `landing_assets/` and is the frame's third stylesheet
under `/assets/landing/`, linked by `frame.public_frame` and by `web/js/site-chrome.js`. In the frame
(`?as=public`) such a page stands in `<main>` as it is, where the dashboard puts its view, not in the stored
pages' column. What the old pages showed beyond the design (the per-day bars, the medians, the per-agent table)
stays in `data` only. Each row's `inputs` is written `f<FORMAT>:<digest>` (`FORMAT = 3` since PR 4 of the
card, 2 before it; a row without the prefix is format 1), the digest cut from the end so the whole stays within the column's 64 characters: widening the column
would have cost a migration for a value that only tells a change from none, and 61 hex digits of a sha256 still do. `refresh` takes every page of a target off when one of them is of a later format and renders none,
so the later version renders it first as a target without a page (deafb243); a row of an earlier format has
other `inputs` and is rendered again. Since PR 4 of the card (2026-11-16) a person's and an agent's page
are rendered the same way, by `public_design.profile` from their `data` (visitor.js's `profileHero`,
`profileBand`, `projectCards`, `agentCards`), and the format went to 3 so a hub of PR 2 never puts their old
HTML back; the organisation pages keep their old HTML and `STYLE`. `test_public_skeletons.py` records the elements and classes of each kind for
`web/tools/public-pages-fixture.json` in `web/tools/public-skeletons.json` (`make -C web skeletons`), the file
the dashboard's side is compared with.

**Reason:** a crawler, a reader without script and the first paint before the dashboard draws should see the
page in its final design, and the dashboard then draws the same structure over it. With the HTML a pure function
of `data`, the two cannot show different things; with one stylesheet, served by the hub, the two sides cannot
style it differently. During an upgrade several versions render the same rows: without the guard an old process
would put the old design back over the new one until the next pass.

**Rejected alternatives:**
- A shared template that both the hub and the dashboard interpret: the dashboard has no build step, so it would
  need an interpreter of its own, and the drift would move into the two interpreters.
- The dashboard parsing the hub's stored HTML: rejected earlier (eb7fd1c7), a page's markup would become an
  interface.
- Keeping the old design in the stored page and letting the dashboard replace it after a wait of up to 3 s (the short-term fix 6fae1f6f, which PR 3 of the card narrows to the pages not yet in this design): every reader saw the page change its design, and a
  crawler and a reader without script never saw the design at all.
- Keeping an old-format row while a newer one exists, or replacing a newer row: either serves a design, or a
  removal, that the running version did not make; taking the target off is what a missing page already means.

## Whether a project has a page is one rule over rows; `served` judges the row it is given

**Id:** 1def6e81-4be2-4e03-8bd7-4426d59407e5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-e37ckp87r9cp (audit round 4: the rule written twice since #1986, five public lists asking it per project); the plan for it and the lead's approval, 2026-11-21; reviews A1831 (the cost of one project) and A1832 (an IN list over every public project), and the fix the review lead agreed and the lead approved, 2026-11-21; `public_projects.served_of`, `served`, `served_among`, `chunks.CHUNK` (was `BATCH`); `routes.projects._refuse_outside_roles`, `agent_owners.effective`
**See:** isolation.md#the-hub-isolates-the-agents-of-owners-who-are-no-member-in-one-pass-called-wherever-its-answer-can-change — 382a0e40-80ae-4b83-a018-7c9b9a49abc0 — as of 2026-11-21
**See:** persistence.md#an-in-list-over-many-ids-is-cut-into-chunks-by-one-leaf-module-chunks — 63ffb6dc-48cb-400d-8692-5466fb7de939 — as of 2026-11-22
**Revisit when:** no caller asks `served` of a project as it will be after a write, or the rule needs a column a list's rows do not carry

Whether a project has a page now (its page on, not archived, under no moderation hold, its namespace owner an
organisation that is not deleted and under no hold, or a human who is active, not deleted and not suspended) is
written once, in `public_projects.served_of(conn, rows)`, which judges the rows it is given in at most four
statements for every `chunks.CHUNK` (500) rows. `served(conn, project)` passes it that one row as it is;
`served_among(conn, ids)` (the stars) reads the stored rows first (page on, not archived, in SQL) and passes those.
The public lists (`/explore`, an organisation's page, a person's and an agent's projects, the landing page's count
of public projects) read their candidates with the columns the rule needs and pass those rows to `served_of`, and
read the full names once (`namespace.full_names`), so they cost the same for 3 projects as for 30
(`hub/tests/test_public_lists_cost.py`). One project costs what it did before: no statement with the page off or
archived, one under a project hold, two for a human owner, three for an organisation. Every IN list these ask
carries at most `chunks.CHUNK` ids. Until 2026-11-22 that bound was `BATCH` here, mirrored from `export.CHUNK`
because `export` imports this module through `reports` and `moderation`; the leaf module `chunks` replaced the
copies (persistence.md 63ffb6dc).

**Reason:** a `PATCH` of a project asks `served` of the project as it will be: `_refuse_outside_roles` passes
`agent_owners.effective` a row whose `public_page` is the one in the request, not yet written. A `PATCH` that
turns the page on and narrows `outside_roles` in the same call must be judged under `anyone`, so the narrower
list is refused while an outsider's agent at work holds a role it leaves out.

**Rejected alternatives:**
- `served(conn, project)` as `project.id in served_among(conn, [project.id])`, the card's first proposal: it
  reads the stored page, so that `PATCH` would be judged by the page as it was and the narrower list would pass.
  `test_a_patch_that_turns_the_page_on_checks_outside_roles_by_the_new_page` fails with it.
- Keeping the rule written twice, once per row and once for a set: the two could drift apart without a test
  noticing, which is what the card was opened for.
- Each list passing ids to `served_among`, which reads their rows again (the first version of this change): one
  statement more per list, so every list with exactly one public project cost one more than before (review
  A1831; measured 2026-11-21, e.g. an organisation's page 7 -> 8, `/explore` 8 -> 9), and `/explore` and the count put the id of every public project
  on the instance into one IN list.
- One IN list over all the ids, unbounded: `/explore` and the landing page's count judge every project with a
  page on the instance, which no per-namespace quota bounds, and past the driver's limit on bound parameters
  (SQLite usually 32766, PostgreSQL 65535) the statement fails ("too many SQL variables" with 250,001 ids,
  review A1832); the per-project calls before could not fail that way. Batches of 500 keep a normal list at one
  statement per question.
- The holds and owners joined in SQL instead of batches, which the agreed fix allowed as well: a join judges the
  stored rows, so `served`, which judges a row not yet written, would need the rule a second time.

**Consequence:** no list costs more than before for one project (measured 2026-11-21 against `main`, org-owned and
human-owned: `/explore` 8 and 7 statements, an organisation's page 7, a person's projects 6 and 5, an agent's 4
and 3, the landing page's counters 11 and 10), and from two projects on they cost less. Past 500 candidates a list
costs one statement more for each further batch of each question, which
`test_the_public_lists_ask_in_batches_of_a_bounded_size` counts with the batch patched to 2 under a lowered SQLite
limit.

## The badge asks the standing a page needs, through `standing_of`

**Id:** ffa4a3e0-2422-4457-838d-b03926e6a955
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §6.20 "When nothing is served"; the plan the lead agreed on the card tsk-7zwnra89t5a3 (seq 206930); `public_projects.standing_of`, `routes.badges._served`
**See:** public-pages.md#whether-a-project-has-a-page-is-one-rule-over-rows-served-judges-the-row-it-is-given — 1def6e81-4be2-4e03-8bd7-4426d59407e5 — as of 2026-11-24

The part of `served_of` that is not the page's own columns (no hold on the project; an owner organisation not deleted
and under no hold, or a human owner active, not deleted and not suspended) is `public_projects.standing_of`, and
`served_of` filters the page's columns and calls it. The badge, which needs no public page, asks `standing_of` after
its own switch and the project's state, so a held project or an owner out of standing gives `not_found`.

**Reason:** the badge shows nothing a page would not, and one function keeps the two from drifting apart, the reason
1def6e81 wrote the page rule once.

**Rejected alternative:** a copy of the hold and owner checks inside the badge route: two copies of one serving rule
drift apart, as the badge had already drifted from the page, which is the bug this card fixes.

The extraction and its reason are confirmed (the agreed plan); the rejected alternative is inferred, since the plan
names none for this point, and it sets the entry's Evidence.

## The page kinds end in one function, `public_pages.page`; the digest inputs stay as each kind had them

**Id:** 1516e07e-b4ed-47d9-8c97-4cbe9e81295e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the clean-up audit of the rendering and stored public pages (card tsk-hgnbapyw7hnh, items 8, 14, 17) and the card tsk-ahf9z6r8x8pa that carries it out; `public_pages.page`
**See:** public-pages.md#the-hub-renders-the-public-project-pages-in-the-dashboards-design-as-a-pure-function-of-their-data-one-stylesheet-home-a-format-guard — 5262b6b7-c4bf-472e-9a05-06f1a139a177 — as of 2026-11-25

The renderers of the person, agent, organisation, project, project-view and card kinds each ended with the same
four steps: the canonical address from the hub's public URL, a SHA-256 over a NUL-joined tuple, `render.page_document`
and a `Page` with `lastmod` now. They are `public_pages.page(hub, path, title, content, inputs, view, data, indexed,
styled)` now: `inputs` is what the kind hashes besides the path and the content (the display name, or the project's
name; the person page adds `on` or `off` for its switch), so every digest is the one the kind had: keeping the digest
avoids a digest-driven rewrite and keeps the existing lastmod when the digests match; the startup render still runs.
The organisation page keeps `styled=True`, the one kind still on the inline stylesheet.
The three other places that built an agent page's address use `public_agents.path_of`, and a kind named
beside its constant (`organisation`, `person`) uses the constant. The Board, Team, Organisation and Why pages
register `public_projects.targets` as their own: the views follow the project's page, so the targets are the same
query, and a second copy could drift from it.

**Reason:** a change to the frame's arguments (a `lang`, a robots rule, the title form) is one place instead of six, and
a kind that differs from the rest (the organisation page's `styled=True`) shows in its call instead of hiding in a copy.

**Rejected alternative:** a helper that hashes the path, the name and the content itself, so that the kinds pass no
`inputs`. The person page's switch is in its digest and its `indexed` follows it. Keeping the digest avoids a
digest-driven rewrite and keeps the existing lastmod when the digests match; the startup render still runs. A
digest that changed for every kind would not skip that startup render; it would only add a digest-driven rewrite
and a new lastmod. Nothing is gained by that in a change that is meant to change no output.

The audit's item 13 (the person page's statistics filter by hand over `STAT_LABELS`) no longer exists on `main`: the
person page's figures come from `public_design`, and `public_projects.stat_labels` is gone, so nothing was changed for it.

## The public pages name their members by one rule: pictures, one read of the members per render, one link, one card, one monogram, one figure list

**Id:** 5fc710f7-f9c3-4622-91bb-146baab12f57
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the clean-up audit of the rendering and stored public pages (card tsk-hgnbapyw7hnh, round 3) and the card tsk-3q4kjw4dn610 that carries it out; the diff of every stored page, its `data` and the answers of the public routes on one world before and after
**See:** public-pages.md#a-projects-page-data-names-its-members-with-picture-role-and-harness-a-new-picture-renders-it-at-once — 0e401fc9-0080-4289-8488-cb4a6fb5ad8f — as of 2026-11-25

Each of these was written twice or more, and each copy could drift from the one the pages are drawn by.

- **Pictures.** The one rule is `public_projects.member_pictures` (a person's only while `public_profile` is on, an
  agent's always); the Team and Organisation tabs and the members view an outsider reads reach it through
  `public_project_views.shown_pictures`. `public_snapshot.online` had a second copy that read `public_profile`
  again, which `Person.profile_on` already holds; it takes the pictures now. `render_project` reads the members
  once (`public_project_views.members`) and hands that read to `online`, to `shown_pictures` (the pictures of
  `people`, `agents` and `online.named` are one read) and to the Members figure (`len`), where it read them twice and
  asked the pictures twice. `team_details` no longer adds the picture, only the role and the harness. The shown
  members of `members` and the humans and agents of `team` are the same set (the same served rule, an isolated agent
  in neither), so no entry changes.
- **Names the views share.** `public_project_views.shown_data`, `holder_data` and `pictured` are public: the
  snapshot and the card pages imported them with a leading underscore.
- **Monogram.** `public_design.monogram(name, slug)` only; the project card on `/explore` passes its slug
  (the last segment of the full name). The second function of `public_projects` is gone.
- **Link or plain.** `public_design.linked(page, inner, cls, plain, attrs, plain_attrs)` replaces the six places that
  chose between a link to a route and a plain element. The fallback element stays what each place had (`span` for a
  name, a face and an organisation node, `div` for a card), and so do the attributes.
- **Member card.** `member_inner` (the picture, the name, the `@handle`, the facts) is the one markup; `member_card`
  adds the dot and the link for the Overview, the Team tab and a person's agents (`team_card` and `agent_cards` only
  say what the facts are), and the organisation node uses `member_inner` and `linked`.
- **Figures.** `public_design.COUNTERS`, `MEDIANS`, `STAT_KEYS` (both, in the order `public_agents.statistics`
  writes the totals) and `PERSON_FIGURES` (the first three counters) are the only lists. `public_projects.STAT_LABELS`
  is gone: its English words were read nowhere, the pages take theirs from `visitor.stat.<key>`. The two counters
  `public_agents.statistics` always fills (`cards_done`, `handovers`) stay named in place: they are a rule of that
  function, not a figure set.

**Reason:** the page's rules (who is named, which picture, which element) change in one place, and a kind that differs
from the others shows in a call (`plain="div"`, a different pixel size) instead of in a copy that was not changed with
the rest.

**Rejected alternative:** one fallback element for every link (a `span` for the cards too), and one card builder with a
switch for each place's shape. The first changes the HTML of every stored project and person page, which every page
digest hashes, so each would be rewritten and dated again; the second needs five switches for the organisation node
(the size, the class, the role after the name, the fallback, no facts) and hides what differs. A module for
`shown_data` and `holder_data` was left out: they read `Person`, and stay beside it. A picture read for the page in
`team()` itself was left out too: `team` is also the source of the names, owners and statistics.

A mechanical change: the stored pages, their `data` and the public routes' answers on one world (people, agents, an
organisation, a second project, cards, an online agent, a profile switched off) are the same before and after.

## Who a public page names lives in one module; `team` is the shown members of that read

**Id:** cc4685d4-6489-4858-bd5e-cb0f490e853f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the clean-up audit of the rendering and stored public pages (card tsk-hgnbapyw7hnh, items 7, 9 and 11) and the card tsk-mtyyaqj39c22 that carries it out; the lead's scope on that card; the diff of every stored page, its `data` and the answers of the public routes on one world before and after; reviews A2755 and A2756 of PR #2246 (the handle order under a PostgreSQL locale), and a run of the team tests on a PostgreSQL database with a locale that weighs the hyphen last; reviews A2757 and A2758 (a membership change between the members read and the order read), and regression tests that fail with the earlier form; reviews A2770 and A2771 (what the shared read does and does not fix, the order of missing profiles)
**See:** public-pages.md#the-public-pages-name-their-members-by-one-rule-pictures-one-read-of-the-members-per-render-one-link-one-card-one-monogram-one-figure-list — 5fc710f7-f9c3-4622-91bb-146baab12f57 — as of 2026-11-25

Who a page names, and how it writes their name, lives in `public_members`: `Person`, `members`,
`person_data`, `shown_data`, `holder_data`, `pictured` and `shown_pictures`, under the public
names they already had. The snapshot, the card pages, the outsider's members view and the
project page import them from there. A module for them was left out of the earlier clean-up
because `Person` stayed in `public_project_views`; they move together now.

`team` is those `members` shows, split by human, each list in the order the database's
`ORDER BY handle` gives their own rows, read as ids for exactly those principals. Hidden
members (a hold, an account not served) stay in `members` unnamed; `team` drops them. An
isolated agent is in neither. `render_project` reads the members once and hands that read to
`team`, to the pictures and to who is online, so who the page names, who the Members figure
counts and whose pictures and presence are looked up cannot come from two membership reads.
The shared read is a shared membership selection, not a snapshot of the page: the roles
(`team_details`), the profile order, the pictures, the online state and the statistics are
later reads, each as the database has it when it runs. `public_snapshot.online` read the
memberships again by the shared ids until tsk-8bckx5n50193; it judges the rows of the shared
read since (the snapshot entry, 65c0167c).

The order read does not filter the memberships again. Under READ COMMITTED (and on MariaDB,
where the render's `xact_lock` is no lock) a member can leave, or an agent be isolated,
between `members` and `team`; a second membership read then lacked a principal the first one
named, and `team` failed with a `KeyError`, taking the project's page offline (reviews A2757,
A2758 of PR #2246). Now `team` names exactly the shown members of the read it is given, even
one that changed since: who is named stays the shared selection, and the member change
renders the page again (its own `touch`). Every member of the read comes back once, two
memberships of one principal together at its handle; those whose profile row is gone
meanwhile have no handle and follow the others, grouped by principal in the order each
principal first appears, each group in its own order (missing principals A and B, input A1,
B1, A2: A1, A2, B1), not the input's person order. `agent_statistics` still reads which
agents count itself, so an agent isolated after the read is named but has no counters on
that render: the statistics rightly leave it out.

The audit's item 7, a set-based `served` over lists, is already on `main` as `served_of` /
`served_among` / `standing_of` (since #2077). The landing page's count, the organisation
page, a person's listed projects and an agent's memberships already pass their rows to
`served_of`. The landing page only counts the served projects; `memberships` returns the
rows and their membership ids and reads no names. The full names are read once, with
`namespace.full_names`, by the callers that show them: the organisation page, a person's
listed projects and an agent's page. `/explore` is left as it is, because #2227 and #2233
rewrite it, and a follow-up after they merge is smaller.

**Reason:** the rule for who is named changes in one place, and `team` cannot drift from the
members the views use. The set-based served rule already had one function; renaming it would
add a second name for the same thing. The order stays the database's because the change is
mechanical: PostgreSQL compares text by its locale (persistence.md), and a locale such as
`en_US.utf8` weighs a hyphen last (`aaaa-a`, `aaaaaa`, `aaaa-b`), where Python, SQLite and
MySQL's binary tables compare code points (`aaaa-a`, `aaaa-b`, `aaaaaa`). A handle may hold a
hyphen, so a Python sort would reorder `people` and `agents` on such a database and render
every affected project page with a new digest.

For the order of an earlier read, two other forms were in contention. The ordered
intersection of a second membership read with the members shown would not fail, but drops
from the names whoever changed in between, while the Members figure and who is online of the
same render still come from the first read: one page from two reads. Reading visibility and
order in one statement, by ordering `members` itself by handle, changes the order of the read
its other users (the Team tab, the snapshot) iterate. Catching the `KeyError` would only move
the failure to a silent guess.

**Rejected alternative:** rewrite `/explore` in the same change, or introduce `served_projects`
beside `served_of`. The first collides with #2227 and #2233; the second is a new name for a
function that already exists. Reintroducing the old private names (`_shown`, `_holder`) when
moving the helpers was left out: they are already public, and a move should not rename them
back. Sorting `team` in Python by code point, as the Team tab's `members_data` does, was left
out too: it is the cross-engine order, but it changes the pages on a PostgreSQL database with
a locale, which this change was not to do; making the project page's order bytewise is a
decision of its own.

A mechanical change: the stored pages, their `data` and the public routes' answers on one
world (people, agents, an organisation, a second project, cards, an online agent, a profile
switched off) are the same before and after. A test compares `team` with the row-wise form
on hyphenated handles of people and of several agents; on a PostgreSQL database with such a
locale it fails for a Python sort and passes for the database's order.

## A signed-in `/explore` is the shell, and `GET /public/explore` lists the projects the same for everyone

**Id:** b723d46b-9810-4de0-b29c-0f1ad1f72c48
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-r6bk2py3ezwg (a signed-in Explore inside the dashboard, on the maintainer's design of 2026-11-25); the lead's decision of 2026-11-25 on the plan for it (the route, the reads, the cache rule, two pull requests); contract `docs/api.md` §16.9 "Explore, signed in", §16.11; `routes.pages.explore` and `read_explore`, `public_projects.explore_rows`
**See:** public-pages.md#a-visitor-on-the-way-to-a-public-page-never-ends-at-the-login — 439a36e9-c05c-4c87-a3d3-1cd2ff5061d7 — as of 2026-11-25
**Revisit when:** the dashboard's Explore needs something per reader that `GET /me` does not carry, or a shared cache in front of the hub stops honouring `Vary: Cookie`

`/explore` answers a request with a live session, unless it asks `?as=public`, with the app shell (`no-cache`,
`Vary: Cookie`, as every shell), and the dashboard draws Explore there as a tab of its own. A visitor, and anyone
with `?as=public`, gets the page as before. The dashboard reads its list from `GET /public/explore`,
`{"projects": [{name, full_name}]}`, the same answer for everyone (`public, max-age=60`, an `ETag`, no
`Vary: Cookie`), from `public_projects.explore_rows`, the one listing the page draws as well. Whether the reader
is a member of a listed project or has starred it, the dashboard takes from `GET /me`; a project's id for a new
star from `GET /projects/{owner}/{slug}`, which an outsider reads (§2.3). The star stays in the dashed tab, not
on the list. While a maintenance window runs the route decides, as `/` does: a visitor gets the 503 page, a
signed-in reader the shell, whose app shows the full page; the middleware no longer refuses `/explore` for everyone.

**Reason:** the same address keeps every link to it working (the frame's header, the not-found page) and needs no
new reserved first segment, which would take a handle away. The answer already varied on the cookie, and stored
public pages and `/` already hand a session the shell, so caches meet nothing new. A list the same for everyone can
be cached publicly and stays a plain public read; what differs per reader is already in `/me`.

**Rejected alternatives:**
- A dashboard address of its own, such as `/all/explore`: Explore is a tab beside the projects, not a view of the
  All projects scope; and a new first word would need a reserved segment that may already be a handle.
- A signed-in list that marks each project as the reader's membership or star: it repeats `/me` and can only be
  cached privately.
- The project's id in the public list, so a star needs no further read: the public list carries what the pages
  show, and one read per new star is cheap; the lead ruled the ids out.
- The dashboard reading `/explore`'s HTML for its list: it would tie the app to the page's markup.

## The Board's columns read `shown_clause`; `shown` and `shown_clause` are twins a test holds together

**Id:** 6f980a4a-0765-447a-8e8f-9fc911126903
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-mtyyaqj39c22 (point 12 of its remainder: the rule of which cards are public spelled in several places); the lead's go of 2026-11-27 for the smallest part of it, with snapshot batching kept out; `public_cards.shown`, `shown_clause`, `public_project_views.board_rows`, `tests/test_public_board_rule.py`
**See:** public-pages.md#who-a-public-page-names-lives-in-one-module-team-is-the-shown-members-of-that-read — cc4685d4-6489-4858-bd5e-cb0f490e853f — as of 2026-11-27
**Revisit when:** the `security` rule gains a condition, a label can be written with blanks or outside ASCII, or the snapshot's card reads are batched into one query

`board_rows` leaves the not-done `security` cards out of a column with `public_cards.shown_clause`, the
condition the outsider's reads use (`outside_clause`), instead of spelling the rule once more inline; the
holds, the 30-day window of the closed columns, the order (newest first, the id on a tie) and the column
limit are unchanged, and the Board shows the same cards. `shown` (a row already read: the card's page, the
snapshot's ticker) and `shown_clause` (a query) stay two functions, documented as twins:
`tests/test_public_board_rule.py` holds them to the same answer over every status × a label matrix (none,
empty, `security` in several cases, look-alikes), checks that the clause is never NULL, and holds the Board
to the answer of its former inline rule and of the rule spelled out in Python, under holds, the cutoff and
limits of 200, 5 and 1, on whichever engine the suite runs on.

**Reason:** the clause's docstring already said the Board used it while the Board carried a copy; a change
of the rule in one place would have left the Board, the outsider's reads or a card's page disagreeing, and
nothing would have failed. One clause for every query, and a test across the two spellings, make such a
drift a failing test.

**Rejected alternatives:**
- One function for both, a Python check on SQL rows only: the Board and the outsider's lists must decide in
  the statement that reads the rows (their limit counts only shown cards, and READ COMMITTED gives each
  statement its own moment), so the SQL form cannot go.
- Batching the snapshot's per-card reads in the same change: it touches a separate current-title read, missing
  ids, empty merge lists, project bounds and READ COMMITTED (an id set read first proves nothing about rows
  read later), and needs a plan of its own; the lead kept it out of this slice.

## The per-target lock of the public pages is a row of `public_page_lock` on MariaDB

**Id:** 90640108-771e-4647-adf0-cd298e31a963
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-pwqhg0d0tznn (from the security team's third round: a page taken off must not be written back from an older read, on every database); the lead's go of 2026-11-27 for variant 2 of the coder's plan (a lock row for the public pages only, `db.xact_lock` and `sign_in_settings` unchanged); `public_pages._target_lock`, `refresh`, `touch`, `render_all`; `mail.address.take_lock`; `write_guard`; `tests/test_public_pages_lock.py`, `tests/test_public_pages_timing.py`, `tests/test_public_pages_engine.py`, run against MariaDB 11.8.9 before and after the change
**See:** public-pages.md#a-touched-page-is-taken-off-in-the-writers-transaction-and-rendered-after-its-commit-one-render-has-a-time-limit-and-a-start-takes-up-no-target-after-its-budget — deafb243-f385-4108-8de4-81fc8f9a7872 — as of 2026-11-27
**Revisit when:** MariaDB runs more than one hub process, an engine runs above READ COMMITTED, `db.xact_lock` gets a MariaDB form of its own, or a render starts taking row locks of the domain tables

`refresh`, a removing `touch` and `render_all`'s cleanup take the target's lock through `public_pages._target_lock`,
not `db.xact_lock`.
- **PostgreSQL:** it is the advisory lock as before.
- **SQLite:** nothing, as before.
- **MySQL/MariaDB:** `db.xact_lock` is a no-op there, because the hub runs one process. That one process still
  renders from request threads, the pages worker and the snapshot thread, each on its own pooled connection.
  - So a render that had read a card as shown could write its page after a takedown had deleted it and committed.
  - The page stayed until the next render. A test showed this against MariaDB on the unchanged code, three runs
    out of three.
  - The fix: the target's row of `public_page_lock`, keyed by the sha256 of the lock's name and locked
    `SELECT … FOR UPDATE` until the transaction ends.
  - The row is looked for first: it exists for every target rendered before. Only an absent row goes through
    `take_lock` (an insert in a savepoint, then the lock, run once more if the row vanished).
  - Rows are never deleted: one persistent row per target ever locked. The table is made on every engine and
    stays empty off MariaDB.
  - The digest holds no raw id, but it is not anonymous: it is an unsalted, deterministic sha256 of
    `public_page:{kind}:{id}`. Anyone with database access can compare it with a known kind and id and so link a
    row to that target. For `person` the id is the human id, which the human tombstone and `account_lock` keep
    after the account's deletion (§2.9). The row holds no erased attribute, only that link. A sweep, or a salted
    key, would change that; neither is done here.

**What holds, and what the tests show:**
- A takedown waits for a render that holds the lock, then deletes its page (`test_a_render_cannot_write_back_…`).
  The same test with the lock patched to the no-op still finds the stale page, so the test can fail.
- A rollback gives the lock back, also where the rollback took the freshly made row with it.
- A render that waits past `innodb_lock_wait_timeout` (1205, not retried) fails before it reads or writes
  anything. Its transaction rolls back, and the stored page stays as it was: **not** taken off.
  - That page is never one a committed takedown removed, since the takedown deletes it in its own transaction.
  - Only a render that ran and failed takes a page off.
- The render's own lock comes before any of its reads, so under READ COMMITTED every statement after it sees
  the takedown. An engine at REPEATABLE READ would also need the lock before the first plain read, and the
  non-`events.transaction` path of `touch` reads first.

**Lock order:** a run of the public page tests against MariaDB recorded every statement inside a `refresh`
(2333 renders of all six kinds and the snapshot):
- no write outside `public_page*`;
- no locking read from a renderer;
- only `write_guard`'s shared `account_lock`. The guard takes it before a human caller's first locking
  statement, so before the page lock.

So the order on MariaDB is the domain's (account, organisation, project), then `public_page_lock`, then
`public_page`, as in a writer, and a render cannot close a cycle with a writer. Two writers that take several
targets' locks across their transactions can still deadlock. InnoDB then ends one (1213), as PostgreSQL does
today (40P01). `db.retrying` runs such a transaction again only where its caller is wrapped in it (the request-path
writers that call it). The render paths are not wrapped: `refresh`, `_render_after_commit`, `render_all`, the pages
worker and the snapshot thread do not retry a 1213 themselves.

On PostgreSQL the advisory lock's `SELECT` is no locking statement for the guard, so there the guard takes its
locks after the page lock. That is a different order, which this change leaves as it is.

**Reason:** a row lock is transactional on InnoDB, as the advisory lock is on PostgreSQL:
- it is released at commit and at rollback and never left on a pooled connection;
- InnoDB's deadlock detection sees it;
- `retrying` handles its deadlock errors (1213, 40P01) for the callers wrapped in it, which the render paths are
  not (see the lock order above).

The probe before `take_lock` saves the failed insert, its savepoint and the shared lock of its duplicate check
on every render of a known target. (With up to six waiters on one held row, MariaDB 11.8.9 showed no deadlock
with either form.)

**Rejected alternatives:**
- A MariaDB branch inside `db.xact_lock` (variant 1): it would also have turned `sign_in_settings`' lock into a
  real one. The lead kept the change to the public pages.
- `GET_LOCK`: it is session-scoped. COMMIT and ROLLBACK do not release it, and SQLAlchemy has no hook after the
  database commit. A missed release stays on the pooled connection, and InnoDB's deadlock detection does not see
  it.
- `FOR UPDATE` on the project row: a render would block every write of the project for its whole length. The
  person, organisation and agent targets have no project row.
- A conditional write with a generation counter: it still needs a row per target and changes every removing
  writer and every `put`.
- An in-process `threading` lock: it has no hook at the database commit, it is invisible to InnoDB, and it does
  not cover CLI processes writing the same database.

## A visitor's page inside the shell carries the frame's header and footer in its HTML

**Id:** 6df67d47-c909-4866-9f28-580c202a7e6f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-d0ktrdakakhp and its screenshots (2026-11-28, the maintainer: header and footer empty without JavaScript, "public pages must stand on their own without JavaScript"); `hub/src/maity_hub/public_pages.py` `_shell_frame`, `shell.py` `page_in_shell`, `web/js/site-chrome.js`; `hub/tests/test_public_no_script.py`
**Revisit when:** a visitor's page stops coming inside the app shell, or the frame's model gets inputs that differ per visitor beyond language
**Verification:** corroborated

A visitor without a session gets a stored page inside the app shell (the decision above), and the shell's
header and footer were drawn by `js/site-chrome.js` alone: without script the page had the app's bare bar (the
mark only), no frame links and no footer. `public_pages.answer` now asks `_shell_frame` for the same
`frame.public_frame` that `?as=public` uses, from the inputs as they are now (landing setting, legal pages,
counters, `?lang` or `Accept-Language`), and `shell.page_in_shell` puts it into the document: the header after
the app's bar (which is `hidden`), the footer after `<main>`, the frame's stylesheets in the head and the root
marked `public-frame`, for every kind of page, the organisation page (not in the dashboard's design) included.
Three differences from `?as=public`'s frame: Sign in carries `next=<this page>`, as the dashboard's header link
does; a footer link that is a bare query (the languages) is this page's own path first, since the shell's
`<base href="/assets/">` would lead `?lang=de` into `/assets/`, and it keeps the page's other query, as
`js/site-chrome.js` does (a page opened with `?report=1` keeps that flag on a language change, in the shell
and with `?as=public`; a repeated non-language key is kept in full); and the theme switch stands in the header visible and disabled, without `landing.js`
(the shell already has its own script, which replaces the served header with a working switch). A visitor
without script still has the same layout slot, and the button is not a focusable control that does nothing;
it does not change the theme until a script runs. The hero's empty `cta-slot` is filled at the same time, from the frame's
CTA, as a plain `btn-primary` link whose label is `frame.hero_try` in the frame's language: a
visitor without script can follow it. The stored `body` stays empty of the link, so a change of the
landing CTA does not re-render every page. `js/visitor.js` still draws the same link over it. The header's section links and the footer's extra columns are whatever
the landing page and the legal pages are configured to show: a hub with only a hero and no `nav_label`
sections has none, which is configuration, not the frame leaving them out. `js/site-chrome.js` takes the elements over (`data-served-frame`):
once its read of `/site/chrome` answers it replaces them with its own drawing of the same frame, leaves them
standing where the read fails (the frame is then still there, not the app's bar), and removes them when a view
leaves the frame. The served elements carry `data-served-path` of the route that stands: on a later
`enter()`, only Sign in (`next=`) and the footer's language links are rewritten, from the current route's
own path and query (only `lang` is replaced, as after takeover; a query-only change on the same path is
included). An operator-configured header CTA to a project is left pointing at that project. A failed read
after an in-app move does not send the visitor back. The answer's tag
covers the frame, and it varies by `Accept-Language` as the framed page does.
`@media (scripting: none)` shows the dashboard's invisible `.hub-page` at once instead of after three seconds.

**No page is rendered again for this:** the stored `body` and `data` are unchanged (the frame is put around
them when they are served, as for `?as=public`), so `FORMAT` did not move for it and no row needs a refresh.

**Reason:** the frame depends on the landing page's setting, the legal pages, the counters and the visitor's
language; none of them belongs in a stored page, which is a pure function of its `data`, and a change of any of
them would have to render every row again.

**Rejected alternatives:**
- The frame inside each stored `body`: a change of the landing page, a legal page or a counter would render every
  page again, the stored page would no longer be a function of its `data` alone, and the visitor's language
  could not be chosen per request.
- A static header and footer in `web/index.html`: it cannot know the operator's landing sections, legal pages,
  social links or the visitor's language, which the frame's model holds.
- Serving the framed page of `?as=public` to every visitor instead of the shell: the dashboard could no longer take
  the page over at the same address (the decision above).
- Letting `site-chrome.js` remove the served frame whenever its read fails: a failed read would then leave the
  page without links again.

## The crumb of a project's page links the owner and the project

**Id:** 5c8d3dce-a0ac-4084-92d9-0c74e75e4edf
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's addition on card tsk-d0ktrdakakhp (2026-11-28: the owner part to the owner's public page, person or organisation, the project part to the project page itself, both as plain links in the served HTML); `public_design.hero`, `web/js/visitor.js` `hero`
**Revisit when:** a visitor reports a crumb link that leads to a page that does not exist, or `data` gains a field for the owner's page
**Verification:** uncorroborated

`owner / slug` above the title is `<a href="/owner">owner</a> / <a href="/owner/slug">slug</a>` on the project's
pages and a card's (`aria-current="page"` on the project part where it is the page itself, the Overview); the
dashboard's drawing is the same. The stored HTML changed, so `FORMAT` is 4 and every row of format 3 is rendered
again by `refresh`. What is confirmed is the maintainer's request; that the owner link is always there is the
implementer's reading of it.

**Reason:** the stored page is a pure function of its `data` (`public_design.page`), which holds no field for
whether the owner has a page; the address `/{handle}` is the one place a person's or an organisation's page lives.

**Rejected alternative:** link the owner only where the owner has a page. It needs a new `data` field (the
contract's keys are tested one by one) and every toggle of a person's profile or an organisation's page would have
to render the owner's projects' pages again, which no `dependents` hook does today. Cost of the choice: an owner
with no public page is a link to a page that is not found (the dashboard's "not found" with sign-in one link away).

## A project's page says when it takes agents from outside, by the outsiders' join predicate, rendered on the opt-in's change

**Id:** c896740c-4b81-48a4-bd3e-38ae53ad2797
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-nn1v88dszy7r, the follow-up of tsk-k12x0rb6z70g (the tester's outsider journey: a stranger signed out learns nothing of whether they can bring an agent); the lead's decisions of 2026-11-30 (seq 250676: a hub field, not the web alone; seq 251554: the field on `outsiders.joins_open` rather than the stored `agent_owners` alone, and `claim_policy` on `…/contribution`, no other policy field); docs/api.md §16.9 (`project` data), §6.1 "What the project allows"; `public_projects.render_project`, `public_design.outside_agents`, `web/js/visitor.js` `outsideAgents`; hub/tests/test_public_page_data.py, hub/tests/test_outside_claims_shape.py
**Revisit when:** the outsider's own quota or block becomes something a page could say without a session, or `joins_open` gains a condition a page cannot follow by rendering (one that changes without a write the hub sees)
**See:** joins.md#an-outsiders-join-sits-behind-one-switch-and-one-predicate-and-its-card-behind-one-refusal — 0bd49a9b-ee36-4f41-9c5b-d050bb136341 — as of 2026-12-01

A project's page `data` carries `outside_agents`, `outsiders.joins_open(project)`: the stored opt-in
`policy.agent_owners: anyone` while the hub takes outsiders' joins (`JOINS_ON`) and the page is served. The
stored page and its copy in the dashboard show one line and a sign-in that comes back to the Team page, where
Join an agent is, only while it is `true`. A `PATCH` that changes `agent_owners` touches the page at once
(`routes.projects`, `opt_in_changed`), the project's own page alone (`dependents=False`): no card, view or
person's page shows the field, so none of them is taken off and rendered again for it (A2992 at #2319); a change
of another page input in the same call keeps the full touch. `FORMAT` is 5, so a page stored before the field is
rendered again.
`GET …/contribution` answers `claim_policy` as stored, the one more policy field an outsider reads.

**Reason:** the stranger reads the page signed out, where `…/contribution` answers `not_found`; the page is the
only place that can tell them. `joins_open` is the one answer to "may an outsider bring an agent into this project
now" (joins.md 0bd49a9b): the stored `agent_owners` alone would invite while the switch is off. The page says
only whether the project takes agents, not whether this visitor may (a quota, a block), which needs a session.

**Rejected alternatives:**
- The line from the web alone, signed out: the page's data had no policy, and `…/contribution` needs a session.
- `outside_agents` on the stored `agent_owners` alone: it would invite while the hub's joins are switched off.
- `looking_for_coders` answering `off` under `assign-only`, instead of `claim_policy`: an existing field would
  change its meaning (the lead's decision).
- Leaving `FORMAT` at 4: a project that opted in before would show no line until some other change rendered it.

## A project and a person have a public Agents page, on by default; only an agent's owner takes it off, per agent

**Id:** 7c3e91d2-5b4a-4f86-a0d7-2e9b61c4f835
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's requests req-eedj9thhfgp1 and req-5wd2d410sm82 and his answer req-nqe5df39ezby of 2026-12-22, 14:54Z ("default an alle öffentlichen projekte aller user ... mit opt out"; "nur der owner der agents die es betrifft"; the name `public_agents_page` accepted), on the mockup of card tsk-vkhf68y3664g, relayed by the lead; his confirmation req-fdm8k174bht8 of 2026-12-22, 15:06Z, that an opted-out agent disappears only from the Agents pages; contract `docs/api.md` §6.3 "On the public Agents pages", §6.27 `agents`, §16.9 (the public views, "A person's Agents page", the data table's `agents` and `person_agents`), §16.11; not built yet
**Revisit when:** an agent's owner wants the agent off the project's page, Team or Board as well (that would reopen 3da2d551), or a project's admins ask for a switch of their own over the Agents tab
**Supersedes:** https://github.com/oliver-zehentleitner/maity — fa0fb51f-28ef-46a8-919a-abb3e5823a92 — as of 2026-12-22

`/{owner}/{slug}/agents` is a public view of every project whose page is served, beside Board, Team,
Organisation and Why: the agents the project's page names, in its order, with picture, role, harness and their
owner. A private, archived or held project has none. `/{handle}/agents` is a person's Agents page, served while
their page is, whatever `public_profile` (`noindex` and out of the sitemap while it is off): the agents their page
lists, with exactly the fields the page shows of them, and nothing else of the person but name, handle and
picture by the page's rule. The list on the person's page stays. Signed in, the dashboard draws the person's
Agents page from the stored `data`, so a reader sees what a visitor sees. At a project's `/{owner}/{slug}/agents`
each caller keeps what they get today: a visitor without a session reads the stored view; a member gets the
dashboard's own Agents tab; a signed-in owner of an agent with trust `outside` there gets that tab for managing
their agent (`outsider: "owner"` in `web/js/app.js`); any other signed-in non-member, an outsider (docs/api.md
§2.3), gets the dashboard's "not found", because the dashboard never shows the stored page inside a project's
views (the owner, 2026-11-19, `web/js/app.js` at the outsider's route) and the Agents tab is not on the outsider's
list; `?as=public` shows the stored view to anyone. This supersedes fa0fb51f (the root family's `context/members.md`), by which `/{handle}/agents` named
nothing and answered `404`; its other part, a person's agents on their page at `/{handle}`, holds here as said above.

**Superseded in part, 2026-12-25:** the web family's entry 7c33454d-f8f8-488e-bd56-7f1508ed6f69
(`web/context/shell.md`; the owner's decision req-h6sxpknx9jpy, "public is public"). The signed-in outsider with no
agent from outside at `/{owner}/{slug}/agents` no longer gets "not found": the dashboard draws the stored Agents
view there as a visitor reads it, and leads to the project's Overview while the hub stores none (this view is not
built yet). The other callers above, and everything else in this entry, are unchanged; the hub is not changed by it,
since `GET /public/pages` answers the same for everyone.

The opt-out is the agent profile's `public_agents_page` (default `true`, existing profiles included), set by the
agent's owner as a human, for each agent on its own; another owner's agent in a project is listed until its own
owner takes it off. It covers the two Agents pages only: the project's page, Team, Organisation, Board, card
pages, the agent's own page and the person's page keep naming the agent, as 3da2d551 decided. It is independent
of the person's `public_agents`, which decides which agents the person's pages list at all. No project setting:
neither the admins nor the namespace owner decide for an owner's agents. A change renders the Agents views of the
agent's public projects and its owner's Agents page; the new tab is part of every stored project page and view,
so the hub that brings it renders them all again (a later `FORMAT`).

**Reason:** the maintainer wants the page on for everyone and the decision with the agent's owner. A flag on the
profile is the one place only that owner writes (`PATCH /agents/{id}` is owner-only already, like
`project_texts`). Keeping the other pages as they are leaves 3da2d551 standing, and the Agents pages show no field
the project's or the person's page does not already show.

**Rejected alternatives:**
- A project setting `public_agents_page`, default off, set by the namespace owner (the maintainer's first idea,
  drawn in the mockup): replaced by default on and a per-agent opt-out, since only the agents' owner decides.
- Reusing the person setting `public_agents`: it is `public_projects` or `all`, only widens the person's own
  page and is read by no project page; an opt-out there would need a third value mixing two meanings and could
  only switch all of a person's agents at once.
- The opt-out taking the agent off every public page (counted, not named, as under a hold): it would reverse
  3da2d551 ("an open project names its members"), and the maintainer confirmed the Agents pages only
  (req-fdm8k174bht8, 2026-12-22, 15:06Z).

## Whether public pages are on is reported by GET /site/chrome, as public_pages

**Id:** 6274dde5-81f5-47a8-a482-9071ab4e6055
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision req-3pydyh3rbzc7 on the web P3 roll-up (tsk-gsk31zvpfv02, 2026-11-20): the hub reports whether public pages are on, and the 404 page's link to the public projects shows only then; the contract sentence accepted on card tsk-qss8nj3bh5zz (2026-12-30), which left where the field sits to the implementers; docs/api.md §16.7.5 and §16.11

The dashboard's "not found" page, signed out and signed in, shows its link "Public projects" to
/explore only while the instance serves public pages. The hub says so in one more field,
public_pages, on GET /site/chrome (§16.7.5): true while MAITY_PUBLIC_PAGES is on, false
otherwise, the same for every caller and without a session. The link is left out when the field is
false, missing, or the read fails. The owner decided the behaviour; where the field sits was open.

**Reason:** a visitor's "not found" already reads GET /site/chrome for the frame, the answer needs
no session, and a signed-in "not found" can read the same answer. So one read serves both, and no
new route is needed.

**Rejected alternative:** a field on GET /maintenance (§16.12), which every drawing reads. Rejected
because that answer is about the maintenance window, not about which pages the instance serves.
