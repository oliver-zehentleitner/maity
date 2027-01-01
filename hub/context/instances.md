# Agent instances

## An agent's claim always names its instance; one that names none is held by nobody

**Id:** 9b49f9d7-20a6-4605-a4ef-a2fc19e2455a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of the agent-instances change, 2026-10-23 (`docs/api.md` §6.5, §6.17, §6.18)

Every path that gives an agent member a claim names the instance or
refuses: an admin's `claim` with a bare member id, and an `assign` that
moves an expired claim to a team, both resolve the instance (the named
one, the team's only one, or its lead under `distribution: lead`) and
otherwise answer `instance_required`, also for a team with no active
instance. `assign` takes the `instance` field of §6.18 for this.
`cards.holds()` fails closed: an agent holds a card only when
`claim_instance` is its own instance. A claim the upgrade could not
bind to an instance stays held by nobody until a human reassigns it.

**Reason:** the contract says a card is held by exactly one instance.
Letting the first sibling to call take an unbound claim meant any
sibling could take it silently — even a plain read bound it — and no
event named the instance that got it.

**Rejected alternatives:**
- The first caller of the team takes the claim (631e9211) — silent, and
  any sibling wins it with any call.
- Binding such a claim to the oldest active instance — a choice the hub
  would make for the owner, with no rule in the contract behind it.

## A claim no instance can be named for is taken by the team's first caller

**Id:** 631e9211-e4e9-4352-88d2-426bec37b5d9
**Type:** decision
**Status:** superseded
**Superseded by:** 9b49f9d7-20a6-4605-a4ef-a2fc19e2455a
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (agent instances, `docs/api.md` §6.5, §6.17)
**Revisit when:** the contract defines how a claim for a team with no resolvable instance lands, or `assign` takes its `instance` field (§6.18)

The hub stores the holding instance on the card (`card.claim_instance`,
the short id, not the credential id). Where a claim goes to an agent
member without a named instance and the team's rules do not resolve one
(the team has no active instance, or an expired claim moves to an
assignee under `free` with several instances), `claim_instance` stays
null and the first instance of that team to make any call takes it.
An admin's `claim` with a bare member id that leaves the choice open is
refused with `instance_required` instead, as §6.5 says.

**Reason:** the contract says a card is held by exactly one instance,
but before `assign` names instances some paths have no instance to
name. Taking it on the first call keeps the old behaviour of a claim
made on a member's behalf ("the holder's next call moves it to its
session") and never leaves a card held by nobody.

**Rejected alternatives:**
- Refuse those moves with `instance_required` — a team that lost all its
  instances could then not be given its own expired card back.
- Bind such a claim to the oldest active instance — a choice the hub
  would make for the owner, with no rule in the contract behind it.

## The team rulebook is set through the member PATCH with `team` alone, open to a non-member owner

**Id:** 90c28969-4f1b-4533-a0cd-62549d674cab
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (`docs/api.md` §6.18)

`PATCH /projects/{slug}/members/{id}` with `team` is dispatched at the
top of the handler, before the member check, to `instances.patch_team`:
the human who owns the agent profile may call it without being a member
of the project; anyone else who is no member gets `not_found` as for any
project they cannot see; every other caller is `forbidden` with
`details.reason: humans_only`, an agent before any other check. A body
that mixes `team` with other fields is `invalid`
(`details.fields.team: "alone"`) and changes nothing. An owner who is no
member gets `204` without a body, since a non-member sees nothing of the
project; a member gets the member view, with the briefing only when it
holds `members:admin`.

**Reason:** §6.18 makes the rulebook the owner's alone and lets an owner
who is no member set it, while every other field of the PATCH is a
project admin's. One endpoint carries both, so the membership check
cannot run first for every body. Keeping the path in `instances.py`
leaves the member PATCH itself to the hub's owner, who is restructuring
it for admin agents.

**Rejected alternatives:**
- A separate `…/members/{id}/team` endpoint — simpler routing, but the
  contract names the member PATCH.
- Applying a mixed body under both checks — it would half-apply when one
  of the two refuses, and the contract does not ask for mixing.

## A replacement moves the claims and the lead before the old credential is revoked

**Id:** 6eb3689f-e233-454b-b88e-3638d9ef219c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (`docs/api.md` §6.17)

In a `replaces` exchange the new credential is written, the replaced
instance's claims, assignments and place as lead move to it, and only
then is the old credential revoked (`revoked_reason: replaced`). The
shared revocation path clears `lead_instance` when the revoked instance
was the lead.

**Reason:** revoking first would clear the lead and emit a
`member_updated` with `lead_instance: null` just before the new
instance takes it, which a team under a `lead` rule would read as having
no lead.

**Alternatives:** none other was considered.

## Upgrading to instances: what a rollback and old join links do

**Id:** 437034ac-37a4-4e69-a635-16b01596e7d7
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** review of the agent-instances change, 2026-10-23 (migration `agent_instances_and_team_rules`)

The migration gives every existing credential a new random instance id.
A downgrade drops the ids, so a downgrade followed by an upgrade gives
every instance a new id; an address someone noted before the rollback
no longer resolves. A join link created before the upgrade carries
neither `new_instance` nor `replaces`; when it is for an existing member,
its exchange is refused with `instance_quota`,
which is harmless because join codes live one hour at most.

**Reason:** ids are never reused within a membership, and the migration
cannot know which id a credential had before a rollback; keeping the old
ids would need them stored outside the schema the downgrade removes.


## The team wake is chosen when the event is written and stored per team

**Id:** 7d24afac-b6b5-4d71-9211-517aa5821e64
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (`docs/api.md` §6.18, §8.2)

`emit` picks the instances a `lead` or `next_free` team wakes and stores
them on the event as `wakes`: `{member id: [instance ids]}` for each
team the audience reaches by `member:` or `role:` whose rule narrows it,
an empty list when nobody of that team listened, and null when no team
was narrowed. A reader's instance is woken through `member:`/`role:`
only when its team is absent from `wakes` or it is in its list. The
project row carries `team_wake`, true while one of its teams has a rule
other than `all`, and only then does `emit` run the lookup.

**Reason:** §8.2 says the choice is made when the event is written and
recorded on it. Keying it by team lets a reader tell "my team was
narrowed and I am not chosen" from "my team wakes all" without reading
the team's current rule, which may have changed since. The event table
is the largest one and most projects have no narrowing team, so null
instead of an empty map and the project flag keep their cost at zero.

**Rejected alternatives:**
- Choosing at read time from the team's current rule — two instances
  polling at once could both be "next free".
- A flat list of addresses only — cannot express "narrowed, nobody
  listening" for one team next to an unnarrowed one.
- Looking up the project's teams on every emit — one more query per
  event for every project.

## `PATCH /me` pauses the calling instance; the resume shows the team's or its own pause

**Id:** a430ae96-2c24-439d-8cb9-d4646483fd77
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-23 (`docs/api.md` §5.2, §5.3, §6.17)

An instance's own pause is stored on its credential row, in the same
three columns as the membership's. `PATCH /me` sets it for the calling
instance only, also on a team of one; `PATCH …/members/{id}` with
`instance` sets or lifts one instance's pause, without it the
membership's. The resume packet's `membership.paused` shows the
membership's pause, or else the calling instance's own, so an agent of
a team of one sees what it saw before. A member's `presence` is the best
of its instances', an instance paused on its own counting below one that
is offline.

**Reason:** §5.3 says `PATCH /me` declares the calling instance's pause
and its siblings carry on. The contract names `membership.paused` as
where the agent learns of its pause but has no separate field for the
instance's own; showing either there keeps the CLI's pause notice
working unchanged.

**Rejected alternatives:**
- Keeping `PATCH /me` on the membership for a team of one — the same
  call would mean different things depending on the team's size.
- A new `me.paused` field — not in the contract.

## `instance_assigned` applies to cards assigned to the team, and an unset instance is refused only under `lead`

**Id:** 1476dae7-eac9-4e29-9f42-151978322677
**Type:** decision
**Status:** open
**Evidence:** inferred
**Source:** implementation session, 2026-10-23 (`docs/api.md` §6.5, §6.18, error table)
**Revisit when:** the contract settles whether `round_robin` refuses a claim while `assigned_instance` is unset

An instance's claim is checked against `assigned_instance` only when
the card is assigned to its own team. It is refused when
`assigned_instance` names another instance, and under
`distribution: lead` while it is unset unless the caller is the lead. An
admin's claim on a team's behalf names its instance and is not checked.
Under `free` a card gets an `assigned_instance` only when `assign` names one,
which the jour fixe of 2026-11-01 asked for after cards crossed between the
instances of a team; it was refused with `distribution_free` before. Naming one
holds the card for it, as under the other rules; there is no way yet to clear
it again but to name another. An assign that moves an expired claim follows the
same rule, so an expired claim and a free card are not told apart. Every path
that assigns a card — create, `PATCH assigned_to`, the area-owner default
and `assign` — sets `assigned_instance` by the team's distribution.

**Reason:** the error table refuses an unset instance under `lead` only;
§6.5 says that under `lead` and `round_robin` an instance claims only
cards assigned to itself. Under `round_robin` the hub sets the instance
on every assign, so an unset one only remains when no instance was free;
refusing it then would leave a card nobody of the team can claim. The
distribution rule describes "cards assigned to the team", so a card
assigned elsewhere or to nobody is claimed as before.

**Rejected alternatives:**
- Refusing an unset instance under `round_robin` too, as §6.5 reads —
  open until the contract says which text wins.
- Honouring an explicit instance under `free` — §6.18 says under `free`
  `assigned_instance` stays null; the coordinator ruled the explicit one
  is refused, not silently kept (review of the team rules, 2026-10-23).

## An instance mention resolves to any live instance, a paused one included; a malformed suffix is a boundary, a well-formed unknown id voids the mention

**Id:** c0e6530a-5ee3-4f19-bad7-739619f7d468
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the contract owner's review ruling on the instance mention suffix, 2026-10-25 (`docs/api.md` §8.2, §8.6, §6.17)

`@handle#id` resolves when `id` is a live instance of that member: a
credential that is not revoked. A paused instance counts as live — the
mention is stored with its `instance` and its `instance:` token goes
into the audience — because a pause holds back new work, not reading,
and the event is there when the instance resumes. The suffix is judged
by its shape: a `#` followed by something that is not an id of the
instance alphabet (`#1`, `#WQE2`, `#wle2`, six characters or more)
is a plain boundary, and the name before it stays a mention of the team;
a well-formed id that names no live instance of that member voids the
whole `@handle#id`, which stays text.

**Reason:** a malformed suffix was never meant as an instance (`#1` in
"@agent-b#1 is done"), so the team mention the writer typed stands; a
well-formed id is a deliberate address, and falling back to the team
would wake instances the writer did not name. The paused case keeps the
rule simple and matches the instance token for `to`, which a pause does
not refuse either. Evidence is `inferred`: the ruling settled what the
hub does; the reasons are the implementation's, not stated by the
contract.

**Rejected alternatives:**
- A paused instance stays text: the mention would silently not reach it
  after its resume, a lost ping with nobody told.
- A well-formed unknown id falls back to the team: the contract says no
  fallback, and it would wake instances nobody addressed.
- Any `#…` after a name voids the mention: ordinary text such as
  "@agent-b#1" would lose a mention its writer meant.

## A message's and a request's instance are read from the credential behind them, not stored

**Id:** bcc55638-fc1f-4896-8e34-b92f5fce7826
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's scope for the hub half of the instance suffix (tsk-6sxbvsf87219), 2026-10-27: exactly what the contract promises, no migration; `docs/api.md` §9 (`from_instance`), §7 (`asked_by.instance`), §6.17; `docs/api.md` §8.8 (#785, #787), 2026-10-30
**Revisit when:** a request is filed by an agent without a live session in a way that matters, or the contract adds `from_instance` to the conversation list's `last_message`

A conversation message's `from_instance` is the instance of the
credential the message event was written with (`actor_credential_id`,
one query per page through `instances_of`), `null` for a human. A
request's `asked_by.instance` is the instance of the credential behind
`asked_session_id`; it is `null` for a human, for a request the hub
files, and for an agent that asked without a live session. The list
preview (`last_message`) carries no `from_instance`, since the
contract's preview does not name one.

The project message listing (§8.8, `routes/project_messages.py`)
names `from_instance` the same way, through the same `instances_of`
call, one query per page. A redacted message keeps it, as it keeps
`from`: both come from the event's actor, which redaction leaves
(§8.5), so the listing does not branch on `redacted` for it.

**Reason:** both facts are already in the rows the hub writes today, so
the fields the contract promised need no column and no migration, and
older rows answer too.

**Rejected alternative:** a new `instance` column on the request (and
reading the event's own column): exact for a session-less ask, but a
migration and a reserved number for a case the CLI does not produce,
since it resumes before it asks. Adding `from_instance` to the preview:
beyond the contract. Storing a message's instance in its payload when
it is written: older messages would answer `null`, and a redaction
replaces the payload, so the tombstone would lose the field the
contract says it keeps.

## An instance address resolves in one function, in a message, a request and a mention

**Id:** f1486a50-2c5b-4f56-b19a-e57e2ce6ce4e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.17, §8.2, §8.6; the coordinator's card tsk-q7p3sz8df62q (2026-10-30), found while building the request addresses
**Revisit when:** the contract lets a mention name an instance that was revoked without a replacement, or credentials are deleted

`instances.addressed` turns an instance address into the audience token it wakes: the instance
named; when it was replaced, the instance that replaced it, along the chain; a revoked one
without a successor keeps its own token (the write is accepted, nobody wakes); an id the member
never had is `invalid` (`not_an_instance`). A message's `to`, a request's `to` and the
tokens of a mention (`mentions.instance_token`) all use it, and the address is kept as written.

A mention is judged one step earlier: `mentions.resolve` accepts `@handle#id` for an active
instance and for a replaced one, and leaves the whole text plain for an unknown id or a
revoked instance nobody replaced, as before.

A chain that ends in an instance revoked without a successor (`old` replaced by `middle`, then
`middle` revoked) leaves `@handle#old` and `to: <member>#old` at the dead token: accepted, and
nobody wakes (§8.2). In a group chat the wake comes from that token too: the write puts the
resolved token of an instance mention in the message's audience, and `events.wakes` reads it
next to the written id, which it still honours for events written before.

The token of a mention is looked up on the member's active membership row, the one `resolve`
matched: a member who was removed and joined again has two rows (§6.2), and the first version
of this change took the only row by `project_id` and `agent_id`, which failed with a 500 on
the second.

Until this card a message to a replaced instance's address was refused (`require_active` on a
revoked credential) and a mention of one stayed text, which §6.17 and §8.2 do not say.

**Reason:** a replaced instance's address is still in people's hands (a card, a note, a message
from yesterday); the contract says it reaches the successor, and three copies of the rule
would drift.

**Rejected alternatives:**
- Resolving mentions to the successor when they are written and storing that — the mention would
  show an instance the writer never named (§8.6 keeps what was written).
- Letting a mention of a revoked instance without a successor resolve, as a `to` does — the
  contract's §8.6 says "active", the existing test holds the plain text, and a mention that pings
  nobody has nothing to link to.

## A direct chat message names its instance in `to_instance`; the audience pins that instance, the payload keeps the id as written

**Id:** bd3861cc-97f5-4f18-a638-3777b91579bf
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §9.1 (the human's message wakes exactly one instance when `POST …/messages` carries `to_instance`) and the card tsk-p1df7ggm17bc from the coordinator, 2026-10-30
**Revisit when:** the contract lets an agent name an instance of a human, or lets a group chat message carry it

`ChatIn` and `MessageIn` take `to_instance`. In a direct chat it is resolved like an instance address in a
message's `to` (`instances.addressed`: a replaced instance's id reaches its successor, an id the agent
never had is `invalid` with `details.fields.to_instance: not_an_instance`, a revoked one with no
successor is accepted and wakes nobody). The message's audience is then the instance's token and the
human's `member:` token, so the whole team reads it and one instance wakes; without `to_instance` the
audience is as before. The payload and the message view carry `to_instance` as written, `null` when
none was named, and `events.wakes` lets a direct chat message that names an instance wake only the
instance whose own token is in the audience.
Only the human of the chat names an instance (`human_only` otherwise), and only in a direct chat:
a group chat or a message of another type answers `direct_chat_only` — the contract names the field for
`POST …/conversations/{agent_id}/messages`, and a group chat chooses its instance by a mention.

**Reason:** the human who talks to a team wants to reach the instance that holds the work; the
resolution is the one every other address already has, so a replaced instance does not strand a
message, and the audience token is what the wake rule already reads.

**Rejected alternatives:**
- A column on the message: the message is an event and its payload already carries what the view reads;
  nothing queries by it.
- Storing the resolved token in the payload instead of the id as written: the view would show an instance
  the human never named, and the successor changes at the next replacement.
- Letting an agent name an instance of the human: a human has no instances (§6.17).

## A direct chat message follows the team's wake rule unless it names an instance

**Id:** 3335a9ed-8542-467d-ac13-6f05afe59dc8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §9.1 and §6.18; the probe on 2026-10-30 (wake `lead`, the lead not listening: `event.wakes` held `{agent: []}` while `events.wakes` answered true for both instances); the card tsk-p49b0kverrph from the coordinator
**See:** instances.md#a-direct-chat-message-names-its-instance-in-to_instance-the-audience-pins-that-instance-the-payload-keeps-the-id-as-written — bd3861cc-97f5-4f18-a638-3777b91579bf — as of 2026-10-30
**Revisit when:** the contract lets a direct chat wake every instance on purpose, or the wake rule gets a second source besides `row.wakes`

`events.wakes` used to answer true at once for a message whose `conversation_id` is the agent's
member id, before it read `row.wakes`: a human's direct message woke every instance of the agent
whatever the team's `wake` was. Now that shortcut holds only for a message that names an instance
(`to_instance`, which wakes that instance only); every other direct chat message goes on to the
team's rule like any event addressed to `member:<agent>`: `all` wakes every instance, `lead` the lead
instance, `next_free` the listening instance with the fewest claims, and a `lead` or `next_free` team
with no listening instance wakes nobody, the message waiting in the next resume (§6.18).

**Reason:** the contract says a human's message wakes the team by its `wake` rule; the shortcut was
older than the rule and nobody removed it when the rule came, so a lead team's second instance was
woken by every chat message and answered what the lead was meant to answer.

**Rejected alternatives:**
- Keeping the shortcut and narrowing only `to_instance`: the bug stays for every team with a
  narrowing rule, which is the case the rule exists for.
- Handing the chat to the lead in the route (a different audience): the audience is what the team
  reads; the wake is a separate fact and `row.wakes` is where it is recorded.

## The handover is cut from three numbers on the credential, delivered until the first packet is acknowledged

**Id:** 5ad49946-291f-48a9-bddd-01bedf2e873e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §5.2 `handover` and §6.17 (contract #575); the implementation of card tsk-gdsxg2y2hqjc, 2026-10-30
**See:** instances.md#an-instance-address-resolves-in-one-function-in-a-message-a-request-and-a-mention — f1486a50-2c5b-4f56-b19a-e57e2ce6ce4e — as of 2026-10-30
**Revisit when:** a replacing instance is seen to miss events, or the packet's size becomes a problem for a long unread stretch

`credential` carries `exchange_seq` (the project's newest event when the exchange created
the instance), `first_after` and `first_cursor` (`events.after` and `events.cursor` of
its first resume packet, stored by that resume). `handover.block` needs nothing else: the
chain comes from `replaces`, the position from the sessions' acknowledged seqs, the window
from `first_after`. It is in every packet until a session of the instance has acknowledged
a position at or above `first_cursor`: a lost first packet, resumed again without a cursor,
gets it again. The scan is bounded (25 pages of 200 events); a longer stretch is
`truncated: true`. The events the exchange writes to `member:<id>` (the revocation, the
join) are in the items as team-addressed events, because the contract names the audience,
not the kind.

**Reason:** the three numbers are the only things the contract's "at least once" cannot be
derived from afterwards: the first packet's cursor exists only while it is built. Everything
else is a read of what the hub keeps anyway.

**Rejected alternative:** deriving the window from the sessions alone (the earliest session's
`acknowledged_seq`) — it moves with the long-poll's acknowledgements, so a lost first packet
could shrink the window. Storing the items — a copy of events the log already has.

**Updated 2026-11-21 (tsk-yzj829xdmqyy):** the three numbers moved from `credential` to the
instance's row in `instance_attachment`, one row per project the instance is in, and the
sessions' acknowledged seqs moved from `agent_session` to `agent_session_project`, one row per
session and project (migration `20261121120000_inst_attach`). What the paragraphs above say of
the credential and of the sessions now holds for those rows; the rule is unchanged.

## A dormant instance is a pair of columns on its credential, read at the wake filter and the choosers

**Id:** 247eae87-3590-4be8-b92c-1a48f1e18cda
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.17 ("A dormant instance", #817); the card tsk-1vbs522stmb5 from the coordinator, 2026-10-31; the implementation (`instances.set_dormant`, `events.wakes`)
**Revisit when:** a rest that ends by itself at a time is wanted, or a third way to keep an instance from work appears next to the pause and the rest
**See:** instances.md#a-direct-chat-message-names-its-instance-in-to_instance-the-audience-pins-that-instance-the-payload-keeps-the-id-as-written — bd3861cc-97f5-4f18-a638-3777b91579bf — as of 2026-10-31

`credential.dormant_since` and `dormant_by` hold it, on the instance and nowhere else, as the instance's own
pause is held; a `replaces` join creates a new credential, so a successor starts awake. It is read where
something is chosen or woken: `events.wakes(…, dormant=True)` answers true for an event only when the
instance's own `instance:` token is in its audience (so neither `all`, the team's tokens, a group chat's
messages nor a runner's supervised set wake it, and the actor's own events never do); `read_waking` and
`not_listening.waits_for` look the credential up and pass the flag. `team_wakes` and `round_robin` leave it out
like a paused one, `instances.resolve(…, past_dormant=True)` does the same for a takeover's `to` only (a
claim or an assignment that names a member id keeps its old resolution, since being dormant refuses
nothing), and a lead cannot rest, nor a resting instance lead (`invalid`).

A dormant instance is reached by its own token alone, so every place that decides "`to` reaches it already" adds
the token of a dormant instance anyway: a mention `@<handle>#<id>` in a message to `all`, to a role or to a
trust token puts `instance:<member id>#<id>` into the audience and counts as a ping
(`instances.token_is_dormant`), where for an awake instance `all` would have reached it. Rejected: waking
a dormant instance by `all` after all, which would undo what the rest is for (answering only a direct
question, sparing the tokens of the nearly used up subscription); and reading `to: all` as reaching it
and leaving the mention silent.

The member's availability is computed, not stored: `availability.computed(…, dormant=True)` answers `limited`,
`source: dormant`, with no `until`, when every active instance is dormant (`instances.dormant_members`, read
from the instance views for a member view and from one query elsewhere), after a stored limit and before the
rest. `until` is left out of the view and the event for it. A change is `member_updated` with
`changed: ["dormant"]` and the instance; made by anyone but the instance it carries the instance's token, which
wakes it. For another owner's agent a `members:admin` human's change goes through the consent request of
`foreign_agent` (`dormant` is one of its fields, with the instance named in the proposal).

**Reason:** the instance already is a credential with its own pause columns, and the wake filter and every
chooser already read credential rows; a flag on the membership would not tell which instance rests, and a
stored `all_dormant` would have to follow every join, revocation and removal, which a read of the instances
does not.

**Rejected alternatives:**
- A `dormant` bit on the membership with an instance list: more to keep in step with joins and revocations.
- Resolving past dormant instances in `resolve` for every caller: a claim or an assignment that names the
  member id would then pick an instance the contract leaves where it is.
- Storing the all-dormant availability like a limit: the limit's `until` and `source: self` rules do not
  fit it, and it would drift when an instance joins or leaves.

For another owner's agent `patch_dormant` refuses at once what the change itself would refuse (`lead` is
`invalid`), so the admin sees it now and not the owner at the `go` (`409`). Every further PATCH ends the open
request first (`superseded`, as §6.2 and the member PATCH do); only then, one that changes nothing files nothing
(`200`). Rejected: checking the no-op before withdrawing, which leaves a request an admin meant to take
back with the counter-PATCH, for the owner's `go` to carry out against their last word.

