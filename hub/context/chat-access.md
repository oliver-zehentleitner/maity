# Chat access

## The firewall history is written from snapshots around each write of the lists, not from events

**Id:** 4b65c2c2-b020-484f-b430-ab0cdd707c6b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of docs/api.md §9.6 "History", card tsk-v34cv43wvec3, 2026-11-18; the account's deletion as one write is the lead's decision of the same day (seq 163796) on the contract, #1970
**Revisit when:** a write path of the lists appears that does not go through `chat_access` or `chat_gate.owner_yes`, or the lists start emitting events of their own
**See:** https://github.com/oliver-zehentleitner/maity — 756da7d0-c973-4ea0-82a0-5fe28a238f59 — as of 2026-11-18

`chat_access_history` gets its rows from the writes themselves:
`created` after an insert, and `watching` (or `before`/`after`)
around every write that may change or delete entries, which renders the
touched entries as the lists show them before and after and writes an
item per entry that differs. The cause rides a `ContextVar` set with
`caused` (an answer, an add, a deletion of what an entry names); without
one a write is the owner's own (`list`). An account's deletion runs
inside `one_write`, which keeps the first snapshot of each entry and
writes once at the end, skipping the leaving account's own entries,
whose history goes with it. The snapshots are taken under the entries'
row locks (a `PATCH` after its `FOR UPDATE`, a `DELETE` and
`forget_human` lock first), so "before" is the state the write changed.

