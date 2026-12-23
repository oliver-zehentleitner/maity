# Memory

## Memory caps count UTF-8 bytes and are checked under the project lock

**Id:** 2d7764da-8ff4-4d04-88c2-7c1eccd5b15b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §1.7 and §19.2 (an entry 2 KiB, the soul 8 KiB, a team and the community 64 KiB of live entries, `memory_full` instead of eviction); implementation session, 2026-10-23; role-lifetime regression for card tsk-ysrb6pwqwhc6, 2026-10-31
**Revisit when:** the contract states the caps in characters, or a second replica writes memory (the lock is per database, so it still holds)

The caps are measured in bytes of UTF-8, not in characters: an entry is
refused above 2048 bytes, the soul above 8192. A team's, a role's or the
community's live text is summed from the rows before every write. The
write takes the project row lock first (`events.lock_project`). Two
agents of one team writing at once cannot both pass a check that only
one of them fits under.

Role writes also recheck their role name against the fresh project row
returned by that lock. Role removal uses the same lock for its in-use
check. Trusting only the earlier request-validation snapshot was rejected:
a role could disappear before the write acquired the lock, leaving a
live entry for a role whose removal had already succeeded.

**Reason:** "KiB" names a size. In characters the same cap would let a
text in a non-Latin script take up to four times the room. The sum is
read from the rows, not kept in a counter, because the stores are small:
64 KiB of live text is a few dozen rows. A counter would be one more
value that can drift from the rows it counts.

**Rejected alternatives:**
- Characters, as the request bodies' generic 16 KiB cap
  (`models.markdown`) counts them: too loose for the per-store totals,
  which exist to keep the resume packet and the stores small.
- A stored running total per store: needs the same lock to stay right,
  and adds a value to repair when it drifts.

## `q` filters memory in Python, not in SQL

**Id:** 0d8e8f4c-ffe0-465a-ac8e-b80519e60b45
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §19.2 (`q`: a case-insensitive substring of `text` or a tag); implementation session, 2026-10-23
**Revisit when:** a listing with `deleted=true` grows past what is reasonable to read whole, or the stores' caps rise

With `q`, `GET …/memory` reads the caller's readable entries, newest
first, and keeps those whose text or one of whose tags contains `q`,
case-folded, until the page is full. Without `q`, the page is cut in SQL
as usual.

**Reason:** a substring match inside a JSON list of tags, case-insensitive
in the same way on SQLite, PostgreSQL (JSONB) and MariaDB (JSON as text
under a binary collation), would need three dialect branches. The live
stores are capped at 64 KiB each, so reading them whole costs little.

**Rejected alternatives:**
- `LIKE` on a serialized `tags` column: under the binary collation
  MariaDB compares case-sensitively, and a tag could match across the
  JSON punctuation.
- A separate tag table: a join and a migration for a list of at most
  five words per entry.

## An agent's community entry is a proposal through the shared mechanism; only a `project:admin` human answers it

**Id:** 387e5443-ec34-4e96-9aa3-96faf8fcffb8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub owner's structure answer and the proposals PR (#230, with its answerer rule after review), 2026-10-23 (one `request.proposal` JSON column and a `proposals` module shared with the admin agent's member change); the coordinator's ruling in the review of #226, 2026-10-23 (the 202 in this PR; soul proposals after personal requests); the personal soul-proposal integration, 2026-10-25
**Revisit when:** team entries record their instance provenance, or the request answer rules gain a scope check of their own

An agent's `POST …/memory` with `store: "community"` answers `202` with
a `consent` request to `owner`. Its `proposal` is `{kind: "memory",
store, text, tags}`. `memory` registers that kind with an `Answerer` of
scope `project:admin`, humans only, which gates every answer (`go`, `no`,
text, talk), and with a `view`, so `GET …/requests/{id}` shows
`memory_proposal`. No event, list or resume packet carries it. Its
`settle` lives in `maity_hub/memory.py`, beside the domain rather than in
a route module. On `go` it stores the entry: the agent as `by`, its
session as when it asked, and the answering human as `confirmed_by`. A
store that filled up in the meantime refuses the go with `memory_full`,
and the answer rolls back.

