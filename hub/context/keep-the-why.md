# Keep the Why export

## The export lives in memory, read on request and refreshed in the background for the view

**Id:** f5af1bd9-bb11-4310-b751-334de2668dfe
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-22 (docs/api.md §11.3), with the hub owner's notes on caches; waiting rule and the 30 s floor from the coordinator's adversarial review, 2026-10-22
**See:** outbound.md#reads-whose-host-comes-from-data-connect-to-the-address-that-was-checked — a196b7db-8af0-4863-8852-031d4dbb35f8 — as of 2026-10-22
**Revisit when:** a second replica runs (each would read the families on its own), or the families grow so large that a cold read after a restart is felt

`ktw.Cache` holds, per project, the last read of the whole family and
each member's last good export.
- **The endpoint** reads through when the entry is older than `max_age`.
  One read per project runs at a time. While it runs, other requests get
  the cached answer at once (`fresh: false`); a request with nothing
  cached waits at most half a second, then gets `503`.
- **No read more often than every 30 seconds:** `max_age=0`, and any
  other `max_age` below 30, is answered from the cache within 30 seconds
  of the last read.
- **The project view** only reads the cache. A missing or stale entry
  schedules one background read per project on a pool of two threads,
  so a view built right after a restart shows `null` until that read
  lands.
- **What is stored:** the summaries and the entries that need
  attention, cleaned, never the export itself.
- **Ending:** all of it ends with the process.
- **Budget:** one read of a family has 30 seconds, configs and exports
  together. A member not read by then is `timeout`. Anyone who can push
  to the repository could otherwise name a slow host and tie up threads.

**Reason:**
- §11.3 forbids storing the export: Keep the Why stays external, and
  the database holds nothing from `context/`.
- A view must never wait on up to 32 outbound reads, nor let anyone who
  can list projects trigger them in the request.
- A restart is rare, and the first request after it reads the family
  anyway.

**Rejected alternatives:**
- A table for the summaries: against §11.3 and its rule that only the
  cache keeps entries.
- Reading the family inside the project view when the cache is stale:
  up to 32 reads of 10 seconds behind a page load.
- Requests waiting for a running read to share its result: the route
  runs on the server's request thread pool, so every waiter holds a
  thread for up to the whole budget, and a few dozen requests for one
  slow family stall unrelated requests.
- Only `max_age=0` held to 30 seconds: `max_age=1` would re-read up to
  32 configs and exports every second against the operator's token.
- The probe's worker sweeping all families: it exists only with a
  forge token, and a public repository's families are readable without
  one.

## A refused root read drops the kept family for every source

**Id:** fc01cd71-7e6d-4256-ae21-0e4f653c39d8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** audit finding and the project lead's ruling on card tsk-104gqeqgakkf, 2026-11-20; the project lead's approval, 2026-12-31
**See:** keep-the-why.md#the-export-lives-in-memory-read-on-request-and-refreshed-in-the-background-for-the-view — f5af1bd9-bb11-4310-b751-334de2668dfe — as of 2026-12-31

When `ktw.Cache` finds that no source covers the repository, whatever
the reason, it drops the kept family and each member's last good export.
Previously it did so only for organisation links and expired grants.
A transient forge failure still keeps the last good family.

A grant that is revoked in the hub does not wait for the next read: deleting
or replacing the owner's token, unlinking or relinking a link (on a user
account as on an organisation) and a link or token that stops serving forget
the Keep the Why reads of the projects that grant may have read, in the same
transaction and on every replica at commit. A grant the forge itself refuses
(401, or a 403 that is not a rate limit) counts as no source covering the
repository, not as an outage — on child `.keep-the-why` reads in the same
repository as well as on the root — and on an App reader drops the cached
installation token and forgets the project's reads across replicas. Each kept
answer records whether a grant read it; `GET /projects/{owner}/{slug}/keep-the-why`
and `projects._export` (for `GET /projects/{owner}/{slug}`, `GET /projects`,
and `GET /bootstrap`) drop a kept family read through a grant when no grant
serves it any more (checking the database alone in `projects._export`), so a
replica that has not yet received the forget does not serve it either.
`Cache._read` guards the grant-to-ungranted drop (on both failure and
success paths) with `not reader.choice_unanswered`, so a transient forge
outage during source choice after `_chosen` expires still keeps
`details.last` for an active personal token or user-account link. A root
that reads as not configured drops the members' last good exports too.

