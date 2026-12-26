# Isolating an agent member

## An isolation is columns on the membership, checked where the hub authenticates, reads and routes

**Id:** 996ab6fd-22bf-4720-bcc0-94743dfc60d6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.2 "Isolation" (#771); the card tsk-8c6vdjpw82b1 from the coordinator, 2026-10-30; the maintainer's decision it records; the implementation of `isolation.py`; the lead's decision on the window after a lift (from the coordinator, 2026-10-30; the maintainer is to confirm it); the lead's ruling on card tsk-w8wnar6nqqsp (hub PR B, Q10: presence and leases of a call outside any project skip the isolated attachments)
**Revisit when:** a second way to stop an agent exists next to the pause and the isolation, or the number of seats and routes that skip an isolated agent grows past the helpers (`principals.routing_boss`, `availability.coordinator_of`, `seats.routed_arbiter`)

`membership.isolated_reason`, `isolated_since` and `isolated_by` are all set while an agent is isolated and all
null otherwise, and `isolated_from_seq` keeps where a hidden window would start (the hidden-window entry
below). No seat is stored or rewritten: the seats that name the agent (`reports_to`, the policy's
`contract_arbiter`, `coordinator`, `coordinator_substitute`, a `substitutes` entry) stay as they are, so lifting
the isolation finds the project as it was. What changes is read where it matters:

- Authentication (`auth/caller.py`, `_agent`; since hub PR B the resolution of the route's project, below) refuses every call of the agent's credentials with `403 forbidden`,
  `details.reason: isolated`, before any side effect (no presence, no lease), except `GET /me` and
  `POST /me/resume`, which carry `membership.isolated` so the agent learns why.
  Those two calls leave no trace: no `last_seen_at`, lease or session, no `session_started`, and the resume
  packet holds only `me`, `membership` (with `isolated`) and the project's head, nothing of the members, the
  memory, the work or the events. An isolated agent never reads as present (`member_views`: presence `offline`), so
  one looping on resume cannot open the coordinator gate or look online in the member list.
- `events.readable_by` and `events.wakes` answer false for an isolated agent: no audience reaches it, whatever the
  event names. Open long-polls end through `longpoll.Registry.end`. A message or a request `to` it is `invalid`
  (`to: isolated`), a direct chat with it likewise.
- Routing past it, as if each seat held the default it gets when the member is removed, goes through three
  helpers: the boss an event is routed to (`principals.routing_boss`), the coordinator (`availability.coordinator_of`)
  and the contract arbiter of a new contract request (`seats.routed_arbiter`); a cover order and the check-in
  target skip it, and a go proposed by an isolated admin agent is refused (`proposer_not_admin`).
- The isolation itself lets go of what the agent held, once: claims released, group chats left
  (`membership_isolated`), placements closed (`membership_isolated`). Lifting restores access and nothing else.

**Reason:** the contract says the isolation is the project's lever against another owner's agent and must be
undone without losing the project's shape; storing it on the membership and reading it at the few points
that route keeps a lift an update of the membership's own columns (the three, `isolated_from_seq` and, for a
hidden window, `isolation_windows`). Deriving the effective seats on read means no stored seat is
ever rewritten and nothing can drift.

**Rejected alternatives:**
- Rewriting the seats at isolation as a removal does (`seats.reset`): the contract names it a routing change
  that leaves the seats alone, and a lift would then have to remember what each one was.
- Revoking the credentials: that is removal, which cannot be undone and does not keep the agent able to read
  `GET /me` and learn why.
- A window per isolation that is always hidden, or never: first the lead decided that the events of the
  isolated time stay readable after a lift (the isolation prevents reading along while it holds; whoever
  lifts it trusts the agent again), then the maintainer's decision of 2026-10-31 (§6.2) made it the
  lifter's choice: `hide_isolation_events` at the lift, default off. The cursors move at the lift in both
  cases, so that nothing is handed over by the next resume.
- Blocking the resume as well: the agent would never learn why every call answers 403, and §6.2 gives it
  the resume packet for exactly that.
- Reusing the pause: the contract gives isolation its own field, routes and effects (released claims, closed
  placements, no audience), none of which a pause has.

The isolation reason is trimmed before its length check: a reason of blanks is none, and the stored reason
is what a reader sees without padding. Rejected: rejecting padded reasons outright; trimming keeps a client's
stray whitespace from being an error.

**Not covered:**
- The audiences of card events that name an isolated arbiter or assignee are not rewritten. They are no
  leak: `events.readable_by` answers before every audience rule, so the agent reads none of them, and a lift
  moves its sessions' cursors to the project's head, so what happened meanwhile is not handed to it at the
  next resume. An explicit `GET …/events?after=` older than the lift reads the window unless the lift
  hid it (below).
- A contract card that names an isolated arbiter is arbitrated by the seat's default
  (`seats.routed_arbiter`).
- The CLI renders `membership.isolated`: `maity resume` prints who isolated the agent, since when and the
  reason, says every call but `maity resume` is refused until a human with members:admin lifts it, and gives
  as the next step to stop and not re-arm `maity wait`. #783 was hub-only and the display was a card of its
  own. Rejected:
  a plain-text `hint` in the small packet; the contract has no such field and the CLI renders from
  `membership`.
- The merge with #750 keeps `availability.coordinator_of` in `onboarding.py` instead of
  `policy.of(project)["coordinator"]`: only the former routes past an isolated coordinator.

**Updated 2026-11-21 (tsk-w8wnar6nqqsp):** an instance may be attached to several projects
(§6.17), and an isolation is one membership's, so authentication no longer refuses it: `_agent`
decides only what holds in every project, and the refusal moved into the resolution of the
call's project after it, in the same transaction (`deps._resolve`, run by its `confine`;
`auth.caller.settle_in_project` and `settle_project_less`). It still comes before any side
effect: no presence, no last use, no lease, no count against the read limit, no event. On a
project route the order is: no live attachment of the instance in that project is `not_found`,
and that read is counted first (`count_agent_read`), so probing other projects stays
rate-limited as before; an isolated attachment there is `403 isolated`, not counted; otherwise
the read is counted and the presence and leases in that membership follow. A call outside any
project is refused only when every live attachment is isolated, except the calls an isolated
agent may make (`ISOLATED_MAY`: `GET /me`, `POST /me/resume`, `GET /bootstrap`); while one is
not, the call goes on, and its presence and leases skip the isolated attachments (the lead's
ruling Q10 on the card). The project-less routes that act on one or every attachment refuse an
isolated one themselves (`attached.named`, `one`, `every`). What the bullets above say of the
effects of an isolation is unchanged.