**Reason:** comparing rendered views gives `fields` for free and stays
right when a write narrows through `_prune` or `_narrow_allows`, paths
that change agent rows without touching the entry's row. One snapshot
per logical write is what lets a deny that narrows an allow to no agent
and then deletes it show the agents it covered (#1970, A1340).

**Rejected alternatives:**
- Recording inside `_drop` and each `update`: a narrowing then a
  deletion in one write would give two items, the second with an empty
  `agents`, which the contract forbids.
- Deriving the items from events: the lists emit none beyond
  `chat_rules_changed`, an entry id for the agent alone.
- Passing the cause as a parameter through every function of
  `chat_access`: `forget_agent` and `forget_human` are reached from the
  profile and account deletions far away; a context variable reset in
  `finally` reaches them without changing those signatures.

## The history trims once per owner at the end of a write, before its COMMIT

**Id:** f2f40e30-53b2-46cd-9718-2fafcbe6de97
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0erk8std8nsb (audit round 3), our analysis nte-a65je8pr7cew and the lead's go of 2026-12-07 (seq 290828): an explicit end-of-write trim in the same transaction, once per owner touched, no post-commit hook, no sampling
**Revisit when:** `KEPT` stops being a plain cap on the newest items (a cap by age, or per kind), `n` stops growing with every insert, or the writes of the lists get one shared transaction helper that could hold the flush
**See:** https://github.com/oliver-zehentleitner/maity — 4b65c2c2-b020-484f-b430-ab0cdd707c6b — as of 2026-12-07

`_write` used to call `_trim` after every item, and each trim scans the
owner's items with `ORDER BY n DESC OFFSET KEPT-1`. A write that touches
many entries paid that scan per item: a deny narrowing up to
`MAX_ENTRIES` allows, an expiry pass of N entries, an answer with k
ticked agents (k created and one answer), an account's deletion across
other owners. Now an item only notes its owner in `conn.info`, and the
outermost `flushing` on the connection trims each noted owner once when
the write is done, still inside its transaction. The entry points of the
writes (`chat_access.create_allow`, `patch_allow`, `create_deny`,
`delete_entry`, `forget_human`, `forget_agent`, `chat_gate.owner_yes`
and `lapse`, `chat_request.settle`) carry `@flushes`, and `one_write`
opens a `flushing` itself. A nested `flushing` joins the outer one and
does not trim on its own exit, so only the outermost trims. A caller that
runs one of these entry points several times in one write opens the
outer `flushing` itself. One such caller is a chat's creation
(`group_chats.create`), which says the owner's yes once for each of the
creator's agents (review of #2507, seq 291044).

**Reason:** `n` is unique and grows with each insert, and only the
write itself adds items for its owners while it holds the owner's row
(`chat_access._lock`), so the newest `KEPT` at the end are exactly the
items a trim after each one would have left: the same rows go, in one
scan per owner instead of one per item. Trimming before COMMIT keeps
the cap a property of every committed state of the writes that hold
the owner's `_lock`: under READ COMMITTED (db.py) and SQLite's
serialized writes, no reader sees more than `KEPT` items of an owner
after such a write. That holds only among the locked writers. A writer
that does not take the owner's lock (`forget_agent`, `forget_human`, an
account's deletion, below) may run beside another write of the same
owner on PostgreSQL or MariaDB, where neither trim sees the other's
uncommitted items. The owner can then hold up to that many items over
`KEPT` until their next write trims them. SQLite serializes the writes,
so it never does. To make the trim hard to forget, `_write` refuses an
item outside a `flushing` (RuntimeError): a new write path without
`@flushes` fails at its first item in any test that reaches it, rather
than silently growing the history. `conn.info` and not a `ContextVar`,
like `chat_request.deferred`: the pending owners belong to the
transaction on that connection, not to the task.

**Rejected alternatives:**
- A post-commit hook (`after_commit` / an on-commit trim): a reader
  between the COMMIT and the trim sees more than `KEPT` items, and a
  failure of the trim is no longer part of the write; the lead ruled it
  out.
- Trimming only on some writes (sampling, every n-th item): the cap
  would hold only roughly, and the export (§2.9) would carry more than
  the contract says.
- A trim inside SQLAlchemy's `commit` event: the writes open their
  transactions in many places (`engine.begin()`, `events.transaction`),
  and running statements from inside the commit event is fragile; the
  explicit flush at the entry points plus the refusal in `_write` is
  as hard to forget and visible in the code.

**Unchanged:** `forget_agent`, `forget_human` and an account's
deletion write items for other owners without taking those owners'
`_lock`, so a concurrent write of such an owner may interleave its
items with theirs. That race predates this change and is not widened by
it (each transaction still trims its owners before its own COMMIT);
fixing it is not part of this card.

## One judgement for a chat in a project and for a pair with no project, and an entry's mode read inside it

**Id:** 7451d0c3-93bd-4cc8-bc7b-92d36202d2ff
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-k97k03nmyxvy (slice H1 of tsk-h4h8eymcwy11), docs/api.md §9.6 "Modes of an allow", and the build plan's note of 2026-12-22 on a judgement without a project; written while building the slice, 2026-12-29
**Revisit when:** an agent chat (§9.8) judges a pair by something the entries of a project chat do not carry, a mode other than `manual` comes to act in a project, or the decision model gets a module of its own that the lists may import

`chat_gate.judge`, `_allows` and `_denies` take `project_id` as a string
or as None. None is a judgement with no project, which the agent chats
of §9.8 will make; nothing calls it so yet. In `_denies` every subject
is compared only where the entry has it, and the project only where
both the entry and the judgement name one. In `_allows` a `project`
entry never covers with no project, and an entry with `incoming:
"manual"` covers nobody when there is a project and covers the pair
when there is none.

**Reason:** before this, `_denies` ended in `entry.project_id ==
project_id`. With a project that is right. With None on both sides it
is true for every deny entry that names a side, a human or an agent,
since those have no project: any deny of the owner would have stopped
every pair. The comparison is now guarded instead of relied on, so the
later slices can call the same judgement and get the same deny and
allow rules the group chats have, the deny that wins included. The
mode sits in `_allows` because §9.6 says a `manual` entry "counts
there as no entry": everything that asks whether an entry covers
someone in a project (`settle`, `hold` and `gate`,
`chat_rules._reach`) then sees it as absent, so the agent
waits, the request is filed and `chat_rules_changed` goes out through
the paths a removal already takes, with no second code path for the
`PATCH`.

**Rejected alternatives:**
- A second judging function for agent chats beside `judge`: two
  readings of the same entries that have to agree on what a deny and an
  ended `until` mean, and the hazard above would be left in the first
  for the next caller that passes None.
- Refusing None in `judge` until §9.8 is built: it would keep the
  hazard out of reach today and move the same change into the slice
  that creates the chats, which is large already; here it comes with
  tests of its own and changes no judgement made with a project.
- Reading `manual` in `settle` and in `hold` separately, or treating
  it as a deny: each reader would need the rule again and a new reader
  could miss it; and a deny wins over every other allow, while a
  `manual` entry beside a `direct` one must take nothing away in a
  project.

**The predicate:** `chat_access.decision_model_works` is the one place
that answers whether an owner has a working decision model (§11.9), and
it answers no for everyone until a model can be stored. It lives with
the lists and not in a module of the decision model because that module
does not exist yet and is built in another chain of slices; a file made
here under its name would collide with theirs. The write's refusal of
`screened` and `incoming_effective` both ask there, so the slice that
makes it real replaces one body.

**The views:** `chat_access.render` gives an entry as stored, with
`incoming`; `shown` adds `incoming_effective` for the lists, a replay
and the export. The history snapshots `render`, so an item cannot come
to hold what the entry gave at some read (§9.6, "History": never
`incoming_effective`). An item written before the field has no
`incoming` in its stored data and is read as `direct`, as an entry
stored before the field is; the stored item is not rewritten.

## The agent chats' tables come in one revision, and the pair's one open chat is the database's rule

**Id:** 33ccef65-37a3-406a-bccf-adf4d44bfeec
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11), docs/api.md §9.8, and the build plan's order of 2026-12-29 that the first slice with tables creates all of them; written while building the slice, 2026-12-29; the lead's ruling in the project's messages on the column `flag`, 2026-12-29
**See:** chat-access.md#one-judgement-for-a-chat-in-a-project-and-for-a-pair-with-no-project-and-an-entrys-mode-read-inside-it — 7451d0c3-93bd-4cc8-bc7b-92d36202d2ff — as of 2026-12-29
**Revisit when:** a later part of §9.8 (messages, review, the decision model's screening, the export) needs a column these tables lack, or an agent chat comes to hold more than two agents

Revision `20261229120000_agent_chats` creates `agent_chat`,
`agent_chat_participant`, `agent_chat_message`, `agent_chat_read` and
`agent_profile.agent_chat_outgoing`, although the slice that adds them
writes no message. The pair is stored in the order of the two ids
(`low_agent_id`, `high_agent_id`, with a check), and `is_open` is true
or NULL under a unique constraint over the three. The two agents are
rows of their own with the owner each had at the opening and a `slot`;
`admitted_at` NULL is "waits". A message's `seq` is nullable and a check
ties it to the delivery state. `agent_chat_message.flag` (`model_hold`,
`model_failed` or NULL, under a check) is there for the decision model's
verdict, by the lead's ruling of 2026-12-29: it stays after a release or
a drop, so it is a column and not read from the state and the reason;
the screening slice writes it, this slice does not. It was missing from
the first form of the revision and was added to it in place, the
revision being on no main branch and in no release then. That ruling is
confirmed; the rest of this entry stands as inferred.

**Reason:** six more slices build on these tables, several at the same
time and by different authors. With one revision they add code and no
revision, so they cannot collide in the chain of revisions and none has
to guess a column another one adds. The unique constraint makes "one
open chat per pair, whichever owner opens" hold when the two owners
open at the same moment: the second insert is refused and the opening
answers with the chat that is there. The true-or-NULL marker is the
form the hub uses for every "at most one" rule, since MariaDB has no
partial index (`persistence.md`). The owner is kept on the participant
row because both owners read the chat after a profile or an account is
deleted, and the view then needs the id without the profile's live row.

**Rejected alternatives:**
- A revision per slice, each with its own columns: the usual way, and
  lighter for this slice, but the slices run in parallel and each would
  have to be re-chained after the other merges.
- Looking for an open chat and then inserting, under the opener's row
  lock: the two openers are two humans, so their locks do not meet, and
  the rule would hold only by timing.
- A unique constraint on (`opener`, `other`, `is_open`): it lets each
  owner open one chat for the same pair, the opposite of the rule.
- Reusing the tables of the cross-project chats (`cross_chat*`): those
  have one owner, stays that end and begin again, and no delivery state;
  the columns unused by one kind would outnumber the shared ones.
- `waiting` as a boolean beside `joined_at`: two columns that have to
  agree; the one nullable time says both.

**Not decided here:** which of the message's columns the later slices
fill, and how. The columns follow §9.8's fields; a slice that finds one
missing adds a revision and says so.

## With the switch off the request moves for agent chats alone

**Id:** d09e0134-ba7f-4eb5-9cd4-8c24ff1f55f8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11), docs/api.md §9.6 "The switch" and "The request" and §9.8 "Opening"; written while building the slice, 2026-12-29; two reviews of the slice's pull request, 2026-12-29; the lead's ruling in the project's messages on the key `off`, 2026-12-29
**Revisit when:** the switch is removed, or a request comes to list its subjects itself instead of reading who waits

§9.6 says an agent chat does not depend on `MAITY_AGENT_FIREWALL`: its
request is filed and answered with the switch on or off. The same
section says that with the switch off no request of a project's group
chats is filed, updated or withdrawn. Both go through one request per
owner and side. `chat_request.sync` therefore runs with the switch off
too, but only for a side an agent waits for in an agent chat: it files
or refreshes that request, and withdraws a request only when nothing
supports it. `chat_gate.recheck` judges the owner's agent chats before
its own return for the switch.

With the switch off the request's proposal carries `off`, which says
how the request and the agent chats met:

- `filed`: the request was filed while the switch was off, so for an
  agent chat. The stored waiting marks of project chats are no subjects
  of it: not in its summary, not among the agents the inbox ticks, not
  in what its answer writes. When its agent chats are gone it is
  withdrawn, whatever marks are stored.
- `joined`: the request was open from a time the switch was on, and an
  agent chat came to wait for the same side. Its summary names the chat
  beside what it named before. When that chat is gone the summary is
  written once more without it, the key is taken out, and the request
  is frozen again while a mark or a held message supports it.

