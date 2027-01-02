# Testing

## Test matrix: full check on SQLite, the suite again on PostgreSQL 17 and MariaDB 11.4, a subset on MariaDB 11.8

**Id:** c7d0850a-a677-4f0f-a209-e64da3b0fe8f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's brief for the hub skeleton, 2026-10-21 (SQLite, PostgreSQL and MariaDB in CI); implementation session, 2026-10-21 (job split, versions, shared-database fixture); card tsk-5cah3a82dv63 (the subset on MariaDB 11.8, #2022)
**Revisit when:** a user reports a difference between MySQL and MariaDB, or a query relies on behaviour the two engines implement differently
**See:** https://github.com/oliver-zehentleitner/maity — 3dacd29b-bd09-4757-80bb-7f3cfbd9af91 — as of 2026-10-21
**See:** persistence.md#a-name-mysql-or-mariadb-reserve-is-quoted-with-quotetrue-not-renamed — e70b5933-72f5-4951-b024-b92fe22dc521 — as of 2026-11-20

CI runs `make check` (black, ruff, mypy strict, pytest) on SQLite with
an editable install, pytest alone against a PostgreSQL 17 and a MariaDB
11.4 service container, pytest against the built wheel installed
non-editable on Python 3.13 with the source tree removed, and a job that
builds the image and migrates with it. The suite picks the database from
`MAITY_TEST_DATABASE_URL`; without it every test gets its own SQLite
file. On a server database the fixture downgrades to the empty schema
before and after each test instead of creating a database per test. Since 2026-10-28 a test that needs the schema keeps it from the test before
(rows deleted), and each parallel worker has its own database: see the entry on
the parallel suite below.

Which engines run in CI — SQLite, PostgreSQL and MariaDB — came from
the coordinator's brief; the job split, the versions and the fixture were
decided in the implementation session.

Since 2026-11-20 `hub-mariadb` also runs a subset on MariaDB 11.8 LTS: the
migrations, the schema checks and the notification tests. 11.7 reserved
`vector`, a column name of the hub, and 11.4 alone could not show it (the
entry on reserved names in `persistence.md`). The full suite stays on 11.4.

**Reason:** lint and types do not depend on the database, so they run
once; the tests are what differs per engine. An editable install tests
the source tree, not what ships: a file the wheel leaves out (a migration,
`help.md`) or a broken image would pass, so the wheel and the image have
jobs of their own; the wheel job also backs "Python 3.12 or newer". PostgreSQL 17 is the
production engine. MariaDB represents the MySQL family because the brief
names it; that this is enough rests on the hub using only `op.*`
migrations and portable Core queries, where the two engines behave
alike. Downgrading to the empty schema
needs nothing beyond the one database a CI service or a developer's
container already provides, and doubles as the test that every
migration downgrades.

**Rejected alternatives:**
- A fourth job on MySQL 8 — the closest match to "MySQL supported", but
  another service container on every push for a difference the portable
  subset does not reach; added when the revisit condition fires.
- One job with all three databases as services and a loop — fewer jobs,
  but one engine's failure hides the others' results and every run pays
  for all three containers.
- A fresh database per test (`CREATE DATABASE`) — the cleanest isolation,
  but it needs administrative rights on the test server and is slow on
  MariaDB.

## Races are tested on two real connections, on PostgreSQL and MariaDB only

**Id:** 0326b02f-c73b-44c5-88dd-98fe9fd19710
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-25 (the limit expiry's race test)
**Revisit when:** the hub runs on a database whose isolation differs from both again, or SQLite gets concurrent writers

`tests/concurrency.py` opens two connections, each in its own transaction,
and runs their steps in a fixed order; a step that must wait for the other
runs in a thread, and the test asserts it is still blocked before releasing
it. The helpers skip on SQLite, so these tests run in CI's PostgreSQL and
MariaDB jobs.

**Reason:** a compare-and-set or a lock is only shown to work by a second
writer that reads, waits or loses at the right moment. SQLite serialises all
writers, so the same test there would pass without proving anything. Both
server databases run under READ COMMITTED (`db.make_engine` sets it), but
they lock rows and resolve a conditional UPDATE each in their own way, which
is what such a race exercises.

**Rejected alternatives:**
- Simulate the second writer by changing the row between two calls on one
  connection: it shows the comparison, never the waiting on a lock.
- Run the race on SQLite as well: a green result there means nothing.

## A deadlock test lets the held side go once the other holds its first lock, not after a timed wait

**Id:** dc82b42f-215b-43d4-a456-7bbad411f251
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** inferred
**Source:** card tsk-rzrhrjt0c7rj, from PR CI of #2311 (run 46551664855, PostgreSQL shard 1), where `test_a_rename_and_a_new_profiles_placement_of_one_handle_deadlock_and_one_wins` failed with no retry logged; the test came with #2132 (tsk-gt0htv1xp3p9)
**See:** testing.md#races-are-tested-on-two-real-connections-on-postgresql-and-mariadb-only — 0326b02f-c73b-44c5-88dd-98fe9fd19710 — as of 2026-12-01
**See:** placements.md#a-new-profiles-placement-reads-its-handle-under-the-handles-lock-after-the-projects — af889d2e-167b-449a-87d2-83f31f04eb51 — as of 2026-12-01
**Revisit when:** the placement stops taking `events.lock_project` before the handle's lock, the rename's events stop locking the project through `events.lock_project`, or `tests/concurrency.py` gains a helper that waits for a lock wait in the database

The rename-against-placement test holds the rename after its handle lock
(a wrapper on `handles.announce`) and lets it go only once the placement's
`events.lock_project` has returned, seen through a wrapper the test puts on
that function. That wrapper counts only a lock taken on another connection
than the held rename's, before `go`; and a hold whose ten-second wait
expires raises before the rename's own `announce` runs, so a rename that was
never let go cannot take the project's lock and pass for the placement (the
shared `paused` would run it on after the timeout). Both sides then hold
their first lock before either reaches for the second, so the database must
find the cycle, and the test keeps asserting that a retry was logged.

**Reason:** before, the rename was let go once `waiting` saw the placement
still running after 0.5 s. That also holds for a placement slowed down
before it locks the project at all; the rename's events then take the
project's lock first, the rename commits, the placement is refused `taken`,
and no deadlock comes. That is the reading of the failure on #2311 (a valid
outcome, `retries == []`, after `waiting` had passed), inferred from the
code; the run itself shows only the empty retry list. The seam is a function
both the fixed and the unfixed placement call, so without the placement's
handle lock the test still fails: the placement does not wait, and either
`waiting` or the retry assertion, which comes before the outcome checks,
catches it.

**Rejected alternatives:**
- Check only the invariant (one wins, the other `taken`) and assert the
  retry only when the deadlock happened: the outcome alone does not tell a
  placement that serialised behind the rename from one that deadlocked, so
  the test would no longer show the cycle that #2132 guards.
- Poll the database for a lock wait (`pg_locks`, `INNODB_TRX`): exact, but
  dialect-specific SQL in one test, and a server-wide view on MariaDB, where
  parallel workers' databases share it.
- A longer `BLOCKED_FOR`: makes the miss rarer, never impossible.

## The suite runs in parallel, one database per worker, and the wheel job runs a marked subset

