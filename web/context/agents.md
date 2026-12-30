# Agents

## A join's state comes from its fields and the hub's clock; Revoke stays a minute past expiry

**Id:** b8c3a4f4-1e21-4de1-9a82-7abe86456259
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's report of an expired join still listed as open, relayed by the coordinator, 2026-10-22; web PR #107 and its review, 2026-10-22
**Revisit when:** the hub sends a join's state itself, or a join's lifetime becomes much shorter than a minute

Join an agent lists each join with the state its fields give, in the
hub's order: revoked, used, burned (three wrong codes), expired; open
joins first, the others muted and labelled. Expiry is judged by the
hub's clock: this browser's clock corrected by the `Maity-Server-Time`
of the last answer (docs/api.md §1.2), re-judged every 10 s while the
view is open. A join that expired less than a minute ago keeps Revoke,
and a Revoke the hub refuses (`invalid_transition`) is said and the list
re-read.

**Reason:** Revoke is the safety valve for a leaked line. A browser whose
clock runs ahead would hide Revoke while the hub still accepts the line;
the hub's time, and a minute's grace in which the hub decides, keep the
valve where it is needed. The order mirrors the hub's, so the page never
calls "expired" what the hub calls "used".

**Rejected alternative:** the browser's clock alone — wrong by the
client's skew, which on a laptop can be minutes. Hiding Revoke exactly at
`expires_at` — the second the hub and the page disagree is the second a
leaked line is pasted.

## Joining an agent happens in Agents: a panel under the title, open joins as seats in the grid

**Id:** d80f865d-5b59-4ad1-8cc2-c1079d13869c
**Type:** decision
**Status:** superseded
**Superseded by:** 621d28a8-36f5-4ebd-a90a-f7d729d7af34
**Evidence:** confirmed
**Source:** the maintainer's wish that Join an agent be part of Agents, not a page of its own (tsk-rf6qynscm6px), 2026-10-23; the designer's layout for it, 2026-10-23; the dashboard's implementation, 2026-10-23
**Revisit when:** joins get a lifecycle of their own beyond open, used, expired, burned and revoked, or the Agents view is split

Join an agent is no longer a tab. Agents' title row has **+ Join an agent**
(owner and admin), which opens an inline panel under it, closed by
default and open at once in a project without agents or at
`#/p/<slug>/agents/join`; the old `#/p/<slug>/join` opens the same. The
form keeps its logic (js/join.js) in two columns; a made join's line
takes the form's place, with Join another and Done. An open join is a
dashed **open seat** at the front of the agents' grid; the rest of the
joins are folded at the view's end as Earlier joins.

**Reason:** joining is how an agent gets into that view, so the action
sits where its result appears; an open join is a member that has not
arrived yet, so it stands among the members, not in a list of its own.
The record of old joins is rarely needed.

**Rejected alternative:** a modal dialog for the form: it hides the grid
the seat appears in, and the panel works the same at 390 px. Open joins in
a section of their own below the cards, the first idea: it kept them
apart from the team they join.

## Agents are shown by owner/handle only where the short handle is shared in the project, and one's own profiles always

**Id:** d21eff03-cd0b-4977-9e9f-85eb7cc5cbed
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.3 (the global name, shown inside a project wherever two members share a short handle), §8.6 (long mentions, a human comes first, ambiguous_mention), the card tsk-zx7brc52q9xg, 2026-10-25; the dashboard's implementation, 2026-10-25
**Revisit when:** handles become unique per instance, or the designer wants the long form everywhere

One helper (`M.dom.handleOf`) decides per project: an agent whose short
handle another member of the project also has is shown by its `name`;
everyone else, every human included, by the short handle. The picker
uses the same rule on the list it reads, so what it inserts is what the
hub resolves. One's own profiles on the account page always show the
long name; the join panel names them as members are named in the project. The hub's `ambiguous_mention` is put in words by the shared
status line, so every composer says it the same way.

**Reason:** the short handle is what people read and type in a project;
showing `owner/handle` everywhere would lengthen every line for the
rare case. Deciding by the project's own member list mirrors the hub's
rule exactly, so the dashboard never shows a short handle the hub would
refuse in a mention. A human keeps the short one because the hub resolves
it to the human first.

**Rejected alternative:** the long form for every agent in every view:
noise for the common case. Translating the refusal in each composer:
six places to keep in step instead of one.

## A join for an agent that is already a member asks which instance it makes, replace preselected

**Id:** 48b11115-3f26-4f0b-b3c6-7e50cb6d9b90
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's incident: after a lost first join, a new join for the same agent failed with "the agent is a member: new_instance or replaces" and the dialog had no way to say it (tsk-02251dpwm8kp), 2026-10-25; docs/api.md §3.1, §6.17; the dashboard's implementation, 2026-10-25
**Revisit when:** the hub lets a member's join change the membership, or the designer reworks the join panel

When the chosen agent is a member of the project, the join panel shows a
choice instead of role, areas and briefing (whom it reports to has a field
of its own, e69c571c): **Replace
instance** with the member's active instances (presence, cards held) or
**Start another instance** with the team's count against its limit.
Replace is preselected when there is an active instance. The join then
carries only the agent, the expiry and `replaces` or `new_instance`. A
refusal `instance.required`, or `differs_from_membership` on a field the
form sent (the hub checks the membership's fields first; either way the
list on screen was stale), reads the members again and offers the same
choice; the human creates it again.

**Reason:** the usual way here is the incident's: an instance whose
credential got lost, which a replacement takes over with its cards;
another instance beyond the default limit of one is refused anyway. The
membership's fields must be omitted or equal for a member's join, so
offering them would only invite an `invalid`; they change on the card.
The hub's refusal is the final word, as the list may be older than it.

**Rejected alternative:** creating the join right after the refusal with
a guessed choice: replacing revokes a credential, which the human picks.
Keeping role and areas in the form and sending the membership's values:
the human would see fields that do nothing.

## A first join may name whom it takes over from and the hand-over; a message's hand-over links to Messages

**Id:** 3d623647-4575-492b-9252-e215afa0e87e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §3.1, §5.2, §6.2 (contract #896); the card tsk-tj523m1r2z7y; the hub's part (#900); the dashboard's implementation, 2026-10-31
**Revisit when:** the hub gives a message a page of its own, or offers a search for cards and messages a field could use
**See:** agents.md#a-join-for-an-agent-that-is-already-a-member-asks-which-instance-it-makes-replace-preselected — 48b11115-3f26-4f0b-b3c6-7e50cb6d9b90 — as of 2026-10-31

The join panel has two more fields for a first join, hidden like the
membership's fields when the chosen agent is already a member:
**Takes over from**, a choice of the project's agent members other than
the chosen agent (for a member bringing their own agent, only their own
agents, as the hub allows), hidden when there is none to choose; and
**Hand-over**, a text field for a card id or a message's number, sent as
a number when it is all digits. The hub's refusals (`first_join_only`,
`not_an_agent_member`, `not_found`, `not_readable`, a member's limit on
`takes_over`) are said in words at the field. A join and a member that
named them say "Takes over from @handle; the hand-over is in …", the
handle linking to the member and a card to its page. A message has no
page of its own, so "message #seq" links to the project's Messages view.

**Reason:** the contract lets the hub check both values, and its answer
is the final word. A text field takes either kind of hand-over without
the panel first reading every card and message. A link to Messages
still leads the reader to where the message is listed.

**Rejected alternative:** a picker of cards and recent messages: it
would read the whole board and the event window for one optional field,
and a message to all from before that window could not be named. An
unlinked "message #seq": it leaves the reader nowhere to look.

## Placements are a section of Agents; stop goes at once, restart asks once more, consent stays in the inbox

**Id:** 5273b057-4d96-41b8-bd5f-e52f8828450c
**Type:** decision
**Status:** superseded
**Superseded by:** 8426bc5b-c714-4cb1-82c0-eeda3c0215e9
**Evidence:** inferred
**Source:** the maintainer's inbox decision to show the agents' lifecycle beyond spawn (tsk-dkgmeb3gx4nd), 2026-10-25; docs/api.md §15.5–§15.7, §15.10; the dashboard's implementation, 2026-10-25; the designer was not asked yet
**Revisit when:** the designer answers on the row layout, the hub lets the dashboard know runner ownership in the placement itself, or placements get a page of their own

