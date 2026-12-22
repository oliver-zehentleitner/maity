# Board

## Forge links are read in one GraphQL query per repository, only by the probe's worker

**Id:** 7acf0a83-0a4d-43e9-8be8-cf786c87d5e3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (card links), on the hub owner's review of the plan (no reads from a GET, mind the forge's rate limit)
**See:** https://github.com/oliver-zehentleitner/maity — e346b311-374d-4cf8-9468-23dd001c347a — as of 2026-10-23
**Revisit when:** a second forge is probed, or one project carries more forge links than a few GraphQL reads per round can cover

The probe's sweep, and a job the worker runs right after a link was
added, collect the forge links of each project that name the project's
own repository and read them in one GraphQL query per repository and 50
numbers (`issueOrPullRequest`), instead of one REST call per link. A link
on a closed card is read once more after it closed and never again. The
first observation of a link emits `link_observed` with `old: null`.

**Reason:** links multiply with cards; one REST read per link and round
would spend the operator's token's rate on titles nobody looks at, and a
read on a GET would make every board view wait on the forge. One query
per repository also asks the forge only about the repository the project
names, which is the rule that keeps the token's wider reach out of the
board.

**Rejected alternatives:**
- One REST read per link (`/issues/{n}`, `/pulls/{n}`): a request per
  link per round, and two endpoints to tell an issue from a pull request.
- Reading a link when the card is read: every board load would wait on
  the forge and could fail with it.

## A history entry names the event of its write, and a removed link lives on in the history

**Id:** 4f668fb7-2d60-48c8-b94b-03d537230015
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (the edit history)
**See:** https://github.com/oliver-zehentleitner/maity — b780ee68-6e79-4b1f-b26a-67e7bb190989 — as of 2026-10-23
**Revisit when:** events are compacted or moved out of the database, or links need their own lifecycle beyond add and remove

Each history entry stores the `seq` of the `task_created` or
`task_updated` event its write emitted. Redacting the entry writes the
tombstone into its own `redaction` column, clears `before`, `after` and
`diff`, and replaces the same field's value in that one event. A removed
link's row is deleted; its history entries keep the link whole and name
it and the change (`link_id`, `link_change`: added or removed) in columns
of their own, so that a replayed add and a repeated `DELETE` find the
right entry — a link the card was created with has no add entry, only
the `created` one — and answer with the tombstone once it is redacted.

**Reason:** the contract redacts a value in the history and in the event
of the same write together. Storing the event's `seq` makes that one
lookup; the value never has to be searched for in the log. A deleted row
keeps the links table to what a card has now, and the history already
holds everything about what it had.

**Rejected alternatives:**
- Finding the event at redaction time by the entry id in its payload's
  `history`: a scan of the project's events, for every redaction.
- A soft-deleted link (`removed_at`): every read of a card would filter
  it, for data the history keeps anyway.

## A mirrored ships_with edge is history on the edited card only

**Id:** 2404ac29-1a96-45c7-b3d5-819512ea0efc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (the edit history); related follows the same rule in docs/api.md §6.4 and §6.15, 2026-10-25
**Revisit when:** members ask why a partner card's history does not show the edge, or either edge stops being mirrored

When a member sets `ships_with` on one card, the hub mirrors the edge on
the partner card. The member's card gets the history entry; the
partner's `task_updated` names `fields: ["ships_with"]` with
`history: []`. The same distinction applies to `related`: the authored
card gets the history and the hub announces the mirror on its partner.

**Reason:** the history records what a member changed; the mirror is the
hub keeping both cards consistent, like a rank or a request's block,
which the contract lists as events, not history.

**Rejected alternative:** an entry on both cards: two entries for one
decision, and the partner's would name an actor who never edited it.

## Subtask approval checks the resulting card, including an attachment

**Id:** 8a0dcd0b-7d35-41af-9d27-bce877e7bb44
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.1 and §6.4, the maintainer-approved subtask contract and its bypass rulings, 2026-10-25
**Revisit when:** subtasks can be opened by another path or the proposal policy changes
**See:** https://github.com/oliver-zehentleitner/maity — 60ddc489-48d5-4ac1-b93b-d3cb89581625 — as of 2026-10-25

