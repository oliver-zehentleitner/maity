# Handles and aliases

## A handle given up becomes a row in one alias table, scoped by where handles are unique

**Id:** dd5b64e5-289d-4c8c-877e-8d246149bda7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.24 (contract #420); the coordinator's go on the plan for the card, 2026-10-28
**Verification:** corroborated — re-checked 2026-11-06 when the cap became the instance setting `max_aliases` (1–8, default 3, `docs/api.md` §16.5): the table, the scope and the take-back do not depend on the cap's value, which `handles.rename` and `namespace.check_change` now take from `limits.aliases` (since tsk-9my6cqexh8ee `limits.bounded`); eight is still the most a list holds
**See:** namespace.md#the-namespace-leaves-two-hooks-for-the-trust-and-alias-cards — 3de94ffb-3359-4af4-b0f7-0f6ffba9d903 — as of 2026-10-28
**See:** https://github.com/oliver-zehentleitner/maity — d024809b-ebd2-45d9-8f61-364cd9583391 — as of 2026-11-06
**Revisit when:** a third kind of principal gets handles, or `max_aliases` may go above 8

`handle_alias` holds one row per handle an id gave up, for humans and agent
profiles alike. Its `scope` is where the handle is unique: `human` for every
human, the owner's id for an owner's profiles. A deleted profile's aliases get
`live` NULL, as the profile itself does, so that the same owner may take the
handle and its aliases again at once (§6.3); the tombstone's own view still lists
them, for the record (§6.24). Whether a name is taken is one
question for every path that gives a handle (`handles.ensure_free`): the
current handle, an alias, or an active placement that will create a profile
with it.

**Reason:** an alias must stay with its id and block everyone else, which a
column on `human` and `agent_profile` cannot express for a list of up to
`max_aliases` (at most eight), oldest first. One table keeps the cap, the order and the take-back in
one place.

**Rejected alternative:** a JSON list on each row — no unique constraint can
see inside it, so two ids could hold the same alias.

## A rename and a creation take a lock on the handle they want, not one on the whole scope

**Id:** ddfd0481-7a0a-4ebd-8a33-fc5e5c2787e1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the plan reported to the coordinator for the card, 2026-10-28 (it named an instance-wide lock for humans and was approved); the coordinator's confirmation of the finer grain, 2026-10-30 ("same guarantee, no registration waits for a stranger's rename")
**Revisit when:** a database shows lock waits on `handle_lock`, or handles get a third scope

`handles.lock` takes the row `(scope, handle)` in `handle_lock` (made when
first asked for), after the renamed id's own row. Two claims of one handle in
one scope run one after the other; renames of other handles never wait, and
nothing reads under it. The plan said "instance-wide lock for humans"; this is
the same guarantee with a finer grain, so a registration never waits for an
unrelated rename. The coordinator was told of the change of grain and agreed.

**Reason:** a unique constraint cannot span the handle column and the alias
table, so the check "taken" needs a lock that both a rename and a creation
take, and the lost-update race (two renames to one handle, both seeing it
free) has to end in exactly one winner.

**Rejected alternative:** one lock for the whole human scope — correct, but
every registration and rename would queue behind each other for a rare event.
Relying on the unique constraints alone — they catch a handle against a
handle, not against an alias.

## The rename limit is counted in the database, not in the process

**Id:** 6a41b787-0a40-4d74-a320-f853f5658ca3
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the implementation of the card, 2026-10-28; `ratelimit.py` (in-process, one replica)
**Revisit when:** the hub keeps its limits in the database as a whole

Three renames in 24 hours per id (§6.24) are rows in `handle_change`, counted
under the renamed id's row lock. A no-op leaves no row.

**Reason:** the limit protects other people's names from churn, so it must
survive a restart and a second replica; the in-process `Limiter` forgets on
restart.

**Rejected alternative:** `ratelimit.Limiter` — fine for a login budget that
is minutes long, not for a window of a day.

## A deleted account keeps its aliases, as it keeps its handle

**Id:** 17a3950b-c717-4e1e-bf66-d97141685a81
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §2.9 (the account row stays, its handle stays taken) applied to §6.24 (an alias is never released while its id exists); the merge of the alias card with `tests/test_per_human_tables.py`, 2026-10-29
**Revisit when:** the accounts design lets a handle be released after a deletion

`handle_alias` is in `DELETION_KEEPS` and left out of the export. The deleted
human's row stays with its id, so its aliases stay with it and stay taken: the
old names must never come to mean someone else. An agent profile's aliases go
the other way, with the profile (`handles.retire`, called by `DELETE /agents/{id}`
after `delete_profile`; the account's deletion does not retire them, since its scope
goes with it), because a tombstoned profile frees its handle for the same owner (§6.3).

**Reason:** the two rules of §2.9 and §6.24 meet here; keeping the human's
aliases is the reading that breaks neither. Not asked of the coordinator.

**Rejected alternative:** deleting the aliases with the account — it would free
names a person was once known by, for anyone to take.

## The humans' scope is the handle register plus the alias table; a rename moves the register row

**Id:** e25fcf0f-ce5a-40f7-a963-c78eb1d465a5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the merge of the alias card onto main's `handle_register` (organisations, §6.26), 2026-10-30; `docs/api.md` §6.24 ("a human's and an organisation's handle share the scope")
**See:** handles.md#a-handle-given-up-becomes-a-row-in-one-alias-table-scoped-by-where-handles-are-unique — dd5b64e5-289d-4c8c-877e-8d246149bda7 — as of 2026-10-30
**Revisit when:** aliases move into the register

`handles.holder` for the humans' scope asks the register first (current handles of
humans and organisations, deleted ones included), then `handle_alias`. A human's
rename updates their register row to the new handle in the same transaction that
files the old one as an alias, so the handle is never free in between. Organisation
creation and every human creation path also ask `handles.holder`, because the
register does not know aliases. The per-handle lock stays for both scopes; for humans
the register's primary key is the second line of defence, not the first.

