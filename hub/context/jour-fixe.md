# Jour fixe

## Minutes online counted in a table of their own, one row per agent membership and minute

**Id:** a66f2814-0b24-4d78-a950-da07193ed882
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-23 (jour fixe, part 1)
**Revisit when:** a second replica runs (both workers would count the same minute), or the table grows past what a day of agents online makes

The moderator of a round (`docs/api.md` §20.2) is the member holding the
series' moderator right with the most minutes online in the 24 hours before
the round (until series existed: the admin agents of the project). The jour fixe
worker writes `presence_minute` (membership, minute) for every agent
membership with an instance online (§5.3: a call within 120 seconds or a
long-poll open; listening alone decides only whom a round reaches), at
most once per minute however often it runs, and deletes rows older than
25 hours. The order counts the rows of the last 24 hours. Nothing reads the table but the order, and no
response shows it.

**Reason:** the sessions keep only their current state, not the gaps
between them, so a sliding 24-hour window needs its own history. A row per
minute makes the window a plain count, survives a restart, and stays
small: at most 1500 rows per agent.

**Rejected alternatives:**
- Derive it from the session rows: a session's start and last call say
  nothing about the time it was not listening in between.
- A running total per membership: it cannot forget the minutes that slide
  out of the window.
- Online intervals (start, end) per membership: the same answer with
  overlap and clipping logic instead of a count.

## A round's thread opens with the round, and a pending further step waits in the steps list

**Id:** 9215f9e8-e417-43df-a815-6d8bd702808d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (jour fixe, part 2)
**Revisit when:** a round needs a thread it did not have from the start, or a second pending further step is allowed

Every round runs in its own group chat (`docs/api.md` §20.5); the `mode`
field and column that once named a fallback without group chats were removed
on 2026-11-01, since nothing could reach it. The hub creates the round's thread when the round opens, with the
invited members, right after the round row so that the thread's view names
the round. A further step the moderator asks for is an entry in the round's
`steps` with `opened_at` null until it opens; when the exchange closes
first, the entry is dropped.

**Reason:** §20.7 defines the current participants as invited, active and
still in the thread. With the thread there from the start, that holds in
every phase: a member who leaves it during the answers is no participant of
the exchange either. The contract allows one pending further step at a time,
so one marked entry in the list the round already stores is enough.

**Rejected alternatives:**
- Create the thread with the statement: before it, participation would need
  a second definition, and a round without a statement would never get one.
- A column or table for the pending step: a migration for at most one value
  per round, which the steps list carries already.

## A round's thread and its messages wake nobody, told apart by the payload's jour_fixe marker

**Id:** b198fec1-37bb-4d0b-a6d4-7fe11a1800b4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (jour fixe, part 2)
**Revisit when:** a round's thread gets messages that should wake (the contract allows none today)

`events.wakes` returns false for a `message`, `conversation_created` or
`conversation_updated` whose payload carries `jour_fixe`: the statement,
the posts, and the thread's own open and close events. Each step wakes its
eligible members once, through `jour_fixe_step_opened`.

**Reason:** §20.5 counts every wake of a round: nothing else may wake anyone.
The thread's events are ordinary group-chat events addressed to the
participants by `member:`, which would wake each of them. The kinds are
shared with every other chat, so the kind alone cannot decide; the payload
already marks a round's message (§20.5) and the thread's view names its round.

**Rejected alternatives:**
- Add the kinds to `NON_WAKING`: it would silence every chat in the hub.
- Leave the participants out of the audience: they could no longer read
  their own thread.

## A proposal's decision request is asked by the moderator's membership