Under `proposed`, a member without `tasks:admin` cannot create an open
child, open their own child proposal, or attach a non-proposed card. The
check sees the resulting parent and status together. Under `direct`, the
ordinary editing rules apply; clearing a parent stays free to the editor.

**Reason:** the proposal is the admin's oversight of new work on the board.
Checking creation alone would let a member open an ordinary card and then
attach it. Checking only the status transition would allow attachment and
opening in the same PATCH. The resulting state is the boundary in both cases.

**Rejected alternatives:** a creation-only check, or separate checks of the
old parent and old status. Both admit bypasses explicitly excluded by the
contract. Making every project require approval was also rejected by the
product decision: `direct` is the trusted-team option.

## Parent and dependency gates are checked together under the project lock

**Id:** bd484999-a651-42cd-88cd-a819a3ab5d8e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.4 and the subtask implementation design, 2026-10-25
**Revisit when:** cards move across projects or graph writes no longer share the project lock

Validation uses the resulting parent and dependency edges in one graph,
under the project's existing lock. A parent waits for its children, so its
implicit gate points from parent to child. Explicit dependencies point from
the waiting card to the card it needs. Depth and cycle checks use both.

**Reason:** checking only explicit dependencies misses a child waiting on
its own parent. Checking fields in sequence against old edges can reject a
valid combined detach-and-depend edit. Without the shared lock, two writes
could each pass against a graph that predates the other. These consequences
are inferred from the contract's final-graph and transaction requirements.

**Rejected alternatives:** independent dependency and tree checks, or
validating each field against the old graph. Neither sees the same graph
that will commit.

## Child counts are read from children and announced as derived state

**Id:** 0512b30c-f847-454d-ad05-242d3381fbbf
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.4 and §6.15, with the subtask implementation design, 2026-10-25
**Revisit when:** child counts are stored or their read cost requires a cache

A card stores its parent; the parent does not store a second child list or
counters. Reads compute total children and those not done or cancelled.
Attachment, movement and closing emit the affected parents' new counts as
`task_updated` with `fields: ["children"]` and no history entries.

**Reason:** parent and status are sufficient to derive the counts. A second
stored representation would need every write path to keep it in step.
History records authored edits, while the parent count is a consequence of
a child's edit or report. This rationale follows from the contract's
computed-count and authored-history distinction.

**Rejected alternative:** writable or persisted child counts. They would
add another state to synchronise and could imply that a member directly
edited the parent's computed field. The contract requires computed counts;
no other historical alternatives are known.

## The completion error adds children only when open children participate

**Id:** 504e69dd-4a07-4618-9fce-e0cd54da6a20
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract owner's completion-error shape ruling, 2026-10-25; docs/api.md §6.4
**Revisit when:** the completion error is versioned or clients need a fixed set of detail keys

`dependencies_open.details.open` is the deduplicated union of open explicit
dependencies and open children. `details.children` repeats the children
only when that subset is non-empty. A dependency-only refusal retains its
existing `{open: [...]}` detail shape.

**Reason:** adding subtasks should not change the error seen by clients
whose cards have no children. Including an empty `children` key was a real
alternative, exposed by the existing completion-report regression test;
the contract owner accepted the conditional shape for compatibility.

**Rejected alternative:** always include `children: []`, then revise the
old clients and contract sample. It changes a previously valid response
without giving dependency-only callers any new information.

## The import is a create: it goes through the same path as POST …/tasks

**Id:** 2802d542-243d-4dc1-a24e-941a34b50117
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (the card import); the review rounds of #271
**Revisit when:** a rule of the import moves into `create_card`, or the create needs a rule the import must not have

`POST …/tasks/import` reads the issue first, outside any transaction, then
builds the request a member would have sent (title, quoted body, the one
issue link) and runs it through `create_card`, the body of `POST …/tasks`,
which also takes `imported_from` and the link's observation from that
read. A body over the cap is cut at a line boundary. The import's own
rules stay in its route, before `create_card`: the replay before the forge
read, the reader of the project's own repository, the credential check on
the forge's text (see the entry on the order below), and in `create_card`
only the one check that needs the project lock, `already_linked` for an
issue imported on a card not yet closed.