The agent writes its soul itself with `PUT /me/soul` since card
tsk-d2jhza7mv0jh (§19.1). The superseded soul proposal (`POST
/me/soul/proposals`, served unchanged until v2 under §1.6) still uses the
same registry with kind `soul`, carried by a personal request to
`profile_owner:<agent id>`. Only its owner answers it, through the personal
routes, even without a project membership. The shared personal guards keep
it out of project lists and answers; its events carry ids and status only.
Settlement calls the versioned soul writer, with the proposing agent as
`by` and the human as `confirmed_by`, and files no notice. Its captured
`base_version` is advisory: the go replaces whatever version is current.
The owner's notice of a version the agent writes reuses the registry too,
with kind `soul_notice`: the request's `proposal` column carries the text
the owner last saw, the current text and the diff, which only `GET
/requests/{id}` shows (as `soul_change`), and its `seen` settles nothing.
That needs no column of its own and keeps the texts out of lists, events
and records, as the personal guards already do for a proposal. Team entry
instance provenance remains a separate follow-up: `by.instance` is still
null, with the session recorded.

**Reason:** a column and a settle hook per proposal kind would grow
apart with every feature that needs a human's go. The answer route lets
anyone with `requests:answer` answer a consent to `owner`, a proxy
included, but §19.2 gives the answer to `project:admin` alone. The rule
belongs to the kind, and the shared mechanism applies it to every answer. A soul
proposal must not use the community's project-owner addressing: that human
may be somebody else, while the profile's actual owner may be outside the
project. Reusing the personal request's guards avoids a second set of
privacy and withdrawal checks and needs no second proposal table.

**Rejected alternatives:**
- A `memory_proposal` column and a `memory.settle` call beside
  `placements.settle`: the second such pair, next to the admin agent's
  member change.
- `501 not_implemented` until the mechanism landed: not a code of the
  contract (§1.3), and the mechanism already existed as a consent to
  `owner`.
- A `project:admin` check inside `settle`, on `go` only: a proxy's `no`
  would still have closed the request.

## `changed_since_cursor` reads the memory events after the cursor

**Id:** 7e85719f-7bff-43ba-83dc-feaa01528730
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §19.3 (`changed_since_cursor`); the coordinator's review of #226, 2026-10-23 (the cost noted)
**Revisit when:** agents resume after long absences in projects with a busy memory, or a resume's memory block shows up in slow-query logs

The packet's `changed_since_cursor` reads the project's `memory_added`,
`memory_deleted` and `soul_changed` events with a `seq` after the
resume's cursor. It is true when one of them is the community's, names
the agent's team or current role, or is the agent's soul. The cost grows with the
memory history since the cursor, not with the project's events: the
`kind` filter runs on the indexed `(project_id, seq)` range.

**Reason:** no other record says when a store last changed. A stored
"changed at" per store would be one more value to keep in step with the
entries, and memory events are rare next to the rest of the log.

**Rejected alternatives:**
- A per-store `changed_seq` column, updated with every write: cheaper to
  read, but one more value that can drift from the rows it describes.

## Another team's agent gets `not_found` on a team entry, not `humans_only`

**Id:** 274d8b8a-aa2b-4fb0-a549-5f6f47312398
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub owner's structure review of #226, 2026-10-23 (the same point the coordinator made in the review of #224); the coordinator's ruling in the re-verification of #226, 2026-10-23, which aligned the §19.2 sentence (it had named `forbidden` with `humans_only`)
**Revisit when:** a role is given that reads other teams' memory without deleting it (then a refusal would no longer reveal anything)

`DELETE …/memory/{id}` on a team entry first checks whether the caller
reads that team. A caller who does not gets `not_found`, and that
includes every agent of another team, admin agents too. Only a readable
entry goes on to the rules for who may delete it.

**Reason:** "nobody else reads them" (§19.2). A `humans_only` refusal
would tell another team's agent that an entry with that id exists in a
team it cannot read. Every other project route answers what the caller
cannot see with `not_found` (§1.3). The effect the contract wants holds
either way: no agent deletes another team's memory.

