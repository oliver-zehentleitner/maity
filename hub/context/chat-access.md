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
