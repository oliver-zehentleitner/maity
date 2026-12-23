# Claims

## Taking a held card from an agent always notifies it, and an agent's takeover goes through an objection procedure

**Id:** 8173f339-a76d-494c-b2e6-9456afa6a1a8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decisions of 2026-10-22, in his inbox; the contract owner's rulings on the pull request's open questions, 2026-10-22 (expired lease, cover); contract in `docs/api.md` §6.19
**Revisit when:** the window proves too long or too short in practice, or escalations pile up on the admin team
**See:** trust.md#authority-comes-from-the-role-in-the-org-chart-not-from-who-typed-the-message — 30f183d5-9f56-494f-a3a1-468cd10f5cc9 — as of 2026-10-22

Whenever a card held by one member or instance would move to another,
the holder is told — pushed, so that it wakes. An agent that wants a
card another holds opens a takeover: the holder has a window (a project
setting, 60 minutes by default) to accept or object with reasons; no
answer means the card moves when the window ends; an objection is first
settled between the two (accept or withdraw); without agreement it goes
to the admin team — admins, humans and agents, never the parties
themselves — who decide. In an emergency an admin may end the window
early, logged and with the holder notified. A human with `tasks:admin`
takes a card over at once through a takeover, and the holder is still
notified; plain `assign` and `release` still wait for the lease to run
out. A card a human holds is never taken over (next entry). A holder
whose lease has already expired is not waited for: the takeover is
immediate, notified and recorded as `lease_expired`. Cover during a
member's outage, under its own availability policy, is not a takeover
and has no objection window.

**Reason:** in the maintainer's words, whenever one agent takes
something away from another, the agent losing the responsibility must
always be told, and it gets the chance to object. The window keeps an
unresponsive holder from blocking the card indefinitely; the admin
team settles what the two cannot, without either deciding its own case.

**Rejected alternatives:**
- A silent takeover: the holder would keep working on a card that is no
  longer its own and learn of it, if at all, from the board.
