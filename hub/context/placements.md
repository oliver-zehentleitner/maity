# Placements

Why the hub's placements (`docs/api.md` §15.5–15.7) behave where the contract left a
choice. The rules themselves are in `maity_hub/placements.py` and the contract.

## A preset change keeps who may start agents and how many

**Id:** 8ed2416d-faf2-4523-99cd-2ac370694500
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation of placements, 2026-10-22; confirmed by the contract owner the same day, written into `docs/api.md` §6.1

Changing `policy.preset` refills the policy fields from the preset, except
`signing`, `spawn_requests` and `max_placements` (`policy.KEPT_ON_PRESET`).
Every preset fills `consent` and 8 when a project is created.

**Reason:** a preset is chosen for how cards and reviews work. Refilling
`spawn_requests` would quietly move a project from `off` to `consent`,
letting agents propose starting other agents, and a refill of
`max_placements` would reset a limit someone set on purpose. `signing`
had the same problem and was already kept.

**Rejected alternative:** let a preset refill every field, as it does for
the card rules. Simpler, but a switch made for one reason would change
who may spend the operator's compute.

## Only a `go` approves a placement proposal

**Id:** 5f5e0948-537a-4d24-8644-1dcde9cec453
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation of placements, 2026-10-22; confirmed by the contract owner the same day, written into `docs/api.md` §15.6

A consent request that carries a placement settles the placement when it
is answered: the reply `go` approves, every other answer refuses — `no`,
and also an answer with text only.

**Reason:** a consent request can be answered with free text. If only
`go` and `no` settled the placement, a text answer would close the
request and leave the placement pending forever, with nothing left to
answer. Treating anything but an explicit `go` as a refusal keeps the
safe direction: an agent never starts without a clear yes.

**Rejected alternative:** refuse text-only answers to placement consents.
That would add a special case to the generic answer endpoint for one
class of request.

## Who gives the go to an agent's placement proposal

**Id:** cd93203d-f56f-4860-8cc8-7564db18ae7e
**Type:** decision
**Status:** superseded
**Superseded by:** 22e17362-56cb-4bf7-94fa-c245119e6eac
**Evidence:** confirmed
**Source:** `docs/api.md` §15.6 and the runner design's open question 3, 2026-10-22; the hub review of PR #111

A consent request for a placement is answered like every consent request:
by a holder of `requests:answer` (the owner, `admin` and `proxy` roles,
agents included), never by the proposer. The runner's owner is not asked
as such. An admin agent's `go` can therefore start an agent on a human's
runner without that human's go.

**Reason:** the contract keeps one answering rule for all consent
requests until the maintainer decides the open question. The hub checks
again at the `go` whether the runner and the spec are still allowed.

**Alternatives:** unknown until the maintainer decides. One in
discussion: only the runner's owner may give a placement's go.

**Revisit when:** the maintainer answers the design's question 3.

## A placement's consent needs a human unless the project says otherwise

**Id:** 22e17362-56cb-4bf7-94fa-c245119e6eac
**Type:** decision
**Status:** superseded
**Superseded by:** a35d39cd-b7ca-4cd8-941d-a420ba73336e
**Evidence:** confirmed
**Source:** `docs/api.md` §6.1 and §15.6 (contract #137), 2026-10-22
**See:** https://github.com/oliver-zehentleitner/maity — 97a02556-475b-4041-8db5-6ce845ceb7fa — as of 2026-10-22

`policy.spawn_consent_by` decides who answers a placement's consent
request. Under `human` (the default, and what every project made before it
gets) only a human holding `requests:answer` does; an agent's answer is
`forbidden` with `details.reason: humans_only`, checked before
`self_answer`, and the request is left out of the agent's `to_answer`.
Under `role` the rule of every other consent request applies: any holder of
`requests:answer`, agents included, never the proposer. Only a human sets
the field, and a preset change keeps it.

**Reason:** the maintainer's decision: starting an agent spends compute and
model budget, so a human gives the go unless the project's admins agree
otherwise. `humans_only` first because under `human` no agent may answer at
all; `self_answer` would name a narrower reason than the real one. Kept on
a preset change like `signing` and `spawn_requests`, the fields that govern
what humans decide: a preset must not loosen it in passing. §6.1 lists it
among the kept fields since the contract owner's ruling on #185 (#186).

**Rejected alternative:** only the runner's owner gives the go (the open
question this replaces). Not chosen by the maintainer; the policy names a
class of answerer, not one person.

## Only the runner's owner answers a placement's consent request

**Id:** a35d39cd-b7ca-4cd8-941d-a420ba73336e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §15.6, the maintainer's decision of 2026-11-16 (tsk-qgmz0yrc3g5x)
**See:** https://github.com/oliver-zehentleitner/maity — 320a6e51-5a65-4684-8da8-df911d4273c1 — as of 2026-11-16
**See:** placements.md#a-placements-consent-needs-a-human-unless-the-project-says-otherwise — 22e17362-56cb-4bf7-94fa-c245119e6eac — as of 2026-11-16

An agent's placement proposal under `consent` files a personal request to
the runner's owner (`human:<id>`), answered only by that human directly
under `/requests/{id}/answer`; `policy.spawn_consent_by` is kept and no
longer read for placements. Creating, changing the spec of, moving onto,
starting, restarting and nudging a placement is refused off the runner's
side with `forbidden`, `details.reason: runner_owner_only`. Who is on the
runner's side is the caller's relation to the runner
(`placement_access.Relation.on_side`, see the entry on the relation and its
table below); the routes no longer carry predicates of their own for it.

**Reason:** the project-wide rule that only a runner's owner places agents
on it (see the root entry); a project request answered by
`requests:answer` could be given by a human who does not own the runner.

**Rejected alternative:** keep the project request and check the answerer
against the runner's owner. The owner need not be a member of the
project, and a project request does not reach a non-member; the personal
request does, and it already has an answer route of its own.

## A runner's stop revokes its agents' credentials when they are next used

**Id:** 61d651db-f260-4baf-9af2-498d711d0492
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of `on_runner_revoke` (`docs/api.md` §15.3), 2026-10-23
**Revisit when:** something must happen at the moment a grace ends (an event, a notice), or a credential that is due but unused should leave the database

Under `stop` the agent credentials of the closed placements are revoked
`stop_grace_seconds` after the runner's revocation. The hub writes when
(`credential.revoke_due_at`) and on whose authority (`revoke_due_by`). From
that moment the credential is refused (`credential_revoked`, reason
`runner_revoked`), and the first call after it writes the revocation in a
transaction of its own, because the call's own transaction rolls back with
the refusal. Until then the credential view and the counts show it as
revoked once it is due. With the owner's `agents: "stop"` they are revoked
at once.

**Reason:** the grace only has to hold for the agent that would use the
credential, and every use passes the auth check, so the check is where it
ends. No clock has to fire for a credential nobody uses, and the views
tell the owner the truth at any time.

**Rejected alternatives:**
- A sweep worker that revokes due credentials, like the forge probe's.
  It is one more thread per process, races the auth check by up to its
  interval, and a credential nobody uses gains nothing from being written
  sooner.
- Revoking at once and leaving the grace to the agent's stop request.
  The agent could not park its work: its next call, the checkpoint
  included, would already be refused.

## An owner's stop locks the runner's projects before it reads their placements

**Id:** 0474abb0-ecd1-459f-a1d2-80fa9aaea5e5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of the owner's stop over retained clones (`docs/api.md` §15.3), 2026-11-13
**See:** placements.md#a-runners-stop-revokes-its-agents-credentials-when-they-are-next-used — 61d651db-f260-4baf-9af2-498d711d0492 — as of 2026-11-13
**Revisit when:** a pickup's exchange stops taking its project's lock first, or another caller of `apply` holds project locks before it

`runner_revoke.apply` takes `events.lock_project` on every project it acts
in, in the order of their ids, after the caller's lock on the runner's row
and before it reads any placement. Under the owner's `agents: "stop"` those
are the attached projects plus every project where a placement of the
runner is active or still has its clone on the machine; the stop then
revokes each credential such a placement names.

**Reason:** a pickup's exchange takes its project's lock first and checks
its placement and the runner under it. With the stop's reads under the same
lock, an exchange either committed its credential before the stop reads the
placement, or waits and then finds the placement closed or the runner's
credential gone. The order runner row, then projects by id, is the one
attaching and removing already take. The account's deletion locks its
namespace's projects before its runners, so it takes the projects the removal
of its runners will lock (`runner_revoke.projects_to_lock`) in the same
id-ordered pass as its namespace's: two deletions with clones in each other's
namespace then wait for one another instead of deadlocking, and `apply` only
takes locks the deletion already holds.

**Rejected alternative:** reading the placements first and re-reading each
`credential_id` after locking. It needs a second read per placement, and
the set of placements read before the lock could still miss one the
exchange was changing; locking first leaves one read that is right.

## Every change of a runner locks its live credential before its row

**Id:** d4a8c42e-5a12-4e72-a16e-efc7b4c88d57
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-8s3fgn5bsyjr, from the review of pull request #1768 (the revoke route locked the runner row before its credential), 2026-11-14; the review of pull request #1823 (1020 on MariaDB 11.8 from the credential lock through a subquery), 2026-11-15; `hub/tests/test_runner_revoke.py`: `test_a_change_of_the_runner_waits_for_its_call_instead_of_deadlocking`
**See:** reports.md#a-suspension-takes-the-account-lock-first-every-issue-waits-for-it — 525c4922-109b-418f-82e2-0b02b285b946 — as of 2026-11-14
**Revisit when:** a runner's own call stops writing its credential's row before the runner's, or a new path locks a runner row and then writes its credential, or MariaDB stops failing a locking read whose subquery saw an older row (1020)

Every authenticated runner call writes its credential's row and then the
runner's (`auth/caller.py`, and `hello` again in its own transaction). Every
change of a runner that goes on to revoke or rewrite the credential takes
the two in the same order through one helper, `runners.lock`: the
unrevoked credentials first, then the runner rows, each in the order of
their ids. Its users are the owner's revoke and removal (`_own_runner`
with `lock`), a re-pair's exchange (`_consume`), the account's deletion
and the suspension. The project locks of an owner's stop follow both.

`hello` also runs its transaction again after a deadlock (`db.retrying`),
as the authentication before it and the owner's routes (`idempotency.run`)
do. A credential that turns live between the
change's credential lock and its row lock (a re-pair whose new key
committed in between) is still written under the row lock, out of the
order; the retry covers that window.

`runners.lock` reads the runners' ids first, without a lock, and locks
the credentials by that list of ids, not through a subquery of the
runners. On MariaDB with `innodb_snapshot_isolation` (on by default
since 11.6, off on CI's 11.4) the subquery reads the runners in a
snapshot taken when the statement starts; when the statement waits for a
runner's call that then writes its runner row and commits, the locking
read fails with 1020 (record changed since last read), which no retry
covers. A literal list has no snapshot to compare with. The last read
locks the runner rows by `where` again, not by the list: a runner that
`where` selects only after the first read is still locked and returned,
only without its credential locked first. Of the callers, the owner's
revoke and removal and a re-pair select one runner by its id, which no
other transaction creates, so for them the two reads choose the same
runner. The account's deletion and the suspension select every runner of
the account; a runner a concurrent first pair creates in between is
still removed or stopped, and its credential is written out of the
order, which at worst is a deadlock that the retry covers.

The suspension locks, for its runners, exactly what the owner's stop locks
(`runner_revoke.projects_to_lock`), plus the projects of the account's own
live agent credentials. Its own list also took every project where a
runner ever had a placement. A placement whose clone was reported removed
gives the stop nothing to close or revoke there, so nothing in the
suspension writes in such a project.

**Reason:** two writers that take the same two rows in opposite orders
can each hold one and wait for the other; PostgreSQL and MariaDB then
abort one of them. The route retried, but `hello` failed with an error.
The runner's call cannot take the runner row first without a lock on
every call, and the credential is the row each call already writes first.

**Rejected alternatives:**
- Only giving `hello` the retry: the inversion stays, and every new
  caller of the two rows has to remember to retry.
- Locking the credentials through a subquery of the runners (the first
  version of `runners.lock`): one statement, but 1020 on MariaDB 11.6
  and later, which every caller would have to retry.
- Adding 1020 to `db.TRANSIENT`: it would retry every 1020, also one that
  is a lost update in code that read before it locked, and the shape
  that avoids it costs one plain read.
- Re-reading the live credential after the row lock and locking a new one
  then: that lock is out of the order again; one retried transaction is
  simpler.
- Keeping the suspension's wider project list: a second copy of the rule
  that drifts from `apply`'s, and locks taken for projects nobody writes.

## `runner_revoke.due` reads two kinds of credential row, so its `getattr` stays

**Id:** 8fc1bde8-a4d6-48ce-8da5-5339f81f6e5c
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up survey of the card tsk-wgg2t8ngx9xg and its review; `test_runner_revoke.py`
**Revisit when:** a runner credential gets its own check of a due revocation, or `revoke_due_at` moves to a table both kinds share

`runner_revoke.due(row)` is called with agent credential rows (`auth/caller.py`, `revoke_due`,
`not_listening.py`, `bridges.py`, `review_wake.py`, `merged.py`) and with a runner credential's row
(`auth/caller.py`, on every call a runner makes); `revoke_agent` itself never calls it. Only the
first has the column `revoke_due_at`, so `getattr(row, "revoke_due_at", None)` is not a fallback for
an old schema and is not dead defensive code; it is the one way the two callers share the check.
Since the card tsk-mdjps8xhj7qv the `getattr` is written in `runner_revoke.effective_revoked_at`,
which `due` asks and which `member_views.py` reads for the credential list and counts.

**Reason:** a survey for leftovers of older schemas found the `getattr`, and a first attempt to read the
attribute directly broke the runner's hello with a 500, which `test_runner_revoke.py` caught.

**Rejected alternatives:**
- Reading `row.revoke_due_at` directly: the runner credential's row has no such attribute.
- Two functions, one per row type: it would repeat the same three-line check for no gain.

## A pickup's join creates a new profile at the exchange, and the pickup stores nothing to replay

**Id:** cf956bec-8b32-4ae3-8ba6-73e3afe33e89
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §15.9 (the exchange creates the profile and the membership; the URL and code in the answer only, never in a stored idempotency outcome; a lost answer recovered by picking up again); the instance owner's and the coordinator's ruling on the rejoin, 2026-10-23; implementation session, 2026-10-23
**Revisit when:** a runner needs a pickup that is idempotent by key, or the contract lets a human's join replace a revoked instance too

`POST /runner/placements/{id}/join` writes a `join_link` that names the
placement, the runner and the generation. It is not run through
`idempotency.run`: an answer it stored would hold the URL and the code. A
lost answer is recovered by picking up again, which revokes the unused
join of the same placement. Three pickups per generation are allowed.

For a placement whose agent is a member, the join is for a new instance
(`new_instance`), within the team's `max_instances` (`instance_quota` at
the pickup and again at the exchange). A rejoin's join instead
`replaces` the instance of the placement's credential, which the
restart required to be revoked. That instance gets a new id; ids are
never reused (§6.17). The claims and assignments move to it, and the
lead, which the revocation cleared, stays cleared. Nothing is revoked a
second time. Only this path may replace a revoked instance
(`instances.require_replaceable(…, revoked=True)`), and it refuses a
live one (`credential_issued`). A human's join still requires an active
instance.

