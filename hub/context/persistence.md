# Persistence

## SQLAlchemy Core with Table definitions, no ORM mapping

**Id:** 33ff333e-4985-42ea-88b7-d510a00f6166
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's brief for the hub skeleton, 2026-10-21; implementation session, 2026-10-21
**Revisit when:** a part of the hub grows object graphs with identity and lazy relationships that Core queries make hard to read
**See:** https://github.com/oliver-zehentleitner/maity — 3dacd29b-bd09-4757-80bb-7f3cfbd9af91 — as of 2026-10-21

The hub describes its tables with SQLAlchemy Core `Table` objects on one
`MetaData` (`maity_hub.db.metadata`) and talks to the database with Core
statements. There are no mapped classes, sessions or unit of work. Core
without the ORM was set by the coordinator's brief; the reason and the
rejected alternative below are the implementation session's reading of
why it fits the hub.

**Reason:** the hub's writes are small and deliberate — an atomic claim is
one conditional `UPDATE … WHERE claimed_by IS NULL` whose row count
decides the outcome, an event is one `INSERT` into an append-only table.
Core writes exactly that statement on every engine. An ORM's identity map
and flush order would sit between the code and the statement that carries
the guarantee, and make the generated SQL harder to check against the
contract. The `Table` metadata is still what Alembic compares against, so
autogenerate keeps working.

**Rejected alternative:** the SQLAlchemy ORM (declarative models,
`Session`). It would give convenient objects for the API layer, but the
hub's correctness lives in single statements whose effect must be the
same on PostgreSQL, SQLite and MySQL/MariaDB, and the ORM adds a layer
that decides when and how those statements run.

## Migrations run only on `maity-hub migrate`; `serve` refuses an outdated schema

**Id:** ce7a3627-d04d-4708-bac9-ed0c7d64cfe4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's brief for the hub skeleton, 2026-10-21 (explicit `migrate`, never implicit); implementation session, 2026-10-21 (refusal at startup, the one-shot Compose service, portability rules)

Schema changes are Alembic revisions shipped inside the package
(`maity_hub/migrations`, no `alembic.ini`), applied only by `maity-hub
migrate`. `maity-hub serve` compares the database's revision with the
head and exits with a message naming `maity-hub migrate` when they
differ; `/api/v1/health` answers 503 in the same case. Docker Compose
runs a one-shot `migrate` service the hub waits for. Revisions are written
to run and downgrade on all three engines; the rules for that are in
`hub/README.md` ("Migrations"). That migrations are explicit came from the
coordinator's brief; refusing to serve, the Compose service and shipping
the migrations in the package were decided in the implementation session.

**Reason:** a migration is a change to the production database and
should happen when the operator decides, not as a side effect of a
restart — with several replicas on Kubernetes, migrating at startup would
also race. Refusing to serve instead of serving on an old schema is the
loud failure: a hub that starts on the wrong schema fails later, on some
request, with an error that no longer points at the cause. Shipping the
migrations in the package makes `maity-hub migrate` work from a wheel or
the image without a checkout.

**Rejected alternatives:**
- Migrate automatically when `serve` starts — the usual convenience for
  small self-hosted tools. Rejected for the race between replicas and
  because an upgrade would change the database without anyone asking.
- Start anyway and only warn on an outdated schema — keeps a hub up
  during a forgotten migration, but serves requests against tables that
  may not match the code.
- `alembic.ini` and `migrations/` beside the package, run with the
  `alembic` command — the Alembic default, but it needs the source tree at
  run time and a second tool in the operator's hands.

## "At most one" as a True-or-NULL column under a unique constraint, not a partial index

**Id:** 6f948103-e687-411e-a17f-22e7c6a5f1b8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the data model for the V1 contract)
**Revisit when:** MySQL/MariaDB support is dropped, or one of these rules needs a condition a single marker column cannot express

Three rules of the contract are "at most one row of a kind": one live
session per credential, one release card in flight per project, and one
active membership per principal and project (a removed membership keeps
its row, §6.2, and the principal may join again). Each is a nullable
boolean — `agent_session.live`, `card.release_in_flight`,
`membership.active` — set to true on the one row the rule is about and
to NULL on every other, under a unique constraint with its scope
(`credential_id, live`; `project_id, release_in_flight`;
`project_id, agent_id, active` and `project_id, human_id, active`), and a
CHECK that the marker is never false, since false would be a second value
the constraint lets through. Ending a session, closing a release or
removing a member sets the marker back to NULL in the same statement.
A later rule uses the same form: a profile's handle is unique per owner
among the profiles that are not deleted (`agent_profile.live`, under
`owner_id, handle, live`, §6.3), so a deleted profile's handle is free at
once. Downgrading that migration appends the id to a deleted profile's
handle where a live one took it (`handle~<id>`), the only way the old
`owner_id, handle` key can hold again. So does an outsider's claim
request: one waiting per card (`claim_request.pending`, under
`task_id, pending`, §6.5; hub/context/joins.md a69591e4).

**Reason:** all three engines allow any number of NULLs in a unique
constraint and refuse a second true, so the database enforces the rule
under concurrent writers on every engine, with the constraint named and
visible in the schema.

**Rejected alternatives:**
- A partial unique index (`WHERE ended_at IS NULL`) — the textbook
  form on PostgreSQL and SQLite, but MySQL and MariaDB have no partial
  indexes.
- Checking in the application before the insert — races between two
  requests, exactly the case the rule exists for.
- A pointer column on the parent (`credential.session_id`) — enforces
  "one" too, but makes the session and credential tables reference each
  other, a circular foreign key that complicates every migration and
  insert order.

## Value sets are checked by the API; the schema constrains only invariants

**Id:** 7322ba9d-27f6-4642-83f4-12a1139012f2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the data model for the V1 contract)

States, statuses, kinds, roles, classes and priorities are plain
`VARCHAR` columns; the API layer validates their values. The database
carries constraints only for the invariants the server relies on: keys,
foreign keys, uniqueness (handles, versions, the at-most-one markers), a
membership naming exactly one principal, a join naming an agent, no
self-edge between cards.

**Reason:** `docs/api.md` §1.6 lets `v1` gain fields without notice; that
values may be added the same way is this entry's own reading. With the
value sets in the schema, every added value would be a migration on three
engines, and on SQLite a table rebuild, for a check the API performs
anyway before it writes.

**Rejected alternatives:**
- A `CHECK (status IN (...))` per enumerated column — keeps a direct
  database write honest, at the price of a migration for every new value;
  nothing but the hub writes to this database.
- Native enum types (`CREATE TYPE` on PostgreSQL, `ENUM` on MySQL) — not
  portable, and changing them is the hardest migration of all.

## Ids: a readable prefix and 60 random bits, generated by the hub

**Id:** ef9e39c5-82a9-4ea6-ad10-72f8cf639f32
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the data model for the V1 contract)

Every id the API shows is a prefix naming the kind (`hum`, `agt`, `prj`,
`crd`, `ses`, `tsk`, `rel`, `ctr`, `req`, `join`) and twelve random
Crockford base32 characters: `tsk-7k2m9q4xw1bd`. Ids are unique across
the instance and the primary key of their table; memberships and events
use integer keys inside the database, because the API addresses them
through the principal's id and the sequence number.

**Reason:** the contract makes ids opaque and hub-chosen, and a reader
of a log or a message benefits from seeing what kind of thing an id
names. Random ids need no counter and no lock, and do not leak how many
cards or requests a project has.

**Rejected alternatives:**
- Numbers per project (`tsk-0004`, as in the contract's examples) —
  friendlier in conversation, but they need a counter row locked on every
  insert, and the same id would exist in two projects, so the key would
  have to include the project everywhere.
- UUIDs — no prefix, and 36 characters in every message and log line for
  uniqueness this volume does not need.

## Nested values as JSON columns; tables only where the server queries or constrains

**Id:** c0e833f1-b49c-48e8-94ad-3bc436ba1cf0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the data model for the V1 contract)
**Revisit when:** reading events for a member gets slow enough to matter, or a JSON value has to be queried or constrained by the database

Values the API returns as nested objects and the server reads and writes
whole — a membership's areas and capabilities, a card's checkpoint,
report, contract and release data, a request's options and answer, an
event's audience and payload, project settings — are SQLAlchemy `JSON`
columns, with `none_as_null`: an absent value is SQL NULL, never the
JSON literal `null`, so that `IS NULL` finds it. Relations the server
queries or constrains are columns and
tables: claim holder, assignee, addressee and asker as membership
foreign keys, card edges as rows, the release version and the
conversation id as plain columns with their own indexes.

**Reason:** the nested values follow the contract's shapes, which grow
within `v1`; as JSON they grow without a migration. The type is JSONB on
PostgreSQL, native JSON on MySQL, a validated `LONGTEXT` on MariaDB and
text on SQLite. The audience of an event is filtered in Python after the
read by project and sequence number: one project is expected to produce a
few thousand events a week, and the long-poll reads only what is newer
than the cursor.

**Rejected alternative:** normalising every list — an `event_audience`
table, `membership_area`, `request_option`. It would let the database
filter audiences and areas, at the cost of a join on every read and a
multi-row write for every event, for a volume where the scan is cheap.

**2026-11-18, a human's stars (card tsk-kqn8zhptf06k, §5.1 "Stars"):** `human.starred` is
one nullable JSON list of project ids in the order starred, as `human.start_tabs` is: the
hub reads and writes it whole (`PATCH /me` sends the whole list) and no server query asks
"who starred this project" — stars are private, with no count, event or notice. A star
whose project is not public now stays in the list, hidden: `stars.visible` leaves it out
of `GET /me` and the export, and `stars.checked` puts it back into every `PATCH` after the
visible entry it followed; when the body drops that entry, after the nearest earlier
visible entry the body keeps, first when it keeps none (a gap of the contract, filled in
§5.1). `/me` is polled every 60 s per tab, so whether the stars are public is asked for
all of them at once (`public_projects.served_among`, at most five statements, the same
rule as `served`), never per project; `test_stars.py` counts the statements for two stars
and for six. The points the contract left open, as the lead ruled them: an id that names
no project is `not_public`, so the answer does not say whether a private one exists; a
member is an active membership as `access` reads it, so a removed member may star the
project again; the hub deletes no project, so a project gone is only filtered out on the
read; and fail closed (the lead, 2026-11-18): with `MAITY_PUBLIC_PAGES` off nothing is
public for an outsider, so `public_projects.public_for_outsiders` answers none, a star is
`not_public` and a stored one is hidden, the rule the outsider read will share. A
membership drops its star where it is made (`invitations.admit`, which every
accepted invitation goes through, and `org_projects.keep_owner`); a project's creation
needs no hook, since a new project cannot
be starred yet. The export leaves hidden entries out: its full name is the current one,
and it would name a project that is private now. Rejected: a `star` table (human,
project, position) — it would let the database count and filter stars, which no server
query needs, at the cost of a multi-row rewrite on every `PATCH` and a join on every poll.

**2026-12-07 (card tsk-eenx7q9thxyz):** the start tabs and the stars are written by one
call where a membership is made, which a project's creation makes too; the entry below
has it.

## A human's new membership writes both lists of tabs in one hook, and both `PATCH /me` checks read one membership rule

**Id:** 56689313-4949-4352-926b-a747e658d0cd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-eenx7q9thxyz (clean-up audit, round 4), 2026-12-07
**See:** persistence.md#nested-values-as-json-columns-tables-only-where-the-server-queries-or-constrains — c0e833f1-b49c-48e8-94ad-3bc436ba1cf0 — as of 2026-12-07

Chosen while building the card, not confirmed by a maintainer; behaviour was to stay as
it was.

Wherever a human's membership is made (`invitations.admit`, `org_projects.keep_owner`,
the project creation in `routes/projects.py`), one call, `start_tabs.membership_made`,
locks the human's row once and writes `start_tabs` and `starred` in at most one `UPDATE`.
Before, each list had a helper of its own (`start_tabs.append`, `stars.drop`), called
back to back, each with its own `SELECT … FOR UPDATE` of the same row and its own write.
What is stored is the same: a set `start_tabs` is written with the project at its end
even when it was there already, `null` stays `null`, a star is dropped and the last one
leaves `[]`, and nothing is written when no list is set and the project is no star.

The project creation goes through the same call, although the entry above says it needs
no hook for the stars: that still holds (the id is made in the same transaction, and a
star is stored only for a project that is public, so nobody can hold it), and the star
half of the call finds nothing there. It is called anyway so that a place that makes a
membership has one thing to call and none has to know which of the two lists applies.

Who is a member now is one function for both lists, `start_tabs.memberships`: an active
membership (`active IS TRUE`), as `access` reads it and as the lead ruled for the stars
(entry above). The start tabs' check read `removed_at IS NULL` before. The two agree for
every row the hub writes: a membership is inserted active with no `removed_at`, the one
write that ends one (`apply_remove` in `routes/members.py`, the only write of either
column, which leaving, a removal, an organisation owner's release and the account
deletion go through) sets `active` to NULL and `removed_at` in the same `UPDATE`, nothing
sets either back (a person who joins again gets a new row), and a CHECK keeps `active` from being
false. So the start tabs' answer does not change. `GET /me`'s own project list still
reads `removed_at IS NULL`; it is not part of this.

**Reason:** two locks of one row in a row cost a statement and say nothing, and the
pairing was a convention each maker had to remember; two spellings of "is a member"
beside each other invite the question whether they differ, which they do not.

**Rejected alternatives:**
- A module of its own for the hook and the reader: `stars` and `start_tabs` would both
  import it and it would hold ten lines; `start_tabs` imports nothing of the hub but the
  tables, so `stars` can import it without a cycle.
- The hook in `stars`: the start tabs came first and `stars` loads the public pages'
  modules for its reads, which a membership maker does not need.
- `removed_at IS NULL` as the one rule: it would move the stars off the rule recorded
  for them, for no difference in any row.
- Leaving the project creation with a start-tabs-only call: it keeps the convention the
  card set out to remove.
- Skipping the write when a set `start_tabs` already ends with the project: fewer
  writes, but not what the code did, and the card was to change no behaviour.

## Timestamps: aware UTC in Python, naive UTC with microseconds in the database

**Id:** f6041871-9416-4565-b3dc-c5af45c4528b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the data model for the V1 contract)

Every timestamp column is `maity_hub.types.UtcDateTime`: it refuses a
naive `datetime`, converts an aware one to UTC and stores it without a
zone, and returns it with `tzinfo=UTC`. On MySQL/MariaDB the column is
`DATETIME(6)`.

**Reason:** the hub's time is the only clock in the system
(`docs/api.md` §1.2), so one zone everywhere is enough, and refusing naive
values keeps a local time from slipping in. MySQL's `DATETIME` drops
fractions by default, which would make lease ends, `updated_at` ordering
and the server time's milliseconds engine-dependent.

**Rejected alternative:** `DateTime(timezone=True)` — `timestamptz` on
PostgreSQL, but MySQL has no zone-aware type and SQLite stores text, so
the three engines would hand back different kinds of values.

## A written time is read through `clock.parse_rfc3339`, which keeps the `Z` replacement

