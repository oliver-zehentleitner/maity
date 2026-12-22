# Events

## The long-poll waits on an asyncio event, never on the database

**Id:** 6310ef59-6010-4fa5-95d5-30f20bc00117
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of the hub skeleton, 2026-10-21 (to be recorded before the first long-poll); implementation session, 2026-10-21 (the events slice)
**See:** https://github.com/oliver-zehentleitner/maity — 3dacd29b-bd09-4757-80bb-7f3cfbd9af91 — as of 2026-10-21
**Revisit when:** a second replica runs, or waiting sessions outnumber what one process can hold

`GET …/events?wait=N` is an `async def` endpoint. It reads in the thread
pool, holds no database connection while it waits, and waits on an
`asyncio.Event` of its own in the event loop. `events.transaction()`
announces every committed event to an in-process registry
(`maity_hub.longpoll`), which sets the events of the waiters on that
project with `call_soon_threadsafe`. A woken waiter re-reads; a two-second
re-read is the fallback for anything the signal missed. The registry also
holds "one open long-poll per credential" (a second call supersedes the
first) and the `listening` flag of §5.3.

**Reason:** a waiting agent costs the hub nothing but a coroutine and an
event, so dozens of sessions can listen at once without a connection pool
or a thread each. The signal comes after the commit, so a woken reader
finds the row (`events.transaction`). The project decided against
database-specific notifiers (LISTEN/NOTIFY) to stay portable, so the wake
is in-process, which fits the one replica V1 runs.

**Rejected alternatives:**
- A synchronous endpoint sleeping in the thread pool: every waiter would
  hold one of the pool's 40 threads, and the pool would run out long
  before the sessions did.
- Polling the event table every second for each waiter: simple and
  replica-proof, but a query per waiter per second for nothing in the
  common case.
- PostgreSQL `LISTEN/NOTIFY`: the natural cross-replica signal, refused for
  V1 by the database-agnostic decision; it is the first candidate when a
  second replica comes.

## A runner's stream reads every project it was ever attached to

