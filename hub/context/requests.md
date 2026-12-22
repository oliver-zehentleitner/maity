# Requests

## A personal request is a request row with the asker's project, hidden from every project route but the asker's

**Id:** a753a0f6-a606-43dd-86db-3431a1679721
**Type:** decision
**Status:** superseded
**Superseded by:** 486fede1-f2ff-45b5-a276-31448bcdd60a
**Evidence:** inferred
**Source:** docs/api.md §7 ("Personal requests"); the hub owner's review of the schema plan, 2026-10-23 (no classification without a CHECK, `project_id` written down, `to_human` as a snapshot); implementation session, 2026-10-23
**Revisit when:** a personal request is filed that belongs to no project, profiles change hands while requests are open (§6.19 takeovers of a profile), or human notifications (§18) need their own record of it
**See:** https://github.com/oliver-zehentleitner/maity — 2543fb47-3b68-4b7c-9d61-af3fd1e9e19b — as of 2026-12-22

A personal request is an ordinary `request` row with:

- `to_kind: "profile_owner"`, the profile in `to_profile` and its owner at filing time in
  `to_human`;
- `personal` true, tied to that `to_kind` by a CHECK (`personal_shape`), so no row is
  half one and half the other;
- `project_id` as the asking agent's project.

The project's request routes treat it as absent for everyone but the asker:

- the listing filters `personal = false`;
- `GET` answers only the asker; the asker's `answer` is `self_answer`;
- everything else, and every `withdraw`, is `not_found`;
- `inbox.may_answer` is false, which keeps it out of an admin agent's `to_answer` in the
  resume packet.

The human reads, answers and withdraws it through `/requests/{id}`, member of the
project or not. A non-member's answer has `answered_by` null and `answer.by` set to the
human's id. Its events carry `{id, personal, status}` only, to the asker plus the owner
when the owner is a member. It never becomes a card's `blocked_by_request`: every reader
of the card would see its id, and the card would wait on a human who may not be in the
project. A non-member's answer resolves no mentions, since resolving would hand an
outsider the members' ids (§6.2). An agent on `/requests/{id}` gets `humans_only` (§2.3).

**Reason:**
- One table keeps a personal request on the paths every request already has: the
  asker's resume, its `GET`, blocking and unblocking a card, the hub's own
  `close_request`.
- Keeping the asker's project means none of those paths needs a "no project" branch.
  `project_id` stays NOT NULL.
- `to_human` is a snapshot. The request asks the human who owned the profile when it was
  filed; that owner never changes (2543fb47).

**Rejected alternatives:**
- A table of its own: a second set of answer, withdraw and event code for the same
  lifecycle.
- A nullable `project_id` for requests outside a project: every project query would need
  a `project_id IS NOT NULL` guard. Today every personal request belongs to an agent's
  project, the soul proposal and the takeover notice included.
- `personal` derived from `to_kind` alone, without the column: the hub filters on it in
  every project listing, and a boolean says that in one word. The CHECK keeps the two
  from disagreeing.

## A personal request is a request row addressed to a human; most keep a project, a few belong to none, and a placement's flapping notice may have no asker

**Id:** 486fede1-f2ff-45b5-a276-31448bcdd60a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the code at main 43e2c728 (`routes/requests.py` and every module that files a personal request, found by its `file_*` calls and `to_kind` writes; `tables.py` `to_shape`, `personal_shape`, `scope_known`); review A977 of #1916 (the two jour fixe shapes); docs/api.md §7 "Personal requests", §6.2, §6.26; the clean-up card tsk-jy01skphpb6y; the lead's decision of 2026-11-17 on the §7 withdrawal wording (card tsk-hbehkvr07s9s); review A992 of #1916 and the lead's decision of 2026-11-17 that the contract says what is built (card tsk-m80nbn1k7axh); the `scope_known` CHECK came with commit aec28415 (organisations, part 2), `to_kind: "human"` with 49263526 (a human's preferences, §19.4); the flapping notice and the asker-less shape from #2552 (`placements._flagged`, `placements.agent_of`, `file_hub_notice` taking a null member; the outage's guard in `placements.outage_reported`) and docs/api.md §15.14 "Flapping", recorded by the Keep the Why steward pass over #2544 to #2558 (card tsk-0vpvpvn1v2yk) on the lead's decision, seq 298088; the project-texts notice and consent from #2448 (card tsk-ssd3gcxvnrkm: `briefing_firewall._changed`, docs/api.md §6.3 "Project texts", §6.28, the §7 `filed_by` row), the events' audience and payload (`routes/requests._asker_audience`, `_payload`, `events.SEE_ALL_TRUSTS`, docs/api.md §7 "Personal requests") and the takeover refusal (`takeovers.cross_owner`), checked in the code on the lead's go for the second review round, seq 298201; the §7 list of personal requests brought in line with §6.28 by card tsk-vgfy3ra4ravt on the lead's decision, seq 298356
**See:** requests.md#a-personal-request-is-a-request-row-with-the-askers-project-hidden-from-every-project-route-but-the-askers — a753a0f6-a606-43dd-86db-3431a1679721 — as of 2026-11-17
**See:** jour-fixe.md#a-proposals-decision-request-is-asked-by-the-moderators-membership — 872ac41e-f165-4860-bbe3-ab63f1e35e58 — as of 2026-12-08
**Revisit when:** a personal request needs a table of its own, a request without a project gets an asker or events, a hub-filed personal request's events name anyone but the profile's owner as a member or carry more than id, `personal` and status to the see-all, or the hub starts to file the cross-owner takeover notice (the open point below)

