# Organisations

How the hub keeps organisations, their members and the handles they share with humans (`docs/api.md` §6.24, §6.26).

## A human's and an organisation's current handle share one table whose primary key is the handle

**Id:** 5b83b989-f8b7-41c8-88dc-3e5e9d059e6a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.24, §6.26; the coordinator's ruling of 2026-10-29 on the card tsk-whe4wv1jpsae
**Revisit when:** a third kind of principal gets a handle, the aliases of §6.24 are stored in the same table, or an engine the hub supports cannot enforce a primary key under concurrent inserts

A human and an organisation may not have the same handle, and the check must hold under any
race on every engine (SQLite, PostgreSQL, MariaDB). `handle_register` has the handle as its
primary key and `kind` (`human`, `org`) and `owner_id` beside it; `owner_id` is unique, so a
principal has one current handle. Every path that makes a human (registration, `maity-hub
owner create`) or an organisation enters its handle in the same transaction, through
`handle_register.claim`, which runs the insert in a savepoint and answers `False` for the
loser. The migration entered every existing human. A row is never deleted: the handle of a
deleted account or organisation stays taken for good, so an old link or project name never
comes to mean someone else. `human.handle` and `org.handle` stay as columns, and
`registration_accounts.check_names` asks the register first. Agent profiles are not in it, their
handles are unique per owner only. An account's deletion leaves the row: the table is in
`DELETION_KEEPS` of `tests/test_per_human_tables.py`, which fails for a table that names a human
and is neither handled nor kept on purpose.

**Reason:** a primary key is enforced by the database itself, in the same statement as the
insert, so no path has to remember a lock or a check and a new path cannot forget it. The
alternative leaves the guarantee in code that every future creation of a human or an
organisation has to repeat.

**Rejected alternatives:**
- A check in code under a lock (a lookup of both tables while one lock is held): it works only
  while every path takes that lock, and a missed one would not fail anywhere.
- A unique index on each of `human.handle` and `org.handle` and a cross-check between them: a
  database cannot say that two tables share one namespace without a trigger, and the hub keeps
  no trigger on any engine.
- Putting the aliases of §6.24 in the same table now: they are another change (#523), and
  whether an alias belongs in the register is settled with it.

A migration of this chain is always chained on main's head when it merges (last `0093`, then
`0087`): the number stays, because renumbering would change the revision id on a hub that migrated
the branch already. Rejected: a merge revision with two `down_revision`s, which breaks the linear
chain `test_migrations` and the release downgrade rest on.