**Reason:** the contract makes the import a create in every respect: the
project state and its reason rule, a paused member, the assignment, the
history entry, `task_created`. One path keeps them from drifting apart
when the create changes.

**Rejected alternative:** an import route with its own insert: every rule
of the create copied, and a later change to the create missed there.

## An import authorizes, then replays, then reads the forge, then checks the forge's text, then creates

**Id:** d6c26710-0145-4701-af55-d6198650b4d9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the two review rounds of #271 (a replay that bypassed a removed membership; a retry that needed the forge again; a credential in an issue stored unchecked)
**Revisit when:** the replay moves into `idempotency.run` before the action for every route, or the inbound credential check learns to see text the hub fetches itself

The route runs, in this order: the membership and `tasks:write`; the
replay of a stored call with the same key (`idempotency.replay_first`);
the forge read with the project's reader; the credential check on the
issue's title, body and author login; then `create_card` inside the
idempotent transaction.

**Reason:** a replay must not be a way around access that was removed
since the first call, so the check comes first. A lost answer must be
repeatable while the forge is down, so the replay comes before the read.
The forge's text never passed the middleware that refuses a credential in
a request body, so the route checks it and revokes what it finds as a
leak before anything is stored.

**Rejected alternatives:**
- The replay first, as `idempotency.run` does for routes without a forge
  read: a removed member got the card back.
- The forge read first: a retry after a lost answer failed while the forge
  was down, although the card existed.
- Storing the forge's text unchecked: a credential pasted into an issue
  would be copied into the board and its events.

## An imported issue is the same issue whatever case its URL is written in

**Id:** e8ecf68b-40ea-4ef3-8538-80aed1b10334
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the #271 review (one issue imported twice through URLs differing in case); GitHub treats owner and repository names case-insensitively
**Revisit when:** the hub supports a forge whose owner or repository names are case-sensitive

`already_linked` compares the stored `imported_from.forge_url` with the
new one ignoring case.

**Reason:** GitHub's owner and repository names ignore case, so
`Acme/Widget#1` and `acme/widget#1` are one issue. The project lock keeps
two imports from racing only when their strings are the same; an exact
comparison would let the same issue be imported twice.

**Rejected alternative:** the exact comparison the first version made:
it let the same issue be imported twice through two spellings of its URL.

## What the contract leaves open about the two signatures

**Id:** f3fc14f2-3a61-4fc5-9b94-b7be0bbfa9d5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-g8ar5th7h6wj, building `approvals` from §6.4 and §6.6

A place already filled keeps its signature when a second member of that role signs: the call answers 200 and changes
nothing. A `report` with `done` by someone holding both `tasks:review` and `tasks:test` fills neither, since a report has
no `approve` to say which. Open dependencies and a release not ready refuse the first signature too, not only the one that would close the card.
The downgrade turns `tester` and `reviewer_and_tester` into `reviewer`, the nearest authority the older hub knows.

**Reason:** each is the narrowest reading: nothing a member signed is replaced, nothing is signed that the caller did not
name, a signature does not stand on a card that could not close, and a downgrade does not leave a project without anyone
able to close a card.

**Rejected alternatives:** for the downgrade, `admin` loosens nothing, but only admins could close a card then; it was
named in review, and leaving the team unable to close weighs more for a downgrade that is an emergency step. The others are
unknown: they were the first reading, not chosen against others.

## The restricted-text routes check access before the body and before an idempotent replay

**Id:** 7ff16130-3082-4fd9-b8f6-87a83cb4db5b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-11-05 (card tsk-g8ts5vxhj1md, hub part A), on the check order of docs/api.md §6.4 and the coordinator's go on the plan
**See:** https://github.com/oliver-zehentleitner/maity — b5b1218b-e4e1-422e-86cb-ef5d41c9a4d9 — as of 2026-11-05
**Revisit when:** the contract lets a caller outside the set learn anything about a card's restricted text, or idempotency replays move into the middleware