**Reason:** the register was built as the one place where two principals cannot share
a handle, on every engine; aliases had to join it without a second source of truth for
current handles. An organisation's rename moves its register row the same way (see the next entry).

**Rejected alternative:** moving aliases into `handle_register` — its unique owner
column allows one row per principal, and an alias is a second handle of one owner.

## An organisation's alias has a column of its own, and a rename goes through the one `handles.rename`

**Id:** 6f2a8c14-9e37-4d0b-a1c5-7b3e90d2f648
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §6.24, §6.26 ("Rename"); card `tsk-xbwj3ht47jsq`
**See:** handles.md#the-humans-scope-is-the-handle-register-plus-the-alias-table-a-rename-moves-the-register-row — e25fcf0f-ce5a-40f7-a963-c78eb1d465a5 — as of 2026-11-01
**Revisit when:** a fourth kind of id gets aliases, or a rename of an organisation must differ from a human's in more than its table

`handle_alias` gains `org_id`, and `one_id` holds exactly one of the three columns. `handles.rename` takes the
organisation's id with `owner_id` None, as it takes a human's: same format, lock order, limits, register move and
alias rows, so the two cannot drift apart. `handles.org_id_of` is what `{org}`, `owner` in `POST /projects` and
`namespace.resolve_owner` ask; `allowed_projects` reads the organisation's aliases as it reads a human's. As any
change of a project's full name it withdraws an open transfer (§6.25), and each public page moves to its new
address (§16.9). A suspended organisation is refused only for a real rename; its own current handle is a no-op, and
a no-op renames nothing for the hold to refuse.

**Reason:** `human_id` has a foreign key to `human`, so an organisation's id cannot sit there, and §6.26 asks
for every rule of §6.24 unchanged.

**Rejected alternatives:** unknown; no other shape was weighed beyond the foreign key above.

## The `owner/handle` key of an ambiguous long form is a safeguard kept on purpose, pinned by tests with hand-made rows

**Id:** d0df6316-8659-4612-81a5-a0e56b0e7562
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinating agent's decision on card tsk-cxs48sjv3mdp, 2026-12-06 ("A": one defensive hub test whose name says the rows are hand-made, the contract naming the key as a safeguard, no behaviour change); code reading at c0496f38; `docs/api.md` §8.6 ("Aliases", "Members only")
**See:** handles.md#a-rename-and-a-creation-take-a-lock-on-the-handle-they-want-not-one-on-the-whole-scope — ddfd0481-7a0a-4ebd-8a33-fc5e5c2787e1 — as of 2026-12-07
**Revisit when:** a route moves a profile to another owner: its alias rows keep the old owner's id as their `scope`, so the new owner's scope would not see them and one long form could then find two of the new owner's profiles

`mentions.resolve` and the cross-project chat's `cross_chats._resolve` refuse a long form `@owner/handle` that
finds several members, under the key `owner/handle` as written, with the agents' current global names. No write
of the hub produces that case today. The decision is confirmed; that the case cannot arise is read from the code:
`handles.ensure_free` asks `handles.holder` under the handle's lock, which answers for a live profile's handle, a
live alias and an open placement's reservation of the owner alike; `handles.rename` is the only writer of an
alias row and files the old handle in the transaction that gives the new one, and it removes an alias row when
its own id takes the handle back; a human's handles and aliases are unique among all humans, and a deleted
account keeps both taken; and no route changes a profile's owner. A deleted agent profile is the one case that
releases names: `DELETE /agents/{id}` retires its aliases (`handles.retire`, `live` cleared), so they leave the
owner's scope with its handle and another profile of that owner may take them. That cannot produce the case
either: `delete_profile` removes every active membership and takes the profile out of its cross-project chats
in the transaction that marks it deleted, a deleted profile joins nothing afterwards, and both resolvers read only
active memberships (or a chat's current participants) and live aliases. The tests
(`test_handles.py`, `test_cross_chats.py`) therefore insert one `handle_alias` row by hand and say so in their
names.

**Reason:** the shape is contract (`docs/api.md` §8.6) and the CLI reads it (`cli/src/maity/hub.py`,
`_ambiguous`); a branch that refuses rather than delivers to a member the writer did not mean costs nothing
while the rules hold, and a test is the only place its shape is held.

**Rejected alternatives:** removing the branch — a behaviour and contract change for no gain, and the CLI
already reads the key. Aligning the text without a test — the shape would be pinned nowhere.