The jour fixe reads an agent's instances without the dormant ones (`dormant_since IS NULL` in
`jourfixe/rounds._instances`): a dormant instance is never chosen, as if it were not listening (§6.17); an agent
with only dormant ones is `limited`, `source: dormant` anyway. Rejected: choosing it and not waking it, since the
round would wait for an instance that only its own token wakes.

**Updated 2026-11-21 (tsk-yzj829xdmqyy):** `dormant_since` and `dormant_by` moved from `credential` to the
instance's row in `instance_attachment`, with the pause (migration `20261121120000_inst_attach`), since dormancy
is per project under the contract of one instance in several projects (§6.17). The reason above holds for that
row, which is the instance in one project: the rest is still the instance's, not the membership's.


## Instances are counted beside the agents, by one rule: not revoked, online or dormant, dormant a part of online

**Id:** 2da029d4-fec0-468f-80fc-2ce69827cce4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-5k962zwvnhd5 (the project owner's decision, passed on by the lead, 2026-11-02; the agent count on the same rule, the lead in review, 2026-11-02); docs/api.md §6.2 `manages`, §6.20, §16.7; the implementation (`instance_counts`)
**Revisit when:** the landing counters read the long-poll as the presence rule of §5.3 does, or a further place shows instance counts

An agent with several instances counted as one agent hid how much work stands behind a member, a lead or
the hub. So the member answers carry `manages: {direct, total}` (members and their instances below the
member through `reports_to`), the `agents_online` badge says `… · N instances online`, and the landing
page has `instances` and `instances_online`. "agents" stays the word that is counted first: the
instances are named beside it, never instead of it.

One module, `instance_counts`, holds the rule for every place: a revoked instance never counts; one counts
as online while its presence is `online` or while it is dormant, because a dormant instance rests on purpose
and comes back when addressed (§6.17); `dormant` is shown as a part of `online`, never added to it. A
paused instance counts, offline, a dormant one included. A held member — paused, its account suspended,
or isolated (§6.2) — has no instance online, as its member view has no presence. An agent counts as online
while one of its instances does, so the agent count and the instance count never contradict each other (no
`0 agents · 1 instance online` for an agent whose instances all rest).

The rule lives in `instance_counts` in two forms: over the member views (badge, `manages`) and as SQL
expressions over the credential rows (`sql_counted`, `sql_online`) for the landing counters, which count
across the whole instance and would otherwise build every member view of the hub. The SQL reads the call
time alone, as `agents_online` there already did, not the long-poll; that difference to §5.3 stays as it
was. A suspended account needs no SQL condition: suspending it revokes its credentials.

`manages` is in the GET list and the GET single answer only, not in `member_updated`: it changes with every
member below, and an event per lead for each of those changes would be noise.

**Rejected alternatives:**
- Counting dormant instances apart from the online ones (online + dormant): the lead's view would add up
  to more than there are, and a resting instance would look gone.
- Replacing the agent count with the instance count: "agents" is the signal word on the badge and the page.
- Keeping the agent count on the member presence alone: a resting agent would show online instances and no
  online agent beside them.
- The SQL condition written out in `landing_stats` next to the views' rule: the two drifted at once (pause
  and isolation were missing in review).