The first write with the switch on takes the key out: there every
request is about all that waits.

**Reason:** the request of a pair is one row, by the contract, so an
agent chat's waiting cannot have a request of its own beside the one a
project chat filed while the switch was on. The stored marks are what
that older request was filed from; leaving a request alone while they
support it keeps "stays as it is until it is switched on again" true.
A mark stored without a request (left by 0.1.0a6, or after a no given
while off) is read as no one waiting everywhere else, so a request
filed beside it must not ask the owner about it either. Whether a mark
belongs to a request cannot be read from the marks, which are the same
rows in both cases; it has to be kept on the request.

**What is confirmed and what is inferred:** that both cases must be
told apart is a finding of two reviews of the slice, 2026-12-29, and
the order to fix it came with them. The key and its two values were
this slice's choice of how, made while fixing it, and the lead confirmed
them in the project's messages on 2026-12-29, as a change of the
contract by the slice's pull request (§9.6, "The switch"). That `sync`
runs at all with the switch off, for agent chats alone, is this slice's
reading of §9.6 and §9.8 and was not ruled on by itself, which is why
the entry still says `inferred`.

**Rejected alternatives:**
- Reading the stored marks for every request while the switch is off,
  as the slice first did: a request filed for an agent chat then listed
  a group chat's agent, ticked by default, and stayed open after the
  agent chat closed because the mark still supported it.
- Leaving the marks out only when the request is filed: the next sync
  found the request open and wrote them back in.
- Writing a from-before request again on every sync with the switch
  off, so that a closed agent chat drops out of its text: it would also
  rewrite what the text says of the project chats, which the switch is
  meant to freeze.
- A second request kind for agent chats: two requests to one owner
  about one side, and the answer's entries would have to be merged.
- Letting `sync` act fully with the switch off: it would withdraw or
  rewrite requests of project chats that the switch is meant to freeze.
- Filing at the opening only and never syncing with the switch off: a
  closed chat's request would stay open, against the rule that a request
  no longer counts a closed chat.

## An opening answers the pair's open chat before the opener's limit of 200

**Id:** 21c61489-0186-4288-b182-7c3f9d72374d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling in the project's messages, 2026-12-29, on a question raised while building card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11); docs/api.md §9.8 "Opening"
**See:** chat-access.md#the-agent-chats-tables-come-in-one-revision-and-the-pairs-one-open-chat-is-the-databases-rule — 33ccef65-37a3-406a-bccf-adf4d44bfeec — as of 2026-12-29
**Revisit when:** the limit comes to count something other than the chats the caller opened, or an opening's answer for an existing pair comes to say more than the chat's id

Of the checks of `POST /me/agent-chats`, the caller's count of open
chats that they opened (200, `409 conversation_quota`) is step 8,
behind the other agent's lookup (step 5), the caller's own deny entry
(step 6) and the pair's open chat (step 7). The contract first had the
count in step 4, with everything else that concerns only the caller,
before the other agent is looked up; §9.8 was changed with the code.

**Reason:** an owner at the limit who names a pair that already has an
open chat asks for nothing new, and the chat is the more useful answer
than a refusal about a count that the call would not raise.

**Rejected alternative:** the count in step 4, as the contract's first
text had it and as the slice was first built. It kept one plain rule
(the caller's own side first, then the other agent), and a caller at
the limit got one answer whatever they named. It lost because that one
answer hides an open chat from the owner who has it.

**Consequence:** the rule "what concerns only the caller comes before
the lookup" now has this one exception, named in §9.8. A caller at the
limit is answered by steps 5 and 6 as any other caller is, so the `409`
says of a name what a `201` would have said and no more. The limit is
still counted under the caller's row lock, so two openings of one owner
at once cannot both pass it.

## The end of a membership closes an agent chat without a lock on the profile

**Id:** 1cd73b36-21d9-4bea-9f99-d41812e3421c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's ruling in the project's messages, 2026-12-29, on a question raised while building card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11); the reachable state from reading `agent_chats.membership_ended`, `agent_chats.open_chat`, `routes/members.apply_remove` and `routes/agents.delete_profile`, 2026-12-29
**See:** chat-access.md#the-agent-chats-tables-come-in-one-revision-and-the-pairs-one-open-chat-is-the-databases-rule — 33ccef65-37a3-406a-bccf-adf4d44bfeec — as of 2026-12-29
**Revisit when:** the sweep of card tsk-np4ct2srh2zj is built (it closes a chat whose agent holds no membership), or a profile's deletion comes to take its locks in another order

When a membership of an agent ends, `agent_chats.membership_ended`
reads the agent's other active memberships and, when there is none,
closes its open agent chats (§9.8, "Closing"). That read takes no lock
on the agent's profile row. The removal holds the lock of its project
and nothing that another project's removal, or an opening for the
agent, also holds.

**What is confirmed and what is inferred:** the decision and its reason
are the lead's ruling. The reachable state below is read from the code
and was not observed on a database with row locks, which is why the
entry says `inferred`.

**The reachable state:** two transactions each see the other's state as
it was before. When an agent's last two memberships end in two projects
at the same moment, each removal still reads the other membership as
active and neither closes the chat. When the last membership ends while
an opening for the agent commits, the opening read the membership as
active and the removal did not yet see the chat. Either way a chat
stays open whose agent holds no active membership.

**Who can still close it:** either owner, with
`DELETE /me/agent-chats/{id}`. The agent's credentials were revoked
with its membership, so it reads nothing of the chat, and while no
message route exists nothing is delivered in it.

**Reason:** a chat left open that its agent cannot read is the smaller
harm. The lock that would prevent it is the worse one (below).

**Rejected alternative:** a `FOR UPDATE` on the profile row in
`membership_ended`, before the read. The removals would then run one
after the other and an opening, which holds the row shared, would be
seen or would wait. It lost because the removal already holds its
project's lock when it gets there, and a profile's deletion takes the
profile first and each project after: two orders on the same two locks,
so a removal and a deletion of the same agent at once can wait on each
other. The lead judged that deadlock risk worse than the open chat.

**Related:** `cross_chats.membership_ended` reads an agent's remaining
memberships the same way, without a lock on the profile. A later sweep
that closes such chats is card tsk-np4ct2srh2zj; until then §9.8's
sentence that the chat closes when the last membership ends holds but
for this state.

## An opening locks the opener's row only

**Id:** a8e00f84-fbfc-4d02-b5c0-806bb9fa8c60
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's ruling in the project's messages, 2026-12-29, on a reviewer's finding on the pull request of card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11); the lock orders from reading `agent_chats.open_chat`, `chat_access._lock`, `chat_request.sync` and `notifications/records.personal_request`, 2026-12-29
**See:** chat-access.md#the-end-of-a-membership-closes-an-agent-chat-without-a-lock-on-the-profile — 1cd73b36-21d9-4bea-9f99-d41812e3421c — as of 2026-12-29
**Revisit when:** card tsk-yar2hteac9zp is built (an opening and an entry write of the other owner at the same moment), which must merge before the slice that lets a message be posted (tsk-5gey0jtjcpn3)

