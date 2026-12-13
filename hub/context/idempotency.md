# Idempotency keys

Why `Idempotency-Key` (`docs/api.md` §1.5, `maity_hub/idempotency.py`) is
built the way it is.

## A key replays only the call it was first used for: method, route, resource and body

**Id:** be28183d-90cd-4acd-b043-59819643f89d
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** review of the card import (#271), where a key reused in another project replayed the first project's resource; the coordinator's ruling of 2026-10-29 to fix it apart from the import, as a security fix, with the project named by its id
**Revisit when:** keys are scoped by something other than the caller, or a resource gets more than one route that writes the same thing

A key is unique per caller (§1.5), and a human's spans every project they
are in. With only the body hashed, the same key and body sent to another
project's route replayed the resource the first project's call had made:
the caller got another project's card back, and the second call never ran.
The stored hash now covers the method, the route's template, its path
parameters and the body. The project parameter counts by the project's id,
resolved through `namespace.resolve`, so a call through an old name of the
project (`project_alias`, §6.25) is the same call as through its current
name, and a repeat after a rename still replays. Any other difference is
`idempotency_mismatch`. The query string is not part of the hash.
Mutating routes do take query parameters. On those that keep the key,
for example the attachment upload (`?name=`), `DELETE /agents/{id}?cascade`
and `DELETE …/tasks/{card_id}/restricted?base_version=`, a repeat with the
same key and body but another query replays the first call. Others, for
example the jour fixe series' choices (`?member=`) and
`POST /admin/settings/legal/preview?page=`, keep no key at all. Neither
list is complete.

Keys stored before this change held the body's hash alone, so a repeat of
such a call after the deploy answered `409 idempotency_mismatch` until the
key's 24 hours of retention were over. That was accepted: a key's repeat is
a retry after a lost answer, rare, and the same call with a new key works.
The transition is over: a key is never read after its 24 hours (`_held`),
so no body-only key has been readable since a day after the change
(2026-10-29), and `docs/api.md` §1.5 no longer states the rule, nor does a
test keep it (tsk-arnqbr6et9wp). The code never had a path of its own for
such keys: a body-only hash was simply another hash.

**Rejected alternatives:**
- A key scoped per project (the project as part of the unique key): fixes
  only the project case, not the same key on another route of the same
  project, and needs a migration of the key table.
- Checking only the authorization again at the replay: the caller may be
  allowed in both projects, and still gets the wrong project's resource.
- The raw request path in the hash: an old name of the project, which
  still resolves, would turn a retry after a rename into a mismatch.

## A replay passes the same read as a fresh request, before anything is loaded

**Id:** 3f8b1c80-d1f3-49fc-be29-16f4f076bf28
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-cjafxd0mchhh (authorization hardening), 2026-11-13
**Revisit when:** a resource type is added to `idempotency.LOADERS`, or a replay is meant to answer someone who no longer reads the resource
**See:** idempotency.md#a-key-replays-only-the-call-it-was-first-used-for-method-route-resource-and-body — be28183d-90cd-4acd-b043-59819643f89d — as of 2026-11-13

A replay answers with the resource as it is now, not with a stored
response. So it re-checks access first: every resource type is registered
with `idempotency.register(type, loader, may_see)`, and `_replay` asks
`may_see(conn, id, caller)` before the loader runs. Where it says no, the
answer is `not_found`, as the caller's GET would be. For a project's
resources, `in_project` checks the active membership with `project:read`,
plus the rule the resource's own GET adds (the invitation and join lists,
a credential's managers, a request's readers, a group chat's messages, an
attachment's readers, the webhook's admins, an agent's own placements,
the readers of a jour fixe round or series). Outside projects, the check
is the GET's rule as well: an agent's owner, the runner and the people who
see it, a cross-owner chat's readers. A human's own records (`/me`, their
preferences and chat-access lists, their reports) need no further look,
since the key is theirs. One's own membership stays visible after a
leave, so the leave's retry still replays. Where a route lets someone act
on what its GET does not show them, the check admits them too, for the
final state their action left: a bridge agent's owner from outside the
project ending the connection, a runner's owner from outside the project
stopping or removing a placement on their runner (its owner line,
`placement_owner_line`), an owner of either side or an admin
withdrawing a pair's request, someone added to a group chat later
redacting an earlier message it reads in the history.
`tests/test_replay_access.py`
names every registered type, so a new loader fails it until someone
decides what its replay may show.

