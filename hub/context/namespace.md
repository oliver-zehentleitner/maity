# The project namespace

How the hub serves projects as `<owner>/<slug>` (`docs/api.md` §6.25).

## `ProjectRoute` hands a route the full name as its `slug` parameter

**Id:** 1d27a56e-d926-4505-b731-dee852742c63
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub card "project namespace owner/slug" (contract #424); the coordinator's ruling of 2026-10-27 on the order (this PR before trust × role and handle aliases, the route rewrite as a script)
**Revisit when:** FastAPI stops passing a route class's rewritten path parameters to the dependencies, or a project route needs the owner and the slug apart

Every project route is declared as `/projects/{owner}/{slug}/…`, and every
router that has one uses `namespace.ProjectRoute`. Before the dependencies
and the endpoint run, it rewrites the request's path parameters so that
`slug` holds `<owner>/<slug>` and `owner` is gone. Every endpoint, `deps`
and `access.membership` therefore keep their one `slug` argument, and
`namespace.resolve` turns the full name into the project: the owner by
handle (`resolve_owner`), then the pair of the owner's id and the slug
among current names and `project_alias` rows. `scripts/namespace_codemod.py`
does the mechanical part (the route paths, the router class, the tests'
paths into the `maintainer` namespace of `tests/flow.py` and `tests/factory.py`).
It is idempotent, and a rebase runs it again instead of merging the
literals.

**Reason:** about 100 endpoints and the dependencies take the slug from the
path. Changing each signature would touch every handler and conflict with
every hub card in flight. The schema still lists `{owner}/{slug}`, which is
what clients read: the CLI matches its routes against `openapi.json`.

**Rejected alternatives:**
- An owner parameter on every endpoint: the same change a hundred times,
  and a hundred places to forget it.
- Rewriting the ASGI path to one segment (`owner~slug`) and keeping the old
  route paths: the schema would describe routes that do not exist.

## Old project paths are answered before routing, from route words that come from the schema

**Id:** ca7ae163-4698-4c3a-ae08-0fd24fabb3b7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.25 "Old routes"; FastAPI 0.159 keeps included routers behind `_IncludedRouter` objects, found while building this
**Revisit when:** a project route is left out of the schema, or the hub serves the old routes as `v1` next to a `v2`

Until 2026-10-29 the middleware answered a project path from before the namespace
(`/projects/<slug>` alone, or `/projects/<slug>/<word>/…`) before the body
was read, before authentication and without a lookup: `client_outdated`
(426) to a `maity-cli/…` User-Agent, `project_path_outdated` (410) to
everyone else; the forge webhook kept a pre-migration project's old address and the old badge
and public swarm addresses answered `301` (all through `legacy_slug`; the public swarm
page itself is gone since 2026-10-30, §6.22). That answer, those
addresses and the column itself (migration 0086) are removed: the maintainer's alpha rule is to
keep no compatibility layer, so an old path is `not_found` like any path, see
261f1ce2-819b-4aac-ae4a-387bb83d0907.

What stays is the slug check. The words are the literal segments that follow `{owner}/{slug}`
in the app's schema paths, joined with the set at this change as a floor and, since the same
date, the dashboard's project views (`paths.PROJECT_VIEWS`); that set refuses a slug at
`POST /projects` (`reserved`). The first segments the hub and the dashboard use are refused as
human handles, at registration and in `owner create` (`paths.RESERVED_FIRST`, §16.11).

**Reason:** an old path always has a route word where a new path has a
slug, so recognising it needs no database, and the answer cannot say
whether a project exists. Reading the routes from the schema follows
every route added later. The floor keeps a word reserved even if its route
ever leaves the schema. The badge and swarm addresses had to move in this
PR: a lookup by the current slug alone is ambiguous once two owners share
one, and a project made after the migration has no old address.

**Rejected alternatives:**
- Walking `app.routes`: FastAPI hides included routers behind internal
  objects, and their paths are not listed there.
- Comparing the CLI's version with a minimum: every caller of an old path
  is outdated already.

## The namespace leaves two hooks for the trust and alias cards

**Id:** 3de94ffb-3359-4af4-b0f7-0f6ffba9d903
**Type:** constraint
**Status:** superseded
**Superseded by:** 0f3b8a52-6c1e-4d7a-9b24-7e1c5d90a3f6
**Evidence:** confirmed
**Source:** the coordinator's ruling of 2026-10-27: this change lands before the hub cards for trust × role (`tsk-tryqzr76gh9q`) and for handle aliases (`tsk-xsqc4whfqj4h`), with the hooks named so that they are found
**Verification:** corroborated — both hooks are used: `resolve_owner` resolves aliases through `handles.human_id_of` (handles.md); the migration adding `action` starts with no rows to rewrite, and paths are stored as sent, in the `<owner>/<slug>` form of the call (trust.md)

The hub had neither handle aliases nor a trust column, nor a request
`action`, when the namespace came. Two places stand in for them:
- `namespace.resolve_owner` resolves a namespace owner by the current
  handle only. The alias card extends this one function, so that
  `<old handle>/<slug>` reaches the project (§6.25 "Resolution").
- Migration 0060 rewrites no `action.path`, because the column does not
  exist yet. The migration that adds `action` writes paths in the
  `<owner>/<slug>` form.
The namespace owner is chosen by the `owner` role (the oldest active human
with it), since that role becomes trust `owner` in the trust migration.

**Reason:** the coordinator ordered this change first because it rewrites
every project route. Both cards would otherwise conflict with it on nearly
every file.

## Migration 0060 picks the namespace owner, stops rather than guesses, and keeps a downgrade possible

**Id:** a5ba3910-0b5d-496b-a065-9e55eac4ecfc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.25 "Migration from instance-wide slugs"; the hub schema at 0055 (no creator column)
**Revisit when:** the project table records its creator

The namespace owner is the human with the oldest active `owner` membership,
ties by id. The creator's membership is the first of every project, so
while the creator is still an active owner it is the creator. A project
without such a human, a slug that is a route word, or a human handle that
is a dashboard word stops the migration. The message names each one for
the operator. Every existing project keeps its slug as `legacy_slug` (the column was dropped by 0086). A
limit's `show_reason_in` is rewritten to full names. The downgrade appends
the project id to slugs that two owners share (all but the oldest), as
0032's downgrade does for handles, so that the old instance-wide key holds
again.

**Reason:** the contract makes the creator the owner, but the schema keeps
no creator. The first owner membership is the creator by construction.
Guessing an owner for a project without one would hand a namespace to the
wrong person.

**Rejected alternatives:**
- An agent or a removed human as the fallback: the namespace owner is a
  human with trust `owner` (§6.25).

## A stale transfer `go` withdraws its request after the answer rolled back

**Id:** 7b5643b4-4feb-4a02-a037-9883745656da
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §6.25 "Transfer" (refuse the answer, withdraw the request, change nothing); the proposals mechanism of `hub/src/maity_hub/proposals.py`
**Revisit when:** a second proposal kind needs to close its request on a refused answer, or the answer route gets a general way to commit part of a refused call

The transfer is a `project_transfer` proposal. Its settle hook runs inside
the answer's transaction. When the `go` no longer applies (a changed owner
or name, a receiver no longer owner, a taken slug), the contract wants the
answer refused **and** the request withdrawn, with nothing else changed. The
hook raises `proposals.Stale(error, request_id, reason)`. The answer's
transaction rolls back completely, and the answer route then withdraws the
request in a transaction of its own (`close_request`, which does nothing if
the request is no longer open) and raises the error.