Adding a first personal token is not a revocation: the App is chosen before
a personal token, so on every replica the hub keeps a live family that only
the App read, while the App still serves, and drops the project's other kept
reads. A family that carried over member exports from another source is not
kept this way. Replacing a token, including a rejected one, still forgets all
of the project's reads.

**Reason:** keeping unrelated App reads preserves their fallback during a
transient outage. Dropping the other reads when the first token is added
prevents a lagging replica from serving data of an earlier grant again once
the new token gives the project a grant. A revoked grant takes effect and must stop showing the kept
family. Previously §11.3 kept serving that family until a restart, while
§11.5 refused it. Dropping it in the shared cache covers the project
view and later outages as well as the GET route. Forgetting at the
revocation, token replacement, or installation relink closes the window until
the next read; recording the grant on the kept answer lets a lagging replica
refuse it from the database in project views and from its source choice on
the Keep the Why route before any notice arrives; and escalating a
same-repository child refusal to `RootUnavailable` prevents a mid-walk
revocation from falling back to `last_good`.

**Rejected alternatives:**
- Forgetting every read on each personal token save: discarded App reads whose
  source had not changed, losing their fallback during the next outage.
- Forgetting nothing when a first personal token is added: a replica that had
  missed an earlier revocation could keep that grant's data, and the new token
  would make the project appear to hold a grant again.
- Changing `Cache.get` to check the source on a cache hit: open pull
  request #2923 changes `Cache.get`, and the check belongs to the route,
  which already chooses the project's reader.
- Calling `ForgeAccess.reader` or the forge from `projects._export`:
  against §11.3, which forbids project views from waiting on outbound forge
  reads; checking `t.forge_token` / `t.forge_link` in the request's
  existing database transaction catches every local revocation without a
  forge call.
- Keeping the last family after every root failure other than an
  organisation link ending until the hub restarts: the previous
  behaviour, which the project lead ruled against because a revoked
  grant must stop showing the kept family.

## The in-process caches per project keep the newest written, up to a bound

**Id:** 07614661-8f1e-4f78-8cf6-d0906ed98461
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-7865c6c2gszb (the hub's in-process structures without a bound), the lead's ruling, 2026-10-29; the reviews of #672 (the windows of a lock in use, a read without the lock; `forget` keeping an old repository's reads); `hub/src/maity_hub/bounded.py`; `hub/tests/test_bounded.py`; the generation per project from the reviews A2585 P2-2 and A2586 of #2192 (card tsk-2m5jbwemb21x) and the lead's go (seqs 216757, 217024), 2026-11-24, `hub/tests/test_forge_org_links.py`
**Revisit when:** the load test (tsk-ryas52q9k53z) or prod's memory curve shows a bound too small (projects read anew too often) or too large; or projects can be deleted for good, so that their entries could go at once

The hub keeps several caches per project in the process. Each gained a
key for every project it served, and nothing removed one while it ran.
With open registration that grows with the instance. Each is now written
through `bounded.put`, which writes a key as the newest and drops the
oldest written beyond a bound:

| Cache | Bound |
|---|---|
| the Keep the Why answers (`ktw.CACHE`), largest at 10 to 100 KB a project; a dropped project takes its last good reads and its idle lock with it | 256 projects |
| the swarm statistics windows (`swarm.CACHE`) | 1024 |
| the reader chosen per project (`ForgeAccess._chosen`) | 1024 |
| the families of named repositories per project and repository (`ktw_reads.FOREIGN`) | `FOREIGN_KEPT`: 256 projects × 8 named = 2048 |
| the source last found (`forge_access._last_via`) | 4096 |
| the image read state per project and kind (`images`) | 4096 per map |

What a dropped key held is read or computed again on its next use. For
`_last_via` that means the default source shows until the next choice.

- **In use is never dropped.** A Keep the Why project and an image gate
  count their requests from asking for the lock until leaving
  (`ktw.Cache.users`, `images._flying`). While one is counted, neither
  its answer nor its last good reads nor its lock are dropped.
- **Written in place.** The maps are `OrderedDict`s. A key written again
  keeps its slot and moves to the end (`move_to_end`), so a reader
  without the lock never sees it missing in between.
- **Locks.** The maps that were written without a lock (`ktw.last_good`,
  the image maps, `_last_via`) are now written under their module's
  lock, because dropping walks the map while other threads write it.
- **A changed repository is not a matter of room.** `ktw.Cache.forget`
  (the repository URL changed) drops the project's answers and last good
  reads always, even while a request uses the project: the old
  repository's reads must not stand in for the new one's members of the
  same path. A last good read is also keyed by its repository, so one
  that a read still running writes after `forget` is never used for
  another repository. Only the project's lock stays while it is in use.
  Dropping for room spares a project in use entirely.
- **A read that outlives a forget keeps nothing.** `forget` runs for more
  than a changed URL: an unlinked or replaced link on a forge
  organisation forgets too, and the read under way at that moment may
  have been made through that link. Each `forget` of a project in use
  counts up that project's generation (`Refresh.forgotten`, dropped with
  its last user), and `forget_all` a cache-wide one; a read notes both
  when `Cache.get` starts it, which is after §11.3 and §11.5 chose their
  source with `for_project`, and keeps its entry, a member's last good
  read or the mark that it read only while both are unchanged. A change
  that commits between that choice and `Cache.get` leaves the
  generation as it is; what covers it is `still_serves`, asked once the
  read is done (next bullet).
  Otherwise its own request gets it, as it was made for that request,
  and no later one does (review A2585 P2-2, A2586). The same holds for
  a read whose link no longer serves once it is done (`still_serves`):
  its `forge_unavailable` entry is marked `keep=False`, so the next
  request chooses its source again instead of meeting that error
  (review A2592). Rejected: asking
  the stored link before every cached answer (one database read per
  project in a list, and an unlinked link leaves no row to ask);
  shortening `until` (it only narrows the window); and taking the
  project's lock in `forget` (an unlink would wait for a family read).