An organisation's handle is held to the reserved first segments like a human's: `orgs.create` checks
`paths.RESERVED_FIRST` (the one list since #628, no longer `namespace.DASHBOARD_WORDS`), and
`namespace.reserved_holders` reports an organisation that holds a word reserved later.

**Known limit:** `PATCH /orgs/{org}` takes no `handle` yet, and `{org}` resolves the current
handle only: the rename, the aliases and their limits wait for #523's alias table. For the
same reason `q` of `GET /admin/orgs` (§16.10) matches the handle and the display name, not yet an alias.

**Constraint:** `q` lower-cases in Python and the database lower-cases the column, and SQLite's
`LOWER()` knows ASCII only: `q=öz` does not find "Özil Team" there while PostgreSQL does, so
"case-insensitive" holds beyond ASCII on the server databases only. The cursor of that list is
ordered by handle and carries `clock.now()` in the slot `paging.cursor` keeps for a timestamp, only
because that slot needs a time; nothing reads it. **Revisit when:** the search has to find
non-ASCII names on every database, SQLite stops being a target, or `paging` gets a key cursor that
replaces the placeholder.

## An organisation's changes run under its row lock, and the caller's role is read under it

**Id:** 3d679346-7e9d-45be-a4f7-f1137a2a274e
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** `docs/api.md` §6.26 "One organisation, one lock"; the implementation of tsk-whe4wv1jpsae (PR 1)
**Revisit when:** a project can be owned by an organisation (the project locks and the order organisation row, then project then come in), or a change of an organisation's members is made outside `orgs`
**See:** auth.md#the-deletion-locks-every-project-and-organisation-it-locks-later-in-its-first-sorted-pass — 7835ed73-66eb-4f79-b235-c03b8c254cd0 — as of 2026-12-22

Every change of who belongs to an organisation and in which role (`PATCH` and `DELETE` of a
member, the organisation's own `PATCH` and `DELETE`) reads the caller's role again after
`orgs.lock` has taken `SELECT … FOR UPDATE` on the organisation's row, and decides on that
role and on the owners counted under the lock. `POST /orgs` locks the creating human's row
first and counts the organisations they own under it, so two creations at `limit − 1` give
one organisation and one `org_limit`. Two owners who demote each other at once leave one: the
second call, running after the first, finds its caller no owner any more and gets `forbidden`
(`org_role`), not `org_last_owner`. A caller who is not a member gets `not_found` on every
route, before and after the lock, and so does a handle that names nothing.
The deletion of an account takes its place in that order: `account_deletion.confirm` locks
the account first, then (`account_deletion.lock_first`) every organisation and then every project
whose lock the deletion takes later, each set in the order of its ids (which ones: auth.md, the
deletion's first sorted pass), and only then checks `blocker`, which refuses
with `org_last_owner` (`details.orgs`, the handles) for an organisation of which it is the only
owner, at `POST /me/deletion` as at the link's `POST`. Its memberships in organisations end with
the deletion, and the invitations it sent that are still open are withdrawn; the organisations
and their handles stay. A `go` into an organisation (`project_names.settle`) takes the rows of
both organisations, the one the project leaves and the one it goes to, in the order of their ids and
before the project's, the order `suspend_org` has, so a `go` and a suspension of either that meet
cannot wait on each other nor pass each other; a rename (`PATCH` with `slug`) of a project of an
organisation locks the organisation first for the same reason, since it reads the namespace.
Deleting an organisation withdraws every open transfer into it, and deleting an account withdraws the
ones it started (`project_names.withdraw_into`, `withdraw_started_by`), as a suspension does.

**Reason:** a role read before the lock could be stale by the time the change commits, which is
how two demotions would both succeed and leave an organisation with no owner. One order (a
human's row, then the organisation's, later every project's) keeps the changes from waiting on
each other.

**Rejected alternatives:**
- A `CHECK` or trigger that the last owner stays: it cannot count other rows without one, and
  `org_last_owner` needs the organisation's handle in its details anyway.
- Reading the role before the lock and only counting owners under it: an admin demoted
  meanwhile would still change roles on a stale decision.

## An organisation's invitation is a personal consent request with no project, on the request row

**Id:** fa2cf0ea-591f-478b-a162-952ac0e138df
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.26, §7 "Personal requests", §18.1; the coordinator's ruling of 2026-10-29 on the card tsk-whe4wv1jpsae (the sender must be visible to the invited human)
**Revisit when:** a second thing without a project needs to ask a human (a request the instance files, a transfer between organisations), or the request routes are split by scope

The contract files the invitation as a `consent` request to the invited human with `project: null`
and `org: {id, handle}`. The `request` row got the case instead of a table of its own:
`project_id` and `asked_by` (a membership) are nullable, `org_id` names the organisation and
`asked_by_human` the human who invites, whom the invited human has to see (`asked_by` in the
view); a check allows no project only for a personal request with an organisation and no
asking membership. The personal routes work on it with three differences: they lock the
organisation's row where they lock a project (`routes.requests._locked_personal`), they write no
`request_*` project event (there is no project to write it to; the invited human learns of it
from the account record, which now carries `org_id` too), and the human's own withdrawal settles
the proposal like any other close, which for an invitation counts as their `no`. The bell counts
such a request in `inbox` and in no project's `by_project`; the listing and `GET /requests/{id}`
show `project: null` and the organisation; the account deletion withdraws the open ones that name
the human and those they sent before it ends their memberships.

**Reason:** the personal-request machinery already does everything an invitation needs (the
inbox, the answer with `go` and `no`, the position and read flag in the notifications, the
export, the withdrawal on deletion), and each of these places had to learn only that a request
may have no project.

The title and summary of an invitation are stored in English, in the request, whatever language the
invited human reads: they are the request's own text, written when the invitation is filed and then
fixed like any request's, not a text the hub renders for the reader (a notification's title, which
`notifications.md` has follow the human's language). Rendering them per reader would need the
language of the invited human at read time and a template per kind of request, which the personal
requests of agents do not have either.

**Rejected alternatives:**
- A table of its own for organisation requests with its own routes: it would repeat the answer,
  the withdrawal, the listing, the counts and the record, and a second inbox would have been a
  second place to keep in step.
- Hanging the request on a project of the organisation: an organisation may own none, and the
  request would then show in that project's lists and permissions.
- Keeping `asked_by` required and filing the request in the inviter's name as a membership: the
  inviter has no membership to put there.

## An invitation is closed by whoever closes it, with its reason; the answer only closes one that is still open

**Id:** 506a6ea2-4f34-4174-a86f-09c3c5c66200
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.26 "Adding a member" (contract #585, the coordinator's rules for who withdraws an invitation and when); the implementation of tsk-whe4wv1jpsae (part 2)
**Revisit when:** an invitation gets a second way to be answered, or the aliases of §6.24 let two names reach one human, which the contract's "two open invitations" rule is written for

`org_invitations.close` sets the row closed (`live` NULL, `closed_by` the reason: `revoked`,
`inviter_role`, `org_deleted`, `expired`, `superseded`, `invitee_deleted`, `inviter_deleted`) and
then withdraws its request. The request's own settlement (`org_invitations.settle`, run by
`proposals.settle` wherever a request closes) closes a row that is still open as `declined`, which
is the invited human's `no` and their withdrawal, and makes them a member on `go` only while the
invitation is open, not expired and the organisation not deleted, else the `go` is `transfer_stale`'s
sibling `invitation_stale`. A `go` also supersedes every other open invitation of the organisation
whose request went to the same human. Expiry is 14 days; it runs in a minute worker and at the
start of every read or filing in the organisation. The limit of 20 invitations per organisation
in 24 hours is counted from the rows, so a restart forgets none.

**Reason:** the reason of a closed invitation must be the one that really closed it, and a
settlement that closed every invitation the same way would lose it. Closing the row first makes
the settlement of the request that follows a no-op, so nothing is closed twice.

**Rejected alternatives:**
- Letting `settle` close the row with a reason read from the request's `withdraw_reason`: the row
  is written before the request, and a text is a poor key for logic.
- An in-process limiter for the daily 20 (`ratelimit.Limiter`): it forgets on every restart and
  does not hold across replicas, and the rows are there.

**Known limit:** an invitation names a human by their current handle only; the alias of §6.24
joins it with #523, together with the duplicate-name case above.

## A `go` on an organisation's invitation to a suspended account is refused and leaves the request open

**Id:** f0597e82-f3ee-4d9a-9fde-b207f65821c0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.26 "Adding a member"; the plan the lead agreed on the card tsk-7zwnra89t5a3 (seq 206930); `org_invitations._invitee`, `org_invitations.settle`
**See:** orgs.md#an-invitation-is-closed-by-whoever-closes-it-with-its-reason-the-answer-only-closes-one-that-is-still-open — 506a6ea2-4f34-4174-a86f-09c3c5c66200 — as of 2026-11-24
**Revisit when:** a suspended account keeps a session that can answer requests, or a suspension should also end the invitations open to the account

An organisation files no request to a suspended account (`_invitee` treats it as a name nobody has, so the inviter's
202 stays the same). If a request is already open when the account is suspended and a `go` reaches `settle`, it raises
403 `account_suspended`: the answer's transaction rolls back, the request and the invitation stay open, and a lifted
suspension lets the same `go` through while the invitation lasts. A suspended account's sessions end, so no signed-in
person reaches this today; it is a backstop, tested by calling `settle` directly.

**Reason:** a suspension can be lifted, and the invitation was not wrong when it was sent; nothing about it has gone
stale. Refusing without closing keeps the invitee's word for when they can give it.

**Rejected alternative:** a `409 invalid_transition` with `invitation_stale`, as for an invitation that is no longer
open: a stale `go` withdraws the request, so the suspension would close the path for good although it may be lifted.

## One count of open invitations per person across projects and organisations; an organisation's inviter over it gets the same 202

**Id:** 440a01b9-9d47-4dbe-a3e9-a746c7191b0d
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** `docs/api.md` §3.4 "Limits and secrecy", §6.26 "Adding a member"; the plan the lead agreed on the card tsk-7zwnra89t5a3 (seq 206930); the card tsk-1vxx9p9gmjjp (the lead's go with the 24-hour cap on `Retry-After`); `invitations.invitee_wait`, `invitations.check_invitee_rate`, `org_invitations.create`
**See:** joins.md#an-invitation-by-handle-tells-an-active-person-from-every-other-name-as-adding-a-contact-does — 810c8189-95d8-4b6c-be3b-4ef7f425490c — as of 2026-11-24
**Revisit when:** an organisation's invitation answer starts telling an active person from other names, the per-invitee count moves out of the rows, or a declined invitation starts keeping its issuer from inviting the same person again (tsk-0tw1qe1nhmg3)

`invitations.invitee_wait` counts, under the person's row lock, the invitations open to the person right now: a project's
invitations by handle not used, revoked, voided or declined, and an organisation's invitations whose request went to the
person and that are still `live`; either only while its `expires_at` is in the future, so a slot frees at the expiry,
not when the sweep runs. One count of 10 for both kinds (`OPEN_INVITATIONS_PER_INVITEE`), no time window and no bound on
when an invitation was made: a maintenance window moves an open invitation's expiry (§16.12), and it counts for as long
as it stays open. A project's inviter over it gets 429 with `Retry-After` the seconds until the first counted invitation
expires, rounded up, at most 24 hours (`INVITEE_WAIT_MAX`). An organisation's inviter gets the same 202 with the item as for any other name, and no request is
filed: the invitation stays open, unseen, until it expires.

**Reason:** the limit protects the invitee from being flooded, whichever kind of invitation does it. The organisation's
answer never tells an active person from other names (§6.26), unlike an invitation by handle, which may (joins.md
810c8189); a 429 only for real, active people over the count would be the one answer that does. Counting what is open:
the person sees every open invitation in the inbox and can decline it, so what they can act on is what holds
their place; a closed one floods nobody. The cap on `Retry-After`: the first expiry can be 7 days away (a project's
invitation) or 14 (an organisation's), while an accept, decline or revocation may free a place at any time, so a client
is told to ask again a day later at most.

**Rejected alternatives:**
- A 429 on the organisation path too: it would reveal that the handle names an active account.
- 10 invitations in 24 hours over every row, the earlier rule: one issuer issuing and revoking used up the person's day
  for every other project and organisation while the person saw nothing.
- Two counts, all issuers together without the revoked ones plus each project's or organisation's own with them: built
  first on the card and reverted after review in favour of the open count.
- `Retry-After` as the full time to the first expiry, uncapped: days of waiting for a place a decline may free in
  minutes.
- Counting only invitations made within their usual lifetime: one whose expiry a maintenance window moved stays open
  past it and would have stopped counting while the person still held it.

**Known limit:** the count holds whatever is open to the person now, whoever issued it, so open invitations hold their
places until they close. Every invitation expires, and the invited person sees each open one in their inbox and can
decline it. A cooldown on inviting the same person again after a decline is the follow-up card tsk-0tw1qe1nhmg3.

## "Once" is a table of its own, and an invitation's exemption from the ten is a flag set at its issue

**Id:** f48b759d-5366-49ae-8fb5-b3f58f3b739f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the plan of tsk-sgtnf846er2s (card H2, `invitation_once` and `exempt` as written there), the lead's ruling Q3 (backfill from the existing invitations by handle), card tsk-jvsryc027mpz; `docs/api.md` §3.4 "Contacts, once and the pause", §6.26, §2.9; migration `20261230120000_invitation_once`, `invitations.person_limits`, `invitations.remember_once`, `invitations.invitee_wait`, `org_invitations.create`
**See:** orgs.md#one-count-of-open-invitations-per-person-across-projects-and-organisations-an-organisations-inviter-over-it-gets-the-same-202 — 440a01b9-9d47-4dbe-a3e9-a746c7191b0d — as of 2026-12-30
**See:** https://github.com/oliver-zehentleitner/maity — efce7c6d-c866-4e21-9917-9c0de5edf5cd — as of 2026-12-30
**Revisit when:** "once" has to answer from the invitations themselves (for example a report that must name which invitation), or the exemption has to follow a later follow or unfollow of an open invitation

`invitation_once (inviter_id, invitee_id, at)` records that an inviter invited a person by handle to a project, one row
per pair, `at` the first such invitation; an exempt invitation writes it too. A project's issue reads it under the
person's row lock, after the handle's checks: a person who follows the inviter passes, otherwise a row is
`already_invited` and then the ten apply. The account deletion deletes the rows of either side; the export leaves them
out. `exempt` on `invitation` and `org_invitation` is set at the issue from whether the person follows the inviter at
that moment, and `invitee_wait` skips exempt rows. An organisation's invitation reads the same contact for its flag and
writes no row of "once". The migration fills the table from every stored invitation with an `invitee_id` whose two
accounts are not deleted, however it ended, at the pair's first `created_at`, in one `INSERT … SELECT` that leaves out a
pair recorded already.

**Reason:** "once" must outlive what happens to the invitation rows: they are not the person's (their invitee is voided
and kept on a deletion), while the record goes with either account (§2.9), and a deleted project's or a pruned row must
not reopen it. One row per pair, under a primary key, is the fact the rule asks for, a single key lookup. The exemption
holds "at the moment of the issue" (§3.4): reading the contact again when counting would make an open invitation start
holding a place when the person unfollows, or free one when they follow, which the contract does not say.

**Rejected alternatives:**
- Deriving "once" from the `invitation` rows by inviter and `invitee_id`: no index on the inviter, a deletion of the
  invitee would have to rewrite invitation rows the projects keep, and the record could not be deleted on its own.
- Reading the contact when counting instead of a flag: the place of an open invitation would change with a later
  follow or unfollow.
- A row of "once" for an organisation's invitation too: §6.26 says "once" applies to a project's invitations alone.
- Backfilling only open invitations, or one row per invitation: the ruling counts every earlier invitation by handle,
  and the rule is per pair.

The plan names the table and the flag; the reasons and alternatives are the builder's reading of the contract,
not stated by the lead (Evidence inferred).

## A project's owner is a human or an organisation: `owner_id` for readers, two foreign keys for the database

**Id:** 5332d7e2-c492-4083-8527-9cff0630e16a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.25, §6.26; the coordinator's ruling of 2026-10-29 on the card tsk-whe4wv1jpsae (no polymorphic column without a foreign key)
**Revisit when:** a third kind of namespace owner exists, or the readers of `project.owner_id` are few enough to drop the redundant column

`project` and `project_alias` keep `owner_id`, now a `hum-…` or an `org-…` id and no longer a
foreign key, and gain `owner_human_id` (to `human`) and `owner_org_id` (to `org`), exactly one
set; a check (`tables.OWNER_SHAPE`) holds that and that `owner_id` is the same id. Every
reader, every join and the unique constraints on `(owner_id, slug)` stay as they were; every
write goes through `namespace.owner_values(owner_id)`, and the handle of an owner of either kind
is read by `namespace.join_owner` and `owner_handle`, outer joins on both tables. A project of an
organisation is created with `owner` in `POST /projects`, under the organisation's lock.

**Reason:** the database keeps a project from naming an owner that does not exist, which a
single column holding two kinds of id cannot say, and a project's owner is read in a dozen
places that need one id.

**Rejected alternatives:**
- One polymorphic `owner_id` with no foreign key: the integrity of the namespace owner would
  live in code only (the coordinator's ruling).
- Replacing `owner_id` by the two columns: every reader, the unique key `(owner_id, slug)` and
  every test that inserts a project would change, for the same guarantee the check gives.
- A generated `owner_id`: not portable across SQLite, PostgreSQL and MariaDB.

## The hub keeps an organisation's owners owners of its projects, and says which memberships are its own

**Id:** e8d259ff-3aa3-41fa-9258-8d9e3ddb3bf9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.26 "Organisation owners in its projects"
**Revisit when:** a membership may be kept for more than one organisation (a project owned by two), or an owner's seat should be visible apart from `org_owner`

`org_projects` keeps every owner of the organisation a member with trust `owner` of every
project it owns, archived ones included: one who is no member joins (`member_joined`, marked
`org_keep = 'created'`), one with a lower trust is raised (`member_updated`, `changed:
["trust"]`, `org_keep = 'raised'`, the earlier trust in `org_keep_trust`), one who holds `owner`
already is not marked. Becoming an owner (a promotion, an invitation's `go`), ceasing to be one
(a demotion, a removal, leaving, the organisation's deletion) and a project's creation call it,
all under the organisation's row lock. The ending reverses what the hub did: a `created`
membership ends as a removal does, a `raised` one returns to its trust, an own one stays. The
member view says `org_owner` for a human from the organisation's owners, not from the mark, and
no call demotes or removes such an owner while they own the organisation (`namespace_owner`).
The organisation cannot be deleted while it owns a project that is not archived.

**Reason:** the contract makes the organisation's owners the project's owners collectively, so
the hub does the memberships rather than leaving every owner to be added by hand, and the mark is
what lets it undo exactly that and nothing a person did themselves.

**Rejected alternatives:**
- Deriving the ownership from `org_member` at read time and giving no membership: the project's
  rules (trust, areas, the member list, `reports_to`) all work on memberships.
- Ending every owner's membership when they stop being an owner: it would remove seats they held
  before, or kept for another reason.

## A raised membership falls back to its earlier trust through the members PATCH step

**Id:** 3fe0a6b6-9260-4b32-a818-2c664cd21099
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hardening finding on the card tsk-0f7nbt07f98r (item 3d), carried out on tsk-ghgb82w02bah
**Revisit when:** `members.apply_patch` stops being the one place a trust change's consequences run, or the hub's release of a seat should differ from a person's lowering of it

When an organisation's owner stops being one, `org_projects.release_owner` clears the mark
(`org_keep`, `org_keep_trust`) and hands the earlier trust to `members.apply_patch` with the `HUB`
actor, as a members `PATCH` of `trust` would. Everything a lowering sets off runs there: the
signatures that stop counting are dropped (§6.4), the rules version moves (§6.9), a manager's
rights end when the trust becomes guest (§6.2), and a guest's claims and takeovers go back (§2.3).
The ending of a `created` membership already went through `apply_remove` the same way.

**Reason:** the trust written straight into the column skipped the hooks a lowering has, and each
one added by hand beside it (the signature drop, then a guest's claims) left the others missing,
the rules bump among them. One path for every trust change keeps a hook added later from being
missed here.

**Rejected alternatives:**
- Writing the column and calling each hook beside it, as before: every new hook in `apply_patch`
  would have to be repeated here, and the rules bump and a manager's rights already were not.

## A transfer into an organisation is a consent to each of its owners, and organisation rows are locked before the project's on every path

**Id:** bb7a0295-8aa2-4ec8-abfb-85eefd18d5f0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.25, §6.26 "Transfer into and out of an organisation"; the coordinator's ruling of 2026-10-29 on the card tsk-whe4wv1jpsae
**Revisit when:** a transfer may name a person by a handle, or the project route and the personal route of requests become one

`project_names.transfer` takes `to` as a human or an organisation. An owner of the project's
organisation (or the namespace owner of a human's project) transfers; an `owner` of the receiving
organisation speaks for it and the move happens in the call (`200` with the project, no request), as
does an owner's hand-over of an organisation's project to themselves; an `admin` files a personal
`consent` request with both `project` and `org` to each owner of the organisation (`routes.requests.
file_org_consent`), and the first owner's `go` moves it (`project_names.settle`), withdrawing the
others. The `go` is checked again in the move's transaction: the answerer still an owner, the one who
started it still an owner or admin of the organisation, the organisation not deleted, else
`transfer_stale`. The one who started it withdraws every request through the project route's
withdrawal (the one case where it reaches a personal request); an owner's own withdrawal counts as
their `no` and closes theirs alone. At the move `org_projects.moved` ends the seats the hub kept for
the sending organisation's owners, except for an owner of both and for a receiving human (whose seat
becomes an ordinary one), and makes the receiving organisation's owners owners.

Every route that can end in such a move locks the organisation rows first, in the order of their
ids, and the project after: the transfer route (the organisation that owns the project and the one it
goes to), the personal answer (`_locked_personal`: the request's organisation and the one named in its
proposal) and the project route's answer and withdrawal (the owning organisation).

**Reason:** the contract makes the owners of an organisation the ones who speak for it, and an admin
speaks only for themselves, so the owners are asked one by one and the first yes settles it; a
single request to the organisation as a whole would need a rule for who may answer. The lock order is
the one §6.26 fixes ("the organisation's row is always locked before any project's"), kept by every
path so that a promotion, a transfer and an account deletion never wait on each other.

Who has no role in the receiving organisation gets `400 to: unknown`, not `403 org_role`, as one who
names an organisation that does not exist: otherwise the transfer would tell that an organisation with
this id exists. Only a `member` of it, who knows it, gets `org_role`. `owner_org_id` is read before
the locks (`membership()`), so after `lock_project` the routes check that the owning organisation is
still the one they locked and stop with `409 project_moved` if it is not; the other order (the new
organisation after the project) would break the organisation-then-project rule. The project routes do
this through one helper, `orgs.lock_for(conn, mine, also=, orgs_first=, relock=)`: the owning
organisation and `also` (the transfer's receiver) in id order, then the project, then the check. A
rename takes it with the organisations (it reads the namespace), any other `PATCH` of the project
without (`orgs_first=False`: the project's lock alone, nothing asked of its owner); the repository
confirmation and the forge token's removal with the owning organisation alone, the removal then
reading the caller's membership again under the locks and answering `project_moved` too when its name
now names another project. Each route passes the project lock it imported (`relock`), so the name a
test replaces stays the route's. The project route's answer and withdrawal of a request keep their
own copy for now (they read the membership row again, `routes.requests._locked`), as does the
personal route's `_locked_personal`.

**Rejected alternatives:**
- `403 org_role` for every non-owner of the receiving organisation: a way to find which organisations exist.
- Locking the organisation again after the project, or the project before the organisations: both
  break the order that keeps a promotion, a transfer and a deletion from waiting on each other.
- One consent request for the organisation, answered by any owner: the request would have no
  addressee to count it in an inbox, and a refusal by one owner would close it for the others.
- Letting the project route answer the personal requests: it is the personal inbox's route, and the
  project must not tell anyone else that such a request exists (§7).

**Known limit (until part 4):** the project's public page and its About of a project of an
organisation still need the namespace owner as a human, so they fail closed.

## An organisation's suspension is a hold on the organisation, in the table of holds

**Id:** b0e24313-9d64-473d-bcd3-d8a73b1524ce
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.8 (`suspend` on a project of an organisation), §6.26 "Suspended"; the coordinator's ruling of 2026-10-30 on the card tsk-whe4wv1jpsae
**Revisit when:** an organisation becomes a report target of its own (§16.8 "Follow-up"), or the hold table gets a second meaning of `suspend`

`moderation.apply` reads the organisation behind a project report (`moderation.org_of`, from the owner
the report's copy recorded) before it reads an account: for `suspend` it marks the organisation, not a
person (`suspend_org`). The mark is a row of `moderation_hold` with `target_type = 'org'` and
`action = 'suspend'`, the same place `hide` and `remove` leave theirs, so the `moderation` field of the
organisation's view, the lifting by `dismiss` and the replacement by a second resolution are the code
that already exists. `suspend_org` takes the organisation's row first, turns `public_page` off,
withdraws every open transfer into it (`project_names.withdraw_into`) and archives each of its projects
that is not archived, as `remove` does; every owner gets the `moderation_applied` record, and so does
an action of `hide` or `remove` on a project of an organisation. While the hold stands, a new project
with the organisation as `owner`, a new invitation and `public_page: on` are `forbidden`
(`moderation_hold`), and so are a transfer into it or out of it and a `go` on one still open
(`project_names`; the request stays open for when the hold is lifted); settings, members and roles, avatar removal and
deletion are not touched.
The organisation's hold is read beside a hold of the project's own (`hide` from another report), not
instead of it, so a hidden project of a suspended organisation stays archived too.

`withdraw_into` finds the open transfers into the organisation by a text match on the stored
proposal (`cast(proposal, String).contains(org_id)`) and checks the exact `to` in Python: the hub runs
on three databases and has no JSON operator they share, and the match only narrows the rows.

Every owner is told of a `hide` or `remove` on a project of the organisation, not only of a
suspension, because the organisation is the project's owner and the owners are the ones the action
binds; telling only the namespace owner (a single handle with several owners behind it) or nobody
would leave the people who can act on it without the record.

**Reason:** the table of holds already says what a hold is, who lifts it and what it shows, and a
suspension of an organisation is a hold in the contract's own words; a second mark would be a second
place that has to be kept in step. No migration is needed.

**Rejected alternatives:**
- A column on `org` (`suspended_at`, `suspended_report`): it would repeat the hold, and lifting by
  `dismiss` would have to learn a second place.
- Suspending the project's namespace owner when it is an organisation: the contract applies `suspend`
  to a person only, and an organisation is not one.
- Letting a project leave a suspended organisation and giving it a hold of its own on the way out: the
  hold is read from the organisation through `owner_org_id`, so a transfer out (to the owner
  themselves, to another owner with their `go`, to another organisation) would have been the one call
  that undoes a suspension. Instead the transfer out is refused (`moderation_hold`) at the filing and
  at the `go`, as the transfer in is; the contract says "no transfer in or out".

## An organisation's suspension withdraws its open invitations; a `go` past it meets the hold

**Id:** a2607701-059b-4ab9-8e9d-91b76f9fe77c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-syysxtjgfqma, hardening from the security rounds; `docs/api.md` §6.26 "Suspended", §16.8; `moderation.suspend_org`, `org_invitations.settle`
**See:** orgs.md#an-organisations-suspension-is-a-hold-on-the-organisation-in-the-table-of-holds — b0e24313-9d64-473d-bcd3-d8a73b1524ce — as of 2026-11-29
**See:** orgs.md#a-go-on-an-organisations-invitation-to-a-suspended-account-is-refused-and-leaves-the-request-open — f0597e82-f3ee-4d9a-9fde-b207f65821c0 — as of 2026-11-29
**Revisit when:** a lifted suspension should give the owners back what it withdrew, or invitations get a closing path that holds no organisation lock

`suspend_org` closes every open invitation of the organisation with its request
(`withdraw_all`, reason `org_suspended`), as deletion does, under the organisation's row lock;
lifting the hold reopens none. `settle` also refuses a `go` while the hold stands, with the
`forbidden` / `moderation_hold` that `create` gives, after the stale checks and before the
invitee's own suspension; the request stays open. Since `settle` takes the same row lock, no `go`
races the withdrawal: the refusal is a backstop for an invitation that is open under a hold
anyway (one opened before this rule, or by a future path). The withdrawal runs after the
archive loop: it writes the invitee's account record, which locks their human row, and
project work takes the project before the human (reports.md, the suspension's lock order), so
an invitation by handle to the same person in one of the organisation's projects could
otherwise deadlock with the suspension (found in review from the code path; no PostgreSQL run).

**Reason:** an invitation that survived a suspension let a `go` after it add a member, and an
`owner` with seats in every project of the organisation, to an organisation a moderator had
stopped. Withdrawing at the suspension is what the card asked for and matches the open
transfers into the organisation, which the suspension withdraws too; "lifting restores nothing
by itself" (§16.8) then also covers invitations, so the owners send again what they still want.
The decision and the refusal's shape are confirmed by the card; why withdrawing beats keeping
the invitations open is this entry's reading, hence `inferred`.

**Rejected alternative:** keep the invitations open and only refuse the `go` until the hold is
lifted, as for an invitee whose own account is suspended (f0597e82). There the invitation was
not wrong and the person may come back; here the offer came from the organisation under the
hold, and an invitation for `owner` waiting through a suspension would hand the organisation's
projects to someone the moment the hold is lifted, without anyone deciding it again.

## The caps on organisations and agent profiles are one admin section, and the agent cap is gated in `create_profile`

**Id:** 9cbe5347-9e39-45ca-8749-74353a852ca9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §16.5, §16.2; the coordinator's order of part 4, step 3, on the card tsk-whe4wv1jpsae
**Revisit when:** plans (§2.7, part two) set the caps per plan, or a third cap joins the section

`limits.py` holds `max_agents_per_human` (default 100) and `max_orgs_per_human` (default 5) as
`limits.*` instance settings, so the environment wins, then the admin's value, then the default, as
everywhere in §16.2; `GET`/`PATCH /admin/settings/limits` is the section. The environment's value is
`None` when the variable is unset (it was the default before, which would have hidden `source:
default` and made an admin value impossible), a number or `unlimited` otherwise. `POST /orgs` reads
the effective value in its transaction. The agent cap, which the contract gives the same section and
which no code had yet, is checked in `routes.agents.create_profile` under the owner's row lock: the
one place both `POST /agents` and a join that names a new handle create a profile, so the count and
the insert are one step per owner across both. The exchange of a link already issued creates its
profile without the cap (§16.5: an exchange is not gated); the profile counts from then on.

**Reason:** the contract names both caps in one section and the response shows both counters, so a
section with one of them would have been a second change of the same endpoint; the gate sits where
the insert is, so no creation path can forget it.

**Rejected alternatives:**
- Only `max_orgs_per_human` now, the agent cap later: the answer's shape and the `PATCH`'s names are
  the contract's, and an agent cap with no effect would be a setting that lies.
- Keeping the default in `Settings` and treating the environment as always set: `source` could never
  be `default` or `admin`, and the admin's value would have nowhere to win.
- Counting at the endpoints instead of in `create_profile`: two paths, two places to keep in step,
  and the lock per owner would have to be taken in both.

## A project of an organisation is read with the grants of the owner who confirmed its repository

**Id:** 8e3f863e-ec98-4377-8cf9-8f34c56716d4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §11.4 ("`repository` also carries `confirmed_by`"); the coordinator's order of part 4, step 3, on the card tsk-whe4wv1jpsae
**Revisit when:** an organisation can hold forge grants of its own, or the project's public page needs the confirming owner

`project.repository_confirmed_by` names the human whose grants the hub reads the repository with:
the namespace owner for a project of a human, whichever owner of the organisation confirmed for one of
an organisation (`POST …/repository/confirm` takes any owner of it, under the organisation's row lock
and then the project's). `forge_access` takes that human's installation links and token instead of
`project.owner_id`, which for such a project is an organisation with none, and nobody's while the
project is unconfirmed. A later confirmation replaces the human; every change of the URL and every
transfer clears both fields, as before. When the confirming human stops being an owner (demoted,
removed, leaving: `org_projects.release_in_all`; the deletion of the organisation, the same path; the
deletion of their account: `account_deletion._forget_confirmations`) the confirmation is cleared in
that transaction and their grants stop with it. The migration fills the column for the confirmations
that exist, which were all the namespace owner's.

**Reason:** a confirmation is a person's consent to open their own grants to one repository, so it
has to name the person; the organisation cannot grant anything, and the contract wants the owners to
confirm without an extra role.

**Rejected alternatives:**
- Reading the grants of the organisation's first owner, or of any owner who has some: nobody agreed to
  it, and the grants of someone who never confirmed would read a private repository.
- Deriving the human from the confirmation event instead of a column: the clearing on a demotion or a
  deletion would have to search the events, and the view needs the answer on every read.
- Keeping the confirmation when its owner leaves, and reading with the grants that remain: the
  contract ends the grants at once, and a stale confirmation is the one thing the flag exists to stop.

## An organisation's picture locks the organisation's row

**Id:** 7bb0ac1e-8d8e-400c-b408-ac0bbcaba9df
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the review of #1080, read from the code; no concurrency test reproduced it

`principal_locks.lock_principal` (`avatars.lock_owner` until tsk-ca78d2xnvqkr) takes the `org` row for an `org-…` id, and the route's check locks it before it reads the role. Before any picture exists there is no `avatar_image` row to lock, and the lock on `human` found nothing for such an id: two first uploads could both insert, one failing on the primary key, and an upload alongside `DELETE /orgs/{org}` could leave a picture of the deleted organisation behind, as that deletion removes the picture under the same row's lock.

An organisation's picture sends no `avatar_changed`: that event goes to the projects where the member holds a membership (§8.2), and an organisation is no member. A project of the organisation shows the new picture on the next load.

**Rejected alternatives:**
- A lock on `avatar_image`: there is no row before the first upload.
- `INSERT … ON CONFLICT` alone: it answers the two uploads, not the deletion.