**Id:** 872ac41e-f165-4860-bbe3-ab63f1e35e58
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (jour fixe, part 3a)
**Verification:** contradicted — `asked_by` is nullable and several requests have none: an organisation's invitation (`org_id`, the inviter in `asked_by_human`), the consent an owner outside the project asks for an agent's boss across owners (`file_to_human_outside`, the asker in `asked_by_human`), the owner's digest of instances that are not listening (`file_hub_digest`), the instance admin's request about a new abuse report (`file_hub_report`), the request to chat with an owner's agents (`chat_request._insert`), the decision a lapsed claim request of an outsider's agent files to the project's admins (`file_lapse`, a hub-filed project request, not a personal one), and since #2552 a placement's flapping notice (`file_hub_notice` with a null member while its profile is not yet a member); see requests.md 486fede1. Found by the Keep the Why steward pass over #2544 to #2558, flagged on the lead's decision, seq 298088, the list completed in the code on the lead's go, seq 298201
**Revisit when:** requests get an asker that is the hub itself, or a human owner moderates rounds and files proposals to the owner

The hub files a `to_owner` proposal as an ordinary `decision` request
(`docs/api.md` §20.6, §7) with `asked_by` the moderator's membership, also
for a report the hub builds itself; `jour_fixe: {round_id, proposal_id}`
says where it came from.

**Reason:** every request has an asker (`asked_by` is not null), and every
reader of requests (the inbox, the views, the answer rules) relies on it. The
moderator is the member the round's triage stands for.

**Rejected alternatives:**
- A nullable `asked_by` for hub-filed requests: a migration and a null case
  in every request path, for requests that otherwise behave like any other.

A human owner who moderates and files a proposal to the owner asks
themselves, and a request is never answered by its asker; such a moderator
decides the proposal instead.

## An owner's later adopt opens the card; the final report stays as it was

**Id:** f92f24b6-1f63-4b70-86ea-5e822a586942
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (jour fixe, part 3a)
**Revisit when:** the report should show what became of its `to_owner` proposals

An `adopt` answer to a request filed for a proposal opens the card then,
with `created_by` the answerer and `jour_fixe` on it. The round's report,
final since it was filed, keeps that proposal's `task_id` null; the card's
`jour_fixe` and the request's link the two.

**Reason:** §20.6 makes a report final once written, changed only by
redaction. The request and the card already carry the round and the proposal.

**Rejected alternatives:**
- Write the card's id into the final report: a report that changes after it
  is final, and a second writer of it besides the moderator and redaction.

## A card still carries the hub's text while its title or body is exactly what the hub wrote

**Id:** b49bda1d-56e3-4435-93c1-c021ba596480
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (jour fixe, part 3b)
**Revisit when:** a card opened from a proposal gets its text from somewhere else than the proposal