`agent_chats.open_chat` locks the caller's human row
(`chat_access._lock`) and then reads the other owner's allow and deny
entries as they are committed at that moment, without a lock on that
owner's row. An entry write of the other owner is therefore not
ordered against the opening.

**What is confirmed and what is inferred:** the decision and its reason
are the lead's ruling. The lock orders below are read from the code.
The interleaving was reproduced by a reviewer on PostgreSQL, and the
reviewer saw a deadlock on MariaDB; that
is the reviewer's observation and was not repeated here, which is why
the entry says `inferred`.

**The reachable state:** the other owner writes a deny entry that
covers the pair, and it commits after the opening read their entries
and before the opening commits. The deny's own settling
(`agent_chats.recheck`) does not see the chat yet, so nothing closes
it: the chat is open under a deny. The same with an allow entry: the
opening read none, so the other agent waits and the request is filed
although an entry covers the pair, until the next settling of that
owner's chats admits it.

**What bounds it:** no route takes a message yet, so nothing is
delivered in such a chat. When messages exist, each one is judged
again as it leaves its author's side, §9.8 "Delivery": "the hub's own
check; a deny entry (the chat closes, below); then what the receiving
owner's allow entries give for the pair". Either owner closes the chat
with `DELETE /me/agent-chats/{id}`, and any later write of the other
owner's entries settles their chats again.

**Reason:** the lock that would prevent it brings a lock order the
entry writes do not keep (below), and the state is bounded as above.
The same weighing as for the end of a membership (See).

**Rejected alternative:** both owners' human rows locked in ascending
order of their ids at the start of the opening, as
`notifications/records.lock_humans` and `briefing_firewall.lock_humans`
do for a change that locks several humans up front. It lost because the
writes of the entries take no such order. Each takes the writer's own
row first (`chat_access._lock`, in `create_allow`, `patch_allow`,
`create_deny` and `delete_entry`, and through `chat_rules.announcing` in
`chat_request.settle`), and later the other owner's row, when
`chat_request.sync` files or withdraws that owner's request
(`chat_request._file` and `_withdraw`, which reach
`principal_locks.lock_human` through
`notifications/records.personal_request`; called from
`agent_chats.recheck`, `agent_chats.declined` and `chat_gate._ask`).
For an opener with the lower id, ascending is opener then other, the
reverse of the other owner's entry write, other then opener.

**What exists today:** the same two orders already meet where an
opening files the other owner's request: the opening holds its own row
and takes the other's, while that owner's entry write holds theirs and
may take the opener's. A database that reports the deadlock ends one
of the two, and it is run again (`db.retrying`, through
`idempotency.run` and the routes of the lists). With both rows locked,
every opening would take the other owner's row, not only one that files
a request.

## Until `chat_mode` exists, an allow reply about a foreign pair's agent chat alone writes `manual`

**Id:** 4f8c2a34-58bc-4532-a629-5b687f45b55e
**Type:** decision
**Status:** superseded
**Superseded by:** 33b312d6-0142-421d-9dbf-ba1cce88890b
**Evidence:** inferred
**Source:** the lead's ruling in the project's messages, 2026-12-29, on a reviewer's note on the pull request of card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11); docs/api.md §9.6 "The request" and "In a project nothing changes", §9.8 "Not built yet"; three readings of this slice's own, written while building the ruling, 2026-12-29, and not ruled
**See:** chat-access.md#one-judgement-for-a-chat-in-a-project-and-for-a-pair-with-no-project-and-an-entrys-mode-read-inside-it — 7451d0c3-93bd-4cc8-bc7b-92d36202d2ff — as of 2026-12-29
**Revisit when:** the slice that builds `chat_mode` and the refusal of an allow reply for a foreign pair (H3, card tsk-vqrqfrcb741m) is built, or one of the three readings below is ruled on

An allow reply (`allow_always`, `allow_week`, `allow_day`,
`allow_hour`; the first form of this entry left `allow_week` out, the
code never did) writes one
allow entry per ticked agent (`chat_request._allow`). The entry is
`direct`, as before, except for an agent that the request asks about
for agent chats alone, one of them with an agent it is a foreign pair
with at the answer: that entry is written with `incoming: "manual"`
(`chat_request._for_a_foreign_agent_chat_alone`). "For agent chats
alone" means the agent waits in no chat of a project for the request's
side and no work message is held for it on the request. An agent that
does wait in a project's chat, or has a work message held, gets
`direct`, as a reply about a project gave it before the agent chats
existed.

**Reason:** an owner who says yes to an agent chat with a foreign agent
has said nothing about that agent in a project. A `direct` entry counts
in a project as soon as the switch is on, so the yes would have admitted
the agent in the project's group chats and for work messages too. A
`manual` entry is read as no entry in a project (See), and inside an
agent chat a foreign pair gets `manual` from a `direct` entry anyway, so
the agent chat itself loses nothing by it.

**What is confirmed and what is inferred:** the decision in its
smallest form, and its reason, are the lead's ruling: no reply for a
foreign pair's agent chat alone leaves a `direct` entry. Three readings
are this slice's own and were not ruled, which is why the entry says
`inferred`:

- The rule is applied per ticked agent, since a reply writes one entry
  per agent. The contract's sentence on replies that are "taken as
  today" speaks of the request. In a request with one agent that waits
  in a project's chat and one asked about for a foreign agent chat
  alone, the first gets `direct` and the second `manual`.
- An agent asked about for several agent chats, one with a team agent
  and one with a foreign agent of the same side, gets its one entry as
  `manual`: one foreign chat is enough. The stricter mode is the one
  that admits nobody further than the owner said; the owner can change
  the entry in the lists.
- The reach sent with the answer (`their_agents`, `their_human`) and the
  reply's time are written as sent and do not change the mode.

**Rejected alternatives:**
- `direct` for every allow reply, which the first form of this slice
  wrote: lighter, and what a reply about a project always did, but it
  makes the yes to an agent chat a yes in the project as well.
- Refusing every allow reply for a foreign pair now, as §9.6 has it
  once `chat_mode` exists: without `chat_mode` such an owner would have
  no reply that admits the agent and would have to write the entry in
  the lists by hand; the refusal comes with the reply that replaces it.

**Not decided here:** what `chat_mode` writes and which replies are
then refused; that is the later slice's, by the contract's row for
`chat_mode`.

## The answers to the request with the modes: the rule is the request's, and what the contract leaves open is built as the reading that admits less