- **A forget runs twice: in the writing transaction and after its
  commit.** `wakeups.forget_repository_everywhere` forgets at once and
  again through `events.on_commit`, on every engine (on PostgreSQL the
  pod's own notice forgets after the commit as well); so does
  `forget_token_everywhere` for a token. A read that starts between the
  first forget and the commit would otherwise keep its entry (review
  A2591 P2-3, A2592). The writers that forget open their transaction with
  `events.transaction`: the unlink, the link and its replacement
  (`routes/forge_links`), the owner check's result
  (`forge_links.refresh`), and a status a mint or a listing found
  (`forge_access`, `routes/forge_links`). The writers that end the
  grants without touching a link forget the same way, per project they
  change: a move to another namespace owner (`project_names.move_to`,
  on the transfer and on its request's `go`), an organisation owner who
  confirmed the repository and stops being one
  (`org_projects.forget_confirmation`), an account deletion
  (`account_deletion._forget_confirmations`, which covers every project
  the account's grants served, as a grant counts only for the human
  who confirmed), a confirmation replaced by another owner of the
  organisation (`routes/projects.confirm_repository`, before its reply,
  which shows the project; review A2606 P2-1), and a confirmation
  cleared by a change of the repository's URL (the project's `PATCH`).
  Each runs in an `events.transaction` already. A replaced confirmation
  must forget there and then: the forgets that follow the replaced
  owner's link look for projects by `repository_confirmed_by`, which no
  longer names them.
  Such a writer leaves the link serving, so a request that chose the
  link before the change and reaches `Cache.get` after its commit would
  find the generation unchanged. `still_serves` therefore reads the
  project's row too: two plain statements on one connection, the link's
  and the project's, with no lock. The project must still be
  confirmed, still carry the URL the choice read, and its grants
  (`forge_access.grants_of`, the rule `_facts` uses) must still be the
  link human's. A read that fails it keeps nothing (review A2595 P2-1).
  Under READ COMMITTED the two statements may see different moments.
  That is enough: each change they look for only ends grants, so a
  change either commits before the statement that reads its row and is
  seen, or commits later and its after-commit forget catches the read. Each clause has a
  case that only it catches (review A2605 P3-2).
  The second forget is registered only inside an `events.transaction`,
  and a forget on a plain `engine.begin()` raises instead of running
  only before the commit (review A2595 P3-1). Rejected: noting the
  generation only at `Cache.get` (a change between the choice and the
  read leaves it unchanged); a generation kept in the database (one
  more query per §11.3 call); and SQLAlchemy's `commit` event, which
  fires before the database has committed, so a step run there could
  forget before the change is visible.
- **Lock order.** In `ktw`, a project's lock first, then `guard`, never
  the other way round: under `guard` no project lock is taken, only
  looked up. In `images`, the gate first, then `_guard`; the gate is
  taken outside `_guard`. The other locks (`forge_access`, `_via_lock`,
  `swarm`) are leaves, and `stays` only reads a dict.

**Rejected alternatives:**
- Forgetting a project when it is deleted, as first planned: the
  hub deletes no project for good (an archived one is still viewed), so
  nothing would ever call it.
- An age limit alone: it bounds how old an entry is, not how many
  there are, so many projects viewed within the hour still grow the map.
- Keeping only a lock that is held right now (`lock.locked()`), the
  first version of #672: a request that has its lock but not yet taken
  it, or a Keep the Why read that is still running, could lose the
  lock or the last good reads. A second request would then get a new
  lock and read the forge again.

## The Keep the Why policy stores only what a human set; the provider keeps its boolean column

**Id:** a0966b9e-2263-44c1-9098-3c1f5d709911
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session of the card for the memory provider and the Keep the Why policy, 2026-10-27; `docs/api.md` §6.1, §6.23
**Revisit when:** a second memory provider is added, or the policy needs a third value

`policy.keep_the_why` is read as `required` while the provider is `keep-the-why`
and nobody set it, `optional` under `none`. The column `keep_the_why_policy`
holds only a human's own value and is `NULL` otherwise; the policy object
carries the effective value, and `policy.columns()` never writes it back. The
provider stays in the boolean column `keep_the_why`; `memory.provider` is derived
from it, so no data migration and no second source of truth. The column is
storage only: since the cleanup before launch (2026-10-29) the API no longer
takes or shows a boolean `keep_the_why` next to `memory.provider`; only
`memory` names the provider. It was removed rather than kept as a silent
synonym because the maintainer's rule before launch is to drop legacy instead
of keeping compatibility layers (Maity is alpha, with one user). A project's
`keep_the_why_defaults` is a plain column with the default `adopt`.
`MAITY_KTW_SKILL_SOURCE` must be an `https` URL and the hub stops at start
otherwise: the three texts it produces are instructions that an agent reads.

**Reason:** every policy write rewrites all policy columns from the current policy
object. Storing the effective value would freeze the default on the first
unrelated policy change (a badge, a preset), so a project on `none` would
come back from `none` as `optional` instead of `required`. A provider
column would have had to be kept equal to the boolean the rules text and the
packet already read.

**Rejected alternatives:**
- Store the effective value in every policy write: freezes the default, as
  above.
- A `memory_provider` string column with the boolean as a mirror: two columns
  that must agree, for one provider. Replacing the boolean by a string column
  when the alias went was left out too: one provider fits a boolean, and a
  migration buys nothing until a second provider exists (its revisit
  condition).
- Accept any URL scheme for the skill source: the value ends up in an
  agent's instructions, so a `file:` or `javascript:` source is refused.

## The commitment's deadline is fixed on the credential; a minute-sweep and the policy change reconcile what is owed

**Id:** 2ac9f413-eaad-4e40-9637-af4430cb0128
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session of the commitment pull request of the memory-provider card, 2026-10-28; `docs/api.md` §6.23
**Revisit when:** a deadline or an owner's request has to be visible without a credential row, or the sweep's one-minute delay is a problem for a withdrawal
**See:** https://github.com/oliver-zehentleitner/maity — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22

An instance is a credential, so its commitment lives on the credential row:
when it confirmed and in which session, its deadline `acknowledge_by`, the
time of the reminder and the id of the owner's request. The first resume under
`required` sets the deadline once; later resumes change nothing. One
reconcile function does the rest, and a worker runs it once a minute for
projects that still have an unconfirmed instance with a deadline: it sends the
reminder to an instance with an open session, files the owner's request 30
minutes after the deadline, and withdraws that request when its cause has ended
(the instance revoked or replaced, the membership ended, the profile deleted,
the policy `optional`, the provider `none`). A change of the policy or the
provider runs it at once. A resume runs it for its own instance once the new
session is open and any pause is cleared, so a reminder that fell due while no
session was open comes at that resume, as §6.23 asks.

**Reason:** the causes that end a request live in many modules (credentials,
memberships, profile deletion); one function that compares the
state to what is owed cannot miss one, where a hook in each place can. The
policy change is the one a human watches, so it runs at once; the other causes
wait for the next sweep, at most a minute.

**Rejected alternatives:**
- A withdrawal hook in every place that ends a cause: seven places, and a
  missed one leaves the owner with a request about something that is over.
- Remind at the next resume only: an agent that is already working would never
  hear of its deadline.
- Leave a missed reminder to the sweep after the next resume: the agent would
  read its packet and start working before the reminder woke it, up to a
  minute later; the review of the commitment pull request asked for it at the
  resume itself.
- Keep revoked credentials in the sweep until a cleanup job: a credential that
  owes nothing has nothing to reconcile. The sweep resets it when it withdraws,
  so the sweep's cost follows the outstanding commitments, not the history of
  instances.

**Updated 2026-11-21 (tsk-yzj829xdmqyy):** the commitment's columns (`ktw_*`)
moved from `credential` to the instance's row in `instance_attachment`
(migration `20261121120000_inst_attach`), since the commitment is per project
under the contract of one instance in several projects (§6.23). What the entry
says of the credential row now holds for that row.

## The why on a report is validated by the hub in code, and only its shape is checked

**Id:** 71939c22-e16b-42ba-9621-8454bb93d0ae
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session of the commitment pull request of the memory-provider card, 2026-10-28; `docs/api.md` §6.23
**Revisit when:** the hub may read the repository of a report's pull request, or the contract asks the hub to resolve a `ref`

`why` on a code report is validated in `_check_why`, not in the request model:
pydantic's error types are not the reasons the contract names (`malformed`,
`not_for_no_code`, `required`). The hub checks the shape (`ref` as
`<path>.md#<id>` with a relative path, or `none` with at least 10 characters)
and the policy's rule on when `why` is required. It does not read the file:
the repository is not the hub's to read, and the review is the gate that the
entry exists.

