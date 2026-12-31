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
**Source:** the lead's ruling in the project's messages, 2026-12-29, on a question raised while building card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11); the reachable state from reading `agent_chats.membership_ended`, `agent_chats.open_chat`, `routes/members.apply_remove` and `routes/agents.delete_profile`, 2026-12-29; re-checked and kept by the lead's ruling in the project's messages, 2026-12-31, once the sweep of card tsk-np4ct2srh2zj was built
**See:** chat-access.md#the-agent-chats-tables-come-in-one-revision-and-the-pairs-one-open-chat-is-the-databases-rule — 33ccef65-37a3-406a-bccf-adf4d44bfeec — as of 2026-12-29
**See:** chat-access.md#a-sweep-closes-an-agent-chat-whose-agent-holds-no-membership — c002db6f-778a-48ff-8d4c-72a959340031 — as of 2026-12-31
**Revisit when:** a profile's deletion comes to take its locks in another order, or the sweep that closes what this leaves (See) is removed or stops running every minute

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
memberships the same way, without a lock on the profile. The sweep of
card tsk-np4ct2srh2zj closes the agent chats this state leaves open, in
the worker's pass every minute (See); §9.8 names that bound.

**Re-checked, 2026-12-31:** the sweep's building triggered this entry's
review. The lead kept the decision as it stands: no lock on the profile
row, and the sweep closes what that leaves.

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
**Status:** active
**Evidence:** inferred
**Source:** the lead's ruling in the project's messages, 2026-12-29, on a reviewer's note on the pull request of card tsk-hrfndky5v6xh (slice H2 of tsk-h4h8eymcwy11); docs/api.md §9.6 "The request" and "In a project nothing changes", §9.8 "Not built yet"; three readings of this slice's own, written while building the ruling, 2026-12-29, and not ruled
**See:** chat-access.md#one-judgement-for-a-chat-in-a-project-and-for-a-pair-with-no-project-and-an-entrys-mode-read-inside-it — 7451d0c3-93bd-4cc8-bc7b-92d36202d2ff — as of 2026-12-29
**Revisit when:** the slice that builds `chat_mode` and the refusal of an allow reply for a foreign pair (H3, card tsk-vqrqfrcb741m) is built, or one of the three readings below is ruled on

An allow reply (`allow_always`, `allow_day`, `allow_hour`) writes one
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

## A sweep closes an agent chat whose agent holds no membership

**Id:** c002db6f-778a-48ff-8d4c-72a959340031
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-np4ct2srh2zj (follow-up to slice H2 of tsk-h4h8eymcwy11), which left the place, the cadence and the batch to the build; the lead's rulings on the built sweep in the project's messages, 2026-12-31 (seq 341017), on a chat of two deleted accounts, 2026-12-31 (seq 341065), and on the cadence of the read for two deleted accounts, 2026-12-31 (seq 341140); docs/api.md §2.9 and §9.8 "Closing"; the lock orders and the indexes from reading `agent_chats.py`, `chat_request.py`, `account_deletion.py`, `not_listening.py`, `worker_runs.py`, `jourfixe/worker.py` and `tables.py`; written while building the card, 2026-12-31
**See:** chat-access.md#the-end-of-a-membership-closes-an-agent-chat-without-a-lock-on-the-profile — 1cd73b36-21d9-4bea-9f99-d41812e3421c — as of 2026-12-31
**Revisit when:** the pass of `not_listening.Worker` changes its interval or stops waiting out a maintenance window, the hourly part of the jour fixe's worker that the removal copies changes how it claims or times its pass, a profile comes to change its owner or an account's deletion to keep a profile (the query below relies on neither), a deleted account's row comes to be removed (the read of two deleted accounts finds the owner by it), a table comes to name an agent chat or its messages that `agent_chats._remove` does not delete from, or the test of two deletions at the same moment fails or is skipped on the server databases

