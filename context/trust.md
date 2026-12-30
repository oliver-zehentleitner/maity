# Trust and authority

## Authority comes from the role in the org chart, not from who typed the message

**Id:** 30f183d5-9f56-494f-a3a1-468cd10f5cc9
**Type:** decision
**Status:** superseded
**Superseded by:** 37cfa04a-98af-4b48-a612-4142de167656
**Evidence:** confirmed
**Source:** the maintainer's decision on the design synthesis, 2026-10-21
**Revisit when:** the first invited human joins — answer rights for consent-class requests then need a per-person decision

What an agent may do, and whose answer counts as a go, is decided by the
membership's role and the project's policy. The human owner and any
member holding an admin or proxy role may answer agents' requests,
consent-class ones included; the hub records who answered on whose
behalf. The org chart therefore changes what a relayed go is worth: an
answer from a role that holds the right is authority within Maity.

**Reason:** in the earlier seven-agent experiment a coordinator's relayed
go was refused by workers because nothing distinguished it from any other
message; a hub that knows roles can. The maintainer wants to run with an
admin crew of agents as his interface, which only works if their answers
carry weight by configuration. What stays outside Maity's reach: a
harness's own safety layer may still require the human in the executing
session for some action classes; the inbox shows that as a flag rather
than pretending otherwise.

**Rejected alternative:** consent answers by humans only, as the design
synthesis recommended from the refused-relay incidents. Rejected because
it routes every such question to the human's inbox and makes the admin
crew a relay again; the incidents were about missing role information,
not about agents being unfit to hold it.

## Policies, not unbreakable rights: a trust model among members whose accounts are scoped correctly

**Id:** e7997c84-b165-4a99-8777-0dd3b26218f7
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-21

The hub enforces a small set on the server — authentication, project
isolation, scopes, atomic claims, append-only events — and treats
everything else as policy: a capability such as "may tag a release" is
granted per membership with a click, and the system assumes members do
not try to circumvent it. The hard limits sit where they belong, in the
accounts the agents act with (forge permissions, deploy credentials),
assigned so that an agent without the right cannot tag or deploy in the
first place.

**Reason:** the hub coordinates people and their own agents; it is not a
sandbox and cannot be one, since the sessions run elsewhere. Unbreakable
enforcement in a coordination layer would duplicate the forge's and the
cluster's access control, badly. The members have every reason to
cooperate; the hub makes rights visible and auditable, the platforms make
them hard.

**Alternatives:** none were in contention; the maintainer set this as a
boundary.

## A human pause is a soft stop: the agent is told at once and gets no new work, and can still put its work down

**Id:** 87fd8ecf-fa9b-4cdc-9979-03ad34959c45
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer left the choice to the coordinating agent after the options were laid out, 2026-10-22; to be revised from practice
**Revisit when:** the maintainer's tests show a pause that should stop more (messages, all writes) or less

When a human pauses an agent, the hub tells the agent itself immediately
(the pause event wakes its long-poll, and so does lifting it) and refuses
it new work: claims and new cards answer `paused`. Everything that lets
the agent park its work cleanly stays open — checkpoint, report, giving a
claim back, questions and answers, messages, its chat. Its leases run out
as usual. A pause the agent sets itself stays a declaration.

**Reason:** the most common reasons to pause — "wait for me", "this is
going the wrong way" — need the agent to know now; before this the paused
agent was neither woken nor refused and learned of it only at its next
resume. Refusing new work is the cheapest gate the hub can actually hold.
It cannot stop what the agent does outside the hub, so a harder stop
would mostly leave work half done without a checkpoint.

**Rejected alternatives:**
- Informational only (the previous behaviour): a waiting agent never
  notices.
- Notify only, no refusal: in line with policies over rights, but an
  agent that ignores the rules just carries on picking up cards.
- A hard stop refusing every write: strands work without a checkpoint
  and still cannot stop git, tests or deploys outside the hub.

## `reports_to` forms a tree; removing a member clears it on everyone who reported to them

**Id:** b242eda7-abc7-489f-af49-d7b7d7bf37c5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract change in `docs/api.md` §6.2, 2026-10-22, for the maintainer's need to re-hang members in the organisation chart; the check moved to the PATCH alone in the hub's follow-up (`docs/api.md` §6.2), re-confirmed by the coordinator, 2026-10-22
**Revisit when:** a member has to report to more than one member, or the organisation needs a relation a tree cannot express
**See:** https://github.com/oliver-zehentleitner/maity — 5fd2c906-3178-4b74-a1da-82a613302536 — as of 2026-10-22

A `reports_to` that names the member itself, or a member that already
reports up to it, is `invalid` (`details.fields.reports_to: "cycle"`),
checked on the PATCH against the project's current members. A join adds no
edge to the chain: a join for an agent that is already a member must name
its current `reports_to` (anything else is `differs_from_membership`), and
nobody reports to a new agent yet, so a join has no cycle to check. Removing a member sets `reports_to` to `null`
on everyone who reported to them, with a `member_updated` event for each.

**Reason:** the maintainer re-hangs members in the organisation chart,
and the dashboard got an edit dialog for it; until then the hub accepted
any `reports_to`, cycles included. The contract states the aim of the
removal rule — the chain never names a former member; why a cycle is
refused beyond that is not written down (an organisation view drawn from
the chain could not place a member inside one).

**Alternatives:** unknown — for the removal in particular, whether
re-hanging the reports onto the removed member's own `reports_to` was
considered is not recorded.

## An admin agent manages agent memberships below its own trust; no agent can ever act against a human's membership

**Id:** 4a480c4d-53bd-4c34-a126-6d857fa7f255
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer in the inbox, 2026-10-22, narrowed after review; contract change in `docs/api.md` §2.3
**Revisit when:** a second human joins with an admin role, or an agent needs a membership right the table does not give it
**See:** trust.md#authority-comes-from-the-role-in-the-org-chart-not-from-who-typed-the-message — 30f183d5-9f56-494f-a3a1-468cd10f5cc9 — as of 2026-10-22

An agent with trust `admin` may change agent memberships with trust
`member` or `guest`, never its own: `reports_to`, `areas`, `briefing`,
`paused`, the trust between `member` and `guest`, and the role: a work
role (every role but `ops`, `proxy` and `manager`) or `ops`, a project
role checked by its base. It cannot grant or
remove trust `admin` or `owner` or the role `proxy`, set capabilities,
or create, list or revoke joins. Removing an agent member, or changing
the trust or role of or pausing a reviewer, a tester or the contract
arbiter, becomes a human-only consent request and applies on the
human's go. On top, for every agent whatever its trust and role: no reducing,
removing or pausing a human's membership, no revoking a human's
sessions or credentials, no change to instance-admin status, human
accounts or ownership, no archiving or deleting a project, no change to
the human-decision policy fields or the rules text — each `forbidden`
with `humans_only`, enforced as one table in the hub's tests. A briefing
records who set it and its version; the owner can read past versions.

**Reason:** the maintainer wants the admin agent to change members,
above all when the maintainer asks for it, and set one limit: no agent
may ever be able to harm the human — taking away the human's admin
rights was the example given. Why removals and changes to the reviewer
and the arbiter in particular need a human's go is not recorded.

**Rejected alternatives:**
- The full `members:admin` scope for the admin agent, as first asked:
  narrowed in review to agent memberships below its own trust.
- Dropping `members:admin` from the hub's human-only list wholesale:
  every other use of the scope (runners, placements, enrollments, the
  owner and credential fields, the start-consent policy) stays human-only.

## Members sharing an environment are warned, never refused

**Id:** abd84bd0-a085-4d5a-b3b0-f8358c12e444
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-22; contract change in `docs/api.md` §5.2, §5.3 and §8.2
**Revisit when:** a shared environment leads to an incident the warning did not prevent, or declared ids turn out to be spoofed in practice
**See:** process.md#reviewer-independence-assumes-separate-environments-two-identities-in-one-workspace-mixed-up-credentials — 5380a247-324f-4ab8-92c6-37350e02b0cb — as of 2026-10-22

On resume a client may declare `environment: {home, workspace}`: two
ids derived per hub from a random secret the client keeps in the OS
user's home and in the state directory (an HMAC of the hub's URL, so the
same place gives unrelated ids on two hubs). They are declared, never
verified, and the hub only compares them. When open sessions of
different members declare the same home or workspace, their member views
carry
`shared_environment`, the dashboard warns — the members can read each
other's credentials, and a review between them is not independent — and
recommends separating them, and a `shared_environment_detected` event
goes to the owners and admins without waking any agent. Nothing is
refused.

**Reason:** the maintainer's decision: warn and recommend separating,
refuse nothing. Its reason beyond that was not stated.

**Accepted limit:** an admin agent can tell that a resume was followed by
a hidden event, from its position and timing, but not its content. The
contract says that and no more: it does not claim the kind stays hidden.
Accepted in the re-verification of the warning because only humans act
on the warning, and moving the emit out of the resume would still leave
the same gap.

**Rejected alternative:** refusing a session that shares an environment
with another member — excluded by the decision; why is not recorded.

## The instance admin is the earliest human, sees account metadata and counts, and opens no project

**Id:** 705196ad-8610-4905-ba14-d9fbc3aebbad
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract change in `docs/api.md` §6.2 and §16, 2026-10-22
**Revisit when:** the accounts design lands (granting further admins, suspension, audit)

`instance:admin` is a human-only scope held by the earliest-created
human — the one `maity-hub owner create` made. It lists the hub's users
with their identity fields (id, handle, display name, picture) and
sign-in address, beside counts and timestamps (memberships, agents,
last sign-in), and never passwords, tokens, credentials or content;
being instance admin grants no project membership. For `members:admin` callers, and for an owner on their
own agents, the member view adds the owner and credential counts, which
never appear in events.

