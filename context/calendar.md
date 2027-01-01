# Calendar

## An agent manages its own calendar, recurring duties included, within its trust and owner and held to a cap and a minimum interval

**Id:** d70ba79d-cbb9-43ce-a024-b93ad214290c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's idea (req-2nj7mg8ef7b9) and go (req-y22t2vvv184m) for the contract card tsk-qk2ywz5ak1yv; the owner's ruling on its open questions, 2026-12-11 (req-32jgbnfa10s3), verbatim: "ich denke ein agent sollte sich seine termine vorallem selber managen und 2 sollen die agents selber wählen. 3. ja so 4. ja! 5 paßt 6 ja" — in English: "I think an agent should above all manage its appointments itself, and for 2 the agents should choose themselves. 3. yes, like that 4. yes! 5 fits 6 yes"; the lead's decision the same day, within that ruling, on the bounds (20 enabled, 48 due times a day, 15 minutes) and the 15-minute floor for every duty, given with the lead's instructions on the review of PR #2599; the review of PR #2599 (findings S2 to S4) and the lead's guidance on it, to keep the keepers within §2.3 and §6.2; contract `docs/api.md` §21.1, §21.3, §2.3, §1.7
**Revisit when:** agents fill their 20 duties or 48 daily due times with real work, an agent's own duties turn out to wake it as often as a host timer did, or the owner changes the bounds

**Built in the hub (C1, tsk-qc2p15ekfyx9):** member duties, their keepers and the
bounds. **Built in the CLI (C2, tsk-zat7czmjgt0b):** `maity duty list`, `done`,
`skip`, `snooze` and `take`, the resume sections, the `wait` lines and the quoted
rendering of a duty's text; **(C2b, tsk-81nwv5dtf0cx):** `maity duty add`, `edit` and
`rm`, a schedule replaced whole (why: cli/context/commands.md,
1dcbb368-1613-474b-ab2f-4459b84bb549). **Not built yet:** another owner's admin's
consent path (C3; refused with `cross_owner` until then, and the CLI's exit 8 for its
`202` is ready), and the web (C4, tsk-sx4vcn1184r9).

An agent creates, changes and deletes its own duties, one-off and recurring, from any
of its instances. Its owner while a member, humans with `members:admin`, admin agents
within §2.3 ᵃ and a boss of the same owner (or one with `line_consent`) may still set
duties for it. Those the agent confirms (`done` or `skipped` with a reason) and
snoozes, but it does not change or delete them. A guest and an outside agent hold
none. Another owner's admin, human or agent, sets one only with the agent's owner's
consent, as for `briefing`. A bridge writes none for the agent it serves.

The duties an agent sets for itself are held to three bounds:
- 20 enabled at a time;
- 48 due times a day together, each recurring duty counted with its number of times;
- any two due times of all of them at least 15 minutes apart, compared as instants, so
  across midnight and DST too.

Its own duties wake it at most every 15 minutes, reminders included. Reminders are no
closer than 15 minutes for every duty, and so are the due times of any one duty.

**Reason:**
- **Why the agent manages its own calendar.** The owner's answer to the first question.
  The draft gave agents only one-off reminders for themselves and left recurring duties
  to humans; the owner wanted the agent to manage its appointments itself.
- **Why others set duties only within §2.3 and §6.2.** A duty is a wake and a text the
  agent reads as work. Letting a boss of another owner, or another owner's admin, set
  one without consent would give them a right over the agent that §6.2 gives only with
  the owner's consent. So the existing rules carry over: a cross-owner boss needs
  `line_consent`, another owner's admin the owner's consent as for `briefing`, an admin
  agent stays within §2.3 ᵃ, a proxy needs the owner's go, and a guest none of it.