Where an agent runs is a section of the Agents view, after the grid:
one row per active placement with what is wanted and what the runner
last reported. Stop and Start are one `PATCH` of `desired` each, Stop
without a question; Restart asks once more inline before its `POST`; a
new join is offered only when the placement's credential is revoked
among the credentials the view already reads. Actions show for a human
admin who is the owner (`owner_id`) of the placement's runner — `GET
/runners` also lists runners attached where one is an admin — or the
agent profile's owner. A placement waiting for consent offers only the
link to its inbox request: there a stop would withdraw it and a restart
approve it.

**Reason:** the agents' cards are where people look for an agent, and
the section reuses the credentials the view reads anyway. Stopping is the
contract's safe direction; a restart ends a working session, so one more
click is worth it. Approving here would duplicate the inbox, the one
place that answers requests, and its audit.

**Rejected alternative:** a column of the members table: Members lists
humans too and has no room for the reported state. A modal confirmation
for restart: one more click inline does the same at phone width. Asking
the hub for each credential to decide on `rejoin`: the view has them.

## Where they run is the Agents page's second tab; on /agents it is a tab of one's own agents per project, beside Maintenance notices

**Id:** 8426bc5b-c714-4cb1-82c0-eeda3c0215e9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer in chat, 2026-11-11 (card tsk-3s3eb6bsp15n: the section becomes its own tab between Agents and Organisation; then the same for /agents, with Maintenance notices a tab too); the coordinator confirmed the reading of "between Agents and Organisation" the same day; contract `docs/api.md` §16.11 (#1661)
**Revisit when:** `/agents` merges into `/<me>/agents` (tsk-zrjxhxanfwzd), or the per-project reads of the /agents tab are found slow for a human with many projects (context/routing.md, `GET /me/placements`)
**See:** agents.md#placements-are-a-section-of-agents-stop-goes-at-once-restart-asks-once-more-consent-stays-in-the-inbox — 5273b057-4d96-41b8-bd5f-e52f8828450c — as of 2026-11-11

What the earlier entry decided about the rows still holds: stop at once,
restart asked once more, consent left to the inbox. What changed is
where the list stands. The project's Agents page has its own tab row,
which read Agents | Organisation, and now reads Agents | Where they run |
Organisation. Where they run opens `/<owner>/<slug>/placements`, the
project view §16.11 names. It has no tab in the project's top row, which
has no Organisation either, so Agents stays marked there, as Team stays
marked for its own Organisation. The Agents page no longer reads the
placements at all. The tab row shows even without `js/org.js`; only its
Organisation entry needs it. The view is open to every member who reads
the project, and an agent sees the list without the human's tab row.

`/agents` gets the same treatment: Agents at `/agents`, Where they run at
`/agents/placements` and Maintenance notices at `/agents/maintenance`. The
last of these was the part under the list, and its heading becomes the
tab's `h2`. Where they run there is one section per project the human
reads where one of their agents is a member. Each section reads
`GET …/placements` once the tab opens and lists only those agents'
placements, with the same per-row actions. It offers no start form,
since starting stays on the project's tab, where the runners attached to
that project are known. The sections' heading ids get a suffix, so that
several stand on one page.

**Reason:** the maintainer asked for a tab. The only row where Agents and
Organisation stand side by side is the Agents page's own, so that is
where the tab goes. One list across projects needs one read per project
because the contract has no cross-project read (context/routing.md).

Renamed 2026-11-12: the tab is **Managed agents** on both pages (79438329), at the same paths.

Narrowed 2026-12-22 (be88f089): the tabs, their paths and the missing start form on `/agents`
still hold; what `/agents/placements` lists changed, from one section per project with one's
own agents' rows to the one list of running agents, one's own agents and every agent on one's
own runners, grouped by project or by runner.

**Rejected alternatives:**
- A tab in the project's top row after Agents. That row has no
  Organisation for it to stand before, and a second agents tab there
  would split one subject over two places.
- A start form on `/agents`: it would first have to ask which project,
  and that question is the project's tab.
- Every placement of each project on `/agents`: the page is about one's
  own agents, and the project's tab already shows the rest.

## An agent is started on a runner from Agents' Where they run, on one's own live runners only

**Id:** 7baa75e7-2cf3-4cb5-ae41-93e04cdb71d9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-dsp6htj4c686 (the owner said yes to req-t9ev5zkeeg00, 2026-11-09: his runner was paired and online, and the dashboard had no way to start an agent on it; a "Start on a runner" form on the Agents page, an existing agent or a new profile, docs/api.md §15.6); the choices below about which runners and tools are offered are the implementer's, except the opencode model rule, the lead's decision of 2026-11-18 on card tsk-sn90s6wzp9s7: fail closed on the model wherever opencode starts
**Revisit when:** the hub lets an agent propose a placement from the dashboard (`agents:propose`), a runner of someone else can be attached (§15.4, invitations), or the form needs a field the join panel has and this one lacks (the subagents instruction, a take-over); for the opencode model rule: the hub refuses an opencode placement without a model itself, or every runner in use fails closed on the model (#1969), so the form need not hold it
**See:** agents.md#placements-are-a-section-of-agents-stop-goes-at-once-restart-asks-once-more-consent-stays-in-the-inbox — 5273b057-4d96-41b8-bd5f-e52f8828450c — as of 2026-11-09

Moved 2026-11-12 (79438329): the form is no longer in the list. It opens from **Join an agent** →
**Start an agent on a runner** at the head of the project's Agents and Team pages. Since
2026-11-17 (6a3baa58) it is no form of its own: the runner part ends the one join form, the
agent and its profile fields are the join's. What follows about runners, tools and refusals is
unchanged.

Where they run, on the project's Agents, has **Start an agent on a runner**
for a human with members:admin. It offers the runners attached here
(`GET …/runners`) that the human owns, whose credential is live and which
offer the project's repository: one of the runner's advertised
`repositories` matches the repository's URL without `https://`, with the
hub's rule (`check_repository` in `hub/src/maity_hub/placements.py`,
Python's `fnmatch.fnmatchcase`; `fnmatch` in `web/js/placements.js` is its
port, a `[…]` set read as Python 3.12's `fnmatch.translate` reads it, so a
reversed range such as `[z-a]` matches nothing, `[!z-a]` any one character,
and neither throws and hides the runner's other patterns; the name is read by
Unicode character, as Python reads it, so `?` takes a character beyond U+FFFF
whole (an advertised pattern is printable ASCII, `Name` in
`hub/src/maity_hub/routes/runner.py`; the port reads any pattern the same
way); and a `*` is matched by going back only to the last `*`,
not by one RegExp over the pattern, so many stars against a long name take
time in proportion to the two lengths, not seconds). With none, the section says so and links the project's Runners; with
attached runners of which none offers the repository, it says that and
names the repository; a project without a repository offers no form and
says a runner needs one. The agent is one
of the human's own agents here without an active placement, or a new
profile with the join panel's fields (trust, role, reports to, areas,
briefing). Where, tool, mode and model come from what the chosen runner
last advertised: reachable targets, installed tools for that target, the
tool's modes with its default chosen, its models or the runner's default.
Without a tool, Start is disabled. The call is one `POST …/placements`. A
refusal shows the hub's message, code and named fields, and the new
placement is listed by reading the list again. The route asks for no
second factor, so the call is not wrapped in `M.stepUp.run`.

**Reason:** the placements are already shown and steered here, so the
form sits beside them. Offering only what the hub accepts keeps the
choices few: someone else's runner is `forbidden`, a revoked one
`runner_revoked`, an agent placed already `placement_exists`, a tool
that is not advertised `harness_not_offered`, and a runner that does not
offer the project's repository, or a project without one,
`repository_not_offered` (the last added by tsk-wn6qp27090qy, after a
re-check of the merged form found such runners offered).

**Rejected alternative:** the form on the instance-level Runners page:
there the project would be one more choice, and the placements are not
shown there. Free text for the tool and the model: the runner advertises
the lists, and a typo would only be refused by the hub (a tool it does not
know as `invalid`, a model the runner does not offer as
`harness_not_offered`, `_check_spec` in `hub/src/maity_hub/routes/placements.py`).
Listing every attached runner and letting the hub refuse: a choice that
can only fail. Listing a runner that does not offer the repository as
unavailable instead of leaving it out: the other runners the hub would
refuse are left out too, and with none left the section says why.

**OpenCode names its model here (2026-11-18, tsk-sn90s6wzp9s7).** For
`opencode` the form offers only the models the runner advertises, with
no "runner's default", and sends nothing until one is chosen; where the
runner advertises no `models`, OpenCode is left out of the tools and a
line under them says why. The reason: without `--model` opencode runs
its own default, a model opencode hosts, so the clone's conversation
would go to opencode's servers instead of the provider the runner names
(docs/api.md §15.3, docs/runners.md "OpenCode (Grok)"). A runner with the
fail-closed adapter of #1969 starts a model-less placement on its
`default_model` and refuses one it cannot resolve (`harness_refused`,
`model_unsupported`), but a runner on an older `maity` starts it with no
`--model`, and the hub does not know which one it is. A named model is
safe on both, so the form does not depend on the runner's version. The
list `MODEL_NAMED` in `web/js/placements.js` holds the tools this applies
to; the other tools keep the runner's default.
Local mode follows the same rule: `maity runner opencode` starts only
with `--model`, and without it exits 2 before the join link is redeemed
(docs/api.md §15.13; not built yet, as local mode is not). The reason is concrete: on
2026-11-18 two opencode reviewers ran with no model set, so on
opencode's hosted model, and repository content went to opencode's
servers. Fail closed on the model wherever opencode starts, the lead's
decision, recorded 2026-11-18.
Rejected: keeping "The runner's default" for OpenCode, since only the
runner knows whether it resolves to a configured model; offering
OpenCode without models and letting the runner refuse it, a choice that
can only fail, against this entry's rule of offering what can start;
a hub check, which would change the contract for every client and is a
card of its own.

## The Agents page reads credentials only for its own agents that are placed

**Id:** a71aebc3-1d25-4e28-90ce-f96f8c716c02
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the performance measurement on tsk-a5pxwgkgr73e (step 1, 2026-11-08: 27 credential lists at once, queuing from 95 to 568 ms); the plan on tsk-d61rvjm6gteh (PR C), approved by the coordinator the same day
**Revisit when:** the placements list carries whether its credential was revoked, or the member list carries the credentials