Redacting a report proposal rewrites the card an adoption opened only "while
the card still carries the hub's text" (`docs/api.md` §20.8). The hub
compares: the title is replaced when it still equals the proposal's title,
and the body when it still equals the body the hub wrote (the reason and the
round's line), which then becomes the same body with `[redacted]` for the
reason. A text a person has edited since, even by adding a line, is left as
it is. The card is found by
its `jour_fixe` mark, so a card opened by the owner's later adopt is reached
too.

**Reason:** the hub wrote exactly those values, and an edit by a person
changes them; equality answers the contract's question without remembering
anything.

**Rejected alternatives:**
- A flag on the card, set at creation and cleared by the first edit: a
  column and a write in every edit path for what a comparison already tells.
- The history's last title and body entries: an edit back to the hub's text
  would count as an edit, though the text is the proposal's again.
- The body starting with the reason: a person's added line would be
  rewritten with it.

## A report that names a statement proposal redacted before it arrived is refused

**Id:** b9b46e40-52be-47c6-8ae4-c57739f2683d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the reviewer's finding on the redaction pull request, 2026-10-27 (a redacted statement came back as a report proposal when the report arrived after the redaction); the choice between the two repairs the finding named is the implementer's
**Revisit when:** a moderator may legitimately carry a redacted proposal into the report, or the statement's redaction is recorded elsewhere than on the round's copy
**See:** jour-fixe.md#a-card-still-carries-the-hubs-text-while-its-title-or-body-is-exactly-what-the-hub-wrote — b49bda1d-56e3-4435-93c1-c021ba596480 — as of 2026-10-27

The redaction of a statement reaches the proposals and findings of a report
that already exists (§20.8). A report written after the redaction has no
such copy to reach: the moderator names `statement_proposal_id`, and the
hub took the title and reason from the report body itself. So a text the
maintainer had redacted could be filed again as a decision request. The hub
now refuses such a report: `invalid`, `details.fields.proposals:
"redacted_statement_proposal"`, checked on the round's copy, where the
statement proposal carries its `redaction`. Nothing is filed or opened and the
report stays due; a proposal of the moderator's own, with no
`statement_proposal_id`, goes through. The report the hub builds itself
already skips redacted topics and proposals.

**Reason:** the tombstone already sits on the round's copy, so one check
there closes the gap in the one place a report is accepted, and the
moderator learns at once why the proposal cannot be drawn from that source.

**Rejected alternatives:**
- Propagating the tombstone onto the new report before it is made final:
  the report would then file requests and cards that exist only as
  placeholders, work nobody asked for, and the moderator would not be told.
- Dropping the redacted proposal from the report silently: the moderator's
  report would differ from what was sent, without a word.

## A redacted proposal's request loses every event about it, chosen by subject, not by kind

**Id:** 4177b8d0-6ec9-435b-9cf6-d872b9fbcfcd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §20.8; the merged change f0bb9797 (tsk-sxewwq0pytk7), 2026-12-06; recorded with tsk-6pmgb4fzvgyj, 2026-12-07
**Revisit when:** a new event kind gets a request as its subject without carrying the request as its read shows it, or the ticker's `decision` item starts to carry text of the request

Redacting a report proposal that filed a decision request sets the
request's `title` to `[redacted jour fixe proposal]` and its `summary` to
null, and replaces the payload of every event of the project whose subject
is that request with §8.5's tombstone, each announced once to the event's
own audience (`jourfixe/redaction.py`, `_redact_request`). The events are
selected by their subject (`subject_type` `request`, the request's id),
whatever their kind: `request_created`, `request_forwarded`,
`request_claimed`, `request_answered` and `request_withdrawn` today.

The one exception is the ticker's `decision` item about the request. Its
text names the request id alone, and its `detail` reads the request's title
per reader from the request as it is now (§17.2, §17.5), so it holds
nothing of the proposal and is left as it is.

An event written after the redaction is not replaced. The request routes
build each event from the request's row after their write, so a later
forward, claim, answer or withdrawal carries the placeholder title and no
summary.

A proposal redacted by a hub before revision
`20261205184453_request_tombstone` had only its request's created and
answered events replaced. The revision completes those it finds at the
upgrade; the hourly pass of `jourfixe.worker` (`complete_all`) and a
repeated redaction of the proposal (`complete_request`) do the same on the
running hub, with the proposal's stored redaction. Each leaves the ticker's
item and the events written after the redaction as they are.

This entry is reconstructed from the code, the contract and the merged
change; no maintainer stated it in the session that recorded it.

**Reason:** every event about a request carries the request as its read
shows it, title and summary (the proposal's reason) included
(`_redact_request`'s own comment). A list of kinds names the kinds that
existed when it was written and goes stale with the next kind that has a
request as its subject; the subject is what all of them share.

**Rejected alternatives:**
- A list of kinds, as before the change (`request_created` and
  `request_answered`): the request's forward, claim and withdrawal carry
  the same title and summary and stayed as written.
- Request events that no longer carry title and summary (the second
  option the card tsk-6pmgb4fzvgyj names): a change of what every reader of
  a request event gets (§7), for every request, and the events already
  written would still need replacing.

## A series keeps its schedule in the old policy's shape, and the upgrade writes its own event

**Id:** de0c97c0-a638-4c1a-9fb8-f14ab6d407a1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-31 (jour fixe series, card tsk-k1t68hg8eyxh, part 1 of 3); contract `docs/api.md` §20.1, §20.2 (#934, #936)
**See:** jour-fixe.md#minutes-online-counted-in-a-table-of-their-own-one-row-per-agent-membership-and-minute — a66f2814-0b24-4d78-a950-da07193ed882 — as of 2026-10-31
**Revisit when:** a schedule field needs a query or an index of its own, or memberships end through one function that could disable an owner's series at once

A series (`jour_fixe_series`) stores its schedule and windows as one JSON
`config` in the shape `policy.jour_fixe` had, with `enabled` a column of its
own; `jourfixe.schedule` reads it unchanged, so the slots, the DST handling
and the weekly interval did not move. The upgrade from the single schedule
runs in the migration whole, the `jour_fixe_series_changed` event and the
rules bump included, written as `rules.bump` writes them; only the consent
requests of the grants it leaves `pending` are not, the jour fixe sweep of
part 2 files them (8dcb08a3), and both parts deploy together. An owner's series
whose owner left is set to `enabled: false` by the jour fixe sweep (within
its 30 seconds) and refused at a manual start, not where the membership
ends. Report recipients are rows with a `receives` flag, so that a keeper who
takes itself off is a row as well (§20.2).

**Reason:** the schedule is only ever read whole by the slot logic, and the
contract keeps its fields as they were; a migration that writes its own event
needs no hub start that remembers what it still owes; and memberships end in
several places (removal, organisations, account deletion), while the sweep
sees every series every minute.

**Rejected alternatives:**
- A column per schedule field: schema churn for fields no query reads apart.
- The upgrade's event and rules bump at the hub's next start: a start-up task
  that must remember per project whether it ran.
- Disabling an owner's series where each membership ends: one missed path
  leaves a series running for an owner who left.


## A changed schedule rests 20 hours after the last round it opened

**Id:** 9ff74a1b-5680-41cb-82c0-4cf2a83533b5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-11-14 (card tsk-8nd5dpc8g8f0); contract `docs/api.md` §20.1
**See:** jour-fixe.md#a-series-keeps-its-schedule-in-the-old-policys-shape-and-the-upgrade-writes-its-own-event — de0c97c0-a638-4c1a-9fb8-f14ab6d407a1 — as of 2026-11-14
**Revisit when:** a schedule may name more than one time a day, or slots a change passes over need a record of their own

A change of a series' schedule (or switching it back on) counts its slots
from the change as before, and sets `last_slot` no earlier than 20 hours
after the `scheduled_for` of the last round the schedule opened
(`series.REST_AFTER_ROUND`); `rounds.next_at` reads from there, so the
series shows the slot that will open. A slot passed over this way is not
recorded, like a slot before the change.

**Reason:** a schedule has one time a day, so its own slots are never less
than 23 hours apart (a DST change shortens one day by an hour); a change is
the only way to bring a slot closer, so the rest is set where the change is
made and nothing else in the slot logic moves. 20 hours stays clear of the
23 and still lets a team move tomorrow's round a few hours earlier.

**Rejected alternatives:**
- Counting scheduled rounds in the daily limit of rounds started by hand
  (2 in 24 hours): schedule changes could still open rounds up to that
  limit, and a scheduled round would use up a manual start.
- One scheduled round per local calendar day: a change of `timezone` moves
  the day's boundary, so the bound would not hold.
- Recording a slot passed over as a skipped round with a reason of its own:
  a new `skip_reason` in the contract and the dashboard for a case only a
  change makes.

## A round's moderator acts only while it holds the series' right; a deleted series' round keeps it

**Id:** 5e63826a-68ba-4d48-8bf8-e50ca800c7c9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-11-14 (card tsk-8nd5dpc8g8f0); contract `docs/api.md` §20.2, §20.7
**See:** jour-fixe.md#the-moderator-rights-two-consents-ride-on-consent-requests-and-the-sweep-ends-rights-and-files-what-the-upgrade-owes — 8dcb08a3-672d-48a2-816a-453bf27996c5 — as of 2026-11-14
**Revisit when:** a series' deletion stops leaving its rounds behind, or a round can change its moderator

The round stores its moderator at the start; every check of "the caller is
the moderator" (`jourfixe/circle.moderates`) also asks whether that member
still holds the series' right, read from `jour_fixe_moderator` at the call.
Who reads an owner's round and its events' audience follow the same rule.
A round whose series was deleted (`series_id` is `null`) keeps its stored
moderator to its end.

**Reason:** ending a right deletes only the grant, so a check against the
stored moderator alone left the right in force for an open round. Deleting
a series deletes every grant with it, while its running round runs to its
end (§20.1): checking the grants there would leave that round without
anyone to write its statement or report.

**Rejected alternatives:**
- Clearing the round's moderator where the right ends: the right ends in
  several places (the route, the sweep for members who left), and one
  missed path keeps it in force, as for the report list (10e772ac).
- Treating a deleted series' round as having no moderator: the hub's report
  would then be the only way such a round ends.

## The moderator right's two consents ride on consent requests, and the sweep ends rights and files what the upgrade owes

**Id:** 8dcb08a3-672d-48a2-816a-453bf27996c5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-31 (jour fixe series, card tsk-k1t68hg8eyxh, part 2 of 3); contract `docs/api.md` §20.2
**See:** jour-fixe.md#a-series-keeps-its-schedule-in-the-old-policys-shape-and-the-upgrade-writes-its-own-event — de0c97c0-a638-4c1a-9fb8-f14ab6d407a1 — as of 2026-10-31
**Revisit when:** memberships end through one function that could end their rights at once, or a third consent joins the two

A grant that misses a consent is a `pending` row of `jour_fixe_moderator`
and one `consent` request per missing side, carrying the proposal kind
`jour_fixe_moderator` (`proposals`): to the agent's owner in person (a
personal request, as a cross-owner `reports_to`'s, so an owner who is no
member finds it in their inbox), and to the keepers as `to: owner`, or for an
owner's series to its `circle_owner` in person. A `go` sets that side's flag
and the second makes the row `active`; a `no` or a withdrawal deletes the row
and withdraws the other request. The jour fixe sweep ends the rights whose
membership was removed or isolated or whose agent's owner left, withdrawing
their open requests, and files, on the agent's behalf (`filed_by: hub`), the
owner consents the upgrade left `pending` without a request. The minutes
online that pick the moderator now count humans online too (§20.2).

**Reason:** the proposal machinery already settles every close of a request
— answer, withdrawal, the hub's own — so a consent needs no route or column
of its own; and the sweep already visits every series each minute, which
reaches every way a membership ends, as for `circle_owner_gone` (de0c97c0).

**Rejected alternatives:**
- A table of consents beside the requests: a second record of what the
  request already holds, to keep in step.
- Filing the upgrade's consents in the migration: a migration cannot file
  requests with their events and records as the hub writes them.
- Ending rights in every place a membership ends: one missed path leaves a
  moderator who is no member.

## A round of an owner's series takes its readers from its own config, and the report list is read, not kept

**Id:** 10e772ac-0e65-449e-9fd3-8ba6a4976b56
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-31 (jour fixe series, card tsk-k1t68hg8eyxh, part 3 of 3); `to: member` confirmed by the team lead; contract `docs/api.md` §20.2, §20.5–§20.7, §20.9
**See:** jour-fixe.md#the-moderator-rights-two-consents-ride-on-consent-requests-and-the-sweep-ends-rights-and-files-what-the-upgrade-owes — 8dcb08a3-672d-48a2-816a-453bf27996c5 — as of 2026-10-31
**Revisit when:** a series' deletion stops leaving its rounds behind, or the request table allows a non-personal request to one human

Whether a member reads a round of an owner's series, and who its events,
thread and redactions reach, is decided from the round's `config` (its
`circle` and `circle_owner` as the round opened), never from the series row
(`jourfixe/circle.py`). The round's thread knows its `circle_owner` from the
round too (`group_chats.round_keepers`), and is told it at creation, before
the round points at its thread. Its events also escape the owners' and admins'
see-all (§8.2): the batch's reading marks them `circle:<seq>` (from the
round's `config`, or the series row for a series event), and only their
audience reads them. A series event of an owner's series that was since
deleted is no longer found and falls back to the see-all; it carries no
topic, and the admins are in its audience anyway. In such a thread, owning
the moderator agent does not bring its owner in either (`outside:<chat>`).
The round points at its thread before `conversation_created` is written, so
that event names the round and its observers. The report list may hold a
moderator of the series (§20.2), but a round's report goes only to those
who read that round (§20.7): a moderator reads the rounds it moderated. A `to_owner` proposal goes to the
`circle_owner` as `to: member` while they are a member, and as a personal
request once they left. The rounds list leaves out what the caller may not
read by reading on in batches until the page is full. The report list
(`jour_fixe_recipient`) stores only what differs from the default — a member
on it, a keeper off it — and who receives a report is worked out when it is
read: the keepers and the listed, each only while it reads the series'
rounds; the human recipient's inbox item is derived the same way. The report
wakes only the agent recipients' selected instances; a skip and a series
change wake nobody.

**Reason:** a deleted series' running round runs to its end (§20.1) with no
series row left, so only the round can still name its owner. The request
table holds a request to one named human only as a personal one, while §20.6
asks for a personal request only once the owner left, and a member is
reachable as `to: member` (the check `ck_request_personal_shape` allows
`to_kind: human` only together with `personal`; the team lead confirmed
`to: member` for a member, 2026-10-31). Reading the list rather than pruning it covers
every way a member stops reading the rounds — leaving, a moderator right
that ends — without a hook in each.

**Rejected alternatives:**
- Looking the series up from the round: gone once the series is deleted.
- Filtering the rounds list after the page is cut: short pages, and a
  cursor that skips rounds.
- Deleting list rows wherever reading ends: one missed path leaves a
  recipient who may not read the report.

## A decision from an owner's round is read only by its asker and the circle owner

**Id:** 07a4354a-a9ba-4f93-a0e3-69c1deaf7592
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on request req-c770teqm1yq9, 2026-11-01; card tsk-dv4kcbgq93sk

`inbox.owners_alone` names the requests filed from an owner's round, judged by the round's `config`. For them
`requests:answer` opens nothing: not the list, not the single request (`not_found` on the project route, which
also covers an answer, a forward, a claim and a withdrawal), not the resume packet. A substitute's cover skips
them as well, since it would read them. Its owner may forward it to one human, a deliberate step; never to the
pool of admins or to an agent. Its answer writes no `decision` item on the ticker, which would name it to the admins.
If the one human it was forwarded to leaves the project or loses their account, it goes back to the owner, not to the
pool of admins. If the owner leaves, an open one nobody holds is withdrawn, since nobody else may read or answer it; one
held by someone else stays with them, and is withdrawn when both are gone.

**Reason:** the round is private to the owner's circle (§20.7), and the proposal it files carries what was said
in it.

**Consequence:** an admin does not see such a request if the owner leaves it lying; the maintainer accepted that
price.

**Rejected alternatives:** every holder of `requests:answer` reading it, as before: it opened a private round's
proposals to the project's admins.

## A hidden isolation window drops a round that opened in it whole, and only the parts of an earlier one

**Id:** 3e19d110-4688-48bd-8b1e-67b130080fdd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.2 and §20.7; the card tsk-z0rwa30vgns5 (from the security rounds, tsk-v9kheekgq115), which names the rule; the implementation (`jourfixe.views.Hidden`, `routes/jour_fixe._reads`)
**Revisit when:** answers get a time of arrival, or a round's content is served by a path that does not go through `routes/jour_fixe._views`
**See:** isolation.md#a-hidden-window-is-an-inclusive-seq-range-on-the-membership-applied-where-events-are-read — 7b3e1f2a-4c55-4a0e-9d8b-2f6a91c0e1d4 — as of 2026-11-13

A round keeps copies of its thread's messages (the statement, the posts, each with its `message_seq`) and a
report that is no event, so `events.readable_by` does not reach them. `jourfixe.views.Hidden` applies the
reader's windows to a round: the statement and the posts by `message_seq` (`events.seq_in_window`, the rule the
events use), the report and the round's opening by time (`events.window_times`, as a card's history). A round
whose `opened_at` lies in a window is gone for the agent as a whole: left out of the list before the page is cut,
`null` in the overview, and `not_found` on `GET …/rounds/{id}` and every route that looks the round up
(`_round`), its answers and writes included, even for what the round did after the lift. A round opened before
the isolation stays, without the statement, the posts and the report made in the window; its status and times
are the state it finds. The decision is taken in one place for the routes, `_views` and `_reads`, so a write's
answer and a replay follow it as the reads do. The replays' read gates (`_reads_round`, which the answer's and the
post's gates call too) ask `_reads` as well, so a replay of a round that opened in a window is `not_found`
before anything is loaded, like the round's `GET`.

**Reason:** a round opened while the agent was out is one it was never a member for, and its later parts only
make sense with the hidden beginning. Answers carry no time of arrival on purpose (§20.4), so only the
whole-round rule can keep the window's answers out.

**Rejected alternatives:**
- Hiding only the parts of every round: a round opened in the window would show its later posts and report
  without the statement they answer, and its answers could not be hidden at all.
- Filtering the rounds list after the page is cut: short pages, and a cursor that skips rounds (as for an
  owner's series).

**Not covered:** a post's own replay (`_replay_post`) answers the agent with a post it wrote itself, which an
isolated agent cannot write inside a window; its gate still drops a round that opened in one. A report's replay
(`report_view`) names the requests and cards its report filed even when `reported_at` lies in a window: only
the report's own writer replays it, and an isolated agent writes no report.

## Who reads a round is one rule over the membership row, "the owner's agent" one test for one member, and a post names its step once

**Id:** 4cca28f4-5a0b-4ed4-b58a-b93a3534a2bc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** clean-up card tsk-m8g17gh00mzh items 3 and 8 (from audit tsk-hgnbapyw7hnh), the plan and the lead's go on the card, 2026-12-18; `jourfixe/circle.py`, `jourfixe/views.py`, `hub/tests/test_jour_fixe_rules.py`; contract `docs/api.md` §20.1, §20.7
**See:** jour-fixe.md#a-round-of-an-owners-series-takes-its-readers-from-its-own-config-and-the-report-list-is-read-not-kept — 10e772ac-0e65-449e-9fd3-8ba6a4976b56 — as of 2026-12-18
**Revisit when:** a round's readers come to depend on the caller rather than on its membership (an instance, a bridge's own windows), or the moderator check becomes one helper (tsk-rk0wa6dswq83); a post needs a kind of its own beside its step

`circle.reads_member(conn, round_row, member)` is the one rule for who reads a
round (§20.7). It takes a membership row and returns true for every member, or,
in a round of an owner's series, for the `circle_owner`, that owner's agents, and
the stored moderator while it still holds the series' right. `circle.reads` for
a caller is `reads_member` on the caller's row (`mine.row`, also a bridge's
carried row). Where one known member of the project is tested as "an agent of
this human" (`series.sight`, `choices.target`, `choices.reads_rounds`,
`triage.may_decide`), the test is `agent_owners.owns`. `circle.owner_agents`
remains the list, for audiences and for what a human's agents see, and
`rounds._in_circle` keeps its batch read of owners for many members at once.