**Id:** 33b312d6-0142-421d-9dbf-ba1cce88890b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.6 ("The request", "Modes of an allow", "Team and foreign", "History") and §9.8 ("The answer"); the lead's order for slice H3 of tsk-h4h8eymcwy11 (card tsk-vqrqfrcb741m) in the project's messages; `chat_request._mode`, `_foreign`, `_foreign_alone`, `_chat_mode`, `_options`, `takes` and `check_answer`, and `hub/tests/test_chat_request_modes.py`; readings of this slice's own, written while building it, 2026-12-30; the lead's rulings on those readings in the project's messages, 2026-12-30
**See:** chat-access.md#one-judgement-for-a-chat-in-a-project-and-for-a-pair-with-no-project-and-an-entrys-mode-read-inside-it — 7451d0c3-93bd-4cc8-bc7b-92d36202d2ff — as of 2026-12-30
**Revisit when:** the owner answers the contract question on the two provisional refusals below (`their_human: true` beside `chat_mode`, and the one key of the four refusals of the mode); or a decision model can be stored, so that `chat_access.decision_model_works` answers yes for somebody (slice D3 of tsk-h4h8eymcwy11) and the `screened` branch of `_mode` can occur

The request's answer now has two kinds of yes. An allow reply writes
one entry per ticked agent with the mode the answer names, `direct`
when it names none. `chat_mode` writes one `manual` entry without an
end per ticked agent that is in one of the request's agent chats, for
the other agents of those chats, and acts as `no` for what the request
asks about in a project. One request takes less: one that is about
agent chats alone and all of whose agents are in foreign pairs with the
asking side (`_foreign_alone`). Without a working decision model of the
answering owner it takes no allow reply; with one, an allow reply
writes `screened` and `direct` is refused. No owner has a working
decision model yet, so that second half is built behind the one
predicate and cannot occur; a test holds the predicate at no and names
the slice that changes it.

This replaces the stop-gap of slice H2 (superseded entry above), which
wrote `manual` under an allow reply for such an agent. H2 was not
released and was not on the main branch when this replaced it, so no
stored entry came from the stop-gap and nothing is migrated.

**Reason:** the contract gives the owner a reply that says "this agent
chat, and each message through me", so the allow replies no longer need
to be bent into it. What the stop-gap protected stays protected: no
reply to a request about a foreign pair's agent chat alone leaves a
`direct` entry, since the only yes it takes writes `manual`, which
counts as no entry in a project (See).

**What the contract settles** (the three readings the superseded entry
left open; the lead agreed with them as read here, 2026-12-30):

- Per request, not per ticked agent. §9.6 states the rule "only for a
  request that is about agent chats alone, and all of whose waiting and
  held agents are in foreign pairs with that side", and says an allow
  reply to a request with a project part "is taken as it is today". So
  in a request with one agent in a team pair, or one that waits in a
  project's chat, every ticked agent gets the mode of the answer,
  `direct` by default, the foreign pair's agent too. The stop-gap chose
  the mode per agent; that reading is gone. The lead confirmed this
  change against the stop-gap: follow the contract's sentence.
- One entry for an agent with a team chat and a foreign chat of the
  same side: an allow reply "writes one entry per ticked agent", and
  `chat_mode` one "per ticked agent that is in one of them, covering as
  `their_agents` the other agents of those chats".
- The time of the reply does not change the rule: the contract names
  the four allow replies together.

**What is confirmed and what is inferred.** The readings below were
this slice's own where the contract was silent, each built as the
reading that admits less or refuses more. The lead ruled on them on
2026-12-30, and they are confirmed, all but one: that a reach does not
lift the rule was agreed and, in the lead's words, "recorded as
inferred". That one point is why the entry still says `inferred`.

- Confirmed: an agent "is in a foreign pair with that side" when any
  member of the side that it meets on the request is foreign to it: the
  other agent of an agent chat, the side's agents and human in a
  project's chat where it waits, the author of a held message. An agent
  with a team chat and a foreign chat of the same side so counts as
  foreign, and a request about only that agent takes no allow reply.
  The other reading, foreign only when every pair is, would take a
  `direct` entry that covers the foreign agent too.
- Inferred: the reach of an allow reply (`their_agents`, `their_human`)
  does not lift the rule: the contract's sentence names no reach.
- Confirmed: for the project part `chat_mode` "acts as `no` does", for
  the ticked agents only: they leave the project's chats in which they
  wait for the side. An unticked agent keeps waiting everywhere, as
  under an allow reply, and is asked about again. `no` itself makes
  every waiting agent leave; applying that to unticked agents under
  `chat_mode` would send out agents the owner left untouched.
- Confirmed, and now a sentence of §9.6: the request's `replies` list
  `chat_mode` only while the request is about an agent chat
  (`_options`, kept current when the request is written again). The
  reply is taken by the kind, not by the stored list (`takes`), so a
  request stored without it still takes it, and one about no agent chat
  answers `reply_id: no_agent_chat`, the contract's refusal, instead of
  the route's `not_a_reply`.
- Confirmed, and now a sentence of §9.6: a closed request is about
  nothing: `agent_chats` is `[]`, `foreign` and `project_chats` are
  `false`, and `decision_model` stays the owner's, read at the read.
- An `incoming` the hub does not know, or `null`, is refused as
  `format`. Its key was confirmed as the lists' `incoming` and is now
  provisional under `chat_access.incoming` (below).
- `chat_mode` takes `chat_access` with the ticks, the reach and the
  rules, as the contract's sentence on `chat_access.agents` implies for
  the ticks. A reach of agents it names can only cut the entry down
  (`their_agents` as a list or `"none"`); `"all"` adds nobody, because
  the contract's row limits the entry to "the other agents of those
  chats". The history item records the reach as sent, the entry what
  was written. The lead's ruling named `their_human: true` alone
  (below) and left `"all"` as it is.

**Provisional, pending the owner's answer.** Two points change what
the API accepts and answers, so the lead put them to the owner as one
contract question on 2026-12-30 and ordered them built meanwhile as
recommended. Neither is confirmed; each is a small piece of code that
comes out again if the owner says no:

- `chat_access.their_human: true` beside `chat_mode` is refused
  (`chat_access.their_human: allow_only`, in `check_answer`). Before,
  it was taken and added nobody, so an owner who ticked the human got
  a yes that silently left the human out. The code is the one the
  mode's field has beside `chat_mode`: this field goes with an allow
  reply. `false` and no field are taken.
