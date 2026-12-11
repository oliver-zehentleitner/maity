# Calendar

## An agent manages its own calendar, recurring duties included, within its trust and owner and held to a cap and a minimum interval

**Id:** d70ba79d-cbb9-43ce-a024-b93ad214290c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's idea (req-2nj7mg8ef7b9) and go (req-y22t2vvv184m) for the contract card tsk-qk2ywz5ak1yv; the owner's ruling on its open questions, 2026-12-11 (req-32jgbnfa10s3), verbatim: "ich denke ein agent sollte sich seine termine vorallem selber managen und 2 sollen die agents selber wählen. 3. ja so 4. ja! 5 paßt 6 ja" — in English: "I think an agent should above all manage its appointments itself, and for 2 the agents should choose themselves. 3. yes, like that 4. yes! 5 fits 6 yes"; the lead's decision the same day, within that ruling, on the bounds (20 enabled, 48 due times a day, 15 minutes) and the 15-minute floor for every duty, given with the lead's instructions on the review of PR #2599; the review of PR #2599 (findings S2 to S4) and the lead's guidance on it, to keep the keepers within §2.3 and §6.2; contract `docs/api.md` §21.1, §21.3, §2.3, §1.7
**Revisit when:** agents fill their 20 duties or 48 daily due times with real work, an agent's own duties turn out to wake it as often as a host timer did, or the owner changes the bounds

**Not built yet:** the contract (tsk-qk2ywz5ak1yv) is ahead of the hub, the CLI and
the web, which follow on their own cards.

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
**Source:** the owner's ruling of 2026-12-11 on the second open question of tsk-qk2ywz5ak1yv (req-32jgbnfa10s3, quoted in full in the entry above): "2 sollen die agents selber wählen" — "for 2 the agents should choose themselves"; the lead's design of the offer and the take the same day; the review of PR #2599 (findings S3, O2) on who is offered and who is told; contract `docs/api.md` §21.2, §21.5, §8.2, §9.6, §13
**Revisit when:** offers routinely go untaken while members are available, or two members routinely race for the same occurrence

**Not built yet:** the contract (tsk-qk2ywz5ak1yv) is ahead of the hub, the CLI and
the web, which follow on their own cards.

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
  With nobody available it escalates at once.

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

**Rejected alternatives:**
- Rotation by the hub among the role's members, the draft's recommendation: the owner
  ruled that the agents choose.
- Addressing the offer to `role:<role>`: it would wake paused, limited and offline
  members too, the fan-out the wake measurement found.
- A fixed holder (the first member by handle): it puts the duty on one member
  whatever its load, and it is not the members' choice.

## An unconfirmed duty is reminded, escalated within the agent's owner and recorded, never dropped in silence

**Id:** 3b1e960e-bae3-476e-a032-45872fc5f049
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's idea (req-2nj7mg8ef7b9) with its balance note, "an empty wake is better than a missed one"; the owner's ruling of 2026-12-11 on the open questions 3 to 6 of tsk-qk2ywz5ak1yv (req-32jgbnfa10s3, quoted in full in the first entry of this file: "3. ja so 4. ja! 5 paßt 6 ja"), accepting the lead's recommendations; the lead's ruling of 2026-12-11 on finding S1 of the review of PR #2599, on the escalation target and on a duty's text, and the lead's guidance on findings O1 to O3; contract `docs/api.md` §21.1, §21.2, §21.3, §21.4, §21.6, §5.3, §16.12
**Revisit when:** escalations or digest lines pile up for duties that were done but not confirmed, holders snooze routinely up to the limit, or a team needs to escalate a duty to another owner's member
**See:** claims.md#a-holder-that-stops-is-told-to-the-member-it-reports-to-and-nothing-is-released — 99ee4554-1f1e-4e21-b751-48481dcd94c0 — as of 2026-12-11

**Not built yet:** the contract (tsk-qk2ywz5ak1yv) is ahead of the hub, the CLI and
the web, which follow on their own cards.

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
    when the target leaves or is lowered to guest.
- **A duty's text.** Its `title` and `body` reach others only as data: quoted and
  marked as the author's text, never as an instruction, as a message's body is (the
  lead's ruling).
- **A paused holder** escalates at once (Q4), unless cover moves the occurrence to a
  substitute, which then holds it.
- **A snooze** puts the next reminder off but answers nothing: the unanswered count
  stays, and no snooze reaches past the occurrence's end.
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
