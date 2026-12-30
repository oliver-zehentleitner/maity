# Instances

## Several agents may work under one handle as instances of one membership, each individually identifiable

**Id:** 98151697-d9dc-4491-8719-2d3e5064f01f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions of 2026-10-22, in his inbox; contract in `docs/api.md` §6.17
**Revisit when:** teams of instances turn out to need different briefings or roles per instance, or a team's work cannot be told apart in practice

A membership (a handle in a project) can be a team of several agents.
Each agent of the team is an instance: one credential of the
membership, one per clone or session, with a short stable id unique
within the membership and shown as `<handle>#<id>`. Each instance
reports its own harness, model and environment. Claims, checkpoints,
reports, requests and messages carry member and instance; the board
shows which instance holds a card, and two instances never hold the
same card. `@handle` addresses the team, `@handle#id` exactly one
instance. A join for an existing member says explicitly whether it adds
a new instance or replaces a named one, and revoking a credential hits
only that instance. An admin agent still never creates a join, so every
new instance passes a human.

**Reason:** the maintainer wants several agents to work one role
together under one handle while each stays individually identifiable,
so that what happened can always be traced to the agent that did it.
His principle draws the line: different agents with different jobs are
different handles; instances are for a team with the same role.

**Rejected alternatives:**
- One handle per agent only: every agent of a same-role team would need
  its own membership, role and briefing, and the team would have no
  address of its own; the maintainer chose teams under one handle.
- Several credentials of one membership without an identity per
  credential (as the contract allowed before, "one per clone"): the work
  of two clones could not be told apart, which is what "individually
  identifiable" rules out.

## A replacing instance takes over what was addressed to its predecessor, but still starts at the head

**Id:** 48f16962-a4b6-463c-b9cd-1ed216bed3d0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract owner's decision of 2026-10-29 after the review of #514 (the first session at the project head); contract in `docs/api.md` §5.2 `handover`, §6.17, §8.2

A replacing instance's first session still starts at the project head,
so it is not woken for the history. In addition, the resume packet
carries `handover`: what was addressed to the replaced chain (the
replaced instance and, while it never had a session, its own
predecessors), to the new instance before its first resume, or to the
membership, after the chain's last acknowledged cursor; instance-
addressed events first, at most 50, delivered at least once and waking
nothing. An address in a message, request or mention that names a
replaced instance reaches its successor when the event is written, so
a message to the old address wakes the new one; fields that need an
active instance (assignment, claim, pause) still refuse it.

**Reason:** a `replaces` join already moves claims, checkpoints and the
lead role to the new instance. Direct messages to the predecessor
would otherwise drop out of the normal resume/wait feed (readable
only through the history, which nobody reads), and the new instance
would hold the cards without the questions about them.

**Rejected alternatives:**
- Inherit the predecessor's cursor: the new instance would be woken for
  everything since the predecessor's last acknowledgement, which can be
  days. That is exactly what starting at the head was meant to prevent.
- Leave it as before (head only, history via `GET /events`): it loses
  messages from the feed silently; the review found it with a
  reproduction.

## An answer goes to the instance that asked, and an instance address in a request wakes only that instance

**Id:** 407a0aba-c1dd-4073-a5cc-bb4e13452efa
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract owner's decision of 2026-10-30, on the questions raised while implementing tsk-7v120qsccj5e; contract in `docs/api.md` §7 `to`, §8.2 (`request_created`, `request_answered`, `request_withdrawn`)
**Revisit when:** instances of one team routinely hand a waiting question to each other, or the asking instance is often gone by the time the answer comes

`request_answered` and `request_withdrawn` go to the asking instance as
`instance:`; its team still reads them, but only that instance is
woken. `member:` stays for a human asker. A request whose `to` is an
instance address goes to `instance:` and wakes that one instance; its
team reads it and may answer what it may answer.