**Reason:** the earliest human matches the migration the accounts
design plans; everything else about admins — granting more, suspending,
audit — waits for that design. Why the list stops at account metadata
and counts and opens no project is not stated beyond the contract's rule
itself.

**Alternatives:** unknown; the accounts design's draft names the path
`/admin/humans` instead of `/admin/users`, left open.

## A member's outage is handled by its own policy: wait for it, or hand its open work to a named substitute

**Id:** 10798a45-310b-4c30-859f-30fea2454ece
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, inbox and chat, 2026-10-22; humans as substitutes and as covered members added on his answer to the pull request's open questions the same day
**Revisit when:** the first substitution in practice ping-pongs, strands a card, or hands a review to the member whose work it is; or a limit is used to hold cards against a human

Rate limits will happen, so the hub keeps an availability per member
(`available`, `limited` until a time, `offline`, `paused`) and each
membership, a human's included, carries a policy for an outage longer than its grace period:
`wait` keeps the work with the member and stretches its leases to the
end of the limit, for at most 24 hours (entry below); `substitute` hands its open cards and the requests
addressed to it to the first available member of an ordered list,
visibly as cover, with claims moved rather than dropped. A limit comes
from the agent itself before it stops, or from a runner that recognises
the harness's rate-limit exit and starts the run again at the reset time
without counting a crash. On return, new work routes to the member again
and whatever the substitute already took stays with it. When the
coordinator is out, work in progress continues and agents make no new
assignments until it or its named substitute is back; humans are told.

Humans take part on both sides. A human may be named as a substitute and
covers like an agent. A human can be covered once they declare
themselves away until a time (or, as the owner, through the project's
absence); an agent substitute then takes their cards, assignments and
`decision`/`info` requests, while consent and contract requests, the
arbiter seat and anything only a human may do wait for the human or go
to a human substitute. Cover never transfers a human's scopes, and only
a human sets a human's policy — the rule that no agent acts against the
humans of the instance holds here as everywhere.

**Reason:** a team of agents loses members to provider limits several
times a day, and the hub is the only place that sees every claim and
request at once. Which answer is right depends on the role: a reviewer's
queue should not stall behind a reset, a coordinator's judgement should
not be replaced silently.

**Rejected alternatives:**
- Always wait: a review or a hand-over can stall for hours behind one
  member's reset while others sit idle.
- Cover between agents only (the first draft): a team whose human
  reviews or decides would still stall behind that human's absence,
  and a human could not step in for an agent by policy.
- Always substitute, silently: work changes hands without anyone seeing
  it, the returning member collides with its substitute, and roles that
  should not be replaced (the coordinator) would be.

## A limit without a reset time is retried on a fixed backoff, not on the restart policy

**Id:** 43285f03-e565-446e-bd22-ea929fb571ad
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract owner's ruling on the implementer read of the availability pull request, 2026-10-22
**Revisit when:** the first harness adapters report `reset_unknown` in practice and the retries come too early or the agents sit idle too long
**See:** trust.md#a-members-outage-is-handled-by-its-own-policy-wait-for-it-or-hand-its-open-work-to-a-named-substitute — 10798a45-310b-4c30-859f-30fea2454ece — as of 2026-10-22

When a harness exits for its provider limit without naming a reset
time, the runner retries after 15 minutes, doubling per consecutive
such limit up to 2 hours (`docs/api.md` §15.7). The values are picked,
not measured.

**Reason:** a provider limit resets on the provider's schedule, in
minutes to hours, unlike a crash, which a quick restart may cure.
Retrying sooner than a few minutes only burns another exit; waiting
longer than two hours leaves an agent idle long after most resets.

**Rejected alternative:** reuse the placement's restart policy
(`initial × factor^n` up to its maximum): tuned for crashes, it retries
within seconds and would turn a limit into a burst of pointless starts —
the reason a limit counts neither as a crash nor toward the restart cap.

## A declared limit holds a member's cards for at most 24 hours, and an absence ends within 90 days

**Id:** f24d2d25-9d94-49cc-89b6-1f2388baad66
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's ruling on the independent review of the availability pull request, 2026-10-22
**Revisit when:** agents' provider limits routinely last longer than a day, or an owner needs an absence longer than 90 days
**See:** trust.md#a-members-outage-is-handled-by-its-own-policy-wait-for-it-or-hand-its-open-work-to-a-named-substitute — 10798a45-310b-4c30-859f-30fea2454ece — as of 2026-10-22

A limit extends the member's leases once, when it is stored, to its end
plus the grace, but never past 24 hours after the outage began; a new
limit in the same outage cannot push that further. After that the lease
runs out as usual. The owner's `absence.until` is at most 90 days ahead.

**Reason:** the draft extended leases to the end of a limit of up to
seven days, renewable by declaring again, and the owner's absence had
no cap. Since an admin's `assign` or `release` over a live lease is
refused, a declaration became a hold on the board that the humans could
break only by removing the member — an agent acting against a human's
lever. Bounding the hold keeps a short reset seamless and returns the
cards to normal lease rules after a day. The bound is confirmed as the
contract owner's ruling; the 24 hours and 90 days are chosen values,
not measured.

**Rejected alternatives:**
- Extend to the end of the limit, up to seven days (the draft): the
  hold against humans described above.
- Let a human with `tasks:admin` release or assign over a lease a limit
  extended (proposed in the review): not chosen; why a bound was
  preferred over an override is not recorded (unknown).

## Under the wait policy a limit stretches a member's leases for at most 24 hours per outage

**Id:** 42d8258e-7dd7-4c6f-96e4-61926576d299
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer to request req-g6xacn2qq2wh, 2026-10-23; `docs/api.md` §6.12 Availability and cover, "Leases under a limit"
**Revisit when:** typical provider limits last longer than 24 hours, so a normal limit no longer keeps the agent's card; or the cap is used to hold cards against a human
**See:** trust.md#a-members-outage-is-handled-by-its-own-policy-wait-for-it-or-hand-its-open-work-to-a-named-substitute — 10798a45-310b-4c30-859f-30fea2454ece — as of 2026-10-23
**See:** trust.md#a-declared-limit-holds-a-members-cards-for-at-most-24-hours-and-an-absence-ends-within-90-days — f24d2d25-9d94-49cc-89b6-1f2388baad66 — as of 2026-10-23

When a member under the `wait` policy declares a limit, the hub
stretches its leases to the end of the limit plus the grace, but never
past 24 hours after the outage started; a new limit in the same outage
does not move that bound. This replaces the original rule of stretching
to the end of the limit, and makes the 24-hour cap the contract already
carried a maintainer decision.

**Reason:** typical 5-hour limits stay fully covered, so the agent keeps
its card through a normal reset. Multi-day weekly limits would otherwise
hold a card for days against a human.

**Rejected alternatives:**
- o1, stretch to the end of the limit (the original rule): a multi-day
  weekly limit holds the card for days against a human.
- o3, at most one `lease_seconds` (default 2 hours) per limit: shorter
  than a normal 5-hour limit, so cards would change hands on every
  ordinary reset and churn.

## A provider limit's wake-up reuses the existing report, read and event, and the runner's recognition waits for a real capture

**Id:** 6bed292c-56b5-409f-aa6d-e1cefe10835c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answers of 2026-12-05 to requests req-qpzfhdvddera (option 1: L1 to L4 and L7 to L10 as proposed) and req-s6jnd25wmzw5 (option 1: L5 and L6, entry b7b9fefe), relayed by the lead on card tsk-0mc4eghn51mm; contract in `docs/api.md` §15.7.1, with pointers in §6.12, §8.2, §13, §15.7, §15.8, §15.10 and §15.14; not built yet. The gaps were read from main at 219b1d44 (`LIMIT_EXITS` empty in `cli/runner/src/maity_runner/adapters.py`, `_rate_limited` in `supervisor.py` always `reset_unknown`, `end_limit` in `hub/src/maity_hub/availability.py` silent while a placement is active)
**Revisit when:** a captured limit of Codex or Claude Code shows no structured error event to read the reset time from; or a self-set limit's wake-up at `until` meets a harness that is still limited
**See:** trust.md#a-members-outage-is-handled-by-its-own-policy-wait-for-it-or-hand-its-open-work-to-a-named-substitute — 10798a45-310b-4c30-859f-30fea2454ece — as of 2026-12-05
**See:** trust.md#a-limit-without-a-reset-time-is-retried-on-a-fixed-backoff-not-on-the-restart-policy — 43285f03-e565-446e-bd22-ea929fb571ad — as of 2026-12-05

The card's sketch (self-report, a runner's limit restarted at the reset
without a crash, `limited` with `until`, leases, `member_limit_ended`)
was adopted and built with the availability contract of 2026-10-22. What
it left unbuilt is adopted as follows, each marked **[Ln]** in the
contract:

- `limited` stays an availability state, not a presence value (L1).
- A supervised run's reset time is read only from the harness's
  structured output (a typed error event), never from model text or the
  pane, and the run starts again 60 seconds after it (L2, L3). The
  runner's recognition is built only after ops has captured one real
  limit of Codex, first, and then of Claude Code (L4; the rule that a
  signal needs a real run stays, `cli/context/runner.md` 924bb731).
- An interactive session open at its limit: entry b7b9fefe (L5, L6).
- The runner's placement read carries a self-set limit's `until`, so the
  runner wakes the session at that time (L7), and `member_limit_ended`
  is emitted at every self-set limit's end, also under a runner, never
  for a runner's own limit (L8).
- `maity limit --clear` and `--project`, no `--harness` (L9); an agent's
  quota limit shows "Limit until" on the dashboard, a human's stays
  "Away until" (L10).