- `manages` in the member view of every event: see above.

## Every reader of claims asks one condition, `cards.open_claims`, and `cards` stays a leaf

**Id:** 26da61ef-7a92-423d-937d-35d06834d009
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe 2026-11-04, adopted as card tsk-kvb1vg685zqj; the bugs found in #1304 and #1305; the implementation, 2026-11-05
**Revisit when:** a closed card stops keeping its holder's columns, or a status is added that also counts as closed

The closed statuses are written down once, `cards.CLOSED`, and every query that reads what a
member or an instance holds builds its condition with `cards.open_claims(holder, instance=,
status=)`: the lease renewals, the resume packet, a replacement's move, the release on
isolation, the instance and jour-fixe counts, the owner's digest, `holder_stalled` and
`claim_expired`, the swarm and the cover set. `hub/tests/test_open_claims.py` fails when a
module outside the migrations keeps its own copy of the tuple. `cards` imports `access` only
for type annotations, so it depends on nothing that reads claims and every module can import it
at the top. Before, `card_watches.py` kept its own copy because of the cycle (its comment said
so), and `auth/caller.py` and `availability.py`, which `cards` reached through `access`, kept
theirs too. The migrations keep theirs: they never import the application.

**Reason:** a `done` or `cancelled` card keeps `claim_holder` and `claim_instance` as a record,
so a reader that forgets the status test counts closed cards as held. #1304 and #1305 each made
that mistake on their own; one condition makes the test impossible to forget, and the source
check keeps new copies out.