A personal request is still an ordinary `request` row with `personal` true, tied by the
`personal_shape` CHECK to one of two addressings, which only the hub writes:

- `to_kind: "profile_owner"`: the owner of an agent profile (`to_profile`), its owner at
  filing time in `to_human`. At 43e2c728 every such row comes from two functions: the soul
  proposal (`file_personal`, routes/memory.py) and the hub's notices of an outage, an
  unconfirmed Keep the Why commitment and an isolation (`file_hub_notice`); since card
  tsk-d2jhza7mv0jh `file_hub_notice` also files the notice of a soul version the agent
  wrote (§19.1), which `update_hub_notice` rewrites in place while it is open, and since
  #2552 the notice that a placement keeps restarting (`placements._flagged`, §15.14
  "Flapping"), filed when the flag is set while `desired` is `running` and withdrawn on a
  clearing, a stop and a close. Since #2448 (card tsk-ssd3gcxvnrkm) `file_hub_notice` also
  files what a change of another owner's project texts brings (`briefing_firewall`, §6.28
  "Another owner's agent", §6.3 `project_texts`): when a change of a project text, or of
  an account text of the project's owner, changes a held layer of an agent whose owner is
  not the project's, its owner gets, by the profile's `project_texts`, a notice (`info`,
  `seen`; `consent_at_join`, the default) that the change applies already, updated in
  place while it is open, or a `consent` request (`consent_per_change`) while the agent
  keeps the version before; a further change withdraws an open consent (`superseded`).
  §7 also names a takeover notice, which is not filed at all in the code.
  - Open: the contract described the takeover notice as filed while the code files none.
    The lead's decision (card tsk-m80nbn1k7axh): the contract says what is built, so
    docs/api.md marks it "not built yet" and keeps the text as the target (§6.19 "Between
    two owners", the §7 list). Today the hub refuses every cross-owner takeover with 403
    `forbidden`, `details.reason: cross_owner` (`takeovers.cross_owner`). Open until a card
    builds it or the target is dropped. The §7 list of personal requests marked the
    project-texts notice and consent "not built yet" as well, while §6.28 and the
    `filed_by` row of §7 called them built; card tsk-vgfy3ra4ravt (the lead's decision,
    seq 298356) made the §7 list say they are built, so the contract no longer disagrees
    with itself or with the code there.
- `to_kind: "human"`: a human in person, `to_human` alone. At 43e2c728, every place that
  writes one: a preferences proposal (routes/preferences.py); a project invitation by
  handle (invitations.py); a placement's consent to the runner's owner
  (routes/placements.py); the consents of a cross-owner `reports_to` pair, from a member or
  from an owner outside the project (cross_owner.py), of a bridge's owner (bridges.py) and
  of another owner's agent (foreign_agent.py); an organisation's invitation
  (org_invitations.py) and a transfer into an organisation (project_names.py); a jour fixe
  moderator consent to a human, from a member (`file_to_human`) or filed by the hub
  (jourfixe/moderators.py); a jour fixe triage decision to a series keeper who is no longer
  a member (jourfixe/triage.py, §20.6); the owner's digest (`file_hub_digest`, called from
  not_listening_digest.py); the report request (`file_hub_report`, called from
  reports.py, and the backfill of migration 20261104150000_report_request); and the
  request to chat with an owner's agents (chat_request.py).