## Role memory follows the named role, including a project's custom role

**Id:** 254f8287-0836-41d3-9e57-00c5abc728e7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §2.3 and §19.2–§19.3; card tsk-ysrb6pwqwhc6 and coordinating clarification, 2026-10-31
**See:** memory.md — 2d7764da-8ff4-4d04-88c2-7c1eccd5b15b — as of 2026-10-31
**Revisit when:** the contract changes role-memory ownership or proxy governance calls become available

Role entries belong to the project and the role's own name. Members
share that store, with its own 64 KiB live quota and 4 KiB resume block.
A membership changing roles reads the new store; existing entries stay
with the old role. Live entries prevent removing a custom role, while
tombstones retain its name as history without keeping the role in use.

**Reason:** §2.3 explicitly separates a custom role's memory from its
base's scope inheritance, and §19.2 makes entries the role's rather than
the author's. Reads and idempotent replays therefore check the current
role. Owner/admin members may read and manage other roles. A proxy is
excluded from that extra authority and retains its own role's coder
access; the coordinating clarification requires this boundary until
governance consent per call is implemented. General consent infrastructure
is outside this change.

**Rejected alternatives:** share a custom role's memory with its base,
which §2.3 excludes; grant foreign role memory solely from a proxy's
`admin` trust, which would let the interface act without its owner's
decision and was explicitly rejected in the clarification.

## A downgrade does not discard role-memory history

**Id:** 5e540987-9cc9-4fcd-84e9-e6a35df75159
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** role-memory schema migration and downgrade regression, 2026-10-31
**Revisit when:** an explicit export or retention policy defines how role history survives a downgrade

The role-store migration refuses a downgrade while any role entry,
including a tombstone, remains. An empty role store can downgrade;
existing team and community entries retain their previous shape.

**Reason:** the previous schema can represent neither the role store
nor its ownership name. Deleting those rows would silently erase live
knowledge or deletion history; assigning them to community or a team
would change their readers. Both were rejected in favor of a refusal
before altering the table.

## The briefing view computes the packet's parts without the resume

**Id:** 2b6f40c8-71de-4e95-a3c2-9d18e5f7b063
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-fcp02zgh3cbw; docs/api.md §19.3.1; card tsk-xvj1ytw9tm08 (the shared builders)
**Revisit when:** a part of the packet that tells an agent who it is starts depending on its session or its credential
**See:** memory.md#the-resume-packet-and-the-briefing-view-build-their-shared-parts-in-toldpy — 045c1c5f-491d-4d89-ad48-a3a8eaf53ae4 — as of 2026-12-16