For a placement that creates a profile, the join holds only the handle and
the stored join fields. The exchange creates the profile, owned by the
human who created the placement, then the membership. It then binds the
placement's `credential_id` and membership, and clears `rejoin`.
Meanwhile that human may give the handle to another agent. The pickup
then refuses with `pickup_not_allowed` (`why: handle_taken`), so the
runner does not keep fetching codes that can never work. If the handle
is taken between pickup and exchange, the exchange answers `not_found`,
like any join that no longer works, and creates nothing. A `POST /agents`
or a join that runs while the placement is being created no longer gets
the handle too: the creation holds the handle's lock (the next entry).

The exchange checks the pickup again under the project lock. The
placement must still be active, approved, `desired: running`, at the
join's generation and on the same runner. The runner must not be
removed and must hold a live credential. A member's pickup, or a rejoin,
also needs the membership still active. Otherwise the answer is
`not_found`. Stopping or closing the placement, and revoking,
re-pairing or removing the runner or suspending its owner, also revoke
its unused pickup joins (`placements.revoke_unused_joins`). A rejoin refuses an instance that
already has a successor (`already_replaced`).

**Reason:** a profile created at pickup time would exist before any agent
ever joined, and every abandoned pickup would leave one behind. A
pickup's code is good for 300 s. Without the second check, a stopped or
deleted placement, a removed runner, or a member a human had removed
could still turn it into an agent credential: a new identity no human
had let in (§2.3 ᵃ, §15.6). The revocations alone would not cover a
state change that bypasses them; the check alone would leave live codes
behind. Both are kept. The
contract puts the creation at the exchange for that reason. Replaying a
stored answer is the usual way to recover a lost POST, but here it would
keep a live join code in the database.

**Rejected alternatives:**
- Creating the profile at the pickup, as a human's join does when it names
  a new agent: a profile without a member for every pickup that is never
  exchanged.
- A plain new credential for a member, outside the instance model: an
  extra identity that bypasses the team's quota, which §2.3 ᵃ makes a
  human's decision.
- Reusing the revoked instance's id for the rejoin: §6.17 never reuses
  an id; `replaces` keeps the line for the board and the takeover notes.
- A dedicated error for the taken handle at the exchange: it would tell
  whoever holds the link that the human has an agent of that name. The
  pickup's `handle_taken` goes only to the runner bound to that human's
  placement.

## A new profile's placement reads its handle under the handle's lock, after the project's

**Id:** af889d2e-167b-449a-87d2-83f31f04eb51
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's decision in a dated project message, 2026-11-22 (card tsk-88t5bec14qs3, follow-up N6 of a review); a review of the pull request, 2026-11-23, which found that join creation takes its locks in the other order; `hub/tests/test_join_pickup.py`: `test_a_new_profiles_placement_reads_its_handle_under_the_handles_lock`, `test_a_post_agents_waits_for_a_new_profiles_placement_and_finds_the_handle_reserved`; `hub/tests/test_placement_races.py` (a join, another project's placement and a rename against the placement, tsk-gt0htv1xp3p9); a review probe of the pull request on PostgreSQL 17 and MariaDB 11.8, 2026-11-23, which forced the rename/placement deadlock; a second review probe on PostgreSQL 16, 2026-11-23, which found the deadlock through the owner's `human` row between a placement and `POST /agents` or a join
**Verification:** corroborated — a review probe of the pull request (PostgreSQL 17, MariaDB 11.8) forced the rename-against-placement deadlock: the database aborted one side, the retry ran, and the rename answered 200 and the placement 400 `taken`; review probes on PostgreSQL 16 forced the deadlock between a placement and `POST /agents` through the owner's `human` row: the retry ran, and the side that waited second won (201) while the other ended 400 `taken`
**See:** placements.md#a-pickups-join-creates-a-new-profile-at-the-exchange-and-the-pickup-stores-nothing-to-replay — cf956bec-8b32-4ae3-8ba6-73e3afe33e89 — as of 2026-11-23
**See:** handles.md#a-rename-and-a-creation-take-a-lock-on-the-handle-they-want-not-one-on-the-whole-scope — ddfd0481-7a0a-4ebd-8a33-fc5e5c2787e1 — as of 2026-11-23
**Revisit when:** a pickup's exchange stops taking the project's lock before `create_profile`, join creation starts taking the project's lock before `create_profile`, a profile's rename stops emitting its events after the handle's lock, `POST /agents` starts taking a project's lock, `create_profile` stops locking the owner's `human` row before the handle's lock (or takes it after), or `placement.created_by` stops referencing `human`

Creating a placement that will create a profile (`{"agent":{"handle",
"display_name"}}`) takes `handles.lock` on the owner's scope and the
handle before it asks `handles.holder`, as `handles.ensure_free` does.
Before, it read the holder without the lock: a `POST /agents` of the same
owner and handle running at the same time saw neither the other's profile
nor the placement, both committed, and only the runner's pickup found the
clash (`handle_taken`). Now that `POST /agents` (or a join naming the
handle) waits for the placement and is refused `taken`, the placement
counting as the reservation (§6.24).