**Reason:** a refusal is an exception, and every write before it rolls back
with it, the withdrawal included. Two transactions keep the refusal's
"nothing changes" for everything but the withdrawal the contract asks for.

**Rejected alternatives:**
- Withdrawing in the answer's transaction and returning an error outcome:
  the answer, already recorded in the same transaction, would commit with
  it, and the error would bypass the hub's error rendering
  (`Maity-Error`).
- Leaving the request open as other failing settles do (`proposals.md`):
  the contract says it is withdrawn, and a stale `go` would stay
  answerable forever.

## Renames and transfers per day are counted from `project_updated` events

**Id:** 74f0a2a8-d9ac-413d-a14b-fde9f3a0ad8c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §6.25 "Aliases" (3 per 24 hours per project), §6.24 (a name taken back leaves the list)
**Revisit when:** the event log is pruned within 24 hours, or a rename stops emitting `project_updated` with `full_name`

`namespace.check_change` counts the project's `project_updated` events of
the last 24 hours whose `fields` include `full_name`; `Retry-After` is
counted from the oldest of the last three. A name taken back is removed
from `project_alias`, as a handle taken back leaves a member's aliases
(§6.24), so the list never shows the current name. It is never given to
another project either, since it is the current name again.

**Reason:** every rename and every transfer emits exactly one such event in
the transaction that changes the name. The log is already the record, and
counting from it needs no migration.