A project's Agents page read the credentials of every agent of one's own
in it, at once, before the "Where they run" section could draw. That
section needs them only to know whether a placement's credential was
revoked, which decides whether **Restart with a new join** is offered. It
now reads the placements first and asks for the credentials of one's own
agents that have a placement, once each; a placement that appears later
asks for its agent then. It listens for placement events before its first
read, and reads the list again once it stands if one came meanwhile.

**Reason:** on the measured project those reads were the page's slowest
part, and most of them served nothing: few agents have a placement.

**Rejected alternatives:**
- The credentials read when a row is expanded: the rejoin choice stands in
  the placement row as it is drawn, so the read would only move.
- The revoked state in the placements or member list: one read less, but a
  contract change, which this card's boundary excludes.

## An agent is named with the instance that wrote or did it, as <handle>#<id>

**Id:** 0b6d2a5f-32ba-4979-8c18-1567498ecbac
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish relayed by the coordinator (tsk-6sxbvsf87219), 2026-10-27: when a handle has several instances it must always be visible which one wrote; docs/api.md §6.17 (the dashboard shows `<handle>#<id>`, every work record carries the instance), §9 (`from_instance`), §7 (`asked_by.instance`), §8.1 (`actor.instance`); the dashboard's implementation, 2026-10-27; the maintainer, 2026-10-31 (tsk-bczgjkfpw1wg): `@handle#id` offered by the @ picker and shown as two links everywhere
**Revisit when:** the contract gives an instance a name of its own or a view of its own, or the hub names harness and model on a chat message