**Id:** 081792e2-758e-4202-84f7-c2957459665e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ta0xcr6s4qwg (the coordinator's proposal after hub jobs took 60 to 90 minutes, 2026-10-27); implementation session, 2026-10-28 (local before/after measurement)
**Revisit when:** a test needs state shared between workers, or the CI runners change their core count
**See:** testing.md#test-matrix-full-check-on-sqlite-the-suite-again-on-postgresql-17-and-mariadb-114-a-subset-on-mariadb-118 — c7d0850a-a677-4f0f-a209-e64da3b0fe8f — as of 2026-10-28

`make test` runs pytest with `-n auto` (pytest-xdist). On SQLite each test
still gets its own file, but a migrated one is copied from a template that
each process migrates once, instead of replaying every revision per test, and
the teardown no longer downgrades a file that goes away with the test. On
PostgreSQL and MariaDB each worker gets a database of its own next to the
configured one (`<name>_gw0`, …), created through
`MAITY_TEST_ADMIN_DATABASE_URL` (MariaDB: root, which also grants the test
user). Inside it a test that needs the schema (`migrated`, `client`) finds it
at head from the test before and only has its rows deleted (`TRUNCATE`); a
test that needs no schema gets it downgraded, and the session leaves the
database empty. Every such downgrade deletes the rows first: the test before
leaves its rows at head, some of them a migration refuses to downgrade (a
project an organisation owns, 0089), and which test ran before is up to the
workers. The
hub-wheel job runs only the tests marked `wheel` (package data, the entry
point, the migrations the wheel carries); the whole suite already runs in
hub-sqlite.

**Reason:** the hub jobs took 60 to 90 minutes and every hub merge waits for
them. Most of a test's time was spent migrating and downgrading through every
revision, on every engine: on PostgreSQL a subset took 112 s with a downgrade
and a migration per test and 75 s with the schema kept. The wheel job's value is that the installed package works, not a
second run of the suite. No test was removed: every test still runs at least
once per engine.

**Rejected alternatives:**
- Run the whole suite again in hub-wheel — the same tests on the same engine
  for 60 to 87 minutes, to prove what a handful of tests prove.
- Parallel workers on one shared server database — the fixture downgrades
  the schema, so one worker would drop another's tables.
- A template database per engine (`CREATE DATABASE … TEMPLATE` on PostgreSQL)
  to skip migrating on the servers too — not tried: it differs per engine and
  could only be checked in CI; the parallel workers come first.

## A cleanup held by a leaked connection fails one test and ends the holder, instead of hanging

**Id:** 210f3def-e846-4f72-ad22-2ad911ec3bf2
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** inferred
**Source:** card tsk-xz3bxa5cwv4v; hub-postgresql run 41477804762 cancelled after hours at 99 %; review on #1256 (reproduction with `pg_stat_activity` and `pg_blocking_pids`); faulthandler stacks of the diagnosis run on #1255 (job 125615090292), 2026-11-03; `hub/tests/test_test_database.py`; review on #1264 (the first holder lookup ended any session with a table lock in the database), 2026-11-03; review on #1289 (a lock on an owned sequence alone was no longer found; the tables were looked up only in `current_schema()`), 2026-11-03
**Revisit when:** the test database stops being the suite's alone (hub/README.md), the per-worker databases go, or the cleanup stops using `TRUNCATE`
**See:** testing.md#the-suite-runs-in-parallel-one-database-per-worker-and-the-wheel-job-runs-a-marked-subset — 081792e2-758e-4202-84f7-c2957459665e — as of 2026-11-03

A test connection is closed by its test (`with engine.connect() as conn:`, or `close()` in a
`finally`). On PostgreSQL a connection left open stays *idle in transaction* and keeps its locks,
and the `TRUNCATE` that empties a worker's database before the next test waited for them without
end: the hub-postgresql job hung at 99 % until GitHub cancelled it (a test in `test_swarm.py`
passed `migrated.connect()` as an argument). `_empty_the_tables` therefore sets `lock_timeout`
(`TRUNCATE_LOCK_TIMEOUT`, 60 s) for the `TRUNCATE`; when it runs out, it names the sessions that
hold a lock on one of the tables it empties or on a sequence those tables own (`serial` or
identity, through `pg_depend`: `RESTART IDENTITY` locks them too, and a session that only drew a
number holds the `TRUNCATE` up; the tables resolved as the unqualified `TRUNCATE` resolves them,
quoted and through `search_path`, not only in `current_schema()`), with state and last statement from `pg_stat_activity`, ends them
with `pg_terminate_backend` and fails that one test with `LeakedConnection`. When it finds none,
the message says so instead of claiming an end, since the next cleanup may wait again (unless that
session ends first). Only client
sessions of the suite's own role in this database count; one that cannot be ended is named with
the reason, and the others are still ended. The next
test's cleanup goes through.

**Reason:** a hang shows nothing: no failing test, no message, only a cancelled job hours later.
Failing one test with the leaked statement in the message points at the test that leaked it.
Ending a holder is safe because the test database is the suite's alone (hub/README.md) and only
the sessions that hold the `TRUNCATE` up are ended: a lock on another table, a session of another
database or role, and the server's own background processes are left alone. A per-worker
database alone did not make it safe: without `-n` the configured database is used directly, and
the first lookup (any session with any table lock there) would have ended whatever else ran in it.

**Rejected alternatives:**
- Only a time limit on the CI job (`timeout-minutes`): a hang still costs the whole limit and
  ends without a stack or a failing test.
- `lock_timeout` alone, as first built on #1256: the cleanup no longer hangs, but the leaked
  connection stays, so every later test of that worker fails again after 60 s, and a worker with
  many tests left runs into the job's limit anyway; the error names neither the lock nor its
  holder.
- `idle_in_transaction_session_timeout` on the test engine: it would end a leaked connection
  without naming the test or failing it; whether a shorter timeout would also cut legitimate
  long transactions in tests was not examined.

Which reasons are confirmed and which inferred: the hang, its cause and the second alternative's
weakness are confirmed (reproduced in review, stacks from CI, counter-checks in
`test_test_database.py`); the weighing of the first and third alternatives is the author's
reasoning, not measured.

## `NOT_ROUTED` lists one entry per line, sorted, its reason on the line

**Id:** 3b8a32d7-5bde-4c3a-abcb-49bd22750c7f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-6jwjdwftq6cm (option 1, the lead's go, 2026-11-04); implementation session, 2026-11-04 (merge reproduction in scratch repositories)
**Revisit when:** `NOT_ROUTED` moves out of `hub/tests/test_contract_routes.py`, or the contract index is checked another way

`NOT_ROUTED` in `hub/tests/test_contract_routes.py` holds one `(method, path)` per line, sorted
by method and then path, each with its reason as a comment on the same line (the card that brings
the route, where there is one). An entry is added at its sorted place and removed with its line.
The set is the same as before the change; the test's behaviour is unchanged.

**Reason:** every card that adds a contract route without a route yet, or the route for one,
changes this set, and several run at once. With entries grouped under shared comments and new
ones added at the end, two such pull requests changed the same lines and conflicted: reproduced
by two branches each adding one entry to the old form (conflict) and the same two entries to
the new form (clean merge). Two pull requests still conflict when they change neighbouring
lines (reproduced as well); sorting only makes that rare.

**Rejected alternatives:**
- Keep the grouped form — every parallel entry conflicts at the end of the set.
- Move the entries to a data file next to the test — the same conflicts in another file, and the
  reasons leave the code that checks them.

## Pytest keeps a test's temporary directory only when the test failed

**Id:** a986378a-5387-4cc0-88ef-88e8b7cd1bb3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-eyw44pwjx03d; CI run 41875042289, job hub-sqlite 126732121254, 2026-11-04
**Verification:** corroborated — that job's log, the measurement step after `make check`
**Revisit when:** the suite stops copying a database file into `tmp_path`, or pytest changes what `failed` retains
**See:** testing.md#the-suite-runs-in-parallel-one-database-per-worker-and-the-wheel-job-runs-a-marked-subset — 081792e2-758e-4202-84f7-c2957459665e — as of 2026-11-04

`hub/pyproject.toml` sets `tmp_path_retention_policy = "failed"` (pytest 9.1.1; the
option exists since pytest 7.3, whose default is `all`). A passing test's
`tmp_path` is removed, and a green session removes its basetemp. The directory
stays only when the test itself fails. A failure in fixture setup or teardown,
such as copying the template, loses it. `-o tmp_path_retention_policy=all`
keeps everything for local debugging.

A green `hub-sqlite` run on a GitHub-hosted runner left the copies in place.
Counting rule, from that job's own log after `make check`: `du -sh` of
`/tmp/pytest-of-runner`; `find` of `hub.db` under it, and the same find limited
to a `template` path; `ls -lh` of one template file; `df -h /tmp`. Job
126732121254 (run 41875042289, 4 xdist workers, 5732 passed and 107 skipped)
reported the directory at 6.4G, 4642 `hub.db` files of which 4 are the workers'
templates and the rest copies of that 1.4M file (`du -ch` of every `hub.db` was
6.3G). The runner disk was 145G with 81G free afterwards. The `hub-sqlite` job
still prints `du -sh /tmp/pytest-of-*` after the suite (the command tolerates
no match) so that size stays visible.

**Reason:** `failed` drops the passing tests' copies, about 6.4G on that run,
and keeps the directory only when the test itself fails. A failure in fixture
setup or teardown, such as copying the template, loses it. The earlier
`OSError: [Errno 122] Disk quota exceeded` while copying the template, and the
following `sqlite3.OperationalError: disk I/O error`, on pull requests #1324
(run 41819769733 attempt 1, job hub-sqlite 126539773241) and #1320
(run 41839052855 attempt 1, job hub-sqlite 126605831245) were not reproduced on this run.
The measurement does not show that those failures were this retention, and this
decision does not claim to fix them.

**Rejected alternative:** `tmp_path_retention_policy = "none"`. A red run then has no
directory left to debug from.

**Rejected alternative:** leave the default `all` and delete `/tmp/pytest-of-*`
from the workflow only. The copies still exist for the whole suite, which is
the disk the measurement found, and a local run keeps them too.

## `test_public_why` starts no public-pages worker: the renders it reads come from the app's start and from `touch`

**Id:** 2be5f10f-49f7-4dae-80c4-bf72205aa584
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-tb5a42f4r5dj, pull request #1453 (b2ec5b31) and its review; the fixture comment in `hub/tests/test_public_why.py` (`world`)
**Revisit when:** a test of that file needs the worker's own re-render, or `public_pages.configure` also reaches a running worker

The `world` fixture patches `public_pages.Worker.start` to a no-op. A worker
renders with the settings its app started with, and these tests change them
through `public_pages.configure` alone; a worker's start-up render, late on a
loaded runner, wrote the Why page back as the old settings showed it, and the
test read that page (flaky, reproduced in #1453).

**Reason:** what the tests check is the page as the current settings render it,
and that render comes from the app's start and from `touch`; the worker adds
only a second, late writer with stale settings.

**Rejected alternatives:**
- Updating `Worker.hub` after `configure`: a test-only path into the worker's
  state, and still a race with a render already under way.
- Waiting for the worker before reading: the late render can start after the wait.
- Marking the test `xfail`, or retrying it: both hide a real failure; the card
  ruled them out.

## GET answers are checked against hand-listed contract keys, each anchored to a line of docs/api.md

**Id:** 4e114a53-b5e1-417d-a29d-62af96440a74
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe of 2026-11-08 (round jfx-x83wyff3vxm0, adopted by the maintainer as req-7y4mfywt9cmn); card tsk-x4c4v639trrv and its plan note, approved by the lead, 2026-11-08; `hub/tests/test_contract_shapes.py`
**Revisit when:** docs/api.md gives every answer's shape in one machine-readable form, or `PENDING` is empty and the hub gains response models

`hub/tests/test_contract_shapes.py` holds, per GET route, the top-level keys the contract
names for its answer, and an anchor: a line of docs/api.md after which, before the next
heading, each key must be named. A real answer from the test client on a fresh project must
carry every listed key. Every GET route under `/api/v1/` is in `SHAPES`, in `PENDING` (one per
line, sorted) or in `OUTSIDE` with its reason (`/openapi.json`); a new route in none of them, an
entry that is no route, and an entry in two fail. The routes come from the app's router, its
included routers and their prefixes walked, not from the OpenAPI document, so a route left
out of the schema (`include_in_schema=False`) counts too.
A key the contract names and the hub does not send yet goes into `KNOWN_GAPS` with the card
that adds it; the test fails once the hub sends it, so the entry leaves with that card.

Only missing keys fail. Keys the hub sends beyond the contract, nested shapes, types and
values are not checked. The anchor check runs one way: a listed key must be named in the
contract, but a key the contract names that the list leaves out is not found by the test; the
list is kept whole by hand, from the anchor's whole section (in #1499's review the project's
list first lacked `public_page` and `public_about`, which §6.1 names below its example).

**Reason:**
- `GET …/roles` answered `custom` only, while the contract promised `builtin` too, and no
  test noticed. A test per route that compares the keys catches that kind of gap.
- docs/api.md gives shapes as JSON examples, as braces in a sentence and as tables. A parser
  would have to guess which of these is the answer of which route. A hand-kept list with an
  anchor that must still be in the contract, and keys that must be named after it, fails when
  the contract drops or renames a listed key.
- `web/tools/hub-shapes.json` records the hub's own answers for the dashboard's fixtures. It
  says what the hub sends, not what the contract promises, so it cannot find this gap.

**Rejected alternatives:**
- Parsing the shapes out of docs/api.md: three forms, and no marker of which route an
  example belongs to.
- Comparing key sets for equality: the contract does not list every key the hub sends (the
  account deletion on `GET /me` is named in a table elsewhere), so equality would fail on
  documentation gaps of the other direction first; that direction is a later step.
- Fixing the roles gap in the same change: it is product work (descriptions, guides per
  §6.28, scopes) with its own card.

## The conftest resets every limiter it finds in the hub's modules, not a hand-kept list

**Id:** 4debb183-43cc-4ae5-8730-d2b4e8e03fc5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-knmx8yw3s1xa (the flake on #1717 and #1723, CI run 43405647189) and its reproduction; implementation session, 2026-11-13; `process_limiters` in `hub/tests/conftest.py`
**Revisit when:** a limiter is held deeper than one attribute below a module, or the in-process limiters move into a registry of the hub's own

Between tests, `_fresh_process_state` resets every `Limiter` that a module
of `maity_hub` holds as an attribute, or one attribute further down (a
`RequestLimits` of three). On SQLite and MariaDB the limiters count in the
test process, and the suite comes from one source address and a few fixed
addresses: the hand-kept list had missed 24 of the 44, among them the
sign-in link's pair limit (3 per 15 minutes), so a fourth link for
`ada@example.com` on one worker was answered `202` with no mail, and a test
that waited for the mail failed now and then (reproduced in one process:
red on main, green with the reset).

**Reason:** a limiter added later is reset without anyone remembering a line
for it, which is the very gap that caused the flake; the search costs about
2 ms per test.

**Rejected alternatives:**
- Adding the missing limiters to the explicit list (the first plan for
  the card): fixes today's 24, and the next new limiter leaks again.
- A fresh limiter per test file, as `test_email_sign_in.py` swaps in: the
  leak is between files, so every file that reaches a limit would need it.
- A registry of every limiter in `ratelimit`: a change to the hub for the
  tests' sake, where a search from the tests finds the same set.

## A cost test counts only the statements of its own call, marked by a context variable

**Id:** 6063bcb5-a218-452d-9b8d-b7a9faeca1b0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-dbnh1nhcjrc4 (main's hub-postgresql red with `(51, 53)` on 5abda036); approach agreed by the lead (seq 135104) and the review lead (a4xv, seq 135111); `hub/tests/statements.py`, `hub/tests/test_statements.py`
**Revisit when:** the app hands database work to a thread it starts itself (`threading.Thread`) and that work is part of a request's cost, or a test client stops running a request in the sending thread's context

The tests that say a call costs the same statements for more rows count with
`tests/statements.py`. Its listener hangs on the engines as before, but counts a
statement only while a context variable holds the marker the counting block set.
The test thread sets it; a test client's request runs in a copy of that context
(the portal's task), and so does every thread or task the request hands work to:
FastAPI's threadpool for a sync route, `run_in_threadpool`, `anyio.to_thread`,
`asyncio.create_task`, the async engine's greenlet. The app's background workers
run on threads started before the block, without the marker, so a tick of theirs
during the call is no longer counted. `test_notifications`, `test_requests` and
`test_view_batching` had copies that listened on the whole engine; they use the
helper now, on the sync engine only (`async_engines=False`), as before.
`test_statements` holds the rule: a call through a sync route and through both
thread hand-offs counts exactly, a worker thread sending during it counts nothing,
and an app request counts more than zero.

**Reason:** the background workers wake every 30 or 60 seconds and write their
claim rows (`worker_run`) and read; one landing in a measured call added two
statements to one of the two counts (reproduced by making the workers tick every
0.2 s: the tests failed every run, with the marker they pass). Counting what the
call itself sends keeps the test exact, so a statement per row the route adds still
fails it (checked with a read injected per 50 requests: 4 of 4 tests red).

**Rejected alternatives:**
- Stopping the workers in these tests: a fixture per test that must know every
  worker, and a new worker would bring the flake back.
- Counting by thread id: the request's statements run in the threadpool's
  threads, not the test's, so it counts nothing of the route (the self-test fails
  with it: on SQLite 2 counted instead of 8).
- Tolerating a few statements, or retrying: hides a real extra statement.
- Counting per connection (`conn.info`): a request may open several connections,
  from the pool, which a worker uses too; the connection does not say whose
  call it serves.

A thread started with `threading.Thread` begins with an empty context: a test that
starts its own threads in the call hands each `contextvars.copy_context().run`
(`test_load.held_statements`). The app starts such threads only for background
reads that are by design no request's cost (the maintenance frame).

## Every list route has a 3-versus-30 statement test, claimed by `@flat_rows` and found by a guard

**Id:** 8f5ec285-3aa8-452a-9321-2fe2fa9f8269
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-xdn21ph67js9 (item 15 of the list in `context/performance.md`, the lead's go of 2026-11-18: a statement-count test per list route, 3 rows against 30 in the style of `test_view_batching`, a guard that fails a list route without one, a route that grows becoming its own card); implementation session, 2026-11-20 (how the routes and the claims are found); the review of #2039 (2026-11-20: lists under a key other than `items`, an enrollment list measured with empty rows); `hub/tests/list_rows.py`, `hub/tests/test_list_rows.py`
**Revisit when:** the hub gains response models (a list could then be known from its type), or the `GROWING` list is empty and could become a hard rule with no exceptions
**See:** https://github.com/oliver-zehentleitner/maity — f81ab39d-1f35-40e2-bf25-aea0fa6fb102 — as of 2026-11-20
**See:** testing.md#get-answers-are-checked-against-hand-listed-contract-keys-each-anchored-to-a-line-of-docsapimd — 4e114a53-b5e1-417d-a29d-62af96440a74 — as of 2026-11-20

A test claims the list routes it measures with `@flat_rows("/path/{}")` (`tests/list_rows.py`).
The guard, `tests/test_list_rows.py`, reads those decorators from the source of every
`tests/test_*.py` and takes the GET routes under `/api/v1/` from the app's router, walked as
`test_contract_shapes` walks it. Every route is claimed by a test, or is in `NOT_LISTS` (no
list), `ITEMS_INSIDE` (its code names `items` in a part, with the reason) or `CATALOGS` (a list
from the hub's own code, no rows); a route in none, an entry that is no route, and an entry in
two fail. A list is a list of rows under any top-level key, not only `items` (`/me`'s
`projects`, the jour fixe's `series`): its test counts the rows under that key (`rows=`). Each
`NOT_LISTS` entry says what the route answers. To find a list put into `NOT_LISTS` by mistake,
the guard does two things. It looks for `"items"` in the route's function and in the hub
functions it calls, four calls deep by the names they call; a `NOT_LISTS` route that names it
fails. And it reads every `NOT_LISTS` route as a small project's owner and as its agent: an
answer with a list at the top under a key `LIST_KEYS` does not name for that route fails.
`LIST_KEYS` names the lists that are bounded by something other than a table's rows (a
catalog, one object's own parts, a setting). The new tests measure with `same_for_3_and_30`: one call
first (so a first read's one-time write is not row cost), then 3 rows and 27 more, the list
showing exactly 27 more rows, the statements on the sync engine the same both times. SQLite's
`PRAGMA query_only`, which `db.read_transaction` switches on a pooled connection whose last use
was a write, is not counted: which connection the pool hands out decides it, not the rows
(seen with a minute between the two counts). Since 2026-12-07 (tsk-nx6k6yph7ep3) that rule is
`tests/statements.counts`, and every counter of the cost tests (`count_statements`,
`count_executions`, the load tests' counts) applies it, not only this one. Only
`test_server_timing` counts a `PRAGMA` (`pragmas=True`): it compares with the hub's own count in
`Server-Timing`, which sees the same `PRAGMA`, so nothing there depends on the pool. A seed must reach the code that runs per row:
an enrollment with an empty `attach` reads no project names, so that test attaches one. And
its first 3 rows must already hold every kind the 30 hold: a view reads each kind once, so a
kind that comes only with the 27 adds a statement that is no row cost. The overview's reports
picked their reporter (the owner or one of three agents) by a counter shared by the file's
tests, so whether the 3 held the human depended on the tests before it: it counted 11
against 12 on PostgreSQL in CI, and recording the statements on PostgreSQL showed the extra one
reading the reporting humans; a 13 against 14 on SQLite once under load was most likely the
same. The counter now starts
again in every test, and the reporters follow the test's own rows. The
older tests that already measured a list (`test_view_batching`, the requests, the bell, the
chat lists, the memory, the admin's users) only gained the decorator and keep their own
numbers (2 against 8 chats, 5 against 30 requests, 3 against 20 entries).

A route whose cost grows today is in `GROWING` with what it reads per row; its test asserts
that the cost grows, so the entry fails and leaves once the fix lands. 25 of the 59 list
routes grew when the guard came (2026-11-20; 21 first, on SQLite and PostgreSQL, four more
after the review, on SQLite), plus `…/jour-fixe/rounds` for two readers of an owner circle
(27 `GROWING` entries); each is to become a card of its own, and none was fixed in this
change. A route whose cost depends on who reads it is measured once per reader, each with a
`case`; a `GROWING` entry `<route> [<case>]` names only that reader, so the route's other
tests stay flat. The jour fixe's rounds are flat for a project-wide series and for an owner
circle read by its owner, and grow when the moderator or one of the owner's agents reads an
owner circle (`circle.reads`, review of #2039): a growing reader would otherwise have taken
the flat claim of the whole route along, or the flat reader its exception.

**Reason:** the card asks for the cost of every list to stay flat after the performance cards.
3 and 30 are the counts the 2026-11-08 measurement and `test_view_batching` used: 27 rows
apart, so a read per row shows as 27 statements more, and 30 fits one page of every list. A
claim on the test keeps the route and the test that measures it in one place, and a pull
request that adds a list and its test touches no shared table. The "names `items`" search
cannot prove that a route is no list (a deeper helper, a key built at run time), but it
catches the common case, a route whose own code builds `{"items": …}`; `ITEMS_INSIDE` keeps
its false hits explicit. The read of every `NOT_LISTS` route catches a list under another
key, which no search of the source finds (`{"series": shown}`), but only for the routes the
owner or the agent of a small project can read with 200; a route that needs more set up (an id
of its own) is checked by its entry's reason alone. A `GROWING` test that asserts the growth keeps the exception honest
in both directions.

**Rejected alternatives:**
- A central map from route to test name in the guard: it goes stale when a test is renamed,
  and parallel pull requests adding lists would all change it.
- Calling every GET route at run time to decide which is a list: 136 routes, many with ids
  to set up first; a route the read cannot reach would be classified by nothing. The read is
  kept as a second check on `NOT_LISTS`, where an entry already says what the route is.
- Reading the lists from docs/api.md: the same three forms of shape and no marker of route,
  as in 4e114a53.
- Fixing the growing routes here: the card keeps this change to tests and CI; each fix is its
  own card.
- A tolerance of a few statements: hides a real read per row, as in 6063bcb5.

## A test with fixed dates pins the hub clock the code under test reads

**Id:** 571c40ee-8ef0-45b0-bd4a-413a5da59261
**Type:** constraint
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-1z1h4rwyz0qf, pull request #2126 (main red on 2026-11-23) and its review A2173; card tsk-2s1bwwsvqy9h; `_test_clock` in `hub/tests/test_backfill_public_merges.py`, `_fresh` in `hub/tests/test_swarm.py`
**Revisit when:** `swarm.window` or `swarm._Cache.get` stops reading `clock.now()`, or the conftest stops resetting the clock after each test

A test that writes fixed times (a module `NOW`, a calendar string) and asserts on anything cut
by a window, an expiry or a retention against `clock.now()` pins `clock.set_source` to the same
`NOW` in its own module, as an autouse fixture. Importing another test module's helpers does not
bring that module's autouse fixture along: `test_backfill_public_merges` imported `public_prs`
and `ticker_merge` from `test_swarm` but not its `_fresh`, which pins the clock, and so ran on
the wall clock. Its ticker items are dated `NOW` − 1 day (2026-10-24), and the swarm window is
cut by UTC day at `clock.now()`'s day − 29 (`swarm._window_days`), so they left it on
2026-11-23, 29 days after `NOW`, and main turned red for every pull request. The conftest resets
the clock after each test (`clock.reset()` in `_fresh_process_state`), so the pin needs no
teardown. A module that needs only another module's clock pin repeats the one-line fixture
rather than importing that module's fixture, since `test_swarm`'s `_fresh` also clears
`swarm.CACHE` and resets `listening`.

**Reason:** a pin on `maity_hub.clock` moves every time read through `clock.now()` together: on
this test's path the swarm window (`swarm.window`) and the swarm cache's age and day
(`_Cache.get`), so the test gives the same answer on every future date. It does not move the
times the hub reads elsewhere, among others the database's `now()` (for example `listening`,
`shared_budget`), a module's own `datetime.now(UTC)` (`listening`, `shared_counts`), the epoch
from `time.time()` (`forge`, `attachments`) and monotonic clocks (`ktw`, `images`,
`contract_text`, `ratelimit`). A dated test that asserts on one of those freezes that module's
own clock instead, as `test_mentions` does with `shared_counts._now` and `ratelimit.time`.

**Rejected alternatives:**
- Making only the stored dates relative (`merged_at` from `NOW`, the card's first proposal): the
  window reads the event's own `at` against the clock, never `merged_at`; with that change alone
  the test still failed (`assert None == 1`).

## Background workers in test clients: `test_outside_reads` starts no probe and no public-pages worker

**Id:** 8b631cbc-3da6-481f-973c-f0e93d3a2ff4
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** inferred
**Source:** card tsk-9j767pr11k1a (the flake in hub CI on #2129 and locally under `-n 4`, and its reproduction with a sweep delayed by a test plugin); implementation session, 2026-11-23 (the same reproduction on the whole file, and a second worker found by a run with the probe already off); `probe.Worker._run`, `probe.observe_visibility`, `public_pages.Worker._run`, `public_project_views.prepare_why`; the `make_client` fixture in `hub/tests/test_outside_reads.py`
**Revisit when:** a test of that file needs either worker's own pass, another worker that starts with the app reaches the forge within a test's time, or either worker stops working at once on start
**See:** testing.md#a-cost-test-counts-only-the-statements-of-its-own-call-marked-by-a-context-variable — 6063bcb5-a218-452d-9b8d-b7a9faeca1b0 — as of 2026-11-23
**See:** testing.md#test_public_why-starts-no-public-pages-worker-the-renders-it-reads-come-from-the-apps-start-and-from-touch — 2be5f10f-49f7-4dae-80c4-bf72205aa584 — as of 2026-11-23

Every test client starts the app's background workers in its lifespan. They
run on threads of their own, beside the test, and can call a test's fakes
while the test measures them. The probe worker sweeps at once on start: it
asks the forge whether each public page's repository is public
(`observe_visibility`, through `Forge.for_project`) and stores the answer as
`repository_public`. In `test_outside_reads` that sweep went through the
`WhyForge` fake and added an `asked`, a `"repos"` event and a `bound`
project; landing after a test had taken its counts, it failed
`test_the_why_is_not_found_to_an_outsider_where_the_instance_token_does_not_serve`
with `assert (2, 4) == (1, 4)`. The public-pages worker does the same on
start: `prepare_why` reads the Why of every served project for its pages
through a `ktw.Cache` that binds (`Forge.for_project`), which in this fake adds
a `bound` project, file reads and the owner's grant; with the probe already
off, it failed `test_an_outsiders_why_reads_never_ask_the_projects_source`
(`assert ['prj-…'] == []`) and the test above (`assert (0, 4) == (0, 0)`, four
file reads). A fake that counts calls must leave the workers' calls out, or the
test must keep the workers from running; this file keeps them from running:
its `make_client` patches `probe.Worker.start` and `public_pages.Worker.start`
to no-ops for every client, as `test_probe`, `test_forge_access`,
`test_contract_text` do for the probe and `test_public_why` (2be5f10f) for the
public pages.

Which part stands how: both races are reproduced. With the probe's sweep
delayed 0.1 s and 0.2 s by a test plugin, the whole file fails with that first
assert; with the probe off and the sweep delayed 0.5 s, the public-pages
worker failed the bound check once; a delay of the order of a second before
its preparation (how much depends on the machine) failed the four-file-reads
assert in both cases of that test. With both workers off
the file passes under each delay. That a late sweep would also turn the stored
visibility false after a test sets `why.private` is read from
`observe_visibility`, not seen in a run. That no third worker reaches the forge
within a test's time is read from the code too (the image worker waits its
600 s interval before its first sweep, the notification mailer is off in the
conftest).

**Reason:** the probe's sweep does more than count. It writes the fake's
answer into the project row, which the outsider's gate reads, so a sweep after
`why.private = True` could refuse an outsider by the stored value where the test
means the live answer. Not starting the workers removes every such effect, and
no test in the file needs their passes: the tests read the forge through
requests and set `repository_public` themselves (`_repository`), and the
public pages they read are rendered at the app's start and by `touch`.
6063bcb5 rejected stopping the workers for the cost tests, since there every
worker's statements counted and a new worker would bring the flake back; here
only the workers that reach the forge fake matter, and two do within a test's
time.

**Rejected alternatives:**
- The fake leaving calls from the `maity-probe` thread out of `asked`, `events`
  and `bound`, or recording them apart (the card's proposal): it would have
  missed the public-pages worker, a second thread that reaches the fake, and the
  sweep would still store the fake's answer as `repository_public`.
- Stopping `app.state.probe` in every client a test measures (the card's
  alternative): the first sweep starts as the client enters its lifespan, before
  a test can stop it, so a sweep already under way still lands; and every client
  of the file (the world's and a test's own) would need the stop.

## Between tests, the reset waits for a running maintenance-frame read

**Id:** 39129f79-aad9-44cb-914f-55a7f2058ef3
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-cpyqh9c2p9cs (`test_a_failing_frame_read_is_tried_again_only_after_a_rest` failed on MariaDB 11.4 on pull request #2357, run 46821921661, job 143257604562, 2026-12-02) and its deterministic reproduction in one process on SQLite; `_fresh_process_state` in `hub/tests/conftest.py`; card tsk-a9cds5kynax6 (review A3120 of #2362, P3 1 and 2: the join in teardown too, a helper and single-test regression tests; plan accepted by the lead, 2026-12-02), `settle_frame_reads` in `hub/tests/conftest.py` and its tests in `hub/tests/test_maintenance.py`; review A3145 of #2375 (P2 1: the teardown ran after monkeypatch's undo; P2 2: a lingering read skipped the resets; P3 1: tests of the order and of the shared deadline) and `pytest --setup-plan` on pytest 9.1.1, 2026-12-02; review A3144 of #2375 (P2: the deadline test counts on a clock of its own and covers a used-up deadline; P3: a read that ends within the wait is accepted, only one still alive after it fails), 2026-12-02
**Revisit when:** the 503 page's frame stops being read in a thread of its own, `maintenance.forget_frame` stops being the tests' only reset of the frame, the read's thread is renamed, `settle_frame_reads` is no longer called in both setup and teardown of `_fresh_process_state`, or `_fresh_process_state` stops asking for `monkeypatch`
**See:** maintenance.md#the-hubs-503-page-stands-in-the-frame-where-it-can-and-stays-the-small-page-where-it-cannot — 60989914-5970-4892-a84a-7da016e73402 — as of 2026-12-02
**See:** maintenance.md#tests-hold-the-window-caches-clock-still — 09a4b0f6-6185-4765-bb6d-ea0280d2cc78 — as of 2026-12-02

A test that renders the 503 page during a window, with no frame kept, calls
`maintenance.cached_frame`, which starts the real `frame_of` read in a daemon
thread named `maintenance-frame`, and nothing waits for it. `_fresh_process_state`
calls `maintenance.forget_frame()` before every test, but a read still running
then wrote its frame, or its failure, after that reset, into the next test. In
`test_a_failing_frame_read_is_tried_again_only_after_a_rest` a leaked frame was
younger than `FRAME_MAX_SECONDS` on the still clock, so `cached_frame` returned a
`FrameInputs` where the test expects `None` (a failed read keeps the last frame by
design); a leaked failure would make the test rest and read nothing. On MariaDB
the read runs several queries over the network and often outlives its test; on
SQLite it reads a local file and is nearly always done first, so only the timing
is MariaDB's. The fixture now calls `settle_frame_reads()` (`hub/tests/conftest.py`)
twice. The helper joins every live `maintenance-frame` thread against one deadline
shared by all of them (15 s by default, not 15 s per thread) and raises
`LingeringFrameRead`, named after `LeakedConnection`, for a read still alive after
it. The first call is in setup, right before `forget_frame()`: a late read lands
before the reset, never after it. The second is first thing after the `yield`, so
a read a test's 503 page started is waited for in that test's teardown, up to the
15 s. A read that ends within that wait, with its frame or its failure, is
accepted and lands in the test that started it; only a read still alive after the
wait raises, and fails that test, not the next one (review A3144). The setup call
remains the backstop for a read started outside a test's function scope. With no
read running the cost is one `threading.enumerate()` per call, two per test.

The teardown call relies on the fixture order, and `_fresh_process_state` asks for
`monkeypatch` as a parameter to fix it: monkeypatch is then set up before it and
undone after its teardown, so a test's patched `frame_of` is still in place while
the teardown waits. The first version argued from definition order, with
`monkeypatch` brought in early by `_no_background_mail`; that was wrong (review
A3145). pytest 9.1.1 sets up independent autouse fixtures of one scope by name,
so `_fresh_process_state` came first, before `monkeypatch`, and its teardown ran
after monkeypatch's undo, with `frame_of` already restored; `pytest --setup-plan`
shows both orders. The stand-still `maintenance.monotonic` is set through the same
monkeypatch, so a test that patches `monotonic` itself is undone to the process
clock, not to the still one. The wait is in a `try` whose `finally` resets
`clock` and `longpoll.stopping`: a read that does not end fails the leaking test's
teardown, and the next test still starts with the real clock and `stopping`
clear. On a worker's last test the wait also comes before the session-scoped
`_leave_the_server_database_empty`. The test's own fixtures
(`client`, `make_client`, `engine`) are torn down before ours, so a read can still
meet a disposed engine or a downgraded schema; that read fails, logs a warning and
ends inside the wait, so nothing leaks. A read stuck for more than 15 s is charged
twice: the leaking test's teardown fails, and the setup call fails the next test
after another 15 s, about 30 s and two red tests for a real hang.

The reproduction: a temporary test before the target whose patched `frame_of`
returns once the next test's setup has set its still clock, or at the latest
after its own deadline of 3 s from the read's start. On main the setup resets the
frame and then sets the clock, so the read returns after `forget_frame()`, its
frame leaks, and the target fails every run. With the join, setup cannot reach
the clock assignment while it is joining, so the deadline releases the read: the
setup waits about 3 s in the join, the frame lands before the reset, and the pair
passes. A read that never ends fails setup with `LingeringFrameRead` after 15 s
instead of leaking. That two-test reproduction is not kept in the suite, since it
depends on the order of two tests, which xdist does not keep. What is kept are
single-test regression tests in `hub/tests/test_maintenance.py`: each starts a
real background read through `cached_frame` with a patched `frame_of` held on an
event, asserts that a thread named `maintenance-frame` runs (so a renamed thread,
which the helper would silently skip, fails them), and then plays the reset
between tests (`settle_frame_reads`, `forget_frame()`) and waits for the read. A
late success and a late failure leave no frame and no rest behind; a stuck read
makes `settle_frame_reads(0.2)` raise. Two more start a thread under the read's
name whose `join` records when it is called and with which timeout. One shows the
second of two reads gets what is left of one deadline, not a deadline of its own,
and exactly zero once the first used it all up, with `LingeringFrameRead` naming
the second read. Its deadline counts on a clock the test passes to
`settle_frame_reads` (`monotonic=`) and that only the first join moves, so the
timeouts are asserted exactly; the first version compared wall-clock times within
50 ms and failed on a slow runner whose first join returned after the deadline,
correctly giving the second zero (review A3144). The threads, their order and
their cleanup stay real. The other leaves its thread for the fixture's teardown, whose `join` fails the
test if the test's patched `frame_of` is gone by then. Each test starts and ends
its own thread, so they hold under xdist in any order. Counter-checks: without
the helper call in that reset, the late success fails with the frame kept and the
late failure with `_frame_failed` set, both landed after the reset; without the
`monkeypatch` parameter the order test errors in teardown; without the `finally`,
a probe whose teardown raises `LingeringFrameRead` leaves its clock to the next
test; a timeout per thread fails both deadline cases and a missing clamp at zero
the used-up one, while a 0.2 s or 2.5 s pause before the first read ends changes
neither.

The MariaDB failure on run 46821921661 is consistent with this mechanism; that
job did not capture the order of the threads, so a read outliving the test before
it is an inference, not a proven cause.

**Reason:** maintenance.py has no bug: in production nothing calls
`forget_frame()`, and a read that finishes late is meant to keep its frame. The
leak exists only because the tests reset the module between tests, so the reset
is where it is closed, for every test, in any order, on any database.

**Rejected alternatives:**
- Running frame reads in place in every test (an autouse patch of `_in_background`,
  as `_no_background_ktw_reads` does for the Keep the Why reads): every 503 test would
  wait for the read, the tests would no longer use the thread that keeps the page from
  waiting for the database, and `test_the_503_page_never_waits_for_the_frames_read`
  needs the real thread anyway.
- A generation counter in `forget_frame` and `refresh_frame`, so that a stale read
  drops its result: a change to the hub for the tests' sake, with no production bug
  behind it.
- Clearing the frame again inside the test: the thread can still finish after that.
- Waiting only in setup (as first built in #2362): a late result was caught, but
  failed or delayed the next test, which did not start the read (review A3120).
- Remembering threads already reported, so a hang fails only one test: more state
  in the fixture for a case that should not happen; the double charge is accepted.
- Waiting for the read in the `engine` fixture's teardown, so it never meets a
  disposed engine: not done; such a read fails, logs and ends inside our wait.

## A test that reads the read count holds the clock, so no minute ends between its reads

**Id:** 605900d8-f511-4624-b0ca-6bd9244f0741
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-98pxf1nwdmt6 (`test_a_read_of_a_project_the_instance_is_not_attached_to_counts` saw `2 == 3` on pull request #2372, job 143545347983) and its deterministic reproduction; `read_limits.ReadCounter.take`; `World.hold` and `test_the_read_counts_hold_when_a_minute_ends_between_two_reads` in `hub/tests/test_instance_projects_auth.py`
**Revisit when:** the read count stops being kept in fixed windows of `clock.now()`, or `_reads` reads more than the current window
**See:** serving.md#a-signed-in-credentials-reads-have-a-limit-per-minute-and-a-project-may-cap-open-claims-per-member-both-settings — aaf47866-499a-46f5-be4c-51319a781dd9 — as of 2026-12-02

The read count (aaf47866) keeps two numbers per credential, the reads of the current
one-minute window of the clock and of the one before; windows start at whole minutes of
`clock.now()`. The read-limit tests of `test_instance_projects_auth` ran on the wall clock
and read only `current` (`_reads`). When a minute ended between two reads, the next read
moved the earlier count to `previous` and started `current` at 1, so three counted reads
showed as 2. With the clock 1 ms before an edge and moved 10 ms after each call, the test
fails every run with the same `assert 2 == 3` (and `test_a_read_counts_once` with
`1 == 2`); that is the kept regression test, which runs the four tests that way. Each of
them now calls `World.hold()` first, which stops the clock at the world's `start`.

The hub drops no read at an edge: `take` weighs `previous` by the part of the window still
overlapping, which just after an edge is nearly all of it, so the read across the edge counts
against the limit as before (`test_the_window_slides_across_its_edges_and_the_count_recovers`
in `test_read_limits` holds that). Only the test's view of the count was wrong.

**Reason:** a held clock gives every read the same window, so `current` is the whole count
and the assertions stay exact; the calls these tests make do not need time to move.

**Rejected alternatives:**
- `_reads` returning `current + previous`: a count left from a window before would pass for
  this test's reads, so the assertion would say less.
- Pinning the clock to the start of the next window, as `test_forge_links` does: also exact,
  but it moves the clock up to a minute past the world's leases and presence for no gain.

## The Keep the Why deadline test proves the request waited for no read, not a tight wall clock

**Id:** 0c3cc746-ddfd-4617-aa75-7a5f42639786
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** inferred
**Source:** card tsk-b5fwfaanaxzn (`test_a_slow_family_ends_at_the_deadline` failed on PostgreSQL on pull request #2385, run 47070001278, job 144127119226: the GET took 1.6127 s against `< 1.5`, deadline 0.3 s, fake reads 2.0 s); `ktw._read_exports` and `ktw.Cache._read`; implementation session, 2026-12-03 (local runs and two mutations of `_read_exports`); review A3168 on #2388 (the shared export deadline moved 1.3 s later still passed the loose bound), and the fix round's four mutations of `_read_exports`, 2026-12-03; review A3169 on #2388 (a budget computed once before the loop still passed, since a wait's end was never noted), and the second fix round's six mutations, 2026-12-03; review A3168's closure on #2388 (the exactness claim exceeded the evidence; a bounded join did not show a reader ended), and the third fix round's teardown control, 2026-12-03
**Revisit when:** `_read_exports` stops reading the exports on threads of its own or stops waiting on `future.result(timeout=…)`, the family deadline starts to cover the whole request, or the test's `Fake.hold` is replaced

`test_a_slow_family_ends_at_the_deadline` timed the whole `owner.get()` and
required it below 1.5 s, with each export read sleeping 2.0 s and
`FAMILY_DEADLINE` at 0.3 s. The deadline does not end late in the hub: it is
set once in `Cache._read`, before the reader is bound and the configs are
walked, so that work uses it up rather than extending it; every export future
is waited on against that one deadline, not a full timeout each; and the pool
is shut down with `wait=False`, so no thread is joined. What the deadline does
not cover is the rest of the request: the test client round trip, the session
and access lookups in the database before the family read starts, the checks
after it, and building the JSON. Locally that is about 0.1 to
0.4 s; on the loaded PostgreSQL runner it was about 1.3 s, which left nothing
of the 1.2 s margin. That reading is inferred from the code and local
timings; the CI job's log was not examined for an unusual stall.

The test now holds every export read on a `threading.Event` (`Fake.hold`, at
most 60 s) that the `fake` fixture releases in teardown, waiting until no
read is left in the fake and the `maity-ktw-read` threads have ended, so the
parse and keep after a read do not run into the next test; a reader still
alive after those 10 s fails the teardown, naming it, since a bounded join
alone does not show that the thread ended. It asserts that no
read had returned when the answer came (`fake.finished == 0`), that every
member read is `timeout`, and that the whole request took less than
`FAMILY_DEADLINE + 10 s`, far below the 60 s the reads are held.

That loose bound alone let the shared export deadline move 1.3 s later, the
size of the CI overrun, and stay green. So the test also checks the budget
each wait is given, apart from the wall clock: `ktw.now` is wrapped to note
each thread's latest reading, `ktw.walk` to note the deadline it is handed
and the reading as it begins, and `ktw.ThreadPoolExecutor` to hand out
futures whose `result(timeout=…)` notes the timeout and the thread's latest
reading, and takes a fresh reading of the same monotonic clock when the wait
ends, returned or timed out. The deadline may be at most `FAMILY_DEADLINE`
past the walk's start, and every timeout at most the deadline minus the
latest reading before that wait began (1e-9 s for float rounding); all waits
are checked in one assertion, so a failure shows each one. Both compare
readings of one clock rather than elapsed wall time against a margin.
Without the reading at a wait's end, a later wait whose timeout was not read
off `ktw.now` was compared against the reading from before the first wait
blocked: a budget computed once before the loop gave every future the
full 0.3 s, so the four waited one after another, and stayed green.

Counter-checks, each made temporarily in `_read_exports` with a 0.3 s
deadline: a budget computed once before the loop fails with a 0.2989 s
timeout against 0.0 s left; a fresh `FAMILY_DEADLINE` per future fails with
0.3 s against 0.0 s on the second to fourth wait, with or without calling
`ktw.now`; the deadline moved 1.3 s later fails with a 1.599 s timeout
against 0.299 s left; `pool.shutdown(wait=True, …)` fails with
`assert 4 == 0` after the reads' 60 s; 11 s added to each timeout fails the
time bound with 44 s; one read made to sleep 3 s past its release, with the
teardown budget lowered to 1 s, fails the teardown naming `maity-ktw-read_2`.

**Reason:** what the test means is that the request does not wait for slow
reads past the one family deadline. Whether a read had returned does not
depend on runner load. The budget checks compare readings of one monotonic
clock, with 1e-9 s slack for rounding: they bound each wait by what was left
at the latest reading the test saw on that thread, the end of the previous
wait included, not at the instant the wait began. The loose bound still
catches a request that ends late by seconds for any other reason.

**Rejected alternatives:**
- Raising the 1.5 s bound against the 2.0 s sleep: the margin stays a guess
  about runner load, and a bound close to the sleep no longer tells a waiting
  request from a slow one.
- Timing only `_read_exports`, or a fake clock for `ktw.now`: the futures wait
  on real time, so a fake clock would not move them, and timing one function
  still measures wall clock under load and misses work added outside it. The
  budget check reads the real clock and only notes its readings.
- A tighter whole-request bound to catch a deadline 1.3 s late: that is the
  bound that failed on the loaded runner.
- Changing the hub so the deadline covers the whole request: there is no
  hub bug behind the failure, and the database work before the family read is
  not the family's to bound.

## The idle-deadline bell test asks once the held request has registered, not after a timer

**Id:** 23259584-3f0d-4c93-a1e3-70e2494602bd
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ds63vzd164xk (`test_an_idle_held_bell_answers_its_deadline_from_its_last_look` failed on PostgreSQL on pull request #2511, run 47841881077, shard 1: the bell listed no item); `routes.notifications.list_notifications`, `wakeups.opened`; implementation session, 2026-12-07 (the old test with its timer at 1.5 s fails the same way on SQLite and PostgreSQL; the new one passes with the ask itself delayed 1.5 s)
**Revisit when:** the held bell stops calling `wakeups.opened` before its deadline is set, the bell's wait loses its one-second test deadline, or the test moves to a clock the hub reads
**See:** notifications.md#a-held-bell-answers-its-deadline-from-its-last-look-looks-in-one-statement-and-looks-with-nothing-woken-only-at-its-deadline — db06e7c2-8170-4d13-b7f0-0d2489b744fe — as of 2026-12-07

The test measures a held bell woken by an item against an idle one that answers its deadline
from its last look (db06e7c2). It asked through a `threading.Timer(0.3, …)` while the bell's
wait was 1 s, so it needed the ask to commit between the opening answer and the deadline look,
a window its timer only guessed at. On a slow shard the request, the ask or its commit took
longer than that: the ask landed after the deadline look, the bell answered from its last look
with no item, and the test failed on `[] == ['inbox']` (not on a statement count). The
hub did nothing wrong; the deadline answering from the last look is the behaviour under test.
The old test with the timer set to 1.5 s fails the same way on both databases.

The test now wraps `wakeups.opened` for its one woken call. After the real `opened` returns,
which is after the opening answer was read and, on PostgreSQL, after the wait is registered, the
wrapper runs the ask in the threadpool and waits for it. The route sets its deadline only after
`opened` returns, so the ask has committed before the wait's one second starts, however long
the ask took (the test passes with `_ask` sleeping 1.5 s first). On PostgreSQL the first pass of
the loop then finds the moved stamp and derives at once; on SQLite, where the poll is longer
than the wait, the deadline's look finds it. The assertions are the old ones: the item is
listed, the idle deadline costs fewer statements than the woken wait, and on SQLite the
idle count is at most 46 and the woken count 88 to 98. The test also fails if the wait never
reached the wrapper's step.

**Reason:** ordering the ask by the request's own steps makes the outcome independent of how
slow the runner is, and no assertion is loosened. A deliberate break of the deadline answer
(deriving again at the deadline) still fails the SQLite bound: idle 78 against 46.

**Rejected alternatives:**
- A longer wait or a later timer: it moves the race to a slower runner and makes the test
  slower for everyone, since on SQLite the woken call lasts the whole wait.
- Asking before the wait starts: the opening answer would then list the item, and the call
  would no longer be a woken wait.
- Letting the test clock or `routes.POLL` carry the timing: the wait's deadline is read from
  `time.monotonic()`, which the tests do not control, and the poll is already set past the
  wait.

## The frame's byte snapshots are rewritten by one pytest option, never by a test on its own

**Id:** 5e1c9a47-3b2d-4f86-9c0e-7a41d2b86f53
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-phjz93fq73zn and the lead's go for it, 2026-12-14 (one documented regenerate command, named by the failing test with the variant); `hub/tests/test_public_frame_bytes.py`, `pytest_addoption` in `hub/tests/conftest.py`
**Revisit when:** a second test module keeps byte snapshots and wants the same option, or the frame's pages stop being pinned in full bytes

`hub/tests/test_public_frame_bytes.py` compares the full body of every page served in the
landing page's frame with one file per variant under `hub/tests/data/public_frame/`, from
fixed inputs and with nothing normalised. A change meant to change those bytes regenerates
them with one command, from the repository's root:

    hub/.venv/bin/python -m pytest hub/tests/test_public_frame_bytes.py --update-public-frame

It rewrites the files that differ, writes a missing one and leaves the others untouched. Without
the option, each variant that differs fails with its file name, a diff and that command, and a
missing file fails the same way.

**Reason:** one change to the frame touches many of the files, so the way to rewrite them must be
one line that the failure itself prints. A rewrite is asked for by name, and its diff is reviewed
in the change.

**Rejected alternatives:**
- A missing file that writes itself and fails once: a deleted file came back silently on the next
  run, and regeneration meant deleting files by hand.
- An environment variable: the suite's variables (`MAITY_TEST_DATABASE_URL`, `MAITY_TEST_SHARD`)
  describe the environment a run happens in, not an action, and a variable left set in a shell
  would rewrite the snapshots on every run.

## A method of a process-wide object is patched on its class, never on the instance, and a check after every test fails the test that left one

**Id:** a8c88d48-3de3-4461-ae64-8df5e9a696bb
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** the project lead's decision for card tsk-jh7svdhfmgwr, 2026-12-22 (the check fails the leaving test, and the tests it names are converted with it); the card's reproduction on main 159ab342 (eight failures of `hub/tests/test_forge_org_links.py` after `hub/tests/test_keep_the_why.py`, in one process on SQLite, with pytest 9.1.1, the version `hub/requirements/dev.txt` pins) with its two proofs; `_pytest/monkeypatch.py` of pytest 9.1.1 (`setattr`, `undo`); the review lead's requirements for the finder (a baseline, a search that executes nothing, the check after the whole teardown), 2026-12-22; review round 1 of pull request #2793, 2026-12-22 (pytest 9.2.0's undo reported to remove the attribute, not observed in the implementation session; a `__dict__` a class defines must not be asked; `patch_method_of` for a staticmethod and a classmethod); `shadowed_methods`, `measure_by_design`, `patch_method_of` and `pytest_runtest_teardown` in `hub/tests/conftest.py`, `hub/tests/test_shadowed_methods.py`
**Revisit when:** the lock pins a pytest whose `monkeypatch.setattr` leaves an instance as it was on undo (then only an assignment on the instance still leaves a method there, and whether the check still earns its place can be asked again), a test needs to patch an object the hub holds deeper than a module's attribute (in a list or a dict, or on another object), a hub object carries a method's name on the instance by design and sets it only while a test runs (`SHADOWED_BY_DESIGN`), or the suite stops sharing one process between test files
**See:** testing.md#the-conftest-resets-every-limiter-it-finds-in-the-hubs-modules-not-a-hand-kept-list — 4debb183-43cc-4ae5-8730-d2b4e8e03fc5 — as of 2026-12-22
**See:** testing.md#between-tests-the-reset-waits-for-a-running-maintenance-frame-read — 39129f79-aad9-44cb-914f-55a7f2058ef3 — as of 2026-12-22

A test that replaces a method of one of the objects the hub's modules hold for the
whole process (`ktw.CACHE`, `swarm.CACHE`, `longpoll.registry`, `events.notifier`,
a `Limiter`) patches the class:
`patch_method_of(monkeypatch, instance, name, fake)` from `hub/tests/conftest.py`
when only that one object is meant (the class is patched with a descriptor that
gives the fake to that object alone and to every other object, and to the class,
what the class held, bound its own way, a staticmethod and a classmethod too), or `monkeypatch.setattr(type(instance), name, fake)`
for every object of the class. It never calls
`monkeypatch.setattr(instance, name, fake)` and never assigns the method on the
instance.

The incident, as observed with pytest 9.1.1, the version the lock pins:
`monkeypatch.setattr` on a target that is not a class remembers
`getattr(target, name)`, for a method a bound method, and its undo sets that value
on the target. The instance had no attribute of that name before; afterwards it
has one, the bound original. Every call behaves as before, so the test that did it
passes, and so does every later test that calls the method. A later test that
patches the method on the class is not called for that object, because the
instance's own attribute is found first. This depends on the pytest in use:
`hub/pyproject.toml` allows any pytest from 8.3, and the review of #2793 reports
that the undo of pytest 9.2.0 removes such an attribute instead (reported there
from a run of this entry's tests on 9.2.0; not observed in the implementation
session, which had only the pinned version). Where the undo removes it, a
`monkeypatch.setattr` on the instance leaves nothing; a plain assignment
`instance.method = fake` that a test does not take back leaves the method there
under any pytest. The rule and the check hold either way, and the tests of the
check leave the method on the instance by hand, or ask the running pytest what
its undo does, so they pass under both.
`test_a_failed_background_read_is_logged_unless_expected` in `test_keep_the_why.py`
patched `ktw.CACHE.get` that way, and the eight tests of `test_forge_org_links.py`
that wrap `ktw.Cache.get` (the link unlinked, and the grants ended, before the
cache reads) failed whenever they ran after it in one process: their wrapper never
ran, and the answer held what it was meant to keep out. Each passed alone. Proven
both ways: with `get` removed from `vars(ktw.CACHE)` between the two tests they
pass, and with `ktw.CACHE.get = ktw.CACHE.get` at its start one of them fails
alone.

The check. `shadowed_methods` looks at every attribute of every `maity_hub`
module whose type the hub defines, and reports a name in the object's own
`__dict__` that its class defines, anywhere in its MRO, as a function, a
staticmethod, a classmethod or a property, unless it was there before the tests
began. That baseline is measured when the conftest is imported and again once
the tests are collected (`measure_by_design`); `SHADOWED_BY_DESIGN` is the named
list for an attribute that is by design but set only while a test runs, and is
empty. Data is never reported: a name the class does not define or defines as a
value (a dataclass field's default, a class-level default set per instance, a
`Limiter`'s `limit` and its `_lock`), which monkeypatch restores exactly, and
what a `functools.cached_property` keeps. `ktw.Cache._lock` is a method, so
`ktw.CACHE._lock` left on the instance is reported. The search runs nothing of
the objects it looks at, and nothing they raise leaves it. It asks first whether
the hub defines the object's type, from `type()` and the `__module__` the class
stores, and looks into no other object. It takes the instance's names only
through the descriptor the interpreter itself makes for instance dictionaries,
so a `__dict__` that a class defines (a property) is never asked and such an
object is passed by, as is one whose instance dictionary is not exactly a
`dict`. It reads the class from the namespaces along the MRO, calling no
descriptor, and tells objects apart by `type()`, `id()` and `is`, never by
`isinstance`, `==`, `hash` or `repr`. An object two names reach is reported once,
under the first module by name and in it the first attribute by name; several
names of one object come in the order of the names.
A wrapper of `pytest_runtest_teardown`, the outermost (`tryfirst`), runs the
search after its `yield`, so after pytest's own teardown of the test: the
function's fixtures, monkeypatch's undo among them, and a module's or the
session's when the test was their last. It removes what it finds and raises
`ShadowedMethod` naming `module.NAME.attribute` and the way to patch instead, so
the test that left it fails and the next one starts clean; a teardown that failed
by itself keeps its own error. `_fresh_process_state` removes in its setup what
was left outside a test's own teardown. `SHADOWED_METHOD_FAILS` and
`left_shadowed` are the one place that decides between failing and a warning.

Not a leak, and left as they are: a test whose fixture puts a fresh object in the
module's place for the test (`password_reset.LIMITS` in `test_password_reset.py`,
`public_project_views.WHY_CACHE` in `test_public_why.py`) and patches that
object, which is gone after the test; a patch of data (`limit`); and a test that
sets a method on the instance and deletes it again itself
(`test_event_wake_skip.py`).

**Reason:** the monkeypatch of the pinned pytest cannot put back "no attribute"
on an instance, and an assignment puts nothing back at all, so the form that
leaves nothing behind under every pytest is a patch of the class, which
monkeypatch undoes exactly (`delattr`, or the class's own entry). The leak shows only in another
file and only in some orders, which xdist and the shards change from run to run,
so a rule in the text alone would not hold: the check names the object and the
attribute in the very test that left it, on every run.

**Rejected alternatives:**
- Only changing the one test of `test_keep_the_why.py`: eighteen more places in
  twelve test files left a method on `ktw.CACHE`, `swarm.CACHE`,
  `longpoll.registry`, `events.notifier` or a limiter the same way, and the next
  one would leak again.
- A hand-kept `vars(ktw.CACHE).pop("get", None)` in `_fresh_process_state`: the
  same gap the hand-kept limiter list had; the next object or method is missed.
- The check in an autouse fixture's teardown: it has to run after monkeypatch's
  undo, which depends on the order pytest gives independent autouse fixtures (by
  name, review A3145); the hook wrapper runs after every fixture by construction.
- The check only in the next test's setup: it would fail the test that did not
  leave the attribute.
- A test that searches the test sources for `setattr(` on an instance: it misses
  a local name for the object, a target given as a string and a plain
  assignment, and cannot tell a method from data without importing the hub.
- Removing silently and only warning: the suite's warnings are not read, and the
  patch would stay in the test that others copy from.
- A baseline taken at a module's first sight for a module first imported inside
  a test: a leak that very test left on it would pass as by design; such an
  attribute is reported instead and can be listed in `SHADOWED_BY_DESIGN`.

## The CLI's copies of the hub's ids, values and name rules are also compared in the hub's tests

**Id:** 5bcb7111-646b-4e41-aafd-7d3272bfbf66
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling on card tsk-mnkb8rrg6a6a, seq 327607, 2026-12-24 (the hub-side option, as its own pull request, the CLI's tests kept as they are); the `changes` job of `.github/workflows/ci.yml` (`cli:cli/*|cli:docs/runners.md`); `hub/tests/test_cli_copies.py`, `cli/tests/test_approvedhead.py`, `cli/tests/test_names.py`; the second review of #2845, seq 327676, 2026-12-24 (two changes of the hub's that the first version let pass: rows compare flags and pairings, not only texts and sets)
**Revisit when:** the CLI's jobs run for a change under `hub/`, the CLI gets a third module that copies a definition of the hub's, or the hub and the CLI share these definitions in one package

`cli/src/maity/approvedhead.py` and `cli/src/maity/names.py` write down what the hub defines
(card and member prefixes, the card id's pattern, a head, the states, the kinds, the reasons
and keys of the approved-head answer, a pull request's largest number, the name rules), and
the CLI's tests compare them with the hub's source. `hub/tests/test_cli_copies.py` makes the
same comparison from the hub's side: the hub's definitions are imported, the CLI's constants
are read from its two source files, and one table names for each pair whether the two are
equal or the CLI's pattern is the wider one and takes everything the hub makes.

A comparison there is of what the CLI depends on, not only of a text or a set: a pattern
with its flags and with what the hub's own check takes of texts a looser check would let
through, a reason with the situation that gives it, an id with the kind it comes with, the
last two also on one answer of the read itself. Two changes of the hub's that left texts and
sets as they were, a case-insensitive head pattern and `off` swapped with `no_card`, passed
the first version of the file.

**Reason:** CI runs the CLI's jobs only for a pull request that changes `cli/` or
`docs/runners.md`. A change under `hub/` alone to one of these definitions therefore ran
neither comparison and would first fail on the next pull request that touches the CLI,
which is not the one that caused it. The hub's jobs run for every change under `hub/`.

**Rejected alternatives:**
- Widening the CI path filter so that the CLI's jobs run for the hub's files the copies are
  taken from: it changes `.github/`, which needs the owner's review, and the list of files
  would be a third copy to keep in step.

## A test of deeply nested JSON forces the parser's error, and expects of the real body only the refusal

**Id:** 9b8f13a3-8240-4287-84de-42b717b02606
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** two review runs of the pull request of card tsk-hrfndky5v6xh, 2026-12-29 (hub seq 338112 and 338995; the test failed there on Python 3.14.4 and passed on 3.12.15); `hub/pyproject.toml` (`requires-python = ">=3.12"`); `_body` in `hub/src/maity_hub/routes/agent_chats.py` and the two tests in `hub/tests/test_agent_chats.py`; the run on Python 3.13.5 in the implementation session, 2026-12-29
**Revisit when:** the hub bounds the depth of a JSON body itself before it parses, or the lowest supported Python parses any depth the body limit lets through

A route that parses its body with `json.loads` answers the parser's
`RecursionError` as a body that is no JSON. Two tests hold that, not
one: `test_a_body_the_parser_gives_up_on_for_its_depth_is_invalid`
makes the parser raise `RecursionError` and expects `json_invalid`, and
`test_a_deeply_nested_body_is_refused_and_writes_nothing` sends 20,000
nested arrays to the interpreter's own parser and expects a 400 with
either refusal the route has for it, and nothing stored.

**Reason:** at which depth the parser gives up is the interpreter's
matter and changed between versions the hub supports. One test that
sent the real body and pinned `json_invalid` passed on Python 3.12 and
3.13 and failed on 3.14, where the body is parsed and the route refuses
the list as no object, although the route was right on each. With the
error forced, the branch is tested on every version; with the real body
held only to the refusal, a 500 on any version still fails.

**The versions seen:** for 20,000 nested arrays Python 3.12.15 and
3.13.5 raise `RecursionError`, and 3.14.4 parses them.

**What is confirmed and what is inferred:** that 3.14.4 parses the body
and 3.12.15 raises the error was seen in two review runs of the pull
request and was not repeated here; that 3.13.5 raises the error, and
that both tests fail with a 500 when the route does not catch it, was
seen in the implementation session.

**Rejected alternatives:**
- Only the real body, with either refusal accepted: on a version that
  parses it nothing would test the `RecursionError` branch.
- Only the forced error: nothing would show that the real body is
  refused where the interpreter does give up, which is the case the
  branch is there for.
- A deeper body until every version gives up: the body limit of 64 KiB
  bounds the depth, and the next version may parse that too.