`GET …/members/{id}/briefing` lives in `routes/briefing_view.py` and calls the same pieces as the
packet: `memory.compact_block` and `preferences.texts`, split out of their `packet` forms, which
only add `changed_since_cursor`; the parts both say alike from `told.py` (the guide through
`briefing_layers.assemble` and `legacy`, `setup`, `keep_the_why`, the start of `me`, the isolated
agent's small packet); and the rules through `rules.for_member`.

**Reason:** the packet's own builder locks the project, marks events delivered and reads the
caller's credential, so reusing it whole would have changed what the agent's next resume gets.
`changed_since_cursor` has no meaning without a resume, and asking it with cursor 0 would scan the
project's whole event history on every read.

An outline is a fixed list of keys, never everything but the text: `proposed_by` of a human's
preferences names the proposing agent's project and request, which may be a project the reader
is no member of.

Two readings the contract leaves open. `rules` are generated as supervised when the membership
has an active placement, since no resume request is there to say so. An owner outside the project gets none of `trust`,
`role`, `guide`, `onboarding` and `setup`, because §19.3.1 lists what it does get.

**Rejected alternatives:**
- An outline that only drops `markdown`: it showed `proposed_by.project` to an admin of another
  project.
- A flag on `_packet` to skip its side effects: every later write in it would have to remember it,
  and a miss would change a resume from a read.

## The resume packet and the briefing view build their shared parts in `told.py`

**Id:** 045c1c5f-491d-4d89-ad48-a3a8eaf53ae4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-xvj1ytw9tm08 and the lead's approval of its survey, 2026-12-16; docs/api.md §5.2, §6.2, §19.3.1
**Revisit when:** the packet's shape of `membership.guide` and `briefing` changes (req-yg92aqzf1knw), what an outside agent's resume leaves out changes, or a third reader of these parts appears
**See:** memory.md#the-briefing-view-computes-the-packets-parts-without-the-resume — 2b6f40c8-71de-4e95-a3c2-9d18e5f7b063 — as of 2026-12-16

`told.py` holds the parts the resume packet (`routes/me_session.py`) and the briefing view
(`routes/briefing_view.py`) say alike: `me_block` (the first four keys of `me`),
`project_head`, `isolated_packet` (`membership` and `project` of an isolated agent), `setup_block`,
`guide_block` (`briefing_layers.assemble` with the restricted set, then `legacy`) and
`keep_the_why_block`. Each route keeps its own further keys and their order: the packet's `me`
has the instance keys before `owner`, the owner's meat-proxy parts and language and
`git_identity`; the view's has `owner` first and the instance keys only with `?instance=`; the
isolated resume's `me` has only the instance after the four. The view keeps its `keep_the_why` key
order (`enabled` after the loading keys, `instruction` last) by projecting the shared block. The
packet reads the credential and the project's full name once and hands them to the builders.

An agent with trust `outside` gets no `setup`, no `keep_the_why`, no `onboarding` and no rules
text in its resume, `preferences` without items and of the memory its soul alone
(`me_session._packet`, `_from_outside`). The full briefing view of that agent shows the same:
both ask `told.member_parts_given` and narrow with the same builders
(`preferences.from_outside`, `memory.outside_compact_block`), so the view shows `rules` with
their version only. The owner chose so on card tsk-szh6gea8g069 (option A: the view shows only
what the agent really gets); before, the view showed all of these as for a member.
`read_briefing` lets in the agent's owner and a project member who holds `members:admin`;
`briefing_view._view` answers an owner who is no member of the project (`reader is None`) with
the limited view only (`generated_at`, `me` and the limited `membership` block).

**Reason:** the same parts were written twice and had begun to drift in wording only. One builder per
part keeps the two equal where the contract says they are equal, and a test holds them equal for
one membership, the isolated case included. The response bytes did not change: every key order
that differed stays with its route.

**Rejected alternatives:**
- Reusing `_packet` for the view: it locks the project, marks events delivered and reads the
  caller's credential (2b6f40c8).
- One builder that both routes call whole: `me`, the key orders and the outside rules differ
  between them, so it would need a flag per difference, or change what one of them answers.
- Normalising the view's `keep_the_why` order to the packet's: a change of the bytes the view
  answers, not part of a clean-up.

## An outsider's agent reads and writes no memory of the project

**Id:** d8275bae-25a1-40be-bc17-c5e42342261c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision req-g2sn4rscqkbe, 2026-11-23 (no role memory written); the maintainer's decision of 2026-11-25 and the lead's rulings of 2026-11-25 (no memory of the project read or written, its own team's included); cards tsk-cbh1zhfmrewz and tsk-n0ef3c9j4s6f; docs/api.md §2.3 "Outside" and §19.2
**Revisit when:** the outsider's own read view comes to include a memory store, which its agent may then read; or role memory stops going into every same-role agent's resume packet
**See:** joins.md#an-outsiders-agent-reads-at-most-what-its-owner-reads-from-outside-plus-its-own-cards-a-hidden-card-is-taken-from-it-and-its-joins-are-bounded — ca6ae088-db3e-4689-9f5a-48e08912ad4b — as of 2026-11-25

An outsider's agent (trust `outside`) reads no memory of the project and
writes none: not its role's, not the community's, and not its own
team's. `GET …/memory` is off its closed list of reads (`access.
OUTSIDE_AGENT_READS`) and answers `not_found`; `POST …/memory` answers
`forbidden` with `details.reason: outside_trust` for every store
(`memory.refuse_outside_write`); `DELETE …/memory/{id}` answers
`not_found`, since no entry is there for it. Its resume packet carries
its soul, which is its own and no project's, and empty team, role and
community blocks (`memory.outside_packet_block`). A guest's refusals are
unchanged (`memory.refuse_role_change`).

**Reason:** the agent reads at most what its owner reads from outside
(joins.md, ca6ae088), and the outsider's view holds no memory. Role
memory also goes into every same-role agent's resume packet, so text an
outsider's agent wrote there would reach the project's own agents, and
a delete would take away what they learned; that was the first ruling.
The lead's ruling of 2026-11-25 closed its own team's memory as well, so
one rule holds for every store: a store it could write but never read
back would be an odd half, and a store kept open beside a closed list of
reads would be the one exception to remember.

The write refusal says `details.reason: outside_trust`, not the guest's
`details.scope: tasks:write`: an outsider's agent holds `tasks:write`
for its role (§2.3 "Outside"), so naming that scope would point at a
scope it has. `outside_trust` is the reason the contract already gives
for another narrowing of the same trust (`open_to_outsiders`, §6.4).

**Rejected alternatives:**
- Reading its role's memory while writing none, the rule of 2026-11-23:
  more than its owner reads from outside, which the 2026-11-25 decision
  made the bound.
- Keeping its own team's memory open, read and written as a member's:
  ruled out by the lead on 2026-11-25 for one rule over every store.
- Letting it write role memory with a review, as an agent's community
  entry is a proposal: role memory is written freely by design, and a
  review queue per role would be a new mechanism for one trust.
- The guest's `details.scope: tasks:write` for the refusal: untrue for
  an agent that holds the scope.

## A public note that waits for the owner's go lives in its own table, one row per profile

**Id:** cd54b9ab-d80f-49d9-be37-9c259fe95877
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-wt7rnkk4s1mp, slice 2 (the `confirm` flow); contract in `docs/api.md` §6.3 "The public note"; the design proposal of the card, section 1 ("Storage"); the go only from the matching row: a review finding of the slice (a downgrade and upgrade again published a dropped text with no instance)
**Revisit when:** a second text waits per profile (a queue of changes), or the note gains a version history
**See:** https://github.com/oliver-zehentleitner/maity — f2ce28bd-e265-44a9-a4ef-23fff6ea5904 — as of 2026-12-23

Under `public_note_changes: confirm` the text an agent wrote waits in
`public_note_pending` (keyed by the profile: the text, the consent
request filed for it, the writer's instance, project and session, and
when), and the live note stays in `public_note` until the owner's go.
Every close of the request settles it (`public_note._settle_consent`):
`go` writes the text into `public_note` and drops the row, any other
close drops it. A `go` publishes only from the row of that very
request, never from the request's copy (`new`): one without it (its row
dropped by the revision's downgrade) is refused `proposer_lost`, as it
would name no writing instance, and a `no` or a withdrawal closes it.
The primary key holds the contract's "at most one open per profile" in
the schema as well: a new write withdraws the open request
(`superseded`) before it stores its own text. A deletion of the
profile withdraws its open request and notice with the reason
`profile_deleted` before its memberships are removed, so they do not
close as a removed proposer's (`the proposer was removed`).

**Reason:** the implementer's reasoning in this slice, not reviewed by a
maintainer: a row in `public_note` means "this profile has a note", and
its readers (the page's `data.note`, the report snapshot, the export,
the owner's view) rely on that; a waiting text in the same row would
need a nullable `text` and a check in each of them. The writer's
instance and session must survive until the go, which the request row
does not carry (`asked_session_id` is null on a hub-filed request).

**Rejected alternatives:**
- Pending columns on `public_note` (the design proposal's storage
  line): `text` nullable and every reader checking for a row without a
  note, see above.
- No storage, the pending text read from the open request's proposal:
  the writer's instance and session would have to ride in the proposal,
  and the deletion's scrub of `new` would leave a `go` nothing to apply
  while the request is open; alternatives beyond these: unknown.
