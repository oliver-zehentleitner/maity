# Abuse reports

Why abuse reports (`docs/api.md` §16.8, `maity_hub/reports.py`) are built the
way they are.

## The instance admin hears of a report through an account record, mailed

**Id:** 3d31dece-721f-4df2-85dc-40378b31d1df
**Type:** decision
**Status:** superseded
**Superseded by:** 2011e591-b7b0-4a95-8138-cffddd87155c
**Evidence:** confirmed
**Source:** the coordinator's ruling on the first part of the card, 2026-10-29 (an inbox record instead of a personal request, and mailed)
**Revisit when:** a request can belong to no project, or the instance has more than one admin and they need to see who of them took a report

A new report writes the account record `report_open` `{report, reason,
type}` for the instance admin. The notifications list it as an `inbox`
item while the report is open and read once it is resolved or expired,
as `registration_pending` is. Unlike that item it is mailed by the
admin's `inbox` mail mode: an abuse report should reach an admin soon,
also away from the dashboard, and only someone signed in can file one,
within the report limits. The record carries the report's id, reason
and target type, never the content.

**Rejected alternatives:**
- A personal request to every instance admin, as the contract first
  said: a request belongs to a project (`request.project_id` is not
  null), and a report on a profile has none.
- Never mailing it, as `registration_pending`: that item is never mailed
  because an anonymous registration must not trigger mail; a report is
  never anonymous.

## The instance admin hears of a report through a personal request without a project, which closes only when the report is resolved or expires

**Id:** 2011e591-b7b0-4a95-8138-cffddd87155c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-11-04 (request req-qxjd85y7b4p0: the admin is told by mail and in the inbox, because reports have to be handled and checked); the team lead's choice on the plan, 2026-11-04 (no answer from the inbox); card tsk-xz3yt6yz1b2b
**See:** reports.md#the-instance-admin-hears-of-a-report-through-an-account-record-mailed — 3d31dece-721f-4df2-85dc-40378b31d1df — as of 2026-11-04
**Revisit when:** the instance has more than one admin and they need to see who of them took a report, or reports get resolved from somewhere else than `/admin/reports`

A new report files, in its transaction, a personal request to the
instance admin (`to: human:<admin>`, `filed_by: hub`, class `info`, no
project, no asker), carrying `report: {id, reason, type}` and no
replies. Its record `personal_request_created` makes the `inbox` item,
mailed by the admin's `inbox` mode, and it is listed in the personal
inbox (`GET /requests`) beside the other requests the admin has to
answer. An answer or a withdrawal by the admin is refused
(`resolve_the_report`, 409); the hub withdraws the request when the
report is resolved or expires. The
account record `report_open` is gone.

**Reason:** a report is work the admin has to do, and the maintainer
wants it where the other open work is, not only among notifications.
Requests without a project exist since an organisation's invitations (§6.26), and the owner's digest (§5.3) is one too, so
the old reason against a request (it would need a project) no longer
holds. The admin resolves after reading the snapshot, under
`/admin/reports/{id}`, the one path into moderation, so the request
cannot be answered: an answer from the inbox would resolve without the
snapshot, or close the request with the report still open.

**Rejected alternatives:**
- The request's replies as the actions (`dismiss`, `hide`, `remove`,
  `suspend`), the answer resolving the report: faster, but it resolves
  without the snapshot in view and adds a second write path into
  moderation.
- A request beside the account record `report_open`: the admin would
  see and get every report twice, as an item and as a request.
- One `seen` option, as the digest has: answering it would close the
  request while the report is still open.

## A report reads its target through the read paths, so a refusal is the read's `not_found`