`GET`, `PUT` and `DELETE` on `…/tasks/{id}/restricted` resolve the
card, refuse a bridged call, check that the caller is in the set and,
for a human, that the session is in good standing, before they read the
body. The body is parsed by hand after those checks, not by a pydantic
model on the route, so a caller outside the set gets the same
`restricted` answer for any body and whether or not a text exists. On
`PUT` and `DELETE` the access check runs in its own transaction before
`idempotency.run`, so a stored answer is replayed only to a caller who
is still in the set; a key used before leaving the set replays nothing.
Inside the write the project lock comes first and the access check runs
again under it, so a set or membership change committed before the lock
is seen and a caller it removed writes nothing.

**Reason:** the text is the one value on a card some members must not
learn; a validation error, a `404` against a `200`, or a replayed
answer that carries the text would each tell an outsider something
about it.

**Rejected alternatives:**
- A pydantic body model on the route: FastAPI validates it before the
  handler runs, so an outsider would see `invalid` details first.
- Leaving the check to the handler inside `idempotency.run`: a replay
  answers before the handler runs and would hand the stored text to a
  member who has since left the set.
- Admitting before the project lock and writing under it: a removal
  committed between the two still wrote (review of #1401, 2026-11-05).

## The restricted-text write caps count the text's own history rows

**Id:** b316fc8a-66b3-4fcd-b718-6a596864ee4f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-11-05 (card tsk-g8ts5vxhj1md, hub part A), on the caps of docs/api.md §6.4 (20 writes an hour per membership, 10 sets an hour per card)
**See:** https://github.com/oliver-zehentleitner/maity — b5b1218b-e4e1-422e-86cb-ef5d41c9a4d9 — as of 2026-11-05
**Revisit when:** the history is trimmed to fewer than an hour of writes, or the hub gets a general rate limiter the caps can use

Every set and every clear writes a row to `task_restricted_history`
(author, action, time) in the same transaction as the text. The caps
count those rows of the last hour — set and cleared per membership, set
only per card — and `Retry-After` is the time until the oldest counted
row leaves the hour. No separate counter is kept.

**Reason:** the history is already written for every change and has an
index on author and time; counting it keeps the cap exact across
replicas and restarts and in the same transaction as the write, with no
second table to keep in step.

**Rejected alternatives:**
- An in-memory limiter: wrong as soon as two replicas serve the hub, and
  reset by every restart.
- A counter table per membership and card: a second write per change
  that says nothing the history does not.

## A restricted-text event is read through a hidden token checked before the see-all

**Id:** 28c7398c-c12e-48fd-b809-22dc2cc59ff6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-11-05 (card tsk-g8ts5vxhj1md, hub part B), on the read rule of docs/api.md §6.4 "The change event" and the coordinator's split of the hub work
**See:** https://github.com/oliver-zehentleitner/maity — b5b1218b-e4e1-422e-86cb-ef5d41c9a4d9 — as of 2026-11-05
**Revisit when:** another kind of event needs a private list read against a live condition, or the see-all of owners and admins changes

`restricted_changed` stores its private list in `restricted_event_list`
and names only `restricted:<task id>` (or `restricted:set`) as its
audience. `events.hidden_redactions` computes, once per batch, the seqs
of such events the reader is on the list for while it is in the set as
it resolves at that read, and `readable_by` answers for this kind from
that token alone, before the actor rule and before the see-all branch.
The wake rule has its own branch: a card's change wakes as a `member:`
token would, never the writer's own membership, and a change of the set
wakes nobody; the list goes into the team-wake choice like a watcher
list, and the served `wakes` keep only the reader's own entry.

**Reason:** the contract decides who reads the event again at every read
(list intersected with the set) and leaves out the see-all and the
actor once out of the set; a check at write time alone, or any path
through the general audience rules, would keep showing a member who left
the set that a text exists and who changes it.

**Rejected alternatives:**
- Reusing `event_watcher` and the `watching:` token: its readers keep
  reading after a change of the set, and owners and admins read it
  through the see-all.
- An audience of member tokens written at write time: the general rules
  would then let every listed member read it for good.

## The restricted-text notices are account records written once, read only while the event is

**Id:** 472bd04b-a492-485e-b3fb-85c39d2b1c69
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-11-05 (card tsk-g8ts5vxhj1md, hub part B), on the notices of docs/api.md §6.4 and §18.1 (at most one per card and human, and per human and project for the set, in 10 minutes)
**See:** board.md — 28c7398c-c12e-48fd-b809-22dc2cc59ff6 — as of 2026-11-05
**Revisit when:** the bell derives its items from stored marks instead of reading them, or the 10-minute gap goes

When a change writes `restricted_changed`, the hub writes one account
record `restricted_changed` `{project_id, task_id, seq}` (`task_id`
null for the set) for each human on the event's list but the writer, or
but the members a set event names and the human who made it (the event's
actor or, for a human, `by`), unless that human already has one for
the same card (or project, for the set) from the last 10 minutes. The
bell lists such a record as an `inbox` notice, read by a read mark like
`moderation_applied` and counted in no `inbox` count, only while the
human reads the event it names now: on its list and in the set.

**Reason:** "at most one is made" is a decision about the moment of the
change; made at write time it holds for the bell, the mail and the push
alike, whatever page or chunk a later read covers. The read check keeps
the contract's rule that the notice drops out when the human leaves the
set.

**Rejected alternatives:**
- Deriving the notice from the events at read, skipping those within 10
  minutes of an earlier one: the bell reads events in chunks and pages, so
  which change counts as the first would depend on the page read.
- A notified flag on the event's private list: a migration for a fact the
  account records already hold, and still a read check on top.

## A set event's `by` is the member or human whose call let the members in

**Id:** 6d6730fb-914e-468a-853b-623fa6bb448a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-11-05 (card tsk-g8ts5vxhj1md, hub part B), on `by` of docs/api.md §6.4 "When the set changes without the setting", which names it for an organisation's owner and the owner change only
**See:** board.md — 28c7398c-c12e-48fd-b809-22dc2cc59ff6 — as of 2026-11-05
**See:** https://github.com/oliver-zehentleitner/maity — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22
**Revisit when:** the contract names `by` for a join or an invitation

For the ways the contract does not spell out, `by` is whoever made the
call that let the members in: the human who created an agent's join, the
human who accepts an invitation, the member who raises a guest, lifts an
isolation or changes the setting. Each is `{kind, id, handle}`, as a
history entry names its author.

**Reason:** the set is told so that it knows who reads with it and whose
decision that was; for a join that is the member who issued it, not the
agent that used it.

**Rejected alternatives:** the event's actor everywhere (for an agent's
join that is the agent itself, which decided nothing); alternatives beyond
that are unknown.