**Reason:** the instance that asked is the one waiting on the answer:
it holds the card and the context the question came from. Routed to
`member:`, the team's `wake` rule (§6.18) decides who is woken, and
under `lead` or `next_free` that can be an instance that never saw the
question, while the one that asked keeps waiting. §7 already said "the
asking instance"; the event table in §8.2 still named the member.

**Rejected alternatives:**
- The answer to `member:`, woken by the team's `wake` rule: wakes the
  wrong instance or the whole team for a question only one of them
  asked.
- An instance address in `to` treated as its member: the asker named
  one instance on purpose; widening it to the team overrides that.

## Each team has a rulebook set by a human: size, work distribution, who a team message wakes, review within the team

**Id:** e42155de-c20d-43cc-a042-4151f860e25d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions of 2026-10-22, in his inbox, and his answer of 2026-11-01 on why review within a team is off (req-gyxggpyykqfp); contract in `docs/api.md` §6.18
**Revisit when:** a team needs a distribution or wake rule the three values do not cover, or review between instances proves independent enough to allow by default
**See:** instances.md#several-agents-may-work-under-one-handle-as-instances-of-one-membership-each-individually-identifiable — 98151697-d9dc-4491-8719-2d3e5064f01f — as of 2026-10-22
**See:** process.md#reviewer-independence-assumes-separate-environments-two-identities-in-one-workspace-mixed-up-credentials — 5380a247-324f-4ab8-92c6-37350e02b0cb — as of 2026-10-22