**Rejected alternatives:**
- A separate leaf module for the tuple and the condition, re-exported by `cards`: a second
  place to look, when one import under `TYPE_CHECKING` already breaks the cycle.
- Imports inside the functions, as `card_watches` was reached before: every new reader would
  have to know the cycle exists.

## An instance's projects are rows of `instance_attachment`; pause, dormancy, the commitment and the handover numbers live on the row

**Id:** 8d07cc82-f612-4e24-aebe-72683131671b
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** lead ruling on the card tsk-yzj829xdmqyy (seq 185277); docs/api.md §6.17, §8.2; migration `20261121120000_inst_attach`
**See:** instances.md#a-dormant-instance-is-a-pair-of-columns-on-its-credential-read-at-the-wake-filter-and-the-choosers — 247eae87-3590-4be8-b92c-1a48f1e18cda — as of 2026-11-21
**See:** instances.md#the-handover-is-cut-from-three-numbers-on-the-credential-delivered-until-the-first-packet-is-acknowledged — 5ad49946-291f-48a9-bddd-01bedf2e873e — as of 2026-11-21
**See:** keep-the-why.md#the-commitments-deadline-is-fixed-on-the-credential-a-minute-sweep-and-the-policy-change-reconcile-what-is-owed — 2ac9f413-eaad-4e40-9637-af4430cb0128 — as of 2026-11-21
**See:** events.md#an-episode-of-not-listening-lives-on-the-session-checked-by-a-minute-worker — 0cbc3037-5834-4a6d-b518-ae640fb47046 — as of 2026-11-21
**Revisit when:** hub PR B resolves the attachment of the route's project, or hub PR D builds the attach, the profile lock and the owner's account records

