# Notifications

How the hub derives a human's notifications. What they are and why they exist in three
stages is in the root `context/notifications.md`.

## The hub's own words live in one catalog per language, read through one rule

**Id:** 5fa1d7c2-8e34-4b6a-9c07-1d3e8f20ab46
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ya56x9gx986r, 2026-11-02; docs/api.md §6.2; review of #1111
**Revisit when:** a language needs plural forms in a hub text, or a translation changes a placeholder

`text_language.text_language` picks the language (chosen interface language, else `language` when it is one
of the ten, else `en`); `catalog.section` reads `words/<lang>.json`, English under any key without a
translation. Mails, link pages, bell titles and the public pages' frame all go this way, so adding a
language touches no module. Sentences are whole keys with placeholders; none is built from pieces, which
is why the second-factor mail has one key with its link and one without.

The loader builds its table of catalog files from the fixed interface language tags. Looking up a
tag in that table keeps the choice of files inside the loader, even when a new caller supplies the
language. A missing file still counts as an untranslated catalog for the English fallback.

`language_of` passes over a language without words for its section yet (`catalog.speaks`): a person who
accepts `fr, de` reads German rather than English until the French arrives.

What each translation follows lies in `hub/words-meta/`, beside the package and not in it, and is written by
`make -C web fixtures` as for the dashboard's catalogs (`web/tools/check.py`): a changed English marks its
translations out of date, a note until `make release-check` makes it a finding. A separate tool for the hub
would repeat the same rule; a hub test would stop every change of an English word.
After a change of these words run `make -C web fixtures`, or the web job is red on the stale meta file.

**Rejected alternatives:**
- Keeping a dict per module: eight places to translate, with the fallback repeated in each.
- Reading `interface_language` at each call site: the fallback would be repeated a dozen times.
- `language` as the unconditional fallback: it reads `en` for everyone who never set it.
- Translating the API's messages too: §6.2 keeps them English, a client goes by `code`.

## The text language is a module of its own, not part of `languages.py` or the notification settings

**Id:** 0ea8c13c-857d-4155-b004-688023ec140d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-xx108ajy287x item 16 (clean-up audit tsk-hgnbapyw7hnh, area 12); the lead's go on the design, 2026-11-18
**Revisit when:** the language a human is written to is stored anywhere other than `human.interface_language` and the notification settings' `email.language`
**See:** notifications.md#the-hubs-own-words-live-in-one-catalog-per-language-read-through-one-rule — 5fa1d7c2-8e34-4b6a-9c07-1d3e8f20ab46 — as of 2026-11-18

`text_language(conn, human_id)` lives in `maity_hub/text_language.py`, beside `languages.py`, and
imports only the tables and `languages`. It reads the two stored values directly: the interface
language chosen, and `email.language` from the notification settings row, read as English when it
is not stored, which is the settings' default. Every module that writes to a human in their
language (the mail factor, the second-factor reset, sign-in and password-reset mail, mail-link
pages, the bell, reports, the subagent instruction, the address mails) imports it from there.

**Reason:** it used to be `notifications.preferences.text_language`, so every mail-sending module
imported the notification settings only for the language, and the bell (`items.scope`) needed a
function-local import against the cycle. The address lifecycle, which moves out of
`preferences.py` next (item 16b), needs the language too, and would otherwise import
`preferences` back.

**Rejected alternatives:**
- Into `languages.py`, as the audit proposed: `languages` is data with no hub imports, and
  `preferences` imports it already. Reading the settings from there would turn it into a module
  that depends on the notifications, and a cycle.
- Keep it in `preferences.py` and read the merged settings (`_merged`): the defaults merge gives
  the same answer for this one key, but it ties every caller to the whole settings module.
- A function-local import in each caller: the workaround this card removes.

## The address lifecycle is a module of its own, beside the settings it shares a row with

**Id:** 5829e0a1-b0f5-4ce0-9452-e5402f2a9ef8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-xx108ajy287x item 16 (clean-up audit tsk-hgnbapyw7hnh, area 12, finding 16); the lead's go on the design, 2026-11-18
**Revisit when:** the address moves out of the `notification_settings` row, or the settings start to need something of the address beyond its row
**See:** notifications.md#the-text-language-is-a-module-of-its-own-not-part-of-languagespy-or-the-notification-settings — 0ea8c13c-857d-4155-b004-688023ec140d — as of 2026-11-18

`notifications/address.py` holds the settings row (`row_of`, `verified_row`) and the
address's whole lifecycle: setting and removing it (`change_address`, `apply_address`), the
verification link and its limits, the claim of one account per address (`verify`,
`claim_verified`, `has_verified_address`), the change held for approval (`held`,
`decide_held`), the notice to the old address, and voiding a pending address at a new
password. `notifications/preferences.py` keeps the settings: the defaults and their merge,
validation, `view`, `patch` and the unsubscribe link. `patch` hands an address to
`address.change_address`. `address` never imports `preferences`, which
`tests/test_mail_module_boundaries.py` checks for every import, a function-local one too.

**Reason:** the verified address is account identity (a sign-in factor, §2.6.3, and where
security mail goes), not a notification setting. The file had grown to about 900 lines,
more than half of them the address. Sign-in, the second factor, registration, the CLI and
password reset imported the notification settings only to reach the address.

**Rejected alternatives:**
- Keep `row_of` in `preferences` and import it from `address`: `preferences.patch` calls into
  the address, so the two would import each other.
- `auth/address.py` or `account_address.py`: the lead chose `notifications/address.py`. The
  row is still the notification settings' row, and the name sits next to `preferences.py`.
- One pull request with 16a: about 25 files moved without a local test run, so it went in two.

## Items are derived on every read from 30 days of the human's projects, with the relations as they are now

**Id:** e29065f2-c5d3-43dd-9209-f7f30b67269a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.1, §18.2; the implementation of tsk-32jx98jzne6z, part N1, 2026-10-23; body rewritten to the code of 2026-11-15 (card tsk-y5hkg2ztvwq9, item 11)
**Revisit when:** `GET /me/notifications` or its long-poll gets slow for a human with many busy projects, or a source of items gets a stored row per notification
**See:** https://github.com/oliver-zehentleitner/maity — d2d3356f-7a73-4e77-ac7c-3e04b07c2517 — as of 2026-10-23
**See:** notifications.md#a-page-of-the-bell-is-cut-from-items-derived-only-as-far-as-the-page-reaches-no-cache — 24ca001c-ff28-4df3-8af1-ba6ef6d567b6 — as of 2026-11-15
**See:** notifications.md#a-messages-possible-recipients-are-written-with-it-to-notification_recipient-the-bell-reads-them-by-index-instead-of-matching-json-text — fc79a4a6-4b27-40f3-abd9-e7edb7ddd066 — as of 2026-11-15
**See:** notifications.md#a-membership-stores-where-its-notifications-begin-joined_seq-the-bell-no-longer-finds-it-in-the-event-log — ed1bae10-a417-4c3e-881e-617cf0b3b805 — as of 2026-11-15

A notification is not stored: every read derives it from the events of the last 30 days of
the projects the human is an active member of, since the membership began, of the kinds that
can make an item (since the maintainer's narrowing of 2026-10-26, root context,
notifications.md: messages, `mentioned`, the request events and the jour fixe's), and from
the human's account records. `_classify` decides each one (`inbox` over `mention` over
`chat`) against what the human may read now. A request's relation to the human (addressee,
holder, asker) is the request's as it is when the item is read.

How much is derived depends on the reader:
- The bell reads only what its answer needs: a page from `items.derive_page`, which derives
  each source only as far as the page reaches (24ca001c); the counts from `items.count_items`,
  the mentions and the security and open inbox records; the pinned alerts from
  `items.pinned`, account records alone.
- Message candidates come from `notification_recipient`, written with each message (fc79a4a6),
  and where a membership's items begin from `membership.joined_seq` (ed1bae10). Both only pick
  rows; whether a row is an item is still decided at read time.
- The full `items.derive` is read only by the notification mailer, which needs every unread
  item of the window, and by `POST /me/notifications/read`, which marks a choice among them.