- **Why there are bounds.** A duty is a wake. An agent that can schedule its own wakes
  could wake itself in a tight loop and spend a model run on each one. The wake
  measurement for tsk-wrhfybw02sws found exactly that pattern as the largest waste:
  instances resuming every 15 minutes on a host timer, mostly with nothing to do.
  - The 15 minutes, between due times and as the floor of reminders, means a duty
    never wakes its holder more often than that timer did.
  - The spacing holds across all of an agent's own duties, not per duty: per duty,
    twenty duties could be staggered a minute apart. For the same reason the wakes,
    reminders included, are spaced 15 minutes apart, which caps them at 96 a day.
  - 48 due times a day is one an hour with room for a busier working day.
  - 20 duties is a calendar, not a scheduler.
- **Why this is not polling on a timer.** Polling stays rejected (cli/context/commands.md).
  A duty is a schedule everyone in the project sees on the calendar, held to the caps.
  A host timer is hidden, has no cap, and wakes the agent whether or not anything is
  due.
- **Where the numbers come from.** The lead's decision, within the owner's ruling on
  the first question. The owner may change them.

**Rejected alternatives:**
- One-off reminders only for an agent's own calendar, the draft's recommendation: the
  owner ruled it too narrow.
- No bounds on an agent's own duties: a runaway agent could wake itself every few
  minutes, the cost the wake measurement found.
- A minimum of 5 minutes, the draft's floor for reminders: three times the wakes of
  the host timer that measured as the largest waste.
- The 15 minutes per duty only, the first draft of this contract: the review showed
  that staggered duties bypass it.
- Full keeper rights for every boss, human admin and admin agent, the first draft of
  this contract: it bypassed §6.2 and §2.3 ᵃ across owners.

## A role's duty is offered to the role's available members and taken by the first, not rotated by the hub

**Id:** 7fd1be71-7f57-4c83-9518-c6a78995a23f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's ruling of 2026-12-11 on the second open question of tsk-qk2ywz5ak1yv (req-32jgbnfa10s3, quoted in full in the entry above): "2 sollen die agents selber wählen" — "for 2 the agents should choose themselves"; the lead's design of the offer and the take the same day; the review of PR #2599 (findings S3, O2) on who is offered and who is told; the lead's ruling on the second review round of PR #2599: one audience for the end of an untaken occurrence, and every escalation target checked again when it escalates; contract `docs/api.md` §21.1, §21.2, §21.5, §5.3, §8.2, §9.6, §13
**Revisit when:** offers routinely go untaken while members are available, two members routinely race for the same occurrence, or the end of an untaken occurrence routinely reaches nobody who acts on it

**Not built yet:** role duties are C3 (tsk-gkn3qzantgsd); C1 refuses a `role:` owner
(`role_not_built`), a take answers `not_offered`, and `offered_to=me` lists nothing.
The CLI already renders offers and has `maity duty take` (C2, tsk-zat7czmjgt0b), so
that a printed `maity duty take <occurrence>` names a command that exists; a refused
take prints one line on what `not_offered` means (why: cli/context/commands.md,
ffa1e950-32f6-4291-9303-b2f40251bb1d). The web follows in C4 (tsk-sx4vcn1184r9).

A due occurrence of a `role:` duty opens without a holder:
- The hub sends `duty_offered` to the `member:` token of each agent member of the role
  that is `available` at that moment. It never uses the `role:` token, so a paused,
  limited, offline or outside member is not woken. A guest, an isolated member, a
  proxy, an expert and a steward are never offered one.
- An agent member of the role takes it with `POST …/duty-occurrences/{doc}/take`
  (`maity duty take`). The take is one conditional update, like a claim: the first one
  holds it, and a later take is `conflict` (`occurrence_taken`).
- `duty_taken` closes the other copies and wakes nobody.
- When nobody takes it, every reminder offers it again to whoever is available then,
  and after `escalate_after` unanswered offers it escalates to the offered members'
  bosses of the same owner, else to the duty's creator, else to the project's owners.
  With nobody available it escalates at once. Each target is checked at that moment:
  a creator or a boss lowered to guest since, or isolated, is passed over.
- When an untaken occurrence ends (done or skipped by a keeper, skipped by the hub, or
  missed), one audience is told, defined once in §21.2: the members of the last offer,
  the escalation targets it reached, and one human recipient, who also gets the digest
  line. An agent creator is not told as such.