`agent_chats.sweep` closes each open agent chat one of whose agents
holds no active membership: with `account_deleted` when an owner's
account is deleted, and else with `membership_removed`. An open chat
both of whose owners' accounts are deleted is among them and is removed,
as the second deletion does (§2.9). It runs as one
more step of `not_listening.Worker`, the pass every minute that already
runs the chat access sweep, each step in its own `try`. A pass reads
until it finds no more, 100 chats a read in the order of their ids, and
closes each chat in a transaction of its own. A closed chat of two
deleted accounts is removed by a pass of its own,
`agent_chats.remove_of_two_deleted`, which the same worker asks for once
an hour under a claim of its own. Neither adds a setting, a thread or a
revision.

**What is confirmed and what is inferred:** eight points are the lead's
rulings of 2026-12-31 and confirmed: the one-minute worker is the place;
the bound's wording, "about a minute while the hub runs and no
maintenance window does"; a deleted account's chat is closed by the
sweep with `account_deleted`; no index in this branch; a chat of two
deleted accounts is removed as at the second deletion; the closed chats
of two deleted accounts are removed too, by a read kept to those rows;
the deleted owner's request keeps the deletion's withdraw reason; that
read runs once an hour, with a constant and its own claim among the
worker runs, and no setting. The
rest is the build's reading of the code and not ruled, which is why the
entry says `inferred`: the lock orders, which were not observed on a
database with row locks; the batch and the transaction per chat; that
the membership condition alone finds every deleted account's chat; how
the read of two deleted accounts is served; which worker's hourly part
the claim and its clock were copied from, with its first run five
minutes after a start; and that two deletions at
the same moment leave a closed chat. For that last point a test forces
the two deletions to meet
(`test_two_deletions_at_the_same_moment_leave_a_closed_chat_and_the_sweep_removes_it`),
but it needs two writers and is skipped on the local test database,
which has one and is the only one it was run on while this was written:
until it has run on PostgreSQL or MariaDB the state is read from the
code and not shown.

**The bound:** a chat left open by two ends at the same moment is
closed by the next pass: about a minute, while the hub runs and no
maintenance window does (the worker waits a window out), and as long as
the close of that chat does not fail.

**Reason:** the state is rare and harmless for a minute (the agent has
no credential left), so it needs no cadence of its own. This worker has
the cadence the contract already names for its other passes, is claimed
once per interval among several pods (`worker_runs`), and its chat
access sweep is the nearest relative: the same tables' neighbours, the
same `events.transaction` and `db.retrying` per unit of work. One
transaction per chat, because a close withdraws a request under the
other owner's row lock, and one chat's failure or deadlock must not
undo or stop the others.

**The close:** the same as at a membership's end (`_close_all`: the
conditional `UPDATE`, then both owners' requests brought up to date),
after the chat is read again in the closing transaction under its row
lock: a chat that closed in between is left, and so is one whose agent
holds a membership again. The lock order is the chat's row, then the
owners' human rows where a request is filed or withdrawn, which is the
order of every other close without the project's lock in front. The
memberships are read without a lock on the profile, as the close at a
membership's end reads them (See), so the same two ends can still meet
the sweep's own read; the next pass then closes what this one left.