**Rejected alternative:** refuse a `ref` the hub cannot resolve. That would need
the probe to read the pull request's head and would fail reports whenever the
forge is slow.

## A human's `policy.keep_the_why` is a policy change even when the view does not move

**Id:** 3ea58d8b-ccdd-41f7-8a15-f444565d803e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review findings on the policy pull request (a P2, fixed in commit 3521a9d2; recorded after a P3 of the second review), 2026-10-28/29; `docs/api.md` §6.1, §6.23
**See:** keep-the-why.md#the-keep-the-why-policy-stores-only-what-a-human-set-the-provider-keeps-its-boolean-column — a0966b9e-2263-44c1-9098-3c1f5d709911 — as of 2026-10-29
**Revisit when:** the stored and the effective policy become one value, or §6.1 stops requiring a reason for every policy change

An explicit `policy.keep_the_why` is compared with the stored column
`keep_the_why_policy`, not with the policy as it reads. When it differs, the
change needs `reason`, bumps `rules_version` and emits `policy_changed`, even
when the policy reads the same before and after (`optional` set while
`memory.provider` is `none`). An explicit `null` is refused (`unknown`): it
would clear the human's value without naming one of the two §6.1 allows.

**Reason:** the stored value decides what the project reads once the provider
is switched back on. A human who sets `optional` under `none` changes what
happens later, so it leaves the same audit trail (reason, version, event) as
any other policy change.