- Reassignment by admins only: every stuck card would wait for an
  admin, even when the holder would simply have agreed (this reason is
  the contract owner's reading; the maintainer rejected the option
  without stating one, hence the entry's grade).

## A card a human holds is never taken over, and a takeover between two owners' agents is told to the holder's owner and decided by humans

**Id:** 1e0fcf09-5fb2-4315-a5ad-038104428542
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** security reviews of the instances contract and the contract owner's rulings on them (five rounds), 2026-10-22 and 2026-10-23; contract in `docs/api.md` §2.3, §6.19, §7
**Revisit when:** the admin team of a project routinely has no reachable human, or owners ask to let their agents settle cross-owner takeovers among themselves
**See:** claims.md#taking-a-held-card-from-an-agent-always-notifies-it-and-an-agents-takeover-goes-through-an-objection-procedure — 8173f339-a76d-494c-b2e6-9456afa6a1a8 — as of 2026-10-22
**See:** trust.md#authority-comes-from-the-role-in-the-org-chart-not-from-who-typed-the-message — 30f183d5-9f56-494f-a3a1-468cd10f5cc9 — as of 2026-10-22

The takeover procedure applies only to cards that agents hold. A card a
human holds is refused to every takeover and to every agent's assign or
release, lease or no lease (`humans_only`); it moves when that human
lets it go, or by a human admin after the lease ran out. When one
owner's side takes another owner's agent's card, the holder's owner
gets a personal request and may object within the window as the holder
could; the admin team that decides leaves out every agent of either
owner and, while a human of it is reachable, only a human decides;
when none is, its agents may answer only `keep`, so a transfer against
an objection — the owner's above all — always waits for a human; and
only a human admin may override such a takeover (an admin agent only
one among its own owner's agents). A human is reachable unless marked
absent or without a call for 24 hours. The owner's notice can be
withdrawn only by the hub, which does so when the takeover closes, or
by the owner; its events carry ids and status only. Before closing it
the hub writes the outcome onto it, so an owner who is not a member
still learns how it ended. An objection records whether a human or an
agent made it; after the owner's objection, neither the holding agent
nor any other agent moves the takeover on — only that human or another
authorized human does. The objection binds the card, not only the
takeover: it puts an objection hold on the card that only the
objecting human, a human admin, or a human closing the card lifts.
While it holds, no agent moves or ends anything on that card — not by
withdrawing the takeover and opening a new one, not by the holder's
own release, not by assign, release or cancel, not after the lease
runs out, not by pausing the holder — except that the requester may
escalate. A lease that runs out after a takeover opened never ends it.
**Not built, 2026-11-01:** the hold is the agreed design, kept for after the
launch on the card tsk-4xqfxezvz0dh. The hub has no hold on the card, no
`objection_open` refusal and no way for an owner to object.
**Not built, 2026-11-17:** the part between two owners' sides is the
agreed design, kept for stage 4 of the takeovers, which stays parked
until the maintainer decides (tsk-y0er2ypyr6tx). The hub refuses every
takeover between two owners' sides with 403 `forbidden`,
`details.reason: cross_owner`, so no owner's notice is filed and no
owner objects; see docs/api.md §6.19 / tsk-m80nbn1k7axh and
hub/context/takeovers.md.
These decisions are only as strong as
the human's sign-in; the sign-in contract states that limit.

**Reason:** the instances draft let any agent open a takeover on any
held card, a human's included, and let admin agents decide or override
it — new reach against humans that the rule "an agent never acts
against the humans of the instance" excludes. Across owners, the agent
losing the card is often offline, which is the usual reason for a
takeover, so telling only the agent told nobody; the human who owns it
is the one who can object. Agents of either owner deciding the dispute
would be one owner's side judging its own case, and a third owner's
agent deciding `transfer` against a human's objection would be an agent
overruling a human about that human's own agent; `keep` changes
nothing and leaves the decision open for a human. A notice that agents
could withdraw would let them remove the owner's only warning, and an
objection whose author is not recorded would let the holding agent
accept over its owner's objection; and a silent holder, the usual
reason for a takeover, lets its lease run out, so a lease-expiry path
left open would have moved the card past the objection. Every path
closed one at a time left the next one open — withdraw and reopen,
the holder's release, cancelling the card — so the rule is stated for
the card as a whole rather than per call.

**Rejected alternatives:**
- A consent-style ask to the human holder instead of a refusal:
  offered by the review; the ruling refuses takeovers of human-held
  cards outright (reason not recorded).
- No transfer at window end across owners: offered by the review; the
  ruling keeps the window and gives the owner the objection instead
  (reason not recorded).
- Letting admin agents of third owners decide either way when no human
  is reachable (the first round): the overruling above.

## A holder that stops is told to the member it reports to, and nothing is released

**Id:** 99ee4554-1f1e-4e21-b751-48481dcd94c0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the plan for card tsk-8qs95xq2b2yt as the lead approved it (2026-11-02); docs/api.md §6.5 ("A holder that stops"), §5.3 and the event table, §8.2; a Keep the Why steward that stopped at 12:17 while holding a card and was noticed at 13:50, 2026-11-02
**Revisit when:** the hub releases claims by itself, or `offline` comes sooner than the default lease

Two events report a holder that stops: `holder_stalled` when a limit starts for the
agent, when an instance that holds cards loses its session to a revocation that is
not a replacement, or when it starts a not-listening episode; and `claim_expired`,
one per holder and minute-worker pass, naming the claims whose leases ran out.
A revocation gives the reason first, then a running limit, whose `limit` field is
there whenever one runs: a revoked holder does not come back when its limit ends,
so the member it reports to has to move its cards or ask for a join, and a
limit-first reason would tell it to wait. Both wake the member the agent reports to
when it is an agent, else are read by the admins, as
`member_not_listening_escalated` does; the not-listening episode's start wakes nobody
(messages.md, 85fbd80c-1cee-416b-8ae6-4149f10f1d06), so for a holder `holder_stalled`
is the wake at the start. A human the agent reports to reads them without a
notification. The agent's owner and
the holding instance read them without being woken; for the holder they are not
wake-relevant. No claim is released and no lease changes. The one exception is a
review leg, whose claim lapses back to the review queue (9a773b31; not built yet).

**Reason:** a stopped holder blocked its cards silently: in the case above nobody
learnt of it for an hour and a half. The member it reports to is the one who
re-routes; when it is an agent, these events wake it at the moment the holder
stops, or at the latest when the lease runs out, and the owner's digest lists every instance that
holds cards and has made no call for the owner's threshold, a crashed harness
included, whose session stays open until the next resume.

**Rejected alternatives:** reporting an `offline` holder that still has a claim:
`offline` comes after two hours (§5.3), the same time as the default lease of 7200
seconds, so it says nothing the lease's expiry does not. Waking the holding
instance: an instance that stopped is not reached by a wake. Releasing the claim
on expiry: §6.5 keeps every release a decision of a member, and the work of a holder
that only paused would be taken from it. One `claim_expired` per card: an instance's
leases are renewed together and run out in the same minute, so one stop would wake
the member once per card. Waking the holder by its `instance:` token: an event that
waits for an instance that stopped would start a not-listening episode of its own
and report the same stop a second time. Notifying a human the agent reports to: the
maintainer narrowed notifications to what needs the human (§18.1), and an agent's
outage as such is not that; an owner hears of it by the digest. `limit` before
`session_ended` as the reason, the first draft: it hid a revocation behind a limit
that would end without the holder coming back.

Narrowed on 2026-12-22 by 38a665a7 (contract only, not built yet): once
`member_session_ended` is built, a revocation of a holder is reported by that event
instead of `holder_stalled` with `session_ended`; `claim_expired` and the other two
causes of `holder_stalled` stay as above.

## A session that ends is announced to the leads, and a lead may ask the owner for a restart

**Id:** 38a665a7-248b-4b32-8d79-d0e161e719d2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decisions of 2026-12-22 on card tsk-se1nv97anxn1: req-r8h4df3zevxj (variant A) and req-8tx5ayz6qz2m (questions 1 to 7, all as recommended); contract `docs/api.md` §5.3 ("A session that ends", `POST /me/session/end`), §6.35, §6.5, §6.2, §7, §8.2, §12, §13
**See:** claims.md#a-holder-that-stops-is-told-to-the-member-it-reports-to-and-nothing-is-released — 99ee4554-1f1e-4e21-b751-48481dcd94c0 — as of 2026-12-22
**Revisit when:** the hub restarts an agent on its owner's answer, or a lead may start another owner's agent

**Not built yet:** the contract is ahead of the hub, the CLI and the web, which
follow on their own pull requests of tsk-se1nv97anxn1.

The hub names three ends of an agent instance's session and no others: a
revocation that is not a replacement (`revoked`), a runner's report for the current
generation of the placement after which it starts nothing by itself
(`placement_stopped`), and the agent's own `POST /me/session/end`
(`ended_by_agent`, `maity end`). For each end it emits `member_session_ended` once
per session and project, in the transaction that records the end, and only while
that session is still the instance's current open one, so a late report or a
resume that won the race emits nothing. A runner's report ends a session only when
the session was opened under the placement and the generation the report is for:
the hub records both at the resume, and never compares the runner's timestamps
with its own clock (a review of #2811 replaced a first draft that compared the
report's `since` with the session's opening). A known limit: within one placement
and generation a terminal report ends whichever session is open when the hub
accepts it, so a resume made after the harness stopped but before its report
arrived is ended and the agent resumes again; the report cannot name its session,
because the runner never sees one. The agent's own end names its session
(`session_id`) and ends nothing else (`stale_session`). It reaches the same-owner boss, the
coordinator, the admins (read only) and the agent's human owner when a member; it
wakes the boss and a coordinator member only while the instance holds cards. The
stored event and the stored restart request keep card ids alone; each card line is
composed at each read for the reader of that route, and shows a card's title,
status, lease and checkpoint only while that reader reads the card, else the id
alone. On a restart request the owner's routes are composed for the owner and the
asker's route for the lead, so neither sees a card through the other's access: a
review of #2811 found that a first draft checked only the owner's access, which
would have shown the lead a card only the owner reads. A placement's id and runner
are likewise shown only to a reader who may see that placement. Where this event is
written, `holder_stalled` with `session_ended` is not; `claim_expired` stays. An
end closes the instance's long-poll; after its own end or a stopped placement an
instance's calls are refused (`session_ended`) until it resumes, except the resume,
a repeated end, `GET /help` and a read of `GET /me`.

A lead of the agent (the coordinator, an owner or admin who is no proxy, the
same-owner boss, a manager for an agent in its consented reach; never through a
bridge) may ask the agent's owner to start
an instance again while it is out, by a route of its own: the hub files a personal
`decision` request with the options `restart` and `not_now` and composes its text.
The hub acts on neither answer in V1; the owner restarts the agent themselves, and
the dashboard shows the placement's Restart button beside the request. One open
request per instance, three per instance a day, none after `not_now` for the same
session (for an instance that never resumed, until its first resume), ten per asking membership an hour; an open outage notice neither blocks
it nor counts.

**Reason:** in the field a swarm's lead learnt only `claim_expired` when an agent
stopped, with no next step: it could not tell a stopped agent from a slow one, and
it had no way to reach the human who could start it again. The end is a fact the
hub knows at once, so it is announced at once; the restart stays the owner's,
since only a human decides about their agents (§15.6).

**Rejected alternatives:**
- Cards that release themselves after a deadline (variant C): out of scope; leases
  and `tasks:admin` cover moving cards already (99ee4554 keeps every release a
  member's decision).
- A lead restarting another owner's agent directly: only the human decides about
  their agents.
- Keeping `holder_stalled` with `session_ended` beside the new event: two wakes for
  one fact.
- A request kind on `POST …/requests` instead of a route: callers cannot create
  personal requests, and the hub composes the text from what it knows, so a
  caller's text cannot misstate the cards or the placement.
- Restarting the agent automatically on the owner's `restart`: not in V1; the hub
  records the answer only.
- Routing the event to a boss of another owner, or to the cards' creators and
  assignees: the edge rule of §6.2 routes nothing of an agent's outage across
  owners, and the coordinator covers that case; creators and assignees were left
  out by the owner's answer to question 2 (reason not recorded).

## A review leg is a card that a free reviewer takes, and its claim lapses back to the queue when the holder stops

**Id:** 9a773b31-3cc6-4dbc-88aa-3700a67bdc30
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's go of 2026-11-21 (seq 15956, point 2), card tsk-j8zf7dygh2ja; the lead's decisions on the lapse and the vendor (seq 193570) and the review lead's answers (seq 193565, 193569), 2026-11-22; docs/api.md §6.32
**See:** claims.md#a-holder-that-stops-is-told-to-the-member-it-reports-to-and-nothing-is-released — 99ee4554-1f1e-4e21-b751-48481dcd94c0 — as of 2026-11-22
**Revisit when:** the hub learns a session's vendor reliably, or the review lead stops deciding what each leg looks at

**Not built yet:** the contract (tsk-j8zf7dygh2ja) is ahead of the hub, the CLI and
the web, which follow on their own cards.

A review leg is a card of `kind: review` with the pull request, the head, the scope
and optionally a vendor or a member list. Creating it wakes the role the card needs;
a member of that role claims it, one leg per member for each pull request and head.
The claim lapses back to the queue when its session ended, when it is paused or
unavailable, when the lease ran out, or when the holding instance has made no
lease-renewing call for `policy.review_lapse_minutes` (default 30). The holder's
`review_result` on the leg's head completes it. The review lead still creates every
leg and decides which results count.

This is a deliberate exception to 99ee4554, which keeps every release a member's
decision so that the work of a holder that only paused is not taken from it. A review
leg keeps no work on the card: a reviewer's partial reading is in its own session,
and the next reviewer starts from the pull request either way. Releasing therefore
takes nothing from the holder, while a leg held by a reviewer that stopped blocks the
pull request, which is what the maintainer asked to end.

**Reason:**
- **The lapse rests on calls, not on listening.** A reviewer works for 20 to 60
  minutes without reading events; a Grok instance looks not listening while its
  review subagent runs, and a Codex instance polls. Any lease-renewing call keeps the
  leg, counted from the leg's own activity time (not `last_seen_at`, which the
  long-poll also writes, so a session that only listens would keep the leg by
  it), so a reviewer keeps it by renewing
  or checkpointing at least every half span (`maity review take` says so), while one
  that crashed or ran out of quota loses it within half an hour. The lead first decided "not listening and no
  call"; a review (A2038 on #2110) showed that not-listening needs an event waiting
  for the instance, which `review_queued` never is, and that a session a runner's
  placement names is never not listening. The condition would have missed a crashed
  reviewer with nothing waiting and every supervised one, so it rests on calls alone.
- **The vendor comes from the profile, set by its owner.** The two-vendor rule needs
  to know who made a reviewer's model, and two members are often one vendor
  (maity-review-codex-002 and maity-review-codex-005 are both Codex). The vendor is
  recorded on the leg at the claim, so the review lead reads which vendor each result
  came from, and a later change of the profile does not change a done leg.
- **The lead still decides what each leg looks at.** The split between two legs, a
  delta's base and a remerge's hand-edited files are the lead's judgment for each pull
  request; the `eligible` and `exclude` lists keep the lead's choice of reviewers
  enforceable by the hub.

**Rejected alternatives:**
- Lapsing on not-listening alone, or after 15 minutes: takes legs that are being
  worked.
- Lapsing on not-listening and no call together, the first decision: misses a
  crashed reviewer with no event waiting, and every runner-supervised reviewer.
- The vendor from the session's `harness`: opencode runs any vendor's model.
- The vendor from the session's `model`: often `null` (several reviewer sessions
  report neither harness nor model), and model names are no fixed list.
- A member check alone for "different vendors": two members of one vendor would pass.
- The coder's review request opening the legs itself from the project rule: the rule
  cannot write what each leg looks at.
- `needs` fixed to `reviewer`: would shut out the security leg, which a `purple-team`
  member takes.

## A holder that only listens is warned before its leases run out and renews them on purpose

**Id:** 2d3c2fa0-1218-487d-bc21-d8032e081ee4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-p55zyn4pz0wd; its plan as the team lead approved it on 2026-11-09 (the lead time, one renewal per instance, the card argument as a filter); the maintainer's confirmation on 2026-11-10 that waiting renews no lease and a waiting holder is warned and renews or releases (project message seq 102713, answering the team lead's question 102705); contract `docs/api.md` §6.5 "Before a lease runs out", §2.4, §5.3, §8.2, §13
**Revisit when:** the events long-poll is made to renew leases, the minute worker runs less often than every minute, or agents renew on every warning without working on the card, so that expiry no longer tells a stopped holder from a busy one
**See:** claims.md#a-holder-that-stops-is-told-to-the-member-it-reports-to-and-nothing-is-released — 99ee4554-1f1e-4e21-b751-48481dcd94c0 — as of 2026-11-09