What is stored besides the events is bookkeeping, never an item: the read marks
(`notification_read`, the chats' own marks, `read_at` on records), the candidate rows and the
join position above, and what the mailer has sent. A held long-poll looks again every 0.5
seconds and compares a stamp before it derives (06563fc8); which wait of a session is current
crosses replicas through the wake-ups (replicas.md 7c2e91d4).

**Reason:** §18.1 asks that an item never shows more than the human may
read at the moment it is read or mailed. A view computed when read
meets that by construction. Stored notifications would need every
membership end, redaction and permission change to find and withdraw
them. The rows the bell reads by index now are candidates only, so they
can be stale (a redaction, a membership ended) without showing anything:
the exact test stays at read time.

**Rejected alternatives:**
- A notification row written per human and event at emit time: faster
  reads, but every later change of what the human may read would have to
  chase the rows.
- Relations frozen at the time of the event: a request forwarded away
  would keep producing items for a human who no longer holds it.

## Positions are sealed under a key derived from the instance key, else a random key the hub stores

**Id:** bb74a85e-1bd2-40ee-8c13-5a9ab7eaa74f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.2 (the opaque position, #257); the implementation of tsk-32jx98jzne6z, part N1, 2026-10-23; re-checked when the key rotation came (card tsk-xa7wf47nw7r6): kept, the lead's decision, 2026-12-03 (seq 261060)
**See:** secrets.md#the-instance-key-is-rotated-by-reading-with-the-old-key-next-to-the-new-one-and-maity-hub-rekey-reseals — bdbdb2e1-5ae2-4886-94ff-489b70425dbf — as of 2026-12-03
**Revisit when:** the contract's position rules change

A position is JSON `{v, p: {project id: seq}, a: record}` sealed with
AES-256-GCM, a random nonce in front, the human's id and
`notifications.position` as associated data, base64url without padding.
The key is HKDF-SHA256 of `MAITY_SECRET_KEY` with that purpose as info.
Without an instance key, the hub makes a random 32-byte key at first use
and keeps it as `notifications.position_key` in `instance_secret`, until
an instance key is set (then it is removed, `secretbox.prepare_fallback`). That
value is not sealed, since there is nothing to seal it with. Past 4096
characters the vector is stored in `notification_position` and the
position is a sealed `{v, h: handle}`, which looks like any other
position. The row is written just after the bell's snapshot, not inside it
(notifications.md 40b6f020). During a key rotation a position opens under either key
(secrets.md bdbdb2e1).

**Reason:** the contract makes positions independent of whether an
instance key is set. A stored key protects what the seal is for, a
forged or borrowed position, since whoever reads the database reads the
notifications anyway. Putting both forms under the same seal keeps the
form invisible to the client.

**Rejected alternatives:**
- A plaintext position with an HMAC: it would show the client the
  project ids and numbers, which the contract keeps from the holder.
- The random key in a new table of its own: `instance_secret` already
  is the place for values no setting may serve.

## The bell reads in a snapshot that only reads; its position writes run after it

**Id:** 40b6f020-ac39-46ed-b401-2ec745bda458
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's decision on the go request of card tsk-y28bbchxntt7 (seq 327017), from a finding in the review of #2838; `routes/notifications.py` `_snapshot`, `notifications/positions.py` `Later`
**See:** notifications.md#positions-are-sealed-under-a-key-derived-from-the-instance-key-else-a-random-key-the-hub-stores — bb74a85e-1bd2-40ee-8c13-5a9ab7eaa74f — as of 2026-12-24
**See:** persistence.md#a-transaction-that-only-reads-takes-no-write-lock-on-sqlite — 465ebcb0-2264-41e3-9370-ac9ff49fc9c6 — as of 2026-12-24
**Revisit when:** the bell's snapshot has to write something other than a position, or retention stops keeping a stored position by its last use

The bell's three snapshots (the list answer of `GET /me/notifications`, the choice and the
counts of `POST /me/notifications/read`) open `db.read_snapshot`: REPEATABLE READ on the
server engines as before, and on SQLite a read transaction under `query_only` that holds up no
writer. Two position writes were inside them: `positions.issue` stores a vector past the cap as
a handle, and `positions.read` writes the last use of a handle it opens. Both now go to a
`positions.Later` and run after the snapshot, and only when there is one to write: for the list
in a short write transaction of their own, for a mark first in the marks' own transaction. The
handle's id is chosen in the snapshot, so the position the answer gives is the same. Every use
of a handle still moves its last use: each `after` and `up_to`, in every answer, a held
long-poll's re-derivations included, each handle once per answer. A failed answer writes
nothing, as its rolled-back snapshot did before.

The touch must match its row before the position counts as opened: the hourly sweep can
delete a handle unused for 30 days between the snapshot's read and the touch, and a touch of
no row would let the answer succeed while the position no longer opens on its next use (review
of #2840). Then the call answers the position that does not open (`invalid`, `{after|up_to:
"position"}`), as if the snapshot had not found it, and its transaction rolls back, so an
`up_to` marks nothing. A retry on a fresh snapshot would find no handle either, so it would
reach the same answer.

**Updated 2026-12-24 (tsk-v24ckjtyg35t):** the held loop's checks between its answers,
`unchanged` (the look on every pass) and `still_live` (before a superseded wait answers), only
read, so they open `db.read_transaction`: on SQLite no writer is held for a held bell's look,
and on the server engines it is `engine.begin()` at READ COMMITTED as before. Their reads need
no one moment beyond what SQLite's transaction already gives: the look is one statement, and
`quietly_moved` reads only past the positions that look returned.

**Reason:** the bell is the hub's hot path, opened by every dashboard and held by its
long-poll, and with `BEGIN IMMEDIATE` each answer held SQLite's one writer for as long as it
derived, as the read routes did before 465ebcb0. Retention keeps a stored position 30 days
after its last use, so the touch cannot be dropped. Moved after the snapshot it takes the
writer for one short statement, and only for a human whose position is stored.

**Rejected alternative:** keeping the list answer and the choice on `db.snapshot`, the counts
alone on `db.read_snapshot`, and recording why: the smallest change, but the bell would go on
holding SQLite's writer for every answer, for the sake of two writes most answers do not make.

## A held long-poll compares a stamp before it derives again, and full answers run a few at a time

**Id:** 06563fc8-cd5c-4820-b089-9d233f3d44b8
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** inferred
**Source:** production incident 2026-10-26 (hub not ready, connection pool timeouts), analysis from the code and the incident log
**See:** notifications.md#items-are-derived-on-every-read-from-30-days-of-the-humans-projects-with-the-relations-as-they-are-now — e29065f2-c5d3-43dd-9209-f7f30b67269a — as of 2026-10-26
**Revisit when:** derive no longer runs per-row queries, or the long-poll waits on commits instead of looking

The hub was not ready for about a quarter of an hour. The pool ran out at a low request
rate. The likely cause was that every held notifications long-poll ran the full answer every
half second. The full answer derives every item of 30 days with several queries per event,
so each open long-poll occupied a connection and a share of the one Python core, and enough
of them took the pool from every other call, the health probe included.

**Decision:** between two looks, a held long-poll reads `listing.stamp`. That is a few
aggregates: the memberships, each project's highest event, the account records and their
reads, the event items' read marks and the chat marks; the project heads count only
the event kinds that can make an item, so a card's churn wakes no held long-poll. That
filter needs its own index, `(project_id, kind, seq)`: with only `(project_id, seq)`
the head reads every event row of the project on every look. The
full answer runs only when the
stamp differs; a read mark counts as movement. Full answers and marks pass a semaphore of
four per process. The marks are
written at READ COMMITTED in one statement that skips existing rows. A REPEATABLE READ
snapshot's insert failed on the key when a second mark of the same items raced it, and
would raise a serialization failure even with an on-conflict clause.

**Rejected alternatives:**
- A larger pool by default only moves the load to the database. It is now configurable
  instead.
- Capping the request threads at pool size plus overflow, so a full pool would queue
  requests in the hub. Tried in the same change and dropped: with 15 threads instead of
  40, waiters blocked on a slow read take every thread and starve unrelated requests.
  The guarding test is `test_waiters_on_a_slow_family_do_not_starve_the_request_threadpool`.
  How threads and pool should be sized is left to a separate decision.
- Waking on commits like the events long-poll, and removing the per-row queries in
  `derive`, are the full fix. They are larger and follow separately; the stamp and the
  semaphore stop the overload on their own.

**Reason:** the smallest change that makes an idle long-poll cheap and bounds what a busy
one can take. Evidence is inferred: the cost per event was measured locally; the incident
log showed pool timeouts at a low request rate, with no lock wait found on these paths.

## A held long-poll looks past the moved heads before it derives again

**Id:** e98b2d42-4d1d-4cbe-89a8-4793db05205a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-a5pxwgkgr73e: the operators' hub timing on rev 30 (2026-11-10: a held bell call about 480 statements and 2.8 s of database time, 38 % of the hub's database time); `tests/test_bell_quiet_heads.py`, red on main (5 derivations where one is due)
**See:** notifications.md#a-held-long-poll-compares-a-stamp-before-it-derives-again-and-full-answers-run-a-few-at-a-time — 06563fc8-cd5c-4820-b089-9d233f3d44b8 — as of 2026-11-10
**See:** events.md#a-held-waits-later-pass-looks-at-the-projects-head-before-it-reads-the-runners-stream-does-not — 2263cf0a-7f4d-44e8-9264-352005a8390f — as of 2026-11-10
**Revisit when:** `items.derive_page` reads rows its superset filters (`may_concern_member`, `names`, `addressed`) would not, a kind in `listing.QUIET_KINDS` comes to change a relation the derive reads, the derive comes to read a relation whose change writes no event, `seq` stops following commit order within a project, the stamp gains a part besides the heads that agents' chatter moves, or the mail pass comes to store `listing.held_stamp` instead of `listing.stamp`

The stamp's project heads count every event kind that can make an item, and `message` is one
of them. So every message agents send each other moved the stamp of every human in the
project, and each such move derived the whole answer again although the
held call answers only on an item past `after` or a changed `sessions_rev` (a session's record,
§18.2). When the stamp moved in its heads alone (the
same memberships, account records and read marks), the held long-poll now first reads one
statement over the rows of every member project between the position seen and the new one,
with `items.derive_page`'s own superset filters: a request's event only where its request may
concern the human's membership, a message only where its text may mention the human or its
audience names them in a chat, every other kind that makes items. With no such row, the new
stamp becomes the seen one and the wait keeps holding; with one, the answer is derived as
before. The position is the project's highest `seq` of any kind, which the held call keeps
beside the stamp (`listing.held_stamp`); the mail pass stores the stamp alone, which card churn
does not move. Any row in the range of a kind that is neither an item kind nor one of
`listing.QUIET_KINDS` (an agent's work on cards, notes, sessions and probes) makes the move not
quiet as well: the derive judges older rows with the relations of now (who holds a request,
who covers whom, a membership's trust and role, a chat's participants), so a cover starting, a
claim or a role changed can make an item of a row below the seen head, and the next derive
finds it, as it did before the look whenever the next move of a head came. That holds across
projects: a cover in a project whose head stands still is read when chatter moves another
project's head, since every project's range is read once any head moved. The list names the
kinds passed over, not the kinds that count, so a kind added later counts until it is listed.
A row written before the wait (an agent's join) lies below the seen position and is not read
again. A relation change with no later move of the stamp stays unseen until the deadline, as it
was before: only a moved stamp starts a look, and the position stays where it was seen until
then. (Since tsk-03bdryjrp9bt a move of the positions alone starts the look too, so such a
change is seen at the next look: notifications.md db06e7c2.) Supersession, a session's end, the shutdown and the deadline are where they were.

The look is safe on the same ground as the held events wait's: within one project `seq`
follows commit order (`events.emit` inserts under `lock_project`), so no row below a visible
position is still to commit, and the range read now is the whole of what moved it. For the
rows below it, what may change their verdict is a relation, and its change is a row of a
counted kind in a later range.

**Reason:** the derivation's cost per held call came from wakes the human has no item in;
the look costs one statement per such wake, and the positions one grouped read per pass, also
in a pass whose stamp did not move; only a call with `wait` whose first answer lists no item
reads them.

**Rejected alternatives:**
- Narrowing the stamp's heads to the rows that may make an item: the filters read the payload
  text, so the head would read the project's whole history on every look, where the range read
  starts at the seen position. That bounds it in `seq`, not in rows: a long wait whose stamp
  does not move collects every row written meanwhile into the next look's range.
- Only the item kinds in the range, as the first version had it: a cover (`cover_started`,
  not an item kind) made an older request the human's without being looked at, and the chatter
  that followed held to the deadline where main derived at once (review of #1623).
- Ranges only in the projects whose item head moved, as the second version had it: a cover in
  a project whose head stood still went unread while chatter in another project held the call
  to the deadline, where main derived at once (review of #1623).
- The positions of every kind inside `listing.stamp`: the mail pass stores that stamp and
  derives again whenever it moved, so an agent's card churn would make every mail pass derive.
- The relations in the stamp (trust and role per membership, the requests the human covers):
  the stamp would read every request's cover on each look, and each new relation would need
  its own part; the list of kinds passed over fails safe for a kind nobody thought of.
- Other alternatives were not weighed in this change.

## A held bell answers its deadline from its last look, looks in one statement, and looks with nothing woken only at its deadline

**Id:** db06e7c2-8170-4d13-b7f0-0d2489b744fe
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-03bdryjrp9bt (items B1, B2, B4) and analysis tsk-xgtzhy14nz2b, toward the owner's goal of 2026-12-04 of about 3,000 connected clients on the current production hardware; the owner accepted the slower bell that day; statement counts from the hub's timing lines in `tests/test_bell_statements.py`, before and after (SQLite, a 1-second wait with one look: idle 108 → 44, woken by an item 115 → 93, a look 12 → 2, a `BEGIN` included in each)
**See:** notifications.md#a-held-long-poll-looks-past-the-moved-heads-before-it-derives-again — e98b2d42-4d1d-4cbe-89a8-4793db05205a — as of 2026-12-04
**See:** replicas.md#wake-ups-cross-pods-through-notify-sent-in-the-writing-transaction-one-listen-connection-per-pod — 387c2409-1c68-4bf8-a9a0-8a56a4002545 — as of 2026-12-04
**Revisit when:** the bell's `wait` may exceed `wakeups.BELL_SAFETY_SECONDS` (a longer bell wait, analysis item B6), the stamp gains a part that `listing.look` does not read, something that should answer a held bell moves no part of the stamp and sends no notice, or the load test shows the bell's deadline answers or its looks no longer matter

Three changes to the held bell (`GET /me/notifications?wait`), all for the database's statements
per connected client:

1. **The deadline answers from the last look.** The loop's last look runs at the deadline. When
   it found nothing an answer reads moved (or moved only quietly, `listing.quietly_moved`), the
   bell answers its opening answer again with the current `server_time`: no item, the same
   counts, `by_project`, `sessions_rev` and `next_after` (a re-derivation that did not answer had
   the same counts, `by_project` and `sessions_rev`, or it would have answered). Before, the deadline derived the whole answer again, about 40 statements per idle
   wait, and the analysis found that full answer twice in every idle 55-second cycle. A wait woken
   by a change still derives and answers at once; nothing that sends a notice waits longer. The
   opening's `next_after` is safe for the next wait: it lies at or below every row the loop passed
   over as quiet, so a row a later relation change makes an item of is still past it, and the next
   opening answer derives it. A fresh head, and the `next_after` of a later re-derivation, were
   rejected for that reason: either can step past such rows. What moves no part of the stamp and no notice (a pending registration decided) shows in
   the next request's answer, where it showed in the deadline's before; the client asks again at
   once, so the delay is that round trip (docs/api.md §18.2). A seat that stands in by the clock
   (`held_projects`' `by_clock`) and a stopping hub still derive the deadline answer, as the
   analysis advised: the first follows the clock, the second's last look may lie a pause back.
   The deadline answer needs a look after the registration: the wait's time runs from
   `wakeups.opened`, not from before it, and the loop looks at least once whatever the clock
   (`looked`). On PostgreSQL the announcement takes a pooled connection in a worker; with the
   deadline set before it, a registration that outlasted `wait` left the loop no pass, and the
   deadline answered the opening read with a 200 for a session ended meanwhile, and without
   `superseded` for a wait superseded meanwhile (reviews A3223, A3224, both blocking;
   `test_a_session_ended_during_a_slow_registration_gets_nothing`). Before this change the
   deadline's derivation checked the session, so the gap came with answering from the look.
   A look whose positions alone moved now reads the rows past the seen positions as well
   (`quietly_moved`; quiet keeps holding with the new positions, not quiet derives). Before, it
   counted as unchanged and a relation change with no head move (a cover, a role) waited for the
   next move of a head or the deadline's full answer; with the deadline answering from the look
   it would have been missed in that wait, and with the wake filter of tsk-g7q473gkannz no agent
   chatter wakes the bell to a later look (the B3 coder's finding;
   `test_a_cover_alone_makes_an_older_request_an_item_at_the_next_look`, red without it). It
   costs one statement on such a look.
2. **The bell's safety re-check is 60 s** (`wakeups.BELL_SAFETY_SECONDS`, `Held.safety`), longer
   than its longest wait, so an idle bell looks at its deadline alone besides the look right after
   it registers. The event waits keep 20 s. A change that sends no notice (a membership in a
   project the bell did not watch when it opened, a session ended on another replica) now shows
   at the deadline, within about 55 s instead of 20 s; the owner accepted that. A 30-second
   period, which keeps one middle look, was in the analysis and not chosen.
3. **A look is one statement** (`listing.look`): the session's liveness, `listing.stamp`'s parts,
   the positions of any kind and the memberships with their projects come in one SELECT, the
   aggregates as scalar subqueries, the memberships outer-joined to the session's one row with
   each project's two heads as correlated subqueries. Who confirms stays the Python rule of
   `claim_requests.confirms_in`, run over those rows, so the rule is not written twice; it costs a
   statement only for a project that names the human its coordinator substitute. Each held answer
   reads the look before it derives, in the snapshot the answer reads, and takes who confirms from
   it, so the counts and the stamp agree as before (tsk-xgpebf72w2bc). A look went from about 11
   statements to 1. An answer with items now reads the stamp too, inside that one statement that
   replaced the session check and the two of who confirms (the review of #1623, gb8w, kept it from
   reading a stamp it would not compare, a cost the merge removes). `listing.stamp` stays for the
   mail pass, which stores it; `tests/test_bell_statements.py` and the stamp tests of the outside
   chat and the claim requests compare the two field by field.
   The chat marks are two pairs of scalar
   subqueries added up in Python: the human's own marks by `reader IN (their memberships)`, the
   marks of their agents with trust `outside` by a join from `agent_profile` (by `owner_id`)
   through the agent's membership to `conversation_read`'s key `(reader, conversation_id)`. The
   two never share a row, since a membership is a human's or an agent's (`one_principal`), so
   the sums add up; the sum stays None when neither part has a row, as `stamp`'s does. The
   first form put both under one OR, the second a correlated EXISTS, and that scanned the whole
   `conversation_read`, every tenant's chats, twice per look (review A3224, by SQLite's query
   plan); `stamp` had resolved the outside agents in Python first and searched by key.
   `test_a_look_is_one_statement_that_searches_the_chat_marks` asserts one statement and a
   search on the key in the plan (on PostgreSQL with sequential scans priced out, since a
   test's few rows make any scan cheapest). The human's memberships are still found by
   `membership.human_id`, which no index leads (SQLite's plan scans `membership` for them), as
   `stamp` found them before; that is not this change's and stays for its own card.

By the analysis's arithmetic an idle 55-second bell on PostgreSQL goes from about 145 statements
to about 50. The tests measure on SQLite with one look per wait; the PostgreSQL figure adds the
looks and the admission statements from the code, and the load test after the release measures it.

**Reason:** the bell was about 5 times an event wait in statements, from two full answers per
cycle and an 11-statement look; at the measured mix it was the largest single share of the hub's
SQL per second, and SQL per second is the expected limit on the way to about 3,000 clients.

**Rejected alternatives:** a fresh `head` and `positions.issue` for the deadline's `next_after`
(about 3 statements; it steps past rows passed over as quiet, see 1); the 30-second safety (one
middle look, about half the saving of 2); a stamp written as one SQL rule including who confirms
(the rule would exist twice, in Python for the lists and in SQL for the bell). Which events wake
the bell (B3) and agent sign-in (A1) are other cards.

## A waiting claim request counts in its confirmer's inbox by the list's own rule, and its settlement answers a held call

**Id:** 2e119c89-d60b-43a1-b53f-f25744bb5a0c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ndmybdb2eeq7 and the lead's order of 2026-12-02 (count the waiting claim requests the human confirms into `counts.inbox` and `by_project`, the rule of `GET /claim-requests`; a settled request leaves the count at once), from a 0.1.0 report of a confirmer who saw no sign of an outsider's claim request; `docs/api.md` §18.1, §18.2, §6.5 "What waits for a confirmer"; `claim_requests.confirms_in`, `waiting_counts`, `_waiting`; `listing.counts`, `listing.stamp`; `routes/notifications.py` `moved`; `tests/test_claim_requests.py`, red without each part
**See:** joins.md#who-confirms-is-asked-once-per-reader-the-filter-before-the-scope-and-read-by-two-routes — 6a31fae8-ca7f-483e-8b05-6afa3ba27924 — as of 2026-12-02
**See:** notifications.md#a-held-long-poll-looks-past-the-moved-heads-before-it-derives-again — e98b2d42-4d1d-4cbe-89a8-4793db05205a — as of 2026-12-02
**Revisit when:** §6.5 changes who confirms or what settles a request; the lapse comes to settle a request (it would then stop counting, and its decision would be the one count); the counts gain a key of their own for claim requests; agents come to read notifications

A claim request of an outsider's agent counts in `counts.inbox` and in its project's
`by_project` inbox while it waits and the human confirms it, read or not. The count is the
length of `GET /claim-requests`: `confirms_in` is `confirming`'s rule over the memberships the
bell already holds, and `waiting_counts` groups `_waiting`, the query `waiting_rows` pages, by
project, one statement per chunk of projects. A lapsed request still waits and counts; its
decision to `trust:admin` counts beside it for a member with trust `admin` as the open request
it is.

The stamp gains two parts: per human, the number of claim requests in its projects and how many
of them wait. A filing moves the first, every settlement the second, so a held call derives
again. The second part is who confirms them: the sorted ids of the projects where the human
confirms now (`claim_requests.confirming_ids`, the rule `counts` asks through `confirms_in`).
A promotion or demotion through the member `PATCH`, an isolation, and the coordinator
substitute starting or ceasing to stand in change the count with no request moved; the last
moves no row at all, since standing in follows the coordinator's presence. Without this part
a held call promoted to admin held the old count to its deadline (review A3131; red in
`tests/test_claim_requests.py` without it). A held call now also answers when its counts or `by_project` differ from its first
answer's with no new item: before, it answered only on an item or a session record, and a
confirm or decline, which makes no item of the confirmer, held the old count to the deadline.
The rule is the counts', not the claim's: a read mark that lowers a count (a chat read in
another tab) now answers a held call at that pass too, where it held to the deadline.

**Reason:** the confirmer had no number anywhere: the bell item was counted in no count by
§18.1, and the dashboard's pills and tab title read the counts. One rule for the list and the
count keeps them from drifting, as the confirm route, `can_confirm` and the lists already share
`confirmer_check`.

The count and the early answer are the lead's order; the stamp's part in place of event heads
is this change's reading of it, hence `inferred`.

**Rejected alternatives:**
- `claim_declined` and `task_claimed` among the stamp's heads (the order's wording): a confirm
  writes `task_claimed`, one of `QUIET_KINDS`, so the look past the heads would pass over it
  and the held call keep holding (read from the code; without the stamp's part the confirm
  case of the test is red); taking it off
  `QUIET_KINDS` would derive every held bell of the project on every agent's own claim, and the
  mail pass, which stores the stamp, again as well.
- Counting the bell items of kind `claim_requested`: an item counts until read, not while the
  request waits, and the count would disagree with the list.
- The inputs of who confirms in the stamp (each membership's trust, role and isolation, the
  project's coordinator and substitute) in place of the computed set: it misses the substitute
  standing in, which no row records, and has to follow every input the rule may gain, where the
  computed set follows the rule itself. Its cost is the same two statements, plus the presence
  read only in a project that names the human its substitute.
- A web-only count (the dashboard adding the length of `GET /claim-requests`): one more call on
  every counts read and on the long-poll, and a second source of the number.
- Why §18.1 first said "counted in no `inbox` count" is unknown: the change that built the
  item records no reason for it.
- Leaving the lapse's decision out of the count beside its request: not decided here, open to
  the lead.

## Deriving items reads each kind of lookup once per batch, not once per event

**Id:** b4a7c2f0-e8c8-4e9d-a093-95f07b4eb411
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** incident follow-up 2026-10-26 (the hub slow after the stamp check, the stamp moving with every agent action); measured on a local fixture before and after
**See:** notifications.md#a-held-long-poll-compares-a-stamp-before-it-derives-again-and-full-answers-run-a-few-at-a-time — 06563fc8-cd5c-4820-b089-9d233f3d44b8 — as of 2026-10-26
**Revisit when:** the classification reads something new per event, or the long-poll waits on commits instead of looking

With agents at work, the stamp moves on almost every look, so a held long-poll still
derives often. The cost was the per-event lookups in `_classify`: the card, the watch,
twice the owner of an agent membership, and the names. That is about three queries for
every foreign event of thirty days.

**Decision:** `items.Lookup` loads per project batch, each in one query: the requests
the rows name, the memberships behind the actors, and the profiles and humans behind
them (with the narrowing of 2026-10-26 the cards and watches left it). Its answers equal
the single lookups. An id the batch did not name falls back to the single lookup, so a
missed case costs a query instead of giving a different answer. The read marks are read by
the batch's seq range instead of a list of every seq. Measured on a local fixture of 450
card events and 150 chat messages: 1059 queries and ~110 ms became 13 queries and ~20 ms,
with the same 601 items. A test keeps the count flat as events grow.

The account records follow the same rule since 2026-10-29: every personal request is an
inbox item, and `_from_records` read its request and its asker's name per record, three
queries each. Hub notices made that the slow part of `GET /me/notifications` for a human
with many of them. It now reads the requests in one query and the askers' names in three
(`_member_names`, the same names as `_name`). Measured on a local fixture of 120 hub
notices: 409 queries and ~95 ms became 52 and ~30 ms; a test keeps the count flat as
personal requests grow.

**Rejected alternatives:**
- Caching the derived items per human between answers. Every read rule (§18.1) is applied
  as things are now, so a cache would need invalidation on every relation the
  classification reads: more state, for what one batch of queries already makes cheap.
- Rewriting the classification as SQL. It would duplicate §18.1's rules in a second form
  that has to agree with the Python one.

**Reason:** the smallest change that removes the per-event cost while keeping the rules in
one place. Evidence is inferred: measured locally, production to confirm.

## The bell's head reads every project's position in one statement, a correlated `max(seq)` per project

**Id:** 1309e2d7-66a1-4faf-a779-cafc1d1371b7
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-xx108ajy287x (clean-up audit tsk-hgnbapyw7hnh, item 15), PR #1952; reviews A1263 and A1264 of PR #1952 (query plans on test fixtures, a timing on synthetic data)
**See:** notifications.md#deriving-items-reads-each-kind-of-lookup-once-per-batch-not-once-per-event — b4a7c2f0-e8c8-4e9d-a093-95f07b4eb411 — as of 2026-11-18
**Revisit when:** the head is to respect visibility or isolation, `ix_event_project_seq` changes, or the head query changes

`listing.head` gives `GET /me/notifications` each project's highest `seq`. It ran one
`max(event.seq)` statement per membership on every read. It now reads every membership's
project in one statement: `select(project.id, (select coalesce(max(seq), 0) from event where
event.project_id = project.id)) where project.id in (...)`, a project without events reading
as 0, and no statement at all without memberships. A test keeps the count flat as
memberships grow.

**Reason:** each project's `max(seq)` stays a one-row lookup at the end of
`ix_event_project_seq` (`project_id`, `seq`), however many events the project has, while a
`GROUP BY project_id` over `event` reads every event row of the human's projects. The choice
was made by reasoning from how the index serves the query; no EXPLAIN was run for the change.
The reviews of PR #1952 then looked. Review A1263: on PostgreSQL 16.2 the plan was a SubPlan
with a Limit over an Index Only Scan Backward using `ix_event_project_seq` (one row per
project), the `GROUP BY` a Bitmap Heap Scan, a Sort and a GroupAggregate; on SQLite 3.46 with
600,000 synthetic events over 3 projects the subquery took 0.16 ms and the `GROUP BY`
51.21 ms, with the same maxima. Review A1264: on PostgreSQL, EXPLAIN ANALYZE showed a Limit 1
over an Index Only Scan Backward using `ix_event_project_seq`, 0.090 ms on a fixture of 6,001
events; the bell's head read 2 statements with 4 memberships (the projects and the account)
where the loop read 5, and with no membership the account statement alone. These are plans
and timings on test fixtures, not a production benchmark, and they support the reasoning on
SQLite and PostgreSQL only: MariaDB was not measured, and its optimizer can serve a
`GROUP BY … max()` by a loose index scan. So the evidence stays inferred, with measurement on
test fixtures beside it.

**Rejected alternatives:**
- One `GROUP BY project_id` over `event` for the human's projects, as the card proposed: it
  reads every event row of those projects on SQLite and PostgreSQL (above), and it gives no
  row for a project without events, which then needs filling in.
- The old loop of one statement per membership: the same index lookup, but a round trip per
  project on every bell read.

## Notification settings store only what the human changed; the defaults fill the rest on read

**Id:** 3e9a6b69-7715-4ce3-8c9d-a9194fbf9500
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.4; the implementation of tsk-32jx98jzne6z, part 2a of the re-cut of #280, 2026-10-27
**Revisit when:** a default changes in a way existing humans must not receive, or the settings need a field the merge cannot express (a list)

`notification_settings.preferences` holds the browser and mail preferences as one JSON
value with only the keys the human set; `preferences._merged` lays it over the defaults
key by key on every read. A human who never changed anything has no row: a `GET` shows
the defaults and writes nothing, the first `PATCH` makes the row. (Until migration 0084 a
kind removed on 2026-10-26 (§18.1) was skipped when the value was read and dropped by the next
`PATCH`; that layer is gone, see 2db93f62-3a99-4ee5-a997-e2e5018831aa.)

**Reason:** a default that changes later (a new kind, another `daily_at`) reaches every
human who did not choose otherwise, and a human's choice never has to be told apart from
a copy of an old default. (Dropping removed kinds on read needed no migration over the
rows; that part was replaced by a migration, 2db93f62-3a99-4ee5-a997-e2e5018831aa.)

**Rejected alternatives:**
- Storing the full value at the first read: later defaults would reach nobody who had
  opened the settings once, and a `GET` would write.
- Deleting the removed kinds from every row in a migration: a data migration over every
  human's row for settings that already govern nothing, and §18.4 asked for the next
  `PATCH`. Taken later, see 2db93f62-3a99-4ee5-a997-e2e5018831aa.

## A link in a mail is a signed token the hub stores nothing for; a page for a token that is not ours says nothing about anyone

**Id:** aaf1d325-deae-4409-9014-4927505d414e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.6; the implementation of tsk-32jx98jzne6z, part 2b of the re-cut of #280, 2026-10-27
**Revisit when:** a link must be used once only (the unsubscribe token has no nonce, so a mail can be replayed until the address changes), or the signing key is rotated

A token is the base64url of a JSON object with sorted keys and an HMAC-SHA-256 over it with
the instance's `MAITY_MAIL_SIGNING_KEY` (`notifications.tokens`); it is read only when
the key exists, the length is under 1024, the MAC matches in constant time and the payload is
an object. The unsubscribe token carries `{human, purpose, kind, epoch}` and nothing is stored
for it: it works until the human's `epoch` moves. The pages (`routes/mail_links.py`) answer
`not_found` with one text for every reason, and take the human's language only from a token
the hub signed itself, else English.

**Reason:** nothing to store or clean up for a link that may sit in a mailbox for years, and
the page of a forged token must not tell a stranger which handle or language an id has.
A repeated unsubscribe is harmless (the kind is off already), so a nonce would buy no
safety here, while a verify or reset link, which change things once, carry one (§18.6).

**Rejected alternatives:**
- A stored unsubscribe token per mail: a table that only grows, for a link whose second use
  does nothing.
- Telling the reason a link is dead ("expired", "already used"): it separates a guessed token
  from a real one, which §18.6 forbids.

## One account per address: a unique normalized column, claimed under a row of `address_lock`

**Id:** ea46fd15-c3f9-49a6-bece-44f472471aed
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.4 and §2.7.1; the implementation of tsk-32jx98jzne6z, part 3 of the re-cut of #280, 2026-10-27
**Revisit when:** the hub runs more than one replica on an engine whose row lock differs from the three the tests run on

`notification_settings.address_normalized` holds the verified address trimmed and
lower-cased, under a unique constraint. Verifying an address first locks the address's row
in `address_lock` (inserted if absent, then `SELECT ... FOR UPDATE`), checks that no other
account holds it, and writes it. A link for an address another account claimed meanwhile is
the dead-link page and changes nothing. Removing the address clears the column, which frees
the address. Setting a pending address claims nothing. A registration's completion claims
its address the same way (`address.claim_verified`, called by
`registration_accounts.claim_address`), under the same lock; the loser makes no account.

**Reason:** the contract asks for a unique constraint as the guard and a lock that
verification, address change and registration share. A lock row per address serializes
exactly the contenders for one address, and the constraint still catches anything that
skips the lock. Until this claim existed, no registration could complete (the stand-in
answered `False` and failed closed).

**Rejected alternatives:**
- The unique constraint alone, catching the violation: it works, but the contract names the
  shared lock, and registration needs it to void the other pending registrations in the same
  transaction.
- A lock on the human's row: it would not serialize two accounts racing for one address.

## A lock row holds the address's HMAC, never the address

**Id:** 25f27b8d-6405-400f-b2f0-c561a4dce360
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the schema check of #607, which found that `address_lock` and `registration_lock` kept a row per address after the account deletion, while docs/api.md §2.9 says the addresses are deleted; the coordinator's ruling on the card (an HMAC, a stored pepper without an instance key, made as similar keys are; migration 0085); re-checked when the key rotation came (card tsk-xa7wf47nw7r6): kept, the lead's decision, 2026-12-03 (seq 261060)
**See:** secrets.md#the-instance-key-is-rotated-by-reading-with-the-old-key-next-to-the-new-one-and-maity-hub-rekey-reseals — bdbdb2e1-5ae2-4886-94ff-489b70425dbf — as of 2026-12-03
**Revisit when:** something has to read the address back from a lock row, or the hub runs replicas on different instance keys outside a rotation

`address_lock` and `registration_lock` are keyed by `digest`, the
HMAC-SHA256 of the normalized address (`addresses.lock_key`). The key is
derived from `MAITY_SECRET_KEY` (HKDF, purpose `address.lock`) when it is
set, else it is the random pepper `address.lock_pepper` in
`instance_secret`, which `addresses.prepare` makes at first use in a
transaction of its own, as the notification positions' key is made; the
routes that lock call it before their transaction. Every caller passes the
instance's `secret_key`, with no default: two callers on different keys
would give one address two rows, and the lock would serialize nothing.
How a key rotation keeps one lock per address while pods hold different
keys is in secrets.md bdbdb2e1.
The instance-wide registration budget's key (`BUDGET_LOCK`) goes through
the same function. In addition, an account deletion removes the lock rows
of the account's addresses (`addresses.forget_locks`): the `address_lock`
row of each, and the `registration_lock` row where no pending
registration needs it; a row is made again at its next use. A deletion
can remove a row between the insert that found it and another caller's
lock, whose `SELECT … FOR UPDATE` then finds nothing under READ
COMMITTED; `take_lock` runs the insert and the lock once more, and a
second empty read fails loudly rather than going on unlocked. Keeping the
rows instead was rejected: with the pepper in the same database a row
confirms a guessed address.

**Limit:** without `MAITY_SECRET_KEY` the pepper sits unsealed in
`instance_secret`, in the same database as the digests. A dump of the
lock tables alone gives no address back; a dump of the whole database
does, for a guessed address, by trying. That is why the deletion removes
the account's rows too: a remaining digest would be pseudonymous under
the pepper, not anonymous. With the instance key set, the key never
touches the database.

**A key change:** setting, changing or removing `MAITY_SECRET_KEY` gives
every address a new digest. The old rows are orphans and harmless, since
nothing reads them; the pepper is removed once a key is set (`prepare`).
While callers run on different keys (a rollout that mixes them), the lock
serializes nothing and only the unique constraint on
`notification_settings.address_normalized` catches a second claim: both
`claim_verified` and `verify` answer it as a lost claim or a dead link,
never an error.

**Reason:** the rows are only locks. Nothing reads their value, so a
digest serves equally, and no address outlives its account, nor stays
for good because someone once started a registration. A missing key is
an error, not a weaker key.

**Rejected alternatives:**
- Deleting the deleted account's lock rows instead of keying them by a
  digest: the addresses of people who never got an account would stay in
  clear. The deletion does it in addition.
- A plain SHA-256 of the address: an address is guessable, so a dump of
  the table would give the addresses back by trying.
- Creating the pepper inside the lock: the lock runs in the caller's
  transaction, and two first uses would make one of them fail.
- Making the pepper in migration 0085: a row a migration makes is gone
  after the table is emptied, and nothing would make it again; the
  tests' server databases, emptied between tests, showed it at once.

## Notification mail is planned per human once a minute from the derived items, each item mailed once; a human whose notifications did not move is not derived again

**Id:** de75f59b-21f5-4a26-8ab4-9819c23c6228
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §18.4, §18.5, §2.6.5; the implementation of tsk-32jx98jzne6z, part 4 of the re-cut of #280, 2026-10-27; the incident of 2026-10-26 (a per-call cost that grew with history)
**Revisit when:** many humans make one pass longer than a minute, or the bell gets a cheaper way to say that nothing moved than `listing.stamp`

`maity_hub.notifications.mailer` runs once a minute. For each human with a verified address
it first reads `listing.stamp` (a few aggregates, the one the bell's long-poll compares).
If it equals the stamp of the last pass, no item was left waiting for its hour or day
(`notification_mail_state.waiting`) and the human is not held over the budget, the pass
ends there. Otherwise it derives the unread items as the bell does and keeps those not yet
in `mail_item_sent` and not older than the address's `verified_at`; the open matters
`registration_pending` and `mail_disabled` are never mailed (§18.5). A changed or failed
second factor goes out at once as a security mail without an unsubscribe link, whatever the
mode; a new sign-in does so while `security` is `immediate` and joins the digest the human put
security in otherwise (context/notifications.md da12f2b5). Outside quiet hours, `immediate` items go out together once the
oldest is two minutes old, unless ten notification mails left in the past hour; then they
join the hour's digest. `hourly`, `daily` and `weekly` digests go out when the full hour,
`daily_at` or the latest `weekly_on` at `daily_at` (in the human's time zone) has passed since
the last one, recorded in `notification_mail_state`; a moment missed while the hub was down
goes out at the next pass. The moment `daily_at` names is compared as an instant (UTC), not
as a wall time in the human's zone: compared by its digits, a `daily_at` in the hour the clocks
skip (Europe/Vienna 02:30 on 2027-03-28) fell due at 03:10 by its digits and again at 03:31 by
its instant, two digests in one day (nte-qx197ssstbj8; reproduced by a test, red before the
change). A human's first pass only starts those clocks. When the
notification mail of the past hour, sent or waiting, reaches the instance's `max_per_hour`,
nothing is queued for the human; their items stay pending and the first pass with room again
sends everything due in one mail (§18.5, "merged into each human's next mail"). A kind set
to `off` leaves nothing waiting, so it never keeps a human's passes deriving. The text of a
`chat` or `mention` message, where the human asked for it, is read from the event, never
from a redacted one.

**Reason:** deriving from the same items as the bell keeps a mail from ever saying more than
the human may read at the moment it is built (§18.5, freshness). A row per mailed item is the
simplest guard against sending twice across passes and restarts. Starting from `verified_at`
keeps a newly confirmed address from receiving a month of backlog. The stamp is what the
bell already trusts to say that an answer cannot have changed; reusing it means a pass for a
human who did nothing costs a few aggregate reads and not thirty days of every project, which
the incident of 2026-10-26 showed does not scale.

**Rejected alternatives:**
- Mailing from event hooks at write time: the readability check would be the event's, not
  the mail's, and quiet hours and digests would need a queue anyway.
- Deriving every verified human on every pass, as the first version did: simple, but a cost
  per minute that grows with the humans' histories, the shape the incident was about.
- Letting mails over the instance budget wait in the outbox: simpler, but it can mean two
  mails where §18.5 asks for one (the first version, changed before review).
- Recording the skipped-hour double digest as accepted instead of fixing it (offered in the
  same note): the fix is one conversion per moment.

## A page of the bell is cut from items derived only as far as the page reaches; no cache

**Id:** 24ca001c-ff28-4df3-8af1-ba6ef6d567b6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** tsk-svhatnxrtqn8; Traefik access log of 2026-10-28 17:51-18:21 UTC (`GET /me/notifications` p50 1.0 s, p95 1.9 s, n=482); the local measurement in `hub/scripts/measure_notifications.py`
**Revisit when:** a listing needs the number of all matching items or a total over chat items, or `derive_page` and `derive` diverge in a test

`GET /me/notifications` derived every item of 30 days on every call, and every message an
agent sends its owner in a direct chat is one. The cost was linear in those messages (about
80 ms per 1,000 items, 1.2 s at 30,000), not in the projects or the queries; the counts, the
position and the twenty views together took under 100 ms. A page needs `limit` items and to
know whether one more follows, and the counts read no chat item (`chat` comes from the chats'
own marks). So `items.derive_page` derives everything that is not a plain chat message (requests,
mentions, account records: few, and they feed the counts), and of the plain chat messages
only the first `limit + 1` per project that the filters, the cursor or `after` accept, read
from the database in the order the listing uses (`at`, then `seq`), in chunks that grow
while a filter such as `unread` rejects them. A message whose payload text has a `member_id`
and the human's id is derived with the rest, since it may mention them; the text test only
selects, `_classify` decides. `scope` reads its rows in one query instead of one per membership
and per agent, and a page reads each project and actor once. The unread-chat count (`counts.chat`)
is no longer read here: it comes from `conversation_list.unread_chats`, shared with
`totals.unread` of `GET /me/conversations` and counting group chats too (see events.md a7fca6c0).
Measured on SQLite with 10 projects and 30,000 chat items: 1.16 s before, 0.1 s after.

**Reason:** the answer is a function of the page, so the work should be too; a cache would
answer from the past (a read mark, a claimed request or a rename that the stamp does not
see) and only helps while nothing moves, which on a busy team is rarely. `tests/test_notifications_page.py`
keeps the two honest: for every filter, page size and the cursor through items of one
timestamp, and for `after` chains, the bounded pages equal the pages cut from `derive`.

**Rejected alternatives:**
- A cache of the derived items keyed by `listing.stamp`: the stamp does not see a request
  claimed by another admin, a rename or the sliding 30-day window, and it misses on every new
  message, which is when the bell is polled most.
- Cheaper work per item (fewer JSON decodes, fewer lookups): at best a factor of two on a cost
  that stays linear in the history.
- Filtering chat messages by the human in SQL: a chat message names its addressee in `to`,
  so every message of the human's own chats matches and nothing is saved.

**Known limit:** a filter that rejects almost every chat (`unread` after everything was read)
still reads all of a project's chat rows in the window, in chunks, as the old derivation did.

**Known limit, found 2026-10-30:** "few" did not hold for requests. The load test
(`hub/tests/test_load.py`, process.md bb9d58df) seeded unread requests, which are not chat
items and so are all derived: a page takes 0.12 s at 1000 unread and 0.42 s at 4000 on
PostgreSQL, the same 52 statements at both, so the cost is the derivation in Python and is
linear in the unread requests of the window. Card `tsk-r8f0jm3xs9y6` takes it on.

**Since 2026-10-30 (tsk-r8f0jm3xs9y6) every source is paged.** "The rest is few" stopped
holding: a human with many hub notices (one personal request each) has thousands of inbox
items, and the page grew linearly with them (F's load test: 83 ms at 1,000, 355 ms at
4,000). Now the non-chat events and the account records are read like the chat messages,
in the listing's order and in growing chunks, until the page is full (`items._paged`,
`items._records_paged`); the counts read their own few items (`items.count_items`, see the
next entry). The events of a personal request never make an item (`_classify`: it is one
item, from its record), so they are left out in SQL instead of being read and dropped one
by one; `open_requests` skips personal requests the same way, and the open personal
requests are counted per project in SQL. Since tsk-m49x61yesmb6 the count of the open requests
reads those of all the human's projects in one statement for every `chunks.CHUNK` projects
(`inbox.open_requests_of`, which `GET /me` and `/bootstrap` use too) and decides each for its
membership by `inbox.addressed_to`, on the stored row as a plain membership, never a bridge's
view of it: still the rule `GET …/requests?to=me` lists by. The membership rows are read in
that same statement, joined to the requests, never taken from the caller's earlier read: under
READ COMMITTED a demotion that commits after `/me` listed the projects would otherwise count
the admins' requests, even one filed after it, against the old trust (security review of
#2745); a membership no longer active then counts 0. One statement per chunk either way. A request lists one item, its latest addressed
event (`ADDRESSED`); `_items_of` replaces the earlier one only among the rows it is given,
so the paged read takes only each request's newest such event in SQL, and a forward never
brings back the item it replaced on a later page. Measured on SQLite with 1,000 and 2,000 hub
notices, `limit=20`: 105 and 188 ms before, 18 and 21 ms after. A page with more items than
it shows costs the same however many there are (the statement test); under a page it
costs fewer chunks. The load test of `main` (#677) found two more growths. A long-poll with
`after` read the whole window and kept only what lay past the position, so its read is now
bounded in SQL (`seq` past the position per project, records past its record number). An
`unread` page whose first chunk held read items took one more chunk with the larger history,
and every chunk repeats the item lookups, so the events (outside the chats) and the records
start with a whole chunk (`CHUNK`): one statement covers a page whatever the history. All
four load tests pass at `MAITY_LOAD_UNIT=1000`. The price is wanted: a page reads up to
`CHUNK` event rows per project of the human, so it stays flat in the history and grows with
the memberships, which are few beside the history. Rejected: a first chunk of `count`, the
page's size, which reads less for a quiet bell but takes more chunks, each with its lookups,
the more read items lie in front, so it grows with the history the load test guards. The load
test measures one project; a human in many projects is not measured yet.

## The bell's scans pick their candidate rows in SQL, leaving out the agents' traffic among themselves; `limit=0` derives no page

**Id:** 38cf47f3-98f3-41aa-8d85-4e22cd28f1e6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-spa1tad26vs1; prod timing of rev 29, 2026-11-10 06:55–07:30 UTC (`GET /me/notifications` median 230 statements, `db_ms` 2141, over half of all database time); `tests/test_notifications.py` `test_the_bell_costs_the_same_statements_for_more_traffic_between_agents`, red on main
**See:** notifications.md#a-page-of-the-bell-is-cut-from-items-derived-only-as-far-as-the-page-reaches-no-cache — 24ca001c-ff28-4df3-8af1-ba6ef6d567b6 — as of 2026-11-10
**Revisit when:** `_classify` makes an item from a row these SQL conditions leave out (a new way a message or a request reaches a human), or a project's bell is slow again with these conditions in place

A project where agents talk to each other has most of its messages and requests between
agents. None of them is an item of the human's, but `derive_page` read them anyway. The plain
chat scan (`_chats`) and the scan of the other kinds (requests above all) took rows chunk by
chunk until a page was full. A human with few items reached the end of the 30-day window, at
about 6 statements per chunk of 200 rows, so the cost grew with the agents' traffic. That was
also true for `limit=0`, the counts the dashboard reads on every page, whose page is empty.

Now:
- `limit=0` skips `derive_page`: its page is empty, and its cursor and position need no item. The counts
  (`count_items`) and the pinned alerts are derived as before.
- `_chats` reads only messages of a conversation whose audience text holds the human's
  `member:` token.
- Request events are read only where the request may concern the member (`may_concern_member`):
  - addressed to a role or the owner, or to the member;
  - held by the member or the admin pool;
  - covered by someone;
  - or asked by the member.

Both conditions only pick candidates: they are supersets of the exact test, which stays in
`_classify`. They admit rows it rejects (a request to a role the member does not hold, a cover
by someone else); those are classified and dropped as before. A row they leave out could never
have been an item.

**Reason:** the answer is unchanged, and the cost follows what concerns the human, not the
project's traffic. Supersets keep one place deciding (`_classify`, `inbox.addressed_to`)
instead of a second copy of those rules in SQL, which would drift.

**Rejected alternatives:**
- The exact test in SQL (roles through `tokens_of`, covers, the current holder): a second copy
  of `_request_concerns` and of the chat rules, to keep in step by hand.
- Only deferring the counts call in the dashboard: it helps the page draw (a separate web
  card), but the bell's own click stays as slow.
- 24ca001c rejected filtering chat messages by the human in SQL ("every message of the human's
  own chats matches and nothing is saved"). That held for a human's own direct chats. It does
  not hold where the window is mostly messages between agents, which the measurement of
  2026-10-28 did not have.

## The counts of the bell classify only their candidates; the mentions stay exact

**Id:** f643bd86-fb41-4c13-b4f9-65d46f97e50a
**Type:** constraint
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** tsk-r8f0jm3xs9y6, the coordinator's ruling of 2026-10-30 ("correct numbers before a pure SQL counter"); `docs/api.md` §18.2
**See:** notifications.md#a-page-of-the-bell-is-cut-from-items-derived-only-as-far-as-the-page-reaches-no-cache — 24ca001c-ff28-4df3-8af1-ba6ef6d567b6 — as of 2026-10-30
**Revisit when:** a human can have thousands of unread mentions, or the payload marks a mention so that SQL can tell it exactly

`counts` reads no item for `inbox` (open requests and personal requests are counted in SQL)
and none for `chat` (the chats' own marks). What it still needs of the items, the unread
`mention` and `security` and the open inbox records, comes from `items.count_items`: the
events that can be a mention (`mentioned`, and messages whose payload text names the human)
and the security and inbox records, classified as on every other path.

**Reason:** the payload text is a superset; only `_classify` tells a mention from a message
that names the human in another field, and `forge_access_changed` is a security item only
for `linked` and `token_set`. Classifying just these candidates keeps every count exactly as
§18.2 defines it, at a cost that grows with mentions, not with the inbox.

**Rejected alternative:** count mentions and security items with one SQL aggregate over the
text and the record types. Cheaper, but a false hit of the text test or a forge change that
is no security item would be counted, and the counts would disagree with the items listed.

## Changing or removing the verified address, and approving a held change, take the step-up the caller gives in

**Id:** b4c0e7a3-61d8-4f29-9a5e-0d83f7b1c2e6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.8.4; the card tsk-9z1m4tcz1e98 (the follow-up of the review of #471), 2026-10-28
**Revisit when:** another operation on the address becomes sensitive, or the held change moves to a place where `second_factor.require_step_up` cannot be given as a callable

`preferences.patch` and `address.decide_held` take a `step_up` callable that the routes fill
with `second_factor.require_step_up(conn, hub, caller)`. It is called where the change is known to
move a verified address (`_change_address`: the address is verified, or disabled, and the wanted one
differs, a removal included), and for the approval of a held change, first, so a refusal changes
nothing and counts no wrong password. Rejecting a held change asks for nothing: it only
withholds a change and §2.8.4 names the approval. Setting the first address, sending the same one
again and every other setting are not sensitive. A human who is not enrolled is never asked (that
is `require_step_up`'s own rule). The parameter has no default, so a caller that forgets it does not
compile in the type check.

**Reason:** the address is what a mailed reset and a mailed link are proved by, so whoever can move
it with a stolen session can take the account's mail; the second factor is the one thing that
session does not hold. The check lives where the change is decided rather than at the route because
only there is it known that the address moves (a request with the same address does not). The
callable keeps `preferences` free of the caller and the hub settings.

**Rejected alternatives:**
- A step-up on every `PATCH /me/notification-settings`: it would ask for the factor to switch a
  mail mode, which §2.8.4 does not list.
- Asking only on approval of the held change and on the removal: a change with the password from a
  full session is the main way an address moves, and it is the first thing §2.8.4 lists.

## Turning sign-in by mail or the password reset by mail back on takes good standing and the step-up, and is recorded; turning one off stays free

**Id:** 56e33e18-c448-4b9a-9760-5e17f70d3250
**Type:** decision
**Status:** superseded
**Superseded by:** 7b2e9c41-5d8a-4f63-b1e0-9a4c3f6d2e17
**Evidence:** inferred
**Source:** maintainer order, 2026-12-06; docs/api.md §2.8.4, §18.4
**Revisit when:** another account setting comes to decide whether a way into the account is open, or the proof a change of the verified address needs changes
**See:** notifications.md#changing-or-removing-the-verified-address-and-approving-a-held-change-take-the-step-up-the-caller-gives-in — b4c0e7a3-61d8-4f29-9a5e-0d83f7b1c2e6 — as of 2026-12-06

`preferences.patch` treats `email.sign_in_link` and `email.password_reset` by direction. A
`PATCH` that sets one to `true` while it is `false` needs a session in good standing
(`sessions.good_standing`, else `forbidden` with `not_in_good_standing`) and then the `step_up`
callable the address change already uses; both are asked before anything is written, so a refusal
changes nothing, the other fields of the same body included. Once applied, one account record
`mail_path_enabled` per switch is written with the calling session's browser, system and IP
address, a `security` item in the bell. Setting one to `false` asks for nothing, and so does a
value sent as it already is. The dashboard sends the form through the step-up question it has for
the address.

What is confirmed and what is inferred: that turning one back on is protected like the address
change and recorded, and that turning one off stays free, is the maintainer's order. The reasons
below are read from the contract and the code, not stated with the order.

**Reason:** the two switches are what §2.3 and §2.10 give a human to close the mailbox as a way
into the account. Turning one back on opens such a way again, so it takes the proof the hub
already asks before the sign-in address moves, and the account records it as it records an
address change. Reusing `step_up` and `good_standing` keeps one mechanism: the route hands the
same callable in, `test_step_up_routes` already lists the route, and a human who is not enrolled
is not asked for a factor they do not have.

**Rejected alternative:** ask for the current password instead of the step-up. It was named as
an option beside the step-up; the order chose good standing and the step-up. Inferred: a human
without a password has none to give, and the address change needs its held-change path for
exactly that case, which a switch has no use for.

**Rejected alternative:** protect both directions. The order keeps off free. Inferred: turning
one off only closes a way in, and the human who wants it closed should not first need a session
in good standing or a code.

**Consequence:** for a human with no second factor, the protection is the session's standing
alone; the address change asks such a human for the password as well, this does not. The record
is an item in the bell and a record in the account export, and it has no mail of its own: the
mailer sends a security record only as one of its dedicated mails or as a sign-in alert
(`mailer.AT_ONCE`, `mailer.SIGN_IN_ALERT`), and this record is neither, at any mode of the
`security` kind. Any session of the human may mark the item read (it is not in
`listing.GUARDED`). A mail for it and a guarded read mark were not part of the order; they are
left as built, not decided against an alternative.

## Turning a mail path back on takes the factor, else the current password, else a session 24 hours old, the proof chosen once per request

**Id:** 7b2e9c41-5d8a-4f63-b1e0-9a4c3f6d2e17
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's ruling of 2026-12-09 (req-6fnxhxm11tzf, option A); the lead's rulings on card tsk-ry6bvjj26s0t, 2026-12-09 (the refusal for a session under 24 hours, the proof chosen once); docs/api.md §2.6.3, §2.8.4, §2.10, §18.4
**See:** notifications.md#turning-sign-in-by-mail-or-the-password-reset-by-mail-back-on-takes-good-standing-and-the-step-up-and-is-recorded-turning-one-off-stays-free — 56e33e18-c448-4b9a-9760-5e17f70d3250 — as of 2026-12-09
**Revisit when:** accounts without a password become possible (the accounts design), the proof a change of the verified address needs changes, or a switch turned back on should be held for approval like an address change

Turning `email.sign_in_link` or `email.password_reset` from `false` to `true` still needs a
session in good standing first and is still recorded (`mail_path_enabled`); turning one off stays
free. The earlier entry's conclusion that good standing alone protects a human without a second
factor no longer holds. `preferences.patch` now chooses one proof:

- a human who is asked for a second factor gives it within the last 10 minutes
  (`step_up_required`), and the password does not stand in for it;
- a human who is not asked and has a password gives the current password in the same request,
  checked by `address.require_current_password`, the address change's own check (`required`,
  `mismatch`, the address change's bucket of wrong passwords);
- a human with neither needs a session at least 24 hours old, checked by
  `address.require_old_enough`, which the approval of a held address change also calls; a younger
  session is `forbidden` with `session_too_new` and nothing is held.

Which proof applies is read once per request: the route hands in
`second_factor.step_up_if_asked`, which reads whether the human is asked, enforces the factor
when they are, and returns the answer. `require_step_up` is the same function without the answer,
so its other callers are unchanged.

**Reason:** the owner ruled that such a human gives the current password, as the address change
already asks, so both places behave the same and share one check. The lead ruled the case of a
human with neither a password nor a factor: the age the address change's approval asks, as a
refusal. Inferred: a switch has no held state, and a refusal followed by a retry from an older
session needs none. Choosing the proof from one reading closes a gap the earlier wiring had: it
read whether a factor is asked once to choose the branch and again inside the step-up, so a
policy changed between the two readings could leave a request needing neither the factor nor the
password.

**Rejected alternatives:**
- Good standing alone for a human without a second factor, as the earlier entry concluded: the
  owner ruled for the password.
- Holding the switch for approval, as an address change is held: it needs a held record for a
  switch, an approval that applies it and a rule for the one held slot, none of which exists; the
  lead chose the refusal.
- Asking the password of a human who has a second factor as well, as the address change does:
  the lead kept that human at the factor alone.

## A change of the second factor and wrong second-factor codes are security items, each mailed on its own

**Id:** 3e9a6f12-8c47-4b05-a1d3-52c7e0b9f8a6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §2.8.1, §18.1 (the `security` row), §18.5; the implementation of #380, part 3, 2026-10-28
**Revisit when:** a third kind of security record needs a mail (the list in `mailer.AT_ONCE` and the titles in `items._two_factor_title` are the places), or the security mail of a sign-in and of these records should share one builder

The account records `second_factor_changed` and `second_factor_failed` (`records.SECURITY`)
become `security` items with the titles of §18.1 (`items._two_factor_title`; a `change` this
hub does not know reads "Two-factor sign-in changed", never a guess), and the mail pass sends each
of them as a security mail of its own, as it does a new sign-in: not batched, not held by quiet
hours, one mail per item (`mail_item_sent`), whatever the human's `security` mode (§18.4
"At once, whatever the mode"; `mailer.AT_ONCE`), with the subject `[Maity] <title>`, the time,
the link to Security and the settings line, and no unsubscribe line, since no mode turns it off. The bell confirms them like the other security items
(`listing._may_mark`: from a session in good standing that is older than the item). The mail
carries no code, no secret and no link that changes anything.

**Reason:** the contract says every change of the factor "sends the security mail of §18.5" and
that security mail is never batched, so the digest path (`_send`) is the wrong one; the sign-in
alert already has the shape (one item, one mail, its own budget), and the two-factor mail reuses
it with a different body. Keeping the title as the subject and the body's first line means a
reader sees what happened without opening the dashboard, which is what these mails are for.

**Rejected alternatives:**
- Putting these items in the digest like `inbox` items: a change a human did not make would then
  wait for an hour or a day to be told.
- One generic security-mail builder for the sign-in and these records: the sign-in's body
  carries method, browser, system and address and the others do not, so a shared builder would be
  a switch inside; two short functions are clearer.

## The browser switch defaults to off and the mail time zone to UTC; both are the contract's "the human decides" made concrete

**Id:** 4847d0cc-4ed4-4b92-9efd-c3c98bade6a1
**Type:** decision
**Status:** superseded
**Superseded by:** c9d8b583-94c6-4599-90a6-325e1c03c984
**Evidence:** inferred
**Source:** docs/api.md §18.4 (`browser`, `timezone`); `preferences.DEFAULTS`; a review note on the settings card (tsk-32jx98jzne6z), 2026-10-29
**Revisit when:** the dashboard asks for the browser's permission before the first `GET` of the settings, or an instance wants another default zone

`DEFAULTS["browser"]["enabled"]` is `False` and `DEFAULTS["email"]["timezone"]` is `"UTC"`. The
contract names neither value: §18.4 calls `enabled` "the account's wish", which the dashboard
sets only when the human turns it on and the browser has said yes, and says only that the dashboard
proposes the browser's zone. Why these two values won is read from that text, not recorded by
whoever first wrote them.

**Reason:** a `true` default would claim a wish nobody expressed and a permission the browser
never gave, and the hub cannot know either; `false` is the one value that is never wrong, and the
dashboard switches it on after the browser's answer. The hub knows no zone for a human who has not
said one, and every mail time (`daily_at`, `quiet_hours`) needs one; `UTC` is the zone that needs
no guess and shows in the settings, where the dashboard's proposal replaces it.

**Rejected alternatives:** a `browser.enabled` default of `true`, as the §18.4 example shows (the
example illustrates a human who already turned it on; as a default it would be a claim without a
permission); no default for `timezone` (every read would need a "not set" case and the mail pass a
fallback of its own). Whether either was weighed when the code was written is unknown.

## The browser switch defaults to off; the account's time zone defaults to none, and the mails use UTC while it is none

**Id:** c9d8b583-94c6-4599-90a6-325e1c03c984
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's decision that a human sets their time zone in Account → Settings and sees times in it (message seq 94723), the approved plan on card tsk-j8s6n725a06r, 2026-11-08; docs/api.md §5.1, §18.4; `preferences.DEFAULTS`, `preferences.mail_zone`
**See:** notifications.md#the-browser-switch-defaults-to-off-and-the-mail-time-zone-to-utc-both-are-the-contracts-the-human-decides-made-concrete — 4847d0cc-4ed4-4b92-9efd-c3c98bade6a1 — as of 2026-11-08
**Revisit when:** the hub needs a human's zone for something other than mail, or an instance wants another zone for mails while none is set

`DEFAULTS["browser"]["enabled"]` stays `False`, for the reason the earlier entry gives (inferred
from §18.4, unchanged). `DEFAULTS["email"]["timezone"]` is now `None`: §18.4's `timezone` is the
account's one time zone, read in `GET /me` as `member.timezone` as well, and `null` until the
human sets one; `PATCH` takes `null` to go back to none. The mail pass reads it through
`preferences.mail_zone`, which gives UTC for `null`.

**Reason:** the owner decided that every time the dashboard shows follows the zone the human
sets, and the browser's zone until then (confirmed). That needs the hub to say whether a zone was
set at all: with `"UTC"` filled in on read, "never chose" and "chose UTC" look the same. `null` says
it in the one value the contract already had; the mails keep the UTC they used before, so nothing
the hub sends changes for a human who never set a zone.

**Rejected alternatives:** a new account field that §18.4 then follows: a second source of truth
for one value. Keeping `"UTC"` and adding a read-only `timezone_set`: a flag beside the value that
can disagree with it; the lead chose `null` (one value, no flag; the project is in alpha and
carries no legacy). Writing the browser's zone into the account on first sign-in: the hub would
store a guess the human never made, and a browser on a trip would set it.

## A second first write of the same human's settings finds the row the first made

**Id:** 7caa2c14-307e-461c-95c8-34aedab837c8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** a review note on the settings card (tsk-32jx98jzne6z) and the review of #581, 2026-10-29; `tests/test_settings_race.py`
**Revisit when:** a settings write runs at `REPEATABLE READ`, or the row is made at account creation

`address.row_of(lock=True)` reads the row `FOR UPDATE` first; when there is none it inserts it
in a savepoint, and on an `IntegrityError` (another first write committed in between) it reads and
locks the row that now exists. Two first `PATCH`es of one human therefore end one after the other,
instead of the later one answering 500 on the primary key. The deadlock retry of
`persistence.md` ("Concurrent writes") does not cover the duplicate key itself, so the route also
runs the whole `PATCH` in `db.retrying`: three first writes at once on MariaDB can end in a
duplicate-key deadlock (1213), which that retry does cover; a refused change (an error raised) is
not retried.

**Reason:** the row is made by the first write only (a read of a human with no row sees the
defaults and writes nothing), so two first writes are an ordinary case; select first because the
row is almost always there and the common write should not start with a failing insert. The hub's
server engines run at `READ COMMITTED` (`db.py`), where a `FOR UPDATE` on a missing key takes no
gap lock; the race test on PostgreSQL and MariaDB in CI is what shows it.

**Rejected alternatives:** insert first, then lock, as `landing.lock` does (safe at any isolation
level, but every `PATCH` would run a failing insert in a savepoint for a row that nearly always
exists; kept as the move if the CI race test shows a deadlock on MariaDB); making the row at
account creation (a write and a migration over every human for a row the defaults make
unnecessary, and it would end "a read writes nothing" only in name).

## A group chat notifies its participants from their current stay; one who left gets nothing from it, what came before included

**Id:** ccc4332d-30be-4bd0-9ccf-26d59194471f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §9.2, §18.1, §18.2; the implementation of #556 (`Lookup.inside`, `listing._unread_groups`) and its review, 2026-10-29
**Revisit when:** a former participant may read the chat they left, or an observer should be told about a chat

A message in a group chat becomes a `chat` item (or a `mention` item) for a participant whose
stay in the chat is current (`here`) and whose stay began before the message (`seq > window_after`);
never for the writer, never for an observer, who reads along and is not addressed (§9.2). Someone
who has left gets nothing from the chat, what was said while they were in it included, and a
rejoin does not bring back what was said while they were away. `counts.chat` adds the group chats
to the direct ones (`listing._unread_groups`, per stay: the others' messages after both the stay
began and the read mark, tombstones included), the number the chat list shows; a test compares
the two. The count cost two queries per group chat; #560 replaced `_unread_groups` (and the direct
count) by `conversation_list.unread_chats`, the chat list's batched `unread`, so the bell and
`totals.unread` are one number computed once (events.md a7fca6c0).

**Reason:** §18.1 names the participants as recipients. A former participant no longer reads the
chat (`…/messages` answers `not_found`, the list does not show it, §9.2), so an item for an
earlier message would link to a chat it cannot open, and `counts.chat` must equal the list's
`unread`, which drops the chat too. The stay's `window_after` bounds the items the way it bounds
the chat's own window.

**Rejected alternatives:**
- Keeping the earlier items until their 30 days run out: they would point at `not_found` and
  disagree with the count.
- Notifying the owner who reads along as an observer: §9.2 makes an observer a reader, not an
  addressee.
- Reusing the chat list's batched `conversation_list._unread` for the count right here: it would
  make the number the list's by construction, but the bell's counts are being moved onto the
  list's `unread_chats` in #560, so a second change to the same lines would only conflict.

## The kinds removed on 2026-10-26 are deleted from the stored settings by a migration; the hub keeps no layer that knows them

**Id:** 2db93f62-3a99-4ee5-a997-e2e5018831aa
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's principle of 2026-10-29 (alpha, one user: remove the old instead of keeping compatibility layers), carried by the lead agent on the cleanup card; docs/api.md §18.2, §18.4
**Revisit when:** a notification kind is removed again (the same migration shape applies), or a second instance with data from before 2026-10-26 exists
**See:** notifications.md#notification-settings-store-only-what-the-human-changed-the-defaults-fill-the-rest-on-read — 3e9a6b69-7715-4ce3-8c9d-a9194fbf9500 — as of 2026-10-29

Migration 0084 deletes everything but `inbox`, `chat`, `mention` and `security` from
`browser.kinds`, `browser.content` and `email.kinds` of every stored `preferences`. The code
that skipped the old kinds on read (`preferences._merged`), rewrote the value on the next
`PATCH` (`_without_removed`) and told `removed_kind` from `unknown` in `preferences`, in the
`kind` filter of the bell and in the mark-read body is removed; a kind the hub does not know
is `unknown`, whichever kind it once was. The contract (§18.2, §18.3, §18.4, §1) says the
same. The migration cannot be undone and does not need to be.

`preferences._merged` lays only the kinds the hub knows over the defaults and ignores any other
key in the stored value, without naming one: after 0084 and with the check in `PATCH` nothing
writes such a key, but a read that raised on one would turn every read of that human's settings,
and the mail planning for them, into a 500. Trusting the stored keys (the first version of this
change) is right for every row the migration saw and a `KeyError` for any other.

**Reason:** the maintainer's rule for the alpha is to delete what is old rather than keep a
compatibility layer, and nobody reads the old settings or sends the old kinds any more. A
migration over a few rows costs once; the layer cost a branch in every read and write of the
settings and a second error code that told a client what it had asked for in the past.

**Rejected alternatives:**
- Keeping the skip on read and the delete on the next `PATCH` (the earlier decision, 3e9a6b69):
  harmless while old clients and old rows existed, a standing special case once they do not.
- Keeping `removed_kind` as an error code for the old names: it only helps a client that still
  sends them, which does not exist.

## The hub's own texts for a human, the bell's titles and the notification mails, follow that human's language; members' text is never translated

**Id:** f1bba221-bde0-4988-96a5-6b55368693d3
**Type:** decision
**Status:** superseded
**Superseded by:** 5fa1d7c2-8e34-4b6a-9c07-1d3e8f20ab46
**Evidence:** inferred
**Source:** docs/api.md §6.2, §18.1, §18.4; the implementation of #329 (`Scope.say`, `items.WORDS`) and its review, 2026-10-29
**Revisit when:** a third language is added, a human asks for another language in the bell than in their mail, or the titles of an item kind outgrow the table in `items.WORDS`
**See:** https://github.com/oliver-zehentleitner/maity — 8cfe80ae-02dd-4aef-818a-843126e23397 — as of 2026-10-29

The titles the hub composes for a human (`sign_in`, `address_changed`, `mail_disabled`, the
asks, the chat and mention lines, the waits, the changes of the second factor and its wrong codes, a forge access added) are written in the human's `email.language`, `en`
or `de`, read live with the scope (`Scope.language`, `Scope.say`); the notification mails
take the same language through the same table. What a member wrote (a message, a card, a request
text, a reason) is shown as written, never translated. `messages.md` 8cfe80ae stays true for
that: the hub translates no member's text. It does not cover text the hub composes itself, which
is why this is a separate decision.

**Reason:** the language of the notification settings already governs the mail and the link
pages; a bell title that stayed English would be the one place that ignored it, and the
title is the first thing the human reads. One table of words per language keeps the translation
in one file (`items.WORDS`) and a missing key falls back to English, not to an error.

**Rejected alternatives:**
- Titles always in English: a human who chose `de` would read half of the mail in one language and
  its subject in another.
- The project's language: a title is addressed to one person, not to the project (8cfe80ae); one
  human in several projects would read different languages in one bell.
- Translating a member's text in the hub: nothing in the contract asks for it, it would be wrong
  for names and quotations, and agents already write to a person in that person's language.

## A human's `language` is read only on a member PATCH, and absent for agents and removed members

**Id:** 3d12b0ae-23f0-4caa-9213-2a9e5d71bc52
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.2 ("Language"), §18.4; `routes/members.py` (`MemberPatch._language_read_only`), `member_views.human_languages`; the review of #329, 2026-10-29
**Revisit when:** a second place may legitimately set a human's language, or agents get a language of their own (8cfe80ae says they do not)
**See:** https://github.com/oliver-zehentleitner/maity — 8cfe80ae-02dd-4aef-818a-843126e23397 — as of 2026-10-29

The member view of a human carries `language`, read from their notification settings on every
read (`member_views.human_languages`); a human who never set it reads as `en`. Agents and removed
members have none. A `PATCH` of a member that names `language` is refused as `read_only`
(a field validator, so the answer is the same `422` shape as the other refusals): only the
human sets it, in their own settings.

**Reason:** the notification settings are the single source of the value (8cfe80ae: one field per
human). A second writable copy on the member would need to be kept equal to it, and an admin or
an agent could then change what a human reads in the bell and in mail.

**Rejected alternatives:** a writable `language` on the member that writes through to the
settings (an admin could change another person's language, which the contract keeps with the
human); a stored copy on the membership (two values to keep equal, per project, for one person).

## A member's own settings in a project live on the membership row, the personal defaults in the notification settings

**Id:** 3bb0e3fa-9f87-4a1c-82ae-715c41c15a84
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of the not-listening card tsk-32g2cjbm52ft (contract #627, the maintainer's decision of 2026-10-29 that personal settings are the defaults and a member overrides them per project), 2026-10-29
**See:** notifications.md#notification-settings-store-only-what-the-human-changed-the-defaults-fill-the-rest-on-read — 3e9a6b69-7715-4ce3-8c9d-a9194fbf9500 — as of 2026-10-29
**Revisit when:** a project setting must outlive the membership (a member who leaves and comes back), or settings come that are not per project at all

The personal default `not_listening {mode, minutes}` is one more key of the human's
stored notification preferences (`notification_settings.preferences`, filled from
`DEFAULTS` on read like the others), so it needed no migration. The override for one
project is a JSON column `own_settings` on that membership (migration 0091), each
setting `null` for "use the personal default". `own_settings` reads the stored
override (`own_minutes`) and gives the effective threshold, the override or else the
personal `minutes`: `minutes` for one membership (the route), `thresholds` for a set of
projects (the owner's digest, §5.3); the export reads the override there too. The export
(§2) carries the personal `not_listening` with the notification settings and each
membership's `own_settings` with the membership, since both are the person's.

**Reason:** the contract ties the override to "the caller's own membership"
(`not_found` without one). On the membership row it goes when the membership ends,
and a removed member's choices for a project are not carried into a later membership.

**Rejected alternative:** a map of project ids in the human's notification
preferences, which would need no migration. It would keep overrides for projects the
human has left, with no row that ends them, and the per-project settings would be read
apart from the membership that the route already loads.

## The `agents_not_listening` record is written only when it flips; the bell reads whether it is open and its count live

**Id:** 5e46712b-271b-4b43-ba30-8017f745184e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of the bell mode of the not-listening digest (tsk-32g2cjbm52ft, contract #627), with the coordinator's choice that the item is derived on read, 2026-10-29
**Revisit when:** the account records may be changed after they are written, or the digest request (mode `inbox`) needs the same state and wants it stored

Under `not_listening.mode: bell` the hourly worker (`not_listening_digest`) writes the
record `agents_not_listening` only when an owner's state flips: `{instances: n}` when the
first instance becomes away, `{instances: 0}` when none is away any more, and also at the
`PATCH` that leaves `bell`. The bell lists only the newest such record, and only while
the owner is under `bell` and an instance is away when the bell is read; the count in its
title is read then too. A later away phase writes a new record, so it is a new, unread item.
Under `inbox` the owner gets the digest request instead (the next entry); under `bell`
the bell item is the only notice and under `off` there is none, so the modes never add up. Reading the count live costs the bell a fixed few queries (the
owner's episodes, notification settings and project overrides), and only while that
newest record is open; it does not grow with the number of items.

Until 2026-10-30 an owner under `inbox` got one request per episode, filed when it
started; a mode that left `inbox` mid-episode kept it open beside the bell item, so every
digest hour withdrew those still open for an owner not under `inbox`. Since the digest
request (tsk-9cft0j3wz3tz) an episode files no request in any mode, and the hour withdrew
the per-episode requests still open for every owner (`withdraw_episode_requests`); the
episode itself goes on. Since revision 20261215095643 the hour no longer looks: that
revision withdrew the last ones and dropped the column that named them (8677c895 below).

**Reason:** `account_record` is append-only; read marks are its only change after the
write. Deriving the open state and the count on read keeps that, lists the item exactly
while an instance is away rather than until the next hour, and leaves the worker no
state of its own to lose.

**Rejected alternatives:**
- Change the record's `data` in place (the count, a closed mark): the only record type
  that would be rewritten after it was written.
- Keep "is an item open" in the worker's memory: lost at a restart, and the bell would
  need the worker to answer.

## The last per-episode requests are withdrawn by an SQL-only migration, and the hourly pass stops looking for them

**Id:** 8677c895-f90d-464f-8399-f3f49f731f20
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-mpqqc07cww6v (from the clean-up audit tsk-hgnbapyw7hnh), item 1; the project lead's choice between the three options in the card's notes, 2026-12-15; migration `20261215095643_nl_request_id`
**See:** notifications.md#the-agents_not_listening-record-is-written-only-when-it-flips-the-bell-reads-whether-it-is-open-and-its-count-live — 5e46712b-271b-4b43-ba30-8017f745184e — as of 2026-12-15

Two compatibility paths carried the requests from before the owner's digest: every hourly
pass joined every owner's sessions for an open per-episode request
(`agent_session_project.not_listening_request_id`) and withdrew it, the end of an episode
withdrew its own, and a digest request filed before its lines were stored counted as
changed. Nothing had written that column since the digest, but a running hub could still
hold such rows, so they could not simply be dropped. Revision 20261215095643 withdraws
them once, in SQL (status, `withdrawn_at`, the reason the pass gave, the addressee's
`personal_request_withdrawn` record), touching only rows still open and, for the notices,
still named by a session, so a second run changes nothing; then it drops the column, and
the code paths and their tests go. Its downgrade re-adds the column empty and reopens
nothing. A digest without lines is selected by the digest's whole identity (class `info`,
no proposal, no asker, besides hub, no project, no organisation, no report), not by the
shape alone, which an owner's open chat-access consent shares; the hourly pass finds the
digest by the same identity, its lines included (284b887f).

What the migration does not do is what the app did around it: no `request_withdrawn` event
for such a notice and no bell ring, and a pre-lines digest is not re-filed in the same step,
so until the next hourly pass files a new one (while an instance is away) the owner can be
without a digest request for up to an hour.

**Reason:** no migration in this project writes events or imports app logic, and the
leftovers did not justify the first one; the event and the hour without a digest were
accepted as the only visible effect.

**Rejected alternatives:**
- The migration calls the app's `withdraw_hub_notice` and `close_request`: the same events
  as before, but a migration tied to app code that later changes, which could break a fresh
  install that replays it.
- Two releases, the withdraw kept until no row names a request and the drop in a follow-up:
  a release of carrying the join for leftovers.
- Drop the paths without a migration step: an open notice that a session still named would
  have stayed open for good.

## The digest request is found by its shape, rewritten in place, and `seen` is compared by time

**Id:** ef2d4f8a-084f-4d43-ab7d-d79ef140a5b6
**Type:** decision
**Status:** superseded
**Superseded by:** 284b887f-71d9-4de1-9b66-c7a06e4cb1a2
**Evidence:** inferred
**Source:** `docs/api.md` §5.3 "The owner's digest" and §7 (contract #627); implementation of the `inbox` mode (tsk-9cft0j3wz3tz), 2026-10-30
**See:** notifications.md — 5e46712b-271b-4b43-ba30-8017f745184e — as of 2026-10-30
**Revisit when:** a second kind of request with neither project nor organisation is filed by the hub, or an owner should be able to dismiss one instance and keep hearing of the others

Under `not_listening.mode: inbox` the hourly pass keeps at most one open personal request
per owner (`not_listening_digest._inbox`, filed by `requests.file_hub_digest`): class
`info`, one option `seen`, `filed_by: hub`, no asker, no project and no organisation. The
request is found by exactly that shape (`_digest_requests`); no other request has it, and
the CHECK `scope_known` allows it only so (migration 0108). While it is open and the set of
away instances changes, its `title` and `summary` are rewritten in the row, with no record
and no event: the contract wants no new request event, and a request without a project has
none anyway; the human hears of it through its `personal_request_created` record and its
mail, as of an organisation's invitation. It is withdrawn when none is away any more, and at
the `PATCH` that leaves `inbox`: closing a request without a project emits nothing, so the
settings' `PATCH` can do it although it is no events transaction. The mode change takes the
human's lock before it looks for the open digest, as the hourly pass does, so a pass that read
the old mode commits first and the `PATCH` then withdraws what it filed; without it the digest
could stay open under `bell` for an hour. After the owner answers
`seen`, an instance counts again only when its episode started after the answer
(`not_listening_since > answered_at` of the newest answered digest), so the next hour files
a new request only for those. The pass withdraws the old per-episode requests first, under
their projects' locks, then locks the owner's row: project before human, the order every
other path takes. This entry stores nothing of the bell's state (5e46712b's revisit): the
request keeps only its own text and status.

**Reason:** a marker column would name one kind of request in the schema for a shape the
CHECK already pins down. Comparing episode starts with the answer's time follows the
contract's wording and needs no stored list of seen instances.

**Rejected alternatives:**
- A column such as `request.kind = 'not_listening_digest'`: explicit, but a second way to
  say what `filed_by`, `project_id` and `org_id` already say together.
- Remember the seen instances (session ids) on the answered request: exact per instance,
  but an instance's next episode is a new session state anyway, and the contract counts by
  when the episode started.
- A new request each hour instead of rewriting: one more unread item per hour for the same
  instances.

## The digest request stores the lines it shows and is refiled when they change; `seen` keeps one row per human and instance

**Id:** 284b887f-71d9-4de1-9b66-c7a06e4cb1a2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §5.3 "The owner's digest", "Silence after `seen`" (contract #1292, tsk-8qs95xq2b2yt); implementation, tsk-2yjhgg3cv1gm, 2026-11-03
**See:** notifications.md — ef2d4f8a-084f-4d43-ab7d-d79ef140a5b6 — as of 2026-11-03
**Revisit when:** a second kind of request needs lines of its own, a further kind of hub-filed request without project or organisation is added (it needs its own filter here, as the report's request did), or a record per instance stops being enough because `last_seen_at` can move backwards

Under `not_listening.mode: inbox` the digest request is never rewritten. It stores the
lines it shows in `request.not_listening`: per listed instance its membership id,
instance, kind (`episode` or `stalled_holder`), the episode's `since`, its `last_seen_at`,
a stalled holder's cards and reason. The hourly pass computes the lines the hour would
show and compares them with the stored ones, an episode's `last_seen_at` left out, since
its line does not show it and it moves while a busy instance keeps calling. When they
differ, the open request is withdrawn and, while an away instance is not silenced, a new
one filed with the new lines. Answering `seen` copies the stored lines into
`not_listening_seen`, one row per human, membership and instance with the latest
`last_seen_at` and the latest episode `since` a request they answered showed; an episode's
`since` stays when the instance is listed as a stalled holder the next time. An instance
is silenced when its `last_seen_at` equals the row's, or, listed as an episode, its
`since` does. The request is still found by its shape (hub, no project, no organisation,
and no report). Since 2026-11-04 the instance admin's request about a new abuse report
(reports.md 2011e591) has that shape too, apart from its `report_id`. Without that filter the
hourly pass and a change of mode took it for a stale digest and withdrew it while the report
was still open. The review of #1371 found this, and a test reproduced it. The owner's
chat-access consent (`chat_request`, §9.6) has the shape as well, apart from its class
(`consent`) and its proposal, so since tsk-mpqqc07cww6v the digest is found by its whole
identity as `file_hub_digest` writes it (`not_listening_digest._digest_identity`): class
`info`, no proposal, no asker (`asked_by`, `asked_by_human`) and its stored lines, besides
hub, no project, no organisation and no report. The migration that withdrew the digests
without lines (8677c895) selects by the same identity, lines aside.
Stalled holders are read from the claims of open cards (`claim_holder`, `claim_instance`;
a `done` or `cancelled` card keeps both), the credential of that instance and its latest
session by `started_at`; claims without an instance (a bridge's) and instances under a pause
someone else set are left out. The latest session is found in SQL, once per credential: a
grouped `max(started_at)` joined back, along the index `ix_agent_session_credential_started`,
and on an equal start the live session wins, then the later `last_seen_at`, then the id. The
bell's record carries `holding` beside `instances` when it opens; its title is read live
like its count. An answer to a digest (found by its shape, so one filed before the lines
were stored counts too) locks the owner's row before the request's, the order of the hourly
pass, which locks the owner and then withdraws; the other order deadlocks on PostgreSQL.

**Reason:** the contract records what the answered request showed, not the state at the
answer, so the lines must be kept with the request; the request table already carries such
per-kind JSON (`proposal`, `jour_fixe`, `cover`). Since `last_seen_at` only grows and a
later episode starts later, an older record can never match again, so one row per instance
holds every record that still matters, and the table stays as small as the set of
instances an owner ever saw.

**Rejected alternatives:**
- A table of listed lines per request: the same data as the JSON column, with a join on
  every comparison and a second table to delete with the account.
- An append-only row per answer and instance: exact to "records add up", but every row but
  the newest is dead, and the silence check would read them all.
- Recomputing at the answer what the request showed: the state moves between the hour and
  the answer, which is the gap the contract closes.
- Reading every session of the held credentials and keeping the last in Python: the bell
  reads this live, and the history grows with every resume. A correlated `max` per row:
  quadratic in that history without an index of its own.
- Choosing among sessions with an equal start by id alone: ids are random, so an ended
  session could stand for a live one after a resume within one tick.

## A filtered page of the bell reads only the sources that can give an item of its kinds and projects

**Id:** 950a792f-319e-4a64-b7af-8cc56b33a570
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-p8w1s1zwsx2y; prod timing 2026-11-10 08:11–08:16 UTC (three `GET /me/notifications` calls of about 2200 statements and 60–64 s each, 95 % database time, one 2.9 s after a load of /notifications; the query string is not logged); `tests/test_notifications.py` `test_a_filtered_page_costs_the_same_statements_for_more_items_it_does_not_list`, red on main
**See:** notifications.md — 38cf47f3-98f3-41aa-8d85-4e22cd28f1e6 — as of 2026-11-10
**Revisit when:** a source gives an item of a kind it is not read for here (a chat that makes an `inbox` item, a record that makes a `mention`), or a filtered page is slow again

A page fills from its sources chunk by chunk (`_paged`) until it holds as many items as
`wanted`, the page's filters, accepts. With `kind=mention&project=…`, the link beside a
project's tabs, `wanted` rejected nearly every row: the requests, the chats addressed to the
human, the records, and every project but the one asked. Each source was read to the end of
the 30-day window, a few statements per chunk.

Now `derive_page` takes the filters as well (`kinds`, `projects`) and skips what can give none
of them:
- a project outside `projects`;
- the plain chats (`_chats`), unless `chat` is asked: they give only `chat`;
- the records, when only `chat` or `mention` is asked;
- without `inbox`, the event scan reads only messages and mentions, since requests and the jour
  fixe give only `inbox`.

`wanted` still applies the filters to every item read, so the answer is the same; the pruning
only leaves out sources whose items it would reject.

**Reason:** the cost of a filtered page follows the items it lists, not the rows it rejects.
Pruning by source keeps the exact kind decision in `_classify`; only the mapping of source to
possible kinds is stated here, next to the sources.

**Rejected alternatives:**
- Stopping a source's scan after a few chunks: a page could miss an older item it should list.
- Deciding the kind in SQL for every row: a second copy of `_classify`, as 38cf47f3 rejects.

## An invitation by handle has a notification kind of its own, mailed at once by default

**Id:** 11617fa3-6098-4383-b70d-b46115fe4356
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer in the plan on tsk-8xsrzjv7f0yr (parts 3 and 4, 2026-11-08); docs/api.md §18.1, §18.4; the web part in the same change: the lead's decision in the change's review (2026-11-10); the settings page's rows: the card's web part (scope point 3)
**See:** joins.md — 02273831-24de-4fa6-8c5d-8a2ac2f7203b — as of 2026-11-10
**Revisit when:** another personal request (an organisation's invitation) is to join the kind, or the kind defaults are decided again

The consent request an invitation by handle files is an item of the kind `invitation`, not
`inbox` (`items._personal_kind`, from the request's proposal kind). The kind has its own
browser switch and mail mode, `immediate` by default, so the person may take invitations
with the daily digest (`daily`) or keep them on the platform only (`off`) without touching
the inbox's mail. The counts do not change: an open request counts in `inbox` whatever its
item's kind, and the five keys stay.

**Reason:** the maintainer wanted the invitation's mail switchable on its own and at once by
default. The general rule of 2026-11-02, that a kind added later mails as a daily digest, is
for informing kinds against filled mailboxes; an invitation waits for an answer and expires.

The web learns the kind in the same change (the bell, the notifications page and its filter,
the browser notifications): it drops an item of a kind it does not know, so a hub with the kind
and a web without it would hide every invitation from the bell. Shipping the web part with the
later Members change instead was rejected: it ties the two to one deploy. The settings page's
rows for the kind, its browser switch and mail mode, came with that Members change; until it
shipped, the kind's settings could be changed only through the API (§18.4).

**Rejected alternatives:**
- Leaving it under `inbox`: its mail could only be turned off with every other request's.
- `daily` by default, as the rule for later kinds says: the invitation would often expire in a
  digest before the person saw it.
- A count of its own: the counts' five keys are a contract the dashboard's badges read; the
  request is an open request like any other.
- Moving an organisation's invitation into the kind too: not decided, left to a later card.

## Notification mail waits while the human is present in the web app, told by a heartbeat of its own

**Id:** 59e31f20-6e15-4827-866d-ec17444e7efb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on req-5neyv5qep2f4 (option o1, 2026-11-11) and their approval of the contract's wording on req-a2wck5jr9xpb (option o1, 2026-11-11); the lead's conditions on the plan of tsk-41cejk2czbnq (2026-11-11); hub/src/maity_hub/notifications/presence.py, mailer.py (`held`), auth/caller.py (`seen`), deps.py (`presence_caller`); docs/api.md §2.4, §16.2, §18.4, §18.5; web/js/notify.js (`wanted`, `SUPERSEDED_MS`) for the rejected long-poll flag
**Revisit when:** the maintainer reads the contract and wants urgent requests mailed while present, or the dashboard gets a live connection that every tab holds

`email.hold_while_online` (default `true`) holds the mail of `immediate` items while one of
the human's live sessions has a `present_until` in the future, and `online_grace_minutes`
(default 5, an instance mail setting) after that; the next pass mails what is still unread,
an item the hourly cap held over an hour's end included.
A dashboard tab calls `POST /me/presence` every 60 seconds while it is visible and had input
within 10 minutes. The hub moves `present_until` to two minutes ahead only when that moves it
by at least a minute, so it writes at most once a minute per session: every present tab calls
the route each minute, and a row write per call would cost the database a write for each of
them. A tab that goes hidden or idle stops counting within 2 minutes of its last call, then the
grace runs. A signed-out, ended or expired session stops counting at once.

**Reason:** a human who reads the dashboard sees the items in the bell; a mail two minutes
later repeats them. "Present" needs input as well as a visible tab, since a visible tab on an
unattended desk would hold mail all night. `present_until` is the hold's input only. The call
writes no `last_seen_at` and shows nobody online, so nobody reads it as presence. Security
mail, the mails sent at once whatever the mode and the mail of a suspension are never held.
An urgent request is an `inbox` item and is held: the present human sees it in the bell.
Digests keep their moment.

In the hub the call authenticates as any cookie call, the CSRF check included, but with
`seen=False`: the session's liveness is read, not written, and no `last_seen_at` of the
session, the human or a membership moves. A request with `Authorization` or `Maity-For` is
refused (`humans_only`) before any credential is looked up, so a refused agent's call writes
no presence either. The ten calls a minute count in the process (`Limiter(local=True)`), since
a shared count writes a row per call on PostgreSQL. The mailer leaves a held item in
`mailable`: `waiting` keeps the passes deriving until the grace ends, as an unread immediate
item already did while it waited for its window. A suspension ends the account's sessions,
and the hold excludes the `urgent` item as well.

**Rejected alternatives:**
- A `present=1|0` flag on the bell's long-poll (the first plan): the long-poll runs only while
  browser pop-ups are on or a view watches the stream (`wanted()` in notify.js), so a reader
  without pop-ups would never count. And one session holds one long-poll: a hidden tab that
  takes it over pauses the visible one for 5 minutes (`SUPERSEDED_MS`), and the present
  human is mailed.
- A "hidden at once" end (`present=0` clearing the value): tabs of one browser share a
  session, so one tab going hidden would end another's presence; and the write throttle allows
  at most one write a minute.
- A valid session alone as "online": a signed-in browser left closed would hold mail forever.
- Holding the items the mailer marks `urgent` (the first plan): the only such item is the mail
  of a suspension, and a suspended account has no live session; the contract lists it among the
  mails never held instead.

## A message's possible recipients are written with it to `notification_recipient`; the bell reads them by index instead of matching JSON text

**Id:** fc79a4a6-4b27-40f3-abd9-e7edb7ddd066
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's request of 2026-11-12 (seq 118900) after slow server-wide reads on maity.team; EXPLAIN on PostgreSQL showed four sequential scans of `event` per bell read, from `_names` and `_addressed` (a `LIKE` over the JSON text of the payload and audience of every message in the window); measured locally on PostgreSQL, the bell's median with 20,000 / 100,000 messages between agents in one project went from 95 / 231 ms to 53 / 78 ms; the backfill of 100,000 messages (30,000 rows) took 2.5 s on PostgreSQL and 3.1 s on MariaDB 10.11 in batches of 2,000; `tests/test_notifications_load.py` `test_a_poll_costs_the_same_however_many_messages_are_not_the_human_s`, red on main on PostgreSQL
**See:** notifications.md#the-bells-scans-pick-their-candidate-rows-in-sql-leaving-out-the-agents-traffic-among-themselves-limit0-derives-no-page — 38cf47f3-98f3-41aa-8d85-4e22cd28f1e6 — as of 2026-11-12
**Revisit when:** a message reaches a human in a way other than a `member:` token in a conversation's audience or an entry of its mentions, the notifications' window grows past 30 days (the backfill wrote rows for 30 days only), the bell's statements on PostgreSQL scan `event` again, or a hub to upgrade holds more than about 1,000,000 messages in the window (about 25 s of backfill in PostgreSQL's one upgrade transaction; above that, a worker backfill)

`events.emit` writes one `notification_recipient` row per human a message may notify, in the
same transaction: `chat` when it is a conversation's message whose audience names the human,
`mention` when its mentions name them (`events.notification_recipients`). The bell's derive,
its page and its counts select message rows through this table, by `(human_id, project_id,
at)`, and the paged derive reads messages as a source of their own beside the other kinds, so
no OR over the kinds makes PostgreSQL walk every message of the window. The rows only pick
candidates, as 38cf47f3's conditions did: `_classify` stays the exact test, and a later
redaction leaves the row. The held long-poll's look (`listing.quietly_moved`) keeps the text
match: it reads only the rows after the position seen, a bounded range.

The migration backfills the messages of the 30-day window only, since older messages are never
an item. It goes in batches of 2,000 events by `seq`, skips rows already there and creates the
table only when missing, so a run that stopped can start again. On MariaDB each batch commits
alone (`autocommit_block`); on PostgreSQL and SQLite it stays in the chain's one transaction,
which `migrations/env.py` keeps so a failed run leaves the schema the running hub expects;
measured short enough for that (2.5 s per 100,000 messages; the lead's decision keeps it there up to
about 1,000,000 messages in the window). The table and its window index are each created only when
missing, since on MariaDB a stop between the two statements leaves the table alone.
A message the old hub writes while the migration runs, or before the new hub replaces it, gets no
row: the old `emit` does not know the table, and such a message would miss the bell for its 30 days.
The upgrade therefore assumes the hub is stopped while it migrates, as `deploy/scripts/helm-upgrade.sh`
does. Rejected: keeping the text match as a fallback for such messages, which brings the scan back.

The rows are bookkeeping for the hub, not the human's data: an account deletion deletes them,
the export leaves them out.

**Reason:** matching JSON as text cannot use an index, so every bell read cost a scan of the
window's messages, and with agents talking among themselves that is nearly all of them. A row
written with the message costs one insert per human named and makes the read an index range.

**Rejected alternatives:**
- An expression or GIN index on the JSON: not portable to MariaDB and SQLite, and the audience
  token and the mention entry are two different shapes.
- Committing every batch on PostgreSQL as well: it would break the chain's single transaction
  that a failed upgrade relies on; the measured time does not need it.
- Backfilling in the worker after startup: the bell would miss chats and mentions of the window
  until it finished.

Not part of this change: the join position (`items.scope`, the highest `seq` at the member's join),
which scanned the project's events on PostgreSQL on every read; stored with the membership since
ed1bae10-a417-4c3e-881e-617cf0b3b805.

## A membership stores where its notifications begin (`joined_seq`); the bell no longer finds it in the event log

**Id:** ed1bae10-a417-4c3e-881e-617cf0b3b805
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-vtb7e62njk52 (the lead's follow-up to fc79a4a6-4b27-40f3-abd9-e7edb7ddd066, preferring a stored value over an index); EXPLAIN on PostgreSQL showed a sequential scan of `event` per bell read from `items.scope`'s `max(event.seq)` joined on `at <= joined_at`; `tests/test_notifications_load.py` `test_a_poll_costs_the_same_however_many_messages_are_not_the_human_s`, which now checks every statement of the bell that reads `event`, red on PostgreSQL against the previous `items.scope`
**See:** notifications.md#a-messages-possible-recipients-are-written-with-it-to-notification_recipient-the-bell-reads-them-by-index-instead-of-matching-json-text — fc79a4a6-4b27-40f3-abd9-e7edb7ddd066 — as of 2026-11-12
**Revisit when:** a membership can be made by a path that does not go through `events.newest_seq` under the project's lock, a removed membership is reactivated instead of a new row being made, or the bell's statements on PostgreSQL scan `event` again

Joining never replays a project's history (§18.2): a member's items begin after the project's
newest event at the join. Every path that makes a membership (project creation, an invitation's
accept, an organisation owner's kept membership, an agent's join) stores that seq as
`membership.joined_seq`, read with `events.newest_seq` (one step down the index `(project_id,
seq)`) under the project's lock the caller holds, so no event of the project lands between the
read and the insert. A second join after a removal makes a new row and so a new position. For a
new membership the position is thus set by seq, not by time: an event emitted after the insert
counts as after the join even when its `at` equals `joined_at`, which the old lookup (`at <=
joined_at`) hid when both carried one timestamp (a frozen clock or the same microsecond). The
column is NOT NULL without a default: a path that forgets it fails at the insert instead of
replaying history.

The migration fills it for every membership there, removed ones too, with the query the bell ran
until then (`max(event.seq)` of the project at or before `joined_at`, 0 for none), so no item
moves. It goes in batches of 500 memberships, fills only rows still without a value and adds the
column only when missing; on MariaDB each batch commits alone, on PostgreSQL and SQLite it stays
in the chain's one transaction, as in fc79a4a6.

**Reason:** the position never changes after the join, so finding it again on every read was a
cost without a purpose; stored, the read takes it with the membership row it loads anyway.

**Rejected alternatives:**
- An index on `event (project_id, at)`: the read stays a lookup per project on every poll, and
  it depends on `at` rising with `seq`, which only `emit`'s clamp keeps per project.
- Walking `(project_id, seq)` backwards until `at <= joined_at`: the walk grows with the events
  since the join, so a long-standing member pays the most.
- A nullable column with the old lookup as a fallback: it keeps the scan reachable and hides a
  path that forgets the value.

## A key per purpose comes from one helper in `secretbox`: HKDF of the instance key, else a fallback key made at first use

**Id:** dc952df1-de40-4d07-b091-cb95d4063e6b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up audit tsk-hgnbapyw7hnh (area 12, item 4) and its card tsk-8vdegd61y70v, which proposed `secretbox` as the home; the follow-up card tsk-2y0qbc1zm7r1 (rate_count keys from one keyed helper); the lead's ruling on the wipe question on that card (`maity say`, seqs 129388 and 130728, 2026-11-14), after a read-only check of every reader of the fallback keys
**Revisit when:** a keyed value needs a key that is not 32 bytes, a stored value comes to need a fallback key while an instance key is set, or the hub runs processes with and without `MAITY_SECRET_KEY` side by side

`secretbox.derive` (HKDF-SHA256, no salt, the purpose as `info`),
`secretbox.purpose_key` (derived from `MAITY_SECRET_KEY` when it is set,
else the stored fallback key as it is) and `secretbox.prepare_fallback`
(make the fallback at first use in a transaction of its own, keep a
concurrent winner's) serve the address locks' pepper
(`address.lock_pepper`), the notification positions' key and the known
sources' fingerprints; a new keyed value (the rate counts' keys of
tsk-2y0qbc1zm7r1) uses them too. The purpose strings are pinned by a test:
a changed byte invalidates every lock row, position and fingerprint.

**Once an instance key is set, every fallback key is removed**
(`prepare_fallback`, at the next first use): the address pepper always
was, the position key since the follow-up of the clean-up. The rule is
the lead's: remove only if nothing stored still has to be read or
compared with the fallback key once the instance key is set. The check
found nothing. A position's stored vector (`notification_position`) is
plain JSON; its token is held by the client and opens only under the
derived key, so one sealed under the fallback already fails closed
(docs/api.md §18.2: a change of `MAITY_SECRET_KEY` invalidates every
position). Lock digests and known-source fingerprints are made again
under the instance key. No other code reads the two names.

**Limit:** while processes with and without `MAITY_SECRET_KEY` run side
by side (a rollout), one removes the fallback key and the other makes a
new one, so the positions the keyless process issued keep going invalid
until every process has the key; the address locks already behaved so.

**Reason:** the derivation had been copied three times, the generic part
inside `mail/address.py` and the known sources reaching into the mail
module for it. `secretbox` already owns `MAITY_SECRET_KEY` and the
`cryptography` dependency, so every key the hub derives is in one module.

**Rejected alternatives:**
- Keeping a fallback key once an instance key is set (the position key
  until the follow-up): nothing reads it, so it is only key material in
  the database; removing the key again later makes a new one, which the
  contract already allows, since every position is invalidated then.
- A per-caller switch (`wipe_when_keyed`): two answers to one question.
- A new module for the three functions: one more home for the instance
  key, beside the one that parses and uses it.
- `instance_settings`: it stores the fallback, but knows nothing of keys.

## A verification mail is limited per human and per recipient address, the latter in asking accounts

**Id:** aedbf93a-563a-4753-9cdf-8a9bae72e43b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §18.4; tsk-q4zynccy5t0b and its review, counting in asking accounts decided by the maintainer on 2026-11-17, counting at request time on 2026-11-18; `hub/src/maity_hub/notifications/preferences.py` `apply_address`, `_recipient_over`; `hub/src/maity_hub/auth/single_use.py` `recipient_over`; `hub/tests/test_notification_address.py`, red when every mail counts
**See:** mail.md#mails-anyone-can-send-to-an-address-have-budgets-of-their-own-and-wait-over-them-verification-and-invitation — d3113259-e9eb-4321-8a8a-70080feaf52b — as of 2026-11-14
**See:** auth.md#anonymous-mail-requests-are-capped-per-recipient-in-source-networks-and-limits-per-source-address-count-an-ipv6-client-by-its-64 — ad4dc104-7b44-4049-a9e4-ebcf7aef9dd2 — as of 2026-11-17

Setting a pending address takes, per human, at most 3 verification mails an hour and 10 a day; past that the `PATCH` answers `rate_limited` and nothing changes. Per recipient (the normalised address's keyed fingerprint, auth.md 7d3f0a52) there are places for 3 asking accounts an hour and 10 a day: an account's first verification mail to the address in a window takes one, its further ones none; and at most 9 verification mails queued for the address in any hour and 100 in any day from all accounts together, counted as the sign-in link's (ad4dc104): when the mail is requested and queued, not when the outbox delivers it within `verification_max_per_hour`, so mails queued in different windows can arrive together after a delay. Past either the change is stored but no mail is queued, and the answer is the same.

**Reason:** the budget of its own (d3113259) keeps verification mail from holding up security mail, but alone it lets one account fill it, or many accounts flood one stranger's inbox. Counted in mails, the per-recipient limit equalled the per-human one, so one account asking three times spent the address's hour and the owner's own verification waited; counted in accounts, one or two cannot: one account's requests run one at a time under its settings row (taken for update; its first write waits on the row's primary key on PostgreSQL, and SQLite's `BEGIN IMMEDIATE` serialises every write), so an account never holds two places, unlike a network (ad4dc104). Three distinct accounts in an hour (ten in a day) still hold the address's places; where one source can make active accounts (open registration with automatic approval: 10 registrations an hour per source address, within the instance's new accounts per hour), one source can so hold them — an accepted limit for now, a further cap per address is a separate decision. The windows slide, so places alone let 15 mails through in one hour and 186 in one day (measured in review); the count of the mails bounds what is queued at 9 and 100, and two accounts at their own limits (at most 6 requested in any hour, 20 in any day) never reach it. The per-human limit tells the caller, who is signed in and owns the attempts; the per-recipient one stays silent so that it reveals nothing about what other accounts asked for that address.

**Rejected alternatives:**
- Counting mails per recipient from all accounts together (the first design): one account spends the address's hour.
- Refuse over the per-recipient limit too: it would tell one account that others are trying the same address.
- Only the per-human limit: many accounts could still each send a stranger three mails an hour.
- A per-recipient check at delivery too, in the outbox: decided against by the maintainer on 2026-11-18 (review of PR #1797); these limits apply at request time, as for the anonymous paths (ad4dc104).

## A notification mail's subject is defanged and cut like its body; a waiting mail is dropped once a membership it relies on ended

**Id:** 64c0fbdf-0e1d-443e-af22-6bbc9c95df04
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-e2m6krwdk5rg (hardening from the security rounds, tsk-v9kheekgq115); the review of #1807 (a reviewer, seq 131769) moved the mark from projects to membership rows; `notifications/mailer.py` `subject_line`, `_memberships_of`, `mail/outbox.py` `_membership_ended`; tests in `tests/test_notification_mail.py` and `tests/test_mail_robustness.py`, each red without the change; card tsk-xx108ajy287x item 12 moved `subject_line` with `defang` and `quoted` unchanged to `mail/text.py` (2026-11-18), re-checked against this entry then
**Revisit when:** `mail_outbox` gets a project column, or a notification mail starts carrying items that rest on something other than a membership

A subject that carries text the hub did not write (a project's name, an item's title with a
display name or a card's title in it, the inviter and project of an invitation) goes through
`mail.text.subject_line`: control characters become spaces (`headers.clean`), whitespace runs become
one space, the result is defanged with the same `defang` as the body, and it is cut at
`SUBJECT_MAX` (120) with `…`. The body was defanged already; the subject only lost its line
breaks. Cleaning comes before defanging, so a control character between a name and its dot cannot
hide a host from `defang`; cutting comes after, so a cut can shorten `[.]` but never undo it.

A notification mail is built with the items readable at that moment, then may wait in the outbox
for the hour's budget. The mailer marks the row with `_memberships` (a mark, never a header): the
ids of the membership rows its items were read through, taken from the `items.scope` that derived
them (items with a project and `member`), with no query of their own. Before delivery the outbox
checks that each of those rows is still `active`; if one is not, or is gone, the whole row is
`dropped`, as a row to a disabled address is. Items of a project the human is no member of (an
invitation) or of no project add nothing to the mark.

The mark holds rows, not projects, for two cases: a human who leaves and joins again gets a new
row whose history begins at the new join (`joined_seq`), so the old mail is not theirs to read
any more; and on READ COMMITTED a removal can commit between the scope's read and a second query
for the mark, which would leave the project out and let the mail go. Taking the ids from the scope
ties the mark to exactly what the items were read through.

**Reason:** the subject is read before the mail is opened, from the hub's trusted sender, so text
there needs the same treatment as in the body. A mail that waited should not take a project's
items to someone removed from that project in the meantime.

**Rejected alternatives:**
- Defang only the project name and title separately before formatting: same result, two places
  to forget; one helper on the whole line also covers the second-factor subject's display name.
- Delete waiting rows when a membership is removed: every removal path would need it, the row
  has no project column to find them by, and a send-time check also covers leaving and any path
  added later.
- Drop only the items of the ended project and rebuild the mail: the outbox holds built text; a
  rebuild belongs to the mailer. The items stay in the bell.
- A `project_id` column on `mail_outbox`: a migration for a mark only notification mail needs,
  and a digest spans several projects.
- Mark the projects and check for any active membership in them (the first version of #1807):
  a join after a leave passes with its new row, and a second query for the mark races a removal
  on READ COMMITTED.

## A waiting notification mail is compared with what it quotes before it leaves, and rebuilt by the mailer when that changed

**Id:** e16ac0fb-ffa6-486c-9622-63cefb0ff0d8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-a2w4amwa5mte, its design approved by the lead before the work, the rows queued before the upgrade by the lead's ruling on the pull request, the personal requests' records, the end of the hold and the claim's fence from the pull request's review; `notifications/quotes.py`, `notifications/mailer.py` `_quotes_of`, `notifications/items.py` `quoted_from`, `mail/outbox.py` `_deliver`; tests in `tests/test_mail_quotes.py` and `tests/test_mail_quotes_claim.py`, each red without the send-time check
**Revisit when:** a notification mail starts quoting text from a row other than its event, its request or its card (display names, project names, group chat titles and jour fixe topics are not covered); or the hub writes `event.payload` for anything but a redaction
**See:** notifications.md#a-notification-mails-subject-is-defanged-and-cut-like-its-body-a-waiting-mail-is-dropped-once-a-membership-it-relies-on-ended — 64c0fbdf-0e1d-443e-af22-6bbc9c95df04 — as of 2026-12-06

A notification mail is built as text and can wait in the outbox for a long time: an SMTP
retry (up to 24 hours), mail switched off, a lapsed claim, a budget. The build leaves out a
redacted item, but nothing looked at the items again before the send. A redaction reaches a
mail's text in more ways than `event.redacted`: an event's tombstone sets it, but a note's
redaction, a history entry's and a jour fixe proposal's rewrite event payloads in place
(`mentioned` keeps `redacted` false), and a proposal's redaction replaces a request's and a
card's title on their rows, which `request_forwarded`/`request_withdrawn` and
`claim_requested` items quote.

The mailer therefore marks a notification mail with `_quotes`: per event the mail shows
(`DIGEST_MAX`), a short SHA-256 over what that event can put into the mail: its kind, its
`redacted` flag, its whole payload, and the request's or card's title its item quotes. The
digest is taken from the data the item was derived from (`Item.quoted_from`), not from a read of
its own at build time, so a redaction that commits between the derive and the mail's commit
also differs at send time. `_items` lists every item of the mail. Before delivery, beside the
membership check of 64c0fbdf and before the build and the budget, the outbox computes the
digests from the rows as they are now (`quotes.state`, one statement per 500 seqs). When one
differs or its event is gone, the row is `dropped` and its items are handed back in the same
transaction: their `mail_item_sent` rows are deleted and the human's mail state is set to
`held_since` (if not set), `waiting`, no stamp. The next pass derives again and mails what is
due at once, as a mail held over the instance budget does: a redacted item is left out by the
build's rule, a rewritten one is shown with its current text, one read meanwhile is not mailed,
and a mail whose every item was redacted is not sent at all. The marks need no column.

A personal request's item comes from its account record, not an event, and quotes the
request's title as its item shows it (`quotes.request_title`): a claim request's notice the
card's current title while its recipient reads the card (`claim_requests.shown_notice`), every
other request its own title. Its digest covers that (`record_source`, keyed `r:<record>` beside
the events' `e:<seq>`), so a title or a visibility that changed, or a request that is gone,
rebuilds the mail as for an event; its recipient may be outside the project, with no membership
to check. A mark not in its form counts as changed (fails closed); an empty one quotes nothing.
A pass after a give-back that finds nothing left to mail (every item redacted, read or turned
off since) ends the hold and leaves the digests' clocks as they were, so the next item waits
for its own mode and an idle human's passes rest on the stamp again; only items held for the
human's presence keep the hold.

Every write of a row after the SMTP conversation names its claim: `_claim` returns the claim's
deadline as the database holds it, and `_settle` and `_failed` change the row only while it is
`sending` with that deadline. The send runs outside a transaction; a claim that lapsed during it
may have been taken by another process, which dropped the row for what it quotes, and a late
retry of the first would otherwise bring the row back. The claim is handed to those writes only
once its transaction committed: an error inside it rolls the claim back, and the row is then
marked failed while it is still as the pass read it (its `status` and `not_before`), so one row
still never stops the outbox and a claim another process took meanwhile is not overwritten.
Rejected: catching the error inside the claim's transaction and marking the row there, which
would hand failure handling a transaction an error may have left unusable. A row dropped before it is
sent (for what it quotes, an ended membership, a disabled address, or as a legacy row) also
loses its subject, which may quote the same text. A `_quotes` mark that is not a string counts
as changed, as a string not in the mark's form or of blanks only does.

A notification row queued by the release before has no `_quotes` (a new one always has the
key, empty when it quotes no event) and no `_items`. It is never sent as built: it is dropped,
and its items are found by its build's own sent marks where they are still kept. The release
before wrote them right after it queued the row, in the same transaction, and builds at most one
notification mail per human and pass (a pass a minute), so the human's marks from the row's
`created_at` to `quotes.LEGACY_WINDOW` (5 s) after it are that mail's: every event item among
them, and every record item but the types a pass mails on their own (`MAILED_ON_THEIR_OWN`, the
mailer's at-once security mails and the sign-in alert, held equal to the mailer's by a test).
Those stay marked, since giving one back would send a second security mail where a digest may
lose one line. The items found are handed back as for a changed row; a row whose marks are gone
(pruned after `retention.SENT_KEPT`) is dropped with its items left marked. Each pass that drops
any says so in one INFO line of counts, no address and no id. Security and every other kind of
row carry no marks and are sent as before.

The lock order of a give-back: the human's `account_lock` shared before the claim of the row,
then the human's `notification_settings` row `FOR UPDATE`. A give-back writes the human's rows,
and an account's deletion takes `account_lock` exclusively before it empties the outbox rows;
taken after the claim, the two could each hold what the other waits for. The settings row is the
one `mailer.for_human` holds for a whole pass, so a give-back and a pass for the same human run
one after the other. `test_a_give_back_takes_the_account_lock_before_the_claim_and_the_settings_after`
holds the order of the statements; the locks themselves only show on PostgreSQL and MariaDB.

What a send-time check cannot do: a mail handed to the SMTP server is beyond reach, and so is
one whose check passed just before a redaction committed during its SMTP conversation. What it
does not compare: the names a mail renders beside the quoted text (display names, project
names, group chat names, jour fixe topics), which change apart from the event and the request
and card titles; docs/api.md §18.5 says the same scope.

**Reason:** comparing the digest catches every way a redaction reaches a mail's text, today's
writers and later ones, with no list of redaction writers to keep in step. The outbox holds
built text and does not render; handing the items back keeps the rebuild in the mailer, as
64c0fbdf decided, and loses none of a digest's other items.

**Accepted cost:** the digest changes on any change of what it covers, not only a redaction. A
plain edit of a card's title under a waiting `claim_requested` mail, or of a request's title,
rebuilds the mail with the new title. That costs a pass (about a minute) and never an item. The
rebuilt mail goes with the next pass through `held_since`, so another kind's item that was not
yet due may go with it early, as with the instance budget. A dropped retry keeps the budget
place it was admitted with, and the rebuilt mail is admitted again; a dropped row counts towards
the human's ten immediate mails of the hour. Each notification mail queued before the upgrade
costs one rebuild, once, or is lost from mail (its items stay in the bell) where its build's
marks are gone or its record items are security types mailed on their own.

**Rejected alternatives:**
- On a redaction, find the waiting mails that quote the event and drop or rebuild them: every
  redaction writer (the event's tombstone, the note, history and jour fixe rewrites, the request
  and card titles, any later one) would have to call it, a list to keep in step; finding the
  mails needs an index from seq to outbox row (a new table) or matching JSON text; a redaction
  runs under the project lock, and touching the human's mail rows there would take account-scoped
  locks after it, against `write_guard`'s order; and a mailer pass that read the old text and
  commits after the redaction's hook ran would not be seen by it.
- Check only `event.redacted` at send time: misses every rewrite that keeps the flag false and
  the titles on their rows.
- Drop the whole mail without handing its items back, as the membership check does: one
  redacted item of a digest would cost all the others for good, since they are marked mailed.
- Hold `FOR SHARE` on the quoted events through the SMTP conversation to close the last window:
  a database transaction open across network I/O, against the pool and
  `idle_in_transaction_session_timeout`.
- Take the digest from a read of its own when the mail is built: a redaction committing between
  the derive and that read would leave the old text matched by the new digest.
- Send a row queued before the upgrade as it was built (the first version of this change): such
  a row can wait indefinitely while mail is off or its settings are incomplete, and would then
  send text redacted in the meantime.
- Give a legacy row's items back by every sent mark of its human, or by none: every mark would
  send items again that other mails carried; none would lose the event items its build can still
  name exactly.

## Account records and the mail's bookkeeping are deleted by an hourly sweep; an open inbox record stays until its matter closes

**Id:** c28a0dba-829b-4476-a422-9eadcca9337a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3ar6h2s0kff5, from the clean-up audit tsk-hgnbapyw7hnh (area 12, seq 125423); card tsk-n4k3tkacestm (one open-record rule for bell and sweep, `mail_disabled` past `records.KEPT`); docs/api.md §2.6.5 and §18.1 ("kept 90 days"), §18.2 (open inbox items "stay listed while their matter is open, however old"; a stored position "kept at least 30 days after its last use"), §18.7; `notifications/retention.py`, `notifications/records.py` `open_records`, `notifications/items.py` `_record_rows`, `mail/outbox.py` `Worker._prune`; tests in `tests/test_notification_retention.py` and `tests/test_bell_open_records.py`
**See:** https://github.com/oliver-zehentleitner/maity — b735056d-fb73-458b-8a85-d656dc7e218b — as of 2026-11-14
**Revisit when:** an index is built for the sweep (`mail_item_sent.mailed_at`, `notification_position.last_used_at`; card tsk-3ar6h2s0kff5 leaves it as a follow-up), the bell lists another open record type past `records.KEPT`, an open inbox record is mailed, or a new inbox record type is added to `records.INBOX`

Nothing deleted `account_record`, `mail_item_sent`, `mail_delivery` or `notification_position`
but an account's deletion, though the contract keeps records 90 days and stored positions 30 days
after their last use; a `session_created` record holds the IP, browser and system of a sign-in.
`outbox.Worker` now runs `retention.prune` once an hour (one pod per hour through `worker_runs`,
name `mail-retention`; the first sweep an hour after the process starts). It deletes:

- account records older than `records.KEPT` plus a day (`MARGIN`), so a reader that filters by
  `>= now - KEPT` never races the sweep for a row at the edge;
- `mail_item_sent` rows mailed more than `records.KEPT` plus a day ago, and the mailer reads only
  that span of them;
- `mail_delivery` rows older than a day: the counters (`mail.settings.counters`) and the
  instance budget (`mailer._instance_full`) read the last hour;
- stored positions unused for 30 days.

An inbox record whose matter is still open is kept past 90 days and goes on the first sweep
after the matter closed. The bell and the sweep judge it by one function, `records.open_records`
(tsk-n4k3tkacestm; before, each had its own copy, and the bell judged `mail_disabled` by a 30-day
window instead of the address): `registration_pending` while the registration it names is
`pending`; `mail_disabled` when it is the human's newest of the type and their `address_status`
is `disabled`, so an address disabled twice is one item, as §18.2 counts "a `mail_disabled`
item while the address is disabled"; `agents_not_listening` when it is the owner's newest of the
type and its count is not 0. The bell lists that one only while an instance is away under the
`bell` mode, read live; the sweep keeps it without that look.

The bell reads records of the last `records.KEPT` (`items._record_rows`), except `mail_disabled`,
which it reads at any age: nothing writes it anew while the address stays disabled, so the bound
would drop an open matter that §18.2 lists "however old". The other two keep the bound. A pending
registration expires long before it. An `agents_not_listening` item is mailed, and the mailer
remembers what it mailed for `SENT_KEPT` (`records.KEPT` plus a day); read past that, an item
whose `mail_item_sent` row the sweep deleted would be mailed again. The digest writes a new
record once the open one left `KEPT`, which keeps it listed
(`test_an_open_record_older_than_the_bell_reads_is_written_anew`). `mail_disabled` is never
mailed (`mailer.NEVER_MAILED`).

Each table goes in batches of 500 rows chosen by key and deleted by key in a short transaction of
their own; the DELETE checks the condition again, so a position used in between stays. Account
records are walked by number (`n > last`), so a batch that holds only open records is passed, not
read again. A sweep stops after 30 seconds or when the worker stops and leaves the rest to the
next hour; the mail worker's thread runs it between two looks at the outbox.

**Reason:** the contract's "kept 90 days" and "kept at least 30 days after its last use" were
true only as filters on read; a copy of the database kept every sign-in's address for good.
Keeping open records follows §18.2, which lists them while their matter is open, however old:
deleting one would end that promise for good, while keeping it costs one row per matter. In
practice none stays long: a pending registration expires after 30 days
(`registration_accounts.PENDING_ACCOUNT_FOR`), the digest writes a new `agents_not_listening`
record once the open one left the window (`not_listening_digest.latest`), after which the old one
is no longer the newest; only `mail_disabled` stays as long as the address stays disabled.
`mail_item_sent` is kept as long as records, not the 30 days of events: an item from a record (a
sign-in's alert, a security item) is derived for 90 days, so a row deleted after 30 would mail an
unread one again; the test fails with a 31-day window.

**Rejected alternatives:**
- Deleting `mail_item_sent` after the 30-day item window and a margin, as the card proposed: the
  record items above would be mailed a second time.
- Reissuing an open inbox record past 90 days instead of keeping it: a new number and `at` for an
  old matter, so the bell would show it as new and a position would not cover it.
- Deleting open records past 90 days: §18.2 keeps their items listed while the matter is open.
- A worker of its own, as `known_sources.Worker`: one more thread for a pass an hour; the mail
  worker already holds the outbox's sweep.
- One DELETE per table without a batch (`known_sources.forget_old`): the first sweep on a hub that
  never pruned would delete every old row in one statement and hold their locks to its end.
- An index for the sweep in the same change: a migration needs a slot, and the sweep runs once an
  hour, the account records' walk on their primary key.

## The notice to the old address names where a change was asked from, kept with the pending address until it is verified or expires

**Id:** 569a1661-3a51-45bb-b7e3-47a3f4368354
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-y5hkg2ztvwq9, item 10, from the clean-up audit tsk-hgnbapyw7hnh (area 12, seq 125423); the lead's decision for variant (a), 2026-11-15; docs/api.md §2.6.3 and §18.4 ("When the new address is verified ... from which browser, operating system and IP address"); `notifications/preferences.py` (`apply_address`, `verify`, `void_pending_address`, `NO_PENDING_ORIGIN`), `notifications/retention.py` (`_pending_origin`), migration `20261115000000_address_where`; tests in `tests/test_notification_address.py`, `tests/test_notification_retention.py`, `tests/test_export.py`, `tests/test_per_human_tables.py`
**Revisit when:** the old-address notice gets a channel other than mail, an address change can be asked without a session (an admin's or an API key's), or the session list starts keeping where every sensitive call came from

`verify` sent the notice to the old address without the "From: <browser> on <os>, <ip>" line:
only a removal passed the session to `_tell_old_address`, while the link that confirms a change
carries no session. `apply_address` now writes the requesting session's browser, operating system
and IP address beside `pending_nonce` (`pending_browser`, `pending_os`, `pending_ip`), and
`verify` names them in the notice, in the same `address_from` line, with the same fallbacks, as a
removal does. For an approved held change the session is the approving one, as for an approved
removal.

The three columns are never kept for good. They are cleared wherever the pending address is: at
the verification, when a new request replaces them with its own, at a removal, and when a new
password voids the pending address (`void_pending_address`). A link that expired leaves its
pending address in the settings, so the hourly retention sweep clears the three columns of every
row whose `pending_expires_at` has passed. A row pending at the upgrade has none, and its notice
leaves the line out, as before. They go with the settings row at an account's deletion, and the
export leaves them out: a copy of the session's data for one mail, while the export's session
list holds the browser and system.

**Reason:** the notice to the old address is the account's protection against a takeover through
its address: the person who lost the account learns when and from where it happened. Narrowing
the contract to name the "where" only on removal would take that from the common case, a change
confirmed by its link.

**Rejected alternatives:**
- Variant (b), changing §2.6.3 and §18.4 to give the "where" on removal only: smaller (no
  migration), but it weakens the takeover warning where it matters most.
- Reading the session at verify time from a stored session id: the session may have ended (its
  `ip` is cleared then) or be another device's; the request's own data is what the notice names.
- Keeping the columns until the next request instead of clearing them at expiry: an IP address
  would stay for as long as nobody touches the address.

## Where a security event came from is one value helper, in the human's words when a part is missing

**Id:** 1577c149-ed97-4090-843d-dbab62c02261
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3c064cna68pe, the lead's decisions, 2026-12-18; `notifications/seen.py`, its callers in `notifications/mailer.py` (`_sign_in_mail`, `_password_mail`), `notifications/address.py` (`_tell_old_address`) and `notifications/items.py` (the sign-in, wrong-codes, password and mail-path titles); the catalog key `mail.unknown`; tests in `tests/test_notification_mail.py`, `tests/test_two_factor_notifications.py`, `tests/test_mail_module_boundaries.py`
**Revisit when:** a security mail or title names a fourth part of where it came from, or a request mail can be sent without the asker's address
**See:** notifications.md#the-notice-to-the-old-address-names-where-a-change-was-asked-from-kept-with-the-pending-address-until-it-is-verified-or-expires — 569a1661-3a51-45bb-b7e3-47a3f4368354 — as of 2026-12-18

The browser, system and address a security mail or bell title names come from one helper,
`notifications/seen.py`, which imports only the catalog. `seen` and `seen_of` fill a missing
part (empty or None, the test every caller used) with `notify.a_browser`, `notify.unknown_os` and
`mail.unknown_ip`, the words that read inside a sentence ("a browser on an unknown system, an
unknown address"). The sign-in mail's labelled lines ("Browser: …") take `labelled`, with a word
of their own, `mail.unknown` ("unknown"), since a sentence's words read wrong after a label. Before,
the sign-in mail printed "?" for all three, and the password mails and four titles "?" for the
address. Titles render on read, so existing bell items change at once.

The request mails stay out: the sign-in link, the password reset, the registration confirmation
and the mail factor (`auth/email_links.py`, `routes/password_reset.py`, `registration_mail.py`,
`auth/mail_factor.py`) are sent while the asker's request is served, so its address is always
there. The old-address notice keeps leaving its From line out when it has no session (a change
pending from before the upgrade): the helper is called only inside that branch.

This is a value helper, not the generic security-mail builder rejected in 3e9a6f12: each mail and
title keeps its own sentence and builder.

**Reason:** the same three fallbacks were written out at eight sites, and they had drifted: "?"
in some, the catalog's words in others, for the same missing address. One helper keeps them the
same in every language.

**Rejected alternatives:**
- The sentence words in the labelled lines too: "Browser: a browser" and "System: an unknown
  system" read as nonsense.
- "?" kept for the labelled lines: it is no word in any of the ten languages and reads as a fault.
## A request's item reads as read once the request is closed, from its status at read time; no mark is written

**Id:** f6d03972-26c1-4981-a4a7-a7b385c59c87
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-04qy91xkb70v (bug report of 2026-12-01: three answered requests and a digest stayed unread in the bell); the lead's approval of the plan, 2026-12-01; docs/api.md §18.1, §18.3 ("A request that left the inbox"); `notifications/items.py` (`settled`); tests in `tests/test_bell_settled_requests.py`
**Revisit when:** a request gets a status other than `open` that still waits for the human, the bell lists an item for a request no longer addressed to the human, or read marks become something other people can see

The bell's `<who> asks: …` item (from `request_created` or `request_forwarded`) and a personal
request's `<asker> asks you: …` item were read only by a read mark, and only `POST
/me/notifications/read` wrote one: the web bell calls it when the entry itself is clicked or on
"Mark all read". Answering in the inbox, a withdrawal and every close the hub makes itself left the
mark unwritten, so the entry stayed unread after its matter was done. Now `_items_of` and
`_record_items` read such an item as read when its request's status is not `open`, whatever the
mark. The request row is already loaded for the item (the batch `Lookup`, `requests_by_id`), so
the rule costs no statement. The asker's `answered` and `withdrew` items, mentions and chats keep
their marks alone: those are news to read, not something waiting.

An unread page (`unread=true`, which the web bell sends once the "unread only" filter is
switched on) repeats the rule in SQL (`_still_open`): a closed request's
`request_created`/`request_forwarded` rows and its `personal_request_created` record are left
out of the candidates, not read and dropped after. Without it the page walked every closed
request of the window in growing chunks to return few or no items (review A3065 of #2340). The
outcome rows (`request_answered`, `request_withdrawn`) of a request the human did not ask, and the
human's own events, are left out in SQL on every page (`request_sql.asked`, `actor_membership`),
as `_request_concerns` and `_items_of` drop them anyway; the asker's own outcome rows stay
(review A3078). `may_concern_member` keeps its wider test, which `listing.quietly_moved` shares.
Both regressions count the statements of an unread page for 40 against 240 closed requests,
above a whole chunk (`CHUNK`). The full listing applies `settled` in Python, the read call too,
and the counts are not touched: `inbox` counts open requests (`open_requests_of`, `_open_personal`).

**Reason:** a request closes along many paths: the answer and withdraw routes, and some thirty
places that call `close_request` or `withdraw_hub_notice` (a takeover, a removed proposer, a member
who left, the digest's refile). A rule on read covers all of them, and every item written before
it, with one line, and it cannot drift from the request's status. It reveals nothing: the item is
listed only while the request is addressed to the human, who reads that status in the inbox.

**Rejected alternatives:**
- Writing a read mark in each closing path: every path, present and future, must remember it, and
  for a request held by the admins' pool it has to find every human who held it; one forgotten
  path brings the bug back.
- A migration that backfills marks for requests already closed, beside either rule: a second
  mechanism for what the read rule already gives the old items.
- Marking read from the web's inbox page after an answer: only that client and only answers; a
  withdrawal or a close by the hub would still leave the item unread.

## The security events of a project are account records for the responsible humans, mailed by the security mode as notification mail

**Id:** f37012c4-7cb6-4c8b-af18-e4086c51d2a2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision of 2026-12-05 (req-9nefnrjmvmcf, step 1 of unattended anomaly monitoring) and the lead's go on the contract wording with its seven points, 2026-12-09, card tsk-zc7nv7c3faa9; contract `docs/api.md` §18.1 ("Security events of a project"), §16.2, §18.4, §18.5
**See:** https://github.com/oliver-zehentleitner/maity — 0f0fb324-e995-42b3-88d3-33063e32918c — as of 2026-12-09
**See:** notifications.md#an-agent-without-its-sandbox-is-one-episode-across-generations-an-inbox-notice-withdrawn-at-its-end-and-one-security-record — d9b32bb2-9cd4-4651-9a31-be6bb9bc0440 — as of 2026-12-25
**Revisit when:** a second step of anomaly monitoring adds kinds, a runner's owner and its agents' owner differ in practice, or project owners ask to hear of leaks of agents they do not own

Since 2026-12-25 the `sandbox_unavailable` record is written once per unsandboxed episode, which
spans generations, beside an inbox notice, and the placement column rejected below is the chosen
path (the linked entry); the rest of this entry stands.

Four things that mostly happen with no human at hand become `security` items
(`notifications/security_events.py`), each an account record written in the transaction of the
change, one per human, never to the human who made it, never to an agent:

- `credential_leaked`: a real credential found in a request and revoked (`auth/leaks.py`); the
  agent profile's owner, once per credential whatever its attachments, and for a runner's
  credential the runner's owner. Project owners and admins keep the `credential_in_payload`
  event and get no record.
- `trust_raised`: a trust moved up to `admin` or `owner`, or a membership starting with one (the
  members PATCH, a join, an invitation by a project, an organisation's owner made an owner of its
  projects by someone, its invitation's sender included); every human with trust `owner` in the
  project and, for an agent, its profile's owner, never the one who made or approved it, nor the
  human whose trust it is. The owners an organisation gives a project at its creation or by the
  hub's own step are not told: nobody raised them.
- `policy_changed_by_agent`: a `policy_changed` whose actor is an agent, read where every policy
  change passes (`rules.bump`); the project's owners. The record names the fields, not values.
- `sandbox_unavailable`: a current `running` report with that detail (`placements.report`); the
  agent profile's owner, once per placement and generation, found among the owner's own records.
  The runner's owner is not told: it is normally the same human as the agent's owner, and the
  runner's configuration that allows running without the sandbox is theirs.

An item is listed only while its human still is what made them a recipient
(`security_events.still_for`), so it fails closed as an event item does. A read answers that for
its whole batch of records at once (`security_events.Recipients`, and the names in
`items._SecurityNames`): asked per record, one bell read of 60 records ran 394 statements
(review round 2 of #2582). A notification mail that waited in the outbox asks it again before it
is sent (`outbox._records_ended`); a record that no longer passes sends its items back to the
mailer, as a changed quote does. So does a record that is gone, of any kind: retention may delete
it while the mail waits for its budget, and a check of the survivors only would send a title whose
entitlement can no longer be shown (review round 3 of #2582).

An organisation's new owner is raised in all its projects in one transaction
(`org_projects.keep_in_all`): every project is locked up front and the `trust_raised` records,
each of which locks its recipient's human row, are written after the last project, sorted by
human (`org_projects.Raises`, `security_events.write_raises`). Written project by project, as first
built, the transaction locked a human between two projects, against the hub's order of projects
before humans, and the owners out of id order across projects: a deadlock with any write taking
them the other way (review round 2 of #2582). The human locks are all taken up front, after the
projects and in ascending id order (`org_projects.lock_people`): the incoming owners, whose start
tabs `start_tabs.membership_made` locks while their membership is made, and every human member,
since sorting the records alone left that earlier lock out of the order (review round 3). The org
role PATCH also runs again on a deadlock (`db.retrying`). A project moved into an organisation tells the raises
of the owners it gains only once all are owners, so each hears of the others whatever the order of
their ids.

The mail follows the human's `security` mode but is notification mail: batched, held by quiet
hours and presence, counted against `max_per_hour`, never against `security_max_per_hour`. The
security budget is separate so that churn others can cause does not crowd out the mails that
protect the account (0f0fb324); these events are caused by members, agents and runners, so in
that budget they would be exactly that churn.

The pinned block reads its records in chunks until 50 items pass `still_for` or none are left
(`items.pinned` through `_chunked`): taken in SQL before that rule, as first built, records that no
longer reach the human held the places, and older alerts, account takeovers among them, dropped
out of the block for up to 90 days while `counts.security` still counted them (review of #2582).
The export applies the same rule, and names no `member_id`: whose trust was raised is another
person's id (§2.9).

A leak writes its records only for a revocation the call made itself (`revoke` returns True), so
two concurrent leaks of one credential tell its owner once, and in the order of the owners' ids,
since each record locks its human's row.

**Reason:** security events landed only in the project's feed, where nobody looks unattended.
Account records, not event items, because the agent's owner may be no member of the project
(the leak contract already promised them a record) and because a security item comes from records
alone (pinned, `counts.security`).

**Rejected alternatives:**
- Mailing them as security mail under `security_max_per_hour`: the budget that protects the
  account would carry what others cause (0f0fb324).
- Telling project owners of every leak: they have the event; the owner of the agent acts.
- Telling the human who raised a trust: §18.1, a human's own action never notifies them.
- A placement column for the sandbox alert's generation: a migration for what the owner's few
  records answer.

## An agent without its sandbox is one episode across generations: an inbox notice withdrawn at its end, and one security record

**Id:** d9b32bb2-9cd4-4651-9a31-be6bb9bc0440
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision of 2026-12-05 (req-9nefnrjmvmcf, "once per episode", withdrawn when the agent runs with a sandbox again); the lead's choice of plan A and its go on the contract wording, 2026-12-25, card tsk-bbs9gtf6y6mv; contract `docs/api.md` §15.7 ("The owner is told when an agent runs without its sandbox"), §18.1
**See:** notifications.md#the-security-events-of-a-project-are-account-records-for-the-responsible-humans-mailed-by-the-security-mode-as-notification-mail — f37012c4-7cb6-4c8b-af18-e4086c51d2a2 — as of 2026-12-25
**Revisit when:** opencode or another harness gains a sandbox the runner reports, owners answer the notice and leave the placement unsandboxed for good, or the runner reports the sandbox state apart from `detail`

An **unsandboxed episode** of a placement opens at a current `running` report with `detail:
sandbox_unavailable`, or at any current `running` report of an opencode placement, and is kept on
the placement as `unsandboxed_since` and `unsandboxed_request_id` (`placements.unsandboxed_reported`,
beside `outage_reported`), only while `desired` is `running`, as an outage opens: a report still
in flight after a delete or an archive ended the episode would otherwise open a second one, with
a second security record that never goes away (review of #2852). It spans generations and
restarts. It ends with the next current
`running` report that would not open one, with the stop carried out, and with a delete or the
project archived (`end_unsandboxed`, called where `end_outage` is). An episode does two things
once: it files the profile's owner an inbox hub notice, withdrawn when it ends, and it writes the
`sandbox_unavailable` security record of f37012c4, which stays.

**Reason:**
- **Once per episode, across generations.** The owner asked to hear of it once per episode.
  Under the per-generation rule every new generation that still ran without the sandbox alerted
  again. An antigravity placement runs unsandboxed everywhere for now, so it alerted on every
  restart or spec change.
- **A column, not the owner's records.** An episode that outlives a generation cannot be read
  from records keyed by generation. f37012c4 rejected this column only as long as the alert
  followed the generation.
- **The inbox notice beside the security record (plan A).** The owner asked for a notice that is
  withdrawn when the agent runs with its sandbox again. A security record cannot be withdrawn.
  It is also the lasting trace of a weakened confinement, so it stays, written once per episode;
  the notice is what clears. The notice copies the outage notice, which is already filed and
  withdrawn the same way.
- **opencode counts as unsandboxed.** Its runner reports no sandbox state: opencode has none,
  only an allowlist (§15.13). "A sandbox the runner confirmed" is then never given. Leaving it
  out would keep the owner blind for exactly the harness with no sandbox at all.
- **A profile still to be made** has no owner to tell. The episode opens all the same, so its end
  stays one rule.

**Rejected alternatives:**
- **Only the inbox notice, retiring the sandbox security record (plan B):** one item instead of
  two, but the bell's trace of the episode would be gone once it clears.
- **Keeping the per-generation record and adding only the notice:** the owner would still get a
  security item on every restart.
- **Saying in the contract that opencode is never reported:** honest, but the owner learns
  nothing about the one harness that runs with no sandbox.