**Rejected alternatives:**
- Counting `project_alias` rows by `created_at`: a name taken back adds no
  row and removes one, so the count would miss changes.
- A counter column or a table of changes: a migration and a second record
  of what the log holds.

## Claiming a slug locks the namespace owner's row

**Id:** 40bb824a-6d56-405e-bca1-5bae5600ecdc
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** review of the rename and transfer pull request (a create racing a rename); `docs/api.md` §6.25 "a full name belongs to one project, for good"
**Revisit when:** names and aliases move into one table with one unique index, or projects get an owner other than a human

`namespace.taken` locks the namespace owner's `human` row (`FOR UPDATE`)
before it looks. Every caller is about to claim the slug: a create, a
rename's `check_change`, and a transfer's `go`. Claims in one namespace
therefore run one after another.

**Reason:** a project's slug is unique per owner by `uq_project_owner_slug`,
and an alias is unique by its own index. Nothing ties the two together. A
create of `s` that checked before a rename away from `s` committed could
otherwise commit beside the alias `s`, and the old name would then resolve
to a different project.

**Rejected alternatives:**
- One constraint across both tables: SQL has no unique index spanning two
  tables, and a shared name table would be a migration of every project.
- Checking again just before the alias insert: without a lock the second
  check races in the same way.

## A transfer asks for no step-up until the second factor lands

**Id:** ab5aa0b9-37cf-4d45-abe4-96b1326747e4
**Type:** workaround
**Status:** superseded
**Superseded by:** 5d5697b1-c05e-4e37-b0cf-91e7dceeadb4
**Evidence:** confirmed
**Source:** `docs/api.md` §6.25 and the endpoint table (the namespace owner transfers "human, with the step-up"); review of the rename and transfer pull request
**Revisit when:** the second-factor pull request #471 (`second_factor.require_step_up`) is on `main`; card tsk-svg6mfthm7xv

`POST /projects/{owner}/{slug}/transfer` does not call a step-up yet: the
hub this landed on has no second factor. Whichever of the two pull requests
merges second adds `second_factor.require_step_up(conn, hub, caller)` to the
transfer route before `transfer(...)`, plus a test. Until then a stolen
session of a namespace owner can file a transfer, which still needs the
receiver's `go`.

**Closed:** the second factor is on `main`, and the transfer and its `go` ask for it; why, and what is
asked, is the entry below (tsk-svg6mfthm7xv).

## A transfer and the `go` that moves a project ask for the step-up

**Id:** 5d5697b1-c05e-4e37-b0cf-91e7dceeadb4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §2.8.4 and §6.25 (#698 names the `go`); the card tsk-svg6mfthm7xv
**Revisit when:** a transfer may be answered by something other than a human's session, or §2.8.4 lists another call that moves a project

`transfer_project` checks the caller's authority (`project_names.authority`: a human, the namespace owner
or an owner of the project's organisation, through `project_names.require_namespace_owner` in the
transfer's own words, the one check the repository confirmation, the public page and the GitLab token
ask too) and then `second_factor.require_step_up`, before it files or
moves anything. That covers the three ways the call itself moves a project: into an organisation by one of
its owners, out of an organisation to a human who is an owner, and an owner's hand-over of an
organisation's project to themselves. The `go` that moves a project is asked as well, on the project route
and on the personal route of an organisation's consent (`routes.requests._step_up_for_a_transfer`, only for
`reply_id: go` on a `project_transfer` request); a `no` and a withdrawal change nothing and are not asked.
A caller who is not an owner gets `forbidden` and not `step_up_required`, because the authority comes
first.