**The query and its index:** one statement finds the open chats: open rows
of `agent_chat` joined to their participants, with no active membership
for the agent. No index of the agent chats' revision starts with
`is_open` (`uq_agent_chat_one_open` has it last,
`ix_agent_chat_created_by` second), so the database reads `agent_chat`
or one of those indexes whole, closed chats included, once a minute;
the participants come by their primary key. The memberships of an agent
are found by `agent_id`, for which PostgreSQL has no index (MariaDB has
the foreign key's): the same read `_has_membership` already makes at
every opening and removal. An index was not added with the sweep: the
card says no migration, the cost is one scan of a small table, and the
lead ruled that the index is a card of its own. That card added
`ix_agent_chat_open`; this paragraph describes the read as it was
before it ("Two indexes for the agent chat sweep's reads", below).

**A deleted account's chat:** an opening by the other owner that
commits while an account is being deleted can leave the chat open. The
sweep closes it with `account_deleted`, as §9.8 names an account's end,
"never `membership_removed`", through the close the deletion itself
uses (`_close_all`, no closer named). The first build left such a chat
open, because the card named the one reason `membership_removed`; the
lead ruled for closing it. The reason is decided in the closing
transaction, after the chat's lock: the memberships are read first and
the accounts after, so a deletion that commits between the two reads is
seen as a deletion. The query has no condition on the account: a
deletion deletes the account's profiles and with them their every
membership, and a profile never changes its owner, so the membership
condition finds each such chat. The deleted account's own request was
withdrawn by the deletion already, with the text of its other personal
requests and not the text a close writes; the sweep does not touch it.

**Two deleted accounts:** a chat both of whose owners' accounts are
deleted is removed by the sweep, open or closed, through the function
the second deletion removes it with (`agent_chats._remove`): the chat's
messages, its read marks and its two participants, then the chat's own
row. The lead ruled so on 2026-12-31. Before the ruling the build closed
such a chat with `account_deleted` and kept it, the reading that deletes
less; the ruling replaced it and names §2.9 as its reason, which says
the chat is removed once the second owner's account is deleted too.

**Why closed chats too:** two deletions at the same moment each read the
other account as it was before. Each then closes the chat, the first to
commit with effect, and neither removes it, since removal is for a chat
whose other owner is read as deleted. What is left is a closed chat of
two deleted accounts, which the read of the open chats never finds. So
there is a second read: the chats whose two participants' owners
are both deleted, whatever their state. Whether this is shown or read
from the code is said above.

**That read and its cost:** it starts from the participants, one row a
chat, and looks up each owner's account by its id; a participant keeps
its owner's id and a deleted account keeps its row, which is how the
owner is still found. No index names a deleted account, so the database
reads through the participants' rows, or through the accounts and then
`ix_agent_chat_participant_owner`: a second scan, beside the one
of `agent_chat` above, that grows with the chats kept and not with the
open ones. It was first built into the pass every minute, where a pass
that found nothing made two reads; it now runs once an hour (below), and
a pass every minute that finds nothing makes one read.
The card of the indexes added `ix_human_deleted_at` for this read; what
that index does and does not do for it is in the entry below.
The decision is made again under the chat's row lock, from the accounts
read there: both deleted removes, one deleted closes an open chat and
leaves a closed one. The removal locks the chat's row first, as every
step of the sweep does, and then deletes in the order of the second
deletion; it locks no account's row, and no request is left to bring up
to date, since both accounts' requests went with their deletions.

**The read for two deleted accounts runs once an hour:** the lead ruled
on 2026-12-31 that this read runs once an hour, with a constant
(`agent_chats.REMOVAL_INTERVAL`, 3600 seconds) and its own claim among
the worker runs (`agent-chats-removal`), and no setting. The ruling's
words are the cadence, the constant, the claim and no setting; its
reasons are recorded here as they came with the task of building it,
not quoted from the ruling: a read of every chat's participants once a
minute must not ship; the index of the follow-up card
(tsk-xmydf76tyjf4) is not used for this read on one of the databases,
so an index alone does not make the read cheap everywhere; and nobody
reads a chat of two deleted accounts, so an hour costs nothing. What an
hour does not delay: an open chat of two deleted accounts. Neither of
its agents holds a membership, so the read of the open chats finds it
every minute, and the decision under its lock removes it; only a closed
one waits for the hour.

How it runs is the build's reading, not ruled: it copies the hourly
part of the jour fixe's worker (`jourfixe.worker`, the redactions).
The worker asks in its tick, after its pass and not in a maintenance
window, by a clock of its own process; the first time five minutes after
its start (`REMOVAL_FIRST`), then an hour after each pass that ran. The
pass itself runs under the claim: where the claim is kept in the
database, one pod runs it an hour for the installation, also across a
restart, and a refused pod asks again at its next tick; on the other
databases nothing is claimed and the process's clock alone keeps the
hour, so a restart runs it again after five minutes. A pass that fails
as a whole is logged and counts as run: the next is an hour later, not
at the next tick. Its failure does not stop the pass every minute, nor
the reverse.

**The request's reason, accepted:** when the sweep and not the deletion
ends the chat, the deleted owner's own request was withdrawn by the
deletion with the text of the account's other personal requests ("the
account was deleted"), not the text a close writes ("withdrawn"). The
lead accepted the difference on 2026-12-31; the tests pin both texts.

**Rejected alternatives:**
- Closing a chat of two deleted accounts and keeping it: built first,
  replaced by the ruling above.
- One statement for both reads: the open chats' read would then also
  have to look at every closed chat's owners, which widens what the
  common pass scans; two statements keep the first as it was.
- Leaving the closed chats of two deleted accounts to a later card: the
  lead ruled to take them here, with the read kept to those rows and
  its cost said in the pull request.
- Closing at an owner's read of the chat or of the list: no worker at
  all, but a `GET` that writes and withdraws a request, a bound that is
  only "when someone looks", and the request of the other owner would
  stay open until then although nothing waits for it.
- The read for two deleted accounts every minute, with an index alone
  to make it cheap: rejected by the lead's ruling on the cadence; the
  index is not used for this read on one of the databases, and the read
  would go through every chat's participants once a minute there.
- A setting for that read's interval: the ruling says a constant.
- A worker of its own, or an hourly one (the retention sweeps), for the
  closes: a new thread and claim for one statement a pass, or an hour's
  bound on an open chat in workers that have nothing to do with chats.
- One transaction for a whole batch: fewer commits, but one failing
  chat would undo the others, and the human rows of many owners would
  be held together.
- A fixed number of chats per pass, the rest in the next: the card's
  guarantee is that one run leaves no such chat, so a pass reads on.
- A lock on the profile row before the read again: the See entry's
  reason holds here too, and it would not stop a join, which is what
  gives an agent a membership again.

## Two indexes for the agent chat sweep's reads

**Id:** 71893a03-9770-48cc-a683-ddb869be2295
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-xmydf76tyjf4 (follow-up to the sweep of card tsk-np4ct2srh2zj); the lead's rulings in the project's messages, 2026-12-31: the index `(is_open, id)`, a recommendation and no measurement for `membership.agent_id`, and that the read of two deleted accounts gets an index in the same revision or, where none can serve it, a proposal to run it less often, and, 2026-12-31 (seq 341140), that it runs once an hour; the statements from reading `agent_chats._left_open`, `_of_two_deleted` and `_memberships_of`, the indexes from `tables.py` and the revisions; SQLite's plans from a local run on SQLite 3.46.1 over 39 chats and 40 accounts, 2026-12-31
**See:** chat-access.md#a-sweep-closes-an-agent-chat-whose-agent-holds-no-membership — c002db6f-778a-48ff-8d4c-72a959340031 — as of 2026-12-31
**Revisit when:** a plan on PostgreSQL or MariaDB shows one of the two indexes unused on a table with many rows, the read of two deleted accounts shows up in a hub's load although it runs once an hour, `membership` gets an index that starts with `agent_id`, or MySQL/MariaDB support is dropped (then a partial index is possible)

Revision `20261231043310_chat_sweep_index` adds two indexes and
changes no statement: `ix_agent_chat_open` on `agent_chat (is_open,
id)` for the sweep's read of the open chats, and `ix_human_deleted_at`
on `human (deleted_at)` for the read of the chats whose two owners'
accounts are both deleted, which the sweep's removal makes once an
hour. It adds none on `membership.agent_id`.

**Not measured:** nothing here was run on PostgreSQL or MariaDB, which
could not be started where this was built: not the revision and no
plan. What is said about those two is read from the statements and
from how each database treats such a condition. SQLite's plans were
read from a local run; they say nothing about the other two.

**`(is_open, id)`:** the read asks for `is_open IS true AND id > :after
ORDER BY id LIMIT :n`. With `is_open` first the open chats stand
together, a closed chat's NULL apart from them, and `id` second gives
the order and the place to go on from, so a pass reads the open chats
it returns and not the closed ones. The lead named the two columns.
On MariaDB a secondary index holds the primary key anyway, so `id` adds
nothing there; PostgreSQL and SQLite need it named. SQLite searches the
index (`is_open=? AND id>?`), which a test pins for SQLite. Open for
MariaDB: whether its optimizer takes `is_open IS true` as a key lookup
the way it takes `is_open = true`. If its plan shows the index read
whole, the read can say `= true`, which finds the same rows under the
check that `is_open` is never false.

**`human (deleted_at)`:** the lead ruled that the second read must not
ship reading every chat's participants without an index. The column is
NULL on every account that is not deleted, and `IS NOT NULL` is a range
PostgreSQL and MariaDB can read from an index, so from the deleted
accounts they reach the participants by `ix_agent_chat_participant_owner`
and the other participant by the chat. Which side a planner starts from
is its choice by its statistics: the deleted accounts when they are the
smaller side, the participants in the order of the chats when those
are. The statement was left as it is, since both databases order an
inner join themselves. SQLite did not take the index in the local run,
with statistics and without, and neither when the condition was
written as a range (`deleted_at > 1970-01-01`): it walks the
participants in the order of the chats, which gives it the `ORDER BY`
for nothing. So on SQLite the index is declared and that read is as it
was. No other index of the project names a soft-delete column; this is
the first.

**What bounds the second read on every database:** running it less
often. A chat of two deleted accounts is read by nobody, so an hour
instead of a minute costs nothing anyone sees. This entry first
proposed it and did not build it; the lead ruled for it on 2026-12-31,
and it is built with the sweep (See): the read runs once an hour, with
a constant in `agent_chats` beside `SWEEP_BATCH` and a claim of its own
among the worker runs; no setting. `ix_human_deleted_at` stays: it
still serves that read where a planner uses it, now once an hour and
not once a minute, and where none does the read goes through the
participants' rows once an hour.

**`membership.agent_id`, not built:** both the sweep's read and
`_has_membership` ask for an agent's active membership by `agent_id`.
The models and the revisions declare no index that starts with it: the
unique constraint is `(project_id, agent_id, active)`, with it second.
MariaDB gives the foreign key to `agent_profile` an index of its own;
PostgreSQL and SQLite give a foreign key none, so they read
`membership` or that unique index whole (SQLite's plan: a scan of it
without statistics, a skip-scan over the projects with them). An index
`(agent_id, active)` would serve the three. It is left to a revision of
its own because of its downgrade: on MariaDB a new index that starts
with the column takes the place of the foreign key's own, and dropping
it is then refused while the key needs it (`persistence.md`, "A
downgrade drops a table whole, never its indexes first"), so the
downgrade has to drop and re-add the foreign key there, and that could
not be run here.

**Rejected alternatives:**
- A partial index (`WHERE is_open`, `WHERE deleted_at IS NOT NULL`):
  the smallest form on PostgreSQL and SQLite, but MariaDB has none and
  the hub keeps one schema for the three (`persistence.md`).
- `(is_open)` alone: enough on MariaDB, but PostgreSQL and SQLite would
  sort the open chats or read past those before `:after`.
- Writing the second read from the accounts, with the join order forced
  on SQLite: it would make SQLite start from the deleted accounts also
  on a hub with many deleted accounts and few chats, where the walk of
  the participants is the shorter read; a deleted account keeps its row
  for good, so that side only grows.
- A marker on `agent_chat` for "both owners deleted", indexed: one
  index read on every database, but a column two deletions at the same
  moment would have to set, which is the very state the read exists to
  find.
- The index on `membership.agent_id` in this revision, with the foreign
  key dropped and re-added in its MariaDB downgrade: a step on a table
  every request reads, in a revision that could not be run on MariaDB.