**Rejected alternative:** compare with the policy view, as every other field
is compared. Under `none` the view already reads `optional`, so the change
would have been dropped silently and the human's intent lost on the next
switch to `keep-the-why`; this is how the first version behaved.

## The installer line is non-interactive and names no agent

**Id:** e8e57725-6f5a-4922-a151-3d6b0a16a6e5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review finding on the policy pull request and the contract owner's ruling, 2026-10-29; `docs/api.md` §5.2, §6.23; keepthewhy.com/installation
**Revisit when:** the skills installer changes its flags, or the hub learns the installer's id for an agent's harness

`skill.install[0]` is `npx skills@<version> add <source> -g -y`: for every project of
the user, with no prompt.

**Reason:** without flags the installer asks which agents and which scope to
install for. An agent's shell has no terminal to answer, so the agent stalls
at the prompt or the installer aborts.

**Rejected alternative:** add `-a <agent>` as the installation guide shows for
agents. The hub knows only the harness name a session reports (`Claude
Code`), not the installer's id for it, and a mapping from one to the other
would be a guess. An agent that needs it finds it through `skill.guide`.

## The Keep the Why policy fields are `humans_only`, not a scope

**Id:** c8554ba1-73f0-4c38-804d-c2256befefdc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review findings on the policy pull request and its follow-up, with the contract owner's ruling, 2026-10-29; `docs/api.md` §2.3, §6.1, §6.23
**Revisit when:** an agent role is meant to set what is asked of agents, or §2.3's list of fields no agent changes is replaced