**Reason:** the `go` is the call that changes the owner. A stolen session of the receiver would
otherwise complete a transfer that the sender's own session could not even file.

**Rejected alternatives:**
- Step-up on the filing only: the receiver's `go` is the half that completes the move.
- Step-up on every answer of a transfer request, a `no` included: it refuses nothing a thief could use and
  would ask a human who is declining.
- Step-up before the authority check: a non-owner would learn that a step-up exists for a call they may
  not make.

## A human membership that ends checks the namespace owner

**Id:** 035104e6-f041-4d9e-9813-163671458358
**Type:** constraint
**Status:** needs-review
**Evidence:** inferred
**Source:** `hub/src/maity_hub/routes/members.py` (demotion and removal); review of the rename and transfer pull request
**Revisit when:** a route deletes a human account or ends a human's membership in another way

A project's namespace owner must stay one of its owners (§6.25). Today a
human's owner membership ends or drops in two places, the demotion by
`PATCH` and the removal by `DELETE` in `routes/members.py`, and both call
`namespace_owner_of` after the last-owner checks. A route added later that
deletes a human account, or ends a membership any other way, has to call it
too. Otherwise a project keeps a namespace owner who is no longer in it.

## A namespace holds at most `max_projects_per_owner` projects, archived ones counted, and an archived project leaves the availability sweep

**Id:** d4151a3a-29ff-48fd-8901-2389727444c7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision req-00cc32g6kbcs; the card tsk-6q1z2z9t334e and the coordinator's answers on it; `docs/api.md` §16.5, §6.1, §6.25, §6.26, §20.1, §20.6
**Revisit when:** plans (§2.7, part two) set the caps per plan, or archived projects should free their place

`limits.py` holds a third cap, `max_projects_per_owner` (default 10), with the same source rules as
the other two, and one value for humans and organisations alike. `limits.refuse_project_over` locks
the namespace owner's row (`human` or `org`) and counts every project with that `owner_id`,
`archived` included; `POST /projects` calls it after `_creation_owner`, a transfer when it is filed
(both paths of `project_names.transfer`) and again in `project_names.settle` before `move_to`, where
a refusal becomes `proposals.Stale`: the request is withdrawn and nothing moves. `settle` reads the
cap from `Settlement.hub`, which the two answer routes of `routes/requests.py` pass; `close_request`
passes none, and no transfer is settled there. The availability sweep selects only projects that
are not `archived` for its work per project. The jour-fixe worker still goes over every project:
`rounds.open_round` refuses an archived one with `project_closed`, so `handle_schedule` records each
slot as `skipped`/`project_closed` (§20.1), and `handle_deadlines` finishes a round that opened before
the archiving (§20.6). The other periodic runs are unchanged and still reach an archived project:
work open when it was archived goes on by time (a lease's `claim_expired`, a takeover filed before
archiving that settles with `window_elapsed`; `commitment.py`, `holder_stalled.py`,
`not_listening.py`), the forge runs (`probe.py`, `images.py`) select projects by their repository,
not their state, and housekeeping (retention, deletion) must run whatever the state. Revoking a
runner is no periodic run either: the request revokes the runner's credential at once
(`routes/runners.py`), and under the owner's `agents: "stop"` override its agents' credentials too
(`runner_revoke.py`); only an agent credential revoked after `stop_grace_seconds` is written when it
is next used.