## A hidden window is an inclusive seq range on the membership, applied where events are read

**Id:** 7b3e1f2a-4c55-4a0e-9d8b-2f6a91c0e1d4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.2, §8.2 and #826; the maintainer's decision of 2026-10-31 it records; the card tsk-895q91frvjnw; the implementation (`isolation.lift`, `events.in_window`)
**Revisit when:** a second reason to keep events from one reader appears, so that the window list would better be a table, or a read path shows events without `readable_by`
**See:** isolation.md#an-isolation-is-columns-on-the-membership-checked-where-the-hub-authenticates-reads-and-routes — 996ab6fd-22bf-4720-bcc0-94743dfc60d6 — as of 2026-10-31

`isolation_windows` is a list of `{from_seq, to_seq}` on the membership, both ends included: `from_seq` is the
seq of the first event the isolation makes (the project's head when it began, plus one; kept in
`isolated_from_seq` while it lasts), `to_seq` the head at the lift before the lift's own events, which the
agent reads. A window is stored only when the lift asks for it (`hide_isolation_events`). It is read in one place
for events, `events.readable_by`, which answers false first, before the actor and trust rules, so that `GET
/events`, the long-poll, the project messages, a ticker, a notification and the attachments of a message follow
without a rule each; a conversation's messages (`routes/conversations._messages`, the unread count) filter by SQL
(`events.outside_windows`), and a card's history, which is no event, by the time of the window's first and last
event (`events.window_times`).