`policy.keep_the_why` and `policy.keep_the_why_defaults` are in
`HUMANS_ONLY_POLICY`: every agent, an admin agent included, gets `403
humans_only` before any scope is checked.

**Reason:** both fields decide what is asked of every agent: the commitment and
the `why` on reports, and whether a joining agent takes the project's personal
defaults without asking its human. An agent that could change them would set
its own obligations. `humans_only` also tells the agent that no role would let
it, where a scope error suggests that a better role would.

**Rejected alternative:** leave them to the `project:admin` scope, as the
first version did. Today only humans hold that scope, so the effect was the
same, but the answer was a bare `forbidden {scope: project:admin}`, and the
fields would open to agents the day an agent role gained the scope.

## `skill.guide` is an instance setting, https only

**Id:** 44722ffc-ead3-4f07-8744-204609053b2f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review finding on the policy pull request, 2026-10-29; `docs/api.md` §6.23, §16
**Revisit when:** projects need their own installation guide, or the packet's texts stop being instructions an agent follows

The installation guide in the packet's `skill.guide` comes from
`MAITY_KTW_SKILL_GUIDE` (default `https://keepthewhy.com/installation/`) and is
checked like `MAITY_KTW_SKILL_SOURCE`: an `https` URL, or the hub does not
start.

**Reason:** the value ends up in every agent's instructions and is the page an
agent names to its human. A `file:`, `javascript:` or plain `http` value would
put an untrusted or local target there. An operator who mirrors the skill
mirrors its guide the same way, so one instance setting is enough.

**Rejected alternatives:**
- A per-project setting: a project admin could point every joining agent at a
  page of their choosing, and no project has asked for its own guide.
- Accept any URL as configured: the check costs one function, shared with the
  skill source, and a wrong value is caught at start, not by an agent.

## Setup options live in a column of the project; the setup cards are the hub's, found by their kind

**Id:** 56fcd342-aa6a-4191-8701-e76fc49be399
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session of the setup-cards pull request of the memory-provider card, 2026-10-28; `docs/api.md` §6.21
**Revisit when:** a project may change its setup options after creation, or setup cards need to be told apart by option

`project.setup` is a JSON column holding the options and `cards`: `null`
before the cards exist, the list of ids after (`[]` when no option was on).
The column is `NOT NULL` since 2026-11-01: the maintainer knew of no project
without it but nobody had checked production, so the migration writes every
option `false` and `cards: []` into any `NULL` row, which is what the code did
with a `NULL`: nothing chosen, nothing created. The cards carry
`kind: setup`, which only the hub creates (`POST …/tasks` answers `kind: hub_only`).
The packet's `setup` is read from the cards by kind and status, not from the
stored id list, so a cancelled or done card drops out without any bookkeeping.
The body of `setup` is validated in code: the contract names the reasons
`not_a_boolean` and `unknown_field`, which pydantic's own types would not give.
The Maity badge card carries the §6.20 snippet with path addresses (§16.11),
never a hash route: the snippet ends up in a README for good, and the hub serves
no `/#/…` and no redirect from it.

**Reason:** the options are chosen once at creation and the cards do not change
them, so the column is the record of the choice, and `cards` being `null` is
what tells "no repository yet" from "processed, nothing to create". The
packet has to follow the board, where owners cancel and agents finish cards,
and the board is the cards.

**Rejected alternatives:**
- Derive `setup` from the cards alone: a project with no repository has no
  cards yet, so the choice would have to live somewhere else anyway.
- Keep the options in `settings`: that object is merged and shown to clients
  as editable, and `setup` is read-only after creation.

## An older `setup` is written with the new options as not chosen; `dashboard_path` is checked even when dropped

**Id:** 2ec0da9d-e3e2-4074-a17b-9a44133536d9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card for the hub side of #715 (tsk-2tp7mbejh98v); `docs/api.md` §6.21 and §6.1 (`setup`); the alpha rule of 2026-10-29 (no compatibility layers) and the coordinator's note on the card (the migration writes it, no read-time fallback)
**Revisit when:** a project may change its setup options after creation, or a further option is added

