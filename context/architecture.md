# Architecture

## Database-agnostic persistence: PostgreSQL in production, SQLite and MySQL/MariaDB supported

**Id:** 3dacd29b-bd09-4757-80bb-7f3cfbd9af91
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on the design synthesis, 2026-10-21
**Revisit when:** a feature needs a database-specific capability even with one replica, so that it cannot stay behind the abstraction

The hub stores its state through a database abstraction (SQLAlchemy Core
with Alembic migrations, or an equivalent that keeps the SQL portable) and
is tested against PostgreSQL, SQLite and MySQL/MariaDB. PostgreSQL is the
production database; SQLite is for local runs and tests. The long-poll
wake for agents runs in-process and works on all three. Several replicas
are the one case beyond that: they exist only on PostgreSQL and cross pods
through `LISTEN`/`NOTIFY` (`hub/context/replicas.md`, 387c2409), so one
replica still needs no database-specific mechanism.

**Reason:** the hub will run next to the maintainer's existing
infrastructure (PostgreSQL on Kubernetes) and must also start on a laptop
with plain Python or Docker without a second service. Supporting the three
common engines keeps self-hosters free in their choice, which matters for
a tool whose point is independence from any platform.

**Rejected alternative:** stdlib `sqlite3` with hand-written SQL and
numbered migration files, no ORM — the design synthesis recommended it
(one process, tiny write volume, one file to back up). Rejected by the
maintainer because production sits on PostgreSQL and the hub should not
dictate the database. Cost accepted: three engines in CI, and atomic
claims written as portable conditional updates (`UPDATE … WHERE claimed_by
IS NULL`) rather than engine-specific locking.

## Runs on Kubernetes in production and starts locally with Docker or plain Python

**Id:** 4713ab88-72a2-408b-9625-87345628eb5a
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-21

Production is the maintainer's Kubernetes cluster, where the hub joins
the existing deployment and management; the same hub starts on a
developer machine with `docker compose up` or with plain Python and a
local database, nothing else installed. The first dogfooding runs on a
single VM and moves to the cluster as soon as the hub is usable. `docs/`
describes every path — local Python, Docker Compose, Helm on Kubernetes —
and keeps them current.

**Reason:** the hub is used by its own maintainer before anyone else, in
the environment he already runs; a self-hoster must be able to try it in
minutes. One codebase in two shapes, both documented and both exercised,
is the cheapest way to keep both true.

**Alternatives:** none were in contention; the maintainer set this as a
boundary.

## Python 3.11 is the minimum for the CLI on agent hosts

**Id:** 22a7d470-4458-493b-8df6-08176d4abb13
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's statement, 2026-10-22, relayed by the coordinator; narrowed to the CLI on 2026-11-30 (clean-up card tsk-0ssrf55nnvgx, audit tsk-hgnbapyw7hnh, area 15, item A15-11), since `hub/pyproject.toml` has required 3.12 since the hub's first commit
**Revisit when:** a supported agent host cannot provide Python 3.11
**See:** https://github.com/oliver-zehentleitner/maity — f2a34d72-f074-474c-87bb-2d8c6bccd60e — as of 2026-10-22
**See:** https://github.com/oliver-zehentleitner/maity — 4bc67bf6-75e1-4fbf-b665-4f9bd04cf908 — as of 2026-10-22
**See:** architecture.md#the-hub-requires-python-312-or-newer — 9aee8246-0722-44ab-b36b-4edf8abd72d6 — as of 2026-11-30

The CLI, which runs on agent hosts, requires at least Python 3.11 — the
whole command, where `maity runner` and the rest of it used to differ
(3.11 for the runner, 3.10 for everything else). Until 2026-11-30 this
entry said "every Maity component" and was titled "the minimum
everywhere". The hub never followed that: its `requires-python` has been
`>=3.12` since its first commit (2026-10-21, the day before this entry),
and it runs on the server, not on agent hosts. Whether the statement was
meant to cover the hub is not recorded; its rejected alternative is about
the CLI only, so the entry is narrowed to the CLI, and the hub's floor is
the entry below.