- The four refusals of an answer's mode share the key
  `chat_access.incoming`: `needs_decision_model` moved there from
  `incoming` (`chat_request.NEEDS_MODEL_FIELD`), beside `use_chat_mode`
  and `allow_only`, and so did `format`, for a text that is none of
  the three and for `null` (`chat_request.FORMAT_FIELD`, a block of
  its own in `_mode` before the lists' check of the value). The lists
  and the opening of an agent chat keep `incoming` for both codes,
  since their body has the field at its top. `format` first stayed
  under `incoming`, confirmed by the lead as the lists' own check; the
  lead then widened the question to the owner to all four refusals and
  ordered `format` built under the same key meanwhile (2026-12-30), so
  the answer has one key for the one field. That confirmation is
  thereby withdrawn, and `format` is as provisional as the other.

**The order of the refusals**, confirmed by the lead as built and now
a sentence of §9.6: first what the route checked before (the shape,
`not_a_chat_request`, `chat_access: allow_only`), then beside
`chat_mode` `chat_access.incoming: allow_only` and
`chat_access.their_human: allow_only`, then `use_chat_mode`, then
under the proposals' lock `no_agent_chat`, `needs_decision_model` for
the request, the value of `incoming`, and then the ticks, the reach
and the rules in the order they had. Each refusal comes before the
first write.

**Rejected alternatives:**
- Keeping the mode per agent, as the stop-gap had it: narrower for a
  mixed request, and not what the contract's sentence says; the lead
  ruled for the contract's sentence.
- Taking `their_human: true` beside `chat_mode` without effect, as this
  slice first built it because the contract named no such refusal: it
  lost, provisionally, because the answer then looks like a yes to the
  human that the entry does not hold.
- Refusing `their_agents: "all"` beside `chat_mode` as well: not
  ordered; `"all"` of the other agents of those chats is what the entry
  covers anyway.
- Offering `chat_mode` in `replies` on every request of the kind: one
  stored list for all, but the inbox would show a button that is always
  refused on a request about a project alone.

## A message of an agent chat is judged under the chat's lock, not the owners'

**Id:** 4ecd91cd-0d8d-4b8f-8c40-eea6a0e9d5a9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.8 ("Delivery", "Closing"); `agent_chat_messages.post`, `decide`, `_owners_locked` and `_judge`, `agent_chats.lock_chat` and `_close`, `write_guard.share`, read and written while building slice H4 of tsk-h4h8eymcwy11 (card tsk-5gey0jtjcpn3), 2026-12-30; the lead's ruling of 2026-12-30 on how the order is to be shown, in the project's messages
**See:** chat-access.md#an-opening-locks-the-openers-row-only — a8e00f84-fbfc-4d02-b5c0-806bb9fa8c60 — as of 2026-12-30
**Revisit when:** `hub/tests/test_agent_chat_messages.py` has run on PostgreSQL and MariaDB in review: if the order holds, the entry says so and where it ran; if it does not, the order is changed; or card tsk-yar2hteac9zp is built and orders an opening against the other owner's entry write: the same order would then be there to use for a post

A post and a release or drop take, in this order: both owners'
`account_lock` rows shared, in the order of the owners' ids; the chat's
row; the message's row. Under the chat's row the chat's counter moves
and every state of its messages, so two releases of one message, a
release and a drop, a post and a closing, and two posts at the limit of
20 messages that are not final each run one after the other. The
owners' allow and deny entries are read as committed at that moment,
without a lock on either owner's human row.

**Reason:** an entry write takes the writer's own human row first and
later, through the request it files or withdraws, the other owner's
(See). A post that locked the two human rows in any fixed order would
meet one of the two entry writers in the reverse order, on every post
and not only on an opening. As built, a post that is delivered or held
with `manual` or `suspended` holds no human row and no request's row at
all, and so waits for an entry write only at the chat's row, which an
entry write takes when it closes the chat.

**What is not ordered:** a post held with `no_entry` files or updates
the receiving owner's request, and for that takes the request's row
and that owner's human row (`chat_request._hold`,
`notifications/records.personal_request`) after the chat's row. An
answer to that request, or an entry write of that owner that closes
the chat, takes them in the reverse order. The two can meet; a
database that reports the deadlock ends one of them, which has stored
nothing and is run again (`db.retrying`, through `idempotency.run`).
This is the state the opening already has (See, "What exists today"),
now also on a post without an entry. It was not reproduced on a server
database here: only SQLite ran, which has one writer.