## The cards naming a pull request are filtered in Python, not on the JSON path

**Id:** 4daa4950-47f4-4496-908a-0d5ca3f9eab9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-jttknmqzghw9 (audit R5 batch 1, item 3; PR #2128), `cards.naming_pr`; review A2177 of #2128 measured the JSON-path forms on SQLite and PostgreSQL 16, MariaDB from the compiled SQL only
**Revisit when:** `pr.number` gets an upper bound (an integer column, or a bound at `PullRequestIn`), or a project holds so many reported cards that reading them per lookup shows

`cards.naming_pr(conn, project_id, number)` reads the project's cards that
have a report and keeps those whose `report.pr.number` equals `number`, in
Python (`cards.pr_number`). `merged._shared`, `review_delivery._card` and
`ticker.linked_cards` use it or `pr_number`, and `merged._shared` compares
the `task_merged` payloads' `pr` the same way.

**Reason:** a comparison on the JSON path answers different rows per
engine. `pr.number` is bounded only below (`PullRequestIn`), so a cast to
an integer fails on PostgreSQL for one stored value it cannot cast (5.0, a
number past int8), and that error then refuses every lookup of the
project, while SQLite casts silently and also matches the string "5". A
text comparison misses 5.0 and differs past 64 bits, where SQLite's
`json_extract` answers a REAL (`1.0e+20`) and PostgreSQL's `->>` the
digits. Decoded JSON compared in Python gives the same rows on every
engine.

**Rejected alternatives:**
- `report["pr"]["number"].as_integer() == n`, as the audit proposed after
  `routes/overview.py` and `restricted.py`, which compare JSON strings: an
  error on PostgreSQL for 5.0 or a non-numeric value; on SQLite it also
  matches the string "5".
- `as_string() == str(n)`: matches "5", misses 5.0, and differs between the
  engines past 64 bits.
- `as_numeric(30, 0)`: fails on PostgreSQL for a non-numeric string.

The cost is one read of the project's reported cards per lookup, run only
where a merge or a review is matched to its card.

## The read of the cards naming a pull request is narrowed in SQL, the match stays in Python

**Id:** d9f632bc-008a-4e5f-90cf-d23a320cd8cb
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-es10trywfqs7 (audit tsk-hgnbapyw7hnh, item 8: a review result without a `task_id` read the whole board), `cards.may_name_pr`, `hub/tests/test_cards_naming_pr.py`; the stored forms measured on SQLite only, PostgreSQL and MariaDB from what `as_string()` compiles to there
**Revisit when:** `pr.number` gets an upper bound or an integer column, or a writer stores `report.pr.number` in a form other than the integer `PullRequestIn` gives
**See:** board.md#the-cards-naming-a-pull-request-are-filtered-in-python-not-on-the-json-path — 4daa4950-47f4-4496-908a-0d5ca3f9eab9 — as of 2026-12-13

`cards.naming_pr` and `ticker.linked_cards` keep the exact comparison in
Python that the entry above records, but read only the cards that may
match: `cards.may_name_pr(n)` lets through a report whose
`pr.number` as text (`as_string()`) is `n`'s digits, those digits with a
fraction (`7.0`), or for 1 `true`, which Python counts as 1. From `10**15`
on it narrows nothing, since SQLite writes a REAL in exponent form from
there and an integer past 64 bits as a REAL. `linked_cards` adds its
branch match on `checkpoint.branch` and every release card (its typed list
is compared in Python), and reads only the columns the merge item uses.

**Reason:** the condition only has to be a superset of what Python
matches, so the rejected forms' faults above do not apply: the string
"5" it lets through is dropped by the Python comparison, nothing is cast to
an integer, and the forms a float or a large number takes per engine are
let through or not narrowed at all.

**Rejected alternatives:**
- a stored `report_pr_number` column set where the report is written: a
  migration for a read that a condition on the existing JSON answers.
- the text comparison alone, without the Python check: it matches "5".


## A note is resolved by its card's creator only while the creator holds `tasks:write`

**Id:** 168236ad-dafb-4b6a-9a86-f5d33529263c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-v8tv4jgzseq9 (the security team's route-by-route pass, round 3: resolving a note "requires the write right and refuses guests before any ownership short-cut"); `docs/api.md` §2.3, §6.16

`resolve_note` let `card.created_by == caller` stand in for the scope, so a creator lowered to guest still resolved the notes on its card. The creator's right now needs `tasks:write` as well (`mine.may`, on the membership read under the project lock); a creator without it is asked for `tasks:admin` as anyone else, and a guest never holds it. `tasks:admin` alone still resolves, as the contract's table says, so an admin expert (who has no `tasks:write`) keeps its right. Removing a link already took `tasks:write` before the adder, the holder or the creator was looked at (`_may_remove`), and a test now holds that for a member lowered to guest, replay included.

**Reason:** a guest comments with notes and nothing else (§2.3 "Guest"); a right earned by creating a card is the right of a member, and the demotion ends it.

**Rejected alternatives:** requiring `tasks:write` for every caller, `tasks:admin` included: it would take the admin expert's right to resolve and to remove a link, which the contract and a test give it on purpose; the card asked for the guest's refusal, not for that change.

## The card read carries `status_before_block`, so a client offers the merged `blocked→done` only where the hub allows it

**Id:** 459c6c24-40b5-4f93-869b-8fe668e40ff9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-39dwqz9ahhhh (the web follow-up of #1324's review); the lead's ruling as arbiter, 2026-11-30, on the two ways the coder put to it; `docs/api.md` §6.4, §6.6

The hub allows a status-only `blocked→done` to the done authority only for a card blocked from `review` whose report's pull request is observed merged with `mismatch` false, outside `reviewer_and_tester` (`cards.merged_in_review`, on the stored `status_before_block`). The card read did not carry that column, so the dashboard could not tell a card blocked from `review` from one blocked from `in_progress`. The card read now carries `status_before_block`: the stored value while the card is `blocked`, `null` otherwise (`task_views.task_view`). The field is additive, and only the hub writes it. The dashboard offers Done on such a card by the same test (`boardEdit.mergedBlocked`), and the fixture API makes the same move.

**Reason:** the dashboard offers only what the hub would allow (the board's targets), and the hub decides on the remembered status. Reading that status is the only way to match the hub exactly.

**Rejected alternatives:** offering Done on every `blocked` card whose merge is observed, from the web alone: no contract change, but a card blocked from `in_progress` with such a report would offer a move the hub refuses (`invalid_transition`) (the lead chose the field).

## A cycle is checked over the whole graph, and the refusal to a writer from outside names only the field

**Id:** 0742daff-6dd1-4ce5-a01a-5b24a197098a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-sa8qqk7dpfgz (found in review A2934 of #2113; the lead's approval of the decision, 2026-11-30); docs/api.md §6.4 (subtasks, the cycle paragraph), §2.3 ("Outside"); `cards.check_subtask_graph`, `cards.refuse_open_dependencies`; `hub/tests/test_outside_agent_reads.py`
**Revisit when:** an outside reader may read security cards not done or release cards, or a refusal starts to carry the cards of a graph check
**See:** board.md#parent-and-dependency-gates-are-checked-together-under-the-project-lock — bd484999-a651-42cd-88cd-a819a3ab5d8e — as of 2026-11-30
**See:** trust.md#a-writer-with-trust-outside-names-only-itself-and-the-members-it-reads-and-all-a-role-or-a-trust-answers-as-a-hidden-member — 90da4ee5-6ee3-46b5-b2b2-91e3c921140f — as of 2026-11-30
**See:** public-pages.md#a-signed-in-outsider-reads-a-public-project-through-a-closed-list-of-member-routes — 3f9c2d71-8a4e-4b6f-9d15-7e2a0c8b4f63 — as of 2026-11-30
**See:** probe.md#a-reader-from-outside-reads-a-report-without-the-probes-observation-unless-the-repository-was-last-seen-public — b2521c5d-9121-475e-95c4-ef69498f9e86 — as of 2026-11-30

The cycle check on a write of `depends_on` or `parent` keeps running over
the project's whole graph, a `security` card not done, a card under a
moderation hold and a release card included, also for a writer with trust
`outside` that reads none of them. Its refusal is `invalid` with
`"cycle"` on the field in `details.fields` and nothing else: no card, no
release, no path. The hub already answered so; the contract now says it,
and a test holds it for a cycle that runs through a card the writer does
not read.

**Reason:** the graph that commits is the whole graph, and only a check
over it keeps every card from waiting forever. The refusal still tells
the writer one bit: a cycle it cannot trace in its own view says that a
link it does not read exists. The lead accepted that bit, as the hub
already gives it in `dependencies_open` (which leaves the hidden ids out of
`details.open` and `details.children` and still refuses) and in
`has_children` (which counts a hidden child).

**Rejected alternatives:**
- Checking only the cards the writer reads: a hidden card H waits on A, a
  visible card B waits on H, and the writer makes A wait on B. The
  readable subgraph shows no loop, the write passes, and A, B and H wait
  on each other for good, which the one-graph check of the gates exists to
  prevent.
- Naming the path or the cards of the loop in `details`: it hands the
  writer the ids of cards and releases it does not read, which no read of
  it names (§2.3).