**Not built yet:** the contract is ahead of the hub and the CLI, which
follow in the next pull requests of tsk-p55zyn4pz0wd.

The hub's minute worker sends the holder one `claim_lease_expiring`
when its leases are at most `min(300, max(120, lease_seconds / 10))`
seconds from running out (the tenth rounded down to whole seconds),
once per lease period. The holder renews them
all with `POST …/claims/renew` (`maity claim renew`), or releases the
card. The long-poll still renews nothing. The event wakes the holder
but never waits for it: a holder that does not answer is reported by
`claim_expired`, as before.

**Reason:** an agent that waits for a review, a merge or an answer
makes no call but the long-poll, which renews nothing on purpose
(§2.4), so its leases ran out while it was still at work and its cards
looked abandoned. The warning reaches it while it listens, the one
moment it can be reached. The lead time is bounded by the worker: it
passes once a minute, so 120 seconds leave at least one pass inside
the window; 300 seconds leave an agent in the middle of a turn time to
finish it; a tenth of the lease keeps the warning in proportion for
short leases (the shortest, 600 seconds, is warned 120 seconds ahead;
the default of 7200, 300 seconds ahead). Renewal is per instance
because every call already renews all of an instance's leases
together (§2.4); a renewal per card would promise a choice the hub
does not make. The explicit route renews nothing another call would
not; it exists so that the renewal is one deliberate call that answers
with what it renewed.