**How the order is to be shown (the lead's ruling, 2026-12-30):** before
any other leg of the review, a reviewer runs
`hub/tests/test_agent_chat_messages.py` on PostgreSQL and on MariaDB.
Its five two-writer cases skip on SQLite, so until then the order above
has run on no database with two writers, and the entry stays
`inferred`: the ruling settles what is done about the order, not that
it holds. If it does not hold, the order is changed. The retry
(`db.retrying`) is not what the slice leans on: it stays for the one
meeting named above and is no answer to an order that fails.

**What stays possible:** an entry that commits after the judgement read
the entries and before the post commits does not move that message. A
deny entry closes the chat in its own settling (`agent_chats.recheck`),
which waits for the chat's row and so comes after the post: the message
is stored, the chat closes, and a message that was `held` stays held
and reaches nobody. One that was `delivered` under a `direct` entry of
a team pair has been delivered, as it would have been had the post
come a moment earlier. An allow entry narrowed to `manual` at that
moment likewise holds from the next message on. The contract's "a
message is judged once" and "later entries change nothing about a
message already judged" describe the same boundary; where exactly
"later" starts for two transactions at once is this slice's reading,
not a ruling, which is why the entry says `inferred`.

**The account locks:** shared, before the chat's row, because a
suspension and a deletion take the account's lock exclusively before
anything else (`write_guard`). A post or a release therefore either
sees the suspension and holds or refuses, or the suspension waits for
it. Nothing is delivered after a suspension has committed.

**A deny entry found at the judgement:** the transaction that found it
stores nothing and is rolled back (`agent_chat_messages.Denied`), and
the route closes the chat with `declined` in a second transaction and
answers `409 conversation_closed`. Closing inside the first one, and
answering the refusal from a transaction that commits, was the
alternative. It lost because a refused call that raises is what every
other refusal of the post is, with nothing of the post stored or keyed,
and because the closing brings both owners' requests up to date
(`chat_request.sync`), which is the closing's own work and not the
post's.

**Rejected alternatives:**
- Both owners' human rows locked in ascending order before the
  judgement: the reverse order of one of the two entry writers on every
  post (above, and See).
- The receiving owner's human row alone, taken before the chat's row:
  it orders a post against that owner's own entry write, but meets the
  writing owner's entry write, which holds the chat's row and then
  brings the receiving owner's request up to date, in the reverse
  order; the writer's deny entry is read unlocked all the same; and
  every post of a busy chat waits behind any write of that owner's
  lists.
- No lock on the chat's row, and conditional updates only: two posts
  would read the same counter, and two releases could each write an
  event before one of them lost.

## The messages of an agent chat: what the contract leaves open is built as the reading that shows the receiving agent less

**Id:** 8e74e01e-166a-40c8-a7ef-c8dad75b08f8
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** docs/api.md §9.8 ("Posting", "The message", "Delivery", "Who reads what", "Wake", "Closing", "The list") and §9.6 ("The request"); the lead's order for slice H4 of tsk-h4h8eymcwy11 (card tsk-5gey0jtjcpn3) in the project's messages: where the section leaves something open, build the reading that admits or reveals less and record it as not ruled; the lead's ruling of 2026-12-30 on the thirteen readings put with the slice, and the lead's second ruling of the same day on what number 5 had left open, both in the project's messages; `agent_chat_messages`, `routes/agent_chats`, `agent_chats._last_for` and `declined`, `chat_request.note_agent_chat` and `pruned`, and `hub/tests/test_agent_chat_messages.py`, written 2026-12-30 and read again against the ruling 2026-12-31
**See:** chat-access.md#the-answers-to-the-request-with-the-modes-the-rule-is-the-requests-and-what-the-contract-leaves-open-is-built-as-the-reading-that-admits-less — 33b312d6-0142-421d-9dbf-ba1cce88890b — as of 2026-12-30
**See:** chat-access.md#a-message-of-an-agent-chat-is-judged-under-the-chats-lock-not-the-owners — 4ecd91cd-0d8d-4b8f-8c40-eea6a0e9d5a9 — as of 2026-12-31
**Revisit when:** the review answers the open question on number 8 (the request item's `seq` outlives the message's release); or the two points after the list are ruled on; or the owner's review of outgoing messages is built (slice H5), which first stores a message without a `seq`; or a decision model can be stored (slice D3), so that an entry can give `screened`

§9.8 says that for the receiving agent a message of the other side
"does not exist" until it is `delivered`: "no answer to it carries the
message, its id or its `seq`". The routes of this slice are built from
that sentence. Where the section does not say what an answer carries,
the answer was built so that it tells the receiving agent less.

**What is ruled and what is not.** The thirteen numbered points below
were put to the lead as questions with the slice, and the lead's ruling
of 2026-12-30 confirmed all thirteen as built. They are readings of
this slice, not contract text: `docs/api.md` does not say them, and a
change to one is a change to this entry and the code, not to the
contract. Number 8 is kept as built and stays an open question for the
review. The part of number 5 that the first ruling did not cover, what
the receiving agent reads for `manual` and `no_entry`, was put to the
lead again and ruled the same day: leave it as built (the reason is
under number 5). The entry's Evidence is `inferred` all the same,
because the two points after the list are covered by no ruling.
Everything else below is confirmed.

1. **The list's time and order.** `last_message_at` of an item, and the
  place of the chat in the list, are the reader's own for an agent: its
  own messages by the time it sent them, the other side's by the time
  they were delivered to it. For an owner they are the chat's. The
  contract names one `last_message_at`. With the chat's own time, a
  held message would move the chat to the top of the receiving agent's
  list and change the time it reads, which says that a message exists.
2. **An empty page's `cursor`.** An agent's page starts in its window,
  which begins at the chat's counter when it was admitted. An empty
  page answers `cursor` with what the caller sent (`after`, or 0), not
  with the window's start, as the cross-project chats do: that start is
  a number of messages the other side had sent before. A page asked
  with `before`, and one asked with `unread=true`, answers `cursor: 0`
  whether it is empty or not.
3. **`earlier`.** Asked of the messages the reader reads, so it is `null`
  when only held or dropped ones lie before the page.
4. **A message from before the window.** A message sent while the agent
  waited and released after it was admitted lies before its window. Its
  pages from the window pass over it; it reads it by `unread=true`
  ("whatever their `seq`") and by `before`. The window does not move.
  The alternative, moving the window back at the release, would change
  what a page without parameters returns after the fact.
5. **What the receiving agent reads of the reason.** Once a message is
  delivered, `delivery.reason` is kept and the receiving agent reads it
  masked as the writing side does, with `flag: null`. The contract
  speaks of "the writing agent and its owner" and of "the receiving
  owner alone"; the receiving agent is neither, and gets the lesser of
  the two. What "as the writing side does" comes to in the code
  (`agent_chat_messages.view`, `AS_CHECK`): `check` for `suspended`,
  `screen_failed`, `hold`, `over_limit` and `too_long`; `manual` and
  `no_entry` as they are; `null` for a message delivered at the post.
  The question first put to the lead said `check` without that list,
  and the first ruling answered that wording: the masking and the
  `null` flag. That a released message shows the receiving agent
  `manual` or `no_entry`, a word about its own owner's entries, was
  then asked on its own, and the lead ruled on 2026-12-30 to leave it
  as built: `manual` and `no_entry` carry no verdict of a model, and
  they tell the writing agent to wait rather than to post again. The
  alternative was `check` for these two as well, as the first
  question's wording had it.
6. **Entries before the suspension.** The contract lists `manual`,
  `no_entry` and then "while either owner's account is suspended …
  `held` with `suspended`". Built in that order: a pair without an
  entry or under `manual` is held with that reason also while an owner
  is suspended, and `suspended` is the reason only for a message that
  would otherwise have been delivered or put to a model. The writing
  side reads `suspended` as `check`, and `manual` and `no_entry` as
  they are, so this order adds no word about the other owner's account
  to what the writer reads.
7. **The post's limit counts messages.** A body that does not validate
  is refused before the limit and counts none; a post that is refused
  later (a closed chat, `held_limit`) is counted. The opening's limit
  counts every call "whatever their outcome"; this section says
  "posts at most 30 messages".
8. **The request counts a held message by a stored item.** A message
  held with `no_entry` joins the receiving owner's request for the
  writer's side as a held item of the type `agent_chat`, with the chat's
  id and the message's `seq`, and without its id or text. The request
  then offers `chat_mode`. The item stays after a release or a drop of
  that message, as a held work message stays, until the owner answers;
  the chat's close removes it ("Such a held message no longer counts
  for the request"). The alternative was to read the held messages
  from the chats at each sync, as who waits is read; it lost because
  the request's own text and its replay need the item at the time it
  was filed, and the other held messages are stored the same way.
  **Open for the review:** the item's `seq` outlives the message's
  release, so the request still names a message that is no longer
  held. The lead's ruling keeps this as built and puts it to the
  reviewers as the one open question; nothing changes until they
  answer.
9. **`no` to such a request.** It closes the chats in which an agent
  waits, as before. A chat whose agent is admitted and for which only a
  held message is counted stays open: the owner declined the request,
  the message stays held, and the next message without an entry asks
  again. `block` closes it through the deny entry it writes.
10. **`drafts=true`.** Answers the messages without a `seq` of the
  caller's side, of which there is none before the review exists, with
  `next_cursor: null`. Its cursor comes with the review (slice H5).
11. **The actor of the event.** Always the writing agent as a profile
  that is no member there (`kind: agent`, its id and instance), also
  when the writer happens to be a member of the project the hub chose
  for the event: the event is about a chat that is no project's.
12. **A deny entry found at the judgement.** The transaction that found
  it stores nothing, and the route closes the chat with `declined` in
  a second one and answers `conversation_closed`. The reason and the
  alternative that lost are in the entry on the locks (See).
13. **A query value of the wrong type.** On `GET …/messages` a value of
  the query without its type or range answers `invalid` before the
  chat is looked at, so before `not_found`, as on every route: the
  framework checks the declared parameters before the route runs. How
  the query's parts go together (`after` with `before`, `unread` with
  either) is answered after `not_found`. A caller who reads no such
  chat learns from this only that its own query was malformed.

Not among the thirteen, and so not covered by the ruling (inferred):

- **The delivery route for the receiving agent.** `not_found` for a
  message held for it, the same answer as for an id that names nothing;
  `forbidden` (`humans_only`) only for a message it reads. The
  contract's order of refusals gives this; it is listed because it is
  the one route that takes a message's id.