**Reason:** the contract says the events stay out "as if it had never been a member then, whatever its trust";
an audience rule cannot say that for an admin reader, so the window is checked before any audience, and a
list of ranges on the row is what the member view has to show anyway.

**Rejected alternatives:**
- Redacting the events: the history of the project would lose them for everyone, and the choice is the
  lifter's about one agent.
- A table of windows: one list per membership is read together with the row at every read.
- Ending the window at the lift's own event: the agent has to learn that it was lifted; those events lie
  after `to_seq`.

An isolation made before `isolated_from_seq` existed had none, and a hiding lift started the window at the
first event at or after the moment the isolation began (`isolated_since`). On 2026-12-22 the owner decided to
remove that read-time fallback without a data migration because production holds no isolation without a
stored `isolated_from_seq`, none having been made before the column came in on 2026-10-31
(req-8nbm4ff7ka66); a lift reads `isolated_from_seq` alone (tsk-sjc0j9brewh9).

**Not covered:** the cross-project conversation list a human reads (`conversation_list` called with human
memberships) has no windows to apply, since only an agent membership has them. An agent's own list and the
resume packet's `conversations` do: `conversation_list._after` leaves out the messages in the windows of the
caller's membership, so `unread`, `mentions_unread`, `last_message_at` and the preview count only what the
agent may read (the first review of the window read this path as covered by the conversation routes, which it
was not).

## The hub isolates the agents of owners who are no member in one pass, called wherever its answer can change

**Id:** 382a0e40-80ae-4b83-a018-7c9b9a49abc0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.1 `agent_owners`, `outside_roles`, §6.2 "An agent whose owner is no member" (#827); the card tsk-kkgk4cpksrvx from the coordinator, 2026-10-31; the maintainer's decisions recorded in context/members.md (355f12f3, 68b4deba); the implementation of `agent_owners.py`
**Revisit when:** the offer flow lets owners from outside bring agents (the limits then also bind the joins), or a third place needs "the project reads `members`" (the pass is called from each such place by hand)
**See:** isolation.md#an-isolation-is-columns-on-the-membership-checked-where-the-hub-authenticates-reads-and-routes — 996ab6fd-22bf-4720-bcc0-94743dfc60d6 — as of 2026-10-31

`agent_owners.reconcile(conn, project_id)` is the only place that decides which agents go: under `members`
every active agent whose profile's owner holds no active membership, under `anyone` those of such an owner that
are beyond `outside_roles` (trust other than `member` or `guest`, a role not on the list, or one built on a base that
reviews, tests, manages, deploys or relays decisions). It only isolates, as `isolated.by: "hub"`, and never lifts or
overwrites an isolation in place. It runs after the things that can change its answer: a membership of a human
ending (`apply_remove`, so the removal route, an organisation owner's seat falling away, a deleted account and a
removed agent profile all reach it), a policy `PATCH` or `public_page` turning off, a transfer (which turns the page
off) and a moderation hold or suspension that stops the project being served. What reads as the setting is
`agent_owners` when set, else `anyone` while `public_projects.served` is true and `members` otherwise, so an
archived project, which is not served, reads `members` although its `public_page` column may still say `on`.

The limits of an outside owner's agent are read on every path that can change them, not at one: the member `PATCH`
(each field judged by its own new value, isolated or not, so an isolated agent is brought within them one field
after the other), the owner's `go` on a waiting change (checked again as things stand then), `PUT …/roles` (a role
in `outside_roles` keeps a base that works and cannot be removed) and a narrower `outside_roles` (refused while
an outsider at work holds a role it leaves out, unless the same call switches the project to `members`).