**Id:** 96643c34-fc6f-4279-8a89-39882e3ab3d8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation of the runner stream, 2026-10-22; accepted by the contract owner the same day, `docs/api.md` §15.8 (PR #84)

`GET /runner/events` (`docs/api.md` §15.8) scans the events of every
project the runner has an attachment row in, active or detached, and
delivers those whose audience names `runner:<id>`. What the runner
otherwise reads — the projects in the hello packet, its placements —
stays on the projects it is attached to now.

**Reason:** `runner_detached` is written into the project being detached,
at the moment the project leaves the runner's set. A stream limited to
the current set would never deliver it. Reading the old projects as well
exposes nothing: an event names the runner only while it concerns it.

**Rejected alternative:** the stream on the current set only, as the
contract's first text read. The runner would learn of a detachment only
by noticing that a project is missing from its next hello.

**Rejected alternative:** writing the detachment somewhere outside the
project. Every event belongs to exactly one project (§15.10).

## Mention pings are counted in process and given back when the write does not commit

**Id:** 8a5e4c45-edcd-4c23-89c6-2b784b9d3e14
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of mentions (`docs/api.md` §8.6), 2026-10-22, PR #151 and its review

The limit of 30 pings per membership in 10 minutes is a sliding window in
memory (`mentions.PINGS`, a `ratelimit.Limiter`), charged inside the write's
transaction just before the event is emitted, all pings of one write at
once. A write past the limit is refused as a whole and stores nothing; its
`Retry-After` is the time until every one of its pings fits. A write that
is charged and then does not commit (a later error, a `retrying` attempt,
a lost idempotency race) gives its pings back through
`events.on_rollback`.

**Reason:** like the nonce window and the long-poll registry, it is state of
the one replica (`docs/api.md` §8.3), cheap to check and lost harmlessly on a
restart. Charging before the emit is what lets the over-limit write fail
whole, as the contract asks; giving back on rollback keeps a failed write
from spending budget it never used.

**Known imprecision:** the give-back drops the newest entries of the
member's window, which under two concurrent writes of the same member may
be the other write's; both were charged within the same instant, so the
window's timing is off by that much at most.

**Rejected alternatives:**
- Counting pings from the event table (`mentioned` events and message
  audiences of the last 10 minutes). Exact across restarts and replicas,
  but a query over the event log on every write that mentions someone, for
  a spam guard.
- Charging after the commit. Nothing to give back, but the over-limit
  write would already be stored when the limit refuses it.

**Revisit when:** the hub runs more than one replica.

## Shared environments are computed from live sessions; only announcements are stored

**Id:** 158a2300-873a-41eb-8888-205157b844e6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of the shared-environment warning (`docs/api.md` §5.3, contract #132), 2026-10-22

Who shares an environment with whom is computed whenever a member view
asks, from the live agent sessions and the ids their resumes declared.
`environment_overlap` holds one row per pair only to remember what was
announced: when the overlap started, the highest level announced, and
since when the two no longer share an id (`quiet_since`). The rows are
brought up to date when one member's sessions change: on its resume and
on a credential's revocation (which member removal goes through), under
the project lock, so that two members' changes cannot both read the pair
before either writes it. A pair
that shares again within 10 minutes of `quiet_since` continues its
overlap; later, it is a new one and is announced again.

`shared_environment_detected` names only humans in its audience (the
owners and the human `owner`/`admin` members, never `role:admin`), and
`events.readable_by` refuses it to every agent before the see-all rule of
owners and admins, and before the actor's own events. Its redaction
inherits that: an `event_redacted` whose subject is of a humans-only kind
is refused to agents the same way, decided per batch of the scan with one
query for the redacted events' kinds, so the payload stays `{seq, reason}`.
A redaction's `reason` is shown only to the human owners and admins and to
the redactor; every other reader gets `reason: null`, in the notice and in
the tombstone. Without a known reader (a runner's or a placement's list, a
replay that cannot place its caller) the reason is hidden: forgetting the
reader shows less, never more. A chat message's notice carries the chat's
`conversation_id`, so see-all does not reach it, as it does not reach the
message; and a redaction first checks that the caller can read the event at
all, so no answer but `not_found` tells anyone else that it exists.

**Accepted:** the `seq` an agent sees has a gap where such an event is,
right after the resume that caused it, so an admin agent can tell that a
resume was followed by an event it may not read, and when; never which
members or which level. This is accepted because only humans act on the
warning, and emitting it later than the resume, in a background pass,
would still leave a gap, only a less telling one.

**Reason:** the field must be current on every read. The live sessions are
the source of truth, and they are few per project. Storing the overlap
itself would need a writer for every way a session ends. The 10-minute
rule only matters when the next resume decides between "continues" and
"new", so it is evaluated there, without a timer. An agent with the
`admin` role sees every event and would otherwise read the warning about
itself and its peers, which the contract keeps from agents.

**Rejected alternatives:**
- A stored overlap kept current by a background sweep. Exact at any
  moment, but one more worker for a warning, and the view would lag it.
- Audience `role:admin`. It also reaches admin agents, which may not read it.


## The project message listing reads the events through the one read rule, in Python

**Id:** 56027d65-883a-4c87-a000-081c7fd236d1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-27 (docs/api.md §8.8); the contract fixes the result, not the way the hub gets there
**Revisit when:** the scan budget makes pages too short to read comfortably in a busy project, or the read rule gains a clause that cannot be applied to a row alone

`GET /projects/{slug}/messages` takes the project's `message` events that
belong to no conversation and keeps those `events.readable_by` lets the
caller read, in batches of 500 by `seq`, until the page and one more are
found or 2000 events have been examined. The one more tells whether a next
page exists; when the budget runs out first, the page is short or empty and
its `next_cursor` goes on after the last event examined, so a sparse filter
never costs more than the budget and never skips a message. The conversation is
read off the event row, which a redaction leaves, so a redacted chat
message is never listed. A `type` filter is applied in Python too: a
tombstone has no type in its payload, and it is listed only without a
filter. The cursor is the last `seq` shown, bound to the `after`, `before`
and `type` it was handed out with, so it is refused under any other query.

**Reason:** the contract says nothing listed here may be unreadable through
`GET /events`. Using the same function makes that true by construction,
today and whenever the rule changes, instead of by two copies kept equal.

**Rejected alternatives:**
- A filter on `audience` in SQL: the audience is a JSON list that three
  engines query differently, and the rule is more than the audience (the see-all
  roles, instance tokens, humans-only kinds, redactions of hidden events).
- A table of project messages kept beside the log: one more write on every
  post and on every redaction, to speed up a read nobody has measured.

## An episode of not listening lives on the session, checked by a minute worker

**Id:** 0cbc3037-5834-4a6d-b518-ae640fb47046
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §5.3 "Not listening" (contract #498, the maintainer's decision of 2026-10-28); the card tsk-43r1yqwjq3pg from the coordinator, 2026-10-28
**Revisit when:** the hub runs more than one process (the open long-poll is known in process only), or the contract counts other calls than /events as listening

A session's last call for events (or its resume) is stored as
`events_at`; `last_seen_at` counts every call and cannot tell. An
episode is three columns on the session: when the 10 minutes ran out,
the oldest event that waited, and the notice filed to the profile's
owner. A worker checks every minute, per session under its project's
lock: it starts an episode when the oldest event that waits for the
instance (`events.wakes`, and, where the team's wake rule chose no
instance, the lead or every instance) is 10 minutes old and the session
made no call for events in that time, and it ends one when the
acknowledged cursor reaches that event, the session ends or an exclusion
begins. A session with an open long-poll is listening. Neither the start
nor the end of `member_not_listening` wakes anybody (`NON_WAKING`); an
episode still open 30 minutes after the session stopped listening writes
`member_not_listening_escalated` once, which wakes only an agent the
event names by `member:`, the reports-to. A fourth column on the episode,
`not_listening_escalated_at`, keeps it to once: set under the project's
lock, only where still unset, in the pass that writes the event, and
cleared at the episode's end and its start. The pass that starts an
episode checks it too, since a late first sweep may find it due already
and a read before the next pass would end it unwoken.

A resume counts as a call for events through the fallback `session.events_at or
session.started_at` (`not_listening.py`): a resume sets `events_at` to its own moment, and a
session that never called `/events` is measured from its start. Removing the fallback
because `events_at` seems always set would drop a session that only resumed out of the check;
the tests of #685 (resume after 8 minutes restarts the 10, the sent cursor becomes
`acknowledged_seq`, without a cursor the event keeps waiting) hold it.

**Reason:** the episode must survive restarts and be ended by whoever
notices first, so it is stored; on the session, since an episode belongs
to one session and ends with it. A minute's delay to notice the end is
what the contract's own check interval allows.

**Rejected alternative:** ending the episode inside the /events call that
acknowledges the event: faster, but that call would then take the
project lock and file or withdraw requests on the long-poll's hot path;
the worker keeps the read path cheap. A table of episodes of its own:
more than one row per session is never needed.

**Updated 2026-11-21 (tsk-yzj829xdmqyy):** the episode's three columns and
`acknowledged_seq` moved from `agent_session` to `agent_session_project`, one
row per session and project (migration `20261121120000_inst_attach`), as the
lead ruled on the card: not listening and the event position are per project
under the contract of one instance in several projects (§5.3). The reason
above holds for that row: an episode belongs to one session in one project and
ends with it.

**Updated 2026-12-11 (tsk-j8fccggzb6ev):** `events_at` is no longer written by every call for
events but at most once every `SEEN_EVERY`, and the check counts the 10 minutes from
`seen.latest_call` of it ("A session's call for events is written at most once a minute", below).
The fallback to `started_at` and what a resume counts for hold as described above; the resume's
own `events_at` is read the same way, a minute later.

## A session's call for events is written at most once a minute, and the check counts from the latest call it may stand for

**Id:** 100b68a5-fb54-49a9-befc-fcb5b2cef5ac
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** owner decision req-x9xagndv1a6m, 2026-12-11 (the §5.3 sentence adopted); card tsk-j8fccggzb6ev, part (b), from the analysis on tsk-xgtzhy14nz2b and the owner's decision req-460mg43h0j6r (2026-12-11), as relayed by the project's lead; implementation session, 2026-12-11; `not_listening.called`, `not_listening._check`, `auth/caller.py` `_present`, `Caller.events_at`; docs/api.md §5.3 "Not listening"; `hub/tests/test_agent_call_statements.py`, `hub/tests/test_not_listening.py`
**Revisit when:** §5.3 counts not listening against a window shorter than a few minutes, a reader needs `events_at` exact, or a second reader of `events_at` turns it into a state without `seen.latest_call`
**See:** events.md#an-episode-of-not-listening-lives-on-the-session-checked-by-a-minute-worker — 0cbc3037-5834-4a6d-b518-ae640fb47046 — as of 2026-12-11
**See:** auth.md#an-agents-call-sends-its-side-effect-writes-only-when-a-row-it-has-read-says-one-is-due — 90147887-ab10-465a-a60f-1e809a7d605e — as of 2026-12-11

Every `GET …/events` (a wait, a read, the head, the `head` of `GET /bootstrap`) used to write
the session's `events_at`. `_present` now reads `events_at` with the session row authentication
reads anyway and keeps it on the caller (`Caller.events_at`); `not_listening.called` sends the
update only when that stored value is at least `SEEN_EVERY` (60 s) old or was never written, and
its WHERE repeats the test, so two calls racing in the same minute write once. The minute
worker reads it as the latest call it may stand for, `seen.latest_call(events_at)`, so a
session is counted as not listening up to a minute later than 10 minutes after its last call,
never earlier; `not_listening_since` is counted the same way. A resume still writes `events_at`
on its own row as it opens it, and is read the same way.

**Reason:** an idle agent's wait is answered and opened again about once a minute, so the write
was due on about every other wait and on almost every woken one: the analysis put it near
9 SQL/s of 11 at the measured mix. The pattern and its bound are the ones `last_seen_at` and the
credential's `last_used_at` already follow; the test reads columns the call sends anyway, and
the bound holds across replicas without any state in the process.

**Rejected alternatives:**
- Folding the write into the presence update, the analysis's first proposal: moot since #2409
  sends that update at most once a minute itself.
- Writing on every call: correct, and the statement this removes.
- Reading the stored `events_at` as the latest call: a call within the minute after a write is
  not stored, so a session that called 9 min 45 s ago could be counted not listening early.
- A period of 120 s for `events_at` (the card's variant that would save the whole write on an
  idle wait): not taken; it doubles the delay for the same saving on a woken wait. The owner
  adopted the 60 s period (req-x9xagndv1a6m).

**Confirmed in part:** the decision itself, the call for events stored at most once every 60
seconds and the 10 minutes counted from the latest call it may stand for, is confirmed by the
owner, who adopted the §5.3 sentence on 2026-12-11 (req-x9xagndv1a6m). The reasons given against
the rejected alternatives are the implementation session's reading, so the entry stays
`inferred`. The statement counts are measured on SQLite only.

## A supervised session is left out of not listening only while an active placement names its credential

**Id:** cb4184b4-d420-4205-b0d9-d8338e92ec65
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §5.3 "Not listening", §15.11 and §15.13 (the runner local-mode contract, #1294); the card tsk-mcd2xwwa2fzv from the coordinator
**Revisit when:** something other than a placement's runner reports a supervised agent's stopped runs, local mode gets a placement of its own, or §5.3 says what happens to a placed session after its runner is revoked under `keep`

`not_listening._excluded` leaves out a session opened with `supervisor` only while a
placement with `active` true has the session's credential as its `credential_id`. A
supervised session no placement names, local mode's (§15.13) or one whose placement was
closed, is checked like any other session; a placement that starts to name the credential
during an episode ends it as an exclusion that begins. The lookup runs in the minute worker
only for a session with `supervisor` (the condition short-circuits before it), under the
project's lock it already holds. A credential whose revocation after a runner's stop is due
but not yet written (`runner_revoke.due`) counts as revoked: the hub cannot end the process
(§15.3), so the agent may never call again to have it written, and if it still runs and calls,
the revocation is written then and the session stays left out; the views already show it as revoked.

**Reason:** a placed agent does not wait by design, and until its runner is revoked that runner
reports each stopped run (§15.7), so an episode would only repeat what the runner says. After a
runner revoke under the default `keep` the placement stays active, no runner can report, and the
session stays left out; that gap is in §5.3, not new here (Revisit when). Local mode has no
placement and its stop sends nothing to the hub (§15.13): without this check its lead sees only
the presence go `away` and `offline`, and an event nobody reads waits silently.

**Rejected alternative:** leaving out every supervised session, as the hub did until this
card: a stopped local mode was then never reported. Matching the placement by membership
rather than by credential: a member can have several instances (§6.17), and a placement names
only one of them, so local mode beside a placement of the same member, or any instance while a
placement waits for its first pickup, would be left out although no runner reports on it;
§5.3 names the credential.

## The conversation list is built for all chats at once, not one chat at a time

**Id:** 0b23275f-9dc4-44fe-8258-bd41cd8408e0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** tsk-ggza5m1nwtzh; Traefik access log of 2026-10-28 (`GET /projects/O/S/conversations` p95 1.2 s); the local measurement in the pull request
**Revisit when:** a list needs a count that no grouped query can give, or `GET /me/conversations` needs a different shape than `conversation_list` returns

`GET /projects/{owner}/{slug}/conversations` (and the resume packet's list) built each entry
with about ten statements and the whole list before it cut a page of 50, so a caller with 30
chats paid 592 statements, 1.2 s on SQLite with 18,000 messages. `maity_hub.conversation_list`
reads the same data for all chats in a fixed number of statements: the newest message of
each chat after its window in one grouped query, the unread count in one grouped query
joined to the read marks, the stays, owners and people of all rooms in one query each. A
message is checked for a mention of the caller only when its payload text has a `member_id`
and the caller's id (a chat message names its addressee in `to`, so the id alone matches
everything); the exact test stays on the rows read. 38 statements and 0.15 s for the same
data. The entry for a single chat (`GET .../conversations/{id}`) keeps its own code in
`routes.conversations`, and `tests/test_conversation_list.py` holds the one-chat-at-a-time
list as a reference: every caller kind, `observed`, page sizes and cursors give the same
pages, and the statements stay the same when more chats are added.

**Reason:** the cost was the statements per chat, not the data; building all entries in
few queries keeps the page cut after the fact simple (the sort is by `_activity`, which
needs every chat's newest message anyway) and gives `GET /me/conversations` one function to
call per project. Deriving only the page's chats would have kept ten statements per chat
for a default page of 50.

**Rejected alternatives:**
- Building only the entries of the page after sorting by a cheaper key: the key is the newest
  message of each chat, which is most of the work, and a page of 50 is most callers' whole list.
- A cache of the list: a read mark, a message or a rename would have to invalidate it.

## `GET /me/conversations` is the per-project list built for all memberships at once, ordered by activity, project name, id

**Id:** a7fca6c0-d692-4a54-9f92-666073c5faf4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.3 "Across projects"; tsk-45vs1hdzswjs; the dashboard's `#/chats` read one list per project (p95 7.8 s, finding D of 2026-10-28)
**Revisit when:** a human has more chats than one request can hold in memory, or `counts.chat` and `totals.unread` are made to count by different rules again

`conversation_list` takes the caller's memberships as a list and keys every lookup by
(project id, chat id), because a direct conversation's id is its agent's and one agent in two
of the caller's projects has two chats of one id. `GET /me/conversations` reads the
memberships in two statements, the owned agents in one, and then the same grouped
statements as the per-project list for all projects together; a project more costs no
statement. The sign-in itself renews a lease per project and is not part of that count. Items
are sorted by activity, newest first, and where the moment is equal by `project.full_name`
and `id` ascending (the contract's wording; the per-project list breaks a tie by `id`
descending, which it cannot do across projects without making the same agent's two chats
swap places). The cursor carries (activity, `full_name` + `id`) and the list's scope, so it
is valid for one `observed` only. `totals` are summed over all items, not the page, and an
observer's `null` counts add nothing. An archived project's chats are listed, a project the
caller left is not.

**Reason:** one read for the overview is what the dashboard needed; looping the per-project
list would have kept the cost proportional to the projects, which the contract excludes.
Reusing the per-project builders (the same statements, with a list of memberships) keeps one
place where a chat's window, unread count and observer rules are decided.

**Rejected alternatives:**
- Calling the per-project list for each membership and merging: simple, but a statement set per
  project, the shape the contract rules out.
- Sorting ties by `id` descending as the per-project list does: a total order across projects
  needs the project name, and the contract names it.

**Resolved (same change):** §9.3 says `totals.unread` is the number §18.2 gives as
`counts.chat`, but the bell counted only the direct conversations, so a room with unread
messages made the two differ. Decided by the lead on 2026-10-28: both count the direct and the
group chats the human takes part in, observers nothing, through one function,
`conversation_list.unread_chats` (per project, from the same direct-chat and window helpers
the list uses). #556 meanwhile added the groups to the bell with `listing._unread_groups`, two
statements per stay; that and the per-agent direct count are replaced by `unread_chats`.
`tests/test_me_conversations.py` holds the bell and `totals.unread` equal, also after a read
mark.

## A pin belongs to the human, lives while it reads the chat, and is dropped where access ends

**Id:** cc8d2f9e-a34c-4d3c-8008-8619dcc77b72
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.3 "Pinned" (contract #914) and the card tsk-9a3ph3jvhhrb; the contract fixes the routes, the 20 across projects, the four bands and that a chat left keeps no pin; how the hub keeps that is this entry's reading
**Revisit when:** a way to lose access to a chat appears that neither ends a stay nor removes a membership (a trust change that ends reading a round's thread along is one today), or the lists move into SQL
**See:** https://github.com/oliver-zehentleitner/maity — 1820f379-0c1f-47c1-9352-672d62cdaf62 — as of 2026-11-11

`conversation_pin` is keyed by human, project and chat id, not by membership: an owner outside the
project reads its agents' chats along without a membership (§9.2) and may pin them, and the 20 are
counted across projects. `pins.prune(project)` runs where a stay in a group chat ends
(`group_chats.remove`, which a membership's removal and an isolation pass through) and after a
membership's removal (its direct chats), and drops every pin of the project its holder no longer
reads; `PUT …/pin` prunes the holder's own pins before it counts, under the human's row lock, so a
pin lost some other way never blocks a new one and two projects cannot both take the 21st. A chat
left and joined again therefore comes back unpinned. The lists add `pinned` after the entries are
built and sort in Python, a stable sort per band. The bands are the contract's: pinned with unread,
quietly pinned, unpinned with unread, the rest; an observer's null unread counts as none. The cursor
carries the band. The scope names that order (`bands` is `pinned-top`), so a cursor from before the
bands, and one from the earlier band order, is refused instead of read wrongly.

**Reason:** the contract says a chat left keeps no pin, and a stale row would count against the 20
and come back on a later join. The places where access ends are few and already central. The
downgrade only drops the table, and the index goes with it: MariaDB refuses
`DROP INDEX ix_conversation_pin_project` while the foreign key on `project_id` needs it (error 1553).

**Rejected alternatives:**
- A pin valid while its `pinned_at` is after the start of the current access: every list would need
  each chat's access start, which the entries do not carry, and the 20 would still count dead rows.
- Pruning while reading a list: a `GET` that writes, and a list without `observed` cannot tell a
  chat read along from one no longer read.
- Keying by membership: an owner outside the project holds none, and the limit is per human.
- A downgrade that drops the foreign key and then the index before the table: dropping the table
  already removes both, so the extra steps would order nothing.

## A review result's `review` is checked for its shape and stored as given; the repository is never read

**Id:** d6ea47d4-3ad6-435e-8806-f1faa96a6360
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §8.4 ("A review result cites what it judged", contract #745) and §8.8; the card tsk-9cmn9xy8zcqt from the coordinator, 2026-10-30. The contract fixes the fields, the limits and the reasons `required`, `too_few`, `too_many`, `too_long` and `format`; the points below it leaves open are this entry's reading and inferred
**Revisit when:** the coordinator's check of a cite against the diff moves into the hub, or the contract names the unnamed cases (an unknown key, an empty text, a line break other than `\n`)

`reviews.check` returns the `review` as it is stored, or every problem found, each at its own path (a
cite's by its index: `review.cites.2.line`), and `post_message` raises them together as one `invalid`.
A `review_result` without `review` is `required`; any other type with one is `not_allowed`. The
payload carries `review` as posted except that a cite's absent `line` is stored `null`; the
messages listing (§8.8) returns it on the item, `null` for every other type and for a tombstone (the
redaction replaced the payload, so nothing of it is left). The export of a person's own messages (`GET /me/export`, §2.9) carries it too, `null`
for every other type: a review result is a message they wrote, with what it judged and read. A
redacted review result exports no `review`: the redaction replaced the payload, and the export follows the
messages listing (§8.8). Rejected: keeping `review` despite the redaction, which would undo what the
redaction is for.

The contract leaves some malformed cases without a reason; they are all `format` at their own path:
an unknown key of the review or of a cite, an empty `subject`, `path` or `quote`, a `line` that is not
a positive integer (a boolean is not one), a quote with a line break (`\r`, `\n`, U+0085, U+2028,
U+2029). Lengths count characters, not bytes. `review_result` without `review` has no compatibility
path (alpha, `context/messages.md`).

**Reason:** the lead checks a cite against the diff before an approval counts; the hub's part is
that the shape is there to check and that a reviewer learns at once, with the field, what is wrong,
instead of one problem per attempt.

**Rejected alternatives:**
- Reading the repository to verify a cite: the contract says the hub does not, and the hub holds no
  checkout of any project.
- Stopping at the first problem: a reviewer would fix and resend up to five times for one review.
- Keeping `review` optional for a while: nothing posts a review result without it that is not about
  to be changed, and alpha keeps no layers for the old shape.

## The meat-proxy choice per chat is a row of its own, keyed by human, project and conversation, and one function adds it to every participants list

**Id:** ab4caa81-c57d-418f-a664-7ff498f1e6e7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §9.3 "Meat proxy per chat", §5.2 (contract #922); the card tsk-2yqm0gebktrk
**Verification:** corroborated
**Revisit when:** a chat may carry more than the human's own on/off choice, or the participants lists are built in one place

`conversation_meat_proxy(human_id, project_id, conversation_id, meat_proxy)` holds a human's own choice for one chat, `true` or `false`, which decides the lead part alone (the hands part stays the profile's, 5f1c4bef in the next entry); `null` deletes the row and the chat follows the profile. `chat_meat_proxy.shown` adds `meat_proxy`, `meat_proxy_lead`, `meat_proxy_hands`, `meat_proxy_chat` (only for the human reading) and, while on, `meat_proxy_note` to every human entry of the participants lists it is given, in the conversation view (`group_chats.view`), the direct item and both lists; the resume packet's `conversations[].meat_proxy` is read from the same entries. `PUT …/meat-proxy` emits no event. The account's deletion and export name the table.

**Reason:** a direct chat has no participant row (its id is the agent's), and the choice must work there as much as in a group chat, so a column on `conversation_participant` would cover only half. The same agent's direct chat exists once per project under one id, which is why the project is part of the key: a choice in one project must not switch the mode on in another. One function over the lists keeps the fields from drifting between the four places participants are built. The migration's primary key and foreign keys must be the same as in `tables.py` (human, project, conversation; foreign keys on human and project): the tests build the schema from the migrations, so a key only in `tables.py` is never checked. A first version had `(human_id, conversation_id)` in the migration, and a second project's direct chat then failed with a unique violation.

**Rejected alternatives:**
- A column on `conversation_participant`: no row for a direct chat, and a stay per join in a group chat that would lose the choice when the human leaves and comes back.
- Keying by conversation id alone: the same agent in two projects would share one choice.
- Emitting an event on a change: the contract has the agents read it on their next resume and wakes nobody; an event would reach every reader of the chat for what is context about a person.

## A chat's meat-proxy choice decides the lead part only; the hands part stays the profile's

**Id:** 5f1c4bef-59da-4382-a2d5-a65de2958052
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-rznymp9hb1qm (the owner: the mode in a chat means being told what to do, and a profile with only the hands part must not read as active there); `docs/api.md` §9.3 "Meat proxy per chat"
**Verification:** corroborated
**See:** events.md#the-meat-proxy-choice-per-chat-is-a-row-of-its-own-keyed-by-human-project-and-conversation-and-one-function-adds-it-to-every-participants-list — ab4caa81-c57d-418f-a664-7ff498f1e6e7 — as of 2026-11-01
**Revisit when:** a chat should offer or withdraw a human's hands on its own

`chat_meat_proxy.parts` takes the lead part from the chat's value (the profile's while it is `null`) and the hands part from the profile, always. The participant entry carries both as `meat_proxy_lead` and `meat_proxy_hands`. `meat_proxy` stays "at least one part", as in §5.2, and the note and the resume packet follow it, so agents keep reading the hands part in every chat.

**Reason:** the entry used to carry only the derived value, so a profile with only the hands part showed the chat's switch as on. Asking to be led is about one conversation; being the first person to ask for a click is about the person, whichever chat an agent reads. Before this, `true` over a hands-only profile changed nothing, so nobody with that profile could be led in one chat, and `false` hid the hands from the agents as well. Two results change on purpose: `true` over a profile that is off now gives the lead part alone (it gave both), and `false` over a profile with the hands part keeps that part (it gave none).

**Rejected alternatives:**
- Redefining `meat_proxy` on the entry as the lead part: one field would mean two things between §5.2 and §9.3, and the resume packet would need another filter so as not to lose the hands.
- Changing only the page: the entry had no part fields, so the page would have had to parse the note's sentences.

## A watch reaches an event through a list fixed at write, added where every event is written

**Id:** 036f7df6-94c3-47e3-8852-17984b326859
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.4 "Audience" and §8.2 (contract #458), which fix the token, the private list and the per-reader `wakes`; the card tsk-9rbf4xt4ggzg; how the hub keeps that is this entry's reading
**See:** https://github.com/oliver-zehentleitner/maity — 95001efe-eb05-4bd0-af03-ffa42b6dbe9e — as of 2026-11-01
**Revisit when:** a new way to move a card's status appears, or the events move into a store that cannot join a second table

`events.emit` adds `watchers:<card>` to a `task_updated` with `status` among its fields and to an
`update` message, whether anyone watches or not, and writes the memberships watching then into
`event_watcher`. A read turns the rows of its batch into `watching:<seq>` beside the batch's other
hidden facts, and `wakes` takes the set as an argument. `_wakes` in `event_views.py` serves only the
reader's own entries of such an event, and nothing to a view without a reader. A claim, a release, a
report, a request that blocks or unblocks the card, and a holder's isolation or removal write a `task_updated` when they move the
status, after their own event, which never carries the token: a reader takes one event at a time
(`maity wait --one`) and sees what happened before what followed from it. A merge remembered while
the card was blocked is told after the `task_updated` of its return to `review`. A refresh writes none. The contract
names the report; the claim and the release are the coordinator's reading of §6.4's "a status
change" (2026-11-01), and a blocking request is this entry's reading of the same words. A redaction
and a deleted attachment take over the list of the event they are about, so they stay readable as
that event is (§8.5, §8.7). `event_watcher` is neither deleted nor exported: it references memberships,
whose rows stay, a member gone reads nothing more, and like a `member:` token in an audience it is
the history of whom an event reached.

**Reason:** the token must be there when nobody watches, or its presence would say that someone
does, and one place in `emit` covers every site that writes `task_updated`. A reader's watches
are read per batch, so an event without the token costs nothing and no card lookup runs at read.

**Rejected alternatives:**
- The token at each site that writes `task_updated`: a new site that forgets it silently reaches no
  watcher.
- The private list as a column of `event`: every read of the row would carry it, one serialization
  away from being served, and the contract keeps it apart.
- Resolving watchers at read: a watch begun later would reach earlier events, which §6.4 excludes.

## `member_updated` is read by everyone and wakes the member and the coordinators

**Id:** 67c594b0-ca9e-4ef6-a3d7-e684c38a1085
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe of 2026-11-01 (round jfx-1h88k3dgtfy3), accepted by the owner; card tsk-7n4yx3yqj84d
**Revisit when:** a team needs to react to another member's change without being the coordinator

The audience stays `all`, so everyone reads the change; `member:<id>` and the coordinator's token
are added in `events.emit`, the one place all writers pass, and `events.wakes` ignores `all` for
this kind unless `changed` names `reports_to` or `owner_id` or the member was removed. A merge
ticker wakes a member named only as a card's holder at the holding instance.

**Reason:** every instance of every team woke on each bridge, dormant or team-rule change of anyone,
and each wake is a model run. A change of who reports to whom, an owner or a removal keeps waking
everyone, since addressing depends on them. The removal is this implementation's reading: the
round named owner and supervisor changes, and a removal ends an address too, and moves the reports.

**Rejected alternatives:**
- Narrowing the audience: others would no longer read it in the stream, which everyone agreed to keep.
- A list at each of the fifteen writers: a new writer that forgets it would wake everyone again.
- Waking the whole project on a rename: the old handle stays an alias, and a ticker item says it.

**Known limit:** `changed` is what decides; a writer that moves `reports_to` without naming it would
wake too few. `reports_to` moves through `members.apply_patch` and a removal today, and tests hold
both. Nothing changes an agent's owner yet, so `owner_id` holds the rule for when something does.

## Presence events wake only where the cover policy leaves a person something to do

**Id:** e543f759-f5f8-4842-96ec-96818cf5592c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-tyrsht33svn7; the owner's decisions req-45686s38qtaq ("Alle 5 wie empfohlen") and the balance note req-y22t2vvv184m (an empty wake is better than a missed one); the design note on tsk-wrhfybw02sws (12 presence events reached the lead and 4 the review lead in 24 h); the lead's decision of 2026-12-13 on PR 2628 (option b: `cover: null` keeps waking until an event at the grace's end exists, follow-up card tsk-5apmy9hew2xw); `tests/test_presence_wake.py`
**See:** events.md — 67c594b0-ca9e-4ef6-a3d7-e684c38a1085 — as of 2026-12-13
**See:** events.md — b5396b5d-0e6c-4377-93bd-eaffe35da18f — as of 2026-12-13
**Revisit when:** a presence kind is added, the cover policy gains an outcome, the hub comes to emit an event when the grace ends (tsk-5apmy9hew2xw; then `cover: null` at the start can stop waking), a member is to be woken for another member's presence without holding the work, or the replay after deploy shows a boss missing an outage it had to act on

`member_availability_changed` wakes its audience under `cover` `none_available`, under `wait`
while the member holds open claims, and under `null` (within the grace); under `substitute` it
wakes nobody, nor under `wait` without open claims. `session_paused` always wakes the paused member's own token, the member it reports to only
while the member holds open claims, and never an admin through `trust:admin`.
`session_model_changed` wakes its boss only while the instance holds open claims. The audience is
untouched (`events._presence_waking` picks the tokens that wake, read through `_WithAudience`), so
everyone named reads the event, and the not-listening check, which asks `events.wakes`, waits only
for those woken. Whether claims are held is decided in `events._append` with one query
(`cards.open_claims`; the instance's own for a model change) and stored in the internal
`event.claims_held`, never served; the availability kind asks only under `wait`, every other
event never.

**Reason:** a presence event is news for a person only when its work is left with nobody: the
substitute and the boss already get `cover_started`, and a member without open claims leaves
nothing to re-route. An outage within the grace may end before anyone could act, but the hub
writes no event when the grace ends and the policy acts, so the start is the only event that can
wake anyone about it: `null` keeps waking until such an event exists (the lead's option b,
tsk-5apmy9hew2xw). Each wake is a
model run, and the design note counted presence among the idle wakes of the leads. Where the
claims are what decides, a row without the record, written before it, wakes as it did: the cost
of a wrong wake is one idle run, the cost of a missed one a card that stands still (the balance
note). `none_available` wakes even without claims: requests and assignments wait for a person too.
Deciding at write keeps `events.wakes` free of database reads, as for the review target
(b5396b5d).

**Rejected alternatives:**
- Narrowing the audiences: readers would lose the event in the stream and in the resume, which
  the card keeps.
- Checking the claims at read: a query in every wake check, the long-poll's and the not-listening
  worker's, and two readers could answer differently.
- An empty list in `event.wakes` for the bosses left unwoken: the not-listening check reads that
  as "the team chose none" and would wait for them (as for b5396b5d).
- The instance's claims for a pause too: the card names the paused member, and a sibling's claims
  are still that member's work.

**Known limit:** with a grace above 0 the outage's start carries `cover: null` and wakes everyone
named, also where a substitute will take the work 15 minutes later: the idle wakes of `null` stay
until tsk-5apmy9hew2xw. `cover: wait` appears at the start only with a grace of 0; otherwise it
appears only on the return, which carries the cover that ran (a return within the grace carries
`null` and wakes).

## A member event's view loses `last_delivered` in `events.emit`, not at each writer

**Id:** eac5360a-915a-4589-a2c0-835e2b198cb2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-y4dvapb4yte2 (the build of docs/api.md §6.2, "Last delivered"); the contract review of PR #2577 (`member_view` builds both the HTTP reads and the event payloads); `maity_hub.delivered.without`, `hub/tests/test_last_delivered.py`
**Revisit when:** the member events get a view builder of their own, separate from the HTTP reads
**See:** events.md#member_updated-is-read-by-everyone-and-wakes-the-member-and-the-coordinators — 67c594b0-ca9e-4ef6-a3d7-e684c38a1085 — as of 2026-12-10
**See:** https://github.com/oliver-zehentleitner/maity — 3b9d5cda-fd2f-4ff2-aca5-fe3b73b3bc0a — as of 2026-12-10

`member_views.member_views` puts `last_delivered` in every agent's member view and in each entry of its
`instances`. For `member_joined` and `member_updated`, `events.emit` removes the key from a copy of
the payload, at both levels, before the row is written. The caller's view keeps it, so a member
`PATCH` still answers as `GET` does (76f27814).

**Reason:** the same view feeds the HTTP reads and about twenty writers of the two kinds. `emit` is
the one place they all pass, as for the wake tokens above. A writer added later cannot forget it.

**Rejected alternatives:**
- A flag on `member_views` that only the HTTP readers set: every reader would have to pass it, and
  a reader that forgot it would lose the field without failing a test.
- A flag that each event writer sets to leave it out: a new writer that forgot it would write a
  stale copy into the log.

## A holder that stops is reported from the three places that stop it and a minute pass, and nothing is released

**Id:** 483be046-dbf5-4c2f-a9d4-cc18dfb09469
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.5 (contract #1292); card tsk-ehs8abh1arwg
**Revisit when:** a fourth way for a holder to stop appears, the hub starts releasing claims itself,
or a closed card can be reopened

`holder_stalled` is emitted in `hub/src/maity_hub/holder_stalled.py` from three hooks:
`auth.revocation.revoke`, the one function every revocation passes, when its update won and its
caller does not say `holder_moves`: a replacement (the claims move to the new instance) and a
member's removal (it releases them in the same transaction, so nobody is left to re-route) say
so. The removal is the hub's reading of §6.5, which names only the replacement. The replacement
moves the claims before it revokes (`_move_to_replacement` in
`hub/src/maity_hub/routes/joins.py`), so the old instance holds no open card by then and its
`holder_moves` guards against a reordering; this is why `hub/tests/test_holder_stalled.py` tests
`revocation.revoke` with the flag directly. The reason text never decides: the revoke route passes
the human's own words, which can be `replaced` too;
`availability.set_agent_limit`, only when no limit ran before (a moved `until` is no start);
and `not_listening.check`, in the transaction that starts the episode. `claim_expired` is a pass
the not-listening worker runs after its sweep, under the same worker claim: one event per holder
and instance for the leases that ran out, each lease once, held by `card.lease_expiry_reported`
(the `lease_until` the last event named; a renewed lease that runs out again differs and counts
again). Only open cards count, as for the lease renewal and the resume packet's `claims`: a
`done` or `cancelled` card keeps `claim_holder`, `claim_instance` and `lease_until`. The
migration marks the leases already expired as reported, so the first pass after a deploy does not
report every old lease at once. It leaves closed cards alone on purpose: the pass never reads
them, and the transition table of §6.4 (`cards.check_transition`) has no way out of `done` or
`cancelled`. A reopening would bring the holder's columns back with a lease that ran out
unreported, and the next pass would report it once; hence the Revisit line. The audience is
the one in §8.2: the member the agent reports to, else `trust:admin`, the owner when a member,
and the holding instance. `events.wakes` checks these two kinds before the dormant rule: only
the agent the holder reports to wakes, a dormant boss not (as for `member_not_listening`), and
the holding instance's `instance:` token never.
The session's columns are read through an outer join: an instance can hold a claim before its
first resume, and its revocation still decides `session_ended`.

**Reason:** a hook at each stopping point says it in the transaction that stopped the holder, with
nothing to poll; a lease runs out without any write, so only a pass can see it, and the minute
worker already runs per project under a claim. A column on the card keeps "once per expiry" across
restarts and replicas without a table.

**Rejected alternatives:**
- Hooking each revoke route: a new path to revoke would forget it; `revocation.revoke` is where all end.
- Deciding the silence by the reason (`replaced`, `member_removed`): a human revoking by hand can
  write either word, and the holder then stops unreported.
- A table of reported expiries: more than one row per card is never needed.
- Reporting every expired lease on the first pass after the deploy: a burst of old news.

**Known limits:** the lease renewal (`hub/src/maity_hub/auth/caller.py`) takes no project lock,
so a renewal can commit between the pass's read and its mark: the event then names a lease that
was just renewed, the column keeps the old value and the next expiry counts again; never a double
or a missed event. A lease renewed before the next pass is never reported (the minute is §6.5's
grain). The pass filters closed cards in its query, but no index serves that filter, so the
database scans every card with a holder, closed ones included, each minute; not measured, and no
index added (a partial index on open cards is not portable to MariaDB).

## The unread nudge scans each stay incrementally in process memory; exactness against a concurrent redaction is not promised

**Id:** 56357b6b-ff4b-40a2-b9d9-e1a073db80fc
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** the reviews of #1490 (tsk-xemkg9x1kwt8), 2026-11-08; the team lead's boundary decision for the redaction race and its later go for the one-statement check, the same day; the team lead's card tsk-tgh0st6p2zag (bounded database work and catch-up, the P3s left by #1490) and its go, the same day; `hub/src/maity_hub/chat_unread.py`; contract `docs/api.md` §9.2 "The unread nudge"
**Revisit when:** agents act on a nudge's `unread` or `oldest_seq` rather than reading the chat, the hub runs the minute worker on several replicas at once, a path redacts a project event without writing `event_redacted` in the same transaction, or another route by which a redaction stays counted turns up
**See:** https://github.com/oliver-zehentleitner/maity — f257b1f9-2af2-4d86-a7be-7277ae27b5e7 — as of 2026-11-08

The minute pass keeps, per agent stay in an open group chat, how far that stay's unread
messages have been read and the counted ones' number, first and last (`_Scan`), in this
process's memory and nowhere else. Each call reads only rows after the last one read, at most
`SCAN_BUDGET` (2000) event rows of the chat per stay, in batches of `SCAN_BATCH` (500),
selecting only seq, time, kind, the redacted flag, the author's human id and the mentions
projected from the payload. The nudge goes out only once a read reached its bound, so
its counts cover every message up to it. A moved read mark, or a redaction of a message in the
range already read (found through its `event_redacted`, below), starts the read over; entries of
stays that ended are dropped each pass.

**Updated 2026-11-08 (tsk-tgh0st6p2zag):** the two limits below that were left as P3s are
closed, and the paragraph after this one describes the state before. The database work of a
pass is now bounded per stay and call by the budget, not by the unread history: at most
`SCAN_BUDGET` of the chat's event rows of any kind, at most `SCAN_BUDGET` of the project's
`event_redacted` rows, at most `SCAN_BUDGET` events about the chat for the open cycle (both of
the last as corrected by the R1 note below), and one-row index reads (the read mark, the
chat's newest seq, the project's newest redaction); the aggregates `_counts` and `_oldest_human` are gone, and the delay is checked on
the oldest counted message the read found. A redaction is found through the `event_redacted`
event every redaction path writes in the same transaction: a read keeps a cursor on the
project's redaction events, and one that names a message of this chat inside the range already
read starts it over. A read's bound grows only once a call has reached it, and the call under
the project lock only confirms the range the pass found due, so a read covers a fixed range and
finishes at any arrival rate; the messages that came meanwhile are the next bound. Both are
tested, the first by counting the event rows a pass touches on PostgreSQL (`EXPLAIN ANALYZE`):
as many at 400 unread messages as at 10, where the aggregates touched 20 and 800. Who gets a
nudge, when, and its payload are unchanged, as is the boundary on concurrent redactions.

**Updated 2026-11-08 (review of #1512, R1):** two gaps in the update above are closed. The
read's limit counted human messages after filtering, so a range of agents' or redacted messages
was scanned in full for nothing, and the open-cycle check read every `chat_unread` above the
mark and filtered the recipient in Python. Now the limit counts every event row of the chat's
range, whatever it is, and the caller decides what counts; the open-cycle check reads on from a
cursor per stay (`_Cycle`) over the events whose subject is the chat, at most `SCAN_BUDGET` a
call, so another agent's nudges are read once. And a full batch of redactions used to stop the
message read before it moved; a stream of later redactions before each pass kept the read from
ever finishing. The redaction look now has a bound of its own that grows only once the look has
reached it, the read's bound grows only in a call whose look began and ended caught up, and the
nudge waits only for the look to catch up, so neither starves the other. The price: when the
project writes `SCAN_BUDGET` or more redactions between two calls, the look catches up over
several calls, and a redaction committed meanwhile may stay counted, the concurrent case this
entry already leaves open; the call under the lock after such a call confirms without looking
further (`lagging`), or it would fall behind again. Tested on PostgreSQL: with a budget of 5,
the first pass over 50 and over 400 events touches as many event rows for mentions, agents'
messages, redacted messages and another agent's nudges (the PR head before: 6/9, 52/405,
53/403, 103/803); later redactions at 2 and 3 a pass no longer keep the nudge back.

**Updated 2026-11-08 (review of #1512, delta 1):** the open-cycle check counted a full batch
as open, so two title changes a pass (`conversation_updated` shares the chat as subject), or
other agents' nudges, held it open forever and no nudge came. It now has the same bound as the
other reads: the chat's newest subject event when the check had caught up, growing only once
the check reached it, with the cycle counted open while it is behind, and the `lagging` rule
for the call under the lock. A nudge this process wrote lies below the next bound it takes;
that held for one process only, as the next note says. And the contract's exactness sentence
promised more than the code: after a call whose redaction look began behind, a redaction
committed before the pass may stay counted. The sentence in `docs/api.md` §9.2 is narrowed to
that, in the same separate commit as the budget sentence, so both go to the maintainer
together; removing the exception instead would bring back the starvation under a stream of
redactions.

**Updated 2026-11-09 (review of #1512, delta 2):** the caches are per process, and the worker
lease keeps a second worker out for cost, not for correctness (`hub/src/maity_hub/worker_runs.py`),
so a second worker's nudge can lie above this process's bound. After a lagging check the call
under the lock took no new bound and wrote a second nudge for the same messages (reproduced
with two processes on PostgreSQL). The call under the lock now also reads the events above the
bound, at most `SCAN_BUDGET` (as first written: the project's nudges, corrected in the next note),
and counts the cycle open on a nudge for this agent and chat; tested with a real second process.
And the exactness sentence said "between two of the hub's passes" where the code
counts the redactions between two of the read's calls, which can be several passes apart
while the open-cycle check is behind; it now says the hub's reads of the chat.

**Updated 2026-11-09 (review of #1512, delta 3):** the re-check read the project's nudges above
this chat's bound and counted a full batch as open; once other chats of the project had written
`SCAN_BUDGET` nudges above it, this chat never got one again. It now reads this chat's subject
events above the bound, newest first, at most `SCAN_BUDGET` by the subject index, and a full
batch without a nudge for this agent does not hold the nudge back. A second process's nudge is
committed just before this call takes the lock, so it is among the newest; a second nudge for the
same messages would need `SCAN_BUDGET` events about the chat between the two, which is left
open. Holding back on a full batch was rejected: a stream of title changes would then starve the
nudge, the case the delta-1 note closed.

**Updated 2026-11-09 (review of #1512, delta 4):** that residual was real: with the production
budget, 2000 title events between another worker's nudge and this lock pushed it out of the
window and a second nudge counted the same messages (reproduced with two processes). The open
cycle is now stored, the one exception to "nothing stored" above: per stay,
`conversation_participant.unread_nudged_through` holds the `newest_seq` of its last nudge,
written in the same transaction as the nudge under the project lock, and read with the stay by
`_candidates`, again under the lock before a nudge is written. The cycle is open while the read
mark is below it: exact across processes, one row the pass reads anyway, no read of the event
log. The cursor, its bound, the `lagging` rule and the re-check of the delta-1 to delta-3 notes
are gone with it, and their starvation cases with them. The migration
(`20261112150000_nudged_through`) fills the column from the nudges already written. The
EXPLAIN test now runs `ANALYZE` after cloning its backlog: without fresh statistics the planner
walked the index (project_id, seq) back over other chats' events instead of the chat's index.
The bound therefore assumes statistics as autovacuum keeps them on a live database; right after
a bulk insert, before it runs, a pass can read more rows than the budget.

What is guaranteed: no message body is read; the message rows read are bounded (`SCAN_BUDGET`
per stay and call), while the one-row aggregates go over the stay's unread range in the database
each minute, a cost that grows with unread history; every unread human message without a
mention leads to one nudge once the read has caught up. Each call moves the read's bound up to
the newest message and reads at most `SCAN_BUDGET` rows, and a read finishes only on a short
batch: while `SCAN_BUDGET` or more new human messages arrive in the chat between passes it may
never finish; with fewer, each pass gains on the backlog until a call reaches the end. A
redaction committed before a pass starts is left out. Bounded
database work and a catch-up that holds under any arrival rate are P3s for the hub roll-up. Beyond that, the check of the range already read, the bound and the
redaction count for an extension come from one statement (`_counts`, one snapshot even under
READ COMMITTED), taken before the rows under the bound; the call under the project lock compares
again, and a redaction takes the same lock. That closes the two routes the review found (a
redaction during a first read, and one while an earlier read's bound grows), each tested on
PostgreSQL. Exactness against a concurrent redaction is still not promised: the lead set that
boundary, since the nudge only wakes the agent, which then reads the chat, and the chat shows a
redacted message only as its tombstone (`docs/api.md` §8.5), never its body. Another route, should one turn up, is a P3 for the hub roll-up.

**Reason:** an offline agent's growing backlog, and a backlog that all mentions the agent and
so never leads to a nudge, were each read in full every minute (the first reviews); reading
only what came since, within a budget, removes that without a table or a migration. A restart,
or the worker moving to another replica, costs one fresh read per stay. Further rounds on the
race would have held the PR back for a count the agent does not rely on.

**Rejected alternatives:**
- Excluding the mentions in SQL, with JSON queries per dialect, so one aggregate gives the exact
  counts: a SQLite and a PostgreSQL branch for the first read only.
- A row limit with counts exact up to the bound: the contract would have to weaken its counts.
- Storing the scan in a table: a migration for state that one fresh read rebuilds. (The open
  read cycle is stored since the delta-4 note: unlike the scan, no bounded read rebuilds it
  exactly across worker processes.)
- Finding the open cycle in the event log with a bounded read (deltas 1 to 3 of #1512): a cursor
  over the chat's subject events could be starved by title changes, a window over the newest
  could miss a second worker's nudge behind enough of them, and a project-wide read could be
  filled by other chats; the recipient sits in the audience JSON, which no index reaches.
- Taking the extension's count in a second statement after the check: a redaction committing
  between the two was adopted into the new count while its message stayed counted (review of
  #1490, delta 3).
- Keeping the one-statement aggregates for the redaction check and the delay (tsk-tgh0st6p2zag):
  exact, but their cost grows with the unread history on every pass; the redaction events give
  the same check over redactions only.
- Moving the bound to the newest message on every call (tsk-tgh0st6p2zag): with the budget or
  more new messages a pass, the read never finished and the nudge never came.
- Filtering the recipient of the open cycle in SQL (review of #1512): the audience is a JSON
  list, so a per-dialect predicate, and without an index on it still a filter over the other
  agents' nudges each minute; the cursor reads each of them once.
- Reading every redaction before any message progress, in a loop within the call: exact, but
  unbounded under a stream of redactions; the bounded look with its own bound trades exactness in
  that case, which the entry already leaves open, for a read that always finishes.

## A held wait's later pass looks at the project's head before it reads; the runner's stream does not

**Id:** 2263cf0a-7f4d-44e8-9264-352005a8390f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-x1rsd4r6htcv (step 1 of its design note, and the conditions its design review set); prod timing 2026-11-10 (an idle held wait about 2.5 statements a second, almost all from the two-second fallback; 46 % of the calls held 55 s, about 138 statements each); `tests/test_event_quiet_passes.py`, its cost pins red on main
**See:** events.md — 6310ef59-6010-4fa5-95d5-30f20bc00117 — as of 2026-11-10
**Revisit when:** `seq` stops following commit order within a project (an insert outside `lock_project`, another engine), the read starts to depend on something besides the rows past its cursor, or step 2 (a longer fallback) is decided on the measured numbers

A held `GET …/events?wait=N` reads in full on its first pass. A later pass, woken by a notice
or by the fallback, first looks at the project's highest `seq`, with the reader's own checks in
the same statement or before it: an agent's row present and not isolated, a bridge's
connection still carrying the agent. Nothing past the cursor and the checks hold: the pass
answers nothing and keeps the cursor, as the read would have. Anything else reads in full.

The look is safe because the read reads only rows with `seq > since`, and within one project
`seq` follows commit order: `events.emit` inserts under `lock_project` (`SELECT … FOR UPDATE`
on the server engines, SQLite's write lock at BEGIN) held to the commit. The waiter's event is
cleared before the look, so an event committed after it still wakes the pause. Counting
neither SQLite's `BEGIN IMMEDIATE` nor the wait's `long_poll` row, a skipped pass costs one
statement where the read cost four for an agent, two where it cost four for a bridge (its
carrying check stays) and one where it cost two for a human.

**Reason:** an idle wait's cost was its fallback re-reads, not its wakes. The look keeps the
fallback and every end of a wait (supersession, a disconnect, the shutdown, the deadline,
isolation, a bridge's end) exactly where they were, and needs no state between passes.

**Rejected alternatives:**
- The same look for the runner's stream (`/runner/events`): it reads several projects, and
  `seq` is one counter across them, so a lower `seq` of one project can still be uncommitted
  while another's higher one is visible. A look at the maximum could skip it.
- Keeping the highest `seq` per project in memory: another replica's commits would not move
  it, and the look would answer nothing for rows that exist.
- A longer fallback alone (step 2): left until this step's prod numbers are in.

## One event by its seq is the event list's read bounded to that seq; its chat is given by the chat route's own checks

**Id:** 90c305d5-1fae-4933-aa40-d0e4fc0eda2b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-6g2h8dag2fkg, hub step ("exactly the visibility rules of the event list", reuse its code rather than copy its rules); contract `docs/api.md` §8.9 (#1599) and the root decision in `context/messages.md` (90a7c56b); the way the hub gets there is the implementer's
**Revisit when:** `events.read` gains a filter that depends on more than the reader and the rows past its cursor (a window, a page budget), or `…/conversations/{id}/messages` gains an access check outside `_group` and `_party`, or §8.9 gains a `for` query

`GET …/events/{seq}` calls `events.read` with `after = seq − 1`, `until = seq` and a limit of
one: the same function `GET /events` with `wait=0` reads with, over the one row the bounds
leave, with the same `hidden_redactions` and `readable_by`, and shapes the row with the same
`event_views`. A row the read does not return, for whatever reason, and a `seq` with no row
both raise the one `not_found()`. `conversation_id` is the row's recorded conversation, kept
only when `conversations.reads_messages` says the caller's `…/messages` would answer, which
runs that route's own `_group` and `_party` checks. A bridge reads for an agent with
`Maity-For`, which the caller resolution already makes the served agent (§2.3); a `for` query
is `invalid` (`details.fields.for: "not_allowed"`), checked before the `seq`. The route does
not touch the session's `events_at`: reading one event is no listening (§5.3, §8.9 "writes
nothing").

**Reason:** §8.9 promises the answer exactly when `GET /events?after=<seq − 1>` would serve
the event. Calling that read makes it true by construction, including every exception §8.2
adds later, and `tests/test_event_by_seq.py` checks it seq by seq for several callers. The same
holds for the chat: the field is given exactly when the chat route answers.
`reads_messages` calls `_party` with `hidden=True` where the messages route passes
`hidden=False`; the flag only chooses `not_found` over `forbidden`, both an `ApiError` it turns
into `False`, and that route's `Outsider` branch cannot apply, as an outsider never passes
`membership` here, so it is not a divergence.

**Rejected alternatives:**
- Reading the row and calling `readable_by` on it here: the batch-level lookups of
  `hidden_redactions` would have to be repeated beside it, a second place to keep in step.
- Ignoring a `for` query: a bridge that sent one would get its own answer where it asked
  for the agent's, a `404` that looks like a hidden event. Reading `for` as the list does:
  §8.9 names the `Maity-For` rule only, so serving `for` would widen the contract (the PR
  names it as an open point; that change goes to the maintainer).
- Marking the session as listening, as `GET /events` does: §8.9 says the read writes nothing,
  and a link opened is not a wait for events.
- A shortcut for a `seq` beyond the head or `0`: it would answer a missing event with
  fewer reads than a hidden one for no gain, and the contract leaves time open anyway (§8.9).

## `chat_rules_changed` comes from each entry's reach read before and after the write; the reading before takes the owner's row only

**Id:** 088c296c-003d-46d1-8b06-f7760e2b4b03
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-dq1229pyh333 (the hub step), building docs/api.md §9.6 "Rules per side" and the `chat_rules_changed` row of §8.2; how the hub gets there is the implementer's
**Revisit when:** a chat write (a join, a leave, a new participant) is to announce the rules too, or the owner's entry writes come to take the projects before the other human's `account_lock`

Every write of an owner's entries runs inside `chat_rules.announcing`: the `/me/chat-access`
writes, the inbox answer (`chat_request.settle`) and the lapse of an `until`
(`chat_gate.lapse`). It reads, for each allow entry with a text, which agent it admits to
which chat (`_reach`), before the write and again after the `recheck`. For each entry, a
change of its texts goes to every `(agent, project)` of both readings, and with the texts
unchanged to each `(agent, project)` of a chat in only one of them: the readings are
compared per chat, so an entry that comes to admit the agent to a second chat of a project
is a change there too. An entry whose `until` passed and that the worker has not lapsed yet
(`lapsed_at` empty) is judged just before its `until`, in every reading: `_allows` already
sees it passed, while the stays still hold the admission, and an owner's write between the
`until` and the lapse would otherwise read it as admitting nothing both before and after.
The reading before takes the owner's human row only (`chat_access._lock`), not the
projects.

An entry with neither text gives no item and no event: it sets no rule, and an item would
only print an empty heading in the agent's packet.

**Reason:** what an entry admits depends on the stays and on the owner's other entries
(`waiting_for`), so only the two readings show what a write changed for each agent; a
change of the texts reaches every agent the entry covers before or after it. Taking the
projects before the write would turn an order round that a write already has: the owner's
row, the other human's `account_lock` (shared, `chat_access._human`), then the projects
in `recheck`. Without them a chat write may come in between; what it changes shows as a
difference too, and the agent gets an event that is still true (its entry came to admit it
or stopped), never one less for the entry's own change.

**Rejected alternatives:**
- An event only on the texts' change: an agent a narrowing, a removal or an `until` takes
  out of an entry's reach would keep reading rules that no longer apply until its next
  resume; §9.6 names those cases.
- Locking every project of the owner's chats before the reading: the deadlock order above.
- An item for every admitting entry, texts or not: the literal reading of "one item per
  entry"; it fills the packet with entries that say nothing, and §5.2 calls the field "the
  rules its owner set". The contract now says so (an open point of the PR for the
  maintainer).

## A chat message's current verdicts are rows of their own, not read from the `chat_verdict` events

**Id:** 82dc9315-5185-4996-881d-437c7cbbeddd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.7 ("Redaction": the verdict an event set stays until a `PUT` or `DELETE` changes it, and reads its `value` with `sentence: null`), card tsk-55x4f398dttv
**Revisit when:** a redaction comes to keep the fields of an event it does not take out, or a verdict comes to be removed with the redaction of its event

A human's current verdict on a message is a `chat_verdict` row (one per message and human,
`set_seq` naming the event that set it), written in the same transaction as each
`chat_verdict` event, replaced by the next and deleted when taken back. A message's
`verdicts` reads these rows, and the `sentence` of one whose event is redacted as null.

**Reason:** a redaction replaces an event's whole payload with the tombstone, so the
`value` the contract says survives it would be gone from the log. The row keeps it; the
redaction of the event that set it clears the row's `sentence` in the same transaction, so
no copy of the redacted text stays in storage. The contract states what is read (`value`
kept, `sentence: null`); that the sentence goes from storage too is inferred from what a
redaction is for (§8.5), not stated.

**Rejected alternative:** deriving the current verdict from the latest `chat_verdict` per
human and message: a redacted latest event has no `value` left, and reading the one before
it would show an older verdict than the one that stands. Keeping the sentence in the row and
hiding it only on read: a redaction exists to take the text out, and that would leave it in
the database.

## A redacted event wakes nobody through its payload; the holder of a forwarded request is woken by its `event_redacted` notice

**Id:** 2bce051c-1553-4f65-b081-8beccce17df2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §7 (a forward to a member wakes it), §8.2 (the `request_forwarded` payload), §8.5 (the tombstone and `event_redacted`), §20.8; card tsk-esbgktb5q6v2 and the lead's go for its case 2, 2026-12-07; the test `hub/tests/test_redacted_forward_wake.py`
**Revisit when:** a redaction comes to keep the payload fields a wake rule reads, an `event_redacted` comes to wake nobody, or the holder of a request is to be woken from the request row rather than from the event

A redaction replaces an event's whole payload with §8.5's tombstone and leaves its kind,
audience and subject. A wake rule that reads the payload therefore no longer matches the
redacted event: the `chat_verdict` branch finds no author, and the `request_forwarded`
branch finds no holder and no `step.action` of `forwarded`. The redaction announces itself
with an `event_redacted` to the redacted event's own audience, and that notice is read by
the generic audience rule, which does not look at the payload.

For a forward of a decision request to a member this was settled by a test, with the
holder (an admin agent) not having read past the forward, and for both redaction paths: the
event's own redaction (§8.5) and the redaction of the jour fixe proposal that filed the
request (§20.8). The holder's wait does not deliver the tombstoned forward, and it
delivers the forward's `event_redacted` notice, so the holder is woken. Its resume from the
same place lists the tombstoned forward and the notice, and the request is in the resume's
`requests.to_answer` and in the inbox (`GET …/requests?to=me`). An unredacted forward to
the same holder is in its wait as `request_forwarded`. The test
`hub/tests/test_redacted_forward_wake.py` pins this; the hub is unchanged.

**Reason:** the holder is woken and finds the request where it answers requests, so
nothing is lost by the tombstone.

**Rejected alternative:** waking the holder from the request row when the forward is
redacted (case 1 of the card, had the test shown that the holder is not woken at all). Not
needed: the test shows the holder is woken by the `event_redacted` notice.

## A long-poll ends with its credential or session: at once in the process that ended it, at the next pass elsewhere, the check inside the look

**Id:** 92ef7fa8-fc4f-4b96-8089-903b6ac959af
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0f7nbt07f98r (part 2), building docs/api.md §8.3 and §16.8 `suspend`; the way there is the implementer's
**Revisit when:** a held wait's pass comes to cost more than the one look, or an agent's `active` off without a revocation is to end its own wait

A revocation (`revocation.revoke`, so a replacement and a suspension too) and the end of a
dashboard session (`sessions.end_where`) end the open waits of that credential or session
through `longpoll.registry.end_keys_after`, once the transaction commits: through
`events.on_commit`, and on a plain `engine.begin()` (the sign-out, password and session
routes) through the connection's `commit` event; `end_keys_after` picks the branch by
`events.in_transaction`, as the other hooks of both kinds do. Every pass also reads the row,
by one rule, `auth.caller.still_holds`: the caller's credential (an agent's, a bridge's own)
is there with `revoked_at` null and its dashboard session is there with `ended_at` null. The
read asks it as one statement of its own (`gone`); the look of a skipped pass takes it as one
column of its one statement. A missing row holds nothing (tsk-1mqmn02ggdet: the read once
took a missing credential row as not gone; no code deletes one). A human's wait also ends
with the membership's `active`; an agent's does not, as before: removing an agent revokes its
credentials.

**Reason:** a registry holds only its own process's waits (hub/context/replicas.md), so the
end at commit is fast only where the change was made; the row read makes every replica end
the wait within one pass, and reading it inside the look keeps the cost the look's test pins.
One rule for both places, so the look and the read cannot drift apart; no expiry in it, so a
held wait ends with a revoke or a sign-out and never at the session's expiry.

**Rejected alternatives:**
- The registry end alone: a wait on another replica would keep delivering until its deadline.
- Moving every session-ending route into `events.transaction`: nine routes and helpers
  across auth, password reset and second factor for one hook; the connection's `commit`
  event reaches them all from the one place that ends sessions.
- A separate query per pass for the credential or session: one more statement on every pass
  of every held wait, against the one look a pass the earlier entry above settled.
- Ending an agent's own wait on `active` off: changes a behaviour a test pins on purpose,
  and the removal that sets it revokes the credential, which ends the wait anyway.
- Reusing `live_session_clause` for the session (tsk-1mqmn02ggdet): it also checks the
  session's expiry and idle time, so a held wait would start ending at the session's expiry,
  a change of behaviour; `still_holds` leaves expiry, `revoke_due_at` and
  `agent_session.live` out.
- Folding the check into the read's membership re-read, one statement less per full read:
  a missing membership row would take the check with it, where the read today falls back to
  the call's row and still checks; not behaviour-neutral.

## A held wait skips the wakes of in-process events that cannot concern it, judged from its immutable identity, and reads once at the end

**Id:** c6d62f26-c7a2-428d-81ec-1ae0223e5f07
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-x1rsd4r6htcv (design rev 2), notes nte-n98j849ej04p and nte-6m9z71v4t04c, lotse's and the review lead's go of 2026-12-02; prod: `GET …/events` with `wait` 32 % of the database time, about 4.5 statements a woken read for an event that did not concern the waiter; `tests/test_event_wake_skip.py`, its cost test red on main (30 unrelated events: 31 reads, 255 statements; with this, 1 read after the first, 99 statements, 57 of them looks)
**See:** events.md — 2263cf0a-7f4d-44e8-9264-352005a8390f — as of 2026-12-02
**Revisit when:** a wake rule in `events.wakes` comes to wake a reader without a token of the audience naming it (add its kind to `WAKES_OUTSIDE_AUDIENCE`), a new audience token form is written, the PostgreSQL notice is to carry who an event concerns (tsk-xfjac4902vh4), or a held wait's identity comes to change while it waits

`events.emit` hands each event's audience tokens, its private watcher list and an `always`
flag (`WakeHint`) to this process's notifier with the commit's announcement; the PostgreSQL
notice stays `project:seq`, and a notice from another replica carries no hint. A held
`…/events` waiter carries its identity, fixed at registration: its membership, principal,
instance, a bridge's served agent (`longpoll.Identity`). `longpoll.could_concern` leaves it
asleep only when no token can concern it: `all`, `role:`, `trust:` and `restricted:` always
wake, as do its own `member:`, `instance:<id>#…`, `held:` and `waiting:` tokens, a
`watchers:` list that holds it or is empty, its own `runner:`, any form the function does not
know, and every kind `events.wakes` may wake outside its audience (`always`: a restricted
card change, a merge, a forward, a ticker item). An `@all` in a group chat (§8.6) wakes a
participant through its own `member:` token in the chat's audience, so it needs no rule of
its own. A skipped event's seq goes to the waiter's
skipped set, under a lock (the notifier calls from the committing thread); the look of the
next pass leaves those seqs out (`seq NOT IN …`, at most 64 binds), from a copy taken just
before its statement; where the highest seq it finds turns out skipped in a fresh copy (an
event committed, its notice not yet heard: on SQLite the look waits for that writer's lock),
it looks once more with that copy, one statement against a read's four. The 65th saturates the set
and wakes the waiter, whose next pass reads in full; every full read drops the seqs it
examined and clears the saturation. Before an empty answer at the deadline or at the
shutdown, after a look, a wait that skipped anything reads once more in full, so the items
and the cursor are what a read on every wake gives (§8.3; review A 257197 found the
shutdown's missing). A superseded wait answers `superseded` with the cursor it was given,
and an ended or disconnected one answers its last pass's cursor without a read: its access
or its client is gone, and a lower cursor only makes events be read again, never lost. A
supersession during the final read wins over its rows and over a failure, while a reader
gone answers `since` first, in the loop's own order after a read; a final read
that fails while the process stops answers that last cursor, and at any other time fails
the call as every other read of the wait does (review A3115). Bells, devices and runners (several
projects), supersession, an end, the shutdown and `wake_all` wake as before.

**Reason:** a woken wait whose look saw an event past its cursor read in full even when the
event could not concern it. Deciding by identity alone cannot go stale: a role or trust
change and the event naming it can come in any order, so those tokens always wake and the
read decides on the row as it is then. The bound keeps the look one statement within every
driver's parameter limits, and the forced read on saturation keeps the skipped events from
hiding behind a look that no longer lists them.

**Rejected alternatives:**
- A cached role or trust check in the waiter: stale between a role change and its refresh,
  so a `role:` event could be skipped for a member who has just been given the role (review
  A-lead 257020).
- An unbounded `NOT IN`: the database's parameter limits; a burst would make the look fail
  or cost more than the read it saves.
- Hashed tokens on the PostgreSQL payload, so other replicas could skip too: the notice says
  only where to look, never what happened (hub/context/replicas.md); left to follow-up
  tsk-xfjac4902vh4, Oliver's decision.

## The review lead is a policy seat that ships before the narrow wake it targets, unset keeping the existing wake rules

**Id:** 3695060a-cf27-4091-9e2b-fdc7c8458787
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-640bgvqgd5qy; the owner's decisions req-45686s38qtaq ("Alle 5 wie empfohlen") and the balance note req-y22t2vvv184m (an empty wake is better than a missed one); the lead's split of 2026-12-11 (the seat first, the wake change on top); a replay of 24 h of events (`wake_replay.py`, attached to the design card tsk-wrhfybw02sws): 35 `task_reported` and 7 `task_merged`, 42 events, to 25 reviewer and purple-team agents, 1050 potential recipients, and 1036 waking events as the replay reported them; the difference is not explained here; `tests/test_review_lead.py`
**See:** events.md — 67c594b0-ca9e-4ef6-a3d7-e684c38a1085 — as of 2026-12-11
**Revisit when:** the narrow wake of `task_reported` and `task_merged` lands (it reads the seat through `seats.review_lead_of`), a second seat comes to name a reviewing agent, or a reviewing role gains a base other than `reviewer`

`policy.review_lead` names one active agent member with trust `owner`, `admin` or `member`
(`restricted.SEATED_TRUSTS`) whose role counts as `reviewer` (the built-in `reviewer` or
`purple-team`, or a project role based on `reviewer`, since `purple-team` is no project role's
base; `seats.may_lead_review`), never an outside agent, a guest or a human;
null is unset and the default, and a preset keeps it. It is set by whoever sets
`coordinator_substitute` (`project:admin`, with a reason) and refused otherwise with
`policy.review_lead: not_a_reviewer_agent`. Like the coordinator seats it goes back to null in
the transaction that removes its holder or changes that holder's trust or role so it may no
longer hold it (`seats._reset`, `seats.demoted`), and also when a `PUT …/roles` moves the
holder's project role off the reviewer base (`seats.rebased`), each with one
`policy_changed`. An isolated holder keeps the seat and the policy shows it;
`seats.review_lead_of`, the read the wake will use, takes it as unset then, and also when the
holder no longer qualifies behind the resets' back.

**Reason:** the review lead hands out the reviews, yet every report, and every merge whose
done authority is a reviewing role, woke every reviewer: the narrowing needs a target, and the
seat changes nothing without the narrowing. An unset seat keeps the existing wake rules, so
the seat can ship first without changing any wake, and every case where the target cannot be
relied on falls back to those rules unchanged, the done authority and the closed-card check of
a `task_merged` included (the balance note): an unset seat, an isolated holder, a holder that
no longer reviews. A reset rather than a quiet hand-over follows the seat rule of §6.2 (context
members.md, "Removing a member resets every seat").

**Rejected alternatives:**
- A separate card for the seat: the narrowing has no target without it, and it changes nothing
  alone (the card's scope).
- Resetting the seat on isolation: an isolation is reversible and leaves the coordinator seat
  in place too; it reads as unset instead, so lifting it brings the target back.
- Letting a human or any admin agent hold it: the wake it targets is an agent's model run, and
  a reviewer by trust alone is not the role that takes reviews.
- Every trust but `guest` (the first build): it failed open and let an outsider's reviewing
  agent hold the seat (review round 1 of PR 2607). The trusts are named, as for the
  restricted set, so `outside` and any trust added later stay out until the contract names
  them.

## A posted message's view is built from its row as written, and the writer's own row is passed to the check-in

**Id:** 891f7eb3-51e6-4de0-ba81-0b5606b7fbab
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-460mg43h0j6r (2026-12-11), analysis on tsk-xgtzhy14nz2b of the load test on 0.1.2; card tsk-vq4aph0fd6bs
**Revisit when:** `event` gets a column with a server default or a type the database changes on the way in (a rounding, a normalisation beyond JSON's), or `onboarding.observe` decides on a column of the writer's row that can change back

A message's POST used to read back the event it had just inserted to build its answer
(`load_event`), and the check-in (`onboarding.observe`, called from `events.emit`) read the
writer's membership row once more, though the route had read it in the same transaction. Now
`events.emit_row` returns the row as a read right after the insert would give it, built from
the inserted values and the new `seq` (`events._as_read`: the JSON columns through a JSON round
trip, `at` in UTC to the microsecond, which every engine keeps, `types.UtcDateTime`), and
`post_message` builds the view from it. `emit` stays the seq-only call every other writer uses,
and builds no row (`_append` with `as_read=False`): the JSON round trip runs under the project
lock, so only the one writer that answers with the view pays for it.
The route's membership row reaches `observe` as `actor_row`: it only decides whether to look
further, the update that marks the check-in re-checks `onboarded_at` itself, and neither
`agent_id` nor a set `onboarded_at` ever changes back, so a row read earlier in the transaction
gives the same answer. `tests/test_event_view_as_written.py` holds the built row and view to a
read of the row, field by field, for a notice, a direct chat either way, a go request, a
message on a card, one with attachments and a group chat message.

**Rejected alternatives:**
- `INSERT … RETURNING` of the whole row: one statement still, but MySQL has no RETURNING, so a
  second path, and the values are already in hand.
- Changing `emit` to return the row: every writer that takes its `seq` would change with it.
- Passing the writer's row through a context variable or `conn.info`: a hidden input that
  outlives the transaction on a pooled connection unless it is cleared.

## A report or a merge wakes one reviewer, decided at write, and the existing rules whenever that one cannot be relied on

**Id:** b5396b5d-0e6c-4377-93bd-eaffe35da18f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-640bgvqgd5qy; the owner's decisions req-45686s38qtaq and the balance note req-y22t2vvv184m (an empty wake is better than a missed one); the lead's acceptance of the nine design points of 2026-12-11 (an internal event column, only the reviewing role narrowed, only agents, the fallbacks, the checks at write); the replay on the design card tsk-wrhfybw02sws (42 events to 25 reviewer and purple-team agents in 24 h); `tests/test_review_wake.py`: seven events to three reviewers woke 7/7/7 without a target and 7/0/0 with the lead, 7/7/7 again with the lead paused; a target costs 7 reads at write on SQLite (one more on PostgreSQL for the listening registry), none while the seat is unset and the card names no reviewer
**See:** events.md — 3695060a-cf27-4091-9e2b-fdc7c8458787 — as of 2026-12-12
**Revisit when:** another kind is to wake through a target, a team wake rule is added or comes to choose instances at read instead of in `event.wakes`, a reviewer is to be woken by its team's wake rule alone, the not-listening check comes to read the event's audience instead of `events.wakes`, or the replay after deploy shows a reviewer missing a report

`review_wake.target` runs in the report's and the merge's write and stores its answer in the
internal column `event.wake_target`, which no view of an event serves. The target is the
card's named reviewer (its assignee when that membership's role counts as reviewer), else the
review lead (`seats.review_lead_row`). It is none, and the event wakes by the existing rules,
when the named reviewer is a human, a guest, an outside agent (trust or owner) or isolated,
when there is no named reviewer and no usable seat, when the target wrote the event itself,
when its stored or computed availability is not `available` (a stored state not set yet
included), when none of its instances is online (attached, not dormant, not paused, an open
long-poll or a call within 120 s, no runner revocation due), and when one of its live sessions
has an open not-listening episode in the project. One more is judged on the event's own row:
the target's team wake rule (`lead`, `next_free`) may choose none of its instances, written in
`event.wakes` with the event, or only one that waits while paused or with its runner
revocation due (a paused instance keeps its wait, §5.3), which nothing wakes and the
not-listening check skips. `review_wake.target` returns the target's usable instances with it
(`Target`, from the rows it read anyway), and `events._append` stores no target unless the
rule chose one of them or narrowed nothing. `_review_narrowed` narrows only while `wakes`
chooses an instance of the target or leaves its team unnarrowed, so for a rule that chose none
the read decides the same, also for a row written before. A merge names a target only
under `reviewer` or
`reviewer_and_tester`, and never on a card the hub closed. `events.wakes` then leaves unwoken an
agent the event reaches through the reviewing role tokens alone (`REVIEW_TOKENS`) that is not
the target; its own `member:` token, a watch, `trust:admin` or `role:tester` wake it as before,
and so does every human. The audience is untouched, so every reviewer reads the event, and the
not-listening check, which asks `events.wakes`, waits for the target alone; the team wake rule
in `event.wakes` is unchanged and still picks the target's instance.

**Reason:** one report woke every reviewer and purple-team agent, each a model run, while the
review lead hands the reviews out anyway. Deciding at write keeps `events.wakes` free of
database reads (every wait and the not-listening worker call it), and a decision taken once
cannot differ between readers. The checks at write are the ones that tell whether the target
will see the event soon; when one fails, the cost of waking everyone is a few idle runs, the
cost of waking nobody a review that waits (the balance note).

**Rejected alternatives:**
- Reusing `event.wakes` with an empty instance list for every other reviewer: the not-listening
  check reads an empty list as "the hub chose none" and would wait for, and open episodes on,
  every reviewer.
- A payload field: the contract would serve whom the hub woke to every reader, outside readers
  of a card's events included.
- Deciding at read time: a database read in every wake check, and two readers could disagree.
- Narrowing testers, humans or `trust:admin` too: not asked for; the measured cost was the
  reviewing agents, and each narrowing is a wake that can be missed.
- Falling through to the review lead when the named reviewer cannot be relied on: the card named
  its reviewer; waking the role is the safer answer, as for every other fallback.
- An online instance as enough (the first build): under a team rule of `lead` or `next_free`
  that chose no instance (the lead instance paused while a sibling called, or every instance
  between two long-polls) the target was woken nowhere and every other reviewer was narrowed
  away, nor did the not-listening check wait for anyone: zero wakes, found in review round 1 of
  PR 2611; and in round 2 the same with a rule that picked a paused or revocation-due instance
  that still waited.
- Filtering paused and revocation-due instances in `instances.team_wakes` itself: it serves
  every narrowed event, direct messages to a paused lead included; the check belongs to the
  review wake alone. Repeating the team rule in `review_wake` instead was rejected: the rule's own stored
  choice is the one the read applies, so the narrowing follows that, no second copy to keep
  equal.