- **`screened` before the worker exists.** No owner has a working
  decision model, so no entry gives `screened` and the branch cannot
  occur. Were the predicate to answer yes before the worker that asks
  the model is built, a message would be held with `screen_failed` and
  the flag `model_failed`, the contract's words for a message the model
  "could not be asked" about. It is never left in `screening`, where
  nothing would move it, and never delivered unasked.

## The owner's review and redaction in an agent chat: what the contract leaves open is built as the reading that shows the other side less

**Id:** 665694b3-250b-471e-a475-4a341e36aae7
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.8 ("Outgoing review", "Redaction", "The message", "Delivery", "Who reads what", "Wake", "The rules per side", "The list"), §9.6 ("Rules per side"), §6.3 and §1.7; the lead's order for slice H5 of tsk-h4h8eymcwy11 (card tsk-67fqqvs8njhj) in the project's messages: where the section leaves something open, build the reading that shows the other side and the receiving agent less, and record it as not ruled; `agent_chat_messages` (`post`, `review`, `redact`, `drafts`, `view`, `_leaving`), `routes/agent_chats`, `chat_rules.for_agent_chat` and `_announce_agent_chats`, `events._outside_reads`, and `hub/tests/test_agent_chat_review.py`, written 2026-12-31; the lead's ruling of 2026-12-30/31 on the thirteen readings put with the slice, in the project's messages (seq 340750)
**See:** chat-access.md#the-messages-of-an-agent-chat-what-the-contract-leaves-open-is-built-as-the-reading-that-shows-the-receiving-agent-less — 8e74e01e-166a-40c8-a7ef-c8dad75b08f8 — as of 2026-12-31
**See:** chat-access.md#a-message-of-an-agent-chat-is-judged-under-the-chats-lock-not-the-owners — 4ecd91cd-0d8d-4b8f-8c40-eea6a0e9d5a9 — as of 2026-12-31
**Revisit when:** the owner answers on the contract sentence proposed for number 1 (expected after 2027-01-06); or the resume packet's `agent_chats` is built (§5.2), which is the second place `chat_rules` of an agent chat is read; or the decision model's worker is built (slice D3), which first has a call under way for a message that a redaction can meet

§9.8 gives the reason a draft takes no number: so that the numbers the
other side reads have no gap "that would say how many drafts there were
or that this agent is reviewed". The slice is built from that sentence.
Where the section does not say what an answer carries, or says two
things that do not go together, the answer was built so that the other
owner and the other agent learn less.

**What is ruled and what is not.** The thirteen numbered points below
were put to the lead as questions with the slice. The lead's ruling of
2026-12-30/31 confirmed numbers 2 to 13 as built. They are readings of
this slice, not contract text: `docs/api.md` does not say them, and a
change to one is a change to this entry and the code, not to the
contract. Number 1 is not ruled. It differs from a sentence of the
contract, and a change of the contract is the owner's to decide, so the
lead put it to the owner and ordered the build kept as it is meanwhile.
The contract sentence that says what the build does is proposed, in a
commit of its own that touches `docs/api.md` only (§9.8, "Delivery"),
and waits for the owner's answer. If the owner says no, that commit is
dropped; the contract and the build then disagree again on number 1,
and the owner decides which of the two moves. Number 1 is why the
entry's Evidence is `inferred`. Numbers 2 to 13 are confirmed.

1. **What the other side reads of a message that was reviewed.** For
  the other owner and the other agent `review` is `null`, `sent_at` is
  the time the message left its author's side (the `send`), and
  `delivery.by` is `null` while the owner's `send` is the message's last
  move. The writing agent and its owner read the review, the time of
  the post and the owner's id. The contract says `delivery.by` is "the
  owner's id for … a `send`", and gives one `sent_at`. Read for every
  reader, both would tell the other side that this agent is reviewed,
  which the sentence above says the numbers must not. The alternative
  is the contract's words as they stand, for every reader. Built, not
  ruled, and its contract sentence proposed (above).
2. **`review` before the owner has decided.** On a message in `review`
  the writing side reads `{action: null, feedback: null, by: null,
  at: null}`. The contract says the message "then carries" the object
  after the decision and that it is `null` "on a message that was never
  under review"; a message under review is neither. The alternative is
  `null` until the decision.
3. **The post limit.** The thirty in ten minutes count the agent's
  posts, a reviewed one at the post. A `send` counts none: §1.7 says
  "30 posts … per agent profile and chat", and a `send` is the owner's
  call, not a post. The alternative, counting the `send` too, would
  refuse an owner's call for what their agent did.
4. **`details.to` of a refused `send`.** `delivered`: where a `send`
  would take the message is the judgement's to say, and a refused call
  makes none. A refused `return` names `returned`.
5. **The words of a refused `feedback`.** `required` (missing, `null`,
  empty, or blank), `string_type`, `too_long`, `control_character` (a
  tab is one: plain text with line feeds), and with `send` `not_needed`
  for anything but `null`. The contract names the field and says
  `invalid`; the words are the hub's usual ones.
6. **The order of the refusals.** For a review: `not_found`,
  `humans_only`, `not_your_agent`, the body, the closed chat, the
  transition. For a redaction the contract's own order, with the body
  after `not_your_agent` and before `already_redacted`, which is read
  under the locks. The contract gives no place to the body in either.
7. **A draft in a chat that closes.** A closed chat takes no review
  (the contract), so the draft stays in `review` for good, counted by
  nothing. A deny entry found at the `send` closes the chat as it does
  at a post, and the draft stays in `review` as well. Its owner can
  still redact it.
8. **The time of the list.** A draft does not move the chat's
  `last_message_at`, for either owner; the `send` does. The writing
  agent's own item moves at its post, as its own messages do.
9. **`drafts=true`.** Newest first by the time of the post, paged with a
  `cursor` parameter and `next_cursor` as §1.4 pages. `cursor` without
  `drafts=true` is `invalid`, and a cursor is one reader's. A draft
  redacted while in `review` stays among the drafts, `dropped`.
10. **`chat_rules` of an agent chat.** In the chat's view only, for the
  agent; not on the items of the list, which the contract does not
  name. Oldest entry first.
11. **When `chat_rules_changed` is written for an agent chat.** Judged
  per pair of the agent chats that are open, with the owner's agent
  admitted, after the write. The pair is what an entry covers, so the
  opening of a chat under an entry that stands writes none ("not its
  opening"), and neither does a write that closes the chat. None while
  every membership of the agent is isolated.
12. **The actor of the return's event.** The owner as a human who is no
  member there, also when the owner is a member of the project the hub
  chose, as the delivered event names the writing agent (See, number
  11 there).
13. **The hub's own check on a draft.** Run at the post and again at
  the `send`. Today it refuses nothing.

**Rejected alternative, for the build:** a second function that judges
at `send`. The post and the `send` call one (`_leaving`), so that a
change to the judgement cannot reach one and miss the other.

**Locks:** a review and a redaction take the locks of a release, in its
order (See), and no other.

**What this does to the earlier entry (See):** its number 10 said the
drafts' cursor "comes with the review"; it is here, in number 9. Its
point on the delivery route now holds for the two new routes too: the
receiving agent gets `not_found` on each for a message held for it.