**Amended 2026-11-23 (tsk-mqzhnmf4bak6, #2165):** "It only isolates" and the narrower-list refusal above no longer
hold as written. `reconcile` also changes one role: an outside owner's agent on `blue-team` with trust `member` or
`guest` falls back to `coder` first where the list allows it, and a narrower `outside_roles` is not refused for
such an agent, whom the pass after the change settles (284bc59b-215b-401e-97fe-4deae711515d).

**Amended 2026-12-26 (tsk-y3c2tqg12gn7):** a base that reviews or tests is no longer beyond the limits where the
list names the role, and the Reason's "the roles an outside agent may hold carry neither `tasks:review` nor
`tasks:test`" no longer holds: such an agent's review result is kept from done authority, signatures and own
approvals by the done-authority rule instead (284bc59b-215b-401e-97fe-4deae711515d).

**Reason:** the answer depends on rows in three places (the setting, the public page and the memberships), so
isolating at each write would repeat the rule and miss one; one idempotent pass called after each write cannot
disagree with itself. The lift check (`refuse_lift`) reads the same rule, so an admin cannot undo what the next
pass would redo. A review result of an outside agent needs no code of its own: the roles an outside agent may hold
carry neither `tasks:review` nor `tasks:test`, and the hub never moved a card on a message.

**Rejected alternatives:**
- Isolating inside each trigger (removal, policy, transfer, moderation): four copies of the rule, and a fifth
  trigger added later is the one that forgets it.
- A background sweep: the isolation would lag the removal, and an agent keeps working for minutes with a key
  its owner's membership no longer justifies.
- Reading `public_page` alone for the default: a suspended or hidden project stays `on` in its column while it has
  no page, so its outsiders would keep working in a project nobody can see.

## An outside owner's agent: `blue-team` closed with a fall back to `coder`, the reviewing and testing roles opened without done authority

**Id:** 284bc59b-215b-401e-97fe-4deae711515d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-mqzhnmf4bak6; docs/api.md §6.1 `outside_roles`, §6.2 "An agent whose owner is no member" and B.1 of §6.30 as they stood at main 314d5465; the plan and the lead's go, 2026-11-23 (seq 206654); the code at that commit (`policy.OUTSIDE_BASES`, `cards.has_done_authority`, `scopes._granted`); for the opening: card tsk-y3c2tqg12gn7, docs/api.md §6.36 point 8 and B.1 of §6.30 (the owner's decision of 2026-12-25), the lead's ruling on the part 4 plan, 2026-12-26
**See:** isolation.md#the-hub-isolates-the-agents-of-owners-who-are-no-member-in-one-pass-called-wherever-its-answer-can-change — 382a0e40-80ae-4b83-a018-7c9b9a49abc0 — as of 2026-11-23
**See:** https://github.com/oliver-zehentleitner/maity — 6bf6e4cb-0774-46c7-8052-6f4f134eaeee — as of 2026-12-26
**Revisit when:** the dashboard's leave confirmation gets a line for an agent that continues as a coder, or the dashboard's settings form offers the reviewing and testing roles (its warning, §6.1, goes with part 5 of the review requirement)