**Reason:** plain hardening of the hosted instance against runaway creation, and the maintainer's
decision of the cap; counting archived projects keeps the cap a cap (archiving and creating would
otherwise lift it), and leaving archived projects out of the availability sweep spares them a run
that goes over every project each round. The jour fixe keeps its contract instead of a filter of its
own: §20.1 records a slot of an archived project as `skipped`/`project_closed` and §20.6 lets an
opened round finish, a closing project included; dropping archived projects from the jour-fixe
worker left an open round standing still (in `reporting`, for one) and turned the slots into
`missed`/`hub_down` after unarchiving (the lead's decision on review round 2 of the card). The owner row is the lock because the
organisation's row is already taken before any project row (`lock_project`), and creation takes no
project row at all.

**Rejected alternatives:**
- Counting only live projects: archive, create, archive again would have no ceiling.
- A cap per human across every organisation they own: the decision names the namespace, and an
  organisation's projects are not one member's.
- Checking the transfer only when it is filed: a namespace that filled up before the `go` would be
  taken over the cap by the move.
- Removing archived projects from every periodic run (a freeze): work open at archiving would stop
  midway (a lease that never expires, a takeover never settled), housekeeping must run anyway, and
  each run would need its own rule for what passed meanwhile. Such a freeze would be a change of
  its own, specified first; the card asked for the cap.
- A jour-fixe filter of its own for archived projects: it broke §20.1 and §20.6, a round open at
  archiving stood still (in `reporting`, for one) and the slots turned into `missed`/`hub_down`
  after unarchiving (review round 2 of the card).

## For 0.1.0 the operator deletes by hand an alias that is `outsiders` or `claim-requests`

**Id:** 5486f02f-487e-44b4-9e21-2a1741e6327d
**Type:** decision
**Status:** superseded
**Superseded by:** de128cf9-8e88-47b0-9e0d-eefa5e874cf9
**Evidence:** confirmed
**Source:** the lead's ruling of 2026-12-01 on the 0.1.0 upgrade page; `namespace.reserved_holders` and `maity-hub migrate` at main 35f54f8d (#2317); the reviewer's second read of 637da004; review A3047 of PR #2332 (the delete only with the old hub stopped); `ROUTE_WORDS` at the tag `v0.1.0a13` (`hub/src/maity_hub/namespace.py:103-110`, neither word); at origin/main `namespace.route_words` and `ROUTE_WORDS` (`hub/src/maity_hub/namespace.py:87-111`), `namespace.resolve` (`namespace.py:163-186`), the dashboard's `movedTo` (`web/js/app.js:2726-2733`), `paths.PROJECT_VIEWS` (`hub/src/maity_hub/paths.py:124-130`), the create's and the rename's refusal (`hub/src/maity_hub/routes/projects.py:1064-1065`, `hub/src/maity_hub/project_names.py:155-156`), docs/api.md §6.25 "The slug" (lines 14456-14464) and `test_a_rename_needs_a_free_slug_that_is_no_route_word` with its comment (`hub/tests/test_project_names.py:87-96`)
**Verification:** corroborated — code read: `namespace.resolve` answers an alias with the project it belongs to and checks no reserved word, the dashboard links an old name on to the current `full_name`, and a create, a rename or a transfer to a route word is refused as `reserved`; a probe on another branch (f52cd544, not main) gave 200 with the current `full_name` for both words, no run on main
**See:** https://github.com/oliver-zehentleitner/maity — 281820c9-2286-45c4-9389-603b7e8a3923 — as of 2026-12-01
**Revisit when:** the hub handles reserved aliases itself (migrate drops them, or a rename away from a reserved word writes no alias)

#2317 reserves `claim-requests` beside `outsiders` as a route word. `maity-hub migrate` stops
while a project's slug or alias holds such a word (`reserved_holders` reads `project_alias`
too), and a rename away from the word keeps it as an alias, which no API drops. For 0.1.0 the
upgrade page (`docs/upgrade/0.1.0.md`, "Before you upgrade") has the operator rename the
project through the a13 API before the stop and then delete that alias by hand, only for these
two words, only once the project no longer carries the word as its slug, and only while the old
hub is stopped: after the hub is scaled to 0 and the backup is checked, before migrate ("Stop
the hub for the upgrade", step 6), with writes stopped from the delete until 0.1.0 runs. This is
a narrow exception to "a full name, once used, belongs to one project forever" (§6.25,
"Uniqueness").

**Reason:** the alias's redirect is lost; the name cannot pass to another project because the
word is reserved. So an old link never leads elsewhere, which is what the rule that a full name
stays with its project protects. a13 reserves neither word (its `ROUTE_WORDS` at `v0.1.0a13`,
`namespace.py:103-110`), so the delete waits until no a13 hub runs: an a13 hub still serving
after it could give the freed name to another project. Without the step the upgrade cannot pass
migrate.

**Alternatives considered (deferred, not rejected):**
- A hub change so that migrate drops a reserved alias itself, or a rename away from a reserved
  word writes no alias: left for a card after the launch, not decided against.
- Waiting for tsk-ta7n3grzyfmg before the upgrade, which would keep the redirect: deferred, not
  rejected; the step keeps the 0.1.0 upgrade moving now.

## A project alias stops migrate only over a word that owns the second segment

**Id:** de128cf9-8e88-47b0-9e0d-eefa5e874cf9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling on card tsk-ta7n3grzyfmg (option (d) of the plan, with (a), (b) and (c) rejected for the reasons below), 2026-12-02; the lead's second ruling on the card, 2026-12-03, after review A3187: an alias keeps blocking for the words that own a second segment (today `agents`); the contract text in `docs/api.md` §16.11 "When the list grows" and §6.25 "Aliases", proposed in this change and to be adopted by the maintainer at merge-ready, as the earlier contract changes were; until that merge it is the proposal, not the adopted contract; the routes `GET /projects/{owner}/{slug}/outsiders` and `GET /projects/{owner}/{slug}/claim-requests`, `namespace.resolve` and the rename's `reserved` refusal (`project_names.py`), read at origin/main 4a462c05; for `agents`, `paths.never_a_page` (`hub/src/maity_hub/paths.py`, the `/<handle>/agents` case and the skip of `/<owner>/agents/…`) and the dashboard's route parser (`web/js/app.js`, the person scope for `/<handle>/agents` and the agent page under `/<owner>/agents/<handle>`, dispatched before `movedTo`), read at d76a8719; reviews A3186 and A3187 of the first head, which found the `agents` case
**Verification:** corroborated — `test_a_project_renamed_away_from_a_reserved_word_passes_migrate_and_its_alias_still_resolves` (`hub/tests/test_namespace.py`), for `outsiders` and `claim-requests`: after a real rename `reserved_holders` is empty, `maity-hub migrate` exits 0, the old name answers 200 with the current `full_name` and its dashboard address the shell's 200, and the word is still `reserved` for a create and a rename; `test_an_alias_that_holds_agents_still_stops_migrate_and_is_named_with_its_remedy`: after a real rename of a project `agents` the alias is named, migrate exits non-zero naming it and the hand delete, `/maintainer/agents` answers 404, and after the delete migrate exits 0; `test_the_words_that_own_the_second_segment_are_the_ones_never_a_page_reads_there` (`hub/tests/test_paths.py`): of the reserved slugs only `agents` reads otherwise than a free slug in `never_a_page`
**See:** serving.md#the-app-shell-is-one-route-that-matches-last-the-hubs-own-paths-and-the-reserved-words-have-one-list-in-code — 261f1ce2-819b-4aac-ae4a-387bb83d0907 — as of 2026-12-02
**See:** namespace.md#for-010-the-operator-deletes-by-hand-an-alias-that-is-outsiders-or-claim-requests — 5486f02f-487e-44b4-9e21-2a1741e6327d — as of 2026-12-03
**Revisit when:** a change gives a further reserved word a page or a route of its own at the second segment (`/<owner>/<word>` in the dashboard, `/projects/{owner}/<word>` in the API): it adds the word to `paths.SECOND_SEGMENT_WORDS`, so its aliases stop migrate; or the hub gets a way to clear such an alias itself, which would replace the hand delete

`namespace.reserved_holders` names handles that are reserved first segments, slugs that are route
words or project views, and project aliases that are a word owning the second segment
(`paths.SECOND_SEGMENT_WORDS`, today `agents`). An alias that holds any other reserved word, one
that is a third segment only, does not stop `maity-hub migrate`, and the start's log does not
name it. `resolve`, the rename and transfer
(`move`) and `taken` are unchanged: a rename away from a reserved word still writes the old slug
as an alias, the alias still leads to its project (200, the current `full_name`; for a
third-segment word the dashboard replaces the address too), it counts toward `max_aliases` as every alias does, and nothing in the
hub deletes it. The word stays reserved for every new slug, the project's own rename back included (the
reserved check comes before taking an alias back). On an instance where the 0.1.0 hand delete
(5486f02f) already ran, those names stay `not_found`; nothing restores them. No data is written
and there is no migration.

