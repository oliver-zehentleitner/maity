# Takeovers

## Time moves a takeover on in two places that settle alike

**Id:** 909c92a1-e1e1-49a4-822c-0a9706791a4e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (`docs/api.md` §6.19), structure agreed with the hub's owner

An open takeover whose window ended is transferred (`window_elapsed`)
both lazily — every takeover call and every takeover open runs
`takeovers.settle` for its project first — and by a worker thread per
process (`takeovers.Worker`, like the image worker) that sweeps the
projects with due takeovers. Both call the same function under the
project lock, and the transfer is a conditional UPDATE on the status, so
the worker and a request, or two pods, never transfer one takeover
twice. The card routes never settle; a card read can show a takeover
whose window just ended until the next sweep.

**Reason:** a window ends without anybody calling, so a worker is
needed; the lazy path makes a call right after the window ended see the
result at once. The hub has no generic tick to hook into, and one was
not to be built for this alone.

**Rejected alternatives:**
- Only the worker — a holder's `accept` a second after the window ended
  would be refused or accepted depending on the sweep's timing.
- Settling on every card read — a write inside every read for a rare
  case.

## A takeover from an instance that is replaced or removed is cancelled, not carried over

**Id:** 152b59cd-7978-4268-ada4-e1aaa56ebeb1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-23 (`docs/api.md` §6.17, §6.19)

When a `replaces` exchange moves the held card to the new instance, an
open takeover whose `from` names the replaced instance is closed
`cancelled`. Removing a member cancels every open takeover in which it is
holder, receiver or requester. After any card write the card routes
call `takeovers.reconcile`: a takeover whose card no longer sits with
`from` is closed — `how: decided` when a human with `tasks:admin` moved
it, `cancelled` otherwise.

**Reason:** §6.19 cancels a takeover when the card stopped being held by
`from` "some other way" and names a replacement among the changes that
take a card from its holder. The requester learns of it through
`takeover_closed` and may open a new one against the new instance.

**Rejected alternatives:**
- Rewriting `from` to the new instance — the holder that was asked is
  gone, and the window it had would silently pass to an instance that
  never saw the request.

## A disputed takeover is escalated as a proposal the admin team answers with a reply

**Id:** a6b20212-5fbe-401e-8e63-d609d597b6d3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (`docs/api.md` §6.19, §7); the mechanism agreed with the hub's owner

The escalation is a `decision` request to `trust:admin` with the replies
`transfer` and `keep`, filed through `requests.file_proposal` and carrying
the proposal kind `takeover_escalation`. Its answer settles the takeover
through `proposals.settle`. Three additions to the proposal mechanism make
this possible:
- an `Answerer.predicate` refuses parties (`party_to_takeover`) and
  everyone outside the admin team (`admin_team_only`), wherever the
  scope is checked;
- `Answerer.reply_required` refuses a text without a reply;
- `Settlement.reply_id` tells the settle hook which reply was chosen.

Within one owner an admin agent may answer, as an admin agent may
override. Closing the takeover in any other way withdraws the request
with the reason `takeover_<how>`.

**Reason:** the proposal kinds already route every close of a request,
including the hub's own, to one settle hook. A takeover-specific branch
in the request routes would have been a second path. `takeover_id` is a
column of its own, not a proposal field, because the request view (§7)
shows it.

**Rejected alternatives:**
- A hook of its own in the answer route — the withdrawal and the hub's
  closes would each have needed it too.
- Storing `takeover_id` only inside `request.proposal` — the contract
  shows it on every request.

## The receiver is checked when the takeover opens and again when it moves

**Id:** becc45c4-b62c-4f76-a818-42da5c3a219a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-etcv35n9s1zy (hardening: work state ends with the role that allowed it); `docs/api.md` §2.3, §6.2, §6.19

A takeover names its receiver when it opens, and the card moves up to an
hour later. Opening refuses a receiver that takes no cards (an expert, a
guest, an isolated member) or one paused; `transfer` checks the receiver
again under the project lock (`_takes_cards`, `_paused`) and ends the takeover
`cancelled` without a move when it no longer takes cards or new work. A drop to
`guest` and an isolation also end the member's open takeovers at once
(`membership_removed`), as a removal does, and release its claims.

**Reason:** the receiver's standing can change during the window; only a
check at the move itself holds for every path that changes it, while the
cancels on the guest and isolation paths make the board show the end at
once rather than at the next settle.

**Rejected alternatives:** checking only at open — a demotion or an
isolation inside the window would still hand the card over. Refusing
the holder's `accept` instead of cancelling — the holder cannot fix the
receiver's standing, and the takeover would stay open with nobody able
to end it but a withdrawal.

## A takeover between two owners' sides is refused until the owner's notice and objection exist

**Id:** 522ca220-4ca8-41c3-aaec-9dd51ad2ac87
**Type:** workaround
**Status:** active
**Evidence:** inferred
**Source:** the code (`takeovers.cross_owner`, `is_cross_owner`, `open_takeover`, `guard_move`, `_admin_team_answers`, `_settle_escalation`); docs/api.md §6.19 "Between two owners", marked "not built yet" by card tsk-m80nbn1k7axh on the lead's decision of 2026-11-17 that the contract says what is built; card tsk-y0er2ypyr6tx (stage 3, takeovers within one owner), whose body parks stage 4, the cross-owner takeovers, until the maintainer answers; the clean-up audit's item 7 on card tsk-es10trywfqs7 and the lead's choice there to record the deviation rather than build it
**See:** https://github.com/oliver-zehentleitner/maity — 1e0fcf09-5fb2-4315-a5ad-038104428542 — as of 2026-12-14
**Revisit when:** the maintainer decides on stage 4 (tsk-y0er2ypyr6tx), a card builds the owner's notice, objection or `retract`, or the cross-owner target is dropped from §6.19

The contract's target for a takeover in which the holding agent's owner
differs from the receiver's or the requester's (the owner's personal
`decision` request with `let_it_move` and `object`, the owner's
`respond`, `takeover_id` and `takeover_outcome` on that notice, the
owner in the `takeover_*` audience, the human-only admin team) is not
built. The hub refuses instead, with 403 `forbidden`, `details.reason:
cross_owner` and the message "a takeover between two owners' agents is
not supported yet" (`takeovers.cross_owner`), in every place a card could
cross owners: `POST …/tasks/{id}/takeover` for every caller, a human
with `tasks:admin` included; an agent's `assign`, `release` (the caller
counting as the receiver) or `PATCH assigned_to` after the holder's
lease ran out (`guard_move`); and, failing closed, an escalation of such
a takeover, whose answer is refused as `cross_owner`
(`_admin_team_answers`) and whose settlement raises it
(`_settle_escalation`). A human's move after the lease keeps §6.5 and is
not refused. §6.19 keeps the target text, marked "not built yet"; the
intended contract does not change, this records what the hub does today.

**Reason:** the target rests on the holder's owner being told and able
to object, since across owners the holding agent is usually the one that
is offline. Without that notice a cross-owner takeover would move
another owner's agent's work with nobody on that side told, which the
decision in `context/claims.md` exists to prevent. Refusing keeps the card
with its holder, the status quo the target itself falls back to.

**Rejected alternatives:**
- Building stage 4 now: parked on tsk-y0er2ypyr6tx until the maintainer
  decides; the audit's option (b), not chosen.
- Letting cross-owner takeovers run under the one-owner rules: the
  holder's owner would never hear of it.
- Removing the target from §6.19: the lead kept the intended contract
  and marked it instead, as for the objection hold (tsk-4xqfxezvz0dh).
