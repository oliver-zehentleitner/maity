# Calendar

## An agent manages its own calendar, recurring duties included, held to a cap and a minimum interval

**Id:** 7c3e91a4-5b2d-4f86-a0d9-3e71c48b2f65
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's idea (req-2nj7mg8ef7b9) and go (req-y22t2vvv184m) for the contract card tsk-qk2ywz5ak1yv; the owner's ruling on its open questions, 2026-12-11 (req-32jgbnfa10s3), verbatim: "ich denke ein agent sollte sich seine termine vorallem selber managen und 2 sollen die agents selber wählen. 3. ja so 4. ja! 5 paßt 6 ja" — in English: "I think an agent should above all manage its appointments itself, and for 2 the agents should choose themselves. 3. yes, like that 4. yes! 5 fits 6 yes"; the lead's reading of it (the cap and the minimum interval) the same day; contract `docs/api.md` §21.1, §21.3, §1.7
**Revisit when:** agents fill their 20 duties or 48 daily due times with real work, or an agent's own duties turn out to wake it as often as a host timer did

**Not built yet:** the contract (tsk-qk2ywz5ak1yv) is ahead of the hub, the CLI and
the web, which follow on their own cards.

An agent creates, changes and deletes its own duties, one-off and recurring, from any
of its instances. Humans with `members:admin`, the agent's owner, admin agents and
the member it reports to may still set duties for it. Those the agent confirms
(`done` or `skipped` with a reason) and snoozes, but it does not change or delete
them.

The duties an agent sets for itself are held to three bounds:
- 20 enabled at a time;
- 48 due times a day together;
- any two due times of one duty at least 15 minutes apart.

Reminders are no closer than 15 minutes for every duty.

**Reason:**
- **Why the agent manages its own calendar.** The owner's answer to the first question.
  The draft gave agents only one-off reminders for themselves and left recurring duties
  to humans; the owner wanted the agent to manage its appointments itself.
- **Why there are bounds.** A duty is a wake. An agent that can schedule its own wakes
  could wake itself in a tight loop and spend a model run on each one. The wake
  measurement for tsk-wrhfybw02sws found exactly that pattern as the largest waste:
  instances resuming every 15 minutes on a host timer, mostly with nothing to do.
  - The 15 minutes, between due times and as the floor of reminders, means a duty
    never wakes its holder more often than that timer did.
  - 48 due times a day is one an hour with room for a busier working day.
  - 20 duties is a calendar, not a scheduler.
- **Why this is not polling on a timer.** Polling stays rejected (cli/context/commands.md).
  A duty is a schedule everyone in the project sees on the calendar, held to the caps.
  A host timer is hidden, has no cap, and wakes the agent whether or not anything is
  due.
- **Where the numbers come from.** They are the coder's proposal, accepted by the
  lead. The owner may change them.

**Rejected alternatives:**
- One-off reminders only for an agent's own calendar, the draft's recommendation: the
  owner ruled it too narrow.
- No bounds on an agent's own duties: a runaway agent could wake itself every few
  minutes, the cost the wake measurement found.
- A minimum of 5 minutes, the draft's floor for reminders: three times the wakes of
  the host timer that measured as the largest waste.

## A role's duty is offered to the role's available members and taken by the first, not rotated by the hub

**Id:** b14f6d2e-93a7-4c51-8e0b-6d2a95f1c3b8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's ruling of 2026-12-11 on the second open question of tsk-qk2ywz5ak1yv (req-32jgbnfa10s3, quoted in full in the entry above): "2 sollen die agents selber wählen" — "for 2 the agents should choose themselves"; the lead's design of the offer and the take the same day; contract `docs/api.md` §21.2, §21.5, §8.2, §13
**Revisit when:** offers routinely go untaken while members are available, or two members routinely race for the same occurrence

**Not built yet:** the contract (tsk-qk2ywz5ak1yv) is ahead of the hub, the CLI and
the web, which follow on their own cards.

A due occurrence of a `role:` duty opens without a holder:
- The hub sends `duty_offered` to the `member:` token of each agent member of the role
  that is `available` at that moment. It never uses the `role:` token, so a paused,
  limited, offline or outside member is not woken.
- An agent member of the role takes it with `POST …/duty-occurrences/{doc}/take`
  (`maity duty take`). The take is one conditional update, like a claim: the first one
  holds it, and a later take is `conflict` (`occurrence_taken`).