`agents` differs because the dashboard already owns the second segment under it:
`/<owner>/agents` names nothing (`404` with the shell, the person scope's "not found") and
`/<owner>/agents/<handle>` is an agent's public page, dispatched before the dashboard leads an
alias on, and an agent's handle may be a view word such as `overview`. So an old link to a
project once named `agents` (`/<owner>/agents/overview`) opens an agent's page, while the API
would still resolve the alias: the old link leads somewhere else, which §6.25 rules out. Such an
alias stays a holder: migrate names it as `project alias 'agents'` and says that an alias cannot
be renamed and is deleted by hand with the hub stopped, as 5486f02f had the 0.1.0 upgrade do for
`outsiders` and `claim-requests` (`docs/upgrade/0.1.0.md`, step 6 of "Stop the hub for the
upgrade"). After the delete the name answers `not_found` and no project can take it. So this
entry supersedes 5486f02f only in part: the hand delete is no longer needed for the two
third-segment words it named, and stays the remedy for an alias over a second-segment word.
`tests/test_paths.py` checks `SECOND_SEGMENT_WORDS` against `never_a_page`, so a word that gets
a page at the second segment later cannot slip past the check.

**Reason:** the refusal asks the operator to "rename it first", which is impossible for an
alias; the only way out was a hand delete, which breaks the rule that an alias is never released
(§6.25). For a third-segment word a blocking alias protects nothing: the words that §16.11
reserves for a slug are third segments (`/projects/{owner}/{slug}/outsiders`,
`/<owner>/<slug>/board`), so no page or route answers `/<owner>/<word>` in the alias's place, and
no project can take the word, so an old link can never lead somewhere else. For a word that owns
the second segment the alias cannot keep that promise in the dashboard, whatever the hub does with
it, so the hand delete, which ends the alias in the API too, is the lesser break: an old link then
answers `not_found` everywhere instead of an agent's page in one place and the project in the
other. Why the earlier rule counted project aliases at all is unknown: it came
in with #613 (f1f5df50) and the contract sentence that names them, with no reason recorded
beside them; 261f1ce2 records why the gate sits at migrate, not why it reads aliases. The
contract's wording that a handle alias stops migrate is left as it was; `reserved_holders` has
never read handle aliases, and that difference is an open point outside this decision.

**Rejected alternatives:**
- (a) `resolve` skips aliases that are reserved words, and migrate stops counting them: the
  redirect is lost and nothing is gained, since the reserved words are third segments and never
  collide; a later release reserving a word a live alias holds would break its links silently.
- (b) migrate deletes reserved aliases itself, before alembic runs: it writes and deletes data in
  the migrate run, for every future reserved word, with no way back, and needs the old hub stopped,
  which migrate does not enforce.
- (c) migrate keeps blocking and `resolve` ignores reserved aliases: it does not fix the card,
  because migrate still stops while no rename can clear an alias.
- No alias blocks migrate, `agents` included (the first head of the change, d76a8719, with the
  dashboard 404 accepted in a5df20ca): an old `/<owner>/agents/…` link would open an agent's
  page while the API still resolved the alias, a split the reviews of that head flagged as
  breaking §6.25; rejected in the lead's second ruling.