**Reason:** before this, `_replay` ran before the route's action, where
the checks live, and several loaders built the view without looking at
the caller. A loader that looks for itself is one forgotten check away
from the same gap. Registering the check next to the loader makes it a
required argument, and the test makes a new type a deliberate choice.

**Rejected alternatives:**
- Running the route's authorization before `_replay`: the checks sit
  inside each action, mixed with the write and taken under its locks, so
  they cannot be run apart from it without splitting every route. A
  write's check is also stricter than a read's: someone who may still
  read the resource, but no longer change it, would lose the answer to
  their own earlier call.
- Dropping a member's stored keys when the membership ends: access is
  also lost in other ways (a role or scope change, leaving a chat, a
  restricted set), so it would not be enough on its own.
- Patching only the loaders found without a check: it leaves the next
  loader to whoever adds it, with nothing that fails.
- Admitting the member who forwarded an owners' round request on: the
  request stays open, so the replay would show what the next holder does
  with it, which the round keeps from them. Their retry gets `not_found`.

## A key is kept apart per served member and per go, under the credential

**Id:** 98f50584-04d7-4724-be27-e2b78d22915a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-8t9gdtv7v1rw, hardening from the security rounds, 2026-11-29, whose done-when asks that one bridge with one key runs the call for two served members
**Revisit when:** the `idempotency_key` table is migrated (its `caller` column widened, or a scope column added), or `Maity-For` or `Maity-On-Request` changes what a call acts for
**See:** idempotency.md#a-key-replays-only-the-call-it-was-first-used-for-method-route-resource-and-body — be28183d-90cd-4acd-b043-59819643f89d — as of 2026-11-29

A bridge's keys belong to its own credential (§1.5), and with `Maity-For`
it acts for several served members. The same key and body for a second
served member replayed the first member's call, so the second call never
ran; the same held for a proxy's second go (`Maity-On-Request`) on an
identical call. `Caller.idempotency_caller` now gives such a call a scope
of its own: the credential id, `~`, and a SHA-256 of the served membership
and the request id, cut to the `caller` column's 40 characters, which
leaves at least 22 hex digits of the hash under the longest credential id.
A call with neither header keeps the bare credential id, so keys stored
before stay valid.

The transition, raised in review: a bridge's write stored before the
scope sits under the bare credential id, so after the upgrade its retry
with the same key and `Maity-For` would find nothing under the scoped
caller and run a second time. A scoped call that finds nothing under its
own scope therefore also looks for an unexpired row with the same key
under the bare credential id (`idempotency._replay`, same transaction as
the main lookup) and, if there is one, answers `idempotency_mismatch`
without running and without replaying or showing the stored call; the
client takes a new key. The old row names no served member, so whose
call it was cannot be told. Consequences: the rule outlives the 24-hour
window harmlessly (old rows expire, and then only a plain call of the
credential holds a bare row); a plain call and a scoped call reusing one
key on one credential now meet the same refusal, which is a client error
anyway. Not covered: a plain call and a scoped call with one key racing
each other (or an old-version process during a rolling deploy writing
the bare row while the new code checks) are two different `caller`
values, so the unique key does not serialise them; under READ COMMITTED
both may run. A plain call after a scoped one with the same key still
runs, as no bare row exists for it.

**Rejected alternatives:**
- For the transition, rewriting the legacy rows to an owner's scope in a
  migration: the old rows store no served member, so ownership cannot be
  established.