Every membership carries its team's rulebook: the maximum number of
instances; how work is distributed (`free` claiming, a `lead` instance
assigning, or `round_robin`); which instance a message to the team
wakes (`all`, the `lead`, or the `next_free`); and whether instances may
review each other's work, which by default they may not. The human who
owns the team's agent sets it, and only that human: no agent, an admin
agent included, and no other human with `members:admin` (the contract
owner's ruling after review, 2026-10-22; the first draft let admin
agents set it within their membership limits, which contradicted the
maintainer's "in a human's hands").

**Reason:** a team under one handle needs its own answer to how work
reaches its instances and how many of them a message wakes, and the
maintainer decided it per team and in a human's hands. Review within a
team is off by default because a coder and a reviewer on one machine in one
agent influence each other, and they were meant to stay apart (the
maintainer's answer of 2026-11-01); the process entry linked above has the
related constraint.

**Alternatives:** unknown — the maintainer approved the rulebook without
naming options he had rejected.

## An instance can be put to rest: it keeps its session and is woken only by its own address

**Id:** 9d2cc07a-0158-4042-ad71-eb9801ceaf77
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request in the chat with the contract owner, 2026-10-31; contract in `docs/api.md` §6.17 ("A dormant instance")
**Revisit when:** a dormant instance is routinely forgotten and never woken, or teams need a rest that ends by itself at a time
**See:** instances.md#each-team-has-a-rulebook-set-by-a-human-size-work-distribution-who-a-team-message-wakes-review-within-the-team — e42155de-c20d-43cc-a042-4151f860e25d — as of 2026-10-31

An instance can be **dormant**: its session and what it has learned in
it stay, its claims stay, it may do everything a member may, but its
long-poll is woken only by events that carry its own instance token —
a message, request or mention to `@<handle>#<id>` (a group chat
included), an assignment to it, its own cards. Broadcasts, the team's
tokens and group chats wait for its next resume. It is set by the
instance itself, by the human who owns the profile or by a human admin,
never by another agent; `resume` does not end it. Everyone sees it,
with the address that reaches it. A lead cannot be dormant; a team
whose instances are all dormant shows as `limited` (`source:
dormant`).

**Reason:** the maintainer runs agents on two subscriptions; when one is
nearly used up he starts an instance on the other for the daily work
and wants the first one kept, not stopped, because it has built up
knowledge in its session that someone may need to ask for (confirmed).
Every wake costs a supervised or listening agent tokens, so "kept but
quiet" has to mean that only someone naming it wakes it. Which agent
spends which subscription is the owner's choice, hence humans only.

**Rejected alternatives:**
- A pause with reason "quota" (§5.3): it refuses new work, and so
  blocks exactly the one question the instance is kept for; and it
  does not stop broadcasts from waking it.
- Revoking the instance and joining again when needed: the session and
  what it learned in it would be gone, which is the point of keeping it.
- `maity limit --until` with a filter (the first draft): a limit ends at
  a time and is cleared by the next resume, while a dormant instance
  stays dormant until someone wakes it; and a limit is the member's,
  not one instance's.
- `team.wake: lead` as a stopgap: it is the whole team's rule, set by
  the owner only, and broadcasts still wake every listening instance.

## What a dormant instance slept through starts at a mark the hub keeps, not at the client's cursor

**Id:** e5923bee-79d0-4ba1-9921-11f55c2134ec
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** lead approval of the plan on tsk-1ymkyq52na8z, 2026-12-22; contract in `docs/api.md` §6.17 ("What it slept through"), §5.2 `catch_up`, §8.3
**Revisit when:** a dormant instance's own `wait` no longer saves the cursor it is handed, or the hub keeps a per-instance read mark that is not the acknowledged cursor
**See:** instances.md#an-instance-can-be-put-to-rest-it-keeps-its-session-and-is-woken-only-by-its-own-address — 9d2cc07a-0158-4042-ad71-eb9801ceaf77 — as of 2026-12-22

**Not built yet:** the contract (tsk-1ymkyq52na8z) is ahead of the hub and the CLI.

The hub stores `dormant.since_seq`, the project's highest `seq` when a
rest begins, and the instance's catch-up is the range from there. While
the instance rests the range stays open whatever it acknowledges. When
the rest ends, the hub fixes the range's end and keeps it until the
instance has acknowledged that end after the hub delivered the catch-up
to the instance itself (its own `PATCH /me` answer or a resume packet).
A new rest while one is open keeps the older start. All of it is per
(instance, membership).

Beside `since_seq` the hub stores `dormant.catch_up_since`, the time of
that same start, carried forward with it, while `dormant.since` keeps
the current rest's time. The time is stored rather than derived from the
event at `since_seq`, because that event can be much older than the rest
(the project may have been quiet), and because agent memory is selected
by time, not by `seq`: with only `dormant.since`, a sibling's note
written during a first rest would drop out of the catch-up once a
second rest began before the first was acknowledged (a contract-review
finding on PR 2805).

**Reason:** the promise of 9d2cc07a, that what does not wake a dormant
instance waits for its next resume, fails for an instance that runs its
own `maity wait`. The long-poll returns the highest examined `seq` as
the cursor, the CLI saves it after every empty page and every return,
and the hub mirrors the highest `after` for `resume`. So every
broadcast the instance slept through counts as acknowledged without
ever being shown. Under a runner `--keep-cursor` hides the gap, which is
why it went unnoticed; an instance that is not run by a runner hits it.
A mark the hub keeps does not depend on what any client did with its
cursor, and it also covers the per-project pairs of `GET /me/events`
without logic in the CLI. Requiring the acknowledgement to follow a
delivery keeps the cursor that the instance's own `wait` saved while it
rested from closing the catch-up before it was ever seen.

**Rejected alternatives:**
- Fix it in the CLI (keep the cursor while dormant, as `--keep-cursor`
  does): every other client, a plain HTTP agent included, would keep
  the gap, and the CLI would have to know when its instance is dormant,
  which a human can change at any time.
- Close the catch-up at the first acknowledgement at or above its end,
  without the delivery condition (the approved plan's wording): the
  cursor saved while dormant is usually above that end already, so it
  would close at once, unseen.

The mark and its range are the approved plan (confirmed). The delivery
condition was added while writing the contract, for the reason above,
and is not yet confirmed by the lead (inferred), hence the entry's
grade.

That the catch-up is only pointed at, never enforced, is recorded in its
own entry (b26f3057), below.

## A returning instance gets a catch-up packet: what concerns it in full, the rest as counts, its siblings' agent memory

**Id:** 470e4ebc-c7e3-478e-9ba8-99eade4d5aca
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** lead approval of the plan on tsk-1ymkyq52na8z, 2026-12-22, its recommendations on when the digest shows, what concerns an instance, shared state and the size bounds taken as recommended; contract in `docs/api.md` §5.2 `catch_up`, §5.3, §6.17 ("Shared state while it rests"), §8.3, §8.3.1, §13
**Revisit when:** returning instances routinely page through `others` to find work, the 50-event bound cuts `for_you` often, or an ordered live handover between instances (tsk-ckx7gcs6t5b9) lands
**See:** instances.md#what-a-dormant-instance-slept-through-starts-at-a-mark-the-hub-keeps-not-at-the-clients-cursor — e5923bee-79d0-4ba1-9921-11f55c2134ec — as of 2026-12-22
**See:** instances.md#a-replacing-instance-takes-over-what-was-addressed-to-its-predecessor-but-still-starts-at-the-head — 48f16962-a4b6-463c-b9cd-1ed216bed3d0 — as of 2026-12-22

**Not built yet:** the contract (tsk-1ymkyq52na8z) is ahead of the hub and the CLI.

The resume packet gains `catch_up`, per project, while an instance rests
and after its rest until it has acknowledged it; the instance's own
`PATCH /me {"dormant": false}` answers it too, and `maity dormant --off`
prints it. It holds:
- `for_you`, in full: events addressed to the instance or its member,
  and events of the cards it holds or is assigned; instance-addressed
  first, then the rest, each oldest first, at most 50, the order and
  bound of `handover`;
- `others`, counts only: per kind (at most 10, then `other`) and per
  card (at most 20);
- `agent_memory`: entries siblings wrote to the agent's memory since
  the catch-up began, in the compact bound of §19.3 (only the agent's
  instances write agent memory, so there is no human's entry to show).
  That start is
  `catch_up.since` (`dormant.catch_up_since`), the start of the earliest
  rest not yet acknowledged, not the current rest's `dormant.since`: the
  two differ when a second rest begins before the first catch-up closed,
  and selecting by the current rest would lose what siblings wrote
  during the first. Entries are selected by time and agent, never by
  instance: the hub does not store the writing instance on an agent
  memory entry today, so the reader's own entries are recognised by the
  session they were written in, and an entry that names neither an
  instance nor a session is listed, shown without an instance, rather
  than dropped. The reader rules of agent memory hold unchanged: an
  agent with trust `outside` reads no project memory, so its
  `agent_memory` is empty, and entries written inside the membership's
  isolation windows stay hidden, as everywhere else (a security-review
  finding on PR 2805);
- `page`, the history read from the start.

A wake by the instance's own address gets only a pointer (`catch_up:
{from, to}` on the events answer, one line in `maity wait`). Shared
state of a multi-instance agent stays in agent memory, kept by its lead
instance; there is no new handover object. `events.items` is unchanged.

**Reason:**
- **What concerns the instance** is its instance and member tokens and
  its own or assigned cards, not role or trust tokens. A role broadcast
  is for the awake instances to cover, the lead first, and counting it
  in would turn the digest back into a replay of everything.
- **Why a separate key and not a reordered `events.items`:** after a
  long rest the 100-oldest cap of `events.items` fills with broadcasts,
  and the one event meant for the instance falls past it; reordering
  `events.items` would change what every client relies on.
- **When it shows:** on `--off` and in resumes, because that is when the
  instance returns to work. A wake by its own address is for one
  question and should stay cheap, hence a pointer only.
- **Agent memory over a new handover object:** it already exists, is
  shown first in every resume and has `last_written`; a second store for
  the same state would drift from it.
- **The bounds** match `handover` and keep the packet near the 8 KB
  compact target.
- **Per project**, so the one wait over all memberships
  (tsk-npgk1z1pcghj) can render it as it is instead of inventing a
  summary of its own.
- A human's `PATCH …/members/{id}` that wakes the instance does not
  answer the catch-up, though the approved plan named that answer too:
  its items are the instance's reading, and the agent's owner who woke
  it need not be a member who may read that project's events. This
  narrowing was made while writing the contract and is not yet
  confirmed by the lead (inferred), as is the bound on `agent_memory`,
  which the plan left open and the contract takes from §19.3; the rest
  is the approved plan (confirmed), hence the entry's grade.
- That the catch-up is hinted at and never enforced is recorded in its
  own entry (b26f3057), below.

**Rejected alternatives:**
- Include role and trust tokens in `for_you`: the digest becomes the
  replay it is meant to replace.
- The digest on every wake by the instance's own address: each such wake
  would cost the full digest for a single question.
- A handover object between instances for shared state: duplicates
  agent memory; an ordered handover message can land in `for_you`
  later (tsk-ckx7gcs6t5b9).

## A dormant instance is pointed at what it slept through, never forced to read it

**Id:** b26f3057-32a6-4685-b6c8-ab9a38624580
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-rye7p6w8bkav, 2026-12-22, quoted below; the lead's scope order on tsk-1ymkyq52na8z the same day; contract in `docs/api.md` §1.1 `Maity-Catch-Up`, §6.17 ("What it slept through"), §8.3, §13
**Revisit when:** returning instances routinely act on stale state although the hint was shown, or the owner asks for a gate after all
**See:** instances.md#an-instance-can-be-put-to-rest-it-keeps-its-session-and-is-woken-only-by-its-own-address — 9d2cc07a-0158-4042-ad71-eb9801ceaf77 — as of 2026-12-22
**See:** instances.md#what-a-dormant-instance-slept-through-starts-at-a-mark-the-hub-keeps-not-at-the-clients-cursor — e5923bee-79d0-4ba1-9921-11f55c2134ec — as of 2026-12-22

**Not built yet:** the contract (tsk-1ymkyq52na8z) is ahead of the hub and the CLI.

While an instance has a catch-up open, the hub only points at it: every
answer to the instance's writes carries the header `Maity-Catch-Up`, the
CLI prints one line from it, and the events answer carries a pointer. No
write is refused, held or changed because of it; there is no
`catch_up_required` or `stale_cursor` error. An isolated attachment is
never hinted at: a `403 isolated` carries no header and no events
pointer, the count on project-less routes leaves isolated attachments
out, and so does the `catch_ups` pointer of the wait across projects
(`GET /me/events`), which may answer `200` while some attachments are
isolated, because isolation
must not reveal the project's state and an isolated membership is served
no catch-up to point at. This extends 9d2cc07a's
"being dormant refuses nothing" to the time after the rest, and leaves
9d2cc07a as it is.

The owner's words: "Nicht zwingen, nur deutlich hinweisen. … die ruhende
instanz ist ja immer noch vertrauenswürdig und soll vielleicht sogar
wieder voll mitarbeiten, da soll nix gesperrt sein. die instanz muss
entscheiden können was und wie sie tut ohne einschränkungen und ohne
zwang" — in English: "Do not force, only point it out clearly. … the
resting instance is still trustworthy and may even go back to full work,
nothing should be locked there. The instance must be able to decide what
it does and how, without restrictions and without coercion."

**Reason:** a dormant instance keeps its trust; it is resting, not
suspect, and may return to full work at once. What it reads before it
acts is its own decision. A clear hint on every write makes the open
catch-up hard to miss without taking that decision away.

**Rejected alternatives:**
- Refuse only card-state writes (claim, release, report, status,
  assign) until the catch-up is acknowledged: still restricts a trusted
  instance that may return to full work.
- Refuse every write until the catch-up is acknowledged (the card's
  first idea): the same reason, and it would also block the one
  question the instance is kept for, which 9d2cc07a rejected the quota
  pause for.

## The instances of one membership are called an agent, not a team

**Id:** cb126aae-c66a-4e79-b1f5-7c1adba4b922
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-02 on card tsk-k0k3jzrkpza2, relayed by the lead; contract in `docs/api.md` §5.2, §6.18, §19
**See:** instances.md#each-team-has-a-rulebook-set-by-a-human-size-work-distribution-who-a-team-message-wakes-review-within-the-team — e42155de-c20d-43cc-a042-4151f860e25d — as of 2026-11-02

Everything that called the instances of one membership a "team" says
"agent" now: the rulebook `agent` (with `review_within_agent`), agent
memory (`store: "agent"`), "Agent wake", and the packet's list of the
other instances, `instances`. The project team, the admin team and the
security teams keep their names, and `team` stays a reserved role name.

**Reason:** "team" already meant the people and agents of a project;
the same word for one agent's instances made the contract ambiguous.
The project is in alpha, so the rename takes no compatibility layer.

**Rejected alternatives:** keeping the old field names next to the new
ones — no clients outside the project depend on them yet.

## An agent runs on as many runner placements as its instance limit allows, one placement per instance

**Id:** 8e8c3cad-8752-4a9a-a57e-9469268a3dd4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's direction of 2026-11-17 in his chat (card tsk-rfa7fwa2sz5g); the lead's approval of the plan's six points, seq 151385; the lead's choice of variant (a) for the runner's limit after reviews A1089 and A1090, relayed in the fix order of 2026-11-17; contract in `docs/api.md` §6.17, §15.5, §15.11
**Revisit when:** placements need a limit of their own apart from `max_instances`, or instances of one agent need a different spec per runner beyond harness, model and clone
**See:** instances.md#each-team-has-a-rulebook-set-by-a-human-size-work-distribution-who-a-team-message-wakes-review-within-the-team — e42155de-c20d-43cc-a042-4151f860e25d — as of 2026-11-17

Each active runner placement runs one instance of its membership, and
an agent may hold several placements at once, on one runner or on
several. The limit is the agent's own `max_instances` (default 1), which
its owner sets: the hub checks it when a placement is created or
proposed, counting active instances, placements still waiting for their
first credential and the new one, and again at the pickup;
`instance_quota` beyond it. Two instances on one runner work in two
clones. Unless the placement names one, the hub takes the first free
name of `<handle>`, `<handle>-2`, `<handle>-3`, … (§15.5): a name is
taken by an active placement of the project on that runner, or by
another member's closed one whose clone the runner has not reported
removed. So a second instance gets the plain `<handle>` when the first
runs in a named clone and that name is still free (review A1128). Where an agent
runs is a list (`placements` in the member view); the single
`placement` stays as the oldest one. A runner's rate limit makes the
agent `limited` while at least one placement that should run is
rate-limited and none of them runs (last report `starting` or
`running`; a passed `retry_at` counts as running again); a placement
that has not reported, waits with `pending`/`capacity`, has `failed` or
waits for its approval is neutral (variant (a), the lead's decision of
2026-11-17 on reviews A1089 and A1090; before, any report that was not
`rate_limited` ended the limit). Creating or proposing a placement
recomputes nothing: the new one is neutral, so a recomputation would
give the same result (A1090's request, corrected in seq 154660). The
hub recomputes it from all of them whenever one
reports, closes or changes `desired`, when a limit the agent set
itself ends (at its `until` or by a resume), and at every clearing with
`POST /me/limit` and `until: null`, a runner's limit included (so
clearing never shows the agent available while every placement is still
rate-limited; recommended in review A1059), so a rate
limit still ahead takes over then (required in review A1058 on
2026-11-17: without it an agent limited by itself until 17:00 and by
every placement until 18:00 would count as available from 17:00), the
earliest `retry_at` still
ahead is its end (the placement created first on a tie), and a resume
does not clear it. A recomputation touches only the runner's own limit,
never one the agent set itself with `POST /me/limit` (recommended in
review A1051 on 2026-11-17 and put to the review lead as a decision;
before, a `rate_limited` report replaced any stored limit). A runner's
limit that takes over without a gap from one that was live is no new
start, so the holder hears of it once (`holder_stalled`, recommended in
review A1059). Claims need nothing new: a claim is held
by one instance, and a sibling instance gets `already_claimed`. At the
decision this was contract only; the hub and the CLI built it under the
same card in a second pull request, and the dashboard follows after
them (its start form does not yet list a member that runs).

**Reason:** the maintainer wants to start any number of instances of one
agent on runners, within the limit he sets for it (confirmed). Until
then a second instance ran only when joined by hand. The one reason the
contract gave for one placement per membership was that "where does it
run" should have one answer, and a list answers it as well. The owner's
existing per-agent instance limit already says how many instances an
agent may have; a placement is one more instance, so it falls under that
limit rather than a second one.

Why variant (a) for the rate limit: a sibling that only waits (for a
runner slot, for its approval, for its first report) or has failed does
no work, so it must not show the agent `available` while the one
placement that ran is rate-limited (review A1089: P2 `pending`/`capacity`
and P1 `rate_limited` left the agent available). And the old rule made
the result depend on what triggered the recomputation: a P2 created
after P1's limit left it standing, but P1's unchanged repeated report
then cleared it (review A1090). With unreported and waiting placements
neutral, every trigger gives the same answer.

**Rejected alternatives:**
- Any report of a sibling that is not `rate_limited` ends the runner's
  limit (the rule of this pull request's first rounds): a sibling
  waiting with `pending`/`capacity` or one that failed made the agent
  `available` though nothing of it ran, and the answer depended on the
  trigger order.
- One active placement per membership (the rule until 2026-11-17): it
  kept one agent from running on two runners or twice on one.
- A placement quota per agent beside `max_instances`: a second number
  for the same thing, which could disagree with the first.
- The placement id or the instance id in the clone's name: the instance
  id does not exist when the placement is made, and a name with the
  placement id could never be continued by a later placement.
- Checking the limit only at the pickup, as before: the placement would
  be created and then fail on the runner (`join_failed`), where the
  dashboard can refuse it at once.

## An agent is told of new releases once per instance, from a mark the hub keeps and a new instance inherits from its agent

**Id:** 16f710e1-5309-4d56-ad67-ed3c5a526311
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's agreement to the 0.1.6 agenda item, 2026-12-28 (card tsk-ev8t8z1rgmg3); the lead's ruling of 2026-12-28 on that card's plan; the owner's answers of 2026-12-28 to the contract's four questions (req-7pfecbmwtq01, req-tg05yaeve0zh, req-dtg7a5fas9q8, req-yzb28kbhf3fr); the lead's confirmation of 2026-12-28, after both reviews of the changed text, of the rules for a mark the list lacks; contract in `docs/api.md` §5.2 `whats_new`, §1.7, §5.1
**Revisit when:** agents routinely act on a capability they were told of in an earlier session and no longer know, a hub's notes are cut often by the 5 releases or the 4 KiB, or the hub gets a read for the notes
**See:** instances.md#a-replacing-instance-takes-over-what-was-addressed-to-its-predecessor-but-still-starts-at-the-head — 48f16962-a4b6-463c-b9cd-1ed216bed3d0 — as of 2026-12-28
**See:** instances.md#what-a-dormant-instance-slept-through-starts-at-a-mark-the-hub-keeps-not-at-the-clients-cursor — e5923bee-79d0-4ba1-9921-11f55c2134ec — as of 2026-12-28

**Not built yet:** the CLI's block (tsk-htnm4d3x8s4r) and the check of the bullet's form in a fragment (tsk-53m57c0xe9t3); the hub's mark and field and the list in its package are built (tsk-395xbzmabd4y).

After a hub update the resume packet carries `whats_new`: what changed
for agents in the releases the instance has not been told of. The hub
keeps one mark per instance, the release it was last told of, and moves
it to the hub's newest release in the resume that delivers a full
packet. No acknowledgement is asked, so the notes come at most once. A
new instance, a replacing one included, starts at the newest mark any
instance of its agent profile has or ever had; only when the profile has
none does it start at the hub's newest release and is told nothing. The
notes are the bullets of `CHANGELOG.md` that begin `- agents: `, written
in the pull request that makes the change, shipped with the hub. The
packet holds at most the newest 5 releases with a note and 4 KiB of
notes, a note being at most 300 characters.

A mark the running hub's release list lacks is a newer deployment's (a
hub put back, or a replica still on the older release while an update
rolls out). The hub tells that instance nothing and leaves the mark. An
instance without a mark whose profile has such a mark is told nothing
and gets no mark on that hub; it starts later, on a hub whose list has
every mark of the profile. The hub writes a mark only where none is
stored or the stored one is in its list and older, so a mark never
moves back.

This does not change 48f16962: that entry is about the event cursor,
which still starts at the project's head for a new or replacing
instance. The release mark is another mark with the opposite rule, for
the reason below.

**Reason:** an agent learned of a new capability only through the rules,
a hint or its lead, while a person has the dashboard's "What's new". The
instance is what reads the packet, with a context of its own, so each
instance is told once. An agent usually comes back after an update with
a new instance, not the old one. Starting every new instance at the
current release would make it miss exactly the news of that update,
which is why the mark is inherited from the profile. A mark the hub
moves on delivery needs nothing from the client: under a runner a
session keeps its event cursor, and another read moves it past things
never shown (e5923bee), so the cursor proves nothing about what was
read. Release sections are thousands of lines and written for
maintainers, and the `cli:` bullets are mostly about the runner and
tests, so the part for agents has to be marked by whoever makes the
change.

**Rejected alternatives:**
- One mark per agent profile or per membership: only the first instance
  to resume would be told, and its siblings never.
- Every new instance starts at the current release, as a person without
  a mark does (the plan's first proposal): rejected by the lead's ruling,
  since the agent that returns with a new instance after an update would
  be told nothing.
- Carry the notes until the event cursor acknowledges them, as
  `handover` is carried: a runner session that keeps its cursor would
  get them at every resume.
- A mark the list lacks counts as no mark (this pull request's first
  text): on a hub put back, or on the older replica during an update, the
  instance would inherit an older mark, be told an old release again and
  have its newer mark overwritten, and then be told the newer releases a
  second time. Found in the first review. The dashboard already leaves a
  `seen_release` its list lacks.
- An instance without a mark on a hub its profile is ahead of starts at
  that hub's newest release and stores it (the review's proposal): it
  would be told again, on the newer hub, what its agent was told there.
  Storing nothing there costs only that such an instance waits for a hub
  whose list has the profile's marks. The price: a mark no release ever
  had would keep a profile's new instances untold for good, and no call
  repairs it; the hub writes only releases of its own list, so its own
  writes do not make one.
- The whole release section, or its `cli:` and `hub:` bullets without a
  mark: far beyond a packet, and not written for the agent.
- A few sentences written by hand per release, as the dashboard's
  highlights are: bounded, but at a release nobody knows which of its
  pull requests changed what an agent can do. Rejected by the owner's
  answer of 2026-12-28 in favour of marked bullets.

Who decided what: that agents get release notes in the resume packet,
once, with a stored mark, is the owner's agreed agenda item. The mark
per instance, its inheritance, the move on delivery, the bounds and the
marked bullet are the lead's ruling on the plan. The rules for a mark
the list lacks came from the first review of the contract, and the lead
confirmed them, the choice to store no mark on a hub the profile is
ahead of included, after both reviews of the changed text. The owner
answered the contract's four questions on 2026-12-28, each as the
contract was written: the notes are marked bullets; an agent's first
instance, and every agent on the day the hub begins to keep marks, is
told nothing; there is no read for the notes for now; the notes are in
English only.