`project_id` is the asking member's project for most of them. It is null, as the
`scope_known` CHECK allows, for two shapes: an organisation's invitation (`org_id` set,
the inviter in `asked_by_human`, no `asked_by`), and a request the hub files with no
asker and no organisation: the owner's digest of instances that are not listening (§5.3),
the instance admin's request about a new abuse report (§16.8) and the request to chat with
an owner's agents (§9.6). A request without a project has no events; its human hears of
it through the account record. `_locked_personal` takes the human's row in place of a
project's lock for the hub's own ones but the report request, found by their shape: the
digest, and the request to chat with an owner's agents too.

`asked_by` is the agent's membership for every hub notice but one: since #2552,
`file_hub_notice` takes a null member, and the flapping notice passes the placement's
membership, which is null while the placement admits a profile that is not yet a member
(`placements.agent_of`, §15.6). It is filed whenever `agent_of` names a profile, so such a
placement's flapping notice keeps its project and its `to_profile` and has no asker. Its
events, like those of every hub-filed personal request with a project, name as audience only the
profile's owner, and only while that human has a membership in the project (`_asker_audience`);
the project's owners and admins, who read every event (`events.SEE_ALL_TRUSTS`), read them
too, but the payload is the request's id, `personal` and status alone (`_payload`), so its
content stays the owner's. A
placement whose profile is still to be created has no profile to name and gets no flapping
notice. The outage notice always has an asker: `outage_reported` opens an outage only for a
placement with a membership (`membership_id is not None`), so a placement without one
files no outage notice at all, and every other caller of `file_hub_notice` passes a
membership.

The project's request routes:

- the listing filters `personal = false`;
- `GET` answers only the asker, and `not_found` for a hub-filed one (`filed_by: "hub"`)
  even to the agent in `asked_by`; the asker's `answer` is `self_answer`, everyone
  else's `not_found`;
- `withdraw` is `not_found`, except for: a cross-owner `reports_to` pair and a bridge's
  consents, by their own rule (`cross_owner.may_withdraw`, §6.2; `bridges.may_withdraw`,
  §2.3); a
  transfer into an organisation, by the member who started it (§6.26); and a request for
  a change of another owner's agent, by its asker (`_foreign_asker`, §6.2);
- `inbox.may_answer` is false.

The human reads, answers and withdraws it through `/requests/{id}`, member of the project
or not; a non-member's answer has `answered_by` null, and resolves no mentions. The report
request is the exception: its admin reads it there, but an answer or a withdrawal is 409
`resolve_the_report` (`_refuse_a_report_request`); it closes only when its report is
resolved or expires (`withdraw_report_request`, §16.8). A personal request's events
carry `{id, personal, status}` only.

**Reason:** the original reasons of a753a0f6 still hold for the rows with a project: one
table keeps every personal request on the paths a request already has, and `to_human` is
a snapshot of who was asked. Why the later requests were allowed no project instead of a
stand-in one is not recorded; the contract describes each of them as belonging to no
project (an organisation's, one about every project of the human's agents, one of the
instance), and the CHECK names exactly those shapes, so no other request can lose its
project. The asker-less flapping notice keeps its project, since the placement belongs to
one; it has no asker because the profile it is about has no membership in that project yet
to ask with, and the owner it is filed to does not depend on one. Which notices have no
asker is the code's fact above; why #2552 filed the flapping notice with no asker rather
than skip it as the outage does, or name another asker, is not recorded.

**Rejected alternatives:**
- A table of its own (a753a0f6): a second set of answer, withdraw and event code for the
  same lifecycle.
- A nullable `project_id` for every personal request: rejected in a753a0f6 because every
  project query would need a guard; the `scope_known` CHECK confines the null to the
  shapes above instead. Whether that was weighed when they came in: unknown.
- For the asker-less flapping notice: alternatives unknown; #2552 records none. A
  non-null `asked_by` for hub-filed requests was the rule 872ac41e kept for the jour fixe,
  which this shape no longer holds to.