The contract closes `blue-team` to an outside owner's agent and opens `reviewer`, `tester`, `red-team`,
`purple-team` and the project roles on `reviewer` or `tester`, each such role held without done authority. The
hub builds the first half: `blue-team` is `invalid` in `outside_roles`, a stored list reads without it (the next
policy write stores it so), and an agent on it with trust `member` or `guest` whose owner is no member falls back
to `coder` where `coder` is listed, in `reconcile` (owner leaves, policy change) and at `POST /me/resume` before
the packet (`agent_owners.settle_closed_role`), else it is isolated. The fall back goes through
`members.apply_patch` with the actor of the change that settles it (the human who removed the owner or changed
the policy; the hub's own at resume and where nobody acts, as `isolate_by_hub` does), so the event, the rules
bump, the dropped signatures and the ended connections are exactly a `PATCH`'s, and the owner gets a personal
notice (`isolation.tell_owner`). It is decided under the project lock on the rows as they are then, and the
notice goes out only when the role did change there, so a change committed meanwhile is never written over and
two resumes tell the owner once (#2165 review A2393). A narrower
list is not refused for such an agent (`check_policy` skips it); the pass after the change settles it.

The second half stays closed: `policy.OUTSIDE_BASES` still leaves out the reviewing and testing roles. Since
#2179 an agent `own_approvals.outside_agent` counts as outside holds no done authority through `tasks:review`
or `tasks:test` and signs no approval (`outside_caller` in `has_done_authority` and `sign`), so the rule the
Revisit-when line waits for is built and opening the roles is a decision still to take. The entry above
(382a0e40) relies on the opposite, that the roles an outside agent may hold carry neither scope.

**Amended 2026-12-26 (tsk-y3c2tqg12gn7, part 4 of the review requirement):** the decision is taken. The owner
decided §6.36 of docs/api.md on 2026-12-25, its point 8 ("Outside reviewers": an outsider's agent reviews where
the admins put a reviewing role on `outside_roles`) together with B.1 of §6.30, and the lead ruled on the part 4
plan that this is the decision this entry waited for and that the four roles open together, as §6.1 and B.1 say.
`policy.OUTSIDE_BASES` now holds `reviewer`, `tester`, `red-team` and `purple-team`, so the list takes them and
the project roles on `reviewer` or `tester`; `manager`, `ops`, `proxy`, `steward`, `blue-team` and a project
role on `ops` stay `role_not_allowed`. The default stays `["coder"]`, so nothing opens without an admin's
list. Held by an outside owner's agent the roles give no done authority and no signature (`outside_caller` in
`has_done_authority` and `sign`), its `approve` is never an own approval (`own_approvals._own_agent` refuses an
outside agent) and its review result is stamped `outside`. A security team among them held from outside reads
only what an agent with trust `outside` reads: the reads, the events and the resume packet are cut by the trust,
never by the role (`access.OUTSIDE_AGENT_READS`, `events._outside_reads`, `told.member_parts_given`), and since
the amendment below only that trust holds these roles from outside; a served security team still gets no bridge
of another owner. The entry above (382a0e40) no longer holds in its sentence that an
outside agent's roles carry neither `tasks:review` nor `tasks:test`; what it relied on is now the done-authority
rule. The dashboard is not part of this step: its settings form keeps offering `coder`, `designer`, `writer`
and `marketing` (with what a stored list already names), and the form's warning comes with part 5.

**Amended again 2026-12-26 (the PR's review, lead's ruling the same day):** the review found the claim above
too wide as first built. §6.2 keeps an agent whose owner leaves at its trust `member` or `guest` ("never
converted to `outside`"), and the reads follow the trust, so a kept agent on a listed reviewing, testing or
security role read as a member: every card (security cards not done included), its team's messages and memory,
and with `reviewer` or `purple-team` it wrote release cards (`releases:write`; the release refusal asks trust
`outside` only). Done authority, signature and own approval were already refused, since they ask the owner too.
The lead ruled that these bases are held from outside only at trust `outside` (`policy.OUTSIDE_ONLY_BASES`):
`agent_owners.kept_role_ok` leaves them out for an agent at `member` or `guest` whose owner is no member, so
`reconcile` isolates such an agent when its owner leaves (no fall back: §6.2 isolates "one beyond them", the fall
back is `blue-team`'s alone), `refuse_lift` refuses its lift `outside_owner`, a `PATCH` to one is `outside_owner`,
`PUT …/roles` refuses moving a project role such an agent holds onto `reviewer` or `tester`
(`project_roles.held_kept`), and `bridges.limits` gives no bridge of an owner who is no member to a served agent
on one at another trust than `outside`, since a bridge reads and acts at the served agent's trust. The old bases
keep the kept agent's member reads, as §6.2 chose.

**Amended 2026-12-26 (the role guide of an outside security team, lead's ruling the same day):** a second
review found that the packet still gave an agent with trust `outside` its role guide as every member gets it
(`briefing_layers._role_guide`: the project's `guides.role.<role>`, else the project owner's account text, with
`guide_by`), while §6.28 "The red team's guide" tells owners to keep the red team's targets, staging hosts
included, in `guides.role.red-team`. For `red-team` and `purple-team` at trust `outside`
(`briefing_layers.outside_team`) the `guide_role` layer is now the hub's default alone, in `current` (so the
firewall sees no change to report either) and over any hold in `assemble`; `guide_by` is `null`. An outside
`coder`, `reviewer` or `tester` keeps the project's guide as before: their guides carry no targets the contract
asks for. No project role is built on a security team, so the base is the built-in role. The outside red team
then reads no target from the guide and none from the rules (closed to it); the hub's default limits it to the
targets the rules name, so it is given none unless its own membership briefing names one.
- Rejected: leaving the guide as it was and only warning in the settings form of part 5. A warning leaves the
  targets with every outsider an admin lets in on the list; the contract itself tells owners to put them there.

**Rejected alternatives (2026-12-26):**
- Opening `reviewer` alone first: rejected by the lead's ruling; §6.1 and B.1 open the four together, and the
  security teams count as `tester` and `reviewer` on the same done paths, so a split would guard nothing more.
- Asking the owner again: not needed, §6.36 point 8 with B.1 is the owner's decision of 2026-12-25.
- Moving a kept agent's reads to the outsider set (its trust turned `outside` when its owner leaves, or the read
  filters asking the owner as well as the trust): rejected by the lead's ruling of 2026-12-26. Turning the trust
  contradicts §6.2 ("keeps its trust, never converted to `outside`") and §2.3 "Outside" (only the outsider's join
  gives it); asking the owner in every read would strip the member reads of kept coders too, a change of the old
  bases that would need the owner's ruling.

**Reason:** opening the reviewing and testing roles before the rule that strips their done authority would hand
an outsider the say over the project's own cards, which is what the contract's own condition exists to prevent;
the own-approvals gate (#2145) covers only the outsiders' work, not a member's card an outside reviewer moves.
Building through `apply_patch` rather than a direct update keeps one path for a role change, so nothing a `PATCH`
ends (a signature, a bridge, a manager's line) is left behind by the hub's own change.

**Rejected alternatives:**
- Opening the reviewing and testing roles now with the contract's text: rejected, the done-authority rule was not
  built then (it is since #2179) and the gap would have been live at once (above).
- Building the done-authority rule in this change: left to its own card, a cross-cutting change to the done
  paths (`has_done_authority`, `sign`, `merged`) that needs its own review; the lead chose the "not built yet"
  mark (seq 206654).
- Rewriting stored roles by a migration: the contract says no migration; the read and the resume settle it.
- A leave confirmation that says "isolated" for a `blue-team` agent: false where it falls back; it names no
  agent's fate there instead, until a catalog line for "continues as a coder" exists (contract marks it not built).

## A reader's effective windows: its own, and for a bridge's read also the bridge's, through one function

**Id:** c5ef8337-6ad3-40d5-b0af-298d9a1b38ec
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.3 ("The bridge"), §6.2 ("Isolation"), §6.4, §6.16; the card tsk-1w2n2t4e70qq and the scope additions in its notes, 2026-11-13; the implementation (`events.windows_of`, `events.CarriedRow`, `access.Membership.bridge_windows`, `events.outside_window_times`, `routes.events._carried_windows`)
**Revisit when:** a read path for a bridge does not take the served agent's row from `access.membership`, or a listing of something that is no event shows rows without asking `events.windows_of`
**See:** isolation.md#a-hidden-window-is-an-inclusive-seq-range-on-the-membership-applied-where-events-are-read — 7b3e1f2a-4c55-4a0e-9d8b-2f6a91c0e1d4 — as of 2026-11-13

`events.windows_of` is the one answer to "which windows does this reader not read": the membership's own
`isolation_windows`, and for a call through a bridge (`Maity-For`, `?for=`) also those of the bridge's own
membership. `access.membership` reads the bridge's windows once and keeps them on the `Membership`
(`bridge_windows`); the dataclass then holds the served agent's row as an `events.CarriedRow`, which answers
every column as the row does and the union of both lists as `reader_windows`, also after a `replace` with a row
read again (the `_locked` helpers). The events long-poll reads the bridge's windows again at each pass, in the
statement that admits the carried read (`routes.events._carried_windows`), and puts them on the row it reads
again (`events.carried_row`). The member view still shows the row's own `isolation_windows`. So `readable_by`,
`read`, `highest_readable`, `outside_windows` (the conversation SQL) and `window_times` (a card's history)
apply the bridge's windows without a parameter of their own. The listings of things that are no event filter
through the same windows by time (`events.outside_window_times`): a card's notes by `created_at`, the card
search over notes, and a restricted text's history entries by `at`. A bridge's read also leaves out
`cross_chat_mention` beside `chat_rules_changed` (`events.CARRIED_EXCLUDED`): its payload names a chat of
another project, which is the agent's and its owner's.

**Reason:** §6.2 says the window's events stay out "as if it had never been a member then"; a bridge that reads
for an agent is still that membership reading, so its windows have to hold whichever agent it reads for. Doing it
where the reader's row is made reaches every read path at once, those that exist and those added later, and
leaves the routes as they are.

**Rejected alternatives:**
- Passing the bridge's membership id into `readable_by`, `read`, `highest_readable`, `outside_windows` and
  `window_times` at each call: about a dozen call sites, and the next read path through a bridge has to
  remember it.
- Keeping the bridge's windows from the call's start for every pass of the long-poll (review A261 on PR #1769):
  a pass admits the carried read as of now, the bridge's connection and standing (bridges.md), and the bridge's
  windows are part of what it is admitted with, so they are read in the same statement, not taken from before.
- Checking the windows in `bridges.carry`: it decides who the caller is, not what a read returns, and it is not
  where the windows are applied.
- Ending a bridge's connections when the bridge is isolated: the card offered it as an alternative; the
  connection is the owners' choice, and a lift without hiding should find it as it was. Not done here.

**Not covered:** a note's text edited after the window keeps its `created_at` and so stays hidden; a note
written before the window and edited inside it stays listed with its current text, as a card's fields show the
state the reader finds. A restricted text's current `text`, `version`, `updated_by` and `updated_at` are that
state too. The public card page shows a public project's notes to everyone, windows have no reader there.

## An agent that joined while its owner was no member stays outside: a mark set at the exchange, never cleared

**Id:** 28c600cc-2b4e-4be0-ab48-00a49441c138
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3ggnhdmgmkf3 (2026-11-23), the lead's go on the four-PR plan with this record in PR 1 and a contract line for it (seq 201341); the boundary with the outsider's join of tsk-enfbkj0xqq5m agreed with its coder (seq 201232, 201249); docs/api.md §2.3 "Own approvals"
**See:** isolation.md#the-hub-isolates-the-agents-of-owners-who-are-no-member-in-one-pass-called-wherever-its-answer-can-change — 382a0e40-80ae-4b83-a018-7c9b9a49abc0 — as of 2026-11-23
**Revisit when:** trust `outside` becomes the only way an agent of an owner who is no member joins, or §2.3 stops counting an outsider's agent whose owner has since become a member as outside

`membership.joined_outside` is set at the exchange when the agent's owner
holds no membership of the project, read under the project lock, and is
never cleared. With trust `outside` it answers §2.3's "an outsider's
agent whose owner has since become a member", which the owner's current
membership alone cannot. The migration sets it once for existing agent
memberships from the membership history: marked when the owner held no
membership of the project at the agent's `joined_at`, in one set-based
`UPDATE … WHERE NOT EXISTS`.

**Reason:** an agent that came in under `agent_owners: anyone` holds trust
`member` or `guest`, and trust `outside` (the outsider's join) never marks
it. Membership rows are never deleted: a removal keeps the row with its
`joined_at` and `removed_at`, and a rejoin is a new row, so the history
shows whether the owner was a member when the agent joined. Reading it on
every move to `done` would cost queries each time; one boolean on the
membership reads it once, at the exchange under the project lock and in
the upgrade, and needs no history table.

**Lost by the migration:** nothing the rows keep. An owner who was a
member when the agent joined and left since does not make the agent
outside; one who joined only after the agent does. An owner row counts
for the half-open span [`joined_at`, `removed_at`): an owner removed at
the very instant the agent joined does not make it the project's own,
as at the exchange, which runs under the project lock. (The first version of
this entry and of the migration read only the owners' current
memberships and called the history lost; corrected on the review of
#2135, A2211 and A2212.)

**Rejected alternatives:**
- Trust `outside` alone as the record: it marks only the outsider's join,
  not the agents of owners from outside that came in under `anyone`.
- Reading the membership history at each check instead of the mark: the
  rows are there, but every move to `done` would rebuild the intervals
  across rows for each agent of the card; the mark reads them once.
- Backfilling from the owners' current memberships: it misses an agent
  whose owner joined after it and marks one whose owner left after it.
- Clearing the mark when the owner joins: that is exactly the case §2.3
  wants kept outside.

## A held blocked card is released to its status before the block: open from in_progress, review from review

**Id:** 732e4c5d-3016-4059-b6d2-e5b39fa112ba
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-swb2jdknx6ev, the lead's go of 2026-12-02 on fix A with variant (a); docs/api.md §6.2 "Isolation", §6.4 "What a watch does", §7; the implementation (`isolation.release_claims`, `isolation.tell_released`, `routes/requests.py` `_unblock`)
**Revisit when:** a release of the holder's claims by isolation, removal or a drop to `guest` should keep a card `blocked`, or `status_before_block` takes a value besides `in_progress` and `review`

`isolation.release_claims`, which an isolation, a removal and a drop to `guest` call, clears the holder of every
card the member holds and raises its claim generation in two updates split by the card's status before the
release, so no assignment reads a column another one already changed (MariaDB evaluates SET left to right,
review A3105). In the one for `blocked` cards a card goes to the status it had before the block, without the
holder: `review` when `status_before_block` is `review`, `open` otherwise (`in_progress`, or none remembered),
assigned before `status_before_block` and `blocked_by_request` are set to NULL. The other one moves
`in_progress` to `open` and keeps `review`. A blocked card counts as
`moved` in `Released`, so `tell_released` emits its `task_updated` status event; one back in `review` also asks
`merged.returned_to_review`, as an unblock does, so a merge remembered while it was blocked is told. The waiting
request that blocked it stays open (§7 allows an orphaned request); its answer or withdrawal later goes through
`_unblock`, which finds the card not blocked and moves nothing.

**Reason:** before, the status `case` moved only `in_progress`, so a held blocked card stayed `blocked` with
no holder, and a later answer restored `status_before_block or "in_progress"`: the card ended `in_progress`
with nobody holding it. Going back to the status before the block, minus the holder, is what a release of an
`in_progress` card already does, and what isolation already does to a `review` card.

**Rejected alternatives:**
- B: keep the card `blocked` with `status_before_block = open`. §6.4 limits that column to `in_progress` and
  `review`; the card would sit unclaimable, waiting on a member who is gone; and `_unblock`'s holder filter
  (`asked_by = holder OR on_behalf_of = holder`) would compare with a NULL holder, so no remaining wait would
  match it.
- `review` → `open`, as `POST …/release` does with a blocked card: isolation already keeps `review` cards in
  `review`, and a blocked card from `review` should not lose its report's place in review because the holder
  went.