`keep_the_why_ci`, `keep_the_why_dashboard` and `dashboard_path` join
`project.setup` (56fcd342). A project created before they were offered
had nothing chosen for them: migration 0107 writes `false`, `false` and
`null` into every non-null `setup`, so the view reads one shape and the
code keeps no branch for the old one. `dashboard_path` is checked for its shape whenever it is sent,
also with the dashboard option `false`, and only then dropped: the value
read back is `null` while the option is off, as under `none`. A `..`
anywhere in the value is refused, not only as a whole segment, which
the segment pattern already rules out.

**Reason:** the contract says the old projects read the three as
`false`, `false` and `null`; writing that once in the migration keeps
the read path free of a second shape. A path that is out of shape is a
mistake of the caller whether or not it is used, and refusing it keeps
one rule for the field instead of one per option value.

**Rejected alternatives:**
- Filling the three keys in on read (`view`) for an old `setup`: a
  fallback for a shape that only exists before the migration.
- Accepting any value for `dashboard_path` while the dashboard option is
  `false`, since it is dropped anyway: a client's bad path would pass
  unseen until the option is turned on in a later form.

## The views' reads (§11.5) check the project's source on every call, read named repositories by the project's source, and hold failures per process

**Id:** 6f96fa9c-1f8f-4183-838e-9c962b3355cf
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** tsk-nzhv3kgaxmpe (KTW M2), 2026-11-03: the contract (docs/api.md §11.5), the arbiter's corrected ruling on named repositories, and the review rounds of the hub's pull request
**See:** https://github.com/oliver-zehentleitner/maity — 14288e6a-141e-4f93-8200-b879252c8ccd — as of 2026-11-03
**Revisit when:** §11.4 lets the instance token serve a project by anything but its namespace, or the hub keeps these reads outside each process

`ktw_reads.py` serves §11.5 on top of §11.3's walk and cache. These choices are the hub's own:

- **The source is checked on every call** (`Forge.require_covered`), not only when the cache refreshes: a grant removed in the hub ends what is held at once, a repository the instance token finds private within §11.4's ten minutes, with the owner's reason and the project told as a read would.
- **A named repository is read by `named_reader`**: the instance token when the project's own source is the instance (`via == "instance"`), else no token; never the owner's grant, and bound to no project. The hub follows the source §11.4 chooses, which checks `MAITY_FORGE_INSTANCE_NAMESPACES`: a project outside the operator's namespaces gets no instance reader for its own repository, and so none for the repositories its family names.
- **A spent budget is remembered with its time** (`retry_at` on the snapshot and on a child) and answered `probe_unavailable` only while it lies ahead; one that passed reads again at once rather than repeating the 503 until the cache expires.
- **A failed file read is held for 30 s with its own error**, and a read dropped for room is not read again inside 30 s; the files themselves sit in one store per process (`ktw.RAW`, 64 MiB), keyed by URL, shared with §11.3's reads. The store itself records when each file was read, apart from the files it keeps, so a file §11.3's summary read is held as well as one these reads made.
- **The named repositories' reader has a budget of its own**, checked on every call before a warm family is used: a project whose own grant is healthy still gets `probe_unavailable` for a named repository while the anonymous (or instance) source is spent, rather than an answer from memory past a check that reads nothing.
- **A named family's forge reads take the same permits as the files** (4 per project, 16 per process): a family walk holds one permit for its time, since its reads are sequential.
- **One read of one file at a time**: a call that finds a read of the same file under way waits for it and answers from it; the store and the hold are checked again after the wait. The wait is at most `ktw.LOCK_WAIT` since tsk-ybc2ma72dzvq (the entry "The views' reads wait at most half a second" below).
- **A named repository's lock lives while a call holds or waits for it** (`ForeignCache.locks`, a `keyed_locks.KeyedLocks` since tsk-984ce6mqbn3r): counted with its callers and dropped by the last one, not tied to the cached family the way `ktw.CACHE` ties its lock to a project's entry.

**Reason:** the views get a project's decision record whole, so every refusal has to take effect before an answer leaves the hub, not when a cache happens to expire; reusing §11.4's own source choice keeps one place that decides which token reads for a project.

**Rejected alternatives:** a namespace check of its own in §11.5 ahead of §11.4's: two places that decide what the instance token serves, which drift. Repeating `probe_unavailable` until the cached snapshot expires: a client that waits for `retry_at` would get the same 503 for up to ten minutes. Answering `timeout` inside the hold: hides the file's real error. Checking the store only before waiting for a permit: two calls for one file both read it inside one hold window. Checking it again after the permit but with no wait on the read under way: the second call would answer `timeout` while the first is still reading. A named repository's lock bound to its cache entry and removed on eviction: the exit on `Busy` (a call that gave up waiting) left the lock behind.