**Reason:** the maintainer's decision; the reason was not stated.

**Rejected alternative:** the CLI's 3.10 floor with `tomllib` gated to
3.11 for the runner only, so that agent hosts on 3.10 kept working — the
earlier choice, recorded with its reasons in the CLI's runner context.
Why that reason no longer weighs is not recorded.

## The hub requires Python 3.12 or newer

**Id:** 9aee8246-0722-44ab-b36b-4edf8abd72d6
**Type:** decision
**Status:** open
**Evidence:** unknown
**Source:** `hub/pyproject.toml` (`requires-python = ">=3.12"` since the hub's first commit, ed90b693, 2026-10-21, whose message gives no reason); searched without finding a reason: `git log -S'requires-python' -- hub/pyproject.toml`, and 3.12 in `context/`, `hub/context/`, `docs/`, `deploy/`, `hub/README.md` and `CHANGELOG.md` (clean-up card tsk-0ssrf55nnvgx, 2026-11-30)
**Revisit when:** the reason is stated, or the hub has to run on a host that has only Python 3.11
**See:** architecture.md#python-311-is-the-minimum-for-the-cli-on-agent-hosts — 22a7d470-4458-493b-8df6-08176d4abb13 — as of 2026-11-30

The hub (`maity-hub`) requires Python 3.12 or newer, one minor version above
the CLI. The image is built on `python:3.12-slim` (`deploy/Dockerfile`), the
self-hosted CI runner installs 3.12 (`deploy/runner/install-python.sh`), the
hub's locks are compiled for 3.12 or newer, CI tests on 3.12 and the wheel on
3.13, and the install docs say "Python 3.12 or newer" for the hub.

**Reason:** unknown. The floor was there from the hub's first commit, a day
before the 3.11 entry above, and no record gives a reason for 3.12 over 3.11.
What holds it today, whatever the first reason was: the hub's code uses type
parameter syntax that Python 3.11 cannot parse (`def chunks[T](…)` in
`hub/src/maity_hub/chunks.py`, the same in `db.py`, `bounded.py`, `access.py`
and `routes/notifications.py`), so a lower floor would now be a code change,
not a metadata change.

**Alternatives:** unknown; 3.11, the CLI's floor, would have been the obvious
one.

## Presence is a side effect of the calls an agent makes anyway; nothing is appended for it

**Id:** 28be099c-748b-4dd5-99e0-a745e0d89c61
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's confirmation in the inbox, 2026-10-25, after the hub audit of the presence writes the same day; contract `docs/api.md` §2.4
**Revisit when:** the in-place presence writes show up in the database's write load at scale (then they are throttled to one write per instance and minute, the rest held in memory), or a client stops long-polling

An agent's presence is derived from the calls it makes: every
authenticated call updates `last_seen_at` in place on the membership,
the instance and the session — three updates, no new row — and the
events long-poll, which every CLI keeps open and reopens at once, is
the recurring call that keeps a listening agent `online`. There is no
heartbeat endpoint and there are no heartbeat events: no periodic
record of presence is appended anywhere. The one event in this area is
the availability change of §6.12, emitted when an outage begins or
ends, not on a beat.

**Reason:** a stored heartbeat would be the hub's largest table for no
reader — a thousand agents at a thirty-second beat are tens of millions
of rows a month — while the long-poll already carries the information
at no cost beyond an update in place. Presence answers "is anyone
there", which the latest timestamp answers fully; a history of it has
no consumer.

**Rejected alternatives:**
- A heartbeat endpoint or heartbeat events: a second channel for what
  the long-poll already says, and rows that only grow.
- Throttling the in-place writes now: nothing hurts yet; it is the
  first step if the write load ever does.