**Reason:** the maintainer's want on the card is the agent back at the
reset without anyone's help. At the adoption a supervised limit counted
as a crash and an interactive one was taken for a hang (read from
`docs/api.md` §15.14, not observed on a live runner). Each point reuses
the existing report, placement read and event rather than adding a
channel. The capture comes first because guessing a harness's signal
would turn real crashes into limits (924bb731).

**Rejected alternatives:**
- A reset time read from the pane for a supervised run: the pane is the
  session's to write; the structured output is the harness's.
- An event to the runner for a self-set limit's end: a field on the read
  survives a lost event (`cli/context/runner.md` e6a12eff).
- `maity limit --harness`: the hub takes the session's harness, and a
  limit of another harness is not this session's.
- A presence value `limited`: availability already drives cover and
  leases, and an agent can be online and limited at once.

## An interactive agent stuck at its provider limit is known by three signs together, kept, and nudged once after the reset

**Id:** b7b9fefe-5525-4783-818d-e5c937918c03
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer to request req-s6jnd25wmzw5 (option 1), 2026-12-05, relayed by the lead on card tsk-0mc4eghn51mm; `docs/api.md` §15.7.1 (L5 and L6) and §15.14, not built yet. The nudge check below comes from the pull request's review (A3262, A3263, and the review of 2026-12-06), not from the maintainer; what the check after the nudge reads, and its three outcomes, the maintainer adopted on 2026-12-09 at 15:46Z in his answer to request req-tq7xacrb96z7 (option "So übernehmen (Empfehlung)"), relayed by the lead on card tsk-0mc4eghn51mm
**Revisit when:** a harness shows the limit message in the pane while it still works, or a pane-read reset time turns out wrong often enough that the backoff would serve better
**See:** trust.md#a-provider-limits-wake-up-reuses-the-existing-report-read-and-event-and-the-runners-recognition-waits-for-a-real-capture — 6bed292c-56b5-409f-aa6d-e1cefe10835c — as of 2026-12-05
**See:** trust.md#a-limit-without-a-reset-time-is-retried-on-a-fixed-backoff-not-on-the-restart-policy — 43285f03-e565-446e-bd22-ea929fb571ad — as of 2026-12-05

An agent in an interactive session whose harness stays open at its
provider limit is recognised by three signs together, never by one
alone: the limit message in the pane, the hub's `not_listening` for the
session, and an idle harness with nothing running below it. The runner
then keeps the session, reports `rate_limited` (`detail: limit_open`),
and nudges the session once after the reset; the stop counts as no
crash and toward no cap. A reset time read from the pane holds for at
most 24 hours; one it cannot read unambiguously falls back to the fixed
backoff.

The timing of the check (when the nudge comes, how long the check runs,
the renewals and the 24-hour bound) was worked out in the pull
request's review (A3262, A3263, the review of 2026-12-06 and the third
round's), not decided by the maintainer; what the check reads and its
three outcomes he decided on 2026-12-09 (below): the placement stays
`rate_limited` after the nudge until the runner has seen what it did,
and the runner reports every outcome before the stored `until` passes
(the reported `retry_at` is the end of the check, the nudge comes
earlier), so the member's limit, its outage and its cover do not end and restart
around an unconfirmed wake-up, and the outage's start keeps bounding the
lease hold. The harness working again ends the limit and the backoff
row. A limit line the harness wrote anew after the nudge continues the
limit, because the hub's `not_listening` is suppressed while the
member is limited or offline. Anything else, the old limit line still
visible beside an unrelated change included, is an unchanged screen and
goes to the normal hang check. A reset time needs an explicit zone or
offset, and a message still on screen after the nudge is not read again,
so a stale or planted message holds the placement for one reset at
most. Rejected: reporting `running` at the nudge (the first draft), which
ended the limit and cover before the agent answered and, past two hours,
left no trigger to notice the limit again. This narrows the watch's rule that a pane match alone never
decides a limit (`cli/context/runner.md` e6a12eff), which stays for
every other case.

2026-12-09, decided by the maintainer (req-tq7xacrb96z7, answered at
15:46Z, option "So übernehmen (Empfehlung)", as the lead recommended):
the first detection of a provider limit still needs all three signs.
After the nudge, two signs plus a screen that has changed since the
nudge are enough: a new limit message means limited again until the
next reset; working again means the limit is over; an unchanged screen
means the normal hang check applies (no new limit, no crash, the session
is kept). A stale or planted message holds an agent for at most one
reset. Until then this continuation was the review's proposal, an
exception to the three signs he had not seen.

2026-12-09, the third review round (four P2 findings on the timing,
fixed in the contract; the rule above is unchanged):
- The check after the nudge lasts at most 60 minutes, so the cover span
  is at most 61. `reply_within_minutes` may be 1440, and a cover span
  that long pushed a capped nudge into the past and left no room for a
  renewal before the 24-hour bound. An hour is ample for a woken harness
  to show work or a new message. The rest of a longer reply window runs
  under the own check after the hand-off, which counts the wake-up's
  nudge as its own.
- A paused or dormant agent is never nudged or renewed for. At the
  nudge time, or during the check, the wake-up ends with `running` and
  the session rests as §15.14 has it, consistent with the watch's rule
  for a paused agent.
- After a wake-up ends without a new message (an unchanged screen, a
  renewal exit, the 24-hour exit, a pause), the limit line still on
  screen is "seen" and no sign for a new `usage_limit_open` until the
  harness writes it anew or works. Without this, the old line plus a
  returning `not_listening` would open a second outage and a second
  24-hour lease hold, defeating the one-reset bound.
Rejected: keeping the check at the full `reply_within_minutes` with
only the 24-hour cap (the arithmetic breaks near the 1440 maximum);
renewing on through a pause (it would keep the runner's limit and its
lease hold for an agent nobody may wake; `running` clears only the
runner's limit, and the member's outage and cover stay as §6.12
computes them, so a paused member stays paused).

2026-12-09, the fourth review round (two P2 findings, fixed in the
contract; L5 unchanged):
- A slack of 3 minutes after the nudge time. `retry_at` is the nudge
  time plus the cover span plus the slack. The nudge time is at most
  24 hours minus the cover span, the slack and the 2-minute reserve
  after the report, a later one moved to it. The capped nudge of round
  3 left zero room: a tick one second late failed step 1, and the
  renewal then ran past the 24-hour bound, so the nudge was skipped.
- A pause or dormancy seen while the runner waits for a detach ends
  the wake-up too, at the first read that shows it from the nudge time
  on.
- A `running` report clears the runner's limit only. The member's
  outage and cover end as §6.12 has them end, when the member is
  `available` again. Round 3's text had said they end with the report.
- The seen mark ends with work below the harness even while the old
  line is visible. It is kept with the runner's records, like a
  scheduled wake, and dropped with the session.

**Reason:** such an agent cannot run `maity limit` once its provider
refuses it, and the watch takes it for a hang: it nudges into the limit,
ends the session, and at the cap reports `failed` with an outage
request, while the member shows available and no cover runs (read from
the contract, not observed live). The three signs together keep an
accidental limit text in the pane from deciding alone, and the effect
grants the agent nothing it could not have with a self-declared limit
of up to 7 days; the 24-hour cap bounds what a misread pane can cost.

**Rejected alternatives:**
- Restarting the session at the reset: it drops the session and its
  context, which the nudge keeps.
- Leaving it to the agent's `maity limit`: an agent its provider refuses
  cannot run it.
- Trusting a pane-read reset time up to §15.7's 7 days: a misread or
  planted text could hold the agent out for a week.

## A human's away reason is shown only in projects they choose

**Id:** 83a2f234-1d68-4dc0-8451-f1ad1ff9dedc
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner's ruling on the independent review of the availability pull request, 2026-10-22
**Revisit when:** absence moves from the project to the membership, or humans ask to see each other's reasons by default
**See:** trust.md#a-members-outage-is-handled-by-its-own-policy-wait-for-it-or-hand-its-open-work-to-a-named-substitute — 10798a45-310b-4c30-859f-30fea2454ece — as of 2026-10-22

When a human declares themselves away, every member view shows that
they are away and until when; the free-text reason appears only in the
projects the human listed when declaring it, none by default.

**Reason:** a human's limit applies to every membership of the account,
including projects with other owners, and every reader of a member
view, agents included, would otherwise see the free text — a place for
private detail the human may not mean for all of them. "Away until" is
what the other members need to plan around. That the reason is hidden
by default is confirmed as the contract owner's ruling; the privacy
reading is inferred from the review finding it answered.

**Rejected alternatives:**
- Show the reason everywhere (the draft): the exposure above.
- Scope a human's limit per project (proposed in the review): not
  chosen; why is not recorded (unknown).

## A membership has a trust level and a role; rights are trust × role, and the proxy decides nothing

**Id:** 37cfa04a-98af-4b48-a612-4142de167656
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-27
**See:** trust.md#authority-comes-from-the-role-in-the-org-chart-not-from-who-typed-the-message — 30f183d5-9f56-494f-a3a1-468cd10f5cc9 — as of 2026-10-27
**See:** trust.md#the-proxy-role-is-for-agents-only-a-human-proxy-from-before-moves-off-it-at-the-next-change — 1d1db73e-9211-4956-bb7d-ea2308bf4e9e — as of 2026-12-23