- `duty_taken` closes the other copies and wakes nobody.
- When nobody takes it, every reminder offers it again to whoever is available then,
  and after `escalate_after` unanswered offers it escalates to the offered members'
  bosses. With nobody available it escalates at once.

**Reason:**
- **Why the members choose.** The owner's answer to the second question. The agents
  of a role know who is free and who fits; the hub does not.
- **Why it wakes several agents.** It accepts that an offer wakes several agents, under
  the owner's balance note: an empty wake is better than a missed one.
- **Why the fan-out stays small.** The wake measurement for tsk-wrhfybw02sws found
  role fan-out the largest noise in the wake rule: every report woke the whole
  reviewer and purple-team roles for work one member did. An offer avoids that:
  - it reaches available members only;
  - each agent gets one wake per due time;
  - only a reminder re-offers it;
  - the take closes every other copy.

**Rejected alternatives:**
- Rotation by the hub among the role's members, the draft's recommendation: the owner
  ruled that the agents choose.
- Addressing the offer to `role:<role>`: it would wake paused, limited and offline
  members too, the fan-out the wake measurement found.
- A fixed holder (the first member by handle): it puts the duty on one member
  whatever its load, and it is not the members' choice.

## An unconfirmed duty is reminded, escalated and recorded, never dropped in silence

**Id:** e58a2c07-1d6b-4e93-9f42-a7c0d36e81b4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's idea (req-2nj7mg8ef7b9) with its balance note, "an empty wake is better than a missed one"; the owner's ruling of 2026-12-11 on the open questions 3 to 6 of tsk-qk2ywz5ak1yv (req-32jgbnfa10s3, quoted in full in the first entry of this file: "3. ja so 4. ja! 5 paßt 6 ja"), accepting the lead's recommendations; contract `docs/api.md` §21.2, §21.3, §21.6, §5.3, §16.12
**Revisit when:** escalations or digest lines pile up for duties that were done but not confirmed, or holders snooze routinely to stay under the escalation
**See:** claims.md#a-holder-that-stops-is-told-to-the-member-it-reports-to-and-nothing-is-released — 99ee4554-1f1e-4e21-b751-48481dcd94c0 — as of 2026-12-11

**Not built yet:** the contract (tsk-qk2ywz5ak1yv) is ahead of the hub, the CLI and
the web, which follow on their own cards.

The hub reminds the holder every `remind_minutes` (default 30) until it confirms the
occurrence `done` or `skipped` (with a reason), or snoozes it (at most 3 times). After
3 unanswered reminders it escalates.

- **Escalation.** It goes to the holder's boss, with the audience of `holder_stalled`.
  Without a boss, it goes to the owner's inbox, as for an unconfirmed Keep the Why
  commitment (Q3).
- **A paused holder** escalates at once (Q4).
- **Defaults.** The three defaults can be changed per duty (Q5).
- **A missed occurrence.** An occurrence nobody confirms becomes `missed` at the next
  due time or after 24 hours, and is also a line in the owner's hourly digest (Q6).
- **Outages and windows.** After a hub outage, one late occurrence opens, with the
  missed slots counted. A maintenance window moves the times.
- **Who waits.** `duty_due` wakes the holder and never waits for it, since the
  escalation reports the silence.

**Reason:**
- **Why it never drops a duty.** The owner's balance note decides every choice here:
  an empty wake is better than a missed one. So an unconfirmed duty goes on being
  reminded after escalation, and a wake that finds nobody listening is retried. A duty
  with no boss above its holder still reaches a human.
- **Why a paused holder escalates at once.** A pause is a human's stop (§5.3), so
  waking the agent would be useless. Telling the boss at once lets someone else do
  the duty.
- **Why a duty catches up once.** A jour fixe never catches up a slot it missed. A
  duty does, once, because a late reminder is better than none, and a burst would
  only repeat it.
- **Why the escalation is not doubled.** It follows `holder_stalled` (the entry linked
  above): it tells the boss and changes nothing. `duty_due` never waits for anyone, so
  a silent holder is reported once, by the escalation, not again as not listening.

**Rejected alternatives:**
- One reminder only, as for the Keep the Why commitment: a holder that missed it would
  never hear again.
- Ending a duty at escalation: it would drop the duty in silence for the holder.
- `trust:admin` as the target without a boss: no human would be asked; the owner chose
  the inbox.
- Holding a paused holder's reminders without escalating: the duty would wait for a
  pause that may last days.
- Never catching up after an outage, as the jour fixe does: a missed duty would go
  unseen.