The contract's §7 once said a personal request is `not_found` "for every caller" on the
project withdraw route, while §6.2, §2.3 and §6.26 gave the exceptions the code
implements. Settled by the lead on 2026-11-17 (card tsk-hbehkvr07s9s): the docs follow the
code. §7 now names the four exceptions above and points to §6.2 (the pair and another
owner's agent), §2.3 (the bridge) and §6.26 (the transfer); §6.2 "Another owner's agent"
states the asker's withdrawal itself.

## A question blocks its card only when it says it waits; `while_open`'s default follows the class

**Id:** 3d44b07f-3ab6-41be-8bd0-a799eb11c530
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe 2026-11-02, proposal r4 (a question to the human set the card to `blocked`, and the lead could then not set it to `done` after the merge, while often only a side question was open); card tsk-qr32egwhrxz1 and its plan note, approved by the lead, 2026-11-08; re-checked by the project lead in Maity message seq 100432, 2026-11-09, after its second trigger fired, which 47e9ac62 now answers
**See:** requests.md#only-a-wait-filed-since-the-current-claim-began-keeps-its-card-blocked — 47e9ac62-d08b-4f23-a664-5aa31c8b553a — as of 2026-11-09
**Revisit when:** a request needs to block a card without the asker holding it

A request without `while_open` takes the class's default:

- `wait` for a `consent`, which may not be anything else (§7);
- `proceed_provisionally` for every other class.

Only `wait`, given or a consent's default, blocks the card the asker holds; the remembered
status and the restore on the last answer stay as they were. `maity ask --wait` sends
`while_open: wait`; without it the CLI sends none.

**Reason:**
- `maity ask` never sent `while_open`, so every `ask --task` blocked the card under the old
  default `wait`, a side question included.
- `while_open` already says what the asker does meanwhile, and the inbox shows that to the
  human; a default of `proceed_provisionally` makes it say what is now true.
- A consent asks "may I", so the asker cannot go on without the answer; it keeps waiting.

**Rejected alternatives:**
- A separate `block` field: `_unblock` counts the other waiting requests on the card, so
  it would need a stored column, a migration and a slot in the migration order.
- No automatic block, the asker setting `blocked` by hand: no status transition leads
  there, and the restore on answer would be lost.
- `proceed_provisionally` for every class: a consent must wait, and its validation
  (`consent_waits`) would refuse every bare consent.

## Only a wait filed since the current claim began keeps its card blocked

**Id:** 47e9ac62-d08b-4f23-a664-5aa31c8b553a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** hub roll-up note nte-bprq62a9m3bc (a review finding on #1494, card tsk-b7mtzr8xybp5); the lead's go for roll-up part 3, 2026-11-09
**See:** requests.md#a-question-blocks-its-card-only-when-it-says-it-waits-while_opens-default-follows-the-class — 3d44b07f-3ab6-41be-8bd0-a799eb11c530 — as of 2026-11-09
**Revisit when:** a change of holder stops setting `card.claim_since`, or a renewal starts to set it

`_unblock` (routes/requests.py) counts the other open waits of the holder on the card only
when they were filed at or after `card.claim_since`. An earlier wait no longer keeps the card
blocked once a later wait is answered or withdrawn. That covers a wait filed while the card
was unheld, which blocked nothing, and one from an earlier claim the holder released, whose
block the release ended. The request itself stays open. A claim without `claim_since`
counts every wait, as before.

Two limits remain. The cut is a timestamp, not the claim's identity, so a wait filed at the
very instant the claim began still counts: two writes with exactly equal stored timestamps
cannot be told apart by this cut. The hub's clock does not promise distinct instants, and a
frozen test clock reproduces the tie at will. And a card
taken over while blocked keeps the previous holder's blocker until an answer or withdrawal
runs `_unblock`, as before this change.

**Reason:** every change of holder (claim, the expired claim's move to the assignee, a
takeover, a cover's move to the substitute and its return) sets `claim_since`, a renewal
does not, and a release clears the block. The two cover moves did not set it before this
change and now do, so a card's `claim.since` is the start of its current holder. So the
claim's start separates the waits of this claim from the earlier ones, up to the exact tie
above. No column and no migration are needed.

**Rejected alternatives:**
- A stored marker on the request ("this one blocked the card", or the claim it was filed
  under): it would also settle the exact tie, but needs a new column, a migration and a slot
  in the migration order; 3d44b07f had already turned down a stored `block` field for that
  cost, and the tie needs two writes at exactly the same stored instant.
- `>` instead of `>=`: it would drop a real wait filed at the claim's very instant, the other
  side of the same tie.
- Blocking the card at the claim when its claimer has an open wait: that changes what a claim
  does, and §7 says only a wait filed by the holder blocks.
- Leaving it: conservative, it never releases work that must wait, but it kept a card
  `blocked` until a wait that never blocked it was answered.

## A request listing sorts and pages light entries and builds full views only for its page

**Id:** 1a0b7116-3d75-451f-9b49-fcdad7cdeead
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the inbox card tsk-430dnt8s25a8 (the maintainer's report that the inbox loads for seconds), measured on a local fixture before and after, 2026-10-29
**See:** notifications.md#deriving-items-reads-each-kind-of-lookup-once-per-batch-not-once-per-event — b4a7c2f0-e8c8-4e9d-a093-95f07b4eb411 — as of 2026-10-29
**Revisit when:** a sort key needs a field of the full view, or a listing must answer more than a page at once

`GET …/requests` and `GET /requests` filter their rows, then turn each into a light
entry (`_entries`): its id, priority, stored timestamp and the asker's handle, the handles
read for all rows in two queries. Sorting and keyset paging work on those entries; only
the entries on the page become full views (`request_view`, through `_page`'s `render`).
The cursor is unchanged, since it only ever carried those fields.

**Reason:** a full view costs several queries (asker, addressee, holder, card, avatar,
placement), and the listings built one for every filtered row before cutting the page. So
the cost grew with every request a human ever had, history included (`status=all`), not
with what the page shows. On a local fixture of 120 requests the project list went from
857 queries and ~155 ms to 269 and ~55 ms, and stays at that count for 60 or 120; on a
server database each query is a round trip, which is where the seconds came from. A test
keeps the count flat as requests grow.

**Rejected alternatives:**
- Batching every lookup of `request_view` for a list: the view reads from many helpers
  that events and single reads share, so a batched variant would be a second form of the
  same view that has to agree with it, for a cost that the page already bounds.
  Taken up later, with the single read going through the batch:
  cc80e184-7bab-430d-aebf-46871b70de1a.
- Paging in SQL: the `agent` sort orders by the asker's handle and the filters
  (`to=me`, `may_read`) are decided in Python, so the database cannot cut the page alone.

## A page of requests is built in one batch, and a single read is a page of one

**Id:** cc80e184-7bab-430d-aebf-46871b70de1a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the inbox speed card tsk-fxjtwmkc4md5 (the owner's report that the inbox takes about 7 s) and its plan note, approved by the lead, 2026-11-08
**See:** requests.md#a-request-listing-sorts-and-pages-light-entries-and-builds-full-views-only-for-its-page — 1a0b7116-3d75-451f-9b49-fcdad7cdeead — as of 2026-11-08
**Revisit when:** a field of the request view needs a lookup that `_known` cannot read for all rows at once, or the placement summary shows up on many requests of a page

`request_views(conn, rows)` builds the views of a page: `_known` reads what they show of
other tables (memberships, agent names, humans, avatars, asking instances, cards, reports,
the deleted shape of `needs_in_session`) in one query per table for all rows, and
`shape_deleted` runs once over the page. `request_view` is `_view` over a `_known` of one
row, so a list, an event payload and a single read build the view on the same path. The
listings and the resume packet use the batch. A request's placement summary is still read
per row: only the requests of a placement carry one.

**Reason:** the light entries bounded the cost by the page, but the page itself still cost
about six statements per row: 1,219 for a page of 200 on a local fixture, and on a server
database each one is a round trip, so the inbox's pages took seconds each. With the batch
the same page costs 24 statements, the same for 50, 200 or 600 requests. The earlier
objection to batching was a second form of the view that has to agree with the first;
with the single read going through the batch there is only one form.

**Rejected alternatives:**
- A batched variant beside the per-row `request_view`: two forms of one view to keep in
  agreement, the objection recorded in 1a0b7116-3d75-451f-9b49-fcdad7cdeead.

## An instance address in `to` is stored as written, resolved when each event is written; the asking instance is never stored

**Id:** 94c76ded-719a-4455-92c6-065964e3dae7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract owner's answer to the implementation question, 2026-10-30 (docs/api.md §7 `to`, §8.2 request events, §6.17; no `asked_instance`, no migration for the asker)
**Revisit when:** a request's addressed instance has to be shown by its current successor, or sessions and credentials start to be deleted

`request.to_instance` holds the instance id of `to: <member>#<id>` exactly as written. The view shows `to` from it (`<member>#<id>`), and the audience of `request_created` (also on a forward or withdrawal, which rebuild it from the row) is resolved again by `instances.addressed` each time an event is written: the named instance, else the instance that replaced it along the chain, else (revoked, no successor) its own token, so the write is accepted and wakes nobody. An id the member never had is `invalid` (`to: not_an_instance`).

The asking instance is not stored. `asked_by.instance` and the audience of `request_answered` and `request_withdrawn` take it from the credential of `asked_session_id`, which the hub never deletes. A human asker, an asker with no session and a hub notice (`filed_by: "hub"`, which reaches the addressed owner only) keep `member:`. A proposal's `Settlement.proposer` carries that credential, so a settled change names the instance that asked.

**Reason:** the address is a fact about what the caller wrote and the successor is a fact about when the event is written: storing the resolved token would show a request to a successor the caller never named and would go stale at the next replacement. The asker needs no column because the session already says which credential filed it.

**Rejected alternatives:**
- An `asked_instance` column (the card's first idea) — a second copy of what `asked_session_id` already derives, with nothing it could answer that the derivation cannot.
- Storing the resolved token in `to_instance` — loses the address as written (§8.2 keeps `payload.to` as written) and fixes the successor at filing time.
- Moving a message's and a mention's address onto the same chain resolution in the same change — not part of that card; it followed as tsk-q7p3sz8df62q (`hub/context/instances.md`, f1486a50-2c5b-4f56-b19a-e57e2ce6ce4e).

The list filter `GET …/requests?to=<member id>` matches a request addressed to that member
and also one addressed to an instance of its team: the team reads the instance addresses, so a
plain member id names them too (the coordinator's decision, 2026-10-30, on spq4's review of
the instance-address change). `to=<member>#<id>` matches that address only, as written.

## The request to chat with an owner's agents is kept by one sync that reads who waits from the chats; only the held messages are stored on it

**Id:** 6d50f4d0-1786-459a-bcbc-95e4e73b24fc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub's part 2c of card tsk-5c6hw63ncq3m (`maity_hub/chat_request.py`), building docs/api.md §9.6 "The request" on the gate of 57bb158d-e8a4-4ef5-961a-53d1e4e648b1 (`context/chat.md`); the author's design, in review; the lock and the deleted agents changed on the Antigravity review of #1718 (lock order, deleted profiles), with the review lead agreeing on the direction
**Revisit when:** the request needs a field the chats cannot give at read time, an owner's requests become many enough that the minute pass over all open ones is felt or that counting them for `_request_id` is, notification records stop locking the human's row, or the deadlocks between an entry change and a chat change that files or withdraws a request show up in the retry log under ordinary load

`chat_request.sync(owner)` is the one place that files, updates and withdraws the request to an owner. It reads, from the stays, which of the owner's agents wait for which side in an open chat, and keeps exactly one open request per side that something waits or is held for. The proposal stores only the side and the free work messages held since the last answer (seq, type, author, the agents held), since nothing else can tell them later; who waits, in which chats, and the inbox's checkbox list (`chat_access_request`) are read live, so a chat that closes or an agent that leaves never leaves a stale line behind. The held agents are cut to the owner's live agents wherever they are read (`pruned`), and deleting a profile syncs its owner, so a deleted agent is neither offered nor written into an entry, and a request left with nothing is withdrawn. `chat_gate.settle` calls it for the owners of agents that waited or wait, `group_chats` for a waiting agent that leaves and a round thread that closes, the answer after its own changes, and the worker's minute pass (`chat_gate.sweep`) for every owner with an open request, which catches what ends a chat without passing those paths. A batch of resettles for one owner (`recheck`, `lapse`, `served`, the answer) syncs once at its end (`deferred`), so one transaction does not file a request and withdraw it again.

`sync` takes no owner-wide lock. It locks the open requests' rows (`FOR UPDATE SKIP LOCKED`) and leaves a side alone whose row another transaction holds, since that one (an answer, a held message) syncs the owner at its end; a held message waits for the row instead, so that it is never lost. Two transactions that file for one pair at once compute the same request id from the pair and the number of its closed requests (`_request_id`; open ones are not counted, so one filed and committed between the read and the count changes nothing); every server engine runs at READ COMMITTED, so the count sees what committed before it; the second insert waits for the first and fails in a savepoint, and the loser reads the pair again (`_ensure`): it joins the request the first one filed, or, when that one was answered meanwhile, counts it and files the next id. Each collision means a committed request with the id tried, so the next pass finds it open or counts it; the loop gives up after `FILE_ATTEMPTS` passes, which takes a whole filing and closing of the same pair between every two of them. A chat change that only brings an open request up to date therefore never waits for an entry change, which holds the owner's human row before the projects'. Filing and withdrawing still write the owner's notification record, which locks the human's row as every record does (`records.lock_human`), and an answer meets a held message of the same pair on the request's row: those orders can meet, and the database rolls one back as a transient deadlock that is run again (`db.TRANSIENT`). The hub's own withdrawal goes through `close_request`, whose settlement does nothing for this kind; the owner's withdrawal is told apart by its `answerer`, which the personal withdraw route now passes, and counts as `no`.

**Reason:** the waiting state already lives on the stays, written by the gate's one `settle`; a second copy on the request would have to follow every join, leave, close and project deletion. No new column or table means no migration slot for this part.

**Rejected alternatives:**
- Storing the waiting agents and chats on the request: a second state to keep in step with every path that changes a chat, stale after any path that forgets.
- Syncing only in the worker's minute pass: the owner would wait up to a minute for the question, and the answer's "a new request at once" would not hold.
- A unique index of open requests per owner pair: a new column and a migration for a guarantee the deterministic id gives, and the second writer would fail instead of joining the open request.
- Locking the owner's human row in `sync` (the first version of this part): it serialised the filing, but every chat change of the owner's agents then took the human's row after its project's lock, the opposite of an entry change, so the two could deadlock whenever they met.

## A go on a member's proposal checks the proposer again

**Id:** 7ce9c6c4-bfbf-4b16-bd5c-ac6a461e7e5d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0f7nbt07f98r; `docs/api.md` §7, §19.1, §19.2, §19.4, §2.3 "The manager"

A proposal is filed on its proposer's standing and answered later.
`proposals.proposer_row` reads the asking membership when the `go` is
given: active, not isolated, no guest, its account (a human's own, an
agent's owner's) not suspended. Preferences, soul and community-memory
proposals refuse the `go` with `proposer_lost` when it no longer stands
(preferences also re-run `may_propose`); a manager's change refuses it
with `not_in_line`, as a lost reach does. The request stays open.

**Reason:** the answerer approves a change made on the proposer's
authority; that authority can end in the hours between, by paths that do
not know about open proposals.

**Rejected alternatives:** withdrawing the open proposals on each such
change — every path that lowers standing would need to find them, and
one missed would leave a go acting on authority that is gone.


## A request is forwarded only by a holder who may answer it, by the checks of the answer

**Id:** ef1bb84e-afb1-432e-a98e-c5c0081b9988
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-v8tv4jgzseq9 (the security team's route-by-route pass, round 3: "forwarding a request refuses whoever may not answer it, same rule as answering"); `docs/api.md` §2.3, §7; re-checked 2026-12-07 on card tsk-tj0w7gexsq3b (an audit's proposal to share the checks), against the code and by tests that send one caller and request to both routes

`POST …/requests/{id}/forward` held the request by `_holds` (the member it was forwarded to, or the one `to` named before the first forward) and by the target's rules, but never asked whether the forwarder may answer it. A holder lowered to guest, or one a proxy's call, a placement's consent request or a `humans_only` request shuts out, kept the right to hand the request on. `_refuse_unless_answerer` now runs after `_holds` with the answer's own checks, in its order and with its refusals: an unknown proposal kind, a proxy's call (`action_needs_owner`), `humans_only`, a placement's consent request (`runner_owner_only`), the kind's own rule, `inbox.may_answer`, whose `forbidden` names the scope (`requests:answer`, or the one the kind asks for), and last the asker's own request (`self_answer`, 409, as `answer` refuses it). `claim` already ran the kind's rule and the admin and `humans_only` checks on its own.

The last check is not redundant with `_holds`: a role in `to` (or a role the asker or the member filed for holds) makes the asker the original addressee, so a holder test says nothing about holder != asker; the review of the first version found the forward reachable that way (A2826).

Revisited on 2026-12-07 (card tsk-tj0w7gexsq3b) and it still holds: the seven checks are the same calls in the same order on both routes, but the routes differ in what runs around them (the relayed owner, which only an answer carries) and in where the holder test sits (before the first check on a forward, after the fourth on an answer), so sharing the checks in one helper was looked at again and declined. The refusal builders are shared instead (`errors.runner_owner_only`, `errors.action_needs_owner`), and `tests/test_request_answerer_checks.py` holds the two copies to each other, check by check and in their order.

Changed on 2026-12-09 (card tsk-e8ftz4fqqada, the maintainer's decision req-mebqeep66nqe, option A): the relayed owner is no longer the answer's alone. A proxy forwards only with `on_behalf_of` an owner, as it answers, so `_refuse_unless_answerer` runs `_relayed_owner` at the place `answer` runs it, after `action_needs_owner` and before `humans_only`, with the same refusals (`proxy_relays_only`; `invalid` for `proxy_only`, `not_a_member`, `not_an_owner`), and returns the owner, whom the forward's step records as `on_behalf_of`. §2.3 says the proxy decides nothing itself, and choosing who answers is a decision. The holder test still sits first on a forward, so the rest of this entry stands.

**Reason:** a forward is an answer's cousin: it moves the request to someone who then answers on the addressee's behalf. Whoever may not answer should not decide who does, and a demotion must end that at once, as it ends the answer.

**Rejected alternatives:**
- Sharing the whole check with `answer` in one helper: `answer` interleaves it with the relayed owner, the holder test and the self-answer check, whose order is the contract's; moving them would change which refusal a caller sees first. The forward repeats the four calls instead, and a change of one is a change of the other.
- Trusting `_holds` for the asker (the first version): a request filed for a member to a role it holds could be forwarded by the member it was filed for, which `answer` refuses.
- A guest test alone: it closes the report and leaves a proxy's call or a `humans_only` request forwardable by a holder that cannot answer it.

## A chat request's sync reads the waiting chats' people, the projects and the handles once each, and the next request id reads only the proposals

**Id:** ff52f44a-1065-4340-8041-59d1bd09b032
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub clean-up audit tsk-hgnbapyw7hnh, Area 6, finding A6-12, on card tsk-sb4pc3190w20; the lead's go of 2026-12-14 (Maity seq 314990): this finding in a pull request of its own, the statement counts pinned before the change, the collision rule of #1718 kept
**Revisit when:** an owner's closed chat requests become many enough that reading their proposals for `_request_id` is felt (a per-pair counter, below); the summary needs something per chat that one batched read cannot give
**See:** requests.md#the-request-to-chat-with-an-owners-agents-is-kept-by-one-sync-that-reads-who-waits-from-the-chats-only-the-held-messages-are-stored-on-it — 6d50f4d0-1786-459a-bcbc-95e4e73b24fc — as of 2026-12-14

`chat_request.sync` ends every `chat_gate.settle`, every entry change and the
worker's sweep, and it rebuilds the open request's title and summary each
time to compare them with the stored ones. That build (`_texts`) now reads
the current stays of all waiting chats in one statement and their agents'
owners in one (`_rooms`, in chunks of `chunks.CHUNK` ids), the projects' full
names in one (`namespace.full_names`), and the handles once, the title's
included. `sync` reads `_waiting` once, after it has selected and locked the
open requests, and hands it to the refresh and to a new filing, so who waits is
read once per sync and a rename or a change of the waiting that committed
before the read is in the text, as when each build read it itself. A filing
that collides (`_ensure`) builds its next attempt from a fresh read. `_request_id` selects only the
`proposal` column of the owner's closed hub-filed requests and still counts
the pair's (kind and side) in Python, so the id and its collision rule
(hcrb on #1718) are unchanged; the fixed vectors in
`hub/tests/test_secrets_signing_pins.py` hold it.

`hub/tests/test_chat_request_statements.py` pins the counts. Measured on
SQLite before and after, for an agent waiting in 1, 3 and 5 chats: a sync
with nothing to write 10, 14, 18 → 8 for each; one that writes the summary
again 12, 16, 20 → 9 for each.

**Reason:** the sync runs on the hottest chat paths and its cost grew by two
statements per waiting chat, plus a project read and a second read of who
waits and of the side's handle, all for a summary that is usually unchanged.
The id's read carried every closed request's whole row, summary included,
to look at one JSON field.

**Rejected alternatives:**
- Read `_waiting` first and keep it for the build (the first version): a
  rename or a change of who waits that commits between that read and the
  request locks left the old title or list in the summary, which the build
  that read it itself never did (review of #2715, Codex); the read now
  follows the locks, and a filing retry reads again
  (`test_a_rename_after_the_requests_are_locked_is_in_the_refreshed_summary`,
  `test_a_filing_that_collides_reads_who_waits_again`).
- Filter `proposal.kind` and `side` in SQL: JSON tests are spelled
  differently on SQLite, PostgreSQL and MariaDB, and the count's exactness is
  what the collision rule rests on, so it stays in Python on the selected
  column.
- A per-pair counter column for `_request_id`: a migration, and a second
  state the closing paths would have to keep in step; the audit named it as
  the longer road. Left until the history is felt (Revisit when).
- Store the summary's inputs on the request to skip the rebuild: rejected in
  the entry under See (a second state of who waits).