**Id:** 64760595-31a8-402b-911e-3c143ff80bcf
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** clean-up card tsk-kfpz2m8we8f1 and the lead's decision on it, 2026-12-13; a fuzz run against the code on main
**Revisit when:** a reader is meant to accept or refuse other forms (then change that reader's pattern, not the helper)
**See:** persistence.md#timestamps-aware-utc-in-python-naive-utc-with-microseconds-in-the-database — f6041871-9416-4565-b3dc-c5af45c4528b — as of 2026-12-13

The hub reads a time someone wrote (a forge timestamp, a stored JSON
value, `until` or `since` in a request) in one place:
`clock.parse_rfc3339`, which is still
`datetime.fromisoformat(value.replace("Z", "+00:00"))`, and
`parse_rfc3339_or_none`. Ten modules each had their own copy of that
expression before. A reader that wants strict RFC 3339 checks its own
pattern first (`models.RFC3339`, `ktw._RFC3339`, the ticker's suffix
check).

**Reason:** the clean-up was to change no behaviour. On Python 3.11 and
later `fromisoformat` reads a trailing `Z` itself, but a `Z` anywhere else
it reads differently from the replacement. A fuzz over about 110,000
strings built from date, time, offset and `Z` pieces found 230 inputs
where the two disagree. Without the replacement `2026-12-13Z12` would be
read (the `Z` taken as the separator), and `2026-12-13Z`, `2026-12-13ZZ`
and `2026-12-13Z+02:00` would be refused. `tests/test_rfc3339_parse.py`
pins each reader's outcome over 29 inputs, and five of its rows fail
without the replacement.

**Rejected alternative:** plain `datetime.fromisoformat(value)` at each
site, as the card proposed. It reads more cleanly, but it would widen and
narrow at once what the seven readers without a pattern accept. It would
also turn `public_design.when(None)` into a `TypeError` where it used to
show the value as given.

## Every PostgreSQL session of the hub runs in UTC, and a time in an SQL expression is typed as its column

**Id:** 5bde7bae-2fc7-4157-a43d-e259a2a85906
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-mpj3t0rn67we (2026-10-31): two availability tests failed on PostgreSQL with the server's `TimeZone=Europe/Vienna`, the lease exactly one hour late; reproduced locally, the cause found in `availability.renewed_lease` and the resume's `resumed_at`

`db.postgres_options` starts every connection's `options` with
`-c TimeZone=UTC`, for the server, `migrate` and the CLI commands
alike. An `options` the `DATABASE_URL` carries (`?options=-c
search_path=…`) is kept and goes first (`db.with_url_options`): the
driver takes the hub's value in place of the URL's, and of two `-c` for
the same setting the later one wins, so the URL keeps its own settings
but cannot undo the hub's. A time that goes into an SQL expression rather than straight into
a column (`case(..., else_=)`, `func.coalesce`) is bound with
`literal(value, <column>.type)`. The PostgreSQL test databases default
to `Europe/Vienna` (`tests/conftest.py`), so a run in CI is not on UTC
by accident.

**Reason:** a value bound through `UtcDateTime` arrives as a naive UTC
timestamp. An untyped aware `datetime` in an expression goes to
PostgreSQL as `timestamptz`, and storing it into a `timestamp` column
converts it with the session's time zone: on a server whose default is
not UTC every such time was shifted, while CI on UTC saw nothing. Either
fix alone makes the two tests pass; the pinned zone also covers an
untyped bind added later, and the typed binds keep the values right
where a session's zone is not the hub's to set.

**Rejected alternatives:**
- Only typing the two binds: the next untyped time in an expression
  would bring the shift back, unseen by a CI database on UTC.
- `timestamptz` columns: rejected for the timestamps as a whole (see
  "Timestamps: aware UTC in Python, naive UTC with microseconds in the
  database"), since MySQL has no zone-aware type and SQLite stores text.
- `ALTER ROLE … SET timezone = 'UTC'` instead of a setting per
  connection: the role belongs to the operator, not to the hub, as with
  the session timeouts, which are set per connection for the same
  reason.
- The hub's `options` replacing the URL's: a `search_path` for a schema
  of its own would be dropped, and `migrate` would write into `public`.

## On MySQL and MariaDB every table is utf8mb4 with the binary collation

**Id:** ae5662be-59b8-4f99-a4cc-665ce4aedc6a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of the data model, 2026-10-21 (the finding: case- and accent-insensitive uniques on MariaDB); implementation session, 2026-10-21 (table-wide instead of per column; the MariaDB dialect's own option prefix)

Every table carries `utf8mb4` and `utf8mb4_bin` as its charset and
collation on the MySQL family (`maity_hub.types.MYSQL_TABLE`, with both the
`mysql_` and the `mariadb_` option prefix, since SQLAlchemy's MariaDB
dialect reads only its own). Text then compares and is unique byte for
byte, as on PostgreSQL and SQLite.

**Reason:** without it a table inherits the server's defaults: `latin1`
on many installations, and on MariaDB 11.4 the accent- and
case-insensitive `utf8mb4_uca1400_ai_ci`. A release version `0.1.0-rc1`
would then collide with `0.1.0-RC1`, and an idempotency key with its
upper-case twin, on one engine and not on the others. Handles and slugs
are lower case by validation, so nothing the hub sorts for people loses
by a binary order.

**Rejected alternative:** a binary collation only on the columns where
uniqueness must be exact (release version, idempotency key, observed
ref), as the review proposed. It is narrower, but every future unique
text column would have to remember the variant, and one forgotten column
would bring the inconsistency back.

**2026-12-07, one exception (the review of #2479):** `utf8mb4_bin` pads, so trailing spaces
do not count in `=`, `IN`, `GROUP BY` or a unique key on MariaDB and MySQL: `'a '` equals
`'a'` there and not on the other two engines. Where a CHECK must be exact it adds a length
test (persistence.md#on-mariadb-a-text-value-set-check-adds-a-length-test-against-the-padding-collation,
51da8edb-916f-430b-a0d4-e5eccf004bfc).

## File SQLite runs in WAL mode with a five-second busy timeout

**Id:** 0d122efc-ffd8-4c2e-9115-9ea8ce24579e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of the hub skeleton, 2026-10-21 (the suggestion, deferred to the first write path); implementation session, 2026-10-21 (applied with the authentication slice)
**Revisit when:** a SQLite hub is reported to fail with "database is locked", or SQLite is used on a network file system

Every SQLite connection to a file sets `journal_mode=WAL` and
`busy_timeout=5000`; an in-memory database keeps its own journal mode.

**Reason:** from the authentication slice on, every authenticated call
writes (presence, leases), so readers and writers overlap constantly.
In the default rollback journal a reader blocks the writer and a second
writer fails at once with "database is locked"; with WAL readers and the
one writer proceed side by side, and the timeout turns a collision
between writers into a short wait instead of a 500.

**Rejected alternative:** the default journal with retries in the
application — more code in every write path for what SQLite offers as
one pragma.

## SQLite takes the planner's statistics after every migrate, so an index's width does not decide a read

**Id:** 155e8aec-d393-4cc7-bad9-50eae05ae164
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of #2580 (card tsk-f5fw4f4y3pqj), measured in VM steps on SQLite 3.46; card tsk-0y9zaq7ezqye; review of #2589 (the sample's skew and the skip-scan of the pull request read)
**Revisit when:** a SQLite hub's `maity-hub migrate` takes noticeably longer on its log, a SQLite read picks an index that statistics do not explain, or a hub runs from a database that is never migrated after it has grown

`db.migrate` ends, on SQLite, with `ANALYZE`, read in full (`db.collect_statistics`), also when the
database was at its revision already. The connection's own `analysis_limit` is read first, set to
0 for the analysis and put back as it was in a `finally` (a connection that cannot put it back is
dropped from the pool); a limit another part of the process set therefore neither samples this
analysis nor is lost to the next user. A failure of any kind that SQLAlchemy raises, a
`DatabaseError` included, is logged and does not fail the migrate. PostgreSQL and MariaDB are left
to their own statistics.

**Reason:** without a `sqlite_stat1` row SQLite rates an index by its leading equality columns
alone. A later, wider index on `event` (`ix_event_project_kind_subject_seq`: project, kind,
subject type, seq, subject id) has more of them than `ix_event_subject` (project, subject type,
subject id, seq), so reads that name a kind and `subject_id IN (...)` went to it and walked
every event of the kind: `swarm._durations` 147-659 → 14,092-22,350 steps at 500 closed cards,
`export._withdrawn_by` 100 → 3,042 at 300 withdrawn requests, the jour fixe's `_redaction_line`
23 → 817. With statistics the planner counts rows per equality and takes the subject index again.
Every release runs `maity-hub migrate`, so the statistics are renewed when the schema changes,
which is when a new index is likely to tip a plan.

- **The analysis is not sampled.** `PRAGMA analysis_limit=1000` reads the first thousand entries
  of each project in an index, and in `ix_event_subject` those are the messages with no subject
  (null sorts first): any project with a thousand of them was rated by them alone, and the reads
  stayed on the wide index, or moved to it from `ix_event_subject` where they had been right
  without statistics (card results 129 → 306 steps, `probe._last_observed` 155 → 22,629,
  the redaction's creation lookup 74 → 4,325, on 23,000 events with 2,000 such messages). Read in
  full, the same reads take 4,346 (durations), 985 (withdrawn), 96, 95, 167 and 185 steps. A full
  analysis of 2 million events (512 MB, four projects, half of them messages) took 1.3 s under the
  write lock, against 0.12 s sampled.
- **A statistic of `review_pr` is skewed the same way, and the read by it is told its index.**
  The column is null on nearly every row, so with statistics the average rows per pull request is
  the table's rows over the number of distinct pull requests plus one, and looks large. The read
  of the results named by their pull request alone (`own_approvals._review_approvers`) was
  skip-scanned through `ix_event_subject` for its `subject_id IS NULL` (74 → 18,374 steps at
  2,000 messages without a subject); it no longer names that term in SQL and drops the rows
  tied to a card in Python. That alone was not enough while the project had few distinct pull
  requests: the planner then rated the project's messages by kind (`ix_event_project_kind_seq`)
  cheaper than the pull request's own rows, 10,608 steps at seven pull requests and 50,632 at
  two with 10,000 more messages, against 52 and 149 on `ix_event_review_pr`. The read is
  built with `db.indexed_by`: on SQLite it renders `FROM event INDEXED BY ix_event_review_pr`, on
  the other engines the plain table, the same statement and rows. `INDEXED BY` makes SQLite fail
  when the index is missing; it exists from the revision that added `review_pr`, which the read
  needs anyway. The plan test runs it with 20, 7 and 2 distinct pull requests and up to 11,500
  messages without a subject, and the other reads of the test keep their index in each.
- **A running hub keeps its old plans.** A connection that has the schema loaded does not see
  statistics taken by another. A SQLite engine does not recycle its connections (`pool_recycle`
  is set for the other engines only), so the hub is restarted after an upgrade, as it is for the
  new schema; a hub not restarted keeps its plans until it is.
- **A database that starts empty has none** until its next migrate: `ANALYZE` writes no row for
  an empty table. The plans only differ once a log has grown, and a release comes by then.

**Rejected alternatives:**
- `PRAGMA analysis_limit`: see the first point. A larger limit only moves the cliff.
- `PRAGMA optimize` (at hub start or after migrate): on the seeded log of this entry's
  measurements, without statistics, it wrote the same rows as `ANALYZE` and had the same
  skip-scan; on another table it may write other values, and it skips what it judges unchanged
  later, so what it does depends on the statements run before it. The migrate is one fixed
  moment that the operator already runs.
- Hints in the three reads by subject (`INDEXED BY`, `+` on a column): SQLite-only syntax,
  repeated at every read that will meet the next wide index; statistics settle those. The one
  read whose statistic cannot be right, since `review_pr` is null on most rows, has the hint.
- Editing `sqlite_stat1` by hand for `ix_event_review_pr` after the analysis: undone by the next
  `ANALYZE` anyone runs, and invisible in the read that depends on it.
- Dropping `project_id` and `kind` from the read, to leave the pull request's index the only
  one with a usable term: moves the project's boundary of the approval path into Python.
- A partial index on `review_pr IS NOT NULL`, to make its statistics honest: a migration and an
  index MariaDB cannot have, for one read the statement above settles.
- Dropping the wide index on SQLite: it serves the reads that name a kind and a subject type, and
  the other engines need it.

## Concurrent writes touch rows in one order, and a deadlock is run again a few times

**Id:** 308ec265-2ca6-463a-9006-6d149c5b0b79
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the join slice; a CI failure on MariaDB, reproduced locally under load)
**Revisit when:** a transient conflict still reaches a client as 503, or a second replica changes how often they happen

Writes that run beside every authenticated call touch the agent's rows in
the order the authentication side effects use: credential, membership,
session, cards — the resume packet was reordered to match. Each whole
transaction of authentication, resume, the join exchange and the
idempotent writes runs through `maity_hub.db.retrying`: on a deadlock or
serialisation failure (SQLSTATE `40001`, `40P01`, MySQL `1213`) it
is run again, at most four times, with a short randomised backoff.

**Reason:** InnoDB answers a lock cycle between two transactions with a
deadlock and rolls one back; under twelve concurrent resumes of one
credential about 60 % failed with `40001` on MariaDB, while PostgreSQL had
none. The reordering removes the cycle between authentication and resume
(zero failures afterwards); the retry covers the cycles nobody has found
yet, since InnoDB's next-key locks make them hard to rule out by reading.
The error handler logs the driver's code (never its text) so that the
next one is identifiable.

**Rejected alternatives:**
- Retries alone — reduced the failures to about 3 % under the same load,
  but left the cause in place.
- Locking the project row at the start of every authenticated call —
  removes every cycle, but serialises all calls of a project, reads
  included.

## A lost savepoint is run again only with a deadlock behind it, and a lock wait timeout not at all

**Id:** a26bee17-aeb3-4992-862d-a2ca3191bb91
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-2fsdy2ggde42, `hub-mariadb` on 2026-11-01 (run 41312749448), #1057 and its review; lead's decision on `1205`, 2026-11-01
**Revisit when:** the log shows `number=1205` on routes people wait for, or a lock wait timeout is set far below the server's default, or `number=1305 behind=-` appears

A deadlock inside a savepoint reaches `retrying` in disguise: InnoDB rolls the whole transaction
back, the savepoint goes with it, and rolling back to it fails with `1305` (SQLSTATE `42000`), which
replaces the deadlock. `retrying` takes a `1305` only when a transient error stands behind it in the
exception's context, and the log line of a database failure gives both numbers (`number=1305
behind=1213`). A lock wait timeout (`1205`) is not run again. Each repeat logs `database retry:
attempt=<n> of=4 code=<c> number=<n> behind=<n>` (the number where the driver gives one, else the
code), so a load test can count them, as nothing else
shows a conflict that a repeat resolved.

**Reason:** the mechanism and the chain were checked on MariaDB 10.11. That the loser of the agent
cap's race answered 503 for this reason is inferred from the `42000` that run logged, the only
number it gave; the other side of that cycle is unknown, and about 600 local races showed no
deadlock. `1205` stood in `TRANSIENT` without effect, because the driver reports SQLSTATE `HY000`
and `driver_code` prefers that; it left the list rather than start working, since each attempt can
wait the server's whole lock timeout (50 s by default, up to 200 s over four attempts) while the
caller holds a thread and a connection.

**Rejected alternatives:**
- Running every `1305` again, which #1057 did: a bug that loses a savepoint would run four times, and
  the number of the real cause stayed unlogged.
- Retrying `1205` by adding `HY000`: that SQLSTATE covers unrelated errors too.

## READ COMMITTED on every server engine

**Id:** 87b08f1e-c12c-48a6-adaf-f7bd93d5c32b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-21 (the cards slice; concurrent claims failed on MariaDB only); review of the cards slice, 2026-10-21 (SQLite, decisions under the lock)
**Revisit when:** a write path needs a consistent snapshot across several reads, or a second replica brings stricter isolation into question

The engine opens PostgreSQL and MySQL/MariaDB connections at isolation
level `READ COMMITTED`. SQLite has one writer; every SQLite transaction
that may write starts with `BEGIN IMMEDIATE` and so holds the write lock
before its first read, which is what `lock_project` gives the server
engines (a transaction that only reads does not, see "A transaction that
only reads takes no write lock on SQLite" below). A MySQL
server with `binlog_format=STATEMENT` refuses writes at `READ COMMITTED`;
`ROW` (the default) and `MIXED` are fine.

**Reason:** the hub's writers serialise on the project row
(`events.lock_project`) and then read the rows they change. On
PostgreSQL, whose default is `READ COMMITTED`, those reads see what the
writer before them committed. InnoDB's default `REPEATABLE READ` keeps the
snapshot of a transaction's first read instead. Six concurrent claims of
one card then answered 500 on MariaDB: the losers waited for the lock, read
the card as still unclaimed, and the conditional update matched no row.
One isolation level on every engine makes the same code mean the same
thing everywhere.

Decisions that depend on the project (state, policy, lease length) are
taken from the row `lock_project` returns, read under the lock, never from
a read before it.

**Rejected alternatives:**
- Locking reads (`SELECT … FOR UPDATE`) on every row a writer reads after
  the project lock — correct on InnoDB too, but every future read would
  have to remember it, and one forgotten read would bring the stale
  snapshot back.
- pysqlite's own transaction start for SQLite — it sends `BEGIN` only at
  the first write, so the reads before it ran unlocked: two crossing
  `depends_on` changes stored a cycle, and a claim racing a cancel
  answered 500.

## One `ensure_row` for "insert the row if absent, then lock it"; each caller keeps its order and lock

**Id:** b719e05a-37e0-475d-bde4-24b6499b3f18
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the clean-up card tsk-dzpzpn5xrm5j (from the audit tsk-hgnbapyw7hnh), item 2; the copies on `main` at `faf9dbf1`; `tests/test_ensure_row.py`
**See:** notifications.md#a-second-first-write-of-the-same-humans-settings-finds-the-row-the-first-made — 7caa2c14-307e-461c-95c8-34aedab837c8 — as of 2026-12-08
**Revisit when:** a server engine runs at `REPEATABLE READ`, or a caller needs a shared lock (`FOR SHARE`) on a row it may have to make

Seven callers made a row if it was missing and then locked it, each with its own savepoint,
`except IntegrityError` and locking read: the address and registration locks
(`mail.address.take_lock`), the handle lock, the landing and legal settings rows, the mail
budget (`mail.outbox._admit`), the notification mail state and the notification settings row
(`notifications.address.row_of`). They now call `db.ensure_row(conn, table, key, defaults, *,
read_first, lock)`. The two choices the copies differed on are arguments, set per caller to what
it did: `read_first` (the mail budget, the mail state and the settings row read first, since
their row almost always exists; the lock rows and the two instance settings insert first) and
`lock` (only the notification mail state reads without `FOR UPDATE`). A row that a sweep deletes
between the insert and the read (`forget_locks`) is made once more and a second miss raises,
which only the address lock did before; for the others such a miss was not possible in practice
(their rows are not deleted while in use) and would have gone on unlocked or raised
`NoResultFound`. The card's `write_guard.ensure_row` is gone since the account lock rows are made
at account creation (tsk-447hj5cxcjvc), so it was not one of the callers.

**Reason:** the pattern is subtle on MariaDB (next-key locks, the duplicate-key deadlock that the
settings write retries) and on SQLite (no `FOR UPDATE`), so it is written and tested once, on all
three engines; keeping each caller's order and lock mode keeps the change behaviour-neutral on the
hot lock paths (registration, handles, the mail budget).

**Rejected alternatives:**
- **Read first everywhere, as the card sketched (`ensure_locked`, read, insert when missing, lock
  again):** it would change the order of the four insert-first callers on hot lock paths, and a
  read-first insert on MariaDB is what can end in a duplicate-key deadlock under three first
  writers at once (notifications.md 7caa2c14); the order stays a per-caller argument instead.
- **Insert first everywhere (`INSERT … ON CONFLICT DO NOTHING`, then lock):** a write for a row
  that nearly always exists on the settings and budget paths, and `INSERT IGNORE` on MariaDB turns
  other errors into warnings (`insert_ignoring_duplicates`).
- **Also take the other savepoint inserts (contacts, avatars, campaigns, known sources and more):**
  they insert and go on without locking the row, a different pattern; not this helper's.

## `db.ensure_row` refuses an empty key; the MariaDB path rule counts a bare `ensure_row(` but not `_ensure_row(`

**Id:** c7129728-8b78-4028-a13e-8b2b86f33520
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the follow-up card tsk-fb2157z46q9f, from the non-blocking P3s of the review of #2543 (merged as `ec97dd38`)
**See:** persistence.md#one-ensure_row-for-insert-the-row-if-absent-then-lock-it-each-caller-keeps-its-order-and-lock — b719e05a-37e0-475d-bde4-24b6499b3f18 — as of 2026-12-08
**See:** https://github.com/oliver-zehentleitner/maity — 273d7464-1bcc-42f3-ae9d-435ffa21d002 — as of 2026-12-08

Two small follow-ups to `db.ensure_row`, and nothing else from that review:

- **The MariaDB-on-PR lock rule** (`LOCK_CALL` in `tools/test_mariadb_pr_workflow.py`) matched only
  `db.ensure_row(`. It is now `(?<!\w)(?:db\.)?ensure_row\(`, so a caller that imports the helper
  bare (`from maity_hub.db import ensure_row`, then `ensure_row(`) is counted too. The lookbehind
  keeps `second_factor._ensure_row(` out: that is a private helper of the second factor that reads
  and inserts without a lock. The stand-in sources of the pattern test have one case each way.
  Today no hub source calls the helper bare, so the workflow's path list does not change.
- **An empty key** makes `db.ensure_row` raise `ValueError` before any statement. Without a key the
  read has no condition and would return the table's first row, locked, as "the" row. No caller
  passes an empty key; the guard is for the next one.

**Reason:** both are cheap guards against a later mistake (a new bare-import caller that MariaDB on
a pull request would not see, a key built from nothing) and change no behaviour today.

**Left as it was, from the same review:**
- **The broad `except IntegrityError` around the savepoint insert:** a duplicate key means the row
  exists, but another integrity error (a NOT NULL or CHECK violation) is swallowed the same way.
  That error is not lost: the read then finds no row, the second attempt meets it again, and
  "vanished twice" raises. It is not a regression of #2543 (the seven copies caught it the same
  way) and it fails closed, so narrowing the catch was judged not worth changing.
- **The landing lock reads the settings row twice:** `landing.lock` takes the row with a locked
  read (through `db.ensure_row`, which inserts and then reads it locked), and the route then reads
  the settings again through `landing.stored` after the lock. One more read of a one-row settings
  table, not a regression, so it stays.

## A transaction that only reads takes no write lock on SQLite

**Id:** 465ebcb0-2264-41e3-9370-ac9ff49fc9c6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** a load review of the hub's read paths and the plan the team lead approved, 2026-11-14 (card tsk-ybc2ma72dzvq, PR 1 of its split); the timings in that pull request
**Revisit when:** a route opened with `read_transaction` has to write, the authentication's presence writes move out of their own transaction, or SQLite stops being a supported engine
**See:** persistence.md#read-committed-on-every-server-engine — 87b08f1e-c12c-48a6-adaf-f7bd93d5c32b — as of 2026-11-14

A route that only reads opens its transaction with `db.read_transaction`
instead of `engine.begin()`. On SQLite that is a plain `BEGIN` under
`PRAGMA query_only`: the transaction reads a WAL snapshot without the
write lock, and any write inside it fails at once with "readonly". Every
other transaction keeps `BEGIN IMMEDIATE`. On the server engines the helper
is `engine.begin()`. Since `query_only` belongs to the connection, the
begin hook sets it to what each transaction needs, and only when the
pooled connection has the other value.

**Reason:** with `BEGIN IMMEDIATE` on every transaction, each read of the
board, the overview, the swarm or a request list held the instance's single
writer for as long as it read. Reads waited for each other and for every
write, and a write waited behind a slow read for up to the busy timeout.
Under WAL a reader needs no lock, and a transaction that never writes
cannot hit the upgrade failure that made every transaction immediate.

**Consequences:** the authentication of a call still runs in a transaction
of its own that writes presence and leases, so on SQLite each call still
takes the write lock briefly before its route runs. Only the route's own
read is freed. A route moved to `read_transaction` must not write in it,
and `query_only` turns a mistake there into an error in the tests.

**Updated 2026-12-24 (tsk-y28bbchxntt7):** a read whose parts must agree opens
`db.read_snapshot` (#2838): `read_transaction` on SQLite, `db.snapshot` (REPEATABLE READ) on
the server engines. `db.snapshot` alone begins SQLite's transaction as a writing one, with
`BEGIN IMMEDIATE`. Besides the approved head of a pull request, the export (`GET /me/export`)
and the bell's three snapshots read this way now. The export wrote nothing inside its
snapshot. The bell wrote two position rows there, which now run after it
(notifications.md 40b6f020). `tests/test_sqlite_reads.py` holds each of them to a plain
`BEGIN`, `query_only` and a writer that commits while it reads.

**Rejected alternatives:**
- A plain `BEGIN` for every transaction, with the write lock taken by
  `lock_project`. Several write paths read before they lock or never call
  it, and a deferred transaction that read first cannot upgrade once
  another has committed. That is the failure that made every transaction
  immediate.
- Marking the writes instead of the reads (`BEGIN IMMEDIATE` only when
  asked for). Nearly three hundred `engine.begin()` sites would each have
  to be right, and one forgotten writer brings the race back. A forgotten
  read only stays as slow as before.
- A deferred read without `query_only`. A hidden write in a read route
  would try to upgrade the transaction and fail only under contention,
  rarely and in production. With `query_only` it fails every time, in the
  tests.

## `maity-hub quickstart` migrates only a new, empty SQLite database

**Id:** 83d063d3-b56c-46fe-b6b4-20751f9a6b0f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's approval of the quickstart command proposal, 2026-10-25 (empty database only, SQLite only, the address as the last line); docs/install/quickstart.md
**Revisit when:** quickstart is asked to upgrade an existing personal hub, or to run on a server database

`maity-hub quickstart` is `migrate`, `owner create` and `serve` in one, for
a personal hub. It runs `migrate` only on a database with no tables at
all. Having no schema version is not enough: a file that holds tables but
no version is refused and left as it is, because only `migrate` may decide
what to do with it. A database behind the current schema is refused with
the same message as `serve`. The first account is created only while there
is no human. The check and the insert are one statement, so an account that
another process creates while the password is being typed stops
quickstart instead of producing a second admin. Any database URL other
than SQLite is refused. This narrows ce7a3627, the rule that migrations run only on
`maity-hub migrate`. It does not replace it: an upgrade of a hub that
holds data is still a deliberate `maity-hub migrate`.

**Reason:** the five-minute path should be one command, and ce7a3627's
reasons do not hold for a database that is still empty. Nothing in it can
be changed without anyone asking, and one local process cannot race a
replica. Restricting it to SQLite keeps the shortcut off the servers
where ce7a3627 matters.

**Rejected alternatives:**
- Migrate whatever schema it finds: a restart after `pipx upgrade` would
  change a hub with data on its own, which is what ce7a3627 rules out.
- No single command, only the three steps: correct, but three more steps
  where the quickstart promises five minutes.

## SQLite migrations run with foreign keys off, then check them, then switch them back on

**Id:** 84988fb8-49b5-4b1d-8783-c90a8676deed
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-22 (migration 0003, the briefing columns)
**See:** persistence.md — ce7a3627-d04d-4708-bac9-ed0c7d64cfe4 — as of 2026-10-22
**Revisit when:** SQLite support is dropped, or Alembic's batch mode alters columns in place on SQLite

On SQLite, `migrations/env.py` sets `PRAGMA foreign_keys=OFF` on the driver
connection before the migration transaction begins. After the revisions
have run, it checks `PRAGMA foreign_key_check` and fails the migration on
any dangling reference. In a `finally` it switches the pragma back on, so
the pooled connection goes back to the hub as it came. The other engines
are untouched.

**Reason:** SQLite cannot drop or change most columns in place. Alembic's
batch mode rebuilds the table (copy, drop, rename), and with foreign keys
on the drop of a referenced table fails: `membership` and `credential` are
referenced from half the schema, and the first `drop_column` on one of
them (0003's downgrade) failed. The pragma has no effect inside a
transaction, hence the driver connection before the begin. The check
afterwards keeps the guarantee foreign keys give, for the moment they are
off.

**Rejected alternatives:**
- Writing downgrades without `drop_column` on referenced tables: every
  later migration would have to work around SQLite, and the rule that
  every revision downgrades would bend for one engine.
- Native `ALTER TABLE … DROP COLUMN` (SQLite 3.35+): Alembic's SQLite
  dialect still goes through batch mode for it, and columns with
  constraints cannot be dropped natively anyway.

## The board's card order is sorted in Python, not by the database

**Id:** 4e61c371-33b4-4ae4-8bb1-cb8fa974acb3
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of card order (`docs/api.md` §6.4, contract #135), 2026-10-23; keys first and the batched search, card tsk-ybc2ma72dzvq (PR 2), 2026-11-18
**Revisit when:** a project's board grows to thousands of cards, or a client reports paging through a board that does not finish while cards keep moving
**See:** persistence.md — b7d3e9a2-5c41-4f86-9e2d-3a7c1f05b8e4 — as of 2026-11-18

`GET …/tasks` reads the order's keys (`id`, `status`, `rank`,
`created_at`, `closed_at`, `updated_at`) of a project's cards that match
the filters other than `q`, and sorts them
in Python by `ranks.board_key`; the full rows are read only for the
page's cards, and a search is applied to the sorted keys a batch at a
time ([the card list reads keys first](#the-card-list-reads-keys-first-and-a-search-reads-card-text-and-notes-a-batch-at-a-time), b7d3e9a2). The order: the columns in board order, then within
one by rank, then by `created_at`, then by `id`, and closed cards by
`closed_at` newest first, then by `id`. A page's cursor names the last
card it showed and the first card it did not show, each with its sort
key, and the ids the page showed in the last card's column; it is bound
to the list's filters and order. The next page goes on after the last
card shown where it still sits in its column. When that card has left
the column, it goes on from the first card not shown, but only if that
card's key is unchanged (it has not moved); otherwise it starts the
column again from the top without the cards the page showed. Following
a key, or a card that moved, can lose cards that never moved: a move
ranks the cards before its target, so their keys change kind, and a
card that moved elsewhere takes the page with it (both found in
review). A restart may repeat a card from an earlier page, but never
skips one that did not move.
When that card moves itself, the cards it passed may be skipped or
repeated; the contract says so. Nothing bounds the repeats: while cards
keep moving, a client can page on with restarts and repeats and has no
guarantee of reaching the end until the moves stop. A board of a few
hundred cards read 200 at a time rarely meets that, so no snapshot or
version token was added for it.
`order=updated` keeps the old keyset paging by `updated_at`, now bound to
the filters as well. A rank is a string over digits and lower-case letters
that never ends in `0`. A move keys between its ranked neighbours, a
fractional index, and spreads the column out to short keys when one would
grow past 24 characters, or when the column's ranks are not strictly
increasing: every empty column starts at the same key, and a rank travels
with a status change. A move changes neither `updated_at` nor the
history: it is layout, not an edit.

**Reason:** the contract compares ranks bytewise and orders across states
with keys of different kinds. PostgreSQL compares text by its locale, so
SQL would need a collation per engine and a `CASE` per state on all three
engines. Python compares the ASCII ranks bytewise everywhere, and a
board is a few hundred cards; the board asks for 200 at a time.

**Rejected alternatives:**
- Keyset paging in SQL with `COLLATE "C"` on PostgreSQL and a `CASE` for
  the closed columns. It is exact for very large boards, but the order
  logic would be spread over three dialects and the cursor would carry
  the whole sort tuple.
- Paging by position (the next item's index). Every move, creation or
  status change before the cursor shifts the list, so cards were skipped
  and repeated between pages (found in review).
- A keyset on the sort key alone. A move ranks the unranked cards before
  its target on the way, so their keys change kind (unranked keys sort
  after ranked ones) while their order stays: a cursor holding such a key
  sorts after the whole column and the next page loses it. A spread
  rewrites every key the same way. The order of the cards that did not
  move is what lasts, so the cursor follows the last card shown.
- Integer positions renumbered on every move. They are simple to compare,
  but a move rewrites every card after it, and each of those is an event.

## The closed columns alone are paged by the database, with a cursor of one card's key

**Id:** 7bad4e04-7132-4825-94c5-825301c20800
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-d4anfsk1e94j and its plan, approved by the lead, 2026-11-18 (PR 1, seq 161546); the board run measured by ops on 2026-11-12 (done column about 790 cards, 4 pages one after another, 546 kB, about 830 ms after the first page); the owner's choice of 50 cards on the first page, req-aa0jka1xsfsy (PR 2)
**See:** persistence.md#the-boards-card-order-is-sorted-in-python-not-by-the-database — 4e61c371-33b4-4ae4-8bb1-cb8fa974acb3 — as of 2026-11-18
**Revisit when:** the open columns get the same paging, or a closed card's place can change without its `closed_at` changing, or a project's closed cards grow far beyond the about 790 of 2026-11 (each page sorts them all in the database: an index for the order is the step then)

A board read (`order=board`) whose `status` names closed statuses only, and that
searches nothing (`q`), is sorted and paged by the database: the column's position
in the contract's status order, a card without `closed_at` last, `closed_at` newest
first, then the id, with `LIMIT`. The id compares bytewise as in Python:
`COLLATE "C"` on PostgreSQL, while MySQL's tables are binary (`utf8mb4_bin`) and SQLite
compares bytes. Its cursor (`paging.closed_cursor`) holds only the last card's column
position, `closed_at` and id, bound to the list's filters: at most about 120 characters
by its encoding, whatever the page size. A malformed cursor is refused as `invalid`: a
time without a zone or out of range in UTC, a position that is no column of the board,
an id longer than the id column, with a NUL, or that does not encode as UTF-8 (a lone
surrogate, which JSON carries). The cursor is not signed, so an edited one
that is well formed is taken; it shows only cards the caller may read anyway, since the
read rights are checked before the cursor. A page of the whole board that ends on a
closed card hands out the same cursor, and the Python-sorted path then goes on after that
card's key (`_after_closed`). Open columns keep the cursor with the ids the page showed.
A `key` cursor given out before this change still pages through the Python path.
The card first said the cursor grew with the column. Measured, it did not (5551, 5551
and 5550 characters on pages 2 to 4): it held the ids the page showed in its last column,
up to the page size, not every id sent. Its size per request was the issue, not its growth.

**Reason:** a closed card's place follows from its status, `closed_at` and id. No move
re-ranks it, so the reason the board's cursor carries the ids a page showed (moves change
keys of cards that did not move) does not hold there, and a keyset on the key alone is
exact. Sorting in the database stops every page of the done column from reading and
sorting all of the column's cards in Python: about 790 rows read four times for one board.
No index carries this order: sorting by the `CASE` position and `closed_at IS NULL` is no
plain btree's order, so each page is a top-N sort over the project's closed cards in the
database. What it removes is the sort in Python and the rows sent to Python, not the
database's work per page.
The earlier entry rejected SQL keyset paging for the whole board because of collations and
a `CASE` per state on three dialects. For the closed columns alone it is one `CASE` over
two statuses and one collation on one dialect.

**Rejected alternatives:**
- Fetching the done column's follow-up pages in parallel: a keyset page depends on the
  one before it, and the board's first page of 50 plus "Show more" on demand (PR 2)
  removes the serial chain instead.
- Only shrinking the cursor and keeping the Python sort: it fixes the request size
  (5.5 kB per follow-up page), not the rows read per page.
- Offset paging (`LIMIT … OFFSET …`): a card that closes or reopens between two pages
  moves every card after it by one, so the next page skips or repeats a card.

## The card list reads keys first, and a search reads card text and notes a batch at a time

**Id:** b7d3e9a2-5c41-4f86-9e2d-3a7c1f05b8e4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ybc2ma72dzvq item 2 (the security team's round-3 load pass: "keys first, then full rows only for the page; search doesn't load every note body"), PR 2, 2026-11-18; `hub/tests/test_load_card_paging.py` for the numbers
**Revisit when:** the board's order moves into SQL, or a project's cards outgrow sorting their keys in Python
**See:** persistence.md — 4e61c371-33b4-4ae4-8bb1-cb8fa974acb3 — as of 2026-11-18

`GET …/tasks` (`routes/tasks.py`) selects only the order's columns (`KEYS`) for every card
the filters let through, sorts or keyset-pages those, and reads `select(t.card)` only for the
ids of the page (`_views`). With `q`, `card_search.Search` decides which keys are kept: it
reads `id`, `title`, `body` and `report` for one batch of keys at a time, and the notes
(redacted ones and those in the reader's hidden windows left out, §6.2) only of the cards
whose own text did not match, and then of the page's cards so that `match` can name `note`.
The first batch is the page plus one, each next one twice the last, at most 1000
(`SEARCH_BATCH_MAX`); `order=updated` reads each batch of keys with a keyset after the last
key read. A card deleted between its key and its row is left out. On PostgreSQL and MySQL
under READ COMMITTED the key read and the row read are two statements, so a card can also
change status between them. The page then shows its new status at its old place, and the
cursor holds its old key. That is harmless: the next page sees a card that moved, and
`_after`'s rules for a moved card apply.

The board's cursor ([the board's card order](#the-boards-card-order-is-sorted-in-python-not-by-the-database), 4e61c371) is resolved among all cards of the filters, not only a
search's hits. Before, a search sorted only its hits, so when the last card shown stopped
matching, the next page went on from the first card not shown, or the column's top, and a
card between the two that began to match was skipped. Now the page goes on after the last
card shown where it still sits, the first card not shown is the next card of the filters,
a hit or not, and such a card is found. That is the one change in
behaviour; the contract's paging rule (§6.4) already said a card that did not move is never
skipped.

**Reason:** the old list read every full row the filters let through (bodies and reports
included) and the search read every note body of those cards in one statement, so a call's
memory and time grew with the project, not with the page. The keys are a few short columns;
the body, the report and the notes are the bulk. Batches that start at the page's size keep a
search that matches often at about the page's reads, and doubling keeps one that matches
rarely at a few statements over the whole list. A card found by its own text needs no note
read, except to name its `match` when it is shown.

**Rejected alternatives:**
- The search in SQL (`LIKE`/`ILIKE` over the columns and a join on the notes): the contract
  folds both sides with NFKC and Unicode lowercasing, independent of the database's collation
  (§6.4), which none of the three engines does the same way in SQL.
- Keys first, but a search's text read for the whole list in one batch: it bounds nothing,
  since a search that matches the first card still reads every card's text and notes.
- A fixed batch the size of the page: a rare hit then costs one statement per page-sized
  slice of the project.
- Keeping only the hits in the board's sorted list for the cursor (the first cut of this
  change): it skipped a card that began to match between two pages, as above.

## The overview reads its reports keys first and counts open requests in one grouped statement, with a Python leftover

**Id:** 8d41e6b2-57ca-4f93-b0d8-2e6a9c15f374
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ybc2ma72dzvq item 3 ("Overview: the latest reports and the request counts come from SQL with a limit and grouping"), option A approved by the manager, no migration, 2026-11-19; `hub/tests/test_load_overview.py` for the numbers
**Revisit when:** the database's sort on `report->>'reported_at'` dominates the overview's time, or the held, covered and jour fixe requests stop being a few
**See:** persistence.md — b7d3e9a2-5c41-4f86-9e2d-3a7c1f05b8e4 — as of 2026-11-19

`GET …/overview` (`routes/overview.py`) selects only the ids of the latest reported cards,
ordered by `coalesce(report["reported_at"].as_string(), '')`, `updated_at` and `id`, all
descending, with `LIMIT`, and reads the shown columns of those cards only, put back in that
order. The coalesce keeps a report without `reported_at` last on every engine. The coalesce
matters on PostgreSQL only: there `DESC` puts NULL first, on SQLite last, so a test run on
SQLite alone would not notice it missing. The request
counts are one `GROUP BY priority` statement over the "plain" open requests: no `held`, no
`cover` and, where they change the answer, no `jour_fixe` (for a holder of
`requests:answer`) and no `proposal` (for a proxy). Its `where` is
`request_sql.listed_to_all`, which restates `routes/requests.py` `listed_to_all`, and
`request_sql.addressed` restates `inbox.addressed_to` in plain columns (`request_sql` is
shared with the project's request list, 3c9e5a71). Every other open request is read with only the columns the Python rule
needs and decided by `relayed`, `listed_to_all` and `inbox.addressed_to` unchanged, then
added to the counts. Each side names the other in a comment.

**Reason:** the overview read every reported card's whole report and every open request's
full row, to sort and count them in Python, so its memory and time grew with the project
(4.2 MB at 1000 cards and requests, 12.6 MB at 3000, on SQLite) for a response of at most
50 reports and four numbers. The keys and the grouped count stay at about 0.4 MB at both
sizes. What is held, covered or filed from a jour fixe round depends on a JSON list or on
another table (`jour_fixe_round.config`). Restating that in SQL would mean JSON containment,
so those few go through the rule the listing uses. A mistake there would then show as a
leftover that grew, not as a wrong count. The test against `_filtered` covers every
caller kind.

**Rejected alternatives:**
- The whole visibility in SQL with JSON containment for `held`, `cover.by` and the round's
  circle: each database has its own syntax (`@>` on PostgreSQL, `JSON_CONTAINS` on MySQL,
  `json_each` on SQLite), and the rule would have a second, dialect-split copy.
- A functional index on `report->>'reported_at'`, or a `reported_at` column on the card:
  the first is not portable across the three engines, the second needs a migration.
  Deferred unless the numbers show the database's sort dominating.
- Keeping the Python path: the rows read grow with the project, not with the response.

## A project's request list pages in SQL: the plain requests by the database, the others by the Python rule a batch at a time

**Id:** 3c9e5a71-8f2d-4b6e-a1c7-5d0e9b4f2a68
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ybc2ma72dzvq item 4 (keyset paging in SQL for the request lists), the design note approved by the manager as slice (a), the project's list, and slice (b), `GET /requests` across projects, 2026-11-19; `hub/tests/test_load_request_paging.py` for the numbers
**Revisit when:** held, covered, jour fixe and proxy-proposal requests stop being a few, or the database's sort on the `CASE` rank or the asker's handle dominates a page's time, or a human's memberships grow so many that a statement per project per page matters
**See:** persistence.md#the-overview-reads-its-reports-keys-first-and-counts-open-requests-in-one-grouped-statement-with-a-python-leftover — 8d41e6b2-57ca-4f93-b0d8-2e6a9c15f374 — as of 2026-11-19

`GET /projects/{owner}/{slug}/requests` (`routes/requests.py` `_project_page`) splits the
requests the filters let through the way the overview does. The "plain" ones (no `held`, no
`cover`, no `jour_fixe` for a holder of `requests:answer`, no `proposal` for a proxy) are
decided, ordered and limited by the database: statement A reads their keys after the cursor,
the page plus one. The others are read after the cursor with only the columns the Python rule
needs, in the list's order, the page plus one first and then doubling batches, and decided by
`relayed` and `_decided`, the rule `_filtered` applies. Once A fills its page, they are read
only up to A's last key. Both merge by key; only the page's rows are read in full. Under READ
COMMITTED a request that gets a `cover` between A and B is read by both: it is kept once, with
B's key, the later read and the one the rule that now decides it made, so the page holds no
duplicate and its cursor no stale place. The page's rows read in full are decided again by
`relayed` and `_decided`, and read with the listing's own filters (status, class, asker), not
only by the keys read before: on PostgreSQL every statement of `read_transaction` has its own
snapshot (READ COMMITTED), so a write between the keys and the full read must not reach a
caller that the write took the request from. A row that fails is left out; the page may come
out shorter, and its cursor is built from the last row it keeps, so a cursor only names a row
the caller was shown. Rows left out after that row are read afresh by the next page. A page
whose rows all fail reads on past them, up to `READ_ON_ROUNDS` times; if it still keeps none,
it is empty and its cursor is the one it was called with (on the first page `_start_key`, a
place before every request), so the next call reads afresh from there. The SQL
rules live once, in `request_sql` (moved out of the overview, which now imports them), and
each helper names its Python twin, which names it back. The order is the expanded keyset form
with the id last: `CASE` over `PRIORITY_RANK` for priority, the asker's handle as one
expression mirroring `_asker_handles` for the agent sort, and text compared bytewise
(`COLLATE "C"` on PostgreSQL). The cursor keeps its old `{"s", "k"}` encoding, so a cursor
handed out before still pages, and a `k` of the wrong shape is `invalid` instead of a 500.
`_filtered`, `_sorted` and `_page` stay as the readable rule, and `test_request_paging.py`
holds the new path to them page by page.

`GET /requests` (`_all_page`) merges by key one such stream per membership (`_listing_keys`,
the page plus one each) and the personal inbox read the same way (`_personal_keys`), then
reads the page's rows in full in one statement and decides them again too, project rows by
the listing their key came from and personal ones by the inbox's rule. It builds its cursor
the same way, from the last row the page keeps, and a page that keeps none reads on past its
keys, all streams merged again, up to `READ_ON_ROUNDS` times. A project whose `to` is no
address there is skipped, as before. It sends a few statements per project per page, as the old path did. `_all_entries`
stays as its readable rule, and `test_requests_all_paging.py` holds it to that.

The personal inbox's `asked_by` is a clause in SQL (`_personal_asker`, the twin of
`_asker_matches`: the asking membership's agent, else its human, and with no asking membership
the asking human), because a member lookup per candidate made a selective asker cost
statements in proportion to the personal backlog (a review finding: 8 and 48 candidates sent
27 and 69 statements at limit 1). The rule that a request is the caller's or a cross-owner one
stays in Python, which reads the row at hand and sends nothing. `_personal_keys` keeps a request
once, at its first read: under the `agent` sort a handle renamed between two batches moves a
request already read past the next batch's start. The project streams keep the later read
instead, because there statements A and B decide by different rules and the later is the
request's current one. The personal stream has one rule, and the page's rows are decided again
in full either way.

**Reason:** the old list read every matching request in full and sorted it in Python on every
page, so a page's memory grew with the project, and the dashboard's walk at 200 paid that per
page. An agent's `to=me` is the common call: most of a project's requests are not addressed to
it, so the visibility has to be in SQL for the page to cost the page. What the database cannot
decide portably (a JSON list, a JSON object, another table's round circle, a proposal's kind)
is rare, so the Python rule handles those rows, reading key columns only. It costs like the old
path only when a project is made mostly of such requests.

**Rejected alternatives:**
- Reading the keys of every matching request in order, a batch at a time, and filtering all of
  them in Python: it bounds nothing for an agent's `to=me`, where most rows are dropped, which is
  the common call and its worst case.
- The whole visibility in SQL over the JSON columns: each database has its own JSON syntax, so
  the rule would get a second, dialect-split copy. The overview rejected the same (8d41e6b2).
- Trusting the decision made when the keys were read and rendering the rows read in full as
  they come: the row can change between the two statements, and the page would show it in a
  state the caller was never decided for.
- Keeping the cursor of the keys when a row fails on the full read: the cursor would name a
  row the page left out.
- REPEATABLE READ for the listing's transaction on PostgreSQL, one snapshot for every
  statement: `read_transaction` takes the engine's isolation, READ COMMITTED, which `db.py`
  `_engine_options` sets on every server engine. When this was decided only the notifications
  read (`routes/notifications.py` `_snapshot`) asked for REPEATABLE READ, and a second such
  read for one route was a second kind of read transaction to keep apart. Since 2026-12-24 such
  reads share one helper, `db.read_snapshot`, used by the notifications, the export and the
  approved head (465ebcb0); the listing stays on `read_transaction`.


## Admin-set instance settings in one table with a registry in code, admin-set secrets sealed in a table of their own

**Id:** e689f915-bca1-41c1-97d5-bdc125cbd9b3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the hub owner's ruling on the mail and sign-in settings (`maity say`, card tsk-bjmkt2akq5dn), 2026-10-23; docs/api.md §2.6.6, §16.2; the implementation in PR #255, 2026-10-23
**Revisit when:** a section needs a setting per project or per human, or a second kind of admin-set secret appears

`instance_setting(name, value, updated_at, updated_by)` holds what the
instance admin set, one row per name (`mail.host`, `sign_in.device_code`);
no row means the environment's value or the default. Every name has an
entry in the registry of `maity_hub.instance_settings`, which its section
fills with a validator and a default; a write checks against it, and a
stored row without an entry is not read: every read names its fields, and a
rename of a name is a migration of its row. Whether the environment wins is
decided in one place, `instance_settings.effective`. A secret the admin
may set (today only the SMTP password, §16.2) is never a setting: it has
its own registry and lives sealed with `maity_hub.secretbox` in
`instance_secret`, so nothing that reads settings can serve it: no
route or view returns the sealed value or the plaintext, and only the
mail sender opens it, in memory, per send. The signing key and the
instance key stay environment-only. A sealed value the current
`MAITY_SECRET_KEY` cannot open (the key changed or is missing) is loud:
logged at startup and `smtp_password_unreadable` in the admin view,
counted as not set, never replaced by another source silently. The
re-key path is to set the password again (or remove it) after the key
changed. A downgrade past the migration drops the tables, and the admin
sets the values again.

**Reason:** the hub owner wanted one table with a fixed registry rather
than one per section, so a new section needs no migration and every
name is checked in one place. The admin-set SMTP password is allowed by
the contract and the maintainer's decision. Its own table keeps "no
secret in the settings" a property of the schema rather than of each
reader.

**Rejected alternatives:**
- One table per section (`mail_setting`, `sign_in_setting`): the same
  shape twice, a migration for every section.
- The sealed password as one more row of `instance_setting`: a reader
  of settings could serve it by mistake.
- The SMTP password from the environment or a file only: contradicts
  §16.2, which lets the admin of a single local install set it.
- Ignoring and logging a stored row that has no registry entry (left over after a
  downgrade or a rename): removed with the alpha clean-up; no read asks for a
  name it does not know, and a rename of a name is a migration of its row.

## A database error is logged with a category of its cause, never with the driver's text

**Id:** 79c93ec6-d67e-4a0a-8d82-041409b1fd92
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the burst of `database_unavailable` answers on maity.team, 2026-10-28, whose cause the log did not show; the coordinator's go; the review of the first version, which found credentials leaking through the masking
**Revisit when:** a logging pipeline masks secrets itself, or a failure that matters keeps landing in `unclassified`

The handler for `OperationalError` and `InterfaceError` logs the original exception's class and one category
from a fixed list in `errors.py` (`dns`, `timeout`, `refused`, `unreachable`, `closed`, `starting`, `no_slots`,
`auth`, `ssl`, otherwise `unclassified`), chosen by phrases the drivers use. None of the driver's text is
logged. The answer to the client is unchanged: 503 `database_unavailable`, no driver text (docs/api.md §1.3).

**Reason:** the log used to say only `database unavailable: OperationalError`. Over a hundred of them in
45 minutes could not be told apart (a DNS failure, a connect timeout, a refused connection), and a cause
guessed from the few that carried a traceback was wrong for the rest. A category tells them apart. The first
version logged the driver's text with URLs and `password=` pairs masked; the review showed passwords leaking
through valid libpq escapes, an apostrophe in a URL's user info, and an encoded URL, so no pattern can be
trusted with text that may quote a credential.

**Rejected alternatives:**
- Log the driver text as it is, or masked by patterns: it can quote the connection string with the password,
  and the masking missed real forms (tried, reverted).
- Keep the code only (the SQLSTATE or number): psycopg's connection errors have neither.
- Put the cause into the response: that is the leak §1.3 forbids, and a client cannot act on it.

## `maity-hub` names a database error as the log does, never with the driver's text

**Id:** 8a168e45-3260-4297-9e2a-cf673fde9c22
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up audit of the core platform, which found the CLI printing what the log never lets out; the lead's go for the pull request, 2026-11-23; its first review, which found a password in the URL's query string printed with the URL
**Revisit when:** a command needs a cause the categories cannot name, or the driver's text can be shown without any route into a stored log
**See:** persistence.md#a-database-error-is-logged-with-a-category-of-its-cause-never-with-the-drivers-text — 79c93ec6-d67e-4a0a-8d82-041409b1fd92 — as of 2026-11-23

Every `maity-hub` command (`migrate`, `serve`, `quickstart`, `owner create`, the operator
commands, `loadtest`, `attachments copy-to-s3` and its bucket clean-up) says of a database error
only the URL with its password masked and its query string left out (`config.redact_database_url`),
the original exception's class, the cause category and the driver's codes (`errors.driver_reason`,
`errors.driver_fields`). The driver's own message is never printed or logged, not even its first
line. Not covered: on MariaDB, a query option that PyMySQL or SQLAlchemy's MySQL dialect does not
take, or a value it cannot use, ends in a plain Python error (`TypeError`, `ValueError`,
`AttributeError`, `FileNotFoundError`), not a database error, and the command ends with its
traceback, which can quote that value.

**Reason:** the server and the CLI followed opposite rules for the same text. A malformed URL makes
the driver quote the whole connection string, the password included, and `migrate` usually runs as
a Kubernetes job or init container whose stderr ends up in the cluster's log store, which is the
case the log's rule guards against. `serve` runs under a supervisor too. The query string is left
out whole because the drivers take a password there as well (`password`, `passwd`, `sslpassword`,
also in percent-encoded forms), and any other key can carry a secret too.

**Rejected alternatives:**
- The driver's first line on the operator's own terminal, since the operator holds the URL anyway:
  the same command's output is a stored log as soon as it runs as a job, and the CLI cannot tell.
- A `--verbose` flag that prints the text with a warning: not built; the operator who needs the
  text can connect with the database's own client.
- Masking the query parameters that carry a secret by name: each driver accepts its own names and
  percent-encoded forms, any other key can carry a secret too, and a list would miss the next one;
  `?***` still shows that a query was set.
- Catching those plain Python errors around every command's database work for the one-line form:
  it would also turn the hub's own bugs into one line without a traceback.

## The pool keeps connections warm, and a host name that does not resolve is tried once more

**Id:** 3b5f0c52-6d1e-4c7a-9a43-1e8d7f2a9b64
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** ops finding on maity.team, 2026-10-28: 107 `database_unavailable` answers in 45 minutes, all category `dns`, on a node at its CPU limit
**Revisit when:** the database sits behind a pooler or a local resolver cache, or a `dns` warning shows up in the log regularly

For a server database the pool is 16 connections plus 16 overflow (was 5 + 10), it hands out the most recently
used connection first (`pool_use_lifo`), and it replaces a connection older than 30 minutes
(`MAITY_DB_POOL_RECYCLE`, `0` turns it off). A connect that fails with the `dns` category (`errors.connection_cause`)
is tried once more after 0.25–0.5 s; every other failure, and a second DNS failure, goes on as before.

**Reason:** every new connection is a name lookup and a handshake. On a saturated one-vCPU node the cluster's
DNS answered in bursts, and the old pool of 5 opened and closed connections under a burst of requests, so each
burst was a burst of lookups. Reusing connections removes most lookups; the single retry covers the rest, and
a lookup that fails twice, 0.25–0.5 s apart (the pause is the retry's only wait; each attempt also has its own
connect timeout), is a real outage that should be answered 503 at once. The cause is
inferred from the log categories, not reproduced.

**Rejected alternatives:**
- Retry without limit or with long back-off: it holds a request thread while the database is really down.
- A DNS cache inside the hub: the address can change with the database's failover, and a stale cache would turn a blip into an outage.
- A connection pooler (pgbouncer): one more component to run for a problem that reuse mostly solves.

## The health check has its own connection, and the hub's PostgreSQL sessions have a statement and an idle-in-transaction timeout

**Id:** 54a226b4-8866-4fab-b782-0404e52d388e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-e1tdj6sac2xf, step 1 of the overload follow-ups decided by the maintainer (req-v10nsyz26p78, 2026-10-27); the incident of 2026-10-26 (notifications.md, "a held long-poll compares a stamp"); live check against a local PostgreSQL, 2026-10-29
**See:** persistence.md#the-pool-keeps-connections-warm-and-a-host-name-that-does-not-resolve-is-tried-once-more — 3b5f0c52-6d1e-4c7a-9a43-1e8d7f2a9b64 — as of 2026-10-29
**Revisit when:** the load test (`tsk-ryas52q9k53z`) has run, or the first legitimate query is cancelled by the 30 s; also a statement the hub runs legitimately takes longer than 30 s, a request holds a transaction open across a slow call to somebody else, or the database sits behind a pooler that does not pass the `options` startup parameter

On a server database `GET /api/v1/health` reads the revision over an engine of its own
(`db.make_health_engine`): the same URL, no pool, a connection per check that is closed after it,
the 5 s connect timeout and a 5 s `statement_timeout` (on MariaDB the driver's 5 s
`read_timeout`). SQLite keeps one engine, since there is no pool wait to escape and a second
in-memory engine would be a second, empty database. Every
PostgreSQL connection of the serving hub is opened with `statement_timeout` 30 s and
`idle_in_transaction_session_timeout` 60 s, as the `options` startup parameter
(`MAITY_DB_STATEMENT_TIMEOUT`, `MAITY_DB_IDLE_IN_TRANSACTION_TIMEOUT`; 0 turns one off). They are set
per connection from the settings, and only where the hub serves: `maity-hub migrate` and the other
commands take none, so a migration is never cut short. MariaDB gets neither.

The serving engine is built in one place, `app.serving_engine(settings)`, which `create_app` and
`maity-hub serve` both call. `serve` had built its own engine from the URL alone and passed it in,
so none of the pool settings (`MAITY_DB_POOL_*`) reached a served hub, and the timeouts would not
have either (found in review of #667); a test now reads the pool and the options off the engine
that `serve` runs the app on.

**Rejected alternative:** building the engine only inside `create_app` and dropping `_serve`'s:
`_serve` needs the engine before the app, to check the schema (`require_current_schema`) and to
answer with an exit code. The other CLI commands keep `make_engine(url)` on purpose, so a migration
or an admin command is never cut short by the serving timeouts.

On MariaDB there is no server-side statement timeout to set per session, so the probe's 5 s
bound is the driver's `read_timeout`; without it a hung statement on `alembic_version` would hold
the probe's thread for good.

Every PostgreSQL connection sets `application_name` (`maity-hub` for the serving hub,
`maity-hub-health` for the probe, `maity-hub-cli` for `migrate` and the other commands,
`maity-hub-listener` for the wake-up listener, `maity-hub-shared` for the shared-counter pool), so
`pg_stat_activity` says who holds a connection, and one `maity-hub%` filter covers all five pools.
In the incident of 2026-10-26 the diagnosis was blocked and cost about 30 minutes (card
tsk-ftnk7d1p5117); the name is the cheap half of that fix, the read access to the view is the
operator's. MariaDB and SQLite set none. **Rejected alternative:** the pod name in the name: the
name says the role, which pool a connection belongs to, and nothing more; there is no promise that
it tells two replicas apart.

An `application_name` the operator puts in `MAITY_DATABASE_URL` (`?application_name=...`) does not
survive: SQLAlchemy lays `connect_args` over the URL's query, so the hub's own name wins on every
connection (decided by the lead, 2026-10-29, on the review of #669). Only so does
`pg_stat_activity` tell the serving hub, the probe and the commands apart. **Rejected
alternative:** keeping the operator's name: all three would then show one name, and the view could
no longer say which of them holds a connection. No workaround is needed: the role is always in
the name.

The probe test used to compare engines with `is`, which held on SQLite (one engine) and failed on
MariaDB, where the probe has an engine of its own. It now takes a real pool of one connection,
holds it, and expects `/health` to answer anyway; it is skipped on SQLite, which has nothing to
escape to, and a separate SQLite test checks the one engine. **Rejected alternative:** faking the
exhausted pool by swapping `app.state.engine`, because that never proves the probe stays off a
pool that is really used up.

**Reason:** in the incident the pool was used up and the readiness probe, which took a pooled
connection like every call, failed with it; the only pod left the network because of the load it
could have reported. A probe that does not queue for the pool answers 503 for what is wrong with the
database, not for what is wrong with the pool. The two timeouts bound what one stuck request can
hold: a statement that runs for minutes, or a transaction that is open and idle, keeps a pooled
connection (and its locks) away from every other call. Neither number was measured and no
statement of the hub was timed for them: 30 s and 60 s were chosen as round values well above any
request a person waits for, and below the point where a stuck request has taken the pool. Which
of the hub's own statements come nearest to 30 s, and whether any transaction stays open across a
slow call, is not established; that is what the `Revisit when` watches. Both are settings so that
an operator who finds a legitimate case can raise them without a release. The lead confirmed the
values for the launch on 2026-10-29; that settles that they stay, not that they were derived from
measurements, so the evidence stays inferred.

**Rejected alternatives:**
- A reserved slot in the shared pool for the probe: it still queues behind a pool that is used up
  unless the pool is made larger, and it makes the pool's size depend on a second purpose.
- Setting the timeouts as a role default (`ALTER ROLE`): they would also bind `maity-hub migrate`,
  which runs long statements on purpose, and an operator's database role is not the hub's to change.
- Setting them with `SET` after the connect: one more round trip per connection, and a pooled
  connection that fails between the connect and the `SET` would run unbounded.
- A MariaDB equivalent (`max_statement_time`): no idle-in-transaction counterpart there, and the
  card asked for PostgreSQL, the production database.

## A briefing keeps every version in `member_briefing`; the membership row holds only the current one

**Id:** 1db3938a-aaf1-4095-b168-6dc4cc541e08
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §6.2 (`briefing_version`, `GET …/members/{id}/briefings`); migration 0031 (`0031_briefing_history.py`); recorded after the review of the briefing-history card, 2026-10-29
**Revisit when:** §6.2 stops requiring past versions to be readable, or briefings get an edit history of another kind

A briefing starts at version 1 with the join and gets a new version on every
change. The membership row carries the current text, who wrote it, its
version and when; every version, the current one included, is a row of
`member_briefing`, read newest first through `GET …/members/{id}/briefings`.
Migration 0031 gave each existing agent membership a version 1 with its
current text, written by an unknown writer at its `joined_at`; a human
membership has no briefing and stays at version 0.

**Reason:** the contract (§6.2) requires it: a version number that starts at
1 and grows by one per change, and past versions the agent's owner and
`members:admin` can read. The versions are kept, never overwritten.

The next version number is read with `FOR UPDATE` on the membership row
(`briefings.record`): under MariaDB's repeatable read a plain read sees the
transaction's snapshot, so two admins changing one member's briefing at once
would both write the same version, and the second insert would fail on
`member_briefing`'s primary key `(membership_id, version)`.

Which part stands how: the model itself is confirmed by §6.2; the reason for
the lock is inferred from the code's docstring and the key; why the contract
chose versions over another form is not recorded.

**Alternatives:** unknown. The weighing at the time is not recorded; this
entry only follows the contract.

## A downgrade drops a table whole, never its indexes first

**Id:** cb582092-50db-499b-be5e-bef5c7f37135
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** the `hub-mariadb` CI job on #653, 2026-10-29: `(1553) Cannot drop index 'ix_abuse_report_account_id': needed in a foreign key constraint` in `0095`'s downgrade; the same rule as a comment in migrations 0016, 0019, 0023, 0028, 0031, 0034, 0035, 0044, 0061, 0073 and 0077
**Revisit when:** MySQL/MariaDB support is dropped

A migration's `downgrade()` that removes a table calls `op.drop_table`
alone: the table takes its indexes and foreign keys along on SQLite,
PostgreSQL and MariaDB. MariaDB refuses to drop an index on its own
while a foreign key still needs it, so the autogenerated pattern —
`drop_index` for each index, then `drop_table` — passes on SQLite and
PostgreSQL and fails only in the MariaDB job, where every test whose
setup downgrades then fails with it. An index removed from a table that
stays is still dropped on its own, once no foreign key needs it.

**Rejected alternatives:**
- Alembic's autogenerated downgrade, index by index and then the table:
  the MariaDB failure above.
- Dropping the foreign key first, then the indexes, then the table:
  three steps for what `drop_table` does in one, and on SQLite a
  foreign key goes only through `batch_alter_table`.

## A reflected table loses its JSON type on MariaDB

**Id:** eeeeeff5-b607-45cf-9193-b24920e1604d
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** the `hub-mariadb` run 41293899868 and a local reproduction on MariaDB 10.11, 2026-11-01
**Revisit when:** MySQL/MariaDB support is dropped

MariaDB keeps a JSON column as `LONGTEXT`, and a table read with `autoload_with` gets that text
type. A list or dict written through it reaches the driver unserialized: pymysql renders an empty
list as `()`, a 1064. A migration or test that writes JSON names the column's type itself, as
`sa.column(name, JSON_VALUE)` or as a `sa.Column` beside `autoload_with`. PostgreSQL and SQLite do
not show the mistake, and `hub-mariadb` runs only on `main`.

**Rejected alternatives:** none in contention; the type has to come from somewhere other than the
reflection.

## A name MySQL or MariaDB reserve is quoted with `quote=True`, not renamed

**Id:** e70b5933-72f5-4951-b024-b92fe22dc521
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-5cah3a82dv63 (found in the review of pull request #2020 on MariaDB 11.8; the lead's go for quoting over a rename, 2026-11-20); card tsk-07hb18s4j47f (the walk's further calls, from the review of #2022); a check of the foreign-key forms on SQLAlchemy 2.0.36 and 2.1.6, 2026-11-20; the MariaDB KB "Reserved Words" (`VECTOR`, 11.7+); `hub/tests/test_reserved_words.py`
**Revisit when:** SQLAlchemy's MySQL/MariaDB reserved lists gain `vector` (`test_sqlalchemy_still_lacks_vector` fails), or the hub starts writing raw SQL against `notification_position`

MariaDB 11.7 made `vector` a reserved word, and `notification_position` has a column of that name.
SQLAlchemy quotes an identifier only when its dialect's reserved list holds it, and 2.1.6 lacks
`vector`: migration `0034` sent `vector JSON NOT NULL` unquoted, so a new install on MariaDB 11.7+
stopped there, and on a server upgraded under an existing hub the `INSERT` of a stored position
failed (the `SELECT` survives, a reserved word after a period needs no quotes). The column carries
`quote=True` in `tables.py` and in `0034`; the edit to the shipped revision changes only how its DDL
is spelled, not what it creates, so its id stays and existing databases are untouched. The schema
already depended on SQLAlchemy's quoting for `before`, `body`, `by`, `limit`, `rank`, `role` and
`trigger`; `vector` is one the dialect did not know yet. `test_reserved_words.py` keeps a list of the
words the servers reserve newer than SQLAlchemy's lists and fails, on every engine and without a
server, on such a name without the flag, in the tables and in the revisions.

**Reason:** a rename still needs the same edit to `0034`, because a new install runs its `CREATE
TABLE` before any rename could, so it is the quoting plus a migration chained on main's head, a
`CHANGE COLUMN` on MariaDB where the JSON column's `json_valid` CHECK names the column, and the old
name quoted again in both directions. What it would buy, SQL written by hand without quotes, matters
little in a hub whose rule is `op.*` and Core only.

**Rejected alternatives:**
- Renaming the column with a migration that keeps the data: more steps for the same edit to `0034`
  (above).
- Waiting for SQLAlchemy to list the word: an operator on 11.7+ could not install the hub meanwhile,
  and the next word would surprise the same way.
- A line-based pattern over the revisions instead of the `ast` walk (the first version of the test):
  it misread calls over several lines and missed renames; found in review.

**Known limit:** a table read with `autoload_with` gets plain names without the flag, so a revision
that reflects `notification_position` and writes `vector` names that column itself, as with the JSON
type above (inferred from how reflection builds its columns; not tested). The list in the test is
kept by hand from the vendors' reserved-word pages. The revisions are checked by an `ast` walk over
the calls that name tables, columns, indexes and constraints; which calls, and what each quoted form
looks like, are in `hub/tests/test_reserved_words.py` and in `hub/README.md`, Migrations. Not
judged: a name that is no string literal (a `Column` object included), the column lists of a key or
an index other than a foreign key's target (`ForeignKeyConstraint`'s `columns`, the positional
columns of `PrimaryKeyConstraint`, `UniqueConstraint` and `Index`, `create_foreign_key`'s
`local_cols`/`remote_cols`, `create_primary_key`'s columns), the schema part of a three-part
foreign-key target, and raw SQL in `op.execute`. A foreign key's target carries no quote of its
own: the reference takes the referenced column's flag (checked on SQLAlchemy 2.0.36 and 2.1.6,
2026-11-20). A string target `"t.vector"` comes out quoted only when it resolves to a column with
`quote=True`, `quoted_name` or not. A tuple of `quoted_name` parts aimed at a column without the flag
comes out plain on 2.1.6, and 2.0.36, the floor in `pyproject.toml`, refuses the tuple with an
`ArgumentError` (the review of #2025 had reported it written plain there). The `Column` object
carries the flag on both versions, so `hub/README.md` names that one.

## On MariaDB a migration run commits per step, and a refusal stays where it refused

**Id:** e7f302f4-ee65-49f6-bc75-849bacb94ba8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** the `hub-mariadb` run 41286365304 and a local reproduction on MariaDB 10.11, 2026-11-01
**Revisit when:** MySQL/MariaDB support is dropped

`migrations/env.py` keeps one transaction around a run on PostgreSQL and SQLite, so a refusal
there undoes the whole run. On MariaDB it opens none and lets alembic commit each step with its
`alembic_version` update. A downgrade across several revisions that one of them refuses then
stops at the refusing revision, with the later ones already undone: the operator removes what
the refusal names and runs the same downgrade again.

**Reason:** every DDL statement commits on MariaDB, so the outer transaction only held the last
version update, and a refusal rolled back that update alone. The recorded revision then named a
schema already gone, and the next downgrade failed on `DROP TABLE event_watcher` with 1051; in
the test suite this broke the worker's schema for every later test.

**Rejected alternatives:**
- Changing only the test: an operator hits the same state on a real MariaDB.
- Checking every refusal before the first step: the refusals live in their own migrations, and
  a central list has to be kept in step with them for one engine's sake.

**Known limit:** a migration that fails between two DDL statements of one step still leaves that
step half done on MariaDB; no transaction can undo it. An upgrade that fails there stays at the last
step that finished, and the operator repairs the half-done step before the next `migrate`.

## A new CHECK on stored rows refuses the upgrade on a row outside it, never rewrites it

**Id:** 86032589-6c8c-421f-a2c0-13aa038b33da
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's go of 2026-12-07 on tsk-b7mtzr8xybp5 (the P3 roll-up, item 9das: "I prefer it fails loudly over silently rewriting"); `migrations/versions/20261207005429_avatar_size_sourc.py`
**Revisit when:** a CHECK is added on a table whose rows are not a cache the hub makes again, so that deleting the offending rows is no longer the operator's obvious way out
**See:** persistence.md#on-mariadb-a-migration-run-commits-per-step-and-a-refusal-stays-where-it-refused — e7f302f4-ee65-49f6-bc75-849bacb94ba8 — as of 2026-12-07

`avatar_size` got `CHECK source IN ('uploaded', 'forge', 'generated')`, the set `avatar_image`
already checks. Before it adds the constraint, the upgrade counts the rows outside the set and,
when there are any, raises with their number and distinct values and changes nothing. It runs
before any DDL, so a refusal leaves the revision where it was on every engine, MariaDB included.

**Reason:** the hub's one writer of the table (`avatars.keep_size`) keeps a size only under the
source of a stored `avatar_image` row, so a row outside the set was not written by the hub.
Rewriting it would hide that. Without the count, the engine refuses the constraint on such rows
by itself, with its own error and no hint which rows. The table is a cache: an operator deletes
the named rows and runs the upgrade again.

**Rejected alternatives:**
- Rewriting an unknown source to a default (or deleting the rows) inside the migration: it
  changes data silently, and it would also hide a writer the code review missed.
- Letting the `ALTER` fail on its own: the error names the constraint, not the rows or values,
  and on SQLite it surfaces from the batch copy of the table.

**2026-12-07, the exact source check (tsk-6qag6a57cqmv):** the same refusal now guards
`avatar_image`, whose rows are not a cache, which is this entry's `Revisit when`. The lead's
order for that card was again a preflight that refuses and never rewrites, for both tables. The
way out there is to correct the row (only a trailing space can get past the old check, and the
primary key keeps a padded source from sitting beside its exact twin on MariaDB) or to delete
it; the message says so. The values are read one row each and counted in Python, since a
`GROUP BY` on MariaDB merges `'forge '` with `'forge'`
(persistence.md#on-mariadb-a-text-value-set-check-adds-a-length-test-against-the-padding-collation,
51da8edb-916f-430b-a0d4-e5eccf004bfc).

## On MariaDB a text value-set CHECK adds a length test against the padding collation

**Id:** 51da8edb-916f-430b-a0d4-e5eccf004bfc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the review of #2479 (the finding: `utf8mb4_bin` pads); card tsk-6qag6a57cqmv and the lead's order for it, 2026-12-07; `migrations/versions/20261207025158_avatar_source_exa.py`
**Revisit when:** the hub's MySQL-family tables move to a NO PAD collation, or a writer of one of the other value-set columns takes a value it has not compared exactly in Python
**See:** persistence.md#on-mysql-and-mariadb-every-table-is-utf8mb4-with-the-binary-collation — ae5662be-59b8-4f99-a4cc-665ce4aedc6a — as of 2026-12-07
**See:** persistence.md#value-sets-are-checked-by-the-api-the-schema-constrains-only-invariants — 7322ba9d-27f6-4642-83f4-12a1139012f2 — as of 2026-12-07

`utf8mb4_bin` is a PAD SPACE collation on MariaDB (and MySQL): `=`, `IN` and `GROUP BY` ignore
trailing spaces, so `CHECK (source IN ('forge', ...))` takes `'forge '`. PostgreSQL's `VARCHAR`
and SQLite compare exactly. The two picture-source checks (`ck_avatar_image_source`,
`ck_avatar_size_source`, one expression `tables.AVATAR_SOURCE`) are now
`source IN (...) AND LENGTH(source) = LENGTH(RTRIM(source))`: `LENGTH` counts the trailing
spaces on all three engines and `RTRIM` drops them, so only the padding's blind spot is closed
and nothing changes on the other two.

The other `col IN (...)` checks on text columns keep their form: `handle_register.kind`,
`org.public_page`, `org_member.role`, `org_invitation.role`, `chat_verdict.value`,
`chat_access.kind`, `chat_access_agent.side`, `chat_access_history.kind`, `attachment.kind`,
`project_image.kind`, `project_image.source`. So do the shape checks that compare a text column
with `=` (`request.to_shape`, `request.personal_shape`, `request.scope_known`,
`membership.org_keep_shape`, `memory_entry.store_shape`, `project_image.upload_has_data`).

**Reason:** every writer of those columns passes a constant or a value it compared exactly in
Python (`orgs.ROLES`, `orgs.PUBLIC_PAGE`, the verdict body's `Literal`, ...), so no padded value
reaches them, as none reaches the avatar columns. The avatar pair is changed because the review
found it where an upgrade had just counted with `=`, and the two checks are one rule that must
stay one expression. Changing the rest would rebuild ten more tables on SQLite (most with
foreign keys) and copy them on MariaDB for no value the hub can write, against this file's rule
that value sets are the API's to check. The shape checks tie columns together; the value of
`to_kind` or `store` is not what they guard.

**Rejected alternatives:**
- `source NOT LIKE '% '`: the same effect, but a `%` in DDL text is escaped differently per
  driver (the format-style drivers read it as a placeholder character), a pitfall the length
  test does not have.
- `BINARY source IN (...)` or `CAST(... AS BINARY)`: MySQL-family syntax, which PostgreSQL and
  SQLite refuse, and a revision may not carry engine-specific SQL.
- A NO PAD collation (`utf8mb4_nopad_bin`) on the avatar tables: MySQL has no such name, and a
  column compared or joined with another table's `utf8mb4_bin` column would mix collations.
  Changing every table is a decision about all text comparisons, not about two checks.
- Every value-set check at once: see the reason; it stays open for a card of its own if a
  writer ever takes outside text.

## A card is written in one shape by a migration, and no read branch carries the old one

**Id:** 87be2d15-0c4d-4292-b9dd-e713b0df3de6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the clean-up of the card tsk-wgg2t8ngx9xg (the maintainer's alpha rule: no compatibility layers), migration `0101`
**Revisit when:** a column is added that older rows cannot have, and a default is cheaper than a backfill

Two shapes of older cards were read through a branch of their own: a card reported before `0022` had
`report` but no `reported_instances`, and a contract made before §6.8 named a place had no `path` and
`section`. Migration `0101` writes both once: the instance of the report becomes the one entry of the list,
and a contract without a place gets `path: docs/api.md` and `section: null`. `_reporters`,
`cards.refuse_same_team_review`, `views.view_contract`, the comparison in the card's `PATCH` and
`contract_text.read_contract` read the stored value as it is. The downgrade is deliberately empty: the full
shape is also readable by the older code, so there is nothing to undo. §6.8 fixes the default place for the
input only, so storing it changes no answer and is neutral to the contract.

**Reason:** a default applied while reading is a second way to the same value, which the next reader of
the code takes for a rule and every new writer has to keep in step; a backfill moves the knowledge of what
an old card looked like into one migration that can be deleted with the others.

**Rejected alternatives:**
- Keeping the read branches: each would stay as a way to get an old shape back, and the clean-up would have
  to be found again by the next survey.
- Filling the defaults in a database default or a view: the card's JSON is not a column with a default, and
  three databases do not share a JSON default.

## A new migration is named by its time, and its author re-chains it onto main's head

**Id:** c711af32-3678-406c-ac57-7a4fb3b3179f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-0p4p41g163y8 (the maintainer's go: collision-free ids, a re-chain tool, a CI check; existing numbers stay); `maity_hub.db.revision_id`, `tools/rechain.py`, the `rechain.py --check` step in `.github/workflows/ci.yml`
**Revisit when:** pull requests with migrations are merged one at a time by a merge queue that rebases them, so no branch ever sees main move under it
**See:** https://github.com/oliver-zehentleitner/maity — 65a9b523-fa1f-4f1f-966c-4f49a2660343 — as of 2026-10-30

Migrations were numbered `0001_…` by hand, and the lead kept the order of the open pull requests in a
text file: every branch made while another migration was open had to take a number and a
`down_revision` from that list, and re-chain by hand when the order changed. `make revision` now names a
new migration by the UTC second and its slug (`20261030102512_add_the_tasks`, cut to the 32 characters of
`alembic_version.version_num`), so two branches never take the same id. Their `down_revision` can still
point at the same head; after merging `origin/main` the author runs `make rechain`, which sets the one new
migration's `down_revision` to main's head, and CI fails on two heads with that instruction. The numbered
files stay as they are: renaming them would rewrite `alembic_version` in every database.

This replaces the rule in 65a9b523 (`context/process.md`): numbers reserved in advance and a merge order
set by the coordinator.

**Limits:** the tool chains exactly one new migration; a branch with two orders them by hand, the first on
main's head and the second on the first, or is split. The CI check runs on the pull request's merge
checkout at the time of its run: a pull request that was green before another migration reached main turns
red only on its next run, so the check does not replace a fresh CI run before the merge.

The choice is the maintainer's (confirmed); the reasons below against the alternatives are inferred from the
work they would take, not stated.

**Rejected alternatives:**
- A reservation on the hub that hands out the next number: a migration would depend on a running hub and a
  network call while writing it, and a reserved number abandoned with its branch would leave a gap or a
  second release step; the order between two open branches is still only known at merge time.
- Keeping the numbers and the hand-kept queue: it is the work this replaces — each reorder changed several
  branches, and a number taken twice was found only when the second branch merged.

## Nothing is derived from the order of the keys of a JSON object read back from the database

**Id:** 04ed9b8c-ce31-4c97-a761-3c4278cf9039
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** the `hub-postgresql` CI job on #909, 2026-10-31: a test expected the landing page's languages as `en`, `de` and the page had them as `de`, `en`, the order PostgreSQL's `jsonb` keeps; the review of the fix (c47w) named the constraint
**Revisit when:** the JSON columns move to a type that keeps the order of the keys on every supported database, or only PostgreSQL is supported
**See:** persistence.md#nested-values-as-json-columns-tables-only-where-the-server-queries-or-constrains — c0e833f1-b49c-48e8-94ad-3bc436ba1cf0 — as of 2026-10-31

The JSON columns are `jsonb` on PostgreSQL, native `JSON` on MySQL and text on SQLite and MariaDB, and only the text keeps the
order in which the keys were written: `jsonb` stores an object's keys sorted (by length, then by bytes) and MySQL's `JSON` sorts them
as well. Code that reads a JSON object back therefore never takes an order from it: what has an order is either a JSON list, or the
keys are put in an order by a rule (`visitor_language.ordered_languages`, the default first and then alphabetical). A test that builds the
dictionary in the order PostgreSQL would return finds the places that forgot; SQLite and MariaDB hide the mistake and only the
`hub-postgresql` job shows it.

**Reason:** the order of keys looks stable in development, on SQLite, and breaks only on the production database, in a job nobody
runs locally, so the rule has to be a habit of reading rather than a thing a test happens to catch.

## A migration's backfill is a fixed number of set-based statements, never a loop over humans

**Id:** 319da070-d55d-4e2f-a59e-2b74e94423df
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** the reviews of #1447 (2026-11-06/07, migration `20261106210000_join_subagents`): akbp measured the per-human loop and then the per-chunk fallback as full scans of `membership` and `join_link` (neither `subagents_by` nor `created_by` is indexed); vuur and spq4 named the bound
**Revisit when:** a backfill needs a value SQL cannot compute on all supported databases

The backfill of `20261106210000_join_subagents` gives every coder or reviewer membership, and every open coder or
reviewer join, its owner's language as `languages.of_interface` decides it: the interface language, else the mail language in
`notification_settings.preferences`, else `en`. It is two `UPDATE`s, one per table. Each row's value comes from correlated
subqueries on primary keys (`agent_profile.id`, `human.id`, `notification_settings.human_id`), and the mail language is read
in SQL through SQLAlchemy's JSON path (`#>>` on PostgreSQL, `JSON_EXTRACT` on SQLite and MariaDB). Each table is scanned once,
whatever the number of humans. The migration test counts the statements and compares the rows with the per-human loop.

**Reason:** a migration runs inside the deployment's transaction and holds its locks; work that grows with humans × rows
grows with the instance's history, where nobody measures it before the deploy.

**Rejected alternatives:**
- One `UPDATE` per table and human, with the language computed in Python: two statements per human, each a full scan of
  `join_link` without an index on `created_by`, O(humans × joins).
- Set-based for the interface language, then one `UPDATE` per mail language and chunk of 500 humans: fewer statements, but
  each still a full scan, O(chunks × rows).
- A temporary table of humans and languages joined once per table: the same bound, but more statements and a table to clean up.
- An index on `created_by` / `subagents_by` for the loop: it makes the loop cheaper, not bounded, and keeps an index only
  this migration needs.

## "Last delivered" lives in two pairs of columns and a card's last head in a column of its own; its fill reads the events once in Python

**Id:** 8917fab9-b6d2-46ba-ac37-0b7da7bdb587
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-y4dvapb4yte2 (the build of docs/api.md §6.2, "Last delivered"); the contract review's note nte-atjd20rkaer8 on tsk-8m07zp90vpp5 (the fill seeds each card's head); `maity_hub.delivered`, migration `20261210113135_last_delivered`, `hub/tests/test_last_delivered.py`
**Revisit when:** a backfill helper that carries a running value across rows on every supported engine exists; the events of the three kinds grow to where one ordered read of them is measured as too slow for a deploy; or the card's checkpoint becomes a table of its own rows
**See:** https://github.com/oliver-zehentleitner/maity — 3b9d5cda-fd2f-4ff2-aca5-fe3b73b3bc0a — as of 2026-12-10
**See:** persistence.md#a-migrations-backfill-is-a-fixed-number-of-set-based-statements-never-a-loop-over-humans — 319da070-d55d-4e2f-a59e-2b74e94423df — as of 2026-12-10

The contract stores the value per (instance, membership) and per membership. So `instance_attachment` and `membership`
each get `last_delivered_at` and `last_delivered_kind`. `delivered.record` writes both by key in the accepting write's
transaction, the attachment first and then the membership, the order authentication writes them (308ec265). A bridge's
call writes the membership only. A write never moves a stored value back, since two replicas' clocks may differ. The
member's value is read from its own row and never taken as a maximum over the attachments at read time: a bridge's
delivery has no attachment, and ended attachments would have to be read too.

**Known limit:** on a substitute's first touch of a card it was handed (§6.12), `cover.touch` writes
the card before `delivered.record` writes the attachment and the membership, in both the checkpoint
and the report. That is the opposite of authentication's order (membership, then cards). Both
routes hold the project lock, and a deadlock between them and a concurrent call's side effects is
run again by `db.retrying` (308ec265). The order was left as it is after the review of #2585
(maity-review-agy-004, P3), rather than moving the write. In the report, `cover.touch` stands before
six refusals: the delivery would have to be written before those refusals and rely on the rollback
to undo it. That is not a one-line move, and the case is rare.

The card's last non-null checkpoint `head` is `card.checkpoint_head`, a column of its own. The `checkpoint` JSON is not
the place: a checkpoint without a head overwrites it whole, and the card read serves it, while the contract wants the
head shown in no view.

The migration's fill does not follow 319da070's "set-based statements". It reads the unredacted `task_reported`,
`task_checkpoint` and `message` events once, in `seq` order, a batch at a time. The messages are cut first by a
`LIKE '%review_result%'` on the payload's text, and the payload's `type` decides. It computes the values in Python
and writes them in at most three executemany calls by key (membership, attachment, card), each one keyed `UPDATE`
per result row. Streaming bounds the fetch size, but the maps and parameter lists grow with the distinct members,
instances and cards. The work grows with those events, read once, and with the rows written, each found by its key.
The migration test counts the batched calls; it does not measure deploy time or peak memory. A card's seeded head is the `head` of its stored `checkpoint` where that has one: it is
the card's own last checkpoint, which no redaction or retention touched. Otherwise it is the last non-null head among
its kept checkpoint events.

**Reason:** whether a checkpoint counts depends on a running value, the card's last non-null head before it. In SQL
that is a window over a card's checkpoints that skips nulls (`LAG … IGNORE NULLS`), which SQLite and MariaDB do not
have. The head also sits on a JSON path that every engine spells differently. 319da070's concern was work that grows
with humans × rows. One ordered pass over the events and keyed writes do not grow that way.

**Rejected alternatives:**
- A set-based fill per engine (a recursive CTE, or a correlated subquery for the previous non-null head per event):
  three dialects to keep and test, and the correlated form is quadratic in a card's checkpoints.
- Seeding a card's head from the events alone: a redacted or no-longer-kept last checkpoint would leave an older head,
  and the next checkpoint with the card's current head would count as new.
- A `last_head` key inside `card.checkpoint`: it would be served with the card and lost to the next checkpoint
  without a head.
- The member's value as the maximum over its attachments at read time: a bridge's deliveries have no attachment.

The evidence is the implementer's reading (inferred): the lead asked for the build, not for these choices.

## On PostgreSQL a migration run stays one transaction and is run again after a deadlock or a lock timeout

**Id:** 3320d30f-9516-495a-8abb-11da2a93c0b0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** two of three migrate attempts of the 2026-11-08 deploy failed with `deadlock detected`;
local reproduction on PostgreSQL (`tests/test_migrate_concurrency.py`)
**Revisit when:** the hub stops serving during `maity-hub migrate`, or `/health` accepts a schema
other than the code's head

`maity-hub migrate` runs while the hub serves. On PostgreSQL the chain is one transaction, so every
lock an earlier migration took (`human` for a new foreign key, then for a new column) is held until
the last one ends. A hub transaction that holds a table the chain wants next and then reads one it
already holds closes a cycle; inside one migration that alters two tables, the same happens with
the opposite order. `migrations/env.py` sets `lock_timeout` on the migrate session (5 s), and
`db.migrate` runs the whole chain again on a deadlock (40P01) or a lock it did not get in time
(55P03): five attempts, with growing pauses, then the error, and `maity-hub migrate` says the
revision the schema stayed at.

**Reason:** a failed attempt rolls the whole chain back, so the schema is always the one the
running hub expects and the next attempt starts clean. The lock timeout keeps a waiting
`ACCESS EXCLUSIVE` request from queueing every request for that table behind it.

**Rejected alternatives:**
- One transaction per migration (`transaction_per_migration`): it shortens how long a lock is held,
  but a run that dies halfway leaves the database at an intermediate revision. `/health` answers
  503 `schema_outdated` for any revision other than the code's head, so the old pods leave service
  and the failed deploy brings no new ones: a failure that costs nothing today would become an
  outage. It also leaves the deadlock inside one migration in place.
- Taking every lock up front in a fixed order: the tables a migration needs are known only while it
  runs, and the list would have to follow every new migration.

**Known limit:** MariaDB commits per step and gets no retry here, since an attempt from the start
would redo committed DDL (see "On MariaDB a migration run commits per step").

## A project read decides the caller's role checks on the membership the route read at its start

**Id:** 5ee62252-a45b-4dd3-86fb-d494950ce096
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** the project lead's decision on #1548 (tsk-6srccd2r1h62); a PostgreSQL READ COMMITTED
probe in its review; `hub/tests/test_project_read_statements.py`. The list `GET /projects` under
the same rule: card tsk-m49x61yesmb6 (PR A of the split the lead approved, 2026-12-16);
`hub/tests/test_project_list_statements.py`
**Revisit when:** a field of the project view is to follow a membership change that commits while
the view is built, or the read moves to a transaction that locks the membership; for the list, when
`restricted.served` is read for several projects at once (today once per project with the setting)

`GET /projects/{owner}/{slug}` reads the caller's membership once, for the `project:read` check, and
the view (`routes/projects._view`) makes its role checks on that same membership: `project:admin`
for the attachment figures (`_stored`) and for a human admin's view of the restricted setting's
`members` and `cards_with_text` (`restricted.reads_members`). Under READ COMMITTED each of the three
reads used to see what had committed at its own moment, so a demotion or removal committing while
the view was built could hide the admin fields though the read itself had passed on the old role,
or a promotion show them. Now those role checks follow the membership as it stood when the route
read it: the role checks of field visibility are decided by the caller's membership as read at the
start of the request. Whether the caller is in the restricted set is not one of them:
`restricted.resolve` reads the set live, as before, for `included` and for a member in the set who
is no admin, so a change of the set that commits during the request can still change that part of
the answer. A route that builds the view without the membership (create, patch, the repository
confirm, a transfer that moves in the call, the idempotent replay) has `_view` read it once, and
both fields use that read, a missing membership included.

`GET /projects` follows the same rule for every entry. It used to resolve each listed project by
its name again and read the caller's membership twice per entry (`_reader`, for the storage
figures and for the restricted setting): 8 statements an entry for a human, 10 for an agent
instance. Now `routes/projects._memberships` reads the caller's memberships of all listed
projects in one statement, after the list itself: a human's active ones, an agent instance's
attached ones while active. Each `Membership` is built by `access.of_row`, the same function
`access.membership` ends in, so a proxy gets its go (`ProxyGo`) and a bridge its windows exactly
as on a single read; the bridge's windows are read once for the list. The storage figures of the
entries the caller administers are read once too (`_storage`: `attachments.used_by`,
`limits.project_storages`). An attached membership no longer active stays listed, as before,
with no membership: no storage figures, `included: false`. Under READ COMMITTED the role checks
of an entry now follow the membership as this one read saw it, as on the single read: a
demotion, a removal or a rename committing while the list is built used to be seen by the later
per-entry reads (a renamed project then had no membership for that answer), and is now seen by
the next request. Whether the caller is in a project's restricted set is still read live, per
project with the setting. Measured on SQLite for 1 and 5 entries: 16 and 60 statements for an
owner, 13 and 45 for a member, 16 and 56 for an agent instance before; 9, 6 and 7 after, the
same for both.

**Reason:** one read instead of three is 8 of a project read's 25 statements (25 → 17 on
PostgreSQL). The role checks then match one moment of the caller's standing: the old reads could
mix two, the read check passed on one role and the admin fields shown on the next. A role change
that commits during the request is seen by the next request, as any change committing after the
last read always was.

**Rejected alternatives:**
- Reading the membership again for each field: it keeps the old timing of each field and costs the
  two reads this saves, for a window of milliseconds in which the request has already passed on the
  old role.
- Locking the membership (`FOR SHARE`) for the read: a read route would make a demotion or removal
  wait behind it, and SQLite has no row locks to match.

## An async engine beside the sync one, driving the same `Connection` code through `run_sync`

**Id:** 66f0bcf9-cb6f-4993-81de-541d13f0c942
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Verification:** corroborated
**Source:** the owner's decision on the asyncio plan (req-hd5k9fprpxp7, 2026-11-09, card
tsk-v874y63b4z8p and its plan notes); the project lead's decision on the pool split (2026-11-10);
the project lead's decision on the loop-lag guard's reference (2026-11-11, after `hub-load` on
main 30d84d15 and 448332b9); the review of #1632 (a computation holding the GIL on an app's loop
delayed the reference as much and passed the margin) and the project lead's decision on it
(2026-11-11: the CPU time per callback and a 1000 ms backstop, the reference kept in the process),
local runs with the garbage collector's time measured per callback; the project lead's decision on
the average after the presence writes were throttled (2026-11-11, tsk-wa3aqmrj8v1b: 35 ms, the
average kept absolute) and the runs behind it;
`db.make_async_engine`, `db.retrying_async`, `events.async_transaction`, `serving.pool_shares`,
`hub/tests/test_async_engine.py`, `hub/tests/test_loop_lag.py`
**Revisit when:** a measurement asks for a native async helper instead of `run_sync`, the series'
cleanup removes sync paths the routes no longer use, the Docker base and every pinned binary wheel
support free-threaded Python, aiomysql falls behind PyMySQL's error numbers, more route families
run on the async engine (its pool's share and the loop's average lag measured again), production's
`async_pool_checked_out` reaches `async_pool_max`, a row lock held by a route makes authentications
wait on each other (every call of a process then waits for that pool), the loop-lag guard's
reference stops tracking the runner's lag (a run red with the reference's lag alone), an app loop's
longest callback nears the CPU limit on a branch that moved no route onto the loop, the hub runs on
free-threaded Python, a C extension waits on a loop's thread while holding the GIL, the owner's
loop in CI's `hub-load` runs above 30 ms on average again (then move hot families onto the loop
rather than raise the limit), or any route's p95 in `hub-load` is worse than main's
**See:** replicas.md — 4e24abd8-ab64-4844-897b-629bfa211f6d — as of 2026-11-10

A serving hub has two engines on one database. The sync engine is the one it always had: the routes
that are still `def` (in the thread pool), the background workers, migrations and the CLI. The
async engine (`db.make_async_engine`) is built from the same options (`_engine_options`: isolation,
timeouts, `options`, `application_name`, recycle, LIFO pool), with the async driver of each one
the hub ships with (`db.async_url`): psycopg 3's own async mode on PostgreSQL, aiomysql on MariaDB,
aiosqlite on SQLite. A route moved to it opens `events.async_transaction` (or `engine.begin()`) and
hands its body to `AsyncConnection.run_sync`, which runs today's sync `Connection` code on a
connection driven through SQLAlchemy's greenlet bridge. About 1,900 functions that take a
`Connection` stay as they are; the routes move family by family, each PR measured.

What the bridge has to keep:
- **The cursor events.** They hang on `async_engine.sync_engine`, where SQLAlchemy runs them:
  `write_guard` and `timing` install there (`create_app`). The statement counts of the tests
  (`tests/statements.py`) listen on the `Engine` class for the call and count the async engines on
  the test's database too, so a count includes the authentication without the test naming the
  app's async engine. The two hooks read a context variable the request sets; SQLAlchemy's
  greenlet runs in the context of the task that awaits `run_sync`, so the request's human and
  tally reach them as the thread pool's copy of the context did. `hub/tests/test_async_engine.py`
  checks both.
- **Nothing that blocks on the loop.** The body under `run_sync` runs on the event loop's thread.
  The engine's own waits await: the DNS retry's pause (`_pause_on_the_loop`), `retrying_async`'s
  pause. The steps of a rollback (a rate given back, which may write the shared counter) and those
  after a commit (blobs and files removed) run in a worker thread, shielded from a cancelled
  request. What a route's body does itself is audited when its family moves, and the loop-lag
  guard (`hub/tests/test_loop_lag.py`, CI's `hub-load` job) checks the loops while concurrent
  requests of the hot families run (below).
- **The loop-lag guard measures against an idle loop.** An app's loop fails when its worst tick
  runs more than 150 ms later than the worst tick of a bare event loop beside it (a thread of its
  own, the same 0.1 s tick, nothing else on it), when it is late by more than 35 ms on average,
  when its worst tick is more than 1000 ms late whatever the reference's (a backstop for a block
  the reference shared), or when one callback on it (a task step, a timer) spends more than 50 ms
  of the loop thread's own CPU time. The reference's lag is the machine's and the process's: CPU
  and the GIL taken by the 16 request threads and the database, the garbage collector, and also
  anything that holds the GIL on an app's loop, since the reference shares the process. A
  computation on the owner's loop that held the GIL for 750 ms made the reference 673 ms late and
  the owner's loop 674, so the margin passed it; the CPU time per callback is what catches it (750
  ms against the limit of 50). That time leaves out the garbage collector's: a full collection runs
  in whichever thread allocates when it is due, about 90 ms locally, as often on a loop as on a
  request thread. Without it the hub's longest callback was about 3 ms in local runs, on main and
  on the branch that moves authentication onto the loop (#1631) alike. Work that blocks without the
  CPU shows in the margin, the average and the backstop when it lets go of the GIL (a sleep, a
  lock); a wait that holds the GIL (a C call that blocks without releasing it) stops the reference
  too and shows only in the backstop, or in the average when it repeats: a 400 ms `usleep` through
  `ctypes.PyDLL` on the owner's loop passed locally (reference 360, owner 360, its longest callback
  3.6 ms CPU). The first guard (#1626) took a fixed 250 ms from local runs (69–129 ms) and was red
  on its first GitHub runs: on main 30d84d15 the owner's loop 269 ms and the agent's 247 ms, on
  448332b9 237 ms and 251 ms, the agent's app serving nothing during the test (`threads_busy` 0).
  Its maximum measured the runner, not the hub. In two plain local runs the reference was 75 and 78
  ms late and the apps' loops at most 16 ms more; on the runners the busy and the idle app's loop
  differed by 14–22 ms (the runs before the reference had none). The first two runner runs with the
  reference (on its branch, deb88b2b): the reference 241 and 314 ms late, the apps' loops 259 and
  251, 321 and 312 ms, at most 18 ms over it, on average 4–8 ms late. The margin of 150 ms keeps
  that noise out. Locally it fails a loop blocked once for 400 ms (366 ms against a reference of
  89); on the runner, with the reference 241 and 314 ms late, a single block shows only once its
  tick is about 390–460 ms late. The average catches a loop busy in many slices, which the margin
  does not see: blocked in random slices of 30–120 ms, an app's loop ran 35 ms late on average (the
  reference 1 ms) with its worst tick only 40 ms over the reference's. Those 35 ms were measured on
  main before presence stopped writing on every call, against the limit of 20 then, and pass
  today's `<=` 35; the evidence for the limit now is the same block on the throttled code, 55 and
  58 ms (below). A periodic block of equal slices does not show in the average: the tick takes its
  next due time from when it ran, so it falls into the gaps.
- **The average went from 20 to 35 ms when presence stopped writing on every call.** The guard's
  test is closed-loop: 16 threads × 20 rounds × 5 calls (the bell and four project reads) on the
  owner's one session, as fast as they go. With `last_seen_at` written at most once a minute
  (auth.md, `seen.SEEN_EVERY`) the owner's loop ran 24–27 ms late on average on the runner
  (three runs; main 7 the same hour), the reference 5–10. Four local PostgreSQL runs, only the
  authentication swapped, alternating:

  | | calls/s | owner's loop, average | `threads_busy` average |
  |---|---|---|---|
  | main | 53.9, 55.3 | 5, 4 ms | 3.1, 3.1 |
  | writes at most once a minute | 57.5, 56.4 | 16, 16 ms | 5.4, 5.4 |

  p50 / p95 in ms, main's two runs and then the throttled two: the bell 331/616, 324/588 → 327/490,
  339/569; members 291/539, 276/517 → 290/390, 295/405; the project 246/494, 234/490 → 251/357,
  246/354; tasks 218/510, 216/461 → 227/324, 231/346; requests 247/513, 233/454 → 247/341, 243/351.
  As means of the two runs: p95 lower on every route (the bell 602 → 529.5, −12 %; the others −25
  to −31 %), p50 up 1.7–5.5 % (the bell 327.5 → 333, members 283.5 → 292.5, the project 240 →
  248.5, tasks 217 → 229, requests 240 → 245); n=2 runs each, not significance-tested. The cause is
  the missing write, not the code around it: the same code writing on every call (`SEEN_EVERY` 0)
  is back at 4 ms. Not the row lock either: 16 sessions of the owner give main 4 ms, main without
  its human and membership writes 5. A call no longer waits for its write and commit, so more
  request threads run Python at the same time and the owner's loop waits for the GIL more often;
  its longest callback stays about 3 ms of CPU. The guard watches the loop's ticks, and the
  requests it serves gained about 4 % throughput and a lower p95 for a p50 up to 5.5 % higher, so
  the limit went up rather than the throttle back. Not further: 35 leaves 8–11 ms over the runner's
  24–27, and the block in random slices of 30–120 ms still fails it on the throttled branch (55 and
  58 ms locally, the reference 1). The average stays absolute rather than relative to the
  reference: the reference shares the GIL, so blocks that hold it move the reference too (#1632).
- **A cancellation stays a cancellation.** A statement cancelled in the driver invalidates the
  connection, and reading `conn.info` on it again inside the transaction raises
  `PendingRollbackError` in place of the `CancelledError` that must unwind the request.
  `events.async_transaction` and `transaction` unbind the dict they bound, and `write_guard`'s
  transaction events leave an invalidated connection alone. The same holds on the sync engine for
  a connection lost mid-transaction: the driver's error (503 `database_unavailable`) stays,
  where `PendingRollbackError` (a 500) took its place before.
- **SQLite's connection setup.** The pragmas and `BEGIN IMMEDIATE` hang on the async engine's sync
  engine as on the sync one, so tests and single-server hubs run the same path as a server.

**Authentication on the async engine (PR 2).** `deps._resolve` runs the authentication
transaction (`authenticate`, the second-factor gate, the runner and project confinement, a
bridge's `carry`, the pending account's confinement) through `run_sync` under `retrying_async`,
a due revocation inside that retried attempt (`events.async_transaction`), and the session's end
once, without a retry, as before. Every call thereby loses the
authentication's thread hop. One hop before the route remains for every `/api/` call: the
maintenance check in the middleware (`maintenance.window_now`, cached for a few seconds, in
`run_in_threadpool`); it is a later PR's, as is the pre-check for a large body (`_precheck`).
The audit of what that code does on the loop: statements on the authentication's own connection;
SHA-256 and HMAC over a token or a signed request (`auth.caller`); the in-process nonce window's
lock on SQLite and MariaDB (`credentials.NonceWindow`, held for a dictionary lookup and for dropping
expired nonces, oldest first from a queue in expiry order, at most 64 per call: the whole window can
expire together after a burst, and a review measured 200,000 expired nonces dropped in one call at
77 ms on the loop, so the backlog is spread over the next calls, each adding at most one; before PR
2 the window walked every live nonce on each call once it held more than 10,000, which on the loop
would have stalled the process, 20 ms per call at 200,000 live nonces); no password hash (scrypt
runs in routes only: sign-in, registration, the account's settings), no mail, no forge call and no
shared counter (`second_factor` counts a wrong code only in `verify`, a route). It writes no project
event and registers no `on_commit` step (`bridges.carry` included); a gate that completes an
enrolment writes the account's records and, on PostgreSQL, a `pg_notify`, as statements on the same
connection. It opens `engine.begin()`, not `events.transaction`, as before. On a server database the
authentication takes one of the async engine's connections (`MAITY_DB_ASYNC_POOL_SIZE`, no overflow)
for its few statements, so the `stats` line names that pool too (`async_pool_*`,
`hub/context/serving.md`).

The cost is the loop's: it does the authentication's work now, so its average lag rose from about
2 to about 4 ms in the loop-lag guard on PostgreSQL (16 threads × 20 rounds), the worst tick
staying where the machine puts it. The threads busy fell from about 14.5 to about 3 on average.
Unset, the async pool takes 8 of each process's pool share but at most half of it (the project
lead's decisions, 2026-11-11), carved out of `MAITY_DB_POOL_SIZE` as before: the default 16 gives
8 + 8, a pool of 8 gives 4 + 4, two workers on it 2 + 2 each, and the sync engine keeps the whole
overflow. A value that is set still holds up to all but one of a share. Rejected: keeping 2, PR
1's default while no call used the async engine; with 2 the guard's runs took 38–45 s against
34–39 s on main, with 8 they took 34–35 s, every call's authentication queueing on two
connections per process otherwise. Rejected too: a flat 8 whatever the pool. Every route body
still runs on the sync engine, and an operator who lowers the pool to stay under the database's
connections (the chart's README advises it, deploy/helm/check.sh renders a pool of 8 without
overflow) would have left it 1 of 8 (async 7), 4 of 12, and with two workers on 8 + 8 one pooled
connection each, where the old default gave 6 of 8.

**Reason:** the routes paid two thread hops (authentication, then the body) and competed for the
thread pool's 40 threads, held long-polls and slow reads included. The bridge removes the hops for
each route it carries without rewriting the code under it. aiomysql is built on PyMySQL, so the
error numbers `retrying`, the savepoint rule and the refusals read (1213, 1305) are the same;
aiosqlite keeps SQLite on the same code path as the servers.

**Rejected alternatives:**
- Rewriting the helpers as native async code: 1,900 functions, for a gain the bridge already
  gives; native helpers come only where a measurement asks for one.
- asyncmy for MariaDB: faster on several workloads by its own upstream benchmark (its README),
  but its own implementation, so every error number would need verifying again.
- SQLite sync-only: tests and small hubs would not run the path production runs.
- Free-threaded Python instead of asyncio: the binary wheels and the Docker base are not there,
  and several processes per pod already give CPU parallelism.
- The loop-lag guard's reference in a process of its own, so that a computation holding the GIL on
  an app's loop no longer delays it: with its own GIL it would also no longer see the request
  threads' GIL contention, the very noise the margin cancels, so that noise would no longer cancel
  out on the runner, and it would still see such a stall only from 150 ms over its own lag, which
  no run has measured. The CPU time per callback catches it from 50 ms, with the reference in the
  process.

## An `async def` runs no sync transaction on the event loop

**Id:** 09716491-b10a-4c73-bf6e-cfe0eabba8ba
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-pzex5cpkv6tx, 2026-11-15: web-e2e on #1843 (CI run 43712574171) got 503 from
`POST /api/v1/admin/reports/{id}/resolve` after `total_ms=5014`, `loop_late_max_ms=4925`; the
review of #1845 (A637: the helper the guard did not follow)
**See:** persistence.md — 66f0bcf9-cb6f-4993-81de-541d13f0c942 — as of 2026-11-15

A sync engine's transaction (`with engine.begin()` / `.connect()`, `events.transaction`,
`idempotency.run`, `retrying`) never starts on the loop's thread: an `async def` route hands it to
`run_in_threadpool`, as `routes/auth.py` does, or the route stays a plain `def`.
That holds for a call of a sync helper that opens one, too (`device_codes._require_enabled`),
and for a rate limiter's `hit`, `take`, `place` and `release`: on PostgreSQL they count in
`shared_counts`, a sync transaction with an advisory lock (`ratelimit.Limiter`, replicas.md).
`hub/tests/test_no_sync_db_on_loop.py` scans every `async def` in the package for those calls
outside a nested function, and for unawaited calls of the package's sync functions and of
methods of its objects (module-level objects, `self` and `self.<attr>`) that open one,
transitively, and names file, line and function. A limiter made with `local=True` counts in the
process and is left out. Startup and shutdown (`app.lifespan`) are exempt: no request holds the
lock then. `routes/reports.py` (`file_report`, `resolve_report`), `routes/email_sign_in.py`
(`complete_link`), `routes/device_codes.py` (`get_code`, `watch_redemption`) and the limiter
calls of `routes/auth.py` (`login`), `routes/invitations.py` (`invitation_page`,
`accept_invitation`), `routes/joins.py` (`exchange`), `routes/register_page.py`
(`register_complete`), `routes/registration.py` (`register`), `routes/runners.py` (`pair`) and
`forge_webhook.handle` broke the rule and were moved.

**Reason:** on SQLite every transaction begins IMMEDIATE, and every request's authentication
(`deps.authenticated`) is an async-engine transaction that holds the write lock across awaits. A
sync transaction on the loop waits for that lock and blocks the loop its holder needs to commit,
so it waits the whole busy timeout (5 s) and answers 503. On the server databases it costs the
loop the statement's time, which the loop-lag guard watches only for the hot families.

**Rejected alternatives:**
- A timing test of the deadlock (an async holder and a sync write on the loop): it needs the 5 s
  busy timeout per run and shows only the families it calls; the scan covers every route at no
  cost.

## An IN list over many ids is cut into chunks by one leaf module, `chunks`

**Id:** 63ffb6dc-48cb-400d-8692-5466fb7de939
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-jttknmqzghw9 (clean-up audit round 5, batch 1, finding 2, 2026-11-22): the bound written four times (`export.CHUNK`, `public_projects.BATCH`, `reports.PATHS_PER_QUERY`, `loadtest.CHUNK`), held together by "mirrored" comments; `maity_hub.chunks`
**See:** public-pages.md#whether-a-project-has-a-page-is-one-rule-over-rows-served-judges-the-row-it-is-given — 1def6e81-4be2-4e03-8bd7-4426d59407e5 — as of 2026-11-22
**Revisit when:** a read needs a bound of its own other than `CHUNK`, or an engine's limit on bound parameters falls near 500

A read that names a list of ids or paths whose length nothing bounds asks in IN lists of at most
`chunks.CHUNK` (500) values: `chunks.chunks(values)` yields them without repeats, sorted, in lists of
that size. The export, the public lists, the reporter's pages (`reports._pages_at`), the load test's
purge and `namespace.full_names` use it; `namespace.full_names` batches itself, so every list of full
names is bounded and `public_projects.full_names`, which batched it for the public lists, is gone.
`CHUNK` is read at each call, so a test lowers it once (`monkeypatch.setattr(chunks, "CHUNK", 2)`)
for every read on the path it drives.

**Reason:** `chunks` imports nothing of the hub, so every module may use it: the copies existed
because `export` imports `reports`, which imports `moderation`, which imports `public_projects`, and
each later module could not import the first one's bound. One value cannot drift apart from its
mirrors.

**Rejected alternatives:**
- Keeping a bound per module, each pointing at the shared value, so a test could lower one read's
  bound alone: the tests that lower it (`test_public_lists_cost`, `test_reports_public`) check the
  answer and the statements of a whole list, which every read on that path should cut alike.
- Moving the bound into `export` or `namespace`: both import modules that would then import them
  back.

## A revocation reads the instance's attachments once, under its project locks

**Id:** 17af5e56-276a-4ad3-b7a7-2fa53d574611
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** audit R5 batch 2, finding 3 (card tsk-eb06q8ef852k, PR #2131); review A2188 checked the lock order and the reads on PostgreSQL 16
**Revisit when:** a step between the read and its uses starts writing an attachment or a membership column the read keeps, or `revoke` stops locking its projects first

`auth.revocation.revoke` locks every project it writes in (`projects_of`,
sorted, `lock_projects`), then reads the instance's live attachments with
their memberships once (`_attached`, built on `instances.live_attachments`),
before its own UPDATE of the credential. The overlap refresh, the lead's end
(`_lead_revoked`) and `holder_stalled.revoked` all take those rows.

**Reason:** the writes between the read and its uses (the credential, its
session, the overlaps in `environment_overlap`) change no attachment and no
membership column the rows hold, so one read under the locks answers all
three. `live_attachments` keeps revoked credentials because the lead's end
runs for a credential that was revoked already, not because the read comes
after the UPDATE: it no longer does.

**Rejected alternatives:**
- One read per step, as before: four reads of the same rows in one
  transaction (`projects_of`, the refresh loop, `_lead_revoked`,
  `holder_stalled`).
- Leaving revoked credentials out of `live_attachments`, as `attached_now()`
  does: the lead's end of a credential revoked already would find nothing.

## One statement for the human, agent profile and organisation row lock; the table stays each caller's choice

**Id:** 06bcc103-ca0e-48f9-a24c-9921a3829fb0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ca78d2xnvqkr (from the audit tsk-hgnbapyw7hnh, round 3b); the lead's go on its plan and the review lead's conditions on that go, 2026-12-22; the twelve sites read on `main` at `d95e52df1`; `tests/test_principal_locks.py`; the lead's order after review round 1 of the pull request (the path rule must not be passed by a direct or an aliased import, by resolving them or by one enforced spelling), 2026-12-22; the lead's go after review round 2 for a rule on the raw text in place of the token check, 2026-12-22
**Revisit when:** a caller needs another lock mode on one of these rows, or `limits.lock_owner` and `namespace.taken` are given one mapping from id to table, or hub source needs to name the module in a comment or to call `principal_locks.table_of`
**See:** orgs.md#an-organisations-picture-locks-the-organisations-row — 7bb0ac1e-8d8e-400c-b408-ac0bbcaba9df — as of 2026-12-22
**See:** reports.md#a-profile-writer-takes-the-owners-row-before-it-reads-the-hold — d4ba888f-22ba-4a5c-b262-13dab0dedff8 — as of 2026-12-22
**See:** persistence.md#dbensure_row-refuses-an-empty-key-the-mariadb-path-rule-counts-a-bare-ensure_row-but-not-_ensure_row — c7129728-8b78-4028-a13e-8b2b86f33520 — as of 2026-12-22
**See:** https://github.com/oliver-zehentleitner/maity — 273d7464-1bcc-42f3-ae9d-435ffa21d002 — as of 2026-12-22

`SELECT id FROM human|agent_profile|org WHERE id = :id FOR UPDATE`, with the result unused, was
written inline in twelve places. It is now one statement in `principal_locks.py`, a module that
imports only SQLAlchemy and the tables, with three entry points:

- `lock_principal(conn, id)`: the table by the id's prefix, `org-` an organisation, `agt-` an agent
  profile, anything else a human. Only the callers of the former `avatars.lock_owner`, which had
  exactly this mapping, use it: a picture's change, a motif, the public profile switch, and
  moderation's hide and reset of a profile.
- `lock_human(conn, id)`: always `human`, for the callers that locked `human` whatever the id.
- `lock_row(conn, table, id)`: the table given, for a caller with a mapping of its own.
  `limits.lock_owner` keeps `hum-` a human and everything else an organisation; `namespace.taken`
  keeps `org-` an organisation and everything else a human; the soul write (`memory.write_soul`)
  locks `agent_profile` whatever its id looks like.

`must_exist=True` ends the statement in `.one()`, as the two callers that raised on a missing human
did (a single-use link, a cross-project chat's creation); every other caller ignores a missing row.
Each call stands where the inline statement stood, so no lock order moved. `avatars.lock_owner` and
`cross_chats.lock_owner` are gone; `limits.lock_owner`, `records.lock_human` and `lock_humans`,
`single_use.lock_human` and `briefing_firewall.lock_humans` stay as callers of the module, since
tests patch them and other entries name them.

`chat_access._lock` is not one of them and keeps its own statement: it locks the human row
`FOR NO KEY UPDATE` (`key_share=True`), so that two humans naming each other do not deadlock on
PostgreSQL. Nor are the statements that read the locked row or add a condition to the id.

The MariaDB-on-PR path rule (`LOCK_CALL` in `tools/test_mariadb_pr_workflow.py`) counts a call to
`principal_locks.lock_principal(`, `.lock_human(` or `.lock_row(` as a lock, so the nine modules
whose only `.with_for_update(` moved into the module stay in the run; the module itself, the three
callers of the former `avatars.lock_owner` and the new test file joined the workflow's list.

Hub source reaches a helper only as `principal_locks.<helper>(`, with the module under its own
name. The path rule is a search of the source text, so a module that wrote
`from maity_hub.principal_locks import lock_human` or `from maity_hub import principal_locks as pl`
would take the lock and stay out of the list with the rule still green. The same tools test
(`spelling_problems`) therefore holds the module's name to a rule on the source text, the text the
path rule itself searches, with no tokenizer and no parser: in a hub source file (the migrations
and the module itself aside) the characters `principal_locks` may stand only as a plain name in
the list of `from maity_hub import …` and in a call written `principal_locks.lock_principal(`,
`.lock_human(` or `.lock_row(`. Every other place is refused, whatever it is to Python: a direct,
aliased, dotted or relative import, the module assigned or passed on, a helper taken without a
call, `principal_locks.table_of` (no hub module uses it), a string, and a comment or a docstring.
A line that names the module only after Unicode normalisation (NFKC, which Python applies to
identifiers) is refused too, and so is a file that declares an encoding other than UTF-8 or is not
UTF-8, since Python would then run other text than the test reads.

The cost accepted: a comment or a docstring in hub source cannot name the module. It says "the row
lock module", or names the helper's caller. None did when the rule came (the 31 lines that held
the name in 14 files were import lines and calls), so no source file changed for it.

It does not see a name put together from parts, at run time (`"principal_" + "locks"`, a computed
key into `globals()` or `sys.modules`) or by the compiler (two string literals side by side, an
escape inside a string); a module's own wrapper stays allowed, its callers not counted, as above.

**Reason:** a lock moderation depends on lived in the picture module, and the copies ended three
ways (`.one()`, `.first()`, no fetch), which read as differences in behaviour where only two sites
differ. The table is not folded into one mapping because the copies did not agree on it: a single
prefix dispatch would lock another table than today at `limits.lock_owner` and `namespace.taken`
for an id outside their expected kinds, and "no such id arrives there" was not accepted as proof
that nothing changes.

**Rejected alternatives:**
- **One `lock_principal` at every site, as the card proposed:** at the human-only sites and at the
  two with their own mapping it would change which table is locked for an id of another kind.
- **The statement in `write_guard.py`, next to the account lock:** that module is the
  `account_lock`'s, and says why that lock is deliberately not the human row.
- **Leaving the MariaDB path rule as it was:** the nine modules that now lock only through the
  module would have dropped out of the MariaDB run on a pull request while still taking the lock.
- **Counting every `lock_human(` or `lock_owner(` call, whichever module's:** callers of
  `records.lock_human` were not in the list before either; the rule counts the module that takes
  the lock, as it does for `ensure_row`.
- **Resolving direct and aliased imports in the path rule itself, instead of one spelling:** the
  rule would need a name resolution per file for this one module while its other patterns stay a
  text search, and a bare `lock_human(` would then have to be told apart from a call to
  `records.lock_human` or `single_use.lock_human` imported by name. One spelling keeps the rule a
  search, and a reader finds every caller with the same search.
- **Checking the spelling on the syntax tree (`ast`):** the first form of the check. The tool tests
  run on Python 3.11 and the hub is written for 3.12, so `ast.parse` raised on the first
  `def f[T](…)` and the check failed in CI for a reason that had nothing to do with a lock.
- **Checking the spelling on the tokens (`tokenize`):** the second form. Python 3.11 and 3.12 cut
  an f-string into tokens differently, so the check had to work out, in some hundreds of lines,
  where the other interpreter would end each f-string. Review found two sources it got wrong (a
  backslash before a brace, a comment inside the braces): on 3.11 the rest of such a file reads as
  one string literal, and an import inside it was not seen. A look-alike of the name inside an
  f-string's braces was not seen either. Both came from reading the source as code with another
  interpreter than the one that runs it; the text rule reads no code, and pays for it with the
  comments above.