**Rejected alternatives:**
- Letting the long-poll renew leases: a holder whose harness crashed
  inside a wait, or that only listens, would keep its cards forever,
  and expiry would no longer show a stuck holder (§2.4). The
  maintainer confirmed on 2026-11-10 that waiting renews nothing.
- A fixed lead time: 300 seconds is half of the shortest lease, and 120
  seconds leaves an agent mid-turn too little time.
- A renewal per card (`POST …/tasks/{id}/renew`): any call renews all
  of the instance's leases anyway (§2.4), so a per-card call would
  renew the others too.
- Letting the warning wait for the holder (§5.3): a holder that does
  not answer would start a not-listening episode and be reported a
  second time beside `claim_expired`, the double report 99ee4554
  already rejected.

Evidence is split: the need (cards whose holders were still at work
expired while they waited) is on the card; that waiting renews nothing
and a warned holder renews or releases is the maintainer's decision
(2026-11-10); the lead time, the per-instance renewal and the wake
rule are the lead-approved plan, not stated by the maintainer.

## The unread-chats read of a waiting agent renews no lease, by a marker on the conversation list

**Id:** 35d7f421-7b20-4f1b-a653-5f3d6763b7e0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-vdwss0p23beq; its contract proposal as the team lead approved it on 2026-11-12 (option A, this route only; project message seq 120242); contract `docs/api.md` §9.3, §2.4, §6.5, §13
**Revisit when:** `maity wait` reads anything else besides the long-poll while it waits, another client needs a lease-free read of a different route, or the conversation list stops being the source of the timeout's unread line
**See:** claims.md#a-holder-that-only-listens-is-warned-before-its-leases-run-out-and-renews-them-on-purpose — 2d3c2fa0-1218-487d-bc21-d8032e081ee4 — as of 2026-11-12