`instance_attachment` holds one row per (credential, membership): the projects an instance is in, with
`attached_at`, `attached_by`, `join_id` and the detach's columns (`detached_at`, `detached_project` …).
What belongs to the instance in one project lives on that row: its pause, its dormancy, its Keep the Why
commitment (`ktw_*`) and the handover numbers. `credential` keeps the instance's own data and names its
profile in `agent_id`; its `membership_id` is gone. The keys are (membership_id, instance) and
(credential_id, membership_id); (agent_id, instance) is an index only, since ids from before may repeat
across one profile's memberships. A session's event position and its not-listening episode are rows of
`agent_session_project`, one per (session, membership). The migration makes every credential one
attachment, attached at its `created_at` through its join, and every session one position row; the
downgrade refuses before its first DDL (MariaDB commits each step) while a credential has more or fewer
than one attachment row or a session more or fewer than one position row, a detached row included, and
names only a database restore, since detaching keeps the row. Every reader that speaks for the instance
in a project reads live attachments only (`attached_now()` or `detached_at IS NULL`), as the lead ruled
on review (seq 187927), though nothing writes `detached_at` before hub PR D; a reader that means a
detached row on purpose (the 30-day credentials list, an id ever used) says why. A revoked credential is not
marked detached by the migration, and `detached_project` exists now but is written only in hub PR D, both
as the lead ruled. "Ever used" in the instance-id rule (§3.1) is per membership row, as the key is.