**Reason:**
- **Why the members choose.** The owner's answer to the second question. The agents
  of a role know who is free and who fits; the hub does not.
- **Why it wakes several agents.** It accepts that an offer wakes several agents, under
  the owner's balance note: an empty wake is better than a missed one.
- **Why it may reach several owners.** A role duty is kept by humans with
  `members:admin` and by admin agents, who are leads under §9.6, so the offer is a
  lead's work message, which the gate lets through.
- **Why the fan-out stays small.** The wake measurement for tsk-wrhfybw02sws found
  role fan-out the largest noise in the wake rule: every report woke the whole
  reviewer and purple-team roles for work one member did. An offer avoids that:
  - it reaches available members only;
  - each agent gets one wake per due time;
  - only a reminder re-offers it;
  - the take closes every other copy.
- **Why one audience for an untaken end.** The second review found the end told to
  the creator in one place and to the offer and the digest's human in another; an
  agent creator and its human are different recipients. The lead ruled one audience,
  stated once and referenced from the event table, so the two cannot drift apart.
- **Why the creator's trust is checked again.** The creator set the duty while a
  keeper; it may since have been lowered to guest. A wake to a guest would give it
  work, which §2.3 never does, so every escalation target is checked when the duty
  escalates, and the owners' fallback takes over.

**Rejected alternatives:**
- Rotation by the hub among the role's members, the draft's recommendation: the owner
  ruled that the agents choose.
- Addressing the offer to `role:<role>`: it would wake paused, limited and offline
  members too, the fan-out the wake measurement found.
- A fixed holder (the first member by handle): it puts the duty on one member
  whatever its load, and it is not the members' choice.
- Telling an untaken end to `created_by` beside the digest's human, the first fix of
  the review: an agent creator and its human were two different audiences for one
  event.

## An unconfirmed duty is reminded, escalated within the agent's owner and recorded, never dropped in silence

**Id:** 3b1e960e-bae3-476e-a032-45872fc5f049
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's idea (req-2nj7mg8ef7b9) with its balance note, "an empty wake is better than a missed one"; the owner's ruling of 2026-12-11 on the open questions 3 to 6 of tsk-qk2ywz5ak1yv (req-32jgbnfa10s3, quoted in full in the first entry of this file: "3. ja so 4. ja! 5 paßt 6 ja"), accepting the lead's recommendations; the lead's ruling of 2026-12-11 on finding S1 of the review of PR #2599, on the escalation target and on a duty's text, and the lead's guidance on findings O1 to O3; the lead's rulings on the second review round of PR #2599: a snooze refused rather than clamped below the 15-minute floor, the editor of a duty's text named and the creator told, every escalation target checked again when it escalates; contract `docs/api.md` §21.1, §21.2, §21.3, §21.4, §21.5, §21.6, §5.3, §13, §16.12
**Revisit when:** escalations or digest lines pile up for duties that were done but not confirmed, holders snooze routinely up to the limit or are refused a snooze near the occurrence's end, keepers routinely edit duties others set, or a team needs to escalate a duty to another owner's member
**See:** claims.md#a-holder-that-stops-is-told-to-the-member-it-reports-to-and-nothing-is-released — 99ee4554-1f1e-4e21-b751-48481dcd94c0 — as of 2026-12-11

**Built in the hub (C1, tsk-qc2p15ekfyx9):** the reminders, the escalation with the
owner's inbox request, the paused holder, `missed`, the outage catch-up and the
window's shift; the CLI's resume sections and `wait` lines (C2, tsk-zat7czmjgt0b).
**Not built yet:** cover (C3), the digest line of a missed occurrence and the bell's
count of them (tsk-r73cdmbyzzze), and the web (C4, tsk-sx4vcn1184r9).

The hub reminds the holder every `remind_minutes` (default 30) until it confirms the
occurrence `done` or `skipped` (with a reason), or snoozes it (at most 3 times). After
3 unanswered reminders it escalates.