The handle's lock comes after the project's: the creation already holds
`lock_project` (and, for an admitted profile, the profile's row before it),
and a pickup's exchange calls `create_profile`, which takes the handle's
lock, under its project's lock too (`_consume`). Join creation does not:
it calls `create_profile` first and takes the project's lock only
afterwards, when the role is a project role (`validate_assignment`) or the
member rule counts its slot. With a built-in role under `members:admin`
it takes no explicit project lock, but its `join_link` insert checks the
foreign key to the project and takes a shared lock on the project's row,
which waits for a placement that holds that row. Such a join that already
holds the handle can therefore form the same cycle (a review finding, read
from the code). A profile's rename takes the handle's lock and then its
`member_updated` events lock the projects of its memberships. So join
creation and a rename take the opposite order to the placement; the
database aborts such a deadlock and `idempotency.run` runs the loser again.

A second cycle runs through the owner's `human` row, not the project's.
While `max_agents_per_human` caps the owner (the default does),
`create_profile` locks that row for its count (`limits.refuse_over`)
before it takes the handle's lock, on every path that gives a new profile
other than the exchange: `POST /agents` and join creation alike. The
placement's `INSERT INTO placement` takes the foreign key's shared lock on
the same row through `created_by`, after it holds the handle's lock. So a
`POST /agents` or a join that holds the owner's row and waits for the
handle deadlocks with the placement that holds the handle and waits for
the row, although `POST /agents` takes no project lock; the database
aborts one and `idempotency.run` runs it again, and the retry finds the
handle taken by the side that committed: in review probes on PostgreSQL
16, 2026-11-23, the placement won (201, the other 400 `taken`) when
`POST /agents` or the join waited first, and `POST /agents` won (201, the
placement 400 `taken`) when the placement waited first on the owner's row.

Tests: `test_a_rename_and_a_new_profiles_placement_of_one_handle_deadlock_and_one_wins`
forces the rename pair. The join test
(`test_a_join_naming_the_handle_waits_for_a_new_profiles_placement_and_finds_it_reserved`)
switches the agent limit off and runs the join in another project, so that
neither cycle forms: it shows the join waiting on the handle's lock alone,
with no retry. The join's project-row cycle and the owner-row cycle are
read from the code and seen in that probe, not driven by a test of their
own.

**Reason:** the placement reserves the handle for its owner (§6.24), so
its check has to hold until it commits, like every other path that gives a
handle; a clash found only at the pickup leaves a placement that can never
run. The lead decided to take the lock in this branch, after the project's
(confirmed). That this order is the exchange's and inverts against join
creation and a rename is read from the code (inferred): the first version
of this entry said join creation shared it, which a review found wrong.

**Rejected alternative:** taking the handle's lock before the project's
(the order of join creation and a rename). It would invert the order
against the pickup's exchange, which creates the profile of this very
placement's handle in the same project, instead. Either order inverts
against one path, and every path runs under `idempotency.run` or
`db.retrying`, so the order the placement already shared with its own
exchange stayed.

## Every runner credential revocation carries its consequences; a re-pair keeps what is closing

**Id:** e0dcc15d-55a3-4503-b3bc-8707d12c1bc4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up audit's finding on runner credentials (tsk-mrt77xgrexx4), the lead's answers to its open questions and the review of pull request #1768, 2026-11-13
**Revisit when:** a runner credential is revoked on a new path, the re-pair stops handing the placements over to the new credential, or the "revoke and tell" helper of the runner clean-up lands

`revoke_runner_credential` calls `placements.runner_credential_gone`
itself: the runner's unused pickups are revoked, and its closing
placements close at once, since no live credential is left to report
their end. A re-pair passes `replaced=True`: the pickups still end with
the credential that fetched them, but a closing placement stays closing,
because the new credential takes over the same placements (§15.3) and
reports the end. A suspension of the owner also stops each of the owner's
runners as the owner's `agents: "stop"` does, whatever the projects'
`on_runner_revoke`, like the deletion of the account. It revokes the
account's own agent credentials first (`suspended`), so the stop reaches
only other humans' agents (`runner_revoked`), with no human named as
having revoked them (`by` None): the hub acts, not the suspended person.

**Reason:** before, each caller had to remember the second call. The
revoke route and the leak path did; the suspension and the re-pair did
not, so a closing placement stayed closing until someone deleted it, and
a pickup fetched with the old credential stayed usable after a re-pair.
One call in the function every path uses cannot be forgotten. A
suspension ends everything the account holds at once, as its deletion
does, so the runners' placements end with it, not by each project's rule.

**Rejected alternatives:**
- Keeping the separate call and adding it to the two missing callers:
  the next new path would miss it again.
- Closing the closing placements on a re-pair too: the new credential
  can still report their end, and §15.3 says the re-pair hands the same
  placements over.
- Leaving the re-pair's pickups alive: the contract and the docstring
  say a pickup ends with the credential that fetched it.
- Applying each project's rule on a suspension: under `keep` the
  placements on the suspended account's runners would run on.

## A supervised session's long-poll is not woken by what only `all` names

**Id:** 6d1bbf82-abc4-4122-97a1-1db6f09b7f72
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §15.11 (resume accepts `supervisor`; the supervised wake set: the usual set minus events whose audience is only `all`, except `state_changed`, `policy_changed`, `rules_changed`); the coordinator's note that `supervisor` is a hint only, 2026-10-23; implementation session, 2026-10-23
**Revisit when:** another kind addressed to `all` turns out to need a supervised agent's attention, or the runner reads the stream itself instead of the agent's long-poll

The session stores `supervisor` from its resume. `GET …/events?wait=` reads
it once, at the start of the long-poll. `events.wakes` then wakes the
session only for what addresses it: its `member:` or `role:` term, or a
conversation naming it. `all` wakes it only for the three kinds above.
An `all` that carries another member's term beside it, such as a
sender's own, is still `all`. Such events stay readable and appear in the next
resume. The resume answers `hints.duty` (`supervised` or `self`) and
`membership.placement`. For a supervised session the generated rules gain
a "Supervised" section: no `maity wait`, end the turn after a checkpoint.
That markdown is in every supervised packet, even when the rules have
not changed since the cursor. An agent that resumes under a runner
must read its duty there.

**Reason:** under a runner every wake is a model run. A card created or a
member joined, addressed to everyone, would start a run in every
supervised agent of the project for nothing the agent has to do.

`supervisor` is a hint and nothing more. The agent's own environment
sets it (`MAITY_SUPERVISOR`, §15.11), so it proves nothing about who
started the session. It shapes the wake set, `hints.duty` and the rules
text. It never grants a right, changes a scope or skips a check.

## An outage is stored on the placement, apart from the notice it files

**Id:** 76af29b9-5de5-414d-bdb5-f33219e393cc
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §15.7 ("The owner is asked when an agent stops", contract #409); implementation session, 2026-10-26
**Revisit when:** a placement can have more than one outage at a time
**See:** https://github.com/oliver-zehentleitner/maity — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22

The placement row keeps `outage_since` and `outage_request_id`. A
current report of `failed`, or of `exited` with `quota`, opens an
outage when none is open, files the hub notice and stores its id. The
outage ends on a current `running`, on a stop carried out, and when the
placement closes. A uniform close (delete, project archived) ends it
when the close starts, not when the runner reports. Ending withdraws the
notice only while it is still open.

Two readings of the contract are this implementation's own:
- A failing report while `desired` is `stopped` opens nothing. The stop
  asked for the agent to end; how it ended is the stop carried out.
- A stop of a placement whose current report is already terminal ends the
  outage at once. Nothing is left running, so no later report would.

**Reason:** the owner may answer `seen` or withdraw the notice, which
closes the request and not the outage (§15.7). The request's status
therefore cannot tell whether an outage is open, and a second request must
not follow until the agent has run again.

**Rejected alternatives:**
- Deriving the open outage from the latest open hub notice of the
  placement: wrong as soon as the owner answers `seen`.
- A table of outages: a placement has at most one open outage, and the
  contract asks for no history of them beyond the requests.

## `join_failed` takes any hub error code as its detail

**Id:** b3e3875b-a834-4ad5-9641-fc19bac3ab92
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** tsk-sx6wt2yjqzjx (the first runner test, 2026-11-09: a pickup refused with `instance_quota` reached the hub as `join_failed` with `detail: null`); the plan approved by the project lead on that card, 2026-11-09
**Revisit when:** a join refusal's code could carry a value rather than name a rule, or the hub's error codes leave the form `[a-z][a-z0-9_]{0,63}` (whole value)

§15.7's lists of reasons and details are closed. `join_failed` is the
one exception. Its detail is the hub's own error code from the pickup or
the join exchange; for a `403 forbidden` it is the `details.reason` when
that has the code form, otherwise `forbidden`. The
hub takes any value in the form of its error codes there (the whole value,
no line break), also a code the list names for another reason. A pickup's `404`
carries no detail. It can mean the placement is gone, or a hub or proxy
without the route, and neither is the join token's `not_found`.

**Reason:** the runner and the hub each kept a list of join codes.
`instance_quota`, `member_join_limit` and `member_agents_max` were not on
the runner's list, so the operator and the lead saw `null` and no cause.
Any new refusal of a join would do the same until both lists were changed
and the runner was released. The code form keeps the rule that a detail
is never free text. For the join, the runner gives the child CLI a
random value of its own for each call. It reads the code only from the
child's last line, `maity-error <value>: <code>`, which the CLI writes
after a failure it handles itself, built from the error's code fields,
or `-` without one. Anything else fails closed with detail `null`: no
such last line, one without this call's value, a crash (its traceback
follows the line, so the line is not the last one), or an error output
the child could not write. The value is a correlation value, not a secret: it stands in the
command line under sudo or ssh. It keeps message text from passing for
the line, because the hub and the libraries write their messages without
knowing it, even a message that names the URL and the join code. A
child older than this writes no line, so the detail is `null` with it.

**Rejected alternatives:**
- Adding the three codes to the closed list: the next new join refusal
  would be `null` again, and each one would need a contract change, a hub
  release and a runner release.
- Free text from the join's error output: it can name the join URL and
  with it the token.
- Searching the join's whole error output for a code: a message or a
  traceback can carry text in the code's form, so it would pass for one.
- A fixed marker line (`maity-error: <code>`) as the last line: a refusal
  whose code is missing or not a code wrote no such line, so a message
  ending in a forged marker came last. The random value per call closes
  that, and the line comes after a failure the CLI handles itself.

## `login_needed` is a detail of `harness_missing`

**Id:** 6e6431f7-f1d8-48a1-aab2-5715ea9fe81b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** tsk-2amevk951g7h (the finding with its tests, the three options, and the project lead's ruling on that card, 2026-12-29)
**Revisit when:** the runner's start gate hands on a probe reason the hub's list lacks, or a login wait gets a reason of its own

A placement started on a tool the runner installed that waits for its
owner's login is reported `failed`, `harness_missing`, detail
`login_needed`. The hub and §15.7 take that detail. The code is the one
the capacity report uses as `harnesses[].reason` (§15.3).

Such a placement does not start by itself once the owner has logged in:
the runner steps no `failed` record again, and the login changes the
capacity report only. §15.7, §15.16 and the dashboard's text for this
detail therefore say that it has to be restarted after the login. Having
the runner start it again when it sees the login was considered and is
deferred, not rejected (tsk-fa11k9zd7d36).

**Reason:** the runner's start gate hands the probe's reason on as the
detail, and released runners already send `login_needed`. The hub refused
it, the runner sent the report again without the detail, and the owner
read "not installed" of a tool that is installed. Such a start is
reachable: a new placement is kept off a tool that is not offered, but a
restart, `desired: running` and the runner's own restart check no offer.
One hub release repairs every released runner, and a new runner against
an older hub behaves as before, because the runner still sends a report
again without a detail the hub refuses.

**Rejected alternatives:**
- The runner reports the existing reason `auth`: §15.7 and §15.14 describe
  it as the tool's own exit, never retried, and released runners would
  keep the fault until upgraded.
- The runner sends no detail for a probe reason outside the two the hub
  knew: it saves the refused call only, and the owner still reads "not
  installed".

## Usage: no price list, cards by hub time, and a shared run counts for both

**Id:** f9f61db3-b03b-4730-b092-4bbcea1bb7c8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answers of 2026-11-11 on card tsk-m6sq1g0xwwn5 (req-j9pyk9p5q3b9 for the shared run, req-272525w91jvf and req-2rfzehtgytp0 for the card readers, req-d5yq24ca6vh6 for the cards during the run, req-ej8gw7hcdmjj for hub-time attribution and its losses, req-xgj91endejrk and req-cyee4wf84bs6 for the owner boundary of the instance and agent totals); the team lead's review of the draft (a repeated run refused, the totals in the per-human tables); the contract reviews of 2026-11-11 on #1650 (two retry protocols on one call, a replay after the records are deleted, runner times stretched across runs and cards) and the team lead's decisions of the same day to attribute by hub time only and to bind a record to a run id the hub issues; contract `docs/api.md` §15.15
**Revisit when:** the hub is asked for a price list, a budget or a limit; or a run's work can be tied to one card
**See:** https://github.com/oliver-zehentleitner/maity — 5f6c87ce-132d-4f7e-921d-d74741f369fe — as of 2026-11-11

The hub never turns tokens into money: it shows a cost only where the
harness reported one, summed per currency, and says how many runs had
one. Which cards a run counts for is decided by hub time alone: when a
report changes `run` to `open`, the hub issues the run an id and keeps
the report's time (`open_run`), and a record counts for every card the
placement's instance held at any time between that time and the record's
`received_at`, not only those held when it arrives: a report with `done`
or a release during the run would otherwise drop the card the run
finished. A record names the hub's id as `run` and is taken only while
that run is open, at most once; one for a run that ended (after
`waiting`, any state other than `running`) or that the hub never opened
is `conflict` (`run_closed`) and is lost from every total. Only a real
change to `open` opens a run, so a repeat or an activity-only report
never restarts its interval. Any accepted report that does not keep a
run open ends it, whatever its generation. A new generation (a spec
change, a restart, a rejoin) ends an open run at once, and the old
generation's run takes no record. The new generation's first report with
`run: open` opens its run, whatever `run` the stored report still holds.
The runner's `started_at` and `ended_at` are shown as sent and pick
nothing. A run during which the instance held two cards counts in full
for each and is marked as shared; instance and agent totals count every
run once. A second record for a run with other numbers is refused
(`conflict`, `run_recorded`), not answered as a repeat; the `run` is the
call's only key, without an `Idempotency-Key`. The hub is to keep a
holding per card and instance (from, until) for this (not built yet),
since the card row keeps only its current claim. Card totals are for the
project's human members and the agent members whose runs counted for the
card, instance and agent totals by the owner boundary: the agent's owner
and the owner's own agents with trust `admin`, nobody of another owner,
the project's owner included; no public page shows usage.

**Reason:** a price list in the hub would make it a pricing and billing
system, which the maintainer keeps out, and prices change faster than
the hub. The runner cannot know which card a run worked on, and the hub
can only see which cards were held; any split between two held cards
would be a guess presented as a fact. The runner's clock is the one
input the hub cannot check: every rule built on `started_at` and
`ended_at` (limits, clamps to the runs the hub saw, overlap checks) left
a new way to stretch a run onto cards it never touched, round after
round of review. Two hub times the runner cannot move bound the run
instead, and the price is plain: a record that arrives after its run
ended is lost. Hub time alone cannot tell which run a record belongs
to once the next run has opened, so the hub names each run itself and
the record echoes that name. A run is one stretch between a change of
`run` to `open` and the next report that ends it, and it takes one
record; the hub can check both from the placement and the stored
records. A runner that sends a run twice with different numbers
has a bug, and a quiet `200` would hide its double counting. Two keys on
one call would answer the same resend in two ways (the key's replay, the
`run`'s `200` or `conflict`), and a key lives 24 hours while a runner
may resend later. A card row and the event log cannot say who held a
card when: a release names no instance and a rejoin rewrites the
instance in place.

**Rejected alternatives:**
- A price table per model in the hub: pricing, and the model name the
  maintainer chose not to send.
- Splitting a shared run evenly between the cards: a guess shown as a
  measured number.
- The cards held when the record is stored (the first draft): `done`
  closes a card and a release ends its claim, often within the run that
  did the work, so a card's total would miss the run that finished it.
- Picking the cards by the runner's `started_at` and `ended_at`, bounded
  by a 30-day and a 5-minute limit, clamped into the runs the hub saw,
  and refused when spanning two runs, outside its run or overlapping a
  stored one (the drafts up to the round-3 review): each rule closed one
  stretch and the next review found another, and the runner's clock
  stayed the input that picked the cards.
- Binding a record to the open run by `run_opened_at` alone, with only
  the runner's own run id in it (the draft at 80cbcdd9): a record of an
  earlier run arriving during the next one would look like that run's
  own and count on its cards.
- Moving the run's opening time on every report that carries `run`
  `open`: each report is a whole snapshot and a busy run sends one a
  minute, so the window would shrink to the last minute and drop the
  card the run finished; only a change to `open` sets it.
- Taking any number of records while one run is open, trusting the
  runner's one record per run: a runner that restarts and computes the
  run again under a new id would count it twice for the same cards; the
  hub takes one record per open run.
- Letting a report of an older generation open a run: the runner's old
  process is about to be replaced, and an opening the current
  generation never made would start a window for it; a run opened then
  loses its record, which is rare and stated.
- Letting only the current generation end a run: a `waiting` from the
  old process would leave the previous run open, and the old process's
  next run would be handed its id and count on its cards; ending a run
  can only lose a record, so any generation ends it.
- Keeping an open run across a new generation: the new generation
  could not open its own run while the old one stayed open, and nothing
  in the protocol makes the runner close the old one first.
- An id the runner chooses and sends with the opening report: it
  works, but leaves two ids for one run and a runner bug that reuses
  one; the hub's own id cannot repeat.
- The opening report's `seq` as the run's id: an event counter, not a
  promise to the runner.
- Accepting a record after its run ended and counting it by the run it
  names: the hub would need a log of every run's open and close, and a
  late record could still land on the cards of a run it did not belong
  to.
- Answering every second record for a run with the stored record: a
  runner's double count would stay invisible.
- Deriving the cards of a run from the card rows or the event log: a
  card keeps only its current claim, a release names no instance and a
  rejoin rewrites the instance in place, so past holdings would be lost.
- Writing a holding only on claim, takeover, cover, rejoin, release and
  close: an expired claim that `assign` hands to another member would
  stay open on the old instance and count its later runs.
- An `Idempotency-Key` on the usage record beside the `run`: two
  keys would answer one resend in two ways, and a stored key would
  answer a resend with the first `201` for 24 hours only.
- Totals for everyone who can read the project, public pages included:
  spend is the owner's business, not a visitor's.
- Instance and agent totals for the project's human admins as well (the
  draft up to the maintainer's answers): an admin who does not own the
  agent would read another owner's spend; the maintainer chose the
  owner boundary, the same for humans and agents, and accepted that the
  project's owner then reads no other owner's totals.

## A clone's outcome is stored in columns of the placement, not as one JSON value

**Id:** 8bd25a9e-5811-4259-8ed2-dd6ad720379f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of docs/api.md §15.5 "The workspace after a stop" (tsk-34gb7frfbsk7), 2026-11-12
**Revisit when:** the hub gets a portable way to select on a value inside a JSON column, or a placement keeps a history of its clones

The runner's latest report on a placement's clone is kept in the
placement's own columns (`workspace_state`, `workspace_reason`,
`workspace_unsaved`, `workspace_size_bytes`, `workspace_removes_at`,
`workspace_outcome_epoch`, `workspace_reported_at`), beside
`workspace_retention`, `workspace_epoch` and `remove_requested_at`.
`workspace_outcome` in the views is built from them; `remove_requested` is
whether `remove_requested_at` is set.

**Reason:** both closed lists select on the clone's state in SQL: the
runner's `closed=true` lists closed placements of any age unless their
clone was reported removed, and the people's `closed=true` adds older
closed placements whose clone is held. Those lists grow with every closed
placement, so they are filtered in the database, and the hub selects on
no value inside a JSON column anywhere at run time: SQLite, PostgreSQL and
MariaDB each spell that differently. The timestamps are compared and
shown as real timestamps, and the request is cleared by comparing the
time the runner names with the stored one as the views print it.

**Rejected alternatives:**
- One JSON column like `reported`, the runner's status report: the state
  would have to be read out of the JSON in every list query, or the lists
  filtered in Python over every closed placement ever made.
- A JSON column plus a separate state column for the queries: two places
  for one fact, which a write could let drift apart.
- A table of clones per placement: one outcome per placement is all the
  contract asks for; the epoch already tells a late report from a current
  one.

## Readings of the workspace contract the hub took on its own

**Id:** a95d5019-73d6-4d5e-9915-58d97c3c0f2f
**Type:** decision
**Status:** open
**Evidence:** inferred
**Source:** implementation of docs/api.md §15.5, §15.6, §15.8 (tsk-34gb7frfbsk7), 2026-11-12; raised with the card's lead for a decision
**Revisit when:** the lead or the contract settles any of the points below

Where the contract's sentences pull apart, the hub took the reading that
removes nothing a person might still need, and the question stays open:
- **A `workspace_removed` revocation does not stop the placement.** §15.5's
  "Revocation stops the placement" names every path; its workspace bullet
  says a start that came in meanwhile "joins anew" with `rejoin` set. A
  stop would undo that start, so this one revocation leaves `desired`
  as it is (`revocation.revoke(stops_placements=False)`).
- **`rejoin` set by a removal bumps no `generation`.** The field table
  says every `rejoin` does; the route's own rule names only `rejoin` and
  `workspace_epoch`, and a new generation would restart a running agent.
- **The runner's closed list leaves out `runner_revoked` and
  `runner_removed`.** A re-paired runner keeps its id, so the list would
  otherwise offer it clones the contract calls the operator's.
- **Every active placement that names a credential revoked by a removal
  rejoins.** The contract named only the reported placement. A stopped
  successor that took the credential over would then keep it, revoked,
  without `rejoin`, and its next start would be refused
  (`credential_issued`) with no way out but a restart with `rejoin`
  (review of tsk-34gb7frfbsk7). Only the credential is gone, so their
  own clones and epochs stay.
- **`workspace_retention` alone can be changed on a closed or closing
  placement.** The clock runs on after the close, and a change of the
  time moves the deadline; any other change there stays
  `invalid_transition`.

## A new profile's placement re-checks its creator at the pickup and the exchange

**Id:** ac153895-7fbe-49a5-adad-6e5403d4fd6f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-rk6k5qz2qr3t (hardening: grants follow the member's current standing), which offers both ways; the invitation rule of docs/api.md §3.4 (`invitations.issuer_holds`)
**Revisit when:** placements gain a creator other than a project member (an org-level placement), or the invitation rule (§3.4) changes

A placement that creates a new agent profile stores the profile's trust
and role when it is made, and the runner's pickup mints the join from
them with the placement's creator as `created_by`. At the pickup and
again at the exchange the hub asks `invitations.issuer_holds` of that
creator and profile, as for an invitation: an active member with
`members:admin`, and trust `owner` for trust `admin` or the role
`proxy`. A pickup refused this way is `creator_lacks_authority`; an
exchange answers `not_found` as every join that no longer works. A
signature on a card follows the same idea (`cards.standing`): it counts
while its signer may give it, and `cards.drop_signatures` clears it on
every path that lowers a member's standing: a trust or role change, a
project role's new base, the end of an organisation's raised trust, a
removal or an isolation. Every path that gives standing back also
clears before it writes (the members PATCH, a role's new base, the
trust an organisation's ownership raises, the lift of an isolation),
so a raise never counts a signature some other path left behind.

**Reason:** a grant should not outlive the authority that made it; the
invitation already behaves this way, and one predicate keeps the two
paths alike.

**Rejected alternatives:** closing such placements when the creator's
trust or role changes (the card's other option): it needs a hook in
every path that lowers a member's standing (patch, removal, isolation,
suspension, organisation changes), and a path missed would leave the
grant open, while a check at use covers them all. A placement that
names an existing member is not re-checked: it creates nothing, and the
member's own standing is the membership's. For signatures, one shared setter
for trust, role and role base: the writes differ too much (one member,
every member of a role, the hub's own change) for one function to carry
them, so each calls the same clearing step instead.

## Who revoked decides with the reason whether anyone but the owner may rejoin

**Id:** 44fe553d-74c0-495d-80c4-e1af00a65f57
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-8hq77ns50kyf (the lead's security review of 2026-11-13: "a revocation by a person, or because of a leak, is never undone by anyone else"); the contract's restart row (docs/api.md §15.6); widened on 2026-11-17 by the lead's decision on card tsk-9f69y1hr1m6z (seq 152381) to the hub's own revocation of a clone set aside for a layout change, which this entry's Revisit-when named
**Revisit when:** a new revocation reason is added that the hub sets without a person, or the member routes stop taking a free-text reason

A rejoin (`restart` with `rejoin: true`) gives the agent a new credential.
The agent profile's owner may ask for one after any revocation. Anyone else
with the restart's right, the runner's owner or a proposing agent, may only
after a revocation no person chose for that agent: the hub's own after the
runner removed the clone (`workspace_removed` with `revoked_by` null) or set
it aside for a layout change (`workspace_set_aside` with `revoked_by` null;
contracted, not built yet, tsk-9f69y1hr1m6z), or the
runner owner's revocation of the runner (`runner_revoked` with `revoked_by`
that owner). Everything else is `forbidden` with `details.reason:
"owner_only"` (`placements.undone_by_anyone`). The check runs on every
start of a placement whose credential is revoked, not only on `rejoin:
true` and not only once a `rejoin` is stored: a `rejoin` the clone's removal
or set-aside stores is carried out by a `restart` with `{}` or a `PATCH desired:
running` too (`routes/placements._check_rejoin`). A removal reported for a running
placement whose credential was revoked that way stores the `rejoin` and
stops the placement as well (`placements._removed`, no new `generation`),
so the rejoin waits for a start the check lets through. A set-aside
stops nothing: the runner reports it only from a start under
`desired: running`, which the check already let through, and on a
credential revoked before it keeps that revocation's reason and
revoker (contracted, not built yet, tsk-9f69y1hr1m6z).

**Reason:** a revocation is how a person stops their agent, and a leak's
revocation ends a credential someone else may hold. Undoing either by a new
credential is the owner's decision, as every new instance passes a human.

**Rejected alternatives:** deciding by `revoked_reason` alone: a person
revoking through the member routes writes the reason freely, so
`"workspace_removed"` typed by a person would pass. Letting only the owner
rejoin after any revocation: a removed clone revokes the credential on the
runner's own report, and its placement is meant to join anew at its next
start (§15.5) without waiting for the owner. Not storing `rejoin` on the
removal when the credential was already revoked otherwise: the owner's
next plain start should still join anew. A check at the start alone,
once a `rejoin` is stored: the check runs whether a `rejoin` is stored or
not, and the removal stops a placement that runs. A check at the runner's pickup instead: the pickup
cannot tell whose start it carries out, so it would refuse the owner's
own rejoin, or need a stored record of who started; the start already
knows who asks.

## A reset is a restart with `fresh_session`, stored as the generation it made

**Id:** 37b4b9a1-a0f0-4f6f-bb26-b607590ffa18
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-r4apvj4kbf3a (the owner's request in chat, 2026-11-19, for a Reset beside Restart on a placement held as `failed`/`hung`/`idle`; the card fixes the shape: "a restart with a fresh-session flag"); the contract, docs/api.md §15.5, §15.6, §15.7, §15.14
**Revisit when:** the runner keeps the harness's session id per placement (§15.14, "The session continues"), or a second kind of restart needs a flag of its own

A reset is `POST …/placements/{id}/restart` with `fresh_session: true`:
everything a restart is (the same right, a new `generation`, `desired:
running`, a cleared `crash_loop`, combinable with `rejoin`), and the new
generation starts the harness on a fresh session instead of resuming the
last one. The hub stores the generation the reset made
(`placement.fresh_session_generation`, never cleared) and every view reads
`fresh_session` as that generation being the current one
(`placements.fresh_session`). A plain restart or a change of spec moves
the generation and so ends the reset without a write of its own; a stop
and a start keep the generation, and the reset still holds for its start.
A runner's report takes `sessions` (§15.7), stored only when sent.

**Reason:** a restart already carries everything a reset needs (who may,
the generation the runner acts on, the hung hold it lifts); only what the
start does with the harness's conversation differs. The hold that brought
the card (`hung`/`idle` until the generation moves) is lifted the same way.
A generation instead of a boolean leaves no flag to clear on every other
path that bumps the generation (spec changes, settling a proposal, a
plain restart), where a forgotten clear would make a later restart drop
the conversation unasked.

**Rejected alternatives:** a route of its own (`…/reset`): a second copy of
the restart's rights, proposal settling, flapping and rejoin checks for
one boolean. A boolean column cleared by every generation bump: each path
that bumps the generation would have to know about it. Leaving it to a
replacement with `handover: none` (§15.14): not built, and it makes a new
placement and clone, where the owner wants the same clone and branches.

## A profile that is not a member yet is admitted by its placement

**Id:** 2f6d6292-c1df-4853-9405-e29be0140e15
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-swrhej87tp0c; the owner's decision req-emyp23q0fhmz (only the owner decides where their agent joins); the approved contract req-dbwaaxf20w1q (docs/api.md §15.6 "A profile that is not a member yet", §15.9, §6.2); the contract's ruling on `member_agents` and the added instance (§3.1, §15.9, commit cd3a12da); the lead's rulings on review A1796 (deletion, `PATCH`, isolation); the lead's and the review lead's ruling on review A1826 (the stored `reports_to`, the profile lock first); the review lead's ruling on review A1833 (the lock only on the caller's own profiles); `hub/tests/test_join_pickup.py`: `test_a_members_placement_reports_only_to_a_manager_still_theirs`, `test_an_admitting_placement_locks_the_profile_before_the_project`, `test_a_placement_naming_another_owners_profile_takes_no_lock_on_it`
**Revisit when:** placements take `takes_over` or `handover`, an agent may admit a profile, the new-instance rule of §3.1 changes, a member's own join starts re-checking `reports_to` at its exchange, a profile's deletion stops taking the profile's lock before any project's
**See:** placements.md#a-new-profiles-placement-re-checks-its-creator-at-the-pickup-and-the-exchange — ac153895-7fbe-49a5-adad-6e5403d4fd6f — as of 2026-11-20
**See:** https://github.com/oliver-zehentleitner/maity — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22

A human who owns a profile with no active membership in the project
places it by `{"agent":{"id"}}`, with the right they would need to create
its first join (`members:admin`, or trust `member` under "Bringing your
own agent") and on a runner of their own. The placement takes the first
join's fields and stores them in `new_profile` beside the new column
`placement.agent_id`; the pickup mints a first join (neither
`new_instance` nor `replaces`), and its exchange makes the membership. A
profile that is a member by the pickup or the exchange (by a line, or
another placement's exchange) gets an instance instead, by the new-instance
rule against that membership (`max_instances`, else `instance_quota`),
and only while the creator may add one to it as a `new_instance` join
would: `members:admin`, with trust `owner` for an admin or proxy member,
or under "Bringing your own agent" a membership within its limits. Join
and placement share one check of the fields (`routes.joins.assignment`,
`first_join_fields`) and one recheck of the creator at the pickup and the
exchange (`routes.joins.admission_holds`), read against the policy as it
is then: `member_agents` turned `off` after a member's placement ends it
(`creator_lacks_authority` at the pickup, `not_found` at the exchange),
its pickup join already handed out included; one made with
`members:admin` is unaffected. Under "Bringing your own agent" that
recheck also reads the stored `reports_to` (a membership row id): it must
still be the creator or an agent of the creator's with the role
`manager` in the project (`_reports_within_limits`, the same query as at
creation), else the same answers. A member's own join keeps its
reporting line at the exchange (`_recheck_member_rule` does not read it),
on purpose. The creation of an admitting placement locks the profile
first, then the project (`_lock_named_profile`, then `lock_project`),
the order join creation, the exchange and the profile's deletion take,
but only a profile of the caller's own: it reads the owner first without
a lock and locks only when that is the caller, the locking read itself
also bound to `owner_id`. Another owner's profile is never locked, and
`_admitted` answers it `not_yours` before any lock; the caller's own is
read again under the lock (`_named_profile`: not deleted, else
`not_found`). The admitting right under "Bringing your
own agent" covers creating the placement only: a spec change by `PATCH`
still needs `members:admin` and the runner, while `desired` stays the
profile owner's. Removing or isolating the membership closes the
profile's placements still without a credential (`membership_removed`,
`membership_isolated`). A placement that admits the profile makes it in
use (§6.3): a bare `DELETE` is refused with `profile_in_use` and changes
nothing, and only `?cascade=true` deletes it, closing those placements
at once with `removed`, on the owner's authority alone (no
`members:admin`, the owner as the event's actor), their unused pickups
revoked.

**Reason:** the placement already carries the owner's consent, and a
profile made on its own should not need a join line to reach a runner
of the owner's (confirmed: the owner's decision and the approved
contract). One check for both ways, so a placement gives nothing a join
could not. Unlike a member's own join, which survives `member_agents`
turned `off`, a placement acts on its creator's continuing authority,
while a join already handed out does not, so its pickup and exchange
read that authority as it is then. The reporting target is part of that
authority: a member names only themselves or their own manager, so a
manager moved off the role or gone while the placement waited voids the
stored line, at the pickup and at the exchange alike. The asymmetry with
a member's own join, whose exchange recheck leaves `reports_to` alone,
is deliberate and for the same reason: that join was handed out already
and is not re-made on the creator's authority, the placement's join is
(confirmed: the lead's and the review lead's ruling on review A1826,
which withdrew the earlier reading that the admission need not re-check
`reports_to` because a join's recheck does not). The profile lock comes
first because deletion takes it first and then counts the admitting
placements as the profile's use: with the creation in the same order,
either the deletion sees the new placement (a bare `DELETE` refuses, a
cascade closes it) or the creation sees the tombstone (`not_found`),
never an active placement for a deleted profile (confirmed: the same
ruling; a race test on PostgreSQL and MariaDB, the statement order on
SQLite). Such a placement could never run, as the exchange refuses a
deleted profile (`live_profile`), yet it would hold one of the project's
`max_placements` and one of the creator's `member_agents_max`
(`agents_held` counts the admitting placements of every profile the
owner owns, deleted ones included) until closed by hand. SQLite
serialises writers, so only PostgreSQL and MariaDB showed the race. The
lock covers only the caller's own profiles because only those are ever
admitted (§15.6), and any human member may name any profile's id: a lock
taken before the ownership check would let one member hold another
person's profile for a whole transaction, stalling that owner's join
creation, exchange and `DELETE` (confirmed: the review lead's ruling on
review A1833; `test_a_placement_naming_another_owners_profile_takes_no_lock_on_it`).
The owner is read before the locking read, not left to an `owner_id`
condition on it alone, because InnoDB under repeatable read keeps the
lock on a row it reads by its key even when the rest of the condition
then drops it (inferred: InnoDB's documented locking, not shown by a
test here); a profile's owner never changes, so that read cannot go
stale. And the placement was made under the
right to a first join, not to a further instance, so an instance needs
the creator's right to that one (confirmed: the contract's ruling,
docs/api.md §3.1 and §15.9, commit cd3a12da). Closing with `removed` on
deletion, a spec change kept to `members:admin`, and an isolation closing
the waiting placements as a removal does are the lead's rulings on review
A1796, whose contract text follows on the contract branch (confirmed;
`removed` was an open reading before, as the contract names no reason).

**Rejected alternatives:** a join line first, exchanged by hand, then a
placement of the member: rejected by the owner's decision; the reason
beyond "only the owner decides where their agent joins" is not
recorded. A separate admit endpoint: rejected in the approved contract;
why is not recorded, the hub's reading is that it would copy the join's
checks a second time (inferred). Reusing `new_handle` with the profile's
handle instead of a new column: its unique key per project would refuse
the second placement of one profile, which the contract lets add an
instance. Re-reading the profile under the project lock only: the
deletion takes the profile's lock first, then the projects of the
profile's active memberships and of its active admitting placements
(`delete_profile`, then `placements.profile_deleted`), all chosen from
what it reads at that moment. A placement being created in a project
where the profile has neither, such as its first placement anywhere,
gives the deletion no project to lock, so only the profile's lock
serialises the two. Keeping the admission's
recheck symmetric with a member's own join, whose exchange leaves
`reports_to` alone: a join already handed out does not act on its
creator's continuing authority, the placement's join does (the ruling
on review A1826 above).

## The runner's session read takes pause, dormancy and the episode from the placement's project

**Id:** 17941eb5-af86-4341-b53f-e1ef9ef82b74
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** hub PR A (#2088, card tsk-yzj829xdmqyy), commits b81a9deb and 391f2b6f; the reviewer's proposal in that pull request's review; the lead's ruling there to keep `detached_at IS NULL`; docs/api.md §15.8, §6.17; `placements.py` `runner_sessions`
**See:** instances.md#an-instances-projects-are-rows-of-instance_attachment-pause-dormancy-the-commitment-and-the-handover-numbers-live-on-the-row — 8d07cc82-f612-4e24-aebe-72683131671b — as of 2026-11-21
**See:** events.md#an-episode-of-not-listening-lives-on-the-session-checked-by-a-minute-worker — 0cbc3037-5834-4a6d-b518-ae640fb47046 — as of 2026-11-21
**Revisit when:** hub PR D writes `detached_at`: a detached instance's placement then stops showing pause and dormancy but may still show an episode from its position row, and PR D must decide whether it should

`runner_sessions` (§15.8) reads the instance's pause and dormancy from its live attachment for
the placement's (credential, membership), and the not-listening episode from the open session's
`agent_session_project` row in the placement's membership. It reads the episode in the same
statement that finds the open session, as an outer join limited to the page's memberships, so
the page still costs a fixed number of statements. The keys (credential_id, membership_id) on
`instance_attachment` and (session_id, membership_id) on `agent_session_project` keep the join
from multiplying values. "Live" here means `detached_at IS NULL` only: a revoked credential's
pause and dormancy still show, as the credential row's did under #2079.

**Reason:** #2088 moved pause, dormancy and the episode off `credential` and `agent_session`
(§6.17). #2079's reads of the credential columns broke #2088's PostgreSQL shards, and once an
instance can be in several projects these values exist only per project.

**Rejected alternatives:**
- Keep reading the `credential` columns: they are gone with #2088.
- A third statement for the position rows: it would work, but the open-session statement
  already has the session ids, and the join adds no statement.
- `attached_now()`, which also drops revoked credentials: it would change #2079's answer for a
  revoked instance whose placement still closes. The lead ruled to keep `detached_at IS NULL`.

## A runner that reports `seq` 2^31-1 stops its placement's reports, accepted

**Id:** a6584a9d-47cb-472a-abfc-6f0f0f988f57
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's decision in a dated project message, 2026-11-22 (card tsk-88t5bec14qs3, follow-up N7 of a review: "a context entry is enough"); `routes/runner.py` `Status.seq`, `placements.report`
**Revisit when:** a placement's reports can come from anyone but its own runner, the hub adds a way to reset `reported_seq` (a new generation, a re-pair, the owner), `seq` gets a wider bound, or a runner is seen stuck this way

A status report (`POST /runner/placements/{id}/status`, §15.8) is a
compare-and-set on `seq`: `placements.report` applies it only when `seq`
is above the stored `reported_seq`, and answers anything else as a
resend that changes nothing. `seq` may be at most 2^31-1 (`Status.seq`).
A runner that sends that value once has spent the counter: every later
report of that placement is a no-op, its state stays frozen as of that
report. Nothing resets `reported_seq` and the counter does not wrap.

**Reason:** only the runner bound to the placement can report on it, so
a runner that does this (a bug, or on purpose) harms only its own
placements; the owner sees the placement stop moving and can close it and
place again, which starts a new placement at `reported_seq` 0
(`placements.create`). A placement frozen while it runs takes two
`DELETE`s: the first only sets it closing (`close_uniform`), and the
runner's report of its end is then a no-op too; the second closes it at
once, the escape for a runner that never reports (§15.5). The lead accepted that risk and decided an entry
here is enough.

**Rejected alternatives:** unknown; a reset path and a wraparound are
named only as what the hub does not have, not as options weighed.

## A clone set aside for a layout change revokes its credential and rejoins, like a removed one

**Id:** 4edeef48-8684-4495-96dc-6063e25e31c7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-9f69y1hr1m6z (an agent placed again with antigravity on a clone name a Claude Code placement had used was stuck twice on a runner host, 2026-11-17: `workspace_in_use` until the old clone was moved by hand, then `join_failed`/`credential_missing` until the profile's owner revoked and rejoined); the lead's decision on the card's plan, seq 152381; the review of PR #1930 (A1056) and the review lead's fix order; the pre-review A2497 and the lead's go on its fixes, seq 212827 (the runner's own report, an earlier revocation kept, no stop); docs/api.md §10, §15.5, §15.6, §15.8
**See:** placements.md#who-revoked-decides-with-the-reason-whether-anyone-but-the-owner-may-rejoin — 44fe553d-74c0-495d-80c4-e1af00a65f57 — as of 2026-11-24
**Revisit when:** a placement can keep its credential outside the clone, or clone paths stop being shared by the two layouts (tsk-rfa7fwa2sz5g kept them shared: a new placement still continues the membership's held clone)

Contracted, not built yet. Before a runner sets an agent's clone of the
other layout aside (cli/context/runner.md, entry 66b73260), it reports
`set_aside` on the workspace route for the placement's current epoch. The
hub then does what a `removed` report does: it revokes the placement's
credential with its own reason, `workspace_set_aside`, `revoked_by` null;
sets `rejoin` on the placement and every other active placement that names
it; raises `workspace_epoch`; does not stop the placement and bumps no
generation; and leaves `workspace_outcome` `null`, which stays about the
current clone. A repeat or a late report changes nothing. `set_aside` is
the runner's own report, as `removed` is: the placement's runner sends it
and no member right is checked. It is taken only for an active placement
under `desired: running`, so it comes from a start that already passed
the owner rule of 44fe553d, which is why it stops nothing where a
`removed` after an owner-only revocation stops the placement. With no
`credential_id` it revokes nothing and sets no `rejoin`; the start picks
up the placement's ordinary join. When the credential was revoked
before, for any reason, it revokes nothing again and that revocation
stays as it is, `revoked_reason` and `revoked_by` included, so after one
only the profile's owner may undo, the `rejoin` it stores still waits for
that owner. On `set_aside`, `reason`, `unsaved`, `size_bytes`,
`removes_at` and `remove_requested_at` are `invalid`. A start that failed
to rename after the report sends `set_aside` again at the new epoch, which
revokes nothing more; its report names `workspace_set_aside_failed`.
When another running placement names the credential the report is
`conflict` (`credential_in_use`) and changes nothing, so the runner moves
nothing; since one placement per instance (tsk-rfa7fwa2sz5g) no two
active placements name one credential, so this guards only a row that
breaks that rule. The restart rule counts `workspace_set_aside` with `revoked_by`
null among the revocations anyone with the restart's right may follow with
a rejoin; `owner_only` after a person's revocation stays. The start's
report names it with `detail: workspace_set_aside`.

**Reason:** the credential's file is in the clone, so the new layout's
clone has none while the placement still names one, and a rejoin needed
the owner's revocation first. The runner's side made the change (a new
placement or a harness change is the runner owner's), so a new instance is
what that person asked for; the copy left in the set-aside clone is revoked
and reaches nothing.

**Rejected alternatives:**
- Reporting the set-aside clone as `removed` and revoking with
  `workspace_removed`: the clone is still on the disk, `removed` is a fact
  about the disk, and the dashboard and the runner's records would say
  something false.
- Moving the clone between the layouts and keeping its credential: lifts
  the contract's "no clone moves between the two layouts" (cli's entry).
- A setting the operator turns on first: the owner made the new placement,
  which is the intent; every other `workspace_in_use` stays refused.
- A retention rule of its own for the set-aside clone: it is kept as a
  stopped clone is (161d5507 in cli), no third rule.
- Stopping the placement after an owner-only revocation, as `removed`
  does since #1934: a `set_aside` comes only from a start the owner rule
  already let through, so the stop would only force a second start with
  the rename half done (lead, seq 212827).
- "`set_aside` follows the same owner rule as revoke" (the first text):
  undefined, since the report comes with a runner credential, not a
  member's; replaced by the rule above (A2497).

## Flapping counts restarts in a table of its own, a clearing starts a new window, an agent below trust admin or owner is refused, and the owner is asked while the placement is to run

**Id:** c3f1a7d2-6b84-4e19-9a5c-2d7f80b4e631
**Type:** decision
**Status:** active
**Evidence:** unknown
**Source:** card tsk-z23zf1bb41qy (placement health, part 1b); the plan's gaps G1 to G7 and the lead's ruling on them, seq 296585 (G1 to G3 for the count, G4 to G7 for the refusals, the request and the clearing); the maintainer's answer req-8epn4jg083hy (only starts after `network` are exempt); the hub's part in PR 2550 (A1: record, count, flag, clearing) and PR 2552 (A2: refusals, event, request), with the PR body of PR 2552; the two reviews of PR 2552's first head (seq 297016, 297345) and the lead's fix order (seq 297347); `placements._flagged`, `withdraw_flapping_request`, `refuse_flapping`, `clears_flapping`, `routes/placements.py` (`patch_placement`, `restart_placement`); docs/api.md §15.6, §15.7, §15.14 ("Flapping")
**Revisit when:** the runner reports which exit a start followed, or a nudge (`resumed`) or a replacement starts counting; the "keeps losing its provider" request (deferred to a later PR) is built; the outage request starts to be filed for a profile before its first membership too (today `outage_reported` opens an outage only for a placement with a membership), so the two requests would no longer differ there

Six restarts of a placement within an hour set `flapping_since`. Each
restart that may count is a row of `placement_restart` (`source`
`runner`, `restart`, later `nudge`; `reason` the exit a start followed).
Rows older than the hour go when the next one is written. The hub learns
of a runner's start from the step in a current report's `restarts` over
the stored report of the same generation, from 0 in a new one. Only a
single step after a stored `exited` or `rate_limited` report knows its
exit's reason. A start after `network` is kept and not counted. Starts
after a provider limit (`rate_limited`) and after `updated` count: only
`network` is exempt, by the maintainer's answer req-8epn4jg083hy, and the
lead held to it (G2). A restart (§15.6) is a row too. A restart or a
change of the spec by a human, or by an agent with trust `admin` or
`owner`, clears the flag and drops every row. The clearing restart is
then the first row of a new window (G1). A human's `go` on an agent's
proposed change clears it as the human's own change.

**Refusals.** While flagged, any other agent's restart (a reset too) or
change of the spec, proposed or direct, gets `409 placement_flapping`
with `details.flapping_since`, and changes nothing, also when the
`PATCH` carries `workspace_retention` beside a spec field. A `PATCH` of
`workspace_retention` or `desired` alone is taken and does not clear,
as §15.6 lists them apart from the spec (G4, §15.14 now says so). Trust
`owner` counts as `admin` does (G6). The route's own refusals come
first, all before any write: `forbidden` (proposals `off` too, for a
change), `runner_owner_only`, `invalid_transition` and, while a consent
request is open, `approval_pending`.

**The event and the owner's request.** Setting the flag emits
`placement_flapping` once, with the reasons of the last six counted
restarts (`null` where the hub saw none). While `desired` is `running`,
it also files a personal request to the agent profile's owner, as an
outage does (§15.7): "keeps restarting", class `info`, option `seen`,
the reasons in its summary (`unknown` for a `null`). A late sixth start
after a stop, or while the placement closes, sets the flag and emits the
event but files nothing. A profile the placement admits before its
first membership has its owner asked too, with `asked_by` `null`; only a
profile still to be made, which the request could not name, gets none.
The request is withdrawn on a clearing, a stop and a close, as an
outage's is; a stop keeps the flag (G5). One the owner already marked
`seen` stays answered, and seeing it clears nothing: the flag is beside
`health.state`, and only the clearing acts of §15.14 clear it (today a
restart or a change of the spec by someone allowed).

**Reason:** without the reset, the runner's next start after a person
cleared the flag would find six rows and set it again at once, so the
clearing would not hold. A table keeps the reasons of the counted
restarts for the event's `reasons` and the request's summary, and lets
the hour slide without a sweep.

The refusals keep a caller's answer as it was without the flag: a
caller the route would refuse anyway gets that same refusal. §15.6 is the
more specific row for what a change of the spec is, so §15.14 follows
it (G4). The request asks the owner only while there is something to
act on: a stopped or closing placement needs no one to look, and a
request filed then would stay open, since a repeated stop returns
before any withdrawal. The withdrawals follow the outage request's, so
the two requests behave alike (G5). A profile admitted before its first
membership already has an owner the placement names, so skipping it on
the missing membership left that owner unasked. Why trust `owner` is
counted with `admin` (G6) is not recorded beyond the ruling's "yes".

**Evidence by part:** the entry is graded `unknown` for that one part,
the reason for G6. Everything else in it (the count, the window and
its clearing, G1 to G5 and G7, the refusals and their order, the event,
the request and its filing and withdrawal rules, the known limit) is
confirmed by the ruling, the maintainer's answer and the reviews named
in Source. G6 itself, trust `owner` counted as `admin`, is confirmed
as a decision; only its reason is unknown.

**Known limit (G3):** reports the runner coalesced while the hub was
unreachable show a jump in `restarts` and none of the exits between. Those
starts count without a reason, after a `network` exit too. Telling them
apart would need a report field, a contract change the lead did not
want. A jump counts at most six rows, all a flag needs.

**Rejected alternatives:**
- A JSON list of times on the placement row: no reasons to query, and
  a column rewritten at every start.
- Counting only starts whose exit the hub saw: a runner that lost the
  hub for a while would never flag.
- Keeping the rows at a clearing: the flag would come back with the
  next start (above).
- Refusing a `PATCH` of `workspace_retention` alone, as §15.14's earlier
  wording ("anything but `desired`") read (G4): §15.6, the more specific
  row, keeps retention apart from the spec.
- `placement_flapping` before the route's own refusals (the first form
  of PR 2552): proposals `off` and an open consent request answered
  `placement_flapping` instead of `forbidden` and `approval_pending`, so
  the flag changed the answer of a caller refused anyway.
- Filing the request whenever the flag is set (the first form): a late
  report after a stop or during a close filed an open request that
  nothing withdrew.
- Skipping the request for every placement without a membership (the
  first form): it missed the owner of a profile admitted before its
  first membership.
- Other withdrawal rules for the request than the outage request's
  (G5): alternatives unknown; the plan proposed the outage's rules and
  the ruling took them.

## A status report keeps the runner's own `since` beside the clamped one and never serves it, stores `run` without opening a run, and refuses an explicit `null` for `run` and `nudge`

**Id:** 4128b8dd-188e-4a95-84b0-b5b3e8f49af6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-z23zf1bb41qy (placement health, the hub side before 1b), PR 2548: the plan's questions Q1 to Q3 and the lead's go (seq 295891, 295894); the two reviews of the first head and the lead's fix order (seq 296125, 296137, 296138); the review of the round-1 head (seq 296185); the PR body ("Contract mapping", "Noticed, not changed", rounds 1 and 2); `placements.py` (`SINCE_REPORTED`, `_activity_only`, `clamp_since`, `shown_report`), `routes/runner.py` (`Status`, `_value_or_absent`); docs/api.md §15.7, §15.14 ("Activity"), §15.15; the runner's side is cli/context/runner.md, entry 1ff24eba
**Revisit when:** the usage PR opens runs and keeps `open_run` (§15.15); the hub's check-in measures silence from `last_activity_at`; a runner sends `run` or `nudge` as `null`

A runner's status report takes `last_activity_at`, `run` and `nudge`
(§15.7), each optional, so an older runner's reports are taken as
before.

**The runner's own `since`.** The stored report keeps the `since` the
runner sent, in UTC and unclamped, as `since_reported`, beside the
`since` the hub serves, which stays clamped into [the previous report's
`reported_at`, hub time]. `since_reported` is never served: not in the
placement view, the status answer or the `placement_reported` payload.
A report is activity only (it moves `reported` and `seq` and writes no
event, §15.14) when it is a current `running` report whose
`last_activity_at` differs from the stored one, equal to the stored one
apart from `last_activity_at` and `reported_at`, with the same
`session_hint` and the same `since_reported`, raw against raw; a stored
report from before the field compares with its `since`. Such a report
keeps the stored `since`, since the clamp would otherwise move it
forward every minute. A report that repeats the stored
`last_activity_at` is not activity only: it takes the whole path and
writes its `placement_reported` event, even when nothing else changed.
Another `since` is the state entered again: stored, with its event. A
repeated report of any other state takes the whole path, outage and
close included.

**`run` is stored, no run is opened.** The hub stores the reported `run`
in `reported` as sent, refuses it with a `state` other than `running`
(`only_with_running`) and on an interactive placement of the current
generation (`only_supervised`, §15.7's "supervised only"), and issues no
run id and keeps no `open_run`. Those come with the usage PR, which
§15.15 describes as the first hub release that opens runs, so a run
already going at that upgrade has no `open_run`, as §15.15 says.
§15.15's sentence that the hub stores no `run` before that release is
inexact since then: the reported `run` is in `reported`. The plan named
this and held that what that release does is unchanged (a stored `open`
followed by `open` opens nothing); the sentence was left as it is.

**An explicit `null`.** `run` takes `open` or `waiting`, `nudge` its
object; each may be left out, and an explicit `null` is `invalid` with
the code a field without `null` gets (`run: literal_error`, `nudge:
model_type`). `last_activity_at` takes RFC 3339 text or an explicit
`null`, which the runner sends on `starting` and for interactive
placements; a number is `datetime_type`. Before refusing `null`, the
runner on main was checked: it sends `run` only with a value and
`state: running`, and no `nudge` key.

**Reason:** comparing the incoming `since` with the stored, clamped one
let the hub's own clamp decide what the runner reported: after a clamp
up, a real state entry was taken as activity only and lost its event;
after a clamp down, a repeated future `since` made a spurious event. The
served `since` stays clamped, as the contract asks, so the raw value is
kept only for the comparison. Opening runs needs a run id that is never
issued again and `open_run` on the placement, a migration the usage PR
brings; keeping that out here leaves §15.15's account of the first
release that opens runs true. §15.7 lists `run` and `nudge` as a value
"or absent" and `last_activity_at` as "timestamp or `null`", and the
refusals take exactly that.

**Rejected alternatives:**
- Leaving `since` out of the comparison altogether (the first head): a
  report whose `since` really moved, together with new activity, was
  taken as activity only, the old `since` restored and no event written.
- Comparing the incoming `since` with the stored, clamped one (round 1):
  the clamp in either direction hid a state entry or made one (above).
- Issuing the run id and keeping `open_run` in this PR (Q2): a migration
  and a counter that §15.15 places in the usage PR.
- Taking an explicit `null` for `run` and `nudge` as absent (the first
  head): outside the wire contract; the reviewer's signed reports with
  `null` were answered 200.
- Ignoring `run` on an interactive placement instead of refusing it
  (Q3): the plan proposed the refusal as the strict form, the ruling
  took it, and the runner sends `run` only for supervised placements.

**Open question (the clamp floor):** §15.7 clamps `last_activity_at`
"like `since`", so never before the previous report's `reported_at`: an
activity time older than the last report is stored as that report's
time. The hub follows the contract as written. Whether that floor suits
activity is open, for whoever builds the check-in, where silence is
measured from this time; no one has answered it yet.

## A runner's typed timestamps are RFC 3339 text and a time in the years 1 to 9999 once in UTC, checked by one shared type; the other time inputs share its range check after their own zone check

**Id:** 6875bfbc-e3af-4882-8a99-97ba69753d37
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-abr1bpa64717 (the follow-up of the review of PR #2549, which had added the text check to `Status` after PR #2548); the plan and the lead's rulings on it, seq 297009; card tsk-jcm3p17vza9v (the follow-ups: `closed_after`, an absence's `until`, the ticker's `since`) and the lead's ruling on its plan, seq 297396, and its review (a date-only ticker `since`), seq 297476 and 297544; `models.Timestamp`, `models.InRange`, `models.in_utc`; docs/api.md §1.1, §1.3, §6.1, §6.4, §6.11, §15.7, §15.8, §15.16, §17.9
**Verification:** corroborated — hub-mariadb on main at 0b0acb81 (run 48147040883) passed the full suite on MariaDB 11.4 (12612 passed), the year-500 workspace test included, so the year-1000 bound named under the rejected alternatives is not needed; MariaDB 11.8 ran only a subset (reserved words, migrations, schema, notifications, retention) without that test
**Revisit when:** a runner's capability timestamps are served in UTC rather than as sent, or the hub stores a time outside the database's documented range (MariaDB `DATETIME` from year 1000) and an engine refuses it

Nine timestamps a runner sends are a `models.Timestamp`: `Status`
(`since`, `retry_at`, `deadline_at`, `last_activity_at`), a target's
`unreachable_since`, a tool's `checked_at` and `updated_at`, and the
workspace report's `removes_at` and `remove_requested_at`. Its text is
checked before pydantic reads it: anything but a string is
`datetime_type`, text that is not RFC 3339 with an offset is `format`.
A date the calendar does not have (`2026-02-31T00:00:00Z`) passes that lexical
check and keeps pydantic's reason, `datetime_from_date_parsing`. After
the read, a time that does not convert to UTC is `out_of_range`. The rule
covers these nine typed inputs only: a finding's times (`finding.seen_at`,
its `log[].at`) keep their own check, UTC with `Z` and whole seconds
(`placements._timestamp`), and stay `invalid` there.
`null` and omission stay as each field had them. The same helper
(`in_utc`) checks the range of `POST /me/limit`'s `until`, the
`closed_after` query of the task list and the overview, a project
absence's `until` and the ticker's `since`, each refused `out_of_range`
under its own key (`until`, `closed_after`, `absence`, `since`) and after
its existing checks, whose codes stay: `needs_a_zone` for a
`closed_after` without an offset, `too_far` for an absence more than 90
days ahead (the year 9999 end included), `invalid` ("since needs an
offset") for a `since` without a zone. The ticker's `since` is read with
`fromisoformat`, not the full RFC 3339 pattern, so a time without seconds
(`2026-10-22T10:00Z`) is still taken; a date with an offset-like suffix
(`2026-10-22Z`, `2026-10-22+02:00`) reads as a time without a zone and is
refused `invalid` before `in_utc`, which takes aware times only. An
absence `until` without an offset is refused `needs_a_zone` too; before,
comparing it with the hub's clock raised `TypeError`. The
maintenance window's `from` and `until` take the range check only
(`InRange`). The value is
kept as sent: `Status` and the workspace report store it in UTC as
before, a target's and a tool's are stored and served as the runner sent
them.

**Reason:** pydantic reads a number or a numeric string such as `"42"`
as seconds since 1970, and the hub then stored 1970-01-01T00:00:42Z. A
time such as `0001-01-01T00:00:00+02:00` or `9999-12-31T23:59:59-02:00`
is in range as written, passes the pattern and `AwareDatetime`, and
raises `OverflowError` where the hub first converts it: in
`clock.rfc3339` for a status report, in the database column for a
workspace date and a maintenance window, in `parse_until` for a limit,
in the SQL bind for `closed_after`, in `clock.rfc3339` for an absence
(its low end only: the high end is `too_far` first). That was a 500,
which tells the caller nothing. A full timestamp out of range as the
ticker's `since` was taken (it is only compared in Python, which does
not overflow); it takes the check so that every time input refuses the
same values the same way. A date-only `since` was read without a zone,
and comparing it with an item's time raised `TypeError`, a 500. The check calls the same
`astimezone` that failed, so the bound is exact. One type keeps the rule
in one place for every model that takes a time. Every runner sender, on
main and in the released 0.1.0 and 0.1.1, formats through
`maity.stamp.stamp` (`YYYY-MM-DDTHH:MM:SSZ`) or sends `null`, so none is
refused. Taking the years 1 to 999 meant serving them: `clock.rfc3339`
formats with `isoformat`, since glibc's `strftime("%Y")` writes year 500
as `500`, which the year-500 test found.

**Rejected alternatives:**
- Catching `OverflowError` in `clock.rfc3339`: too late, and the
  database column's conversion fails apart from it.
- A narrower range, from year 1000, to fit MariaDB's documented
  `DATETIME`: the lead kept the years 1 to 9999. A test stores a
  workspace date in year 500 and reads it back on every engine; MariaDB
  runs it on main after the merge (hub-mariadb tests only commits of
  main), and if it fails there, workspace dates get a bound at year 1000
  with `out_of_range` as an immediate follow-up.
- The text check on the maintenance window too: it would change what an
  admin route took before (a number), which the card did not ask.
- Normalising a target's and a tool's times to UTC: a change of the
  served shape; every sender already sends `Z`.
- Mapping a calendar error to `format` as well: a second parse in the
  shared type, and a change of the reason #2549 already served; the
  contract names the parser's reason instead (§1.1).
- Checking the ticker's `since` with the shared `RFC3339` full match: it
  requires seconds, so a `since` such as `2026-10-22T10:00Z`, taken
  before, would become `invalid`; a zone check after the parse closes the
  date-only path with no change of what is taken.
- Making `in_utc` take a naive time too (refusing it as `out_of_range`,
  or catching `ValueError`): a time without a zone is a different fault
  with its own reason at each input, so every caller checks the zone
  first and `in_utc` says it takes aware times only.

## One rule for when a placement may start, one close for what ends it from outside

**Id:** 2b1fd437-a82e-48a2-a1a2-31ea6ad6c39e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-j0vqtv3zhacw (the clean-up audit of runners and placements, items 4 to 9); the lead's go on its plan with the answers to its four questions, seq 295650
**See:** placements.md#every-runner-credential-revocation-carries-its-consequences-a-re-pair-keeps-what-is-closing — e0dcc15d-55a3-4503-b3bc-8707d12c1bc4 — as of 2026-12-08
**Revisit when:** `errors.install` stops answering a subclass of `ApiError` like `ApiError`, or mypy accepts a `Literal` built from a tuple

No behaviour changed; the code that decided the same thing in two places
decides it once.

- `placements.Refusal` is an `ApiError`, and the app's handler answers a
  subclass with its status, code, message and details. The routes no longer
  catch a `Refusal` to build an equal `ApiError` (six places and the
  `_refused` helper); one raised in `placements` reaches the answer as it is.
  A new `Refusal` that sets `headers` or `log_reason` reaches it too, which
  the rebuilt `ApiError` would have dropped.
- A start's rules are in `placements`: `require_live` (a runner with a live
  credential), `require_open` (the project is not accepted or archived) and
  `require_allowed` (the agent's owner still allows the project). The routes
  and `_still_allowed`, the check of a `go`, call them, so the code and the
  message of a refused start are one for a new placement, a restart, a
  `desired: running` and an answer, for the two rules every start has
  (`require_live`, `require_open`). The owner's allowance is not one of them:
  it gates the creation or proposal of a placement (`allowed_projects.refuse`)
  and the approval of an open proposal (`require_allowed`, from a `go` and from
  the runner owner's settling by right). Restarting or running an
  already-approved placement does not check it again, so an owner who
  withdraws a project's allowance after the approval stops neither; that
  was so before this change, and it is left as it was (a reading still open,
  not a decision).
- `close_for` is the one way a person's or the hub's ending of a placement
  from outside closes it: withdraw its open request, then close the uniform
  way (§15.5), which closes at once what nobody will report on, a proposal
  the runner never saw included. A detach of the runner, the archive of the
  project and a `DELETE` call it. Only the `DELETE` passes `escape_closing`:
  a placement already closing closes at once, the escape for a runner that
  never reports. A detach or an archive of a closing placement waits for the
  runner's report as before.
- `revoke_unused_joins` takes the caller's `now`, and the pickup passes its
  own, so the revocation, the new pickup and its expiry carry one time.
- The consent request of a proposed placement or change names the agent by
  `agent_handle`, instead of a placement view with its runner, project,
  avatar, owner and request. It takes one query: the profile joined through
  the placement's membership, or the admitted profile when there is no
  membership. A profile still to be created costs none, as its handle is on
  the placement. The runner's view (`_agent_ref`) reads id and handle the
  same way.
- `WORKSPACE_STATES` and `RETENTIONS` stay, and tests tie them to the
  runner report's `state` and the placement's `workspace_retention`, as they
  tie the harnesses, modes and states.

**Reason:** a rule written twice drifts (`_require_open` and
`_still_allowed` already said the same thing in two types), and the
conversion of a refusal back into an equal error was a no-op that would
have hidden a field added to the error.

**Rejected alternatives:**
- Building the route models' `Literal`s from the tuples (`Literal[HARNESSES]`
  or `Literal[*HARNESSES]`): runs, but mypy refuses it as an invalid
  `Literal` parameter, so the tie is a test.
- Deleting `WORKSPACE_STATES` and `RETENTIONS` as unread: the other three
  enumerations stay with their tie tests, and these two are the same kind.
- Letting every ending escape a closing placement: a detach or an archive
  would close what is still stopping before the runner's terminal report;
  only a person's `DELETE` asks for that.
- Reading the membership first and then the profile (two lookups), or passing
  a handle read earlier into `agent_handle`: `_file`, its one caller, holds
  only the placement row and has read no handle before it, so there is
  nothing to pass; the join does the one lookup the card (item 9) asks for,
  and a test counts the three cases.
- Keeping the separate "close at once if the runner never saw it" branch in
  `close_for`: the uniform close already closes a placement that is not
  approved at once, so the branch decided nothing and no test could tell it
  was there.
- Giving `revoke_unused_joins` no `now` and letting the pickup's revocation
  carry the helper's clock: the two times differ only by the time between
  two reads, but the rows of one transaction stay on one time.

## One builder for the 409 `project_closed`; the jour fixe's rounds keep their own refusal

**Id:** d39414c1-d989-4988-a6d4-e04482c5c7e4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-p3a14j8p1rg9 (the clean-up audit's finding on the `project_closed` part, 13 sites) and the previous holder's handover notes on it
**See:** placements.md#one-rule-for-when-a-placement-may-start-one-close-for-what-ends-it-from-outside — 2b1fd437-a82e-48a2-a1a2-31ea6ad6c39e — as of 2026-12-11
**Revisit when:** a caller catches `placements.Refusal` or an `ApiError` by type to tell `project_closed` apart, or the scheduler stops recording a refusal's code as a slot's skip reason

No behaviour changed: every site answers the 409 `project_closed` with the
message "the project is <state>" as before.

- `errors.project_closed(state)` builds the error and `errors.require_open(state)`
  raises it for a state in `policy.CLOSED_STATES`. Both take the project's state, not
  the project, so a site passes `project.state` or `mine.project.state` and `errors`
  does not depend on the project's type. `errors` imports `CLOSED_STATES` from
  `policy`, which imports nothing from the hub, so there is no cycle.
- `placements.require_open(project)` now raises the plain `ApiError` and no longer a
  `Refusal`: nothing catches a `Refusal` by type, and the app answers a subclass and
  its parent alike. The other `Refusal`s stay.
- `jourfixe.rounds.prepare` keeps raising `Refused` and takes only the text from
  `errors.project_closed_message`: the scheduler catches `Refused` and records its
  code as the slot's skip reason (§20.1), so a plain `ApiError` would not be caught there
  and would not be recorded as a skip.
- `routes/invitations._accept` keeps returning the error, `project_closed(state)`
  instead of raising it: the accept route returns every refusal out of its transaction
  and raises it after the commit, because a refusal that changes the invitation (used up,
  voided) must be committed before it is answered (§3.4).
- `routes/tasks._require_open_project` stays, because it also asks for a reason in
  plan and review; it calls `require_open` for the closed case.
- `jourfixe/triage.py` is not a site: it uses `project_closed` as a reason string in a payload.

**Reason:** the same check and the same error were written by hand at 13 places, so
the code or the message could drift at one of them.

**Rejected alternatives:**
- Taking the project instead of its state: the sites hold a project, a membership or
  only a state, and the state is all the rule reads.
- Making `jourfixe.rounds` raise the plain error too: it would lose the code the
  scheduler records; the message builder is shared instead.
- Making `routes/invitations._accept` raise: a raise inside the transaction rolls back
  what the other refusals of that route commit, so the route would have two ways to refuse.

## A runner reads the operator's listed forge kind beside each repository, always present, `null` when unlisted or withheld

**Id:** e668c084-ec3e-4028-8efd-a1388775f01f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-7g73s1b8zc3t (card 2b of `docs/design/gitlab-agent-side.md`, section 6 and gap 3), the go request nte-s9q86hwvkdkt and the lead's go on it (nte-jc0gnv8r21s0: one PR, `forge_kind` always present, `null` for unlisted, withheld or absent, the runner's warning log-only, `[forges]` alone decides, and the plan's three proposals taken as planned), 2026-12-15
**Revisit when:** the runner takes the hub's kind as more than a warning, `MAITY_FORGE_HOSTS` takes `github` or another kind, or a read-only runner endpoint gets the projects' kinds so `check` could compare
**See:** https://github.com/oliver-zehentleitner/maity — 64d836f4-71e8-4fcc-b0f6-df2afb8688d7 — as of 2026-12-15

Each `repository` a runner reads, in the hello's `projects[]` and in a
placement's `workspace`, carries `forge_kind`: the kind the operator's
read list `MAITY_FORGE_HOSTS` gives the URL's host (`forge.listed_kind`,
through `placements.runner_forge_kind`), else `null`. It is computed from
the URL the runner is given, after `repository_for`, so a repository
withheld from an outsider's runner gives `null` for both. The key is
always there; `for_runner` takes the list as a required keyword, so no
caller can leave it out by accident.

**Reason:** the runner's `[forges]` decides where a forge credential goes;
the hub's kind is only a cross-check that tells the operator when the two
lists disagree. The operator's list is the hub's only trust source for a
host's kind (a project's `settings.repository_forge` names a link's kind,
never a read), so it is the one to compare with. A key that is always
present lets the runner tell an older hub (no key, no warning) from a
host the hub does not list (`null`), as §15.8 does for `keep_the_why` and
`session.limit_until`. The kind of a withheld repository's host would say
part of what ruling Q1 withholds.

**Rejected alternatives:**
- `github` for github.com (by `forge.kind_of`): the list never names
  github.com, and the runner reads `null` as GitHub anyway, as every
  unlisted host is GitHub's on the runner.
- The host's kind by its name (`forge.kind_of`) or the project's setting:
  a member could then make the runner warn, and neither is what the hub
  itself trusts for a read.
- Leaving the key out where the kind is `null`: the runner could not tell
  an older hub from an unlisted host.

## A runner's repository patterns match by one rule for the placement check and the viewer's part; each caller keeps its own edge cases

**Id:** 29730dad-3687-4fd9-87af-0d19a21510a5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3jhg5wn9r1xx (item 1), its survey and the lead's go on the plan; `hub/tests/test_runner_repository_match.py`
**See:** placements.md#one-rule-for-when-a-placement-may-start-one-close-for-what-ends-it-from-outside — 2b1fd437-a82e-48a2-a1a2-31ea6ad6c39e — as of 2026-12-17
**Revisit when:** the lead settles one of the edge cases below, the stored repository URL stops being `https://` with a lower-case host and no trailing slash (`forge.stored_repository_url`), or hello's `Capabilities` stops requiring `repositories` to be a list of non-empty text

No behaviour changed. `runners.repository_name(url)` names a stored
repository URL as a runner's `repositories` patterns do: without
`https://` and without trailing slashes, case kept.
`runners.pattern_matches(pattern, name)` says whether one pattern names
such a name, by `fnmatchcase` (never `fnmatch`, which folds the case
where the platform does), a pattern that is not text naming nothing.
`runners.repository_offered(patterns, url)` names the URL once and asks
it of each pattern. `placements.check_repository` (a new placement, a
spec change, the consent `go`) calls `repository_offered`;
`runners._capabilities_for` (the part of the runner a viewer who is not
its owner reads, §15.3) names each of the viewer's URLs once per view and
keeps a pattern that `pattern_matches` one of them. Both match by the one
rule.

Each caller keeps its own handling of what the other does not see, as it
was before; none of these cases is settled:

- A project without a repository (`None`): the check refuses it, 409
  `repository_not_offered` with "the project has no repository"; the view
  skips it. A project without a repository is reachable through the API
  (a project may be created or changed without one). A runner that does
  not offer the URL gets "the runner does not offer the project's
  repository".
- An empty URL: the check matches it as the name `""`, so a pattern `*`
  takes it; the view skips it (`if url`). The stored form refuses an empty
  URL, so only a row written by hand reaches either.
- A `repositories` value that is not a list: the check iterates whatever
  it is (a string's characters, a dict's keys, so `*` among them matches
  everything); the view shows it as it is. Hello's validation stores a
  list of text only.

The order of the checks stays: placing refuses for the scope, the
runner's attachment to the project (`runner_not_attached`), the runner's
owner, the project's state, the live credential and the placement count
first, then
`harness_not_offered` (`check_offered`), then `repository_not_offered`.
A spec change checks the harness and then the repository. The consent
`go` (`_still_allowed`) checks the repository last, after the live
credential, the open project, the owner's allowance and the harness. A
restart and a `desired: running` do not check the repository.

**Reason:** the match was written twice; a change to the normalisation or
the matching function in one copy would let the check that decides where
an agent may run and what a viewer is shown of the runner drift apart.
Unifying the edge cases would change behaviour, so they are named here
and left to a decision.

**Rejected alternatives:**
- Moving the `None` and non-list guards into `repository_offered`: either
  choice changes one caller's answer.
- A helper over many URLs for the view (`offered_patterns`): the view
  needs which patterns match, not whether one does; with `pattern_matches`
  it names each URL once per view and asks each pattern of those names.
- The view calling `repository_offered([p], url)` for each pattern and
  URL (the first form of this change): it named every URL once per
  pattern and built a list for each pair, where the code before named
  each URL once per view.

## The request summary and the runner view drop the isolation's OS user by one strip; each keeps its own type handling

**Id:** 69fbe112-1280-4e10-bb8e-e70aa3d4114e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3jhg5wn9r1xx (item 2), its survey and the lead's go on the plan; `hub/tests/test_runner_repository_match.py`
**See:** placements.md#a-runners-repository-patterns-match-by-one-rule-for-the-placement-check-and-the-viewers-part-each-caller-keeps-its-own-edge-cases — 29730dad-3687-4fd9-87af-0d19a21510a5 — as of 2026-12-17
**Revisit when:** a non-dict isolation can be stored (hello's `Isolation` model changes), or the request summary or the view starts showing more of the owner's target configuration

No behaviour changed. `runners.isolation_without_user(isolation)` drops
the OS `user` from a target's isolation in a shallow copy, the stored
capabilities untouched; a missing `user` and `user: null` come out alike,
without the key. `runners.without_user` (each target of a viewer's part of
the runner, §15.3) and `placements._isolation` (the `isolation` of a
consent request's placement summary, §15.11) call it, each with its own
type handling as before: `without_user` returns a target that is not a
dict, or whose isolation is not a dict, as it is; `_isolation` returns
`None` for no isolation and fails on one that is neither a dict nor
`None`. Hello's `Isolation` is always a dict, so neither case is reached
from the API; which one is right is not settled.

**Reason:** the user an owner's agents run as is the owner's
configuration; two copies of the strip could drift and show it to one
kind of reader and not the other.

**Rejected alternatives:**
- Having `_isolation` call `without_user({"isolation": found})`, as the
  card proposed: it would pass a non-dict isolation through to the
  request's readers instead of failing, a behaviour change.

## A runner view reads the viewer's projects of the runner once, for `projects` and for the viewer's part of `capabilities`

**Id:** 21f23ca3-82c6-4799-b6e8-203bf3a13501
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3jhg5wn9r1xx (item 3) and its survey; `hub/tests/test_runner_view_reads.py`
**Revisit when:** `projects` and the viewer's part of `capabilities` need different filters, or a runner list reads its rows' projects in one statement for all of them

`runners.runner_view` reads the viewer's projects of the runner once
(`_project_names`: the active attachments of the runner joined to the
viewer's active memberships, human or agent, archived projects included,
then their full names) and hands the result to both the view's `projects`
and `_capabilities_for`, which filters `capabilities.projects` and
`repositories` for a viewer who is not the runner's owner. Before, the
view read the ids and the names twice. The filters, the shape and the
order of the fields are as they were; the owner and the runner itself read
`capabilities` whole and their `projects` once, as before.

**Reason:** two statements a runner fewer for a viewer who is not its
owner, for a runner that has reported its capabilities: measured with one
shared project, `GET /runners` costs 3 + 7n statements on SQLite instead
of 3 + 9n, 2 + 7n instead of 2 + 9n on MariaDB (no `BEGIN` sent), and
2 + 8n instead of 2 + 10n on PostgreSQL; a project's runner list costs 8
a runner instead of 10 on SQLite and MariaDB, 9 instead of 11 on
PostgreSQL; the owner's own runners cost 3 a runner, 4 on PostgreSQL, as
before. PostgreSQL's extra statement a runner is the view's
`listening.is_listening`: the app shares the long-poll registry through
the database there (`listening.start`, a no-op on the other engines), so
a runner with no wait open in this process is looked up in `long_poll`.
The saving of 2 a runner is the same on all three. A runner before its
first hello costs the same as before: with no
capabilities, `_capabilities_for` returned early and never made the
second read. The server engines run at READ COMMITTED, where each
statement sees what committed before it, so an attachment, a detach, a
membership change or a rename that committed between the two reads could
make `projects` and `capabilities.projects` disagree in one answer. Both
now come from one list, so they agree. The view's other reads (the
membership selection, the names, the repositories) are still separate
statements and can each see a later commit; only the second computation
of the list is gone.

**Rejected alternatives:**
- Skipping the repository read when the viewer has no project of the
  runner, or `_capabilities_for` when the attachment view drops
  `capabilities` anyway: further savings, each a change of its own.
- Reading every row's projects in one statement: the lists still grow per
  row through their visibility and credential reads (`tests/list_rows.py`
  GROWING), which this change does not take on.

## Who may act on a placement is the caller's relation to its runner and one table; an agent's side is read only where it is asked

**Id:** bb7cda8c-7011-4f59-803f-e34457eca9e2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-htyveqverjak, its survey and the lead's go on the plan; `hub/tests/test_placement_relation_matrix.py` (PR 1, the answers and statements pinned before), `hub/tests/test_placement_access.py`
**See:** placements.md#only-the-runners-owner-answers-a-placements-consent-request — a35d39cd-b7ca-4cd8-941d-a420ba73336e — as of 2026-12-18
**Revisit when:** a placement route gains an action (`nudge`, `replace`), the profile's owner or a scope starts to depend on the runner, or the non-member owner's calls get a membership-like caller of their own

No behaviour changed. `placement_access.relation(mine, runner)` gives
the caller's relation to the placement's runner, one of four values:
`ADMIN_OWNER` (the runner's owner with `members:admin`, the right),
`OWNER` (its owner without it, any trust, a guest and an owner from
outside included), `OWNERS_AGENT` (an agent whose own human owns it) and
`NONE`. `BY_RELATION` says what each value lets through as its own
consent; `BY_PROFILE_OWNER`, `BY_PROPOSER` and `BY_ADMIN` say what the
other inputs let through, and `RUNNER_SIDE_ONLY` what then needs the
runner's side; what `BY_ADMIN` alone lets through (an admin who does not
own the runner, every action since tsk-n3rj1txpgwhj) is refused for the
side too. `Relation.refusal` answers the scope first (`scope`, the
route's `forbidden` with `details.scope`), then the side (`side`,
`runner_owner_only`). `create_placement`, `patch_placement`,
`restart_placement` and `delete_placement` ask it in place of
`_has_right`, `_runner_side`, `_runner_owner` and the six booleans the
`PATCH` combined; a `PATCH` is one action by its fields
(`patch_action`: a change of spec, then a start, then a stop alone, else
the retention).

- **An agent's relation is resolved lazily, and the resolved value
  decides.** A human's relation costs no statement: `members:admin` is
  pure for a human, whose call never carries a proxy's go. Whether an
  agent's human owns the runner is one read of its profile's owner
  (`agent_owners.require_owner`), made by `Relation.of` once (which caches the value), and
  only when the resolved value is needed. The runner's side is the
  resolved value's membership of `RUNNER_SIDE` (`on_side`), asked only
  where the routes asked `_runner_side` before: a creation, a change of
  spec, a start and a restart, after the scope passed. A grant is looked
  up in the resolved value's row of `BY_RELATION` where the
  `OWNERS_AGENT` row holds the action; it holds none, so the scope of an
  agent's call, its stop, retention and removal included, never needs
  the read. Changing that row or `RUNNER_SIDE` changes what the routes
  answer, and the matrix's cells catch it.
- **The other inputs stay where they were read.** The profile's owner
  (`pl.profile_owner`, up to 2 statements) is read by each route where it
  was, before the gate; `members:admin` is asked of humans only. On the
  routes with an existing placement (a change, a restart, a removal),
  `_placement`/`_visible` spends an agent proxy's go first, and the
  route's `_proposer` re-checks the already-spent go without spending it
  again (one read of its request). A creation has no `_placement`: its
  `require("agents:propose")` comes before `_runner`, and spends the go
  there, as before.
- **The non-member paths stay apart.** A human who is no member is
  decided on the `Caller` before any membership or runner row exists:
  `_owns_its_runner` (a joined read sent for every non-member caller, the
  replay check of `placement_owner_line` too), `_runner_owner_line` and
  `_outside_owner`, which takes the project lock. They keep their
  queries, their place and the lock order. An `access.OutsideOwner` that
  reaches the membership path is a human for the relation (`OWNER` on
  its own runner); on its own runner it reaches it only for its own
  agent's placement made there under §3.1 (`_owned_by`), any other
  placement there being the runner owner row's.

**Reason:** the gates of four routes were five predicates with three
query shapes and a `PATCH` of six booleans; one value and one table
make what each caller may do readable in one place, while the statements
each route sends, the order of its refusals and the error each sends
stay as `tests/test_placement_relation_matrix.py` pinned them.

**Rejected alternatives:**
- Computing the whole relation up front, an agent's side included: one
  more statement for every agent's stop, retention and removal, and before
  an agent's refused restart (the matrix's statement counts catch it).
- Folding the non-member owner's line into the relation: it would read
  the placement's runner before the project lock and change the
  statements and the lock order of that path.
- Folding the profile's owner into the relation: it is a property of the
  agent, not the runner, and reading it lazily would save statements for
  an admin owner's removal, a change of its own.