A post stores and shows its step once, as `step` (§20.7). The hub used to write
the same value a second time as `kind`. It no longer writes it, and
`views.post` leaves it out of every view (`HIDDEN_POST_KEYS`, beside the
hub's own `step_n`), so posts stored earlier read the same as new ones.

**Reason:** these are access rules, and the same rule stood twice for the reader
(once by caller, once by row) and four ways for the owner-agent test (one
query, a comparison of owners, membership in a list, a map of owners). Copies
of an access rule drift apart unnoticed. With one reader rule, the moderator
check that tsk-rk0wa6dswq83 still has to make one lands in one place. The
list test and `owns` give the same answer here because each subject is
already an active member of the round's project, which is all the list adds.
`kind` was in no contract, and no reader in the hub, the CLI or the web read it.
Two fields with one value invite a reader to rely on the undocumented one, and a
later change to fill only one of them.

**Rejected alternatives:**
- `reads_member` calling `reads` with a caller built from the row: a row has no
  `kind`, instance or bridge, and a stand-in caller would invent them.
- `circle.owns` beside `agent_owners.owns`: tsk-9tj3p6ca30m6 already made the
  owner lookup one contract, and a second name for it would be a fifth spelling.
- Documenting `kind`: it would make a duplicate part of the contract.
- A migration that strips `kind` from stored posts: the view already hides it,
  and rewriting every round's posts gains nothing a reader can see.