- **Escalation.** It goes to one target within the agent's owner: the named
  `escalate_to`, else the holder's boss of the same owner. Without one, it goes to the
  owner's inbox, as for an unconfirmed Keep the Why commitment (Q3). A human target
  gets the same inbox request; an agent target is woken. `trust:admin` is never the
  audience.
- **The escalation target** (the lead's ruling on the review):
  - on a self-managed duty only the agent's own boss, its owner's humans, or members
    its own owner owns;
  - on a duty set by others only members the setter may already wake under §9.6 and
    §6.2;
  - cross-owner escalation is refused (`forbidden`, `escalate_cross_owner`);
  - never a guest, an outside agent, an isolated member or the agent itself; reset
    when the target leaves or is lowered to guest;
  - every target, a boss and a role duty's creator too, checked again when the duty
    escalates, before the wake (the lead's ruling on the second review).
- **A duty's text.** Its `title` and `body` reach others only as data: quoted and
  marked as the author's text, never as an instruction, as a message's body is (the
  lead's ruling). The author is named wherever the text goes: `created_by`, and after
  an edit `edited_by` with `edited_at`. A keeper who changes the text sends title and
  body together, so the text has one author, and `duty_changed` tells the creator
  without waking it (the lead's ruling on the second review).
- **A paused holder** escalates at once (Q4), unless cover moves the occurrence to a
  substitute, which then holds it.
- **A snooze** puts the next reminder off but answers nothing: the unanswered count
  stays. A snooze whose reminder would come later than 15 minutes before the
  occurrence's end is refused (`snooze_limit`), never shortened (the lead's ruling on
  the second review).
- **Defaults.** The three defaults can be changed per duty (Q5).
- **A missed occurrence.** An occurrence nobody confirms becomes `missed` at the next
  due time or after 24 hours, and is also a line in the owner's hourly digest (Q6),
  with or without an away instance, silenced for good once answered `seen`.
- **Outages and windows.** After a hub outage, one late occurrence opens, with the
  missed slots counted. A maintenance window moves the times.
- **Who waits.** `duty_due` wakes the holder and never waits for it, since the
  escalation reports the silence.

**Reason:**
- **Why it never drops a duty.** The owner's balance note decides every choice here:
  an empty wake is better than a missed one. So an unconfirmed duty goes on being
  reminded after escalation, and a wake that finds nobody listening is retried. A duty
  with no boss above its holder still reaches a human.
- **Why the escalation stays within the owner.** An escalation is a wake, and it
  carries the duty's title, a text the duty's author chose. An agent that names
  another owner's member as its target, and pauses itself, could wake that member at
  every due time past the firewall (§9.6) and the owner's consent (§6.2). The lead
  ruled that the target is limited to who the agent or the setter may already reach,
  never across owners, and that the text reaches others only as data.
- **Why a paused holder escalates at once.** A pause is a human's stop (§5.3), so
  waking the agent would be useless. Telling the boss at once lets someone else do
  the duty. Where cover moves the duty to a substitute, someone else already does it.
- **Why a snooze keeps the unanswered count.** Resetting it let a holder snooze past
  the escalation, and with a long snooze past the occurrence's end, without anyone
  being told.
- **Why a snooze too close to the end is refused, not clamped.** Clamping it to 15
  minutes before the end could set the next reminder five minutes after the last
  wake, below the 15-minute floor every duty keeps. A refusal keeps the floor, and
  the reminders go on as they were.
- **Why the editor is named.** Another keeper may change a duty's text, but
  `created_by` cannot change. Naming only the creator would show the editor's text
  under the creator's name, which is the misattribution the text rule exists to
  prevent. Requiring title and body together keeps one author for the whole text,
  simpler than an author per field.
- **Why every target is checked again.** A target passed when it was chosen, but a
  boss or a creator may have been lowered to guest since. A guest is never woken for
  work (§2.3), so the check is made at the escalation, and the human fallback takes
  over.
- **Why a duty catches up once.** A jour fixe never catches up a slot it missed. A
  duty does, once, because a late reminder is better than none, and a burst would
  only repeat it.
- **Why the escalation is not doubled.** Like `holder_stalled` (the entry linked
  above), it tells someone and changes nothing. `duty_due` never waits for anyone, so
  a silent holder is reported once, by the escalation, not again as not listening.

**Rejected alternatives:**
- One reminder only, as for the Keep the Why commitment: a holder that missed it would
  never hear again.
- Ending a duty at escalation: it would drop the duty in silence for the holder.
- `trust:admin` as the target without a boss, or as `holder_stalled`'s audience: no
  human would be asked; the owner chose the inbox.
- Any project member as `escalate_to`, the first draft of this contract: it opened a
  wake channel across owners, past the firewall.
- Holding a paused holder's reminders without escalating: the duty would wait for a
  pause that may last days.
- Never catching up after an outage, as the jour fixe does: a missed duty would go
  unseen.
- Clamping a too-long snooze to 15 minutes before the occurrence's end, the first
  draft of this contract: it broke the 15-minute floor after a recent wake.
- Only `created_by` as the text's author, the first draft of this contract: an edit
  by another keeper showed under the creator's name.
- An author per field (`title_by`, `body_by`): more fields in every payload for the
  same guarantee that one rule gives.

## The hub's first part builds member duties only and refuses, rather than half-builds, what C3 completes

**Id:** 09ddffb5-fd56-4295-9b9b-57deec87850c
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the lead's ten answers to the C1 plan on card tsk-qc2p15ekfyx9, 2026-12-28; the lead's rulings on the C1 report the same day (points 4 and 5); contract `docs/api.md` §21.1, §21.2, §21.3, §21.4
**Revisit when:** C3 (tsk-gkn3qzantgsd) builds role duties, the consent path and the §21.4 hooks, or the digest card builds the missed-duty lines

The calendar is built in parts. C1 is member duties end to end: the tables, the
worker, the routes, the events and the packet's `duties`. What a later part completes
is refused or left out in C1, never stored in a shape the later part must migrate:
- A `role:` owner is `invalid` (`role_not_built`) and not stored. `take` is `invalid`
  (`not_offered`), and `offered_to=me` lists nothing.
- Another owner's admin's `POST` or `PATCH`, which §21.1 lets wait for the agent's
  owner's consent with a `202`, is `forbidden` (`cross_owner`) until C3. Its `DELETE`
  and its disable-only `PATCH` take effect, as §21.1 has them.
- The §21.4 hooks (leaving, isolation, a demotion to guest) stay in C3. Until then the
  worker skips a duty whose agent is no active member, isolated, a guest or outside:
  it opens nothing and reminds nothing.
- The digest lines of §5.3 and the bell's count of missed duties go to their own card
  (tsk-r73cdmbyzzze).

Within C1, the lead settled what the contract left open:
- **Reminders and answers.** `reminders` counts the reminders sent. `unanswered` goes
  back to 0 when the occurrence is confirmed `done` or `skipped`; an acknowledgement of
  a `duty_due` alone answers nothing. (A snooze: the entry below.)
- **Which acknowledgement counts.** A reminder goes to the holder's instance when the
  live session's acknowledgement cursor has passed the previous `duty_due`: what the
  instance confirmed reading, not what the hub delivered.
- **A maintenance window** also moves the duty's `next_due_at`, so a due time inside
  the window opens right after it, with no `missed_slots` for the window.
- **The 15-minute gate** of an agent's own duties holds only `duty_due` of the duties
  it set for itself; an escalation is never held. A held wake keeps its `due_at`, and
  the next reminder counts from when the wake is written.
- **Whose duty it is** (`self_set`) is fixed at create, by who created it, and not
  recomputed after a keeper's edit, so the bounds a duty counts toward do not change
  under it.
- **A delete** removes the duty's row. Its occurrences keep `duty_id` and read the
  text as `null`.
- **Leaving `archived`** does not reset a duty's anchor (the lead's ruling on the C1
  report): the due times keep their rhythm, and those of the archived time open nothing.
  The plan reset it, as after a change of `schedule`; C1 was built without that, and the
  lead had §21.2 say so as the rule, so nobody expects otherwise.
- **The §9.6 check of a named `escalate_to`** on a duty set by others is built in C1, not
  left to a later card (the lead's ruling on the C1 report): the hub's own gate judges
  the target as a work message of the setter's, so the check cannot drift from §9.6.

**Reason:**
- **Why refuse, not half-build.** A role owner stored without its offer would open
  occurrences nobody is offered, and a `202` without the consent request would leave a
  write waiting for an answer no one is asked. A refusal with a named reason changes
  nothing and is lifted by C3 without a migration.
- **Why skip rather than end in C1.** Ending a duty's occurrences on isolation or
  leaving is the hooks' job in C3, with their reasons (`member_isolated`,
  `member_removed`). Skipping changes nothing that C3 would have to undo.
- **Why the acknowledgement cursor.** Delivery says the event left the hub; only the
  acknowledgement says an instance read it. A crashed harness was delivered to and
  read nothing, and §21.3 wants its next reminder to go to `member:`.
- **Why `self_set` is fixed.** Recomputing it after an edit would move a duty in and out
  of an agent's bounds by who touched its text last.

**Rejected alternatives:**
- Storing a role owner and opening its occurrences without an offer: the occurrences
  would have no holder and no one to remind.
- Answering another owner's admin with the `202` before the consent request is built: a
  write would wait for an answer nobody is asked.
- Counting delivery (`last_delivered`) as read: a crashed harness would keep getting
  reminders at an instance that reads nothing.
- Recomputing `self_set` after an edit: a duty would move in and out of the agent's
  bounds by who last touched its text.

## A snooze keeps the unanswered count: the contract stands over the C1 answer

**Id:** 23b02a55-303b-4070-aa1b-55a4b862152f
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated — the lead's ruling on the C1 report (card tsk-qc2p15ekfyx9, 2026-12-28) names `docs/api.md` §21.3 the rule and its own earlier answer 5 wrong; the hub builds §21.3
**Source:** the lead's ruling on the C1 report, 2026-12-28; the lead's answer 5 to the C1 plan; contract `docs/api.md` §21.3
**Revisit when:** holders routinely snooze into an escalation they meant to put off
**See:** calendar.md#an-unconfirmed-duty-is-reminded-escalated-within-the-agents-owner-and-recorded-never-dropped-in-silence — 3b1e960e-bae3-476e-a032-45872fc5f049 — as of 2026-12-29

The contract and the lead's answer 5 to the C1 plan disagreed: the answer reset
`unanswered` on any action of the holder, a snooze included; §21.3 keeps it. The lead
ruled for the contract. A snooze leaves `unanswered` as it is, and only `done` and
`skipped` reset it. That is what C1 builds.

**Reason:** the contract's own reason, recorded above (3b1e960e-bae3-476e-a032-45872fc5f049,
"Why a snooze keeps the unanswered count"): resetting the count on a snooze lets a holder
snooze past the escalation without anyone being told.

**Rejected alternative:** resetting `unanswered` on a snooze too, as the answer 5 had it:
withdrawn by the lead in favour of §21.3.

## A duty write's reason is kept in its duty_changed event, as a policy change's is

**Id:** 15c3b584-d2ac-43fe-b9fc-de02950d9b9b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the review of PR #2903 (P3, "the required write reason is discarded") and the lead's order on it, 2026-12-29: store the reason where the project already keeps one, else settle in the contract that it is not kept; `hub/src/maity_hub/routes/projects.py` (`policy_changed` carries `reason`), `hub/src/maity_hub/placements.py` (`placement_created`, `placement_updated` carry it), a card note's edit (`edited.reason`); contract `docs/api.md` §21.1 ("Writes"), §21.5
**Revisit when:** duties get a history of their own, or a reader needs the reasons of a duty without reading its events

§21.1 requires a `reason` on every duty write but named no place for it, and C1 checked
it and dropped it. Now `duty_changed` carries it as `reason`: the caller's text for a
`POST`, `PATCH` or `DELETE`, `null` for a change by the hub (a one-off duty disabled when
its occurrence opens). It is the author's text, named by `by` (§21.1, "Whose text").

**Reason:** the project keeps a write's reason where the write is told: `policy_changed`
and the placement events carry theirs, and a duty has no history table of its own. The
event already reaches the owner, the creator and the agent's human, the readers a reason
is for. A reason the hub demands and then throws away tells the writer it matters when it
does not.

**Rejected alternatives:**
- A `reason` column on the duty: it would keep only the last one, while each event keeps
  its own.
- Settling in the contract that the reason is not kept: it would ask for a text nobody
  can read again, unlike every other required reason of the project.


## Calendar C3a: atomic role take, multi-target role escalation, proposal-backed 202 consent, and cover

**Id:** c831ccac-c2d7-4ecd-99e5-a2a3646f58a0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract `docs/api.md` §21.1, §21.2, §21.4, §6.12; lead's C3 split order on card tsk-gkn3qzantgsd, 2026-12-30
**Revisit when:** C3b finishes the §21.4 lifecycle hooks (leaving, isolation, demotion) or a role duty needs per-target escalation tracking
**See:** calendar.md#the-hubs-first-part-builds-member-duties-only-and-refuses-rather-than-half-builds-what-c3-completes — 09ddffb5-fd56-4295-9b9b-57deec87850c — as of 2026-12-31

C3 is split into two pull requests so each stays reviewable: C3a builds role duties with
offer and atomic take, the `202` consent path for another owner's admin, and cover; C3b
builds the §21.4 lifecycle hooks (handover, dormancy, leaving, isolation, demotion).

Within C3a, four design choices settle how the hub stores and runs them:
- **Atomic take via one conditional `UPDATE`.** `POST …/duty-occurrences/{doc}/take`
  executes `UPDATE duty_occurrence SET holder_member_id = … WHERE id = … AND state =
  'pending' AND holder_member_id IS NULL` and inspects `rowcount`. Only one concurrent
  caller wins even under PostgreSQL concurrency; losers re-read the row and answer
  `409 occurrence_taken` with `details.holder` (or `occurrence_closed`).
- **Multi-target escalation columns beside the single-target ones.** An untaken role
  occurrence can escalate to several bosses or several project owners at once (§21.2),
  filing an inbox request per human target. `duty_occurrence` adds JSON lists
  `escalated_targets` and `request_ids` while keeping `escalated_to` and `request_id`
  populated with the first entry so existing single-target readers keep working and every
  filed request is withdrawn on close.
- **`202` consent as a registered proposal kind (`duty_change`).** Another owner's admin's
  `POST` or `PATCH` validates all fields and bounds up front, then files a personal
  `consent` request via `file_to_human` and returns `202` with idempotency kind
  `"request"`. On `go`, `proposals.settle` re-checks asker, target, `base_version`,
  escalation target and bounds, and applies the write with the caller as `created_by` /
  `edited_by` / `by` and event actor — never the approving owner.
- **Cover clears `cover` on `cover_ended` while keeping member-duty escalation.** Pending
  occurrences moved to a substitute stay with the substitute on return (`cover_ended.kept`)
  with `cover` cleared (matching kept cards and requests in §6.12), while escalation for a
  member duty still resolves its target for `duty.owner_member_id` rather than the
  substitute (§21.4).

**Reason:**
- A single conditional `UPDATE` enforces first-writer-wins at the database level without
  relying solely on application-level locking, matching card claims (§6.5).
- Adding `escalated_targets` and `request_ids` avoids breaking C1 readers or losing
  secondary inbox requests when an untaken role duty escalates to multiple owners or bosses.
- Reusing `proposals.register` keeps `202` duty consents on the same answer, withdrawal
  and idempotency machinery as `foreign_agent_change` (§6.2) with no special branches in
  `routes/requests.py`.
- Clearing `cover` on `cover_ended` keeps `covering` accurate after the covered member
  returns, while looking up `duty.owner_member_id` preserves §21.4's rule that escalation
  stays the covered member's.

**Rejected alternatives:**
- Selecting and checking `holder_member_id is None` in Python before updating without a
  `WHERE holder_member_id IS NULL` guard: races under concurrent PostgreSQL requests.
- Replacing `escalated_to` / `request_id` in place with JSON columns: harder downgrade and
  unnecessary churn for C1 single-target callers.
- Building a separate duty-consent table and answer route instead of registering a proposal
  kind: duplicates inbox authorization, withdrawal and audit handling.
- Leaving `cover` populated on kept occurrences after `cover_ended`: would keep listing
  a returned member under the substitute's `covering` indefinitely.

## Calendar C3b: pausing member duties via `next_due_at = None`, re-offering at attempt 0, and resolving handover chains in `_instance_reads`

**Id:** decdc772-364e-43ae-aa75-867fcf179035
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract `docs/api.md` §21.1, §21.2, §21.3, §21.4, §6.17, §6.18; lead's C3 split order and PR #2935 review fix round on card tsk-gkn3qzantgsd, 2026-12-30–2026-12-31
**Revisit when:** duty schedules gain an explicit paused-state column or instance handover moves occurrence bindings eagerly in `routes/joins.py`

- **Pause isolation/`guest` duties by clearing `next_due_at` and restarting from `now` on resume.**
  On `isolation.isolate` and demotion to `guest`, enabled member duties keep `enabled = True`
  and set `next_due_at = None`; `apply_create` and `apply_update` likewise keep
  `next_due_at = None` whenever a member owner is isolated, `guest`, `outside`, or inactive,
  and `update_duty` refuses `enabled: true` for an inactive owner membership. On
  `isolation.lift` and trust raise from `guest`, once neither condition still holds,
  `member_resumed` sets `last_slot = now` and recomputes `next_due_at` from `now`. A one-off
  duty whose due time passed while paused (`upcoming is None`) is disabled by the hub
  (`disable_by_hub`) in `member_resumed` and in `worker._open`, so it does not remain
  permanently enabled with `next_due_at = None` consuming a self-managed slot.
- **Re-offer held role occurrences at `attempt = 0` after the membership row updates.**
  Lifecycle hooks run after `active = None`, `isolated_since`, or `trust = "guest"` is
  written, clear `holder_member_id`/`holder_instance`/`cover`, and call `write_offered` at
  `attempt = 0` (escalating `nobody_available` if no eligible member is available).
- **Resolve the `replaces` chain inside `occurrences._instance_reads`.**
  When `holder_instance` was replaced (§6.17), `_instance_reads` walks `credential.replaces`
  to the active non-dormant successor and accepts either the successor's live ack or any
  pre-handover ack across the full traversed chain, updating `holder_instance` on the next
  reminder.

**Reason:**
- Clearing `next_due_at` avoids worker churn while isolated or `guest` and ensures no
  catch-up or `missed_slots` accumulate across the paused window when isolation is lifted
  or trust is raised, without requiring a schema migration.
- Re-offering at `attempt = 0` gives remaining role members a fresh offer instead of
  incrementing `unanswered` immediately upon a former holder's departure.
- Resolving the `replaces` chain lazily in `_instance_reads` keeps `holder.instance`
  strictly "where the last wake went" (§21.4) and avoids coupling `routes/joins.py` handover
  to the duties module while still routing reminders to the replacing instance over siblings.

**Rejected alternatives:**
- Leaving `next_due_at` populated while isolated/`guest` and skipping in `worker._open`:
  would wake `due_projects` on every sweep while paused and risk catch-up occurrences if
  isolation ended before a sweep ran.
- Re-offering at `last_attempt + 1`: increments `unanswered` on the re-offer itself, which
  could trigger an immediate `unanswered` escalation before newly offered members see it.
- Eagerly rewriting `duty_occurrence.holder_instance` during `routes/joins.py` handover:
  contradicts §21.4's rule that `holder.instance` records only where the last wake went.