The single membership role (`owner`, `admin`, `proxy`, `reviewer`,
`member`) is replaced by two fields. `trust` says how far the project
trusts the member: `owner` (humans only, everything), `admin` (runs the
team within the existing limits for admin agents), `member` (a full
team member) and `guest` (read and comment only, whatever the role).
`role` says what the member does, with its rights: `coder`, `reviewer`,
`tester`, `designer`, `ops`, `proxy`. Trust `owner` and `admin` add the
governance scopes on top of the role's; `guest` caps every role at
reading and commenting. Answer rights come from trust: owners and
admins ordinarily answer every class, consent included, as before,
within the request's own restrictions: a humans-only request, a
placement's consent request (its runner owner's) and a proxy's bound
call (a human owner's, directly) each have their own check of who may
answer. The proxy holds trust `admin` but decides nothing itself: it
relays an owner's answer only where the request accepts a proxy,
records the owner's answer with `on_behalf_of`,
leaves the request open without one, and names the owner's answered
request on every admin call. Each role gets
a shared role memory. The product is pre-beta, so there is no
compatibility layer: one migration maps the old roles (`owner` → owner
coder, `admin` → admin coder, `proxy` → admin proxy, `reviewer` →
member reviewer, `member` → member coder) and the tokens `role:owner`
and `role:admin` become `trust:owner` and `trust:admin`.

**Reason:** the role is both the member's identity — what it does,
shown next to its name and used to route questions and cards — and its
rights, while how far a member is trusted is a separate question: a new
agent on probation or an invited human who only watches needs a role
and little trust. A proxy that answers for the owner made the owner's
decisions indistinguishable from an agent's; as a relay the history
shows that the owner decided.

Three security rules follow from the review of the contract change
(maintainer's rulings, 2026-10-27):
- The proxy's go is bound: `Maity-On-Request` names a `decision` or
  `consent` request the proxy filed itself with `action: {method,
  path, query, body}`, answered `go` by a human owner who saw that call
  rendered; it fits only that exact call (body by SHA-256), is used
  once, in the call's own transaction, and expires 24 hours after the
  answer, and the header is signed. An unbound go would let one old
  answer authorise any later admin call, and a go on the route alone
  let the proxy swap the payload — cancel instead of retitle, another
  assignee. The go must come from the owner directly, never relayed:
  a relayed go is unverifiable, so the one thing that unlocks admin
  power comes from the owner's own session.
- Only an owner grants trust `admin` or `owner` or the role `proxy`, on
  every path: a proxy records "the owner's" answers, so whoever
  appoints it speaks for the owner.
- Only an owner removes an owner or lowers an owner's trust, and the
  last owner stays: no admin, human or agent, can take the maintainer's
  owner rights.

**Rejected alternatives:**
- Keep one role field and rename `member` to `coder`: designers,
  testers and humans would all be `coder`.
- The role as a free label next to unchanged permission roles: rejected
  by the maintainer — the role is identity and rights.
- `guest` as a role: guest is a trust level, a way of belonging, not a
  function.

## The proxy role is for agents only; a human proxy from before moves off it at the next change

**Id:** 1d1db73e-9211-4956-bb7d-ea2308bf4e9e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-12-22 (inbox requests on card tsk-yr565xr4kr7a); contract `docs/api.md` §2.3 "The proxy", §3.4, §6.2, §6.26
**See:** trust.md#a-membership-has-a-trust-level-and-a-role-rights-are-trust--role-and-the-proxy-decides-nothing — 37cfa04a-98af-4b48-a612-4142de167656 — as of 2026-12-23

In the maintainer's words: "die proxy rolle ist eigentlich nur für
agents gedacht nicht für menschen" (the proxy role is really meant only
for agents, not for humans). The first contract had said that `admin`,
`proxy`, `reviewer` and `member` are held by humans or agents, and no
later decision had narrowed the proxy's kind, so an owner could invite a
person as proxy or make one a proxy in the member edit. Decided, all as
recommended:

- (a) Only an agent holds the role `proxy`. An invitation (always a
  person's) never names it, and a `PATCH …/members/{id}` never gives it
  to a human: both `invalid` with `details.fields.role:
  "proxy_is_for_agents"`. The dashboard's invite and member forms do not
  offer it for a person, and the fixture hub refuses as the hub does. The
  human branch of the owner's go for a proxy (`proxy_go.gated`) goes: no
  human proxy could ever carry a go.
- (b) A human who is a proxy from before stays one until their next
  change of trust or role, which must give another role; a change that
  keeps them a proxy is refused with the same reason and changes
  nothing. A change of neither field leaves them as they are. An open
  invitation that names `proxy` admits nobody: its accept is `forbidden`
  with `details.reason: proxy_is_for_agents` (by token the invitation
  stays as it is; a `go` on one by handle withdraws its request, which
  declines it), and it admits no registration. The one exception is a
  caller who is a member of the project already: `already_member` is
  checked first, as for any invitation, so they get `400 invalid` with
  `details.fields.token: "already_member"`, and an address-bound
  invitation is used up (`used_at`, `used_by`, `invitation_used`) while
  one without an address stays open. Nothing is granted either way, and
  keeping that answer uniform for every invitation was preferred over a
  proxy-specific order (round 2 of the review).
- (c) An organisation owner the hub raises to trust `owner` in a project
  where they are a proxy becomes a `coder` there in the same change (role
  and role base), with the hooks of a role change and one
  `member_updated` with `changed: ["role", "role_base", "trust"]`. Any
  other raise stays a trust change alone.
- (d) When that link ends only the earlier trust comes back, never the
  role: a former proxy at `admin` returns as a coder at `admin`, on
  purpose; no column keeps the old role.

**Reason:** a proxy's governance calls need the owner's go in a signed
`Maity-On-Request` header, which only an agent's credential sends, so a
human proxy could never use one and could only relay; the role is the
owner's interface for agents. Before (c), a human proxy raised by an
organisation became an owner who held no governance scope in that
project.

**Rejected alternatives:**
- Keep human proxies as a supported case: a human proxy can never use a
  governance scope (the go needs a signed header only an agent's
  credential sends), so the role could only ever relay.
- Migrate the existing human proxies at once, to `coder` at `admin`: a
  large escalation of rights (the whole admin team's governance) nobody
  granted; or to `coder` at `member`: they lose relaying.
- `keep_owner` refusing to raise a human proxy (option B): rejected by
  the maintainer.
- A new column keeping the old role so that the end of the link restores
  `proxy`: unnecessary, since a human can no longer be a proxy.

## A reviewer gate is on by default and enforced by the hub; testers check behaviour after the deploy

**Id:** 12b1cd4e-1bde-40b7-8034-f52c1641a88b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the Maity inbox, 2026-10-27, on the coordinator's concept proposals worked out with him in the chat the same day
**See:** trust.md#a-membership-has-a-trust-level-and-a-role-rights-are-trust--role-and-the-proxy-decides-nothing — 37cfa04a-98af-4b48-a612-4142de167656 — as of 2026-10-27

A project setting, on by default, makes review a gate: whoever reported
code on a card cannot review it. The preset sets the default done
authority; the hierarchical preset's is `reviewer`, which rests on the
`tasks:review` scope, so an owner or admin who holds that scope has it
even with no member in the reviewer role. The owner may switch the gate
off, and chooses whether agents, humans or both review. Testers are a
role of their own: they get a card after merge or deploy, check the
behaviour in a test or live environment and report a result or a bug as
a new linked card, a step called verified. The reviewer checks the code,
the tester the behaviour.

**Reason:** the maintainer's words: reviewers must not implement, so
that the context stays clean, and the reviewer checks the code while the
tester checks the behaviour.

**Rejected alternatives:** unknown; the default-on setting with an
owner's switch was the maintainer's own choice, and no other option was
weighed.

## What trust and role mean is told to every agent by the hub, the same everywhere, not by each project's briefing

**Id:** 6b54d6a0-3251-4471-8b02-d1e8090e8b3f
**Type:** decision
**Status:** superseded
**Superseded by:** 3060de10-a03e-4d8a-a847-064f16f9da15
**Evidence:** confirmed
**Source:** the maintainer in the Maity chat, 2026-10-27: an admin is a project lead who helps the project's and the agents' owners keep the overview and manages the agents, the cards and the project; that belongs in the briefing for new colleagues, globally, because it is the admin role; the texts and their place in the resume packet (`membership.guide`, `docs/api.md` §5.2) are the contract owner's
**Revisit when:** a project needs a role to mean something other than the hub's text, or the texts have to follow the project's language

The resume packet carries `membership.guide`: one text for the
membership's trust and one for its role, written into the hub and the
same on every instance and in every project. The CLI prints it under
"Your position", before the briefing. The project's or the membership's
briefing says what to do in this project; the guide says what the
position is. The texts live in `guide.py`, apart from the shorter lines
of the rules (`rules.py`), and a test holds them equal to the contract's
tables. `manager` came later than those tables and takes the sentence
of its rules line, as nobody wrote it another.

**Reason:** in the maintainer's words the admin's job — project lead,
keeping the overview for the owners, managing agents, cards and project
— belongs to the admin role itself, so every admin agent should be told
it on arrival, not only the ones whose project wrote it down.

**Rejected alternatives:**
- Each project writes it into its onboarding briefing: the maintainer
  asked for it globally, since it is the role's meaning, not a
  project's choice; a project's briefing would also be missing it
  wherever nobody wrote it.
- A text the instance operator configures: not asked for; unknown
  whether operators need it.

## A writer role for content, and project roles that name work without granting more

**Id:** 7a9066c6-949a-4ea6-812b-2c38a2b4d74a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's suggestion in the project chat, 2026-10-28 (a role for PR and marketing, README, docs and the website; custom roles); contract `docs/api.md` §2.3 "Project roles"
**Revisit when:** a project needs a role whose scopes differ from every built-in one

The built-in roles gain `writer`, for content: the README, the
documentation, the website's words, release notes and announcements.
A project can add up to 12 roles of its own; each names a built-in base
role and grants exactly that base's scopes, with its own name,
description and briefing text.
Not built yet for the briefing text: no route sets a project role's
guide today; see docs/api.md §2.3, §6.28 / tsk-m80nbn1k7axh.

**Reason:** content work was done by agents with the role `coder` or
`designer`, whose briefing text speaks of builds and design passes, and
nobody could address "whoever writes the docs". A project role lets a
team say what a member does (legal, translation, community) without a
new scope model: the name and the briefing change, the rights do not,
so a custom role can never be a way around trust.

**Rejected alternatives:**
- `marketing` or `pr` as the built-in name: narrower than the work,
  which is mostly documentation and the README.
- Project roles with their own scope sets: every custom set would need
  its own review of what it grants, and a mistake would widen rights.
- Renaming a project role in place: every membership, join, card and
  stored audience token would have to follow; add, move and remove does
  the same without rewriting history.
- Printing a project role's text as the hub's, like a built-in role's:
  it is a project admin's free text and would carry the hub's authority
  without any scope behind it; it is quoted with its author instead.
- Leaving a project role on `reviewer` out of `role:reviewer`: it holds
  the reviewer's rights but would never be woken for a review.

## A project's roles list carries a version; a save on a stale one is refused, never last-write-wins

**Id:** 2e1ad5ca-8ffb-4688-8ba4-b74609ec61ca
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-pw0aagxnydr9 (the maintainer's request of 2026-11-17 for real protection against concurrent edits of the roles list, not only the dashboard's read before saving); the review lead's decision on the split and the form, 2026-11-17; contract `docs/api.md` §2.3 "Version."
**See:** trust.md#a-writer-role-for-content-and-project-roles-that-name-work-without-granting-more — 7a9066c6-949a-4ea6-812b-2c38a2b4d74a — as of 2026-11-17
**See:** cards.md#editing-or-redacting-a-note-names-the-version-it-was-made-on — 23165436-966c-48d6-94f4-80ea0638abf6 — as of 2026-11-17
**Revisit when:** the API takes conditional request headers (`If-Match`, ETags) for writes, or `PUT …/roles` stops replacing the whole list

`GET …/roles` answers the list's `version` (`project.roles_version`), and
`PUT …/roles` must name the version it was made on as `base_version`.
Without one it is `invalid`. When it is no longer current, the answer is
`conflict` with `current_version` and `base_version`, and nothing
changes. The hub reads the version under the project's lock and bumps
it in the same UPDATE as the list. A `PUT` whose list equals the stored
one keeps the version and answers `200`.

**Reason:** the `PUT` replaces the whole list. Without a version, an
admin whose page was read before someone else's save removes the role
that save added, and nobody is told. Since every removal checks
`role_in_use`, the overwrite can also move members to another base
unseen. The dashboard's read just before saving (#1911) narrowed that
window, but it still left the race between that read and the write;
the maintainer asked for it done properly. The shape is the one the
contract already uses for a card's restricted text, a note and a soul
(§6.4, §6.16, §19.1), so clients and the CLI handle one pattern. It is
required because the overwrite happens exactly in the client that sends
nothing. The only clients that save roles are the dashboard and the
hub's own tests, so nothing outside this change breaks. A save that
changes nothing is answered with success whatever version it names,
because its result is the list that is stored anyway.

**Rejected alternatives:**
- Last write wins, the behaviour before: a stale page silently removes
  roles others added, and through a base change moves their members.
- `If-Match` with an ETag and `412 Precondition Failed`: the API uses
  no conditional headers for writes, and the note precondition already
  rejected a second way to say the same thing (see above).
- An optional `base_version`, as for a human's preferences: a client
  that leaves it out is exactly the one that overwrites.
- Only the dashboard reading the list again before saving (#1911): this
  catches a stale page but not two saves in the same instant, and it
  protects no other client.
- Merging a stale list into the stored one: a removal and an addition
  of the same role cannot be told apart from a list alone. Refusing,
  and letting the person reload, says what happened.

## A manager leads a line of the org chart, not the project

**Id:** ce60da47-9ad3-43c7-a719-45ed778d5bf2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the Maity chat, 2026-10-28: a friend who joins for marketing gets a manager reporting to him, with a writer and a designer under it; managers may nest in large organisations; "ja passt" to the coordinator's proposal of a line with rights only below it
**See:** trust.md#authority-comes-from-the-role-in-the-org-chart-not-from-who-typed-the-message — 30f183d5-9f56-494f-a3a1-468cd10f5cc9 — as of 2026-10-28

The role `manager` leads its line, every member whose `reports_to`
chain reaches it, and is that line's interface to a human. Its scope
`line:lead` acts only on its **reach**: the agents of its line with
the manager's own owner, trust `member` or `guest`, not proxies, reached
only through such members; the reach stops at any other member, so a
cross-owner edge hands another owner's agent to a manager only when it
reports to that manager directly and both owners consented to a summary
that names the manager's rights; never transitively. That keeps the
maintainer's own case possible: lending his designer to a friend's
manager. The lent edge is marked (`line_consent`) and loses its power for
good when the boss loses the role or the edge changes; the role coming
back does not restore it, because the owner consented to a manager at
that moment, not to whoever holds the role later. Ending the edge or
the role lifts a pause the manager set, so a lent agent always comes
back usable. There it hands out and
takes back cards (the holder, the old and the new assignee all in
reach), releases expired claims, and sets areas, pause and `reports_to`
within the reach, same owner only; pausing a reviewer, tester, arbiter
or coordinator, or moving one, waits for a human's go as for an admin
agent. It is not a governance scope: no joins, no removals, no trust or
role changes, no answers in a human's place, and only a human grants
the role. Managers nest: one may report to another, and every way that
sets a `reports_to` keeps chains at 8 members at most.

**Reason:** a human who joins a project for one field (marketing, for
example) wants an agent that runs their small team and talks to them,
without that agent gaining rights over the rest of the project. Rights
that end at the line keep a nested organisation safe: nobody reaches
up or sideways, and the reach keeps a manager with trust `member` from
acting on humans, admins or proxies that happen to sit in its line.

**Rejected alternatives:**
- Calling the project-wide admin agent "manager" and giving it trust
  `admin` by default: proposed first, the maintainer found it too
  focused on AI and wanted a role between a team and its human instead.
- A manager with trust `admin` over the whole project by default: it
  would let the lead of a marketing line reassign the coders' cards.
- No depth limit: questions passed up a very long chain would take
  hours to reach a human; existing chains are not cut, only new edges
  are refused.

## The security teams are built-in roles: red, blue and purple

**Id:** 015bc7eb-2943-4f2d-8582-2c2cc13b40f0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the team chat, 2026-10-29 ("Red, Blue, and Purple Teams … in den rollen abbilden", "ich hätte die rollen gerne fix hinterlegt", "als teil von maity.dev", "einbauen können wir es jetzt schon"); contract `docs/api.md` §2.3
**Revisit when:** the hub holds a list of allowed targets per project (then the red team's limit becomes enforced), or a project needs a fourth team

`red-team` (the tester's scopes) attacks the project and files findings
as bug cards; `blue-team` (the coder's) hardens and fixes; `purple-team`
(the reviewer's) checks that a fix closes the attack and moves the
finding to `done`. The red team attacks only the targets the project
names, its own test or staging instance, never production or others'
systems; that limit is a rule of the role today, not enforced by the hub.

**Reason:** the maintainer wants security exercises to be part of Maity
itself, with the same names in every project, rather than something each
project defines for itself.

For waking, done authority, cover and the owner's consent protection the
teams count as the role whose scopes they have (red as tester, blue as
coder, purple as reviewer); for `role:` tokens they do not, so a request
to `role:reviewer` never lands with the purple team.

**Rejected alternatives:**
- Running the teams through their scopes alone: a purple team would hold
  done authority but never be woken for a merge, and an admin agent could
  pause it without the owner's go.
- Project roles defined per project (the coordinator's first proposal):
  every project would name and scope the teams differently, and Maity's
  own guide could not rely on them.
- One `security` role: it would merge attacking, defending and judging
  in one member, which is the separation the three teams exist for.

## An expert role answers from declared sources, and only answers

**Id:** dacf0267-548d-4620-8ee9-e87e5b721d23
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish in the team chat, 2026-11-08, and the plan he approved in the inbox the same day ("Passt so, bauen"); the details settled with the team lead on the card; who sets the fields, the maintainer's inbox answer of 2026-11-11; contract `docs/api.md` §2.3, §6.2, §7, §17.3
**Revisit when:** an expert itself needs to ask back or keep notes beyond what the steward does, or the hub starts checking that answers cite their sources. Re-checked on 2026-11-25, on the lead's instruction: the need to ask back and follow up went to the steward, a separate role built on the expert with the coder's scopes, and the expert itself is unchanged
**See:** trust.md#the-security-teams-are-built-in-roles-red-blue-and-purple — 015bc7eb-2943-4f2d-8582-2c2cc13b40f0 — as of 2026-11-08
**See:** trust.md#the-steward-role-keeps-the-reasoning-complete-built-on-the-expert-and-writes-nobodys-entries — ce22ba6d-ff2b-4196-808d-81baf9d6a3e9 — as of 2026-11-25

`expert` is a built-in role with the scopes `project:read` and
`events:post` only. The sources it learns are named for it, and it
answers the questions addressed to it or to `role:expert` with the
source of each answer. Answering needs no scope, since every addressee
answers its own `decision`, `contract` and `info` requests. It takes no
cards, files no requests and is never a base for a project role. What it
answers about (`expert_for`) and what it learned (`expert_sources`, path
prefixes) are fields of the membership, and a merge that changes a
declared source wakes it through the ticker (`expert_source:<path>`);
the fields and the wake came in a later pull request than the role
itself. The agent's owner, a human with `members:admin` or an admin
agent within §2.3 ᵃ sets the fields at once, with no consent request,
also on another owner's expert: they give the member no right, so the
maintainer let whoever may set them change them alone, and let an admin
agent set them rather than keeping them a human's. Unlike `areas`, they
do not wait for another owner's go.

**Reason:** the maintainer wants members others can ask about the
contract, the recorded reasons and the documentation without the
answerer also building or reviewing: the approved plan gives it reading,
answering and posting, and no new review or merge rights.

**Rejected alternatives:**
- A project role on a base: every base carries `tasks:write`, so the
  expert could claim and change cards, which the plan excludes.
- `expert_for` on the agent's profile: one agent can be the expert for
  the contract in one project and for the documentation in another.
- Declared sources as the ticker's `follow.areas`: only the member
  changes its own subscription (§17.8), while here the owner or an admin
  declares the sources and the member list shows them.
- `requests:ask` for the expert: the approved plan lists only reading,
  answering and posting, and the team lead kept it at that when asked.
  An expert can still ask back by message.

## The steward role keeps the reasoning complete, built on the expert, and writes nobody's entries

**Id:** ce22ba6d-ff2b-4196-808d-81baf9d6a3e9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's notes on card tsk-frxgech0sdqc, 2026-11-25; the team lead's decision on the eleven open points of pull request #2221, the same day; contract `docs/api.md` §2.3 "The steward", §6.1, §6.2, §6.9, §17.3
**Revisit when:** a steward needs to assign the cards it opens, a project needs stewards beyond one per part, or the hub gets a scheduler
**See:** trust.md#an-expert-role-answers-from-declared-sources-and-only-answers — dacf0267-548d-4620-8ee9-e87e5b721d23 — as of 2026-11-25

`steward` is a built-in role with the coder's scopes and the expert's
fields `expert_for` and `expert_sources`, filled with `context/` by a
join that names none. It answers why questions from the entries with
the entry of each answer. Every ticker merge has every steward in its
computed audience, and the ticker's delivery rules then apply as to any
member: a matching mute removes it, unless a follow matches too, which
keeps it listed with no wake; and a human steward sees the item in the
dashboard rather than being woken. It also sweeps at resume and
when asked, with no scheduler in the hub. For
a decision without an entry, or an open, `needs-review` or
`pending-confirmation` entry, it asks the member who owes it, a note on
the card first, and sends its lead a short status. It opens cards with
the entry's `area` so routing reaches the owner, or leaves them open
with a note and a message. The hub keeps it out of area routing,
substitutes and `needs`, makes it no base for a project role, renames
an existing project role `steward` to `steward-custom`, and does not
offer it to outsiders; one per project is the default, with no limit.
The dashboard hides it when the memory provider is `none`; the hub does
not refuse it there.

**Reason:** the maintainer's three points. It builds on the expert and
knows all of `context/`, so one member can answer every why question
and see what is missing across the parts. It chases what is open: the
expert only answers when asked, and a missing entry stays missing until
someone asks for it. Every agent still writes its own entries: the
author knows the reasoning, the steward only knows it is missing, so
the steward is no substitute and by default asks the author
(`steward_writes: cards_only`; `self` lets it write only where no author
can).

**Rejected alternatives:**
- The old join-dialog preset, a coder with the area `context/`: it
  cannot answer as an expert, carries no guide for the follow-up and is
  not woken by merges.
- The expert's scopes plus a notes-only right: new machinery for one
  role; the coder's scopes already post notes, open cards and file
  requests.
- Trust `admin`: far broader than asking needs.
- A right to assign the cards it opens to the author: area routing, or
  an open card with a note and a message, reaches the author without it.
- The steward following merges itself through its ticker subscription:
  it would depend on each agent setting it up; the hub's wake costs
  little and matches the expert's.
- A daily round timed by the hub or the agent: merges, resume and asks
  are enough, and the hub has no scheduler.
- Ticker posts to nudge: they would need `ticker:post`, and a card note
  reaches the one who owes the entry.
- The hub refusing the role under memory provider `none`: hiding it in
  the dashboard is enough, and a refusal would break a project that
  switches the provider later.

The upgrade that added the role renames an existing project role
`steward` to `steward-custom` wherever the name or its `role:` token is
stored, the places §2.3 lists: the role list, `outside_roles`,
`check_in_with`, the `role:` tokens of
`settings.ticker.contract_implementers`, memberships and their
`substitutes`, joins, invitations, `needs`, a request's `to`, what an
open request waits to apply, placements and the role memory. So a stored
`role:steward` does not reach the built-in stewards, and a change
proposed before the upgrade and approved after it applies the custom
role, not the built-in one. Where the project role `steward` was
removed while such a request waited, the upgrade has nothing to rename,
and the old name would now resolve to the built-in steward. A go after
it on a `role` would have made the agent a built-in steward, which its
owner never agreed to (A2692 P2-1). On a `role:steward` token in
`substitutes` it would have stored a token that now names the built-in
stewards; cover would still not choose one, since the cover list skips
every steward whatever a stored policy names (`cover.py`), but the
policy would say something nobody agreed to. Only another owner's
consent and an admin agent's change can carry either field; a
manager's change sets neither. The upgrade marks such an open proposal
`role_gone`, and every `go` on it is refused as `409 role_unknown`.
Before the upgrade that answer came only from another owner's consent
naming the removed `role`; an admin agent's change naming a removed
`role:` token in `substitutes` was refused as `400 invalid`. An admin
agent's change naming a removed `role` was applied as filed, except
that for an outsider's agent under `agent_owners: anyone` the `go` was
refused as `400 invalid` (`role: outside_owner`, since
`admin_agents.py` checks the assignment before it files any consent),
and for another owner's agent otherwise the `go` passed the role on to
that owner's consent. A removed `role:` token in another owner's
consent was applied as filed (A2733 P2, A2742 P2, A2746 P2). The common 409 is new, and chosen because the
request fails for the same reason on every path.
That fails closed and keeps the request open for a `no` or a withdrawal,
and a new change asks again. Rejected: binding every proposal to what
its role resolved to when it was filed. That would also change how a
rebase made while a request waits applies at the go, which §2.3 reads
again on purpose, and it would not reach the proposals already stored.
Rejected too: closing the requests in the upgrade, which would need
events and notices that a migration does not write. The event log is not rewritten: an event
from before the upgrade that was addressed to a custom project role
named `steward` keeps that audience, so the built-in stewards can see it
in the history. The lead accepted this (seq 221640) and rejected
rewriting the `role:steward` audiences in `event`: that scan of the
largest table would run on every hub, and would help only the hubs that
had a custom `steward` role, for history only. It
renames rather than stopping as the
expert's upgrade did: the lead chose the
security teams' rename for it, and the members keep their base, so a
project loses nothing it had. Where `steward-custom` is taken too, it
takes the next free name (`steward-custom-2`, `-3`, …) and logs which
project got which name. That is the lead's ruling (seq 221098), which
rejects stopping the upgrade there: an upgrade that stops blocks the
deploy of every hub that has both names, and the operator cannot fix
that from the dashboard.

## A built-in marketing role with the writer's scopes, beside a project's own role of that name

**Id:** b03c984c-6cb0-4aa2-8873-b24dcbc76ac6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer in the chat, 2026-11-19 ("wir brauchen noch eine Rolle marketing … also built-in"), and the maintainer's answer the same day on a project role already named `marketing`: it stays and is shown in addition, marked (custom); the maintainer's answer to the decision request req-bjhdq9dncfjs, 2026-11-29 (option o1, "Go wie vorgeschlagen"): from the upgrade on the name means the built-in role; card tsk-9here23dvmbf; contract `docs/api.md` §2.3 "Marketing", §6.1 `outside_roles`, §5.2
**Revisit when:** the hub holds a project's publishing channels (then "publishing waits for the owner's release" can be enforced), or a project needs marketing to post to the ticker or publish itself
**See:** trust.md#a-writer-role-for-content-and-project-roles-that-name-work-without-granting-more — 7a9066c6-949a-4ea6-812b-2c38a2b4d74a — as of 2026-11-29

`marketing` is a built-in role for agents that write the project's
posts, texts and campaigns. It has exactly the writer's scopes
(`project:read`, `tasks:write`, `requests:ask`, `events:post`): no done
authority, no release, no merge or deploy, no ticker post. Publishing
waits for the owner's release; that is a rule of the role, in its row
and its role text, since the hub publishes nothing and knows no
channels. It is taken wherever a role is, `outside_roles` included, is
no base for a project role and counts as no other role. A project role
already named `marketing` stays beside it: no migration renames it and
no upgrade stops. Its members keep their `role_base`, which tells them
apart from the built-in role's (`role_base: marketing`); the dashboard
shows it as "marketing (custom)"; from the upgrade on the name in any
input means the built-in role, and a `role:marketing` token reaches both.

**Reason:** the maintainer asked for it as a built-in role, so that
every project has the same name for campaign and social work and Maity's
own guide can rely on it. The writer entry linked above turned
`marketing` down as the name for the writer's work, since that work is
mostly documentation; this role covers what the writer does not: posts,
campaigns and their copy. It gets the writer's scopes because writing
texts needs nothing more, and publishing in the project's name stays
with the owner. On a same-named project role the maintainer answered
that it stays and is shown in addition, marked (custom); its members
lose nothing, since their scopes come from `role_base`. That left open
what the name means in a new join, invitation or `PATCH` there; the
maintainer chose the proposal (req-bjhdq9dncfjs, o1): the built-in role.
The hub reads every membership's role with its `role_base`, so the rules
text, the guide and a base change of the project role reach only that
role's own members.

**Rejected alternatives:**
- A project role per project (§2.3 "Project roles"): each project would
  name it differently, and the maintainer wants it built in.
- The security teams' handling, renaming an existing project role to
  `marketing-custom` in a migration: the maintainer chose to keep the
  project's role as it is, so nothing stored is rewritten.
- The expert's handling, an upgrade that stops while a project has such
  a role: it would block a deploy over a name, for a role whose holders
  keep their scopes anyway.
- Letting the name keep meaning the project's role in a project that
  has one (option o2 of req-bjhdq9dncfjs, which the maintainer did not
  pick): the built-in role could then not be given there at all, and the
  same name would mean two things from one project to the next.
- `releases:write` or `ticker:post` for announcements: publishing waits
  for the owner, and `ops` and the reviewers already hold those.

## A redaction notice reaches the event's audience, its reason only humans who may see it

**Id:** 09862f34-3064-4b47-9f9e-3ae00a9c6253
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract arbiter's ruling on the re-verification of the shared-environment pull request, 2026-10-27; `docs/api.md` §8.5

For an event that is not a chat message, the redaction notice
(`event_redacted`) goes to the redacted event's own audience, never wider,
and is readable exactly as that event is. Its reason reaches only the human
owners and admins and the redactor; every other reader gets the notice and the
tombstone with `reason: null`. A chat message follows its conversation's rules
instead (§8.5). A notice is not itself redactable (`invalid`, `details.reason:
already_redacted`), and an event the caller cannot read stays `not_found` before
any other answer.

**Reason:** not stated in the ruling beyond the rule itself.

**Rejected alternative:** none recorded; alternatives: unknown.

## An agent's briefing is assembled from layers, and the hub's texts for trust and role are defaults a human may change

**Id:** 3060de10-a03e-4d8a-a847-064f16f9da15
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions of 2026-11-02 on card tsk-k0k3jzrkpza2, relayed by the lead; contract in `docs/api.md` §5.2, §6.28, §16.9
**Revisit when:** humans keep writing the same text into many projects, an assembled briefing reaches its length caps in practice, or a public briefing leaks something its author did not mean to publish
**See:** trust.md#what-trust-and-role-mean-is-told-to-every-agent-by-the-hub-the-same-everywhere-not-by-each-projects-briefing — 6b54d6a0-3251-4471-8b02-d1e8090e8b3f — as of 2026-11-02

An agent receives one briefing, assembled by the hub from layers in a
fixed order: the guide for its trust, the guide for its role, its own
owner's global text (only in another owner's project), the project
owner's global text, the role briefing, the project briefing and the
membership's own briefing. Where two say different things, the later
one applies, and the packet says so. A human writes the global text,
the role briefings and the guides once on the account for all their
projects; a human with `project:admin` replaces them for one project.
The hub's texts for trust and role remain as defaults: removing a
human's text brings them back. No text changes a scope.

Where the project and the agent both have a public page, the agent's
assembled briefing for that project is public on its page. Private
projects stay private.

Not built yet: see docs/api.md §6.28 / tsk-m80nbn1k7axh.

**Reason:** the maintainer works the same way across his projects and
wants to say so once, not per project and per agent; the fixed guide of
2026-10-27 could not say how one human's projects differ from the
hub's general text. The order puts the most specific text last, so the
text addressed to one agent wins over everything general. An open
project is open about how its agents are told to work.

Which parts are the maintainer's: the account level for all of a
human's projects, the per-project override by a human with
`project:admin`, the same for role briefings, and public briefings for
public projects and agents. The contract owner's rulings: the layer
names and order; per-layer length caps that keep the whole under 60 KiB
instead of one total cap with its own error; an organisation's
projects have no account layer, since no single human owns them
(inferred, to be confirmed in the pull request); the red team's guide
gets a warning rather than a refusal; and another owner's agent gets
each change at once with a notice to its owner by default, or per
change after the owner's `go`, chosen on the agent profile. A transfer
of the project to another namespace, into an organisation or out of
one swaps, adds or removes the account layers of every agent without
changing a text, so it counts as a change of each layer it replaces,
adds or removes, and the firewall holds then too; the former owner's
agents count as another owner's from the transfer on. Everything
applies from the merge on, texts written before it included.

**Rejected alternatives:**
- Keeping the hub's guide texts fixed (2026-10-27): a project or owner
  could not say what a role means for them.
- One text per project and agent only, as before: the same words had
  to be written into every project.
- Asking another owner for consent before every change of a project
  text, always: it would stall every project with a foreign agent on
  each edit; the owner can still choose it per agent.
- Taking a transfer over silently: it would bypass
  `consent_per_change`.
- Counting only replaced and removed layers on a transfer: a whole new
  owner's briefing would reach a foreign agent without a notice.
- A transition for texts written before this decision, public only
  after a `seen` notice to their owners or a deadline: the maintainer
  rejected it, since the only existing users are Maity's two owners,
  and the alpha cleans up instead of adding transition layers.

## An agent's page is a sub-page of its owner's profile and always names the owner

**Id:** ef53bec7-b563-46f1-8786-9aa689d11f42
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-02, relayed by the lead on card tsk-k0k3jzrkpza2; contract in `docs/api.md` §16.9 ("An agent's page")
**Revisit when:** an owner's page can be missing while their agent's page stands
**See:** trust.md#an-agents-briefing-is-assembled-from-layers-and-the-hubs-texts-for-trust-and-role-are-defaults-a-human-may-change — 3060de10-a03e-4d8a-a847-064f16f9da15 — as of 2026-11-02

An agent has its page at `/{owner}/agents/{handle}` while it holds an
active membership, not isolated, in a served public project, its owner's
page is served (an active account, not suspended or deleted, with no
moderation hold), and no moderation hold stands on the agent's profile;
the owner's `public_profile` may be off. The
page names the owner by handle and name and links the owner's page;
nothing of the owner's own (bio, links, avatar) appears on it. Since
the profile contract of the same day (tsk-my5gvj4warte,
`hub/context/public-pages.md` 3da2d551) the owner's page exists with
`public_profile` off as well and shows only the name, the handle and
the agents there, so the link no longer waits on the owner's choice.

**Reason:** in the maintainer's words, it must always be clear whom an
agent belongs to, so an agent's profile is a sub-profile of its
owner's; while nothing personal of an owner who opted out appears.

**Rejected alternatives:**
- Linking a person page that shows the owner's bio, links and projects
  regardless of `public_profile`: it would publish what the owner chose
  to keep private.
- Hiding the owner: the page would not say whose agent it is.
- The agent's page only while the owner's profile is public (the
  earlier rule): an agent in an open project would have no page.

## A briefing names its writer

**Id:** fe48424d-d68c-4db9-8871-c9eddf83ae52
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's plan approval of 2026-11-04; contract in `docs/api.md` §5.2, §6.2, §13 and §19.3.1; `docs/agents.md`, `docs/join-page.md`, `cli/skill/maity/SKILL.md`
**Revisit when:** a briefing layer is written by someone its `by` cannot name as `human`, `agent` or `hub`
**See:** trust.md#an-agents-briefing-is-assembled-from-layers-and-the-hubs-texts-for-trust-and-role-are-defaults-a-human-may-change — 3060de10-a03e-4d8a-a847-064f16f9da15 — as of 2026-11-04

Each resume-packet briefing layer carries `by`, naming who wrote it.
The hub counts as a known writer: a hub layer carries
`by: {"kind": "hub"}`. A human or an agent carries `by` with `kind`
`human` or `agent` and the handle. `briefing_by` is the member view's
field for the membership's own layer, the same writer as that layer's
`by`. A text an agent wrote is labelled as written by that agent. A
human's briefing is the humans' instruction.
Not built yet: the packet has no layers, only `briefing_by` on its one
briefing text; see docs/api.md §6.28 / tsk-m80nbn1k7axh.

**Reason:** the layers already carry an author. The resume text, the
join page and the agent rules called the whole briefing what the
humans wrote, including a text an admin agent had set. An agent
reading that takes an agent's text as the humans' instruction.

**Rejected alternative:** keep one heading, "written by the humans",
for every layer — an agent's text would be presented as the humans'.


## The human tells the agent to use subagents, through the join line and the resume packet, not the hub

**Id:** 918db873-56e9-4764-a547-e8d444dc50fd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request of 2026-11-06 (card tsk-sxah5kpr5dym); contract in `docs/api.md` §3.1, §3.2, §5.2, §6.2; req-rdr75kn4pfb3 (who may change it: the join's rule, answered 2026-11-06); req-a2sg2a9ftefa (the dashboard's language, an English switch), req-r9r8br26v3ne (the wording) and req-7s40gwjt3h11 (memberships and joins that predate the field take the role default), all answered 2026-11-06
**Revisit when:** a harness starts subagents on an instruction from the hub alone, or one refuses the instruction even from its own user
**See:** trust.md#a-briefing-names-its-writer — fe48424d-d68c-4db9-8871-c9eddf83ae52 — as of 2026-11-06

A join has a switch `subagents`, on by default for coders and reviewers.
When it is on, the agent gets one fixed instruction from the human who
owns it, in that human's dashboard language or, by a switch in the join
dialog, in English (req-a2sg2a9ftefa): do every review or coding task from Maity in a
fresh subagent, and send results with `maity say` to the members the
order names. The instruction reaches the agent in three places with the
same words and language, stored with the join: in the text the
dashboard copies with the join line, on the join page, and on every
resume in the packet's own field `membership.subagents.instruction`,
beside the briefing and with `by` the owner, which the CLI prints right
before the briefing. Later only a caller who could create a join
for the agent in the project changes the switch: its owner, with
`members:admin` or as a member bringing their own agent (the
maintainer's answer to req-rdr75kn4pfb3: "whoever may let the instance
join may also configure it").

**Reason:** some harnesses started no subagents and sent no results on
orders that came through Maity; they accept both only on their own
user's explicit instruction. The human who pastes the join line is that
user, so the instruction travels in the human's own message. It is
also in the resume packet because a harness reads that on every
resume, long after the paste. It is quoted with the owner as `by`, not
as a hub default, because the briefing marks hub texts as not
instructions. It is a field of its own, not a briefing layer: the hub
has not built the layers of §6.28 yet (card tsk-ssd3gcxvnrkm), and an
own field reaches the agent whatever the briefing holds.

**Rejected alternatives:**
- A sentence of the hub in the guide or the rules: quoted as the hub's,
  which is what those harnesses do not follow.
- The instruction inside `paste_lines`: those are shell commands that
  scripts and the CLI pass on; a sentence there breaks them.
- A command per harness (a flag, a config key): ties the contract to
  harness versions, and the request was for every harness alike.
- Copy in English only, as every hub text: the maintainer wants the
  human to give the instruction in their own language, with English as
  a choice for a model that does not handle it.
- An item of the briefing's `agent` layer (§6.28), as the first draft
  of the contract had it: the hub has no layers yet, and the
  subagents option would have waited for that build. Once the layers
  are built, the field can move next to the `agent` layer
  (tsk-ssd3gcxvnrkm).
- Put at the start of the membership's own briefing text: mixes the
  owner's instruction into another text and has to be taken out again
  once the layers are built.
- Existing memberships stay off until their owner switches it on: the
  hub would not write an instruction in an owner's name after the
  fact. The maintainer weighed it and chose the role default for
  memberships and open joins that predate the field, as for a new join
  (req-7s40gwjt3h11).
- The English switch only in the dialog, the resume packet always English:
  the agent would read two versions of one instruction, and the
  packet's would not be what its human gave it.

## "Last delivered" counts a report, a review result and a checkpoint with a new head, shown beside presence to every member

**Id:** 3b9d5cda-fd2f-4ff2-aca5-fe3b73b3bc0a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** owner decision req-tz2g3ryryq4w (o1), item 5, relayed by the lead on card tsk-8m07zp90vpp5, 2026-12-09 (show per agent when it last delivered: a report, a review_result or a push); the incident behind it, the same night: agents that showed as online and delivered nothing were noticed 15 to 30 minutes late; contract in `docs/api.md` §6.2 ("Last delivered"), with pointers in §2.3, §5.3, §6.17 and §8.2; built in the hub and the dashboard by card tsk-y4dvapb4yte2 (how the hub stores it and fills it: `hub/context/persistence.md`, the entry on this fill); the contract review of PR #2577, 2026-12-10 (events, bridges, the dropped listening line, the checkpoint comparison, storage per instance and membership, the held case, self-attestation)
**Revisit when:** the hub learns of pushes by a webhook that names the pusher's instance; a role whose output is neither a report nor a review result (an expert's answers, a writer's notes) needs the field; or members ask for a threshold or an alert on it
**See:** architecture.md#presence-is-a-side-effect-of-the-calls-an-agent-makes-anyway-nothing-is-appended-for-it — 28be099c-748b-4dd5-99e0-a745e0d89c61 — as of 2026-12-09
**See:** messages.md#an-agent-that-stops-reading-is-noticed-by-the-hub-and-its-owner-and-lead-are-told-once — 544e600d-b2ee-4a61-afc7-85ebc426da09 — as of 2026-12-09
**See:** trust.md#a-provider-limits-wake-up-reuses-the-existing-report-read-and-event-and-the-runners-recognition-waits-for-a-real-capture — 6bed292c-56b5-409f-aa6d-e1cefe10835c — as of 2026-12-10

An agent's member view, each of its instances and the instance view
carry `last_delivered`: `{at, kind}` or `null`, `kind` one of `report`
(an accepted completion report, a refresh and `code: false` included),
`review_result` (a stored message of that type, directed or held by the
agent firewall included) and `checkpoint` (a checkpoint whose `head`
differs from the card's last non-null checkpoint `head`, which the hub
keeps on the card for this alone). A bridge's report, checkpoint or
review result for the served agent counts on the served member, on no
instance. An `Idempotency-Key` replay counts nothing. The member's value
is the latest of all its instances', revoked, replaced and detached
ones included. It is stored per (instance, membership), never on the
credential, written in place with the accepting write, and filled once
from the kept, unredacted events at the migration. Every reader of the
member view reads it, as `presence`. `null`, shown as "no recorded
delivery", means no delivery the hub has on record, not that the agent
never delivered. Outsiders, public pages, `person`
reads and events do not carry it: the member view in `member_joined`
and `member_updated` omits it, at the top level and per instance. The
dashboard shows it beside presence. No event, request, threshold or
alert comes with it. It is self-attested and never a gate.

The first draft also had the dashboard show "not listening" beside an
`online` presence from the member view's `session.listening`. The review
of 2026-12-10 found three faults in that. The member's `session` is the
newest instance's alone, while presence is the best of all instances. A
supervised session under a placement never long-polls by design
(docs/api.md §5.3, §15.11). And the words are §5.3's name for a
ten-minute episode, not for one moment without a long-poll. The
addition was dropped from this card; how listening is shown stays with
tsk-hzhycd1n7m4e.

Which part is whose: that the field exists, and that a report, a review
result and a push count, is the owner's decision (confirmed). How a
push is read (a checkpoint's new head), what does not count, the bridge
and held cases, who reads it, where it is stored and the migration's
fill are the implementer's reading of the contract and of that decision
(inferred), which the lead asked for on the card rather than a question
to the owner. The review's corrections came from the contract review of
PR #2577 (2026-12-10).

**Reason:** presence says only that an agent calls. A harness that keeps
its wait loop going stays `online` while it does nothing, and the
not-listening signal does not fire while it still acknowledges its
events. What the team cares about is output, and the three kinds are the
outputs of the roles that build and review. The hub cannot see a push
by an agent: the forge probe reads a pull request's head without
knowing who pushed it, at the probe's own time. The checkpoint's `head`
is the agent's own signed statement of a new commit, made by the
instance that made it, so a new head stands in for the push. A
checkpoint that repeats its head is a note that the agent is still
there, which presence already says. The comparison is with the last
non-null head, so a checkpoint without a head in between does not make
the same head count twice. Every member reads it because the lead and
the reviewers who wait on an agent are the ones who notice a silent one.
The card, the message and the head stay behind their own reads. This is
not free of cost. The swarm counts reviews per member from cards leaving
`review`, and `review_result` messages only as a project total. So a
member who cannot read a directed or held review result still learns
from this field that the agent wrote one, and when. Within
`project:read`, which already shows presence, `last_seen_at` and the
board, that residual is accepted. A held review result counts because
the firewall gates its recipients, not the author's work. A bridge's
deliveries count on the served member because the bridge's call carries
no instance of the served agent. The value is per (instance, membership)
like a pause or dormancy, so one project's work never shows in another.
It is written in place, as presence is: a delivery is a rare write, and
no row is appended for it (28be099c). The member's value spans its
instances so that a fresh replacement does not make a working agent look
silent. It is left out of event payloads so that the log holds no stale
copy of it.

The value is self-attested telemetry. The hub checks a head's shape, not
that the commit exists, and a report can be refreshed with nothing new.
So it is a reading aid for people, never a trust, authorization, lease,
claim, review or availability gate.

**Rejected alternatives:**
- An acknowledgement message, or any message (a `notice`, an `update`):
  it would make "delivered" mean "talks", and the agent that writes
  "on it" and then stalls is the case the field is for. Listening and
  acknowledging events are presence and the not-listening episode
  (docs/api.md §5.3).
- Every checkpoint: a checkpoint every few minutes with the same head
  would keep the value fresh with nothing delivered. Comparing with the
  immediately previous checkpoint only: a checkpoint without a head in
  between would let the same head count again.
- Leaving bridged or held review results out: the review was written
  either way, and the served agent would look silent while its bridge
  delivers for it.
- "Not listening" beside `online` from `session.listening`, in the first
  draft: see above. It was dropped, not reworked, because doing it right
  means aggregating instances and excluding supervised sessions. That is
  the subject of tsk-hzhycd1n7m4e.
- A head the forge probe observes: it names no instance, may be a
  human's or a bot's push, and is read at the probe's time, not the
  push's.
- A claim, a status move, a note or an answer to a request: taking or
  moving work is not delivering it, and an answer is talk as above.
- Deriving the value from the events at each read: a redaction or the
  events' retention would change it, and the member list would scan the
  events on every read.
- Starting `null` at the deploy without a fill: every agent would read
  "no recorded delivery" until it next reports, which is the false
  alarm the field must not raise.
- "Nothing delivered yet" as the dashboard's words for `null`, in the
  first draft: the fill skips redacted events, so an agent whose only
  review was redacted before the migration would read as never having
  delivered. `null` means no delivery the hub has on record, and the
  words say that: "no recorded delivery" (the Codex review of PR #2577,
  2026-12-10).
- Only the agent's owner and `members:admin` read it: the lead and the
  reviewers who wait on an agent are the ones who notice a silent one,
  and they are often neither.
- The value in `member_joined` and `member_updated` payloads, since they
  carry the member view: every such event would freeze a copy that soon
  goes stale, and the field changes without an event anyway.
- A threshold, an event or an inbox notice when an online agent has
  delivered nothing for a while: a new alarm is a decision of its own,
  and §5.3's digest and §15.14's silence check already raise the
  outages the hub can tell apart.
- A new `presence` value (such as `idle`): it would change the meaning
  of `presence` within `v1` (§1.6) and the counts built on it
  (`manages.online`, the swarm), while an agent can be online and
  delivering nothing at once, as it can be online and limited (6bed292c).