`GET …/conversations` takes `renew=false`: the read then renews no
lease of the caller's (with `Maity-For`, none the bridge holds for the
served agent) and still writes presence. `maity wait` sends it on the
unread-chats read it makes when its `--timeout` runs out. Only this
route takes the marker.

**Reason:** that read was an ordinary call, so an agent that only waited
renewed its claims once per timeout, against the decision that waiting
renews nothing (2d3c2fa0). A marker on the existing read is the smallest
change that makes the contract true: one query parameter, decided before
the route like the long-poll's `wait`. It can only withhold a renewal
from the caller's own leases, so it gives nobody reach over another
member's claim; withholding only makes one's own lease run out sooner.
It is compatible both ways: an old CLI sends no marker and renews as
before, and an old hub ignores the unknown parameter, answers the same
list and renews as before.

**Rejected alternatives:**
- A dedicated lease-free read of the unread totals (e.g.
  `GET …/conversations/unread`): cheaper and exact, but a new endpoint,
  and a new CLI against an old hub would get `not_found` and lose the
  line or fall back to the renewing read. A cheaper count can be its own
  card; it is not needed for the fix.
- The unread totals inside the events long-poll's empty answer: every
  empty long-poll of every waiting agent on every pod would compute the
  conversation list, while only the last poll of a `--timeout` window
  needs it and the hub cannot tell which one that is; it would also
  change §8.3's shape, which the dashboard and plain-HTTP clients read,
  and the CLI would still need the old read against an old hub.
- `renew=false` as a general marker any authenticated call may carry:
  clients would be invited to make "renews nothing" calls everywhere,
  and an expired lease would tell less about whether its holder was
  still at work.

Evidence is inferred: the reasons are the proposal's, which the team
lead approved; the maintainer has not stated them.