- For the transition, replaying the legacy row's stored outcome to the
  scoped call: it may be another served member's call, and the replay
  would show that member's resource across scopes.
- For the transition, ignoring legacy rows: a write that succeeded before
  the upgrade runs twice on a retry within its 24 hours.
- The served member and the request in the fingerprint: a second member's
  call would then be `idempotency_mismatch`, not run, and the bridge would
  need a key per member it serves, which the card's done-when rules out.
- A scope column in the key table, or a wider `caller`: a migration for
  what a derived value in the existing column does as well.
- The served membership and request id written out in `caller` instead of
  hashed: a credential id, a membership id and a request id together do
  not fit 40 characters.

## Expired keys leave the write path; a key is stored in one statement where RETURNING holds

**Id:** 5a8f13fe-f2d8-4c7b-a852-ba44ad8271a9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-460mg43h0j6r (2026-12-11), analysis on tsk-xgtzhy14nz2b of the load test on 0.1.2; card tsk-vq4aph0fd6bs
**Revisit when:** the hub runs a database whose RETURNING the hub relies on besides PostgreSQL and SQLite (MariaDB's), the retention of §1.5 changes, or the `idempotency_key` table gets an index or column the sweep or the insert depends on

Every write with a key used to delete every expired key of every caller and
then insert its own row inside a savepoint: four statements (DELETE,
SAVEPOINT, INSERT, RELEASE) on each such call; the analysis counted a notice
POST at 6.58 a second in the measured mix. Now:

- `idempotency.Worker`, a `worker_runs.SweepWorker`, deletes the expired
  keys once an hour, claimed by one pod. An expired key is never read
  (`_held` filters on `created_at`), so how long one stays only bounds the
  table; §1.5's 24 hours are unchanged.
- On PostgreSQL and SQLite the key is one `INSERT … ON CONFLICT (caller,
  idem_key) DO UPDATE … WHERE created_at <= now - 24 h RETURNING idem_key`.
  No row back means a live key holds it: a concurrent call with the same
  key committed first, and this one rolls back and replays it, as the
  savepoint's IntegrityError did. On PostgreSQL the conflict waits for the
  other writer and then sees its committed row (READ COMMITTED), as the
  savepoint's INSERT waited. The `DO UPDATE … WHERE` takes over the key's
  own expired row, which the sweep may not have deleted yet; a plain
  `DO NOTHING` (`db.insert_ignoring_duplicates`) would leave the expired
  row holding the primary key, and a key reused after a day would neither
  run nor replay.
- MariaDB and MySQL keep the savepoint: MySQL has no RETURNING and the hub
  does not rely on MariaDB's (`db.insert_ignoring_duplicates`). Inside it,
  the key's own expired row is deleted by its primary key before the
  insert, for the same reason as the `WHERE` above. A SQLite older than
  3.35, without RETURNING, takes this path too.
- `idempotency.run` still takes an IntegrityError raised by `_store` on any
  engine as the key lost, as the savepoint did before: the upsert has no
  savepoint to catch one, and `db.retrying` never runs an IntegrityError
  again, so without it the call would answer 500 instead of rolling back
  (a spent go included) and running again or replaying.

**Rejected alternatives:**
- The delete every N writes, as `auth.nonces` sweeps its nonces: still a
  statement on some write's path, run by every pod, and no sweep at all on
  a hub that stops writing; the worker claim was already there.
- `ON CONFLICT DO NOTHING` with the sweep gone: an expired row blocks its
  key until the next sweep (see above).
- `INSERT … ON DUPLICATE KEY UPDATE` on MariaDB and MySQL: without
  RETURNING the answer cannot tell a taken-over expired row from a live
  one reliably (the affected-rows count depends on the client flags), so
  it would need a read after it, and the statements saved would be gone.
- A per-key delete before the insert on every engine: two statements where
  one does on PostgreSQL and SQLite.