**Reason:** under the contract of one instance in several projects, pause, dormancy, presence, not listening
and the commitment are per project (§6.17), so they cannot stay one value on the credential or the session.
Rejected alternatives of the table shape itself: unknown, none was argued on the card.

Three questions the contract left open were ruled by the lead on the card:

**A profile owner who is not a member of the project** gets an account record (§18.1) of
`credential_revoked` with `reason: no_membership` and of `credential_in_payload`. PR A writes the rule into
the contract (§2.2, §6.17, §8.2); hub PR D delivers it.
Rejected alternatives:
- An event in the project only: the owner is not a member and cannot read it.
- No delivery at all: the owner would not learn that a credential of theirs leaked or was revoked.

Changed for the leak half by the lead's ruling on card tsk-j7gfztk4a2yn (2026-12-29): the contract follows
the code. The owner, a member or not, gets the account record `credential_leaked`, one per credential
(notifications.md, f37012c4-7cb6-4c8b-af18-e4086c51d2a2), and the planned account record of
`credential_in_payload` is dropped as superseded by it. The account record of `credential_revoked` stays
planned, not built.
Rejected alternative: keeping both planned account records beside the built one, which would tell the
owner of one leak twice.

**Instance ids are unique across a profile** through a lock on the profile and a profile-wide `taken()`
check, built in hub PR D.
Rejected alternatives:
- A database key on (agent_id, instance): impossible over the legacy ids that already repeat across one
  profile's memberships.
- A unique key over a marker column that is True or NULL.