## The views' reads wait at most half a second, then answer what the store holds

**Id:** d25ecdd4-980f-4b56-9541-d0e504a9866a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ybc2ma72dzvq (reads stay cheap at scale), the lead's split of 2026-11-14 naming §11.3's `LOCK_WAIT` as the model; docs/api.md §11.5 "Caps and cache"
**See:** keep-the-why.md#the-export-lives-in-memory-read-on-request-and-refreshed-in-the-background-for-the-view — f5af1bd9-bb11-4310-b751-334de2668dfe — as of 2026-11-14
**Revisit when:** §11.3's `LOCK_WAIT` changes, or the dashboard shows `timeout` often enough that a longer wait would pay

A §11.5 call (`ktw_reads._file`) waits at most `ktw.LOCK_WAIT` (0.5 s) in all: for a read of the same file already under way, and for a permit (one of the project's 4, one of the process's 16). Past that it answers the file the store holds with `fresh: false`, or `ktw_unavailable` with reason `timeout` when it holds none; it reads nothing itself. A named family's read takes its permits under the same bound. Before, each of the three waits was up to `ktw.FAMILY_DEADLINE` (30 s).

**Reason:** a call's time stays bounded whatever a read in flight takes, as §11.3's reads already are with `LOCK_WAIT`; one bound for both reads keeps one rule. Answering the held file rather than `timeout` keeps a second tab's view filled while the first tab's read runs.

**Rejected alternatives:**
- Keeping the 30 s waits so a second call shares the read under way (the earlier choice, its rejected alternative "no wait on the read under way"): a fresher answer for a few calls, each of them open for up to 30 s.
- Three separate 0.5 s waits (flight, project permit, process permit): up to 1.5 s per call where one deadline gives 0.5 s.
- `timeout` even when the store holds the file: the client already gets that file as `details.last`, only as an error; `fresh: false` says the same without failing the view.
- Async routes: a larger change of the whole read path, not needed to bound the wait.

## One helper for a lock per key counted by its callers

**Id:** 3b9e7c42-5d1a-4f6e-9a83-c27d0e4b81f5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-984ce6mqbn3r, the approved plan and the manager's decision on it, 2026-12-22; the review lead's acceptance criteria on the same card
**See:** keep-the-why.md#the-views-reads-115-check-the-projects-source-on-every-call-read-named-repositories-by-the-projects-source-and-hold-failures-per-process — 6f96fa9c-1f8f-4183-838e-9c962b3355cf — as of 2026-12-22
**Revisit when:** another map of locks per key is written by hand, or `ktw.Cache`'s lock leaves its cache entry

`keyed_locks.KeyedLocks` holds a lock (or a `BoundedSemaphore`) per key, counted with every call that holds it or waits for it, the count taken before the wait and a deadline's time left asked once, only then, right before the wait (`left`; a non-finite answer is `ValueError` after the count, which still goes back down and leaves no key); the last one out drops it, and only when the map still holds that very entry (an exit after `clear` leaves a newer entry alone). It serves the named repositories' locks (`ForeignCache.locks`), a project's read permits (`ktw_reads._slots`) and the one read of a file (`ktw_reads._flights`), which were three hand-written copies of it. `clear` is for the tests' reset only: across it, a holder of the old lock and one of the new lock for the same key may hold at once; the identity check keeps the map right, not the two apart.

**Reason:** three copies of one counting rule drift (one of them dropped its entry without the identity check); one helper with its own tests holds the rule in one place.

**Rejected alternatives:**
- Folding in `ktw.Cache`'s lock: it lives with the project's cache entry; its count keeps an entry in use from bounded eviction, and `forget` bumps the generation under `refresh.guard`, which `forgotten` and `last_read` share. The helper would need that guard from outside, a keep-on-last-exit rule and an in-use and discard API: a second shape, not the same one.
- Folding in `images._flight`: its gates sit in a size-bounded map and are not dropped by their last caller, and a call waits with no timeout.
- Keeping `SLOTS_KEPT`'s sweep of idle projects' permits at 1024 projects: dropping them with their last caller answers the same, since a permit is only taken after the count, so a project in use keeps its semaphore, and a fresh `BoundedSemaphore(4)` is what an idle one is.