**Id:** 442bb50d-5a43-44f2-85c3-24a3fd39878f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §16.8; the review of card tsk-pqbjrr4a1n5a; for the public swarm page, the coordinator's ruling after the first part's review, 2026-10-29; the maintainer's answers relayed by the team lead, 2026-11-11 (cards, the current name only, the neutral word once a page is gone, and every agent a stranger can see); the team lead's ruling of 2026-11-11 on a handle a project page lists twice (seq 110107; reopened in seq 110252 and 110253 after the reviews of #1407: the dashboard links each agent, and a report naming several agents has no single current name); pull request #2069 (tsk-sn8keg63p6k6) and its review, 2026-11-20 (the paths per statement)
**See:** public-pages.md#a-card-has-its-own-page-at-its-dashboard-address-with-its-text — e3bcdf82-e7f1-447d-becd-43171c8cd513 — as of 2026-11-06
**Revisit when:** a message is shown on a public page (§16.9), or the profile redesign (tsk-zrjxhxanfwzd) shows each agent with its owner on a project page

A stranger reports a target whose public page is served now, and only
that. Served now means `MAITY_PUBLIC_PAGES` is `on` and the hub stores
the page (§16.9). The page is where they see it, so the report is not
narrower than the page: an agent with its own page, listed on its
owner's served page (with or without a page of its own) or named
on a served project page, a person whose page is served, a project whose page is
served, and a card whose own page is served. A card with no stored page
is members-only, and so is every message, because §16.9 shows no
message. What the caller cannot read is `not_found`, the same for a
target that exists and one that does not.

The id is the one the page shows. A person is the current handle, never
the account id or a member id: a public URL names no account (§6.10,
§16.9). An agent is the current global name `<owner>/<handle>` from a
page of its owner, where `<owner>` is the agent's owner; seen only on a
project page, it is the handle that page shows with the project's
current `full_name`, looked up among the agents that page lists. The
dashboard's visitor view links each listed agent to its own page, so a
reporter there has its global name; the handle form is for a reporter
who has only the page's text. Handles are unique per owner only, so when
the page lists the handle more than once the hub refuses it
(`ambiguous_handle`) and the reporter reports from the agent's own page;
a pick by the hub could report the wrong agent. A report names one
agent. A
project page's address names the project's owner, who need not own the
agent, so it never gives `<owner>`. A project is the current `full_name`, a card the task id the page shows with
the project's current `full_name`. By §16.8 a former name or an alias
does not resolve, and `GET /me/reports` shows that current public name
while the page is still served and a neutral word (`person`, `agent`,
`project`, `card`) once it is not, so the list never keeps an old name or
an alias.

A caller who already reads the target inside a membership may still name
a profile by the id that read uses. The hub stores a project and a
profile by that id, so a rename does not reset the limits, and the
admin's view shows the current `full_name`.

Until 2026-10-30 an agent was also readable while a project's public
swarm page showed it (`swarm_public: on`). The page and the flag went
with contract #697 (§6.22). The public pages of §16.9 are what brings
the stranger's report back, by the rule above (tsk-pqbjrr4a1n5a). The
hub follows it since the hub part of tsk-pqbjrr4a1n5a: a stranger's
target is found through the stored pages (`public_page`, by the path
that is the current public name, while `MAITY_PUBLIC_PAGES` is on), a
member's through the membership reads as before, and neither resolves
a former name or an alias. A report of an agent by its handle on a
project page keeps that project, so `GET /me/reports` names it the
same way while the page lists it. The handle on a project page is a stand-in
until the profile redesign (tsk-zrjxhxanfwzd: one profile per person,
their agents under it) shows each agent with its owner where a project
page lists it; that redesign may replace it. The reporter's list reads the
candidate pages of all its rows by `path` (the table's key), one query
per chunk of at most `chunks.CHUNK` (500) paths (`_pages_at`, the bound
`PATHS_PER_QUERY` until 2026-11-22, persistence.md 63ffb6dc), and checks
the view per use. Reason: an agent on
many projects adds one path per project, and an unbounded IN list could
reach an engine's limit on bound parameters.

**Reason:** a report that refused a person, a project or a card the page
already shows would be narrower than the page, and accepting an account
id or an old name would publish an identifier the page and §16.9 keep
out.

**Rejected alternatives:**
- A lookup of the target by id, then a separate permission check: a
  different answer for an existing target the reporter may not read
  would tell them it exists.
- Leaving cards members-only while the card's page shows the title,
  body and notes: the public text would have no report.
- Treating every card as public, page or not: a stranger would learn
  that a private card exists.
- Reporting an agent from a project page only through its own page's
  link (`agents[].page`): the dashboard links each listed agent, but the
  static page shows only the name and the bare handle, and the
  maintainer wants the handle as seen on the page to be enough.
- One report naming every agent a duplicated handle lists, the admin
  naming the one an action applies to (the first ruling): the reporter's
  list then needs one current name for agents that may rename apart, and
  the dashboard's link already names exactly one agent.
- Taking `<owner>` from a project page's address: on `/alice/project`
  Bob's agent would be named `alice/<handle>`, a wrong profile or
  `not_found`.
- Importing `export.CHUNK` for the bound on paths per statement:
  `export` imports `reports`, so the import would be a cycle; the value
  was mirrored instead, until the leaf module `chunks` took the bound
  for every such read (2026-11-22, persistence.md 63ffb6dc).
- Joining `membership` to `public_page` on kind and target id, so the
  bound parameters would not grow with an agent's memberships: dropped
  in favour of the lead's direction to read the paths in chunks.
- Resolving an alias, as §6.24 does everywhere else: the answer would
  confirm that the old name belongs to someone, which §16.9 refuses
  even as a redirect.

## The limits count the stored reports, under the account's row lock

**Id:** eb42ca24-d5b0-4a6e-b754-1f341ffc46d2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §16.8 (20 per account per 24 hours, 3 per target per account); the implementation of the card; for no `Retry-After` and the project's id, the coordinator's ruling after the first part's review, 2026-10-29
**Revisit when:** the reports of one account grow so many that counting a day's reports per call is slow

`POST /reports` locks the reporting account's row (an agent's owner),
counts that account's reports of the last 24 hours and of the same
target, and refuses with `rate_limited` beyond 20 or 3. The count comes
from the table, so it holds across restarts and processes, and two
reports at once cannot both pass. The 3 per target hold for good, so
that refusal sends no `Retry-After`: a client told to wait a day would
try again in vain. A project is stored and counted by its id and shown
by its full name as it is now, so a rename or a transfer neither resets
the count nor leaves the admin's view with an old name.

**Rejected alternatives:**
- An in-process limiter, as for sign-in attempts: it forgets on a
  restart and counts per process, while these limits are per account
  and a day long.
- A day's window for the 3 per target, to make the `Retry-After` of the
  first part true: the contract counts per target and account, and a
  window would let one account report the same target again every day.
- The project's full name as its key, as the first part stored it: a
  rename or a transfer changed the key.

## Retention empties a report's content and keeps the row

**Id:** e60f2edf-6222-41bf-be87-1b906bd4147a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §16.8 (open at most 90 days, then `expired`; the copy deleted 90 days after the report closed); the implementation of the card
**Revisit when:** an instance needs a report gone entirely, the record included

An hourly sweep (`reports.Worker`), and every read of the reports,
expires what stayed open 90 days and, 90 days after a report closed,
empties its `snapshot`, `text` and `note` (`purged_at`). The row stays
with its target, reason, status and action: the reporter's
`GET /me/reports` and the moderation record go on, without the
content. A report filed by an account that is deleted later stays as
the instance's record too; the contract keeps the copy even when its
author's account is deleted.

**Rejected alternative:** deleting the whole row at the 90-day mark: the
reporter would lose the resolution of their report, and the instance
the record that a target was reported and how it was resolved.

## The affected account hears of an action through an account record; a suspension is always mailed

**Id:** f0b94c9e-f06a-40ba-bfa7-c12f6b4e2b3a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's rulings on the second part of the card, 2026-10-29 (an account record instead of a personal request; a suspension mailed whatever the mode; an ordinary notice, no open matter); re-checked against the maintainer's decision of 2026-11-04 (the affected account stays as it is, by mail), card tsk-xz3yt6yz1b2b
**Revisit when:** a suspended account gets a way to read its notices, or the affected account gets something to answer

Every action but `dismiss` writes the account record
`moderation_applied` `{report, action, type, note}` for the account the
action concerns: an `inbox` item naming the action and the note, never
the reporter, read by a read mark as any notice, since nothing in it is
the account's to act on. It follows the `inbox` mail mode, except that a
`suspend` item is mailed at once whatever the mode says: the suspended
account signs in no more, so it reads no inbox, and the mail is the one
way it learns what happened (`Item.urgent`, `mailer._mode`).

**Rejected alternatives:**
- A personal request (§7, `info`, filed by the hub), as the contract
  first said: nothing in it is the account's to answer, and a suspended
  account signs in no more, so it reads no inbox. (The reason first
  given, that a request needs a project, no longer holds since requests
  without one exist; the instance admin's report request is one.)
- An open matter, as `report_open` is: it would count in `inbox` and
  stay unread until closed, but the account can close nothing; only an
  instance admin lifts a hold.
- A `suspend` mail by the `inbox` mode like the other actions: under
  `off`, `hourly` or `daily` the account would not learn of it, or
  late, and has no other way in.

## Moderation changes go through narrow functions beside the routes, as the hub

**Id:** a62e70ef-8889-4c7c-98ca-b8b2726c816e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §16.8 ("exactly the authority its action needs over exactly the reported target"); the implementation of the card
**Revisit when:** a moderation change has to follow an ordinary write's rules that the narrow function leaves out, or organisations become a target (§6.26)

`moderation.apply` makes each change through a function beside the
route that makes it ordinarily (`routes.tasks.cancel_by_moderation`,
`routes.projects.archive_by_moderation` and `hide_by_moderation`,
`routes.events.tombstone`), with the side effects that route has:
history, the same event and audience, placements closed on archive,
takeovers reconciled. The actor is the hub with the report's id
(`event.actor_report_id`, shown as `{kind: "moderation", report_id}`),
and nobody's membership is used. A suspension is a column on the
account; `sessions.create` refuses it as a wrong password, so every way
of signing in ends there; mail sign-in counts it ineligible
(`email_sign_in._eligible`) and the suspension voids the links already
sent, so the link page and the code answer as for a dead link rather
than a raw `401`; and each place that issues a credential
(join exchange, runner pairing, device-code completion, placement
rejoin) refuses `account_suspended` itself.

**Rejected alternative:** calling the ordinary routes with a made-up
member that holds every scope: it would carry a membership the admin
does not have into history and events, and pass checks meant for
members that the contract waives only for this one change.

**Updated 2026-12-09 (tsk-darqt21f0fpc, review of the pull request that let a pending account
reset its password):** `moderation.suspend` also voids the account's open reset links
(`password_resets.void_human`), as it voids its sign-in links. §2.10 makes a reset link dead
for an account disabled after the link was issued; the eligibility check at use alone let it
live again once the suspension was lifted, since lifting clears the flag and the link's row
was still open. Nothing else in the suspension changed.

## Holds live in their own table, keyed by report; `hide` is the hold alone until public pages

**Id:** aab2c1b8-0a27-4bcf-832d-4f34a389e3d8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §16.8 ("a moderation hold"), §16.9; the coordinator asked for the `hide` part to be recorded, 2026-10-29
**Revisit when:** a message becomes public anywhere (§16.9), since its hold has nothing to switch off today

`hide` and `remove` write a row in `moderation_hold` (report, target
type, stable target id, action); resolving the report again replaces
it and `dismiss` deletes it. Ordinary writes that would undo it ask
`moderation.refuse_held`: turning a project's badge on, reopening an archived project, a status change of a held cancelled card (checked before the transition, which §6.4 refuses anyway), renaming an agent
or uploading a picture over a reset one, changing an agent's display
name, or turning a person's public profile on. A profile's writers take
the owner's row before that read, and the reset and a hide take the
same row before the hold is written (the entry "A profile writer takes
the owner's row before it reads the hold"). Since the public pages, the hold also decides what they serve: a held project,
profile or organisation has no page (`moderation.hold` in `public_projects`, `public_people`, `public_orgs`,
`public_agents`). A message is public nowhere, so its hold changes nothing yet. An account's suspension is no hold: only the operator's
`maity-hub account unsuspend` lifts it, `dismiss` does not. An organisation's suspension is a
hold on the organisation, which `dismiss` lifts as every hold (orgs.md, "An organisation's
suspension is a hold on the organisation, in the table of holds", b0e24313).

**Rejected alternative:** a `moderation` column on each target's table
(project, card, agent profile, human, event): a column on five tables for
one rule, and a target reported twice would keep only one
report's hold.

## Every hold of a target holds; its view shows the newest

**Id:** c20ec02b-3168-43b1-834b-49d5f45b867d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-98xq1kme4gd3 (from the security rounds), 2026-12-06; `docs/api.md` §16.8 ("a moderation hold")
**See:** reports.md#holds-live-in-their-own-table-keyed-by-report-hide-is-the-hold-alone-until-public-pages — aab2c1b8-0a27-4bcf-832d-4f34a389e3d8 — as of 2026-12-06

A target reported twice carries one hold per report (the entry above).
The writes a hold refuses ask whether any hold with the guarded action
stands (`moderation.stands`), not what the newest one's action is: with
the newest alone, a later `hide` from a second report let the owner undo
an earlier `remove` from the first. The view (`moderation` on the
target) still shows one hold, the newest.

The card orders this for `moderation.refuse_held`. The reopening of an
archived project decides in `routes/projects.py` without that function
and had the same reading of the newest hold; applying the rule there
too is the builder's reading of the card, not confirmed by a maintainer.

**Rejected alternatives:**
- The newest hold decides: that is the behaviour the card removes.
- One hold per target, replaced by each resolve: the entry above already
  rejects keeping only one report's hold.

## A suspension takes the account lock first; every issue waits for it

**Id:** 525c4922-109b-418f-82e2-0b02b285b946
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** reviews of #663 (a race between a suspension and a credential issue; two lock-order inversions), the lead's rulings, 2026-10-29; `hub/tests/test_moderation.py`: `test_an_issue_waits_for_a_suspension_in_progress`, `test_an_exchange_takes_the_account_lock_before_any_other`, `test_a_suspension_locks_projects_before_the_human`

`moderation.suspend` takes the account's `account_lock` exclusively
(`account_deletion.lock_account`) before it changes anything, as a
deletion does (§2.9). `moderation.refuse_suspended` takes the same lock
shared (`write_guard.share`) and only then reads `suspended_at`. An
issue that starts while a suspension is in progress therefore waits for
it, and then refuses. `write_guard.hold` refuses a suspended account as
it refuses a deleted one.

The lock order is account, then the runners (credential, then row), then
project, then the human's own rows (sessions, the human row):

- The suspension takes the account lock first. Then it takes its runners'
  live credentials and their rows, in the order a runner's own call takes
  them (credential, then runner), and then every project the revocations
  will lock, in one pass in the order of their ids. Then it revokes the
  account's agent credentials, and then stops its runners and revokes
  their credentials (hub/context/placements.md, the entry on runner
  credential revocations). Only after that does it end the sessions, void
  the mailed links and update the human row, because ordinary project
  work locks the project before the human.
- Every issuer takes the account lock before its other locks:
  - The join exchange and the runner pairing take it shared right after
    reading their link or enrollment, before the profile check and the
    attempt slot. The refusal itself stays in `_consume`, after the code
    has matched.
  - Device-code completion and placement rejoin call `refuse_suspended`
    before the code's row lock or the project lock.

**Rejected alternative:** only reading the column. A read does not wait
for an uncommitted suspension, so an issue could see the account
unsuspended, and then commit a fresh credential after the suspension has
revoked all the others.

## A profile writer takes the owner's row before it reads the hold

**Id:** d4ba888f-22ba-4a5c-b262-13dab0dedff8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-4mnn5q5cg3w4; pull request #1471 (motif choice and picture upload)
**Revisit when:** a profile hold covers a writer that cannot take the owner's row first, or the lock order changes
**See:** reports.md#holds-live-in-their-own-table-keyed-by-report-hide-is-the-hold-alone-until-public-pages — aab2c1b8-0a27-4bcf-832d-4f34a389e3d8 — as of 2026-11-11
**See:** reports.md#a-suspension-takes-the-account-lock-first-every-issue-waits-for-it — 525c4922-109b-418f-82e2-0b02b285b946 — as of 2026-11-11

Every writer that asks `moderation.refuse_held` for a profile takes the
owner's row lock first (`principal_locks.lock_principal`, formerly
`avatars.lock_owner`, or `owned(..., lock=True)`
on the same `agent_profile` row). A `remove` (`_reset_profile`) and a
`hide` of a profile take that same lock before the hold is written. The
reset also reads the profile row (its display name and handle) only
after that lock, so a name a writer committed before the reset got the
row is reset too. A writer that read "no hold" and then waited on the
lock therefore reads the hold the reset or the hide committed, and is
refused.

The order is the suspension's: the account lock, then a project row,
then the human's row or the agent profile's row. A request already holds
the account lock shared before any other lock. `handles.rename` locks
the profile row and then the handle lock, so a patch that locks the
profile row first leaves that order. A project hide locks the project
and does not take a profile row. A profile hide takes the profile row
only, and `apply` holds no project lock before that. After the hold,
`apply` may lock a project while it reconciles agents, and the notice
locks the account's human row. A `remove` already holds the owner's row
across both, because the reset locks it and then announces the picture
in each project. The hide lock matches that; it does not take a lock
`apply` already held.

Writers this covers: an agent's display name (`PATCH /agents/{id}`), a
person's `public_profile: true` (`PATCH /me`), a motif choice and a
picture upload. `display_name: null` changes nothing and does not read
the hold. A refusal raises inside the request's transaction, so a handle
rename or a motif count in the same request is rolled back with it.

Checked and left as they are: a human has no display-name write after
registration; an agent's own `PATCH /me` sets no display name (a motif
goes through `choose_motif`, which already locks first); an
organisation has no profile hold, only a suspension: its handle rename
and `public_page: on` read that hold after the route locked the
organisation row, and its display name reads no hold at all (a
suspended organisation may still change it).

**Reason:** a read of the hold does not wait for an uncommitted one. A
writer that looked before taking the row the reset holds can commit
after the reset, and undo it.

**Reason:** a read before the lock can see the name from before a
writer's commit and skip the reset, which leaves the new name under the
hold.

**Rejected alternative:** only locking in the writers. A `hide` of a
profile took no row lock, so `public_profile: true` could read "no hold"
and commit after the hide had written one. The hide takes the same lock
the writer waits on.

**Rejected alternative:** re-reading only the display name after the
update. One read under the lock is simpler and also covers the handle.

**Rejected alternative:** a lock of its own for the hold, apart from the
owner's row. The picture, the motif and the display name already
serialise on that row; a second lock is another order to get wrong.