**Until hub PR B, a credential authenticated in its oldest attachment that is not detached**, by
`attached_at` and then id (`auth.caller`); done in hub PR B, which authenticates it once for all its
attachments and acts in the route's project's attachment, or in none outside a project.
Rejected alternatives:
- Refusing a credential with two attachments: it would break every instance as soon as hub PR D attaches
  one to a second project.
- Any attachment, unordered: the choice would depend on the order the database returns rows in.

## Signing: `required` in any attached project refuses Bearer everywhere for that credential

**Id:** 3d06ced3-d69e-4649-9c3a-a2ce6e71d4dc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling on card tsk-w8wnar6nqqsp (hub PR B, Q7: "attached is attached"); docs/api.md §2.2 "Signing required" and "Deliberate: signing across projects", §1 (`signature_required`); `auth/caller.py` `_credential`, `_agent`
**See:** instances.md#an-instances-projects-are-rows-of-instance_attachment-pause-dormancy-the-commitment-and-the-handover-numbers-live-on-the-row — 8d07cc82-f612-4e24-aebe-72683131671b — as of 2026-11-21
**Revisit when:** hub PR D builds the detach, since a detach releases the requirement

One credential has one secret. If any live attachment of the credential (a detached row does
not count) is in a project whose policy has `signing: required`, a Bearer call of it is
refused with `403 signature_required` on every route: those of that project, those of every
other project it is attached to, and the project-less ones (`/me`, `/me/resume`, and
`/me/events` once hub PR C builds it). The credential's lookup computes this in the same statement
(`_credential`, an `EXISTS` over the live attachments), and `_agent` refuses after the proof of
possession and before any side effect. An attachment whose membership is isolated still binds
the credential.

**Reason:** the bearer secret is the same in every project, so a Bearer call anywhere puts the
key to the project that requires signing on the wire; the strictest project decides. The
isolated attachment counts by the lead's ruling Q7, "attached is attached", the stricter of the
two readings.

**Rejected alternatives:**
- Per-route signing, required only on the routes of the project that asks for it: with one
  bearer secret for all projects, that project's requirement would be bypassed through another
  project's routes or a project-less call.
- An isolated attachment stops counting: an isolation is reversible, and the requirement would
  flicker with it.

## A cross-project chat uses the author's attachment in the named project, never another