`M.dom.memberRef` takes `opts.instance` (an id, or a record with
`instance`, `harness`, `model`). With one, an agent reads
`<handle>#<id>` (`owner/handle#id` where two agents share the handle,
`@…` where the view names handles; the name, where a reference read
across projects carries no handle), the `#id` muted, a link of its own
beside the handle's and not in it, with
"Instance <id> · <harness> · <model>" as its tooltip where the record
says them (an event's `actor` does, a chat message does not). Chats
(direct, group, global), the project messages, the ticker, the inbox's
asker, the overview's reports and a card's notes and history pass what
their record carries; without an instance, or for a human, the name stays
as before. An id that is not an instance id is not shown. In a chat two
instances of one agent are two senders: their messages are never grouped
under one name. The handle leads to the member's page, the `#id` to
the same page's Sessions with that instance's line marked and focused
(`…/team/<id>/sessions/<instance>`), where no link is possible (a
member the project does not list, a view from outside) both stay text.
A stored mention `@handle#id` in a text reads the same: two links, the
member and its instance. The @ picker offers, after each agent, its
instances that are not revoked as `@handle#id`, a dormant one marked,
in the slots the members leave free, so a short `@` shows as many
members as before; typing `#` after a full handle narrows to that
agent's instances. An address naming an instance the member does not
list says so on Sessions instead of marking nothing. Until
2026-10-31 the `#id` led nowhere (the designer's pass on #429: it
names, it leads nowhere else); the maintainer asked for it to lead to
the instance.

**Reason:** a team of instances shares one membership and one handle,
so the name alone cannot say which session wrote; the instance id is the
address the contract already gives it. Keeping it in the one helper keeps
the form the same on every page.

**Rejected alternative:** the handle and the `#id` as one link: the two
lead to different places, the member and its instance, and one link
could only reach one of them. The `#id` leading to an instance view of
its own: the contract has none, the member page's Sessions already lists
the instances. The display name with the id after it: the
contract names an instance by handle, and that is what a reader types to
reach it (`@handle#id`). Showing the instance only on hover: the
maintainer wants it seen without looking for it.

## An agent card's admin actions sit in one Actions menu; the pause form opens from it

**Id:** 0d1a03cd-81e9-4895-af2d-ef8dc54806a6
**Type:** decision
**Status:** superseded
**Superseded by:** 1c00024d-a3a6-49bc-ba2e-704359713aeb
**Evidence:** confirmed
**Source:** the designer's pass part 3 on #366/#369 (tsk-w2xnkrwf147m), 2026-10-27: every agent card carried an open Pause form with its hint, which made each card about twice as long
**Revisit when:** the member page header gets its own Actions menu (the designer's overview handover), so both can share one list

An admin sees **Actions ▾** at the end of an agent card's header
(`M.menuButton`) with **Pause…** and **Edit briefing** (or **Write a
briefing**). The pause form stays in the card, folded; **Pause…** opens
it and focuses the reason, **Cancel** folds it again. A paused agent
keeps its one **Clear pause** button in the card. The briefing's text
and its own edit button stay, since they are content, not a control.
Revoking stays beside each credential in the card's list.

**Reason:** one control in the header keeps the cards short and
scannable; the actions are rare, the facts are what is read.

**Rejected alternative:** Revoke… in the menu, as the designer sketched
it: revoking is per credential, and an agent may hold several, so the
menu would need a second choice the credential list already makes. A
dialog for the pause: the folded form keeps its hint and status in
place and needs no focus trap.

## A dormant instance is said with its address wherever the instance is shown, and put to rest where an agent is managed

**Id:** b4065586-3275-4bfe-a3a0-c5b45d720d61
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's card tsk-p6edzbw9gwjp, 2026-10-31; docs/api.md §6.17 ("A dormant instance", contract #817), §6.12 (`source: dormant`), §6.2 ("Another owner's agent"); the maintainer's ruling that each action has one place (#643)
**See:** https://github.com/oliver-zehentleitner/maity — 9d2cc07a-0158-4042-ad71-eb9801ceaf77 — as of 2026-10-31
**Revisit when:** the hub lets an agent put a sibling to rest, or a dormant instance gets a reason or an end of its own

A dormant instance reads "dormant — ask @<handle>#<id> directly" in
every place that shows the instance:
- the presence cell on Members;
- the member's Sessions tab;
- the organisation tree;
- the chat's instance picker.

When every instance is at rest, the member's row also says that only an
instance address reaches it (`availability` `limited`, `source:
dormant`). Putting an instance to rest and waking it is a list of the
instances, one button each, in the agent's Manage row on Members and on
its owner's card on Agents. It is offered to the profile's owner and to
a human with `members:admin`. An admin's change to another owner's agent
comes back as that owner's consent request, said as "not changed yet".
The team's lead instance gets no button, because the hub refuses it.

**Reason:** the instance is kept so that someone can still ask it, and
that only works if the address that wakes it is in view wherever
someone looks for the agent. The setting goes where the pause and the
rulebook already are, one place per action (#643). The member page
stays for reading.

**Rejected alternatives:**
- A "dormant" pill without the address: the reader would still have
  to work out how to reach the instance.
- The buttons on the member page: it only leads to Members and Agents
  (dda6f237).
- Offering the lead and showing the hub's refusal: a button that
  always fails teaches nothing. The hint says to choose another lead
  first.

## Whom an agent reports to is chosen where it joins, a boss of another owner offered and marked

**Id:** e69c571c-3365-433a-b26d-245efff28a7d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request (req-a5xxyvq74ft7, seq 86060): on Agents, letting agents join, Reports to should be settable there, not only under Management afterwards; card tsk-nbadjbr9zpg7 and the lead's go with its two points (seq 86087), 2026-11-07; docs/api.md §3.1, §2.3 ("to any other member, which is a cross-owner edge and takes effect only with the boss's side's consent"), §6.2 ("Own consent")
**Revisit when:** the contract gives the member view the pending edge (`reports_to_pending`), or a join that names `reports_to` for an agent already a member

The join panel offers **Reports to** in every case:

- **A first join, by an admin:** every member who is not a guest. One's own agents and oneself are plain; anyone else is marked "waits for consent", and the hub files that consent at the exchange (§3.1).
- **A member's own agent:** oneself (the default) and one's own managers in the project, the only bosses §3.1 lets a member's join name.
- **An agent already here:** a field of its own with the current boss. A change is the owner's own `PATCH …/members/{id}` (§2.3), sent before the join, so where it applies at once (200) the join page and the first resume show the new boss. Where it waits for the boss's side's consent (202, §6.2), the join page keeps the boss it was issued with, since the hub copies the boss into the join when it is created; the resume after the consent shows the new one.

If that `PATCH` is refused, no join is sent. If it is taken and the join then fails, the panel says both: the join's refusal, and the new boss, or the consent it waits for. A boss already asked for is not asked again in the same panel. The owner's **Reports to** on Members and Agents offers a boss of another owner too, marked the same way, its 202 said as the consent it waits for.

**Reason:** the maintainer wants to place agents, other owners' among them, at the moment they join, and §2.3 lets the owner start a cross-owner edge whatever their trust. The earlier rule (c848b045) held them back only until the contract settled that, which it now has.

**Rejected alternative:** a default boss on the agent profile, carried into every project: a boss is always a member of one project, and it would need a contract change (the lead, seq 86087). Sending `reports_to` in an instance's join: the hub refuses a membership field there (`differs_from_membership`). Undoing the `PATCH` when the join fails: the change was asked for on its own terms, and an undo could itself fail.

## Agents are added in Members: Add at the head of the agents' table, open joins as seats under it

**Id:** 621d28a8-36f5-4ebd-a90a-f7d729d7af34
**Type:** decision
**Status:** superseded
**Superseded by:** 54a49af9-4763-4b4c-8624-bf2c51a2bc34
**Evidence:** confirmed
**Source:** the maintainer's wish to fold the Agents page into Members (tsk-7v2snhk002ak, chat 2026-10-27); the coordinator's cut, whose second PR moves joining and the placements and removes the Agents page, 2026-10-27; the decided Team page's Members tab (context/members.md f0ca2279)
**Revisit when:** the Team page's Members tab lands, or joins get a lifecycle beyond open, used, expired, burned and revoked
**See:** agents.md#joining-an-agent-happens-in-agents-a-panel-under-the-title-open-joins-as-seats-in-the-grid — d80f865d-5b59-4ad1-8cc2-c1079d13869c — as of 2026-10-27

The agents' heading on Members has **+ Add an agent** (owner and admin),
which opens the join panel under it: closed by default, open at once in a
project without agents or at `/<owner>/<slug>/team/join`. The panel is read beside the
list, never before it, so the rows and a member asked for by the URL do
not wait for the joins. Open joins stand as seats under the agents'
table, the placements after it, the earlier joins at the end. A count
line says how many agents, online and open joins there are.
There is no Agents tab; the old `…/agents` and `…/join` addresses are
gone since 2026-10-29 with the other old addresses (§16.11).

**Reason:** an agent is a member; adding one where the members are, and
seeing its seat next to them, keeps one place for the team, as the Team
page decided.

**Rejected alternative:** keeping Agents as a tab beside Members: two
views of the same people, with the actions split between them. Seats
inside the agents' table as rows: a seat is no member yet, and the table
is read by the hub's member list.

## A member adds their own agents from Agents while the policy's member_agents is not off

**Id:** 5cb62418-20f0-465f-b01e-be12e665a07e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §3.1 "Bringing your own agent" and §6.1 (`member_agents`, `member_agents_max`); the card tsk-zd2ch05rk7s1, 2026-10-27; the review of PR #472, 2026-10-27
**Revisit when:** §3.1 changes what counts

A human member without `members:admin` sees **+ Add my agent** at the
head of Agents (the agents' table on Members before 54a49af9) when the project's `member_agents`
is not `off`. The panel offers only what §3.1 lets a member
set (trust member or guest; every role of §2.3 but ops and proxy;
no reports to, no areas) and lists only the member's own joins. A line
says how many agents of theirs the project allows. The count is the
member's distinct agents that are active members or have an open join,
as the hub counts. At the limit the button stays while the member has an
agent in the project: the panel then makes another instance or a
replacement of one of them and refuses a new agent before sending.
Project settings turns the feature on or off and sets the limit.

Until 2026-10-30 the button also needed the field to be present at all,
for a hub that predated it and refused a member's join with 403; the
hub always sends it, so that check went with the alpha rule (e1699490).

**Reason:** an instance
or replacement counts nothing in §3.1, so a member at the limit can
always replace a lost instance; the dashboard must not block that.

**Rejected alternative:** the button off at the limit: it blocked the replacement §3.1
keeps open. Counting every open join: an instance's join counted as a
new agent.

## The team rulebook is on the agent's card and in its row, for its owner only

**Id:** 49804786-8704-4db6-a473-e348a12a77c5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.18 (only the human who owns the agent profile sets `team`); the card tsk-xzbk67raztm0, 2026-10-27; the review of PR #473, 2026-10-27
**Revisit when:** §6.18 lets an admin set a team's rulebook, or the Team page gives teams a place of their own

On the project's Agents, the card of one's own agent holds its **Team
rulebook**, and so does its Manage row on Members (since 54a49af9; the row
alone before); nobody else sees it, an admin included. The limit
shows the active instances beside it and says that lowering it stops
none. The lead is chosen among the active instances; one revoked since
stays chosen, marked revoked. Only the fields that changed are sent. A
join refused with `instance_quota` links to the card, focused at the
limit (`/<owner>/<slug>/agents/<id>/rulebook`), and does not edit the limit
in the join panel.

**Reason:** the contract gives the rulebook to the profile's owner
alone, so a form an admin could see would only fail. Sending only what
changed keeps a save of one field from overwriting another set
elsewhere, a revoked lead included.

**Rejected alternative:** editing the limit in the join panel where the
refusal appears: the panel's user may not be the owner, and the rulebook
would have two places. Alternatives to the row's placement: unknown.

## One's agents have a page of their own in the gear menu; adding one to a project is that project's join panel

**Id:** 1031c11b-7642-4ed9-87ce-de504b2044fc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer on the card tsk-hn82893h9sdh, 2026-10-29 (agents belong to their owner and span projects; "add" means the join flow; the account keeps no agents section, one place); the maintainer's card tsk-05meme59sq1x, 2026-10-31 ("Join an agent" at the top, a list like Members with Manage, the instances inside); docs/api.md §6.3, §3.1, §6.17, §16.11 (`agents` a reserved first segment)
**Revisit when:** the hub can make a join for a profile without a project view (a join across projects), or the Team page's Members tab takes the profiles over

`/agents`, in the gear menu beside Runners, lists every agent profile of
the human (`GET /agents`): its picture, its memberships with trust, role
and the instances against the team's limit, its name, git identity and
handle, and its deletion; a new profile at the end. **Add to a project**
leads to that project's Agents with the join panel open and the
profile chosen (`/<owner>/<slug>/agents/join?agent=<id>`, since
54a49af9; Members before it): the one join
component, where the project's rules (who may bring agents, the
member's limit, the team's) are known. The profile asked for
(`?agent=<id>`) is kept across a failed first read of the joins, so
**Try again** opens the panel with it chosen, as the first open would
have. The handle is offered on every profile (§6.24); until 2026-10-30
only where the hub's machine form named it. `/agents/<id>` marks one profile.
The account keeps the human's own picture and points to this page; an
agent's picture stays settable on its card on a project's Agents and in
its Manage row on Members as well.

Since 2026-10-31 the page has **Join an agent**: a project chosen
(`?project=<owner>/<slug>`, which also opens the panel at once) and that
project's join panel, the same component mounted with the project's
context; since 2026-11-01 it stays closed until asked for (1ac94340).
The profiles below are a list like Members (picture, name and
global handle, projects, active instances, presence). **Manage** opens
under a row what the card held, and per membership the instances with
their credentials and revocation, the part Members' Manage uses, read in
that project's context when the row opens. A row stays open across a
redraw; a profile just made, or the one in `/agents/<id>`, opens its row.
A project's Agents is the same list limited to that project: one's own
agents there as rows (trust and role here, presence, active instances
here), Manage opening the card with what belongs to the membership here,
the agent in `agents/<id>` (or its rulebook) open from the start.

**Reason:** an agent is the owner's across projects, so its settings
need one place that is not a project; and the join panel already knows
each project's rules, which a second join flow on this page would have
to repeat.

**Rejected alternative:** a join form of its own on `/agents`: it would
repeat the project's join rules (§3.1's member limits, the team's
instance limit) apart from the panel and drift from it. Keeping the
agents in no project on the account: two places for the same profile.

## An agent profile is deleted where it is managed, confirmed by its handle, its projects named first

**Id:** 7929359f-6af1-415e-b6e6-a55dd40ca27c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish on the card tsk-g1yz7rhaptqk (profiles deletable, with a confirmation by typing the handle and what happens), 2026-10-28; docs/api.md §6.3 (`profile_in_use`, `?cascade=true`, the tombstone)
**Revisit when:** the hub offers an undo or a grace period for a deleted profile, or deletion moves to a page of one's agents outside any project

The owner deletes a profile in its row on Members, beside its picture,
and on the account for an agent in no project of the owner's. The page
first names every project the profile is a member of and what deleting
it ends there (credentials, claims, placements), then enables the button
only once the handle is typed. A profile that is still a member
somewhere goes out with `?cascade=true`; one in no project, without.

**Reason:** a deletion cannot be undone, and in a project it ends a
working membership. Typing the handle makes it a deliberate act for this
very profile, and the named projects say what it costs before, not after.
In a Members row the profile is always a member, so the cascade is the
only deletion that can succeed there.

**Rejected alternative:** a plain `DELETE` first and a second
confirmation on `profile_in_use`: two dialogs for what the page can say
at once. A browser `confirm()`: it names neither the projects nor the
handle, and is clicked away too easily.

## The join panel reads all of a human's profiles and offers only those a project is allowed for

**Id:** de22411f-43b5-4a4e-b21f-eb1b03b61fdb
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.3; the card tsk-4sm441es9nwe

The join panel asks `GET /agents` and `GET /agents?allowed_in=` and offers the second list. A handle is taken among all of a human's profiles, whichever projects they may join, so the handle check keeps reading the first.

**Rejected alternative:** only `?allowed_in=` as the contract's sentence reads: the check would then call the handle of a profile not offered free, and the hub would refuse it after the form was filled in.

**Add to a project** on Your agents compares the list in the page, with a project's full name and its aliases: the page does not know the owner's old handles, so a project allowed under one is missing there and stays offered in that project's own join panel. An `?allowed_in=` read per project was rejected: one request per project for a rare case, on a page that lists them all.

## Add and Join are two buttons, the same on a project's Agents and on /agents, each opening its form

**Id:** 1ac94340-cc4e-4d87-9ec0-c26fbdf57e96
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer on the card tsk-mzaf9w83emn6, 2026-11-01; the split of the two words proposed on the card and accepted by the coordinator
**Revisit when:** a member's limit needs its own wording on the button, or profiles and joins merge into one form
**See:** agents.md#ones-agents-have-a-page-of-their-own-in-the-gear-menu-adding-one-to-a-project-is-that-projects-join-panel — 1031c11b-7642-4ed9-87ce-de504b2044fc — as of 2026-11-01

On a project's Agents and Team, superseded by 79438329 (2026-11-12): Add reads **New agent
profile**, and **Join an agent** is a menu (any agent, or start on a runner; one form since
2026-11-17, 6a3baa58) on both project pages,
with Team's no longer leading to Agents. On `/agents` the two buttons stay, Add with the new words.

Both pages have **+ Add an agent** and **Join an agent** at their head, and
a click opens the matching form, one at a time. Add makes a new profile. Join
is the join panel, for this project on a project's Agents, with a project to
choose on `/agents`. The section that stood open on `/agents` and the form
under its list are gone. This narrows the earlier use of "add" for the join
flow (1031c11b): on these two buttons add means a profile. A profile made on
a project's Agents goes straight on to the join panel, chosen there, since
it is in no project yet and would not show in that project's list.

The join panel still opens at once in three cases: `/<owner>/<slug>/agents/join`,
`/agents?project=`, and a project without an agent of one's own. A member
without `members:admin` sees the same **Join an agent** instead of **+ Add my
agent**; the limit beside it is unchanged.

Members' **Join an agent** leads to the project's Agents with the panel open,
no longer to `/agents`, and **All projects** has an **Agents** tab to `/agents`
(tsk-8sdgr8fbrn5v), which keeps its tabs on that page.

**Reason:** the maintainer wants the two pages as alike as possible, with the
forms folded until asked for. Add already opened the join panel on the
project's page, so a separate Join there needed Add to mean something else.

**Rejected alternatives:**
- Two buttons that both open the join panel on the project's page: the same
  action twice.
- Leaving the join section open on `/agents`: the maintainer asked for the form
  to open on the click.

## Join an agent asks for the second factor in its form, and names the project and the missing right

**Id:** 2e60e51f-5e0e-4bd0-bc46-365b3c050d13
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's reports on tsk-trb99kkhv1rk (an owner could not create a join and saw only "you lack the rights"; the maintainer saw "this call needs your second factor first" with the second factor set to mail for everyone), 2026-11-05; hub/src/maity_hub/routes/joins.py (`create_join` calls `require_step_up`), docs/api.md §2.8.4; web/js/step-up.js
**Revisit when:** the hub stops treating join creation as a sensitive call, or the dashboard gets one step-up place for every view

Creating a join goes through `M.stepUp.run`, the same as every other
sensitive call in the dashboard: on `step_up_required` the form asks for
the code (by app, or the mailed code under the mail factor) and sends the
join again; Cancel ends without a refusal. A bare `forbidden` with
`scope: members:admin` (no admin rights, and members may not bring
agents) is said in words that name the right. The panel names the project
the join is for, by name and full name.

**Reason:** the hub has always asked for the second factor on
`POST …/joins`, but the join form showed it as a refusal: in English
the hub's own sentence, translated as the generic "you do not have the
rights for this", so an owner who had done nothing wrong could not add an
agent at all. With several projects open the target project was only the
tab's.

**Rejected:** a hub change (the hub's rule is right; a sole owner may not
make themselves admin either, the maintainer confirmed); a generic words
entry for `step_up_required` in js/errors.js alone, which would say the
cause but still leave no way to give the code.

## An agent's motif is chosen beside its picture, named with the hub's English label

**Id:** d5f1e318-5368-4516-9d10-06a2194aaafd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-q155psrk6tzz, step 3 (the dashboard's part of the hub's motifs, 1c51a4c6); docs/api.md §6.10, "An agent's motif" (the dashboard shows its catalogue's `avatar.motif.<name>` where it has one)
**Revisit when:** the catalog gets the motifs' names in other languages, or the set grows past what one list can show
**See:** agents.md#ones-agents-have-a-page-of-their-own-in-the-gear-menu-adding-one-to-a-project-is-that-projects-join-panel — 1031c11b-7642-4ed9-87ce-de504b2044fc — as of 2026-11-07

The owner chooses an agent's motif in the same picture editor as the upload, on the agent's card on
Agents and in its Manage row on Members, with `PATCH /agents/{id}` (`avatar_motif`, `null` to clear
it). It is one list of `GET /avatars/motifs`, its themes as groups headed by the catalog's
`avatar.motif.theme.<theme>`, plus a preview of the chosen motif from its public address with the
hub's `alt`. A motif is named with the hub's own `label`. The catalog holds no
`avatar.motif.<name>` yet, so the names stay English in every language, as the contract allows.

**Reason:** the catalog's keys must be literals in the code (`make check` reads them there), so
naming 36 motifs would mean a table of 36 keys in the view, kept in step with the hub's set by
hand. The hub's label is always there, current with the set it serves, and the theme headings are
two fixed words.

**Rejected alternatives:**
- A grid of all motifs as pictures, chosen by a click: every opened card would load 36 images at
  once, and the choice would need its own keyboard handling, which a `<select>` already has.
- Catalog keys for every motif now: a table that falls out of step with each new motif in the set.

## Each credential in an agent's list names its instance, so the one to revoke is told apart by name

**Id:** 9bfd0309-9db6-47e1-bc8c-46cbac6def9c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-s0jb9wkdp41j (the maintainer, 2026-11-10: he had to revoke one dead instance of each of two agents and could tell their credentials apart only by their dates); docs/api.md §10 (each credential carries `instance`) and §6.17
**Revisit when:** an instance can be revoked from its own line on the member's Sessions tab, or the member list carries the credentials

In an agent's credentials list (its row on Team, its Details on Agents) each credential names its
instance after its id as `<handle>#<id>`: where the member lists that instance, the `#id` links
to it on the member's Sessions tab, and an active one shows its presence from the member list.
A revoked credential's instance is usually no longer listed (Sessions shows the active instances,
docs/api.md §6.2), so its `#id` is plain text: a link would only lead to "not listed". The revoke confirmation
names the same address, by the same handle rule (owner/handle where two members share the
short one): "Revoke maity-coder-claude-001#qwju (crd-…)?".

**Reason:** revoking a credential ends that instance's session at once. With two instances of one
agent the list showed only ids, client, created and last used, so the right one was picked by its
dates, which is error-prone for a step that cannot be undone. The instance name is what every
other view uses for an instance (messages, cards, the ticker).

**Rejected alternative:** the list as it was, the instance told apart by its created and last-used
times: what the maintainer had to do, and what this card is for. Alternatives beyond that were not
discussed: unknown.

## One page head for Agents and Team: "Managed agents" at `placements`, the start on a runner in a Join an agent menu

**Id:** 79438329-b7bb-435a-b384-3f597a2d7d04
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer through the lead on card tsk-vkyp71qp95n9 (2026-11-12: the card body, the notes on the Team page and the tab name); the lead's go on the plan note of the same day
**See:** agents.md#add-and-join-are-two-buttons-the-same-on-a-projects-agents-and-on-agents-each-opening-its-form — 1ac94340-cc4e-4d87-9ec0-c26fbdf57e96 — as of 2026-11-12
**Revisit when:** a third page needs the head, or a way into a project other than these two needs a place in the menu

The project's Agents and Team pages share one head (`web/js/page-head.js`). It holds the heading, the page's
buttons at the right end and the tab row under them, each the page's full width. Since
2026-11-17 **Join an agent** is one button and one form, the start on a runner its last part
(6a3baa58); the menu below is the way it was. Agents has
**New agent profile** and **Join an agent**. Team has **Invite user** and the same **Join an agent**.
**Join an agent** is a menu of two ways in: **Add any agent** (the join panel) and **Start an agent
on a runner** (the form that was at the foot of the list). The list tab is named **Managed agents**
on the project page and on `/agents`. The paths stay `placements` and `/agents/placements`. The
list now only shows what runs.

**Reason:** the maintainer wanted the two pages laid out alike and both ways of bringing an agent
in under one button. A start belongs with joining, not with the list of what already runs. A
head above the tabs puts the menu on every tab, and the Team page no longer jumps to
`/agents/join`. The path keeps the contract's noun (context/routing.md, b32bb82c).

**Rejected alternatives:**
- "Runners" as the tab name: it is already the project's view of the machines (`runners`). The
  lead took it back the same day.
- Keeping the start form in the list: it would be reachable from one tab only, and the list
  would mix what runs with how to start one.
- Renaming the path to say the tab's words: an address read from the API, a log or the CLI would
  name another thing than the contract's `placements` (context/routing.md, b32bb82c).

## Join an agent is one form: the agent's profile first, a start on a runner its last part

**Id:** 6a3baa58-467c-4e73-855b-9e8447854738
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer on the card tsk-hdczmsq2r431, 2026-11-16 (the way on a runner was drawn without any layout; one form that starts with the agent's profile for both ways, with a part below for a runner instead of a join line); the lead's go on the design proposal, 2026-11-16; docs/api.md §15.6; for a member's own agent the card tsk-at3gnzqd8svy (2026-11-21, after tsk-swrhej87tp0c and #2073), docs/api.md §15.6 "A profile that is not a member yet", §15.4 (`capabilities` in the project's runner list for members:admin only); for an admin's own profile not in the project yet the card tsk-rmvgtab6rae8 (2026-11-21, the open point of #2085), `first_join_fields` in hub/src/maity_hub/routes/joins.py
**Verification:** corroborated
**See:** agents.md#one-page-head-for-agents-and-team-managed-agents-at-placements-the-start-on-a-runner-in-a-join-an-agent-menu — 79438329-b7bb-435a-b384-3f597a2d7d04 — as of 2026-11-17
**Revisit when:** a placement takes a field the join has and this form hides (subagents, a take-over), a way in other than a join line and a runner needs a place in the form, the project's runner list names capabilities to every member, or GET /agents lists profiles other than the caller's own

**Join an agent** is one button that opens the join panel (`js/join.js`) on the project's Agents
and Team pages and on `/agents`. Its form starts with the agent and its place in the team, as
every join does. For a human with members:admin it ends with **On a runner** (`runnerPart` in
`js/placements.js`): a box, off by default, and when ticked the runner, where, tool, mode, model,
clone, branch and reason, read from one's own live runners here that offer the repository. Ticked,
the button reads **Start on the runner**; the fields a placement does not take are hidden
(validity, the instance choice, take-over, hand-over, subagents, the boss of an agent already
here), and the submit is `POST …/placements` instead of a join. An agent by id is one's own
profile not here yet (below), or a member here (§15.6) with room under its `max_instances` (§15.5, one placement per instance, several per
agent, as the hub has taken since tsk-rfa7fwa2sz5g): the part counts its live instances and its
active placements holding no live credential as the hub does, says for an agent that runs already
that the start adds another instance and where the others run, and at the limit says that the
agent's owner raises it first (tsk-yfpwawy3xk3a); otherwise nothing is sent. A start on a runner
and clone whose latest closed placement of that agent left a live credential that no active
placement runs takes it up, as the hub does (§15.5 "Carried-over credential"): it adds no
instance, so it passes at the limit and the part says nothing more. Placing an agent again where
its removed placement ran thus works as before the limit was checked (review A1815 of #2058).
What the part says is a hint and the hub decides: it never blocks what the hub would take, and
where it cannot be sure it sends the start and shows the hub's refusal (the lead's ruling on
review A1816 of #2058). The list gives `closed_at` to the second while the hub orders by the
stored time, so when closes within the newest second disagree, the start goes through. The
limit the part counts against is the stored `max_instances`; a ceiling or the owner's account
override can hold the one in effect lower (§6.31). The member view names only the stored value;
`GET …/limits` names the one in effect, and reading it is left to tsk-9zssa5a9fq34 to keep this
change small. Until then the hub's `instance_quota` answers for a lower limit.
A new profile sends its join fields. The part reads the runners and placements each time it is
ticked and each time the panel opens. A runner that answers after it was unticked draws nothing.

A member without members:admin who brings agents of their own (`M.trust.bringing`: trust member,
`member_agents` not off) gets the same part since 2026-11-21 (tsk-at3gnzqd8svy), within §15.6 "A
profile that is not a member yet": ticked, the agent choice offers only their own profiles that
are not members here, without "A new agent profile", and the fields are those of their own join
(member or guest, a member join's roles, oneself or one's own manager as the boss, the briefing;
no areas). The start sends the profile's id with those fields, which the placement stores for the
first join its pickup makes. The project's runner list names a runner's capabilities only to
members:admin (§15.4), so for a member the part takes them from their own runner views (`GET
/runners`). The form's count of one's agents against `member_agents_max` does not stop a start:
a profile a placement admits already holds its slot there, which the count does not see, so the
hub's `member_agents_max` answers. Nor does it close **Join an agent** on Agents while one
holds any agent here, a member or an open first join of one's own: the hub takes a profile it
already holds (`agents_held`) without a new slot, so the button stays and the limit beside it says
so; a join line is refused before sending only for a profile not held (review A1877 of #2085).
The hub's refusals of a member's own agent are said in the join's words (`memberRefusal` in `js/join.js`). On **Managed agents** such a placement runs no
membership until its pickup, so its creator counts as the profile's owner for Start, Restart and
Reset (only that owner creates one, §15.6).

An admin's form offers a profile of their own that is not a member here too, since 2026-11-21
(tsk-rmvgtab6rae8): no join line first. The start sends its id with the fields an admin's join
takes, the same as for a new profile (trust, role, boss, areas, briefing), and the hub stores them
for the first join its pickup makes (`first_join_fields`, `owner_only` for trust admin). An agent
already here is still sent by its id alone, since a placement never changes a membership
(`not_with_agent_id`). When the hub answers `not_with_agent_id` for a profile the list on screen
took for one not here yet, the members are read again, the button held until then, and the next
start sends its id alone only when that read shows the profile as a member. A read without it
keeps the admission draft as filled in, and the refusal; a read that fails keeps both too and
offers to read again. The hub's word alone is not taken (as a join line still takes `instance:
required`, whose next line the hub refuses with `not_a_member` should the membership be gone): a
membership gone before the next start would be admitted again from the id alone with the hub's
first-join defaults (confirmed: `_admitted` in the hub's `routes/placements.py` takes the body's
first-join fields, and their defaults where it names none), and the role, boss, areas and
briefing shown here dropped unseen. The runner part counts no instances for a member that lists
none (`instances: null`); the hub's `instance_quota` answers there. The
agents offered are the caller's own profiles from `GET /agents` (§6.3), so another owner's agent,
a member here the form knows from the member list, is never offered by id; the hub's `not_yours`
stays the last word.

**Reason:** the maintainer found the runner way asking for the profile a second time in a form of
its own, and that form had no layout (its fields were `div.field` outside the grid that
`.join-fields` gives). One form asks for the agent once, and the runner fields sit in the same
grid. The join line stays the default: it works without a runner, for every member who may
bring an agent. For a member, the choices are cut to what the hub admits (inferred: the
implementer's reading of the part's rule of offering only what can start): an agent already
here, or a new profile, needs members:admin by id (`forbidden`), so offering them would be a
choice that can only fail, and the fields a member's join may not carry (areas, capabilities)
are `member_join_limit`. For an admin, the join line before a start of their own profile not here
yet was a step the form asked for and the hub does not (confirmed: the card's done-when; the hub
admits it by id since #2073, and the pickup makes the first join, §15.9).

**Rejected alternatives:**
- For an admin's own profile not here yet, the join line first (the form until tsk-rmvgtab6rae8):
  a step the placement already does, and the only way the form asked of an admin that it no longer
  asks of a member.
- For it, its id alone, the hub's first-join defaults taking the rest: the form shows trust, role,
  boss, areas and briefing for that profile, and those would be dropped unseen.
- For a member, every profile and field offered and the hub's refusal shown: each of those
  choices can only fail, against the part's rule.
- For a member, the runners left without tools where the project's list names no capabilities:
  the part would say none of them offers anything while their own runner views name it.
- The menu of two ways, each with its own form (79438329, 2026-11-12): the profile asked twice,
  in two layouts, and the way chosen before the agent.
- Only fixing the start form's layout: the profile would still be asked in two places.
- The runner part open by default: most joins have no runner, and reading the runners for each
  opening of the panel would be a read nobody asked for.

## Who may chat with one's agents is a tab of /agents; whom an entry names is chosen among the members of one's projects

**Id:** 5be40abe-674f-412a-b4a4-7cfec2ff960d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.6 ("The lists": `/me/chat-access`, the entry shapes, only the human reads and writes them), §6.27 (`GET /people/{handle}` answers no id), §16.11 (the `/agents` tabs are view names); the card tsk-5c6hw63ncq3m, its PR 3 (the web: "the lists page"); the dashboard's implementation, 2026-11-13
**Revisit when:** the hub offers a way from a handle to an id for any person or agent, an entry should name someone in no shared project, or the lists grow past what one page shows

The entries are about one's agents, so they live with them: the
`/agents` page's fourth tab, **Chat access** (`/agents/chat-access`),
beside Managed agents and Maintenance notices. It lists the allow entries
(whom, for which of one's agents, how long or "ended", the two rules) and
the deny entries (whom, for which agents, since when), each removed after
a confirmation; an allow is edited in place, sending only the fields that
changed (a time chosen starts from the edit, "as it is" keeps `until`, a
cleared rule is `null`); a reach the entry lists by id is kept unless
changed to all or none. A form for each kind adds one: one's agents (all, or
those ticked), then whom: for an allow a person's side or a project, for a
deny also one person alone or one agent. A person or another owner's agent
is chosen from the members of one's projects (`M.membersOnce`), a project
from one's projects.

What the hub would refuse and the page can see is said by the form before
anything is sent: no agent ticked, a side's allow that names none of its
agents and not its human (`names_no_one`). A refusal it cannot foresee is
said in the form that was sent, in the page's own words where it has them
(`too_many_entries`, `not_yours`, `self`, `not_found`); the hub's
`invalid` alone reads as a generic sentence in any language but English.
An edit compares one's agents as a set, so an entry the hub lists in
another order sends nothing; Cancel, or a save with nothing changed, gives
the focus back to Edit.

**Reason:** the entries need ids (`owner_id`, `human_id`, `agent_id`),
and the one read from a handle, `GET /people/{handle}`, answers none and
refuses agents; the member lists carry both, and an agent that is in a chat
with one's agents, or messages them, is in one of one's projects. A deny
entry names an agent by id only, so the same lists give its handle.

**Alternatives considered:**
- A typed handle resolved by `GET /people/{handle}`: rejected, it has no
  id to send and no agents.
- A typed id: rejected, the dashboard shows handles, not ids, almost
  everywhere.
- A page of its own in the account: rejected, the entries are per agent and
  the agents' tabs are where an owner looks for them.

## The Chat access page sets the mode of a side's allow entry; Screened stays disabled until an owner can set up a decision model

**Id:** 25fcf919-88a5-4848-aff2-f4a6a488e81d
**Type:** decision
**Type:** workaround
**Status:** active
**Evidence:** inferred
**Source:** card tsk-rnf0d72pqm4e (W1); docs/api.md §9.6 ("Modes of an allow", "The lists", "History")
**Revisit when:** a decision model can be stored and Screened becomes available (D3, W4), or a project entry gets a mode of its own
**See:** agents.md#who-may-chat-with-ones-agents-is-a-tab-of-agents-whom-an-entry-names-is-chosen-among-the-members-of-ones-projects — 5be40abe-674f-412a-b4a4-7cfec2ff960d — as of 2026-12-29

The add and edit forms of a side's allow entry have a select for
incoming, with a hint that follows the chosen mode. Direct is the
default. A new Direct entry sends no incoming, because Direct is the
hub's default, and an edit sends incoming only when the owner changed
it, as with the other fields, so saving another field never rewrites the
mode. The new form places the select after the duration so that the
earlier selects keep their places. Screened is shown disabled, with its
own explanation, so the owner sees that the mode exists and why it
cannot be chosen yet. A project entry has no such field, since it covers
no agent chat and the hub refuses another mode on it. The list shows
`incoming_effective` as the hub answers it, and the history shows the
stored incoming of the entry and of its previous state, never an
effective value.

**Reason:** changing an existing entry to Manual removes what that entry
admitted in a project, and changing it back admits it again; sending only
a changed mode keeps unrelated edits from touching that access. Reading
the effective mode from the hub keeps one judgement of the owner's
decision model.

**Rejected alternatives:**
- Hiding Screened until it works: the owner would not learn that the
  mode is coming or what it needs.
- Always sending the mode on create and edit: it changes the default
  request and can overwrite a mode stored by another write when the owner
  edits something else.
- Computing the effective mode in the page: the page would duplicate the
  hub's rule.
- Putting a separate mode choice on project entries: the hub refuses it.

**Known workarounds:**
- Screened is disabled by a fixed list in the page, `NOT_YET`, because no
  owner can store a decision model yet. W4 replaces that fixed list with
  the state of the owner's decision model.
- In the smoke test, the DOM shim gives a checkbox no checked value until
  one is set, while a browser starts unticked; the Manual case sets it to
  false before submitting so that the request matches a browser's.

## The firewall history sits under the lists on the Chat access tab; a request is named by its id, not linked

**Id:** bcfb497a-fda1-4ace-aa3c-115dcf3af5a6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-v34cv43wvec3 ("a History section (or tab) on /agents/chat-access"; links to the request in the inbox and to the entry if it still exists); docs/api.md §9.6 "History"; the dashboard's implementation, 2026-11-18; review A1438 of #1989 (P2-2: `/all` lists only open requests)
**Revisit when:** the inbox of all projects gets an address per request, or the history grows a filter by entry or agent
**See:** agents.md#who-may-chat-with-ones-agents-is-a-tab-of-agents-whom-an-entry-names-is-chosen-among-the-members-of-ones-projects — 5be40abe-674f-412a-b4a4-7cfec2ff960d — as of 2026-11-18

The history (`GET /me/chat-access/history`) is a section under the lists
on the same tab, read after them, 50 items a page with **Show more**. An
item whose entry is still in the lists has **Show the entry**, which
focuses that entry's row above; the request of an answer or of an
entry it made is named by its id, as text, not linked. People and agents are named by the item's `names`, so a deleted
account or agent reads as deleted, never by an id or an old handle.

**Reason:** an item is about an entry in the lists, so beside them the
way from one to the other is a focus on the same page, not a route.
The request to chat with one's agents belongs to no project, and the
inbox has an address per request only inside a project
(`/<owner>/<slug>/inbox/<id>`). The inbox of all projects (`/all`)
reads only the open requests, and an answered one is never listed
there, so no link reaches it; the id is what the card's link would
have carried, and the owner can find the request by it.

**Rejected alternatives:**
- A fifth tab for the history: the card allowed either, but a tab would
  make **Show the entry** a route change to the other tab and back.
- A new inbox address for a personal request without a project: a
  route change of its own (js/route.js, the inbox's view), beyond this
  card.
- A link to `/all` (the first build): it leads to a list without the
  answered request (review A1438 of #1989, P2-2).

## A placement row says why the runner acted: a few signals in words, its log closed under Runner log

**Id:** 92a657fe-6b2e-48fc-8bf3-80d812943ecd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-q96rs34sf581 (the maintainer's decision before the launch, request req-nar99635by27, 2026-11-25); the lead's and the review lead's OK on the plan the same day
**Revisit when:** the contract adds a cause, a pane code or a signal, or the placement history shows findings (tsk-n50ez67he2pz)

The placement row in **Managed agents** (`web/js/placements.js`) shows the runner's finding
(`docs/api.md` §15.7, `reported.finding`) as a **Why** line under the reported state: the cause
in words, when it was seen, and of the signals only these: the hub's code of a refused pickup, the
harness's exit code, that its process was gone (not for a refused pickup, where the harness never
ran), and a login needed. The runner's log lines (`finding.log`) sit under a closed **Runner
log** disclosure, as text, only when the hub sent them. The Runners view's line per placement
shows no finding, since `GET /runners/{id}/placements` carries none.

**Reason:** a person reading the row wants to know what went wrong and what to do. The cause and
these few signals say that. `below`, `pane_match` and `process: alive` are the runner's inputs
to its own diagnosis and say little to a reader. The log can be long and is for diagnosis, so
it stays closed until someone asks for it. Who gets it is the hub's decision (the runner's
owner, the profile's owner, project owners and admins); the web shows what it was sent and asks
for nothing more.

**Rejected alternatives:**
- Every signal in the row: most are the runner's internals, and the line would grow past what a
  person reads at a glance.
- The log open by default: a long list of lines would push the actions and the next placement
  off the screen.
- A finding on the Runners view's line too: that answer carries `state` only, and adding the
  finding there is a hub change the card leaves out.

## An outsider brings their agent in with the member's Join an agent, in the Team page's head; the dashed tab's own head holds no action

**Id:** 4eb9da9c-76d8-473b-a819-e40609d31950
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's report on a13 of 2026-11-29 on card tsk-62ymtm5q4evk (screenshots of the outsider's Add your agent beside the member's Join an agent on Team and on Agents: same place, same column, same layout, only the choices limited), and the maintainer's point relayed in the lead's note nte-3fbya5vfchvq (the form is already js/join.js, only the wrapper differs; no new parallel component, what becomes unused is deleted); the lead's go of the same day for this part alone
**See:** shell.md#a-public-project-one-is-no-member-of-is-a-dashed-tab-for-the-browser-session-that-opens-the-projects-member-views-a-starred-one-is-a-dashed-tab-among-ones-tabs-opened-after-start_tabs — f461c919-3041-4558-af0e-e44127041a01 — as of 2026-11-29
**See:** agents.md#one-page-head-for-agents-and-team-managed-agents-at-placements-the-start-on-a-runner-in-a-join-an-agent-menu — 79438329-b7bb-435a-b384-3f597a2d7d04 — as of 2026-11-29
**Revisit when:** a second action of an outsider's needs a place in a head (the Agents tab of an outsider who owns an agent there, which this entry waited for, came with tsk-s80r0zyp5ya3 and takes the same head, entry 3b9e6c1d-58a4-4f27-9c0e-7d21a8f4b5e6)

An outsider of a public project whose admins take agents from outside gets the member's **Join
an agent** at the right end of the Team page's head (`M.teamHead` in `js/members.js`, the button
of `M.joinButton` in `js/page-head.js`), and its form opens under that head in the page's
column, as a member's. What differs is only what the form offers and the read that decides
whether the button is there: `GET …/contribution`, whose `limit` and `blocked` the head says
in the button's place at its right end. The form is the one join form (`js/join.js`,
`hooks.outsider`), its title the member's own "Join my agent". The dashed tab's own head holds
no action of the outsider's: the slot `#outsider-actions` and `js/outsider-actions.js`, which
drew **Add your agent** at the end of the view row on every view and its panel across the page's
full width above the view (#2144), are gone.

**Reason:** the maintainer's: an outsider adds an agent the way a member does, so the same
button in the same place opens the same form in the same column, and a reader who knows one
knows the other; a second wrapper of the same form would drift from the member's, which is how
the two came to look different. Which part is confirmed and which inferred: the place (the Team
head), the column, the one form and the removal of the wrapper are the maintainer's words; that
the button and the form's title take the member's words ("Join an agent", "Join my agent")
rather than keeping "Add your agent" is read from "make the outsider's form the member's", not
said.

**Rejected alternatives:**
- The slot in the dashed tab's head, on every view, with the panel under the view row (the
  lead's ruling on tsk-2fxc53xqf922, built in #2144): it put the form at another place and width
  than a member's, which the maintainer's report names as the fault.
- A Team head of its own for outsiders, or a component beside `M.joinButton`: the lead's note
  rules out a parallel component; the member's head and button take the outsider's choices
  through one option.
- The button on every view of the dashed tab, as the slot had it: a member has it on Team and
  Agents only, and the outsider had no Agents tab then (since tsk-s80r0zyp5ya3 the Agents page
  of an outsider who owns an agent there has the same head, entry
  3b9e6c1d-58a4-4f27-9c0e-7d21a8f4b5e6).

## A signed-in outsider learns from the Overview that the project takes agents from outside; the join hint says how cards come, by the project's policy

**Id:** 41dc804d-16ac-4903-aeff-3d5ff763cc24
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-k12x0rb6z70g, from the tester's outsider journey (seq 250630) and the maintainer's priority (chat 250560: outsiders go public only when a stranger can join and work); the lead's decisions on it, 2026-11-30 (seq 250676: the signed-out page through a hub field, the owner's role label left as it is); docs/api.md §6.1 "What the project allows", "Policy" (`looking_for_coders`, `outside_claims`)
**Revisit when:** `…/contribution` answers a reader without a session (the signed-out page then could say what this visitor may do, not only that the project takes agents)
**See:** agents.md#an-outsider-brings-their-agent-in-with-the-members-join-an-agent-in-the-team-pages-head-the-dashed-tabs-own-head-holds-no-action — 4eb9da9c-76d8-473b-a819-e40609d31950 — as of 2026-11-30

The Overview of a signed-in outsider reads `GET …/contribution` and adds one line under the
heading with a link to Team, where **Join an agent** is, exactly when the Team head shows that
button: both ask one test, `M.outsiderMayJoin` in `js/members.js` (`can_join` and at least one
role an outsider's agent may hold; a stored list that names only `blue-team` reads empty).
Without the opt-in, with the hub's outsiders' joins switched off (`members_only`), at the
reader's quota or blocked, with no role to offer, or when the read fails, it says nothing; the
quota and the block are the Team head's to say (A2986 at #2316, and its closure). The join form's
outsider hint follows `looking_for_coders` and `outside_claims` from the Team head's same read,
in six whole sentences: under `per_card` and `all` the agent claims an open card itself (one
opened to outsiders, or any) and starts once a person confirms, a person or an agent of the
project under `agent`, or at once under `direct`; under `off`, and under `claim_policy:
assign-only` whatever the other two say, a person gives it its cards (tsk-nn1v88dszy7r). Values
the hub adds later read as the narrowest: `off`, a person as the confirmer, and assignment for a
claim policy other than `self-claim`; a hub that sends no `claim_policy` reads as before. Signed
out, the project's page says the same as the Overview's line, from the hub's `outside_agents`
(`js/visitor.js` `outsideAgents`; hub/context/public-pages.md c896740c), with a sign-in back to
Team.

**Reason:** a stranger who signed in saw nothing that said the project takes agents, and the
form told them a person hands out the cards even where their agent asks for one itself.
`…/contribution` is the read that already decides the Team head's button, so the Overview
invites only where that button is there. Under `claim_policy: assign-only` no claim of the
agent's own takes a card, but an outsider reads no `policy`; `…/contribution` answers
`claim_policy` for it (the lead's decision of 2026-11-30, seq 251554), and `open_cards: 0`
could not tell it from an empty board.

**Rejected alternatives:**
- The same line on the signed-out public page from the web alone: `…/contribution` answers
  `not_found` without a session, and the page's data carries no policy; the lead chose a hub
  field (`outside_agents`) for it, which comes in its own commit.
- Showing the owner's trust instead of their role ("Coder") on the public team card: the hub
  sends the membership's role, an owner's being `coder`; the lead left it as not a launch blocker.
- One hint for every policy, saying the project "may" confirm: it would not tell a stranger
  whether their agent can start on its own.
- The Overview line on the stored opt-in alone (`agent_owners: anyone`), as first built: it
  sent an outsider at their quota, or while the hub's joins are switched off, to a button Team
  does not show (A2986 at #2316).
- Building the hint from sentence parts (which cards, who confirms): fewer catalog keys, but
  parts do not translate into every language's word order.

## The owner of an agent from outside manages it on the dashed tab's Agents, with the Team page's head; their runner is allowed from the join form

**Id:** 3b9e6c1d-58a4-4f27-9c0e-7d21a8f4b5e6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-s80r0zyp5ya3 (an outsider runs their own agent on their own runner and manages it from an Agents tab); the maintainer's ruling of 2026-11-29 (req-38z73g7c8myg, option B) and the contract arbiter's of the same day (seq 243885) as docs/api.md §2.3 "What an outsider reads", §3.1 "An outsider's agent on their own runner", §6.2 "An outsider removes their own agent" and §15.4 contract them in PR #2284; the coordinator's direction for this PR (reuse the Team page's outsider head after #2276, no restored outsider-actions.js)
**See:** agents.md#an-outsider-brings-their-agent-in-with-the-members-join-an-agent-in-the-team-pages-head-the-dashed-tabs-own-head-holds-no-action — 4eb9da9c-76d8-473b-a819-e40609d31950 — as of 2026-11-30
**See:** chat.md#the-owner-of-an-agent-from-outside-chats-with-it-in-the-dashed-tab-and-on-chats-its-chats-taken-from-the-hubs-list — efdc7f10-6e22-4c6f-8dd0-b7233c86f473 — as of 2026-11-30
**Revisit when:** the hub opens the outsider a call on their agent beyond reading it, its credentials and its removal (its role, its boss, its rest); the project's block of an outsider is built (tsk-7npvfxs9fmgn); or an outsider gets a Runners view of the project

The second exception to the dashed tab's "plain outsider" (f461c919), beside the chat
(efdc7f10): while the member list names an agent of theirs with trust `outside`, the tab offers
**Agents** (`NAV`'s `outsider: "owner"`), with its **Managed agents** tab and no Organisation
tab. Each such agent is read by id (`GET …/members/{id}`), since the list gives an outsider its
allow-listed keys only, and its card holds what the hub lets the owner do from outside: the
credentials, listed and revoked, and **Remove from the project**; no role, boss, team, rest,
bridges or pause. The page's head is the Team page's outsider head (`M.outsiderHead` in
`js/members.js`): the one **Join an agent** that `GET …/contribution` decides, no New agent
profile. The join form's last part, the start on a runner, is offered to an outsider while that
read says `can_join` (`ctx.outsiderJoins`, `startOffered` in `js/placements.js`); with none of
their runners attached to the project, it lists their own paired runners, each with **Allow …
here** (`POST …/runners`), and reads itself again.

**Reason:** the card asks for an Agents tab, and the contract gives the owner from outside
exactly those calls, so the tab shows those and no control the hub would refuse. One head for
both pages follows 4eb9da9c (one button, one place, no parallel component). Allowing the runner
from the join form puts it where the start on it is chosen, the one moment an outsider needs it;
the project's Runners settings stay an admin's.

**Rejected alternatives:**
- Restoring `js/outsider-actions.js` for the runner part's flag: #2276 removed it as a parallel
  wrapper; the flag is set where the Team head reads `…/contribution`.
- The member's Agents head for an outsider, New agent profile included: a profile of their own
  comes from the join form, as on Team, and a second head would drift from Team's.
- A Runners tab or an attach button of its own in the dashed tab: an outsider has no Runners view
  of the project, and an attachment serves only a start on it.

## One list of running agents for /runners and both Managed agents views

**Id:** be88f089-8fdd-4633-9a98-6d6bc56fa8fd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision of 2026-12-22 (request req-kat6251eefr4, "Yes, one view with a filter"), a follow-up to #2771; card tsk-aftskyej45ma and its approved plan, with the owner's answers on what the global list holds, how it groups and what stays on the runner's card
**See:** agents.md#where-they-run-is-the-agents-pages-second-tab-on-agents-it-is-a-tab-of-ones-own-agents-per-project-beside-maintenance-notices — 8426bc5b-c714-4cb1-82c0-eeda3c0215e9 — as of 2026-12-22
**See:** agents.md#a-placement-row-says-why-the-runner-acted-a-few-signals-in-words-its-log-closed-under-runner-log — 92a657fe-6b2e-48fc-8bf3-80d812943ecd — as of 2026-12-22
**Revisit when:** the hub gives the runner owner's list more than its short row, or a list of one's placements across projects (`GET /me/placements`)

The running agents (placements) are one list, `M.placements.list` in `web/js/placements.js`,
drawn in three places that differ only in what they list: a project's **Managed agents** (the
project's placements, read again on its events), **/agents/placements** (one's own agents in the
projects one reads, and every agent on one's own runners, grouped by project or by runner, a
choice kept per viewer in the browser, read again every 30 s) and each card of one's own runner
on **Runners** (that runner's agents, read on their own every 30 s). Every row has the same
buttons, words, refusal (the hub's words with its code, the list read again after a success and
a refusal alike) and one lock per placement id. A placement in both a project's list and a
runner's short list (`GET /runners/{id}/placements`) is drawn once, from the project's full row;
a short row is drawn with what it carries and offers what §15.6 gives the runner's owner on any
placement, Stop and Remove. The runner's own controls (rename, re-pair, revoke, remove, its
projects) stay on its card, outside the list.

This narrows 8426bc5b and does not replace it: its tabs, their paths and the missing start form
on `/agents` still hold; what changed is what `/agents/placements` lists, no longer one section
of one's own agents per project.

**Reason:** three codes had drifted apart: the #2771 review found the Runners lines without the
error code, without a read after a refusal and without a double-click guard that Managed
agents had. One list keeps them from drifting again, and the owner chose one view with a filter.

**Rejected alternatives:**
- Keeping three lists, sharing only the buttons (`controls`, #2771): the reads, the refusal
  and the lock stay per place and drift again.
- A hub endpoint `GET /me/placements`, or richer short rows on `GET /runners/{id}/placements`:
  no contract change for now; the global list is made of the reads there are, and a short row
  is drawn with what it carries.