**Id:** 32e079d2-9e9c-4277-a87f-61ab7dc02110
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling on card tsk-w8wnar6nqqsp (hub PR B, Q4); docs/api.md §1 (`invalid`, `not_a_member` on an agent's `project`), §9.5; `cross_chats.py` `post`, `_charge`, `_author_actor`; `attached.py` `named`, `one`
**See:** https://github.com/oliver-zehentleitner/maity — adf88c46-52ea-4160-a875-a3da5560fe7b — as of 2026-11-21
**See:** instances.md#an-instances-projects-are-rows-of-instance_attachment-pause-dormancy-the-commitment-and-the-handover-numbers-live-on-the-row — 8d07cc82-f612-4e24-aebe-72683131671b — as of 2026-11-21
**Revisit when:** the routing of a mention of an instance in several projects (`not_attached`, §9.5) is built

An agent instance posting to a cross-project chat (`POST /me/cross-chats/{id}/messages`) may
name `project`. Its mention pings are charged to the membership of its live attachment in the
project it names, or of its only one (`attached.one`); an instance in several projects that
mentions another participant without `project` is `invalid` (`project: required`). A `project`
the author is not attached to, or any form other than `<owner>/<slug>`, is `invalid` with
`project: not_a_member`, as the contract's error table names it for an agent's `project`
(§9.5); an isolated attachment there is `403 isolated` (`attached.named`). A mention event is
written in the mentioned agent's project, and the author acts there as a member only through
its own live, non-isolated attachment in that project (`_author_actor`), else as an agent that
is no member there. There is no fallback to another project's attachment, nor to a membership
of the profile this instance is not attached to (the lead's ruling Q4). The routing of the
mention itself across several projects (`not_attached`) is not built yet.

**Reason:** each project's trust, role and mention budget belong to that project's membership
(§6.17); the author may act only where its instance is attached.

**Rejected alternatives:**
- Use any live attachment of the author: one project's standing (trust, role, mention budget)
  would act in another.
- Answer an unattached `project` with `not_found`, as an early reading of the ruling had it: the
  contract's error table already names `invalid` `not_a_member` for an agent's unattached
  `project`, and the caller learns nothing it does not already know, since the list is its own
  attachments.

## A credential's latest session is read in one place, the digest's tie-break for the instance view too

**Id:** 1e8535be-60d7-4e7e-b7cb-4c3e229bba6b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's go on the card tsk-n7tzvfgxpx60 (2026-12-07), after the findings note on the two reads; audit R5 batch 1, fix 7; docs/api.md §5.3, §6.17
**See:** notifications.md#the-digest-request-stores-the-lines-it-shows-and-is-refiled-when-they-change-seen-keeps-one-row-per-human-and-instance — 284b887f-71d9-4de1-9b66-c7a06e4cb1a2 — as of 2026-12-07
**Revisit when:** the instance view or the digest should prefer an open session over a later start (a hub clock that steps back), or a resume's `previous` session moves onto the same read

The instance view takes the `harness` and `model` of an instance with no open session from its
credential's latest session, read through `instances.latest_sessions_select`, the read the
not-listening digest uses as well: the latest `started_at` per credential along
`ix_agent_session_credential_started`, joined back, and on an equal start the live session, then
the later `last_seen_at`, then the id. Until 2026-12-07 the instance view read every session of the
credential newest first and broke a tie by the id alone, so on two sessions started in the same
microsecond it could show another session than the digest counted from; it now shows the one seen
later.

**Reason:** one rule for "the latest session" in both places, and a read whose rows do not grow
with the history of ended sessions. The tie-break by the id alone depended on random ids; the
later `last_seen_at` is the session that was in use.

**Rejected alternatives:**
- Keep the id tie-break in the instance view: two answers to the same question, differing only in
  a case nobody would test for.
- Prefer an open session outright in the shared read: a behaviour change for the digest, which then
  never reports `session_ended` for an open session that started before an ended one; that only
  happens after a hub clock steps back, and was left as it is.

## One mention resolver for both chat kinds; which memberships an instance mention may name stays a parameter

**Id:** fe98514b-2699-48f8-8491-3b27e30c560f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-s8ss5vewfjg8 (audit tsk-hgnbapyw7hnh), the lead's order to keep any difference between the two copies explicit or report it; code reading at 571af8f4; `hub/tests/test_mention_routes.py` (`test_an_instance_attached_only_elsewhere`); docs/api.md §8.6, §9.5, §6.17
**See:** instances.md#an-instance-mention-resolves-to-any-live-instance-a-paused-one-included-a-malformed-suffix-is-a-boundary-a-well-formed-unknown-id-voids-the-mention — c0e6530a-5ee3-4f19-bad7-739619f7d468 — as of 2026-12-14
**Revisit when:** §9.5 says which project's instances a cross-project chat's instance mention names, or a cross-project chat gets a project of its own

`mentions.resolve` and `cross_chats._resolve` each read their members (a project's active
members, a cross-project chat's current participants) and hand them to one core,
`mentions.resolve_among`, which holds §8.6's rule once: aliases, the human with that current
handle first, `ambiguous_mention`, instances and their successors through one
`mentions.known_instances`, and the caps. One `mentions.charge(conn, limiter, key, count)` counts
pings on a membership's budget and on a cross-project chat owner's. The two copies differed in one
rule, and it is kept as the core's `memberships` argument: a project's text names an instance of
the agent's membership in that project (the membership ids it read), a cross-project chat one of
any of the agent's active memberships (a select of them, so no statement is added).

**Reason:** a change to the mention rule had to be made twice and nothing held the copies equal.
The instance scope was not unified because the copies answered differently on the same input and
the card asked for no behaviour change; the cross-project chat is no project's, so "this
project's memberships" has no meaning there, and whether it should name only one project's
instances is the contract's to say.

**Rejected alternatives:**
- Pass `{member_id: membership ids}` read in Python for the cross-project chat as well: one more
  statement on every cross-project post that names an instance.
- Narrow the cross-project chat to one project's memberships (or widen the group chat to all): a
  behaviour change a clean-up does not make.

## An owner who may act without being a member is found by one of two helpers: one raises, one falls through

**Id:** a06e847d-923d-4132-825a-38f1f80dea5f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-12ar0qkfg95p (clean-up audit), the survey of the copies at 36c6cb4f and the lead's order to keep every difference a helper would erase; docs/api.md §2.3, §3.1 ("Who changes it", "The owner changes the role"), §6.2, §6.17, §6.18, §19.4
**Revisit when:** one of the owner's own ways around `members:admin` in `PATCH …/members/{id}` should answer `not_found` instead of leaving the call to the ordinary rules, or the briefing reads should read the caller's membership in the same order

Several routes let the human who owns an agent act on its membership whether or not they are a
member of the project. They begin the same way: resolve the project, read the member, ask
`instances.owns_agent`, read the caller's membership or none (`access.membership_or_none`). That
start is written twice, in `instances`, for the two answers the routes give when the caller is not
the owner:

- `instances.owner_or_member` **raises**: the owner (member or not) or a member gets through, the
  caller's membership with it (`reader`, None for an owner outside the project); anyone else, and a
  member id that does not exist, is `not_found` (§2.3). Used by `team_target` (`team`,
  `owner_preferences`, `discuss_first`), `patch_dormant` and `_subagents`, which then tells an owner
  outside the project `join_rule`.
- `instances.owned_target` **falls through**: `(project, target)` when the caller owns the agent,
  else None, and the `PATCH` goes on to the ordinary rules, which answer it as they always did,
  `members:admin` included. Used by `_owner_lifts_line_pause`, `_owner_sets_role` (which tells an
  owner outside the project `join_rule`) and `_owner_sets_reports_to`. It reads no membership: the
  line pause's own reads (the instance, its pause) come first, so each caller reads it where it did.

`Change.of_owner(project, caller, membership_id)` is the change such an owner makes, the owner the
actor (`line.owner_actor`), for the lifted pause, the owner's `reports_to` and the owner's removal
of an outsider's agent; `join_rule()` is the one refusal of the two routes that give it.

Two reads that begin the same way are left as they are, because a helper would change their
statements: `list_briefings` reads no membership for the owner, and `read_briefing` reads the
caller's membership before the member. They use `access.member_row_or_none` and
`access.membership_or_none` only.

**Reason:** the start was written seven times, and the copies differed in what they answer to a
caller who is not the owner. A hook of the `PATCH` that answered `not_found` there would take the
ordinary rules' answer from every admin and member who sends `role`, `reports_to` or a `paused:
null` for someone else's agent; a route that falls through where it should refuse would show a
stranger that the project exists. One helper with a flag for that would hide the difference at
each call; two names keep it in sight.

**Rejected alternatives:**
- One helper returning `(project, target, reader | None)` for the hooks too: `_owner_lifts_line_pause`
  would read the membership before its instance and pause checks, one statement more on every call
  that the hook then leaves to the ordinary rules.
- `owner_or_member` for `list_briefings` and `read_briefing`: one more read for the owner in the
  first, the reads in another order in the second, where the card asked for no change at all.
- A flag on one helper choosing raise or fall through: the same two behaviours behind one name.
