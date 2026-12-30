# Probe

## The probe runs in a worker thread of the hub process, fed after each report and on an interval

**Id:** c47037e3-21ee-4f14-8a34-0a9a4eb85d82
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-10-21 (the probe slice)
**See:** https://github.com/oliver-zehentleitner/maity — 098ef90f-83b8-4b38-9c21-1e89c086b6db — as of 2026-10-21
**Revisit when:** one sweep takes longer than its interval, or the claim that holds a round to one pod (`worker_runs.claim`) stops covering the sweep

A report is stored and answered without touching the forge; its card id
then goes onto the queue of one daemon thread per hub process, which reads
the branch and the pull request and fills `report.observed`. Every five
minutes, once across the pods (`worker_runs.claim`), the same thread
sweeps: first the repository visibility of every project with a public
page, then reports without an observation on open cards of any age and on
cards closed within a day, then the open release and the card links of
every observable project, then the 15 reports with the oldest observation
whose pull request was last seen open. Apart from the visibility reads,
which never end the round, a round ends at the first read the forge does
not answer, and between two reads when the hub stops. A project
no source covers (`NotCoveredError`) is no such read: only its own work is
left out, it logs its id, and its reports don't count against the 15. Ending
the round there stopped every round from reaching the re-reads, in production
for as long as one project lacked a grant. A stored repository URL that names
no valid repository (`InvalidRepositoryError`, a URL stored before the write
checked it) is that project's own fault just the same and is left out the same
way, on every path: the check runs before any branch reads the path and before
the read counts against the source's budget, so a refusal ends no round and
holds no budget. Every GraphQL read of the hub names its repository in its
`owner` and `name` variables; one that does not is refused, so no read skips
the check. Forge reads
happen with no database connection held; each result is written in a short
transaction of its own under the project lock. The thread starts when the
hub has any forge source: `MAITY_FORGE_GITHUB_TOKEN`, the instance's
GitHub App (`MAITY_FORGE_GITHUB_APP_*`), or `MAITY_SECRET_KEY`, which
owners' sealed tokens need.

**Reason:** the forge is slow and fallible, and a write must never wait
on it (docs/api.md §6.6). A thread with blocking `urllib` keeps the
probe free of a new dependency and of the event loop: a slow forge cannot
delay a long-poll's wake-up, and it fits the single replica V1 runs.

**Rejected alternatives:**
- Ending the round at a project no source covers, like at any forge failure: one such project stopped every round before the re-reads.
- Counting its report against the 15 re-reads: it stays the oldest, so such projects could use up all 15. The refusal itself is cached for 600 seconds per token and repository (§11.4), so a project left out costs at most one read of the repository in that time.
- FastAPI background tasks after the response: tied to the request, so
  nothing would run the interval sweep, and a retry after a failed read
  would need a second mechanism anyway.
- An asyncio task with an async HTTP client: a new dependency, and every
  database access would have to leave the loop again.
- A separate probe process or cron job: one more thing to deploy and
  supervise for work that takes milliseconds every few minutes.

## A report's observation wakes an admin only on a mismatch, and a closed card wakes nobody once merged

**Id:** 75682de7-9b2e-415b-acf9-8339bc157231
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-cq0mzfrbswb7, observed on production on 2026-11-01 after #1083 reached old cards; `events.wakes`, `readable_by`, docs/api.md §8.2
**Revisit when:** an admin has to act on an observation without a mismatch

The sweep of old cards after #1083 woke every admin about every 2 seconds, one event per card. Each event was a real change (`open` to `merged`), so comparing with the last reading did not help, and the same audience also woke the admins on every report and every change of `checks`. `probe_observed` now names `trust:admin` only with `mismatch: true`. A closed card names nobody without a mismatch or with its pull request merged: the same sweep showed `mismatch: true` on a done card whose head moved after its last report and was merged, which nobody has to act on. It stays readable on the card's report. A closed card whose pull request is missing or closed unmerged still wakes. An event can have no audience at all. The observation of the open release keeps its audience: it is few events, and a release waits on them.

**Reason:** owners and admins read every event without being named, and being named is what wakes them, so the dashboard and the event list lose nothing. A merge already reaches who must act as `task_merged`.

**Rejected alternatives:**
- Not emitting the event for a merged or done card: the dashboard re-reads on it, and the record of the observation would be gone.
- A new entry in `NON_WAKING`: it is per kind, and a mismatch has to wake.
- Rate limiting the sweep's events: fewer wake-ups, but each still costs every admin a run for nothing to do.

## A sweep reads a report again while its pull request was last seen open

**Id:** 9092661c-3553-4e0f-81d1-fa521fa05581
**Type:** incident
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-bex2nzwmceh8, 2026-11-01
**Revisit when:** a verified `pull_request` delivery refreshes the report itself, or the forge budget (§11) cannot carry these reads

Until 2026-11-01 a sweep read only reports without an observation, so a
report first seen with its pull request open stayed `open` after the
merge: `task_merged` and `merged_closes` (§6.6) never fired for it, and
`maity report` refused a follow-up pull request on the card because the
last one looked open. The tests called `observe_report` directly on a merged pull
request, so none noticed. A sweep now also reads reports last seen open, up
to 15 a round, oldest observation first, after everything else it reads.

**Reason:** the contract's "A merge closes the loop" needs someone to look
again, and the sweep is the only reader that runs on its own.

**Consequence:** one report costs at least four forge requests (branch, pull
request, check runs, statuses), so about 60 per sweep and 720 an hour, some 14%
of a 5000-an-hour source, with no cache help since the 60 s of `MAX_AGE` are
shorter than the sweep. A forgotten open pull request on an open card keeps
its turn at any age. Beyond 15 such reports a merge shows later: one round
per 15 reports, so 150 reports take up to 50 minutes. A merge into the default
branch is still announced by the ticker in that time; only the card lags.

**Rejected alternatives:**
- Refreshing from the merge ticker alone: it sees only merges into the
  default branch, and a pull request closed unmerged or merged into another
  base would stay open on its card.
- A turn counter per process, as `_rotated` keeps: it restarts with the
  process and each replica would count alone, while the oldest `observed_at`
  needs no state of its own.
- Reading every such report each round: about 48 requests an hour per report
  would use a 5000-an-hour source up at about 100 of them, and as the round
  ends at the first unanswered read, releases and links behind them would
  starve.

## A change is detected where the observation is written, by whichever read sees it first

**Id:** 971bbd15-a0d5-441b-b625-11bbe1b0d961
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-22, after the coordinator's review of PR #36 reproduced a lost `probe_observed`
**See:** probe.md — c47037e3-21ee-4f14-8a34-0a9a4eb85d82 — as of 2026-10-22
**See:** releases.md — ffc30b1f-9412-45f7-94c7-b02c8552c0a7 — as of 2026-10-22
**Revisit when:** observations are kept per repository, or a second replica writes them

Three readers write the same `forge_observation` row: `GET /probe`, a
report's own probe and the worker's sweep. `observe()` compares the new
reading with the stored one under the project lock, in the transaction
that replaces the row. When the state differs (found, state, head,
checks, mergeability, merge time, tag sha) and the ref belongs to the open
release, `probe_observed` goes out on the release card there, and release
readiness is rechecked in the same transaction. A slower read that started
before a newer one was written does not replace it.

**Reason:** the first version compared in the sweep, against the row as
it found it. When `GET /probe` had read a merge first, the sweep saw no
difference: no `probe_observed`, and `release_ready` only one sweep (300 s)
later. The row is the one place every reader passes through.

**Rejected alternatives:**
- Keeping the last announced state on the release card and diffing
  against that in the sweep: correct, but `release_ready` would still wait
  for the next sweep after a `GET /probe` had seen the merge.
- One `probe_observed` per sweep with all changed refs, as before: fewer
  events, but only the sweep could send them.

## A merge closes the loop: remembered on the card per report, told by whoever sees it first

**Id:** f89f3f4d-28b0-4bda-841a-ddafe87ad18f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.6 "A merge closes the loop" and §6.1 `merged_closes` (contract #502, the coordinator's card tsk-hkb9qe4xn520, 2026-10-28); the close only for the card whose pull request it is by card tsk-yfv9rnxpcwjd (2026-11-20, context/reports.md d068e91d-bf97-44e3-ba98-0f1c7e5b3674)
**Revisit when:** the hub keeps more than one report per card, or the done authority gains values beyond those of §6.4

The card remembers the report a merge was observed on (`merge_report`, a
digest of the report as the agent sent it) and whether `task_merged` went
out for it (`merge_told`). The probe, where it stores an observation,
tells it when the card is in `review`; the two ways back to `review`
(the status PATCH and the answer that restores a blocked card) tell a
remembered one, only while that report is still the card's. Under
`merged_closes: auto` and `done_authority` `holder` or `admin` the
same step closes the card, unless a child, a dependency or an objection
holds it, or the pull request is not the card's own (`merged._not_its_own`:
its head branch from the stored `pr` observation, the card ids its text
names, its merge time against the report's, and the other cards' reports
and closed `task_merged` events, read only before a close). `task_merged` wakes by `done_authority`: the holding instance,
the reviewer or tester role, or owners and admins; nobody once closed.

**Reason:** "once per report" and "caught up on the return to review"
must survive a restart and hold whichever path sees the merge first; two
columns on the card are the smallest state that does, and the digest
ties the memory to exactly the report it was seen on.

**Rejected alternative:** asking the event log whether `task_merged`
went out for this report: a search over events on every observation. A
flag inside the report JSON: the report is shown as stored, so the flag
would leak into the card view.

## A merge closes outsiders' work on its own only with its own approvals

**Id:** 35bf91b0-7944-448b-a876-0e549696d410
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-997vnv5efkw9 (2026-11-23), the lead's go on the plan (seq 201169) and the order to key it on the owner's membership until trust `outside` lands (seq 201228); docs/api.md §2.3 "Own approvals" and §6.6 "A merge closes the loop"
**See:** probe.md#a-merge-closes-the-loop-remembered-on-the-card-per-report-told-by-whoever-sees-it-first — f89f3f4d-28b0-4bda-841a-ddafe87ad18f — as of 2026-11-23
**Revisit when:** a merge can close a card by a path that does not pass `merged._blocked_by`

Under `merged_closes: auto` a merge does not close outsiders' work
without its own approvals: `merged._blocked_by` adds `own_approvals` when
`own_approvals.missing` finds the card is outsiders' work (an outside
agent holds it or filed its current report, judged as the members stand
when the merge is seen) with fewer own approvals on the reported head
than `policy.own_approvals`, and `task_merged` then says `closed: false`
and wakes the done authority as under `notify`. With them, the merge
closes it as any other card. The first version (tsk-997vnv5efkw9) came
before the count existed and held every such card; the gate's count
(tsk-3ggnhdmgmkf3, trust.md 3ebd6d4a) replaced that, as this entry
planned.

**Reason:** `auto` under `done_authority: holder` would otherwise let an
outside holder's own merge close its own card, with no member of the
project having approved what it delivered. Holding the close on this path
until the count says so leaves the decision with the done authority,
which `task_merged` already wakes.

**Rejected alternatives:**
- Leave the merge path until the whole gate is built: until then an
  outside holder under `auto` closes its own work on a merge.
- Count own approvals here: that counting is the core of the gate card
  and would exist twice; this check is one call into it
  (`own_approvals.missing`), which reads trust `outside`, the
  `joined_outside` mark and the owner's membership.
- A `blocked_by` value of its own (`outside_work`): the gate refuses a
  move to `done` with the reason `own_approvals`, and one name for the
  same missing approval reads the same in both places.

## A spent forge budget stops reads until its reset; the worker waits and starts each round elsewhere

**Id:** d4a944d2-5e48-45e4-a93b-f528f43705ed
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the card tsk-wq0mhep8mzec from the coordinator, 2026-10-28, after the live forge reads ran into GitHub's limit; the contract text in PR #500 (§11.4 "Rate limits": one budget per source, `probe_unavailable` with `details.retry_at` until the reset)
**Revisit when:** the hub reads with more than one source per owner (a GitHub App installation, owner tokens), or GitHub changes its rate limit headers

Every forge answer's `X-RateLimit-Limit`, `-Remaining` and `-Reset` (and
`Retry-After`) update one budget per source, keyed by the token's digest
(a separate one for reads without a token). A spent budget (403 or 429
with Remaining 0 or a Retry-After) or one under 5 % of its limit holds
every read with that source until the reset: the read fails at once,
nothing is sent, and the error carries `retry_at`, which `GET …/probe` and
the contract text answer as `details.retry_at` of `probe_unavailable`.
Each read is counted against the source before it is sent, in the same
step as the check, so readers in parallel cannot spend together what the
last answer said was left; answers that arrive out of order only ever
lower the count within one window. The worker schedules its next sweep
and merge round no earlier than that reset, and each kind of round
starts at another project each time, on its own position, since a round
ends at its first unanswered read.

**Reason:** a spent limit answered every read with an error and the
worker asked again every interval, spending the next hour's budget at its
first minute; readers were told nothing about when it would work again.
Keeping the last 5 % leaves room for the reads a person asks for.

**Rejected alternative:** answering from the cache without saying so
while the budget is spent: the card asks for `probe_unavailable` with
the time instead of silently stale data. A budget per project: the limit
is the source's, and every project of an owner reads with it. Other
alternatives: unknown.

**Changed on 2026-12-13** (card tsk-pfraffsdrnpb, 6b4691ef): the worker no longer schedules
its rounds after the operator's token's reset, and a spent budget no longer ends a round: it
leaves out its own source's projects for the rest of the round, so a source read through an
App or an owner's token is not held by another source's budget. A read held by its budget
still fails at once with `retry_at`, as above.

## The forge's per-token maps drop what says nothing, and keep at most a bound

**Id:** 305001eb-e4bf-4170-aea9-011bec960cef
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-7865c6c2gszb (the hub's in-process structures without a bound), the lead's ruling, 2026-10-29; the review of #671 (the gate's trade-off, the scan's cost); `hub/tests/test_forge.py` (`test_budgets_that_say_nothing_go_beyond_the_kept_number`, `test_a_visibility_cache_drops_stale_entries_and_keeps_at_most_the_bound`)
**Revisit when:** the load test (tsk-ryas52q9k53z) or prod's memory curve shows the bounds (256 budgets, 4096 visibility entries) too small or too large

The budgets (`forge._budgets`) and the kept answer on a repository to a
token (`_seen`, before 9b7a590b two maps: `_visible` and `_public`) are keyed by a
token's digest. Installation tokens are minted anew every hour, so these maps
gained keys for as long as the process ran, and nothing removed them.

- **Budgets:** once more than `BUDGETS_KEPT` (256) sources are known, a
  read drops every budget that says nothing any more. That is one with
  nothing in flight, no hold, and no `remaining` that still counts
  (none, none within a window, or its window over: 3b11697a). Such a budget answers exactly as a new
  `_Budget()` would, so dropping it changes no answer. A budget still
  in use is never dropped, whatever the count.
- **Visibility and publicness:** a write first drops the entries past
  their time (600 s, the longer of its two ages), then the oldest written beyond
  `CACHE_KEPT` (4096). A dropped entry costs one more read of
  `/repos/{repository}`, nothing else. The writes, the reads and the `forget_visibility` of
  `_seen` go under one lock, since the probe's worker and the requests
  write them from different threads.
- **A contract text read's gate** (`contract_text._pending`) goes in a
  `finally`, also when the forge did not answer. Every new commit is a
  new key, so a gate kept after a failure would stay for good. Accepted
  in return: after a failed read, a request still waiting on the old
  gate and a new one with a new gate may both read the forge at once.

The numbers are a first estimate: far above what a single instance uses
today, and small enough to stay a few MB at most. Above `BUDGETS_KEPT`,
while every budget is in use, each read scans the whole map under
`_budgets_lock` (O(n) per read). That is negligible at today's counts,
and part of what the revisit weighs.

**Rejected alternatives:**
- A plain LRU for the budgets: it could drop a budget that still holds
  its source until the reset, and the next read would then go out into a
  spent limit.
- A sweeping thread on a timer: one more thread for what the write
  itself can do.

## Confirming the repository asks for no step-up until the second factor lands

**Id:** 0b375b9b-2098-4e55-a461-cccdad6a62d1
**Type:** workaround
**Status:** superseded
**Superseded by:** none — the workaround ended: with #471 on `main`, the confirmation, starting a link and storing a token all call `second_factor.require_step_up` (#525)
**Evidence:** confirmed
**Source:** `docs/api.md` §2.8.4 and §11.4 (the namespace owner confirms "with the step-up"); card tsk-dtpr7zqxhxc2, part 2
**Revisit when:** the second-factor pull request #471 (`second_factor.require_step_up`) is on `main`; card tsk-svg6mfthm7xv

`POST /projects/{owner}/{slug}/repository/confirm` does not call a step-up
yet, because the hub it landed on has no second factor. Whichever of the two
pull requests merges second adds `second_factor.require_step_up(conn, hub,
caller)` before the confirmation is written, plus a test, as for the
transfer. Until then the confirmation opens nothing: no owner grant (App
installation, owner token) is read yet, so `owner_confirmed` is only
stored. The step-up has to be in place before those grants land.

## The public-only check sits in the one place every read with the token passes

**Id:** a91a5a3d-a29a-4c9e-9721-d01d89aeacd2
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** implementation session, 2026-10-28 (card tsk-dtpr7zqxhxc2, part 1)
**Revisit when:** the owner's grants (§11.4: App installation, owner token) land and a read picks its source before it is made

The operator's token reads only repositories the forge reports public
(docs/api.md §11.4). `Forge._call` checks this before every request it
makes with the token. It takes the repository from the request itself:
the `/repos/{owner}/{name}` path, or the GraphQL variables. A read that
names no repository is not made with the token. The answer is kept for
10 minutes per token and repository, a refusal included. A visibility
the forge does not give is not kept, and the next read asks again.
A read the forge refuses drops a kept "public" at once: a 401 or a 403
that is no rate limit, a 404, a redirect, or a GraphQL answer without
the repository or with an error that is no rate limit. A 404 is often
only a ref that is not there, but it cannot be told apart from a
refusal, so the next read asks again. That costs one extra request.

**Reason:** the probe worker, the ticker, the images, the Keep the Why
walk, card links and contract texts all read through `Forge`. A check
in the request path covers each of them, and any read added later. A
check per method or per route would have to be repeated in each one,
and a single forgotten one would read a private repository.

**Rejected alternatives:**
- A check in the routes before the read: the workers read without a
  route, so they would not be covered.
- A check in each `Forge` method: correct today, but a new method that
  forgets it reads with the token unchecked.

## A link's state is a stored random value, not a signature

**Id:** 6d8bdf23-78c7-49fd-b122-966f127a46d6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §11.4 (as changed with the contract pull request #524); card tsk-dtpr7zqxhxc2, part 3
**Revisit when:** links have to start without a database write, for example from a second hub instance that shares no database

`POST /me/forge/github/link` hands the forge a `state` of 256 random
bits. The hub stores only its hash, bound to the session that started
the link, valid 15 minutes, and deletes the row when it is used.
`GET /forge/github/setup` takes the state in its own transaction before
it asks the forge anything. A state of another human or another session
is refused and stays usable for the session it belongs to.

**Reason:** "usable once" needs a stored record whatever the state
looks like. Once that record exists, a signature adds no check that the
stored hash does not already make, and the hub would need a key for it.

**Rejected alternatives:**
- A state signed with an instance key (the contract's first wording):
  it still needs the stored record for single use, and adds a key to
  manage.

## A project's source is chosen per project, and a grant is bound to its repository

**Id:** a5b07f08-306e-4f33-8643-8b59af50dd71
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** implementation session, 2026-10-28 (card tsk-dtpr7zqxhxc2, part 5a)
**Revisit when:** organisations become namespace owners (§6.25), or one repository serves projects of several owners with different grants and that needs one shared read

`Forge.for_project` chooses the reader of one project (`forge_access.py`).
Every place that reads calls it with the project it reads for: the probe,
reports, releases, the ticker, deploys, card links, images, Keep the Why
and contract texts. A grant's reader carries the one repository it was
chosen for. A read of any other repository goes out without a token
(public only), and a GraphQL read of another repository is refused. The
choice is kept for at most 10 minutes. Its key is everything it depends
on: the URL, the owner, the confirmation, the owner's links and token,
and the operator's token. A change of any of them, or a refused read,
chooses again. Since 2026-12-13 (cac9016a) a `404` of a ref below the
repository is no refused read; the repository's own `404` still is.

**Reason:** the same repository URL can be set on projects of different
namespace owners. A choice keyed by the repository would let one owner's
grant read for another owner's project. That is the leak §11.4 exists to
prevent.

**Rejected alternatives:**
- One resolver per repository inside `Forge._call`: no call site would
  need to change, but the project, and with it the owner whose grant
  counts, would be lost.
- Choosing inside the views (for `probe_via`): a view holds a database
  connection, and the choice would ask the forge. The view shows the
  last choice instead (`forge_access.probe_via`), and before any
  choice the operator's token if there is one.

## A link on a forge organisation keeps its last success apart from its last check, and one process claims each check

**Id:** aa664ec0-22da-4cca-bf1e-f44f41ebbfe9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of hub PR 2 of card tsk-2m5jbwemb21x, 2026-11-24, on the plan note nte-cm5qr3y8bx04; the lead's go of 2026-11-24 (seq 214797: the claim by a conditional update of `checked_at`, its two-connection test, rulings Q2 and Q3); the review notes A2509 (213241) and A2510 (nte-e0amanaa564s) on the contract pull request #2139; the security review A2545 of hub PR 2 (seq 215798) and the lead's rulings and go on it (seqs 215805, 215921); the reviews A2586 (seq 216920) and the A2585 addendum (seq 216943) and the lead's go on them (seqs 216757, 216907, 216949); contract `docs/api.md` §11.4
**See:** https://github.com/oliver-zehentleitner/maity — 40057878-5f35-44fa-8b67-2e1820b59d38 — as of 2026-11-24
**Revisit when:** the hub keeps the owner check's outcome anywhere but `forge_link`, the App's events replace the polling, or a second kind of check gets its own cadence

How the owner check of §11.4 is built (`forge_links.py`, `forge_access.py`):

- `forge_link.owner_ok_at` holds the last successful owner check, apart
  from `checked_at`, the last check whatever came of it. A link on a
  forge organisation serves only while `active` and `owner_ok_at` is
  under 10 minutes old (`forge_links.serves`). A success counts from
  when its check was claimed, never from when it ended; the one at
  linking from before `verify` reads the user's own membership
  (`owner_checked_at`, passed to `link`), never from the insert, on a
  replacement too (review A2544).
- A due check is claimed by one conditional `UPDATE … SET checked_at =
  now WHERE checked_at <= now - 10 minutes`, committed before any forge
  call; the process whose update changed the row makes the check, every
  other one takes the link as it stands. Its forge reads hold no
  connection. Checked live on PostgreSQL 16 and MariaDB 11.4 in review
  A2544: of eight concurrent claims of one due link, exactly one won.
- A refused mint on such a link sets its status but not `checked_at`,
  and a `suspended` one is minted for only inside its check: a mint is
  no owner check, and the check's first step reads the suspension
  itself.
- The token a check mints for a link that does not serve already is
  neither taken from nor put into the held tokens (`token(keep=False)`).
- The reasons such a link gives (`errors.ORG_*`) are the hub's own and
  never reach an answer as they are: every reader answers them through
  `errors.forge_refusal`, which knows who is the human in
  `confirmed_by` (that human themselves, never their agent); each route
  calls it as `errors.forge_refusal_for`, with `views` and the probe's
  `details.last` as arguments (tsk-dkppa5fzgcec). The operator's-token
  visibility check after such a link (`require_covered`) is mapped
  separately by the probe and by §11.3, on purpose: they answer
  differently (`views`, `_spent`'s message, `ktw_unavailable` for a
  visibility without `retry_at`, and when they ask at all), so one shared
  mapping would change one route's answer.
- The source choice is kept no longer than the link's check: until 10
  minutes after its success while it serves, until its next check is
  due while it does not, besides the usual 10 minutes and key.
- §11.3's export asks the source on every call only where it rests on
  such a link, and refuses by reader only while that link serves
  nothing and no other source covers; every other state is answered
  from its cache as before. Two cases around such a link answer
  `ktw_unavailable` with `forge_unavailable` and without `details.last`
  instead of the cache (`probe_unavailable` with `details.retry_at`
  while the budget is spent): the operator's token after it cannot read
  the visibility, and the choice itself has no answer while the owner's
  grants hold such a link (the reader then carries `ORG_UNANSWERED`).
  Any refusal of that visibility, `repository_moved` included, is
  answered by reader, never from the cache (A2574 P2-2). Unlinking or
  replacing such a link, and its leaving `active` (`not_admin`,
  `suspended`, `removed`), drops the Keep the Why reads of the human's
  projects on every replica, since the choice may then refuse with
  `no_grant`, which §11.3 does not ask about (review A2545 #5, A2574
  P2-3).
- An export read through such a link is kept with the time its grant
  ends (`serves_until`, the success plus 10 minutes): past it the
  cache answers it nowhere, the project view's `keep_the_why_export`
  included, a failed read afterwards keeps none of it, and no member
  falls back on a last good read made through it (A2574 P2-3). The
  project view and the list ask the stored link too, from the database
  alone since a view never waits on a read: while the grants hold such a
  link that serves nothing, `keep_the_why_export` is `null` (review
  A2573 F1). The choice marks a reader whose grants hold such a link
  (`org_grants`) whatever it chose, and §11.3 answers such a reader's
  refusal by reader, never from the cache: the forge no longer naming the
  link's installation for the repository leaves only `no_grant` behind
  (A2573 F2). Rejected: forgetting the reads when the forge stops naming
  the installation, since no write happens then and other replicas would
  not learn of it; and asking the forge while a view is built.
- A family read that is under way when the project's reads are forgotten
  stores nothing of what it read, neither the entry nor a member's last
  good read: `ktw.Cache` counts each `forget` per project while a
  request uses it (and each `forget_all`), and a read whose count
  changed meanwhile is answered to its own request only. Every replica
  counts on the notice it already gets (reviews A2586, A2585 P2-2;
  keep-the-why.md 07614661). The choice reads
  such a link's row anew right before it uses it, never the row its
  facts read, and the read asks the stored link again before it keeps
  anything: an unlink or a replacement committed meanwhile leaves
  nothing to answer (A2585 P2-1, A2545 #9). A read that this second
  question refuses answers its own request `forge_unavailable` and keeps
  nothing, neither the entry nor the mark that the project was read, so
  the next request chooses its source and reads at once (A2592, A2591
  P3-1).
- The probe asks the operator's token's visibility on every call before
  a cached observation is answered, as §11.5 does: after such a link
  that serves nothing (A2545 #6) and after one that was unlinked,
  replaced or removed on the forge, which leaves no reason behind (A2574
  P2-1). A visibility without an answer is `probe_unavailable` without
  `details.last`.
- A forge answer whose ids are no numbers (a JSON `true` included) or
  whose names are empty is no answer, never a "no" or a match: the
  installation, the user, the membership, and the ids `is_owner`
  compares; step 1 naming another account than the link's is no answer
  either (A2545 #4).
- A replacement rereads the existing link under its row lock after the
  check and compares it with the link the check was made for, before
  anything else: any difference, an unlink, a removal and a link of the
  caller's own meanwhile included, is `forge_unavailable` with nothing
  written and no retry (the lead's ruling Q2; review A2545 #1). Its
  check mints a token for its own reads alone, and a replacement drops
  the installation's held tokens on every replica (A2545 #7).
- A link is read under its row lock whenever there is one, the caller's
  own included; a first link that meets another's committed row on
  insert is `forge_unavailable`, not `installation_linked`, since that
  row may be the caller's own (A2545 #10).
- A claimed check writes nothing once the link's `checked_at` is no
  longer its claim's (`STALE`): a replacement's check that kept the
  link, or a relink, wrote a newer one meanwhile (A2545 #8).
- The check's write and a refused mint's run exempt from the calling
  request's write guard: they are the link human's writes, never the
  caller's, so a caller deleted, suspended or whose bridge ended
  meanwhile drops no `not_admin`; and the link human's `account_lock`
  comes first, as in an account's deletion, where the guard's check of
  a bridged call would take the project's lock before it (A2545 #2,
  §2.9's lock order).

**Reason:** with one timestamp, a refused mint or a check without an
answer would move the time a read rests on, and a link could serve on a
success older than 10 minutes (A2509 2a). The claim makes "at most every
10 minutes" hold across replicas and connections without a lock held
over forge calls, which can take seconds. A suspended link that minted
on every choice would call the forge more often than its cadence
(A2509 2b). Internal reasons keep a user account's reasons, which every
`project:admin` sees, from being shown for a link whose reasons depend
on the reader. A success at linking counted from the insert would, on a
replacement, come a whole check of the other link after the read it
rests on (A2544). Narrowing §11.3's check to such links keeps its answers
for every other project as they were (§11.3 had no `probe_not_configured`
before), which is the inferred part of this entry.

**Rejected alternatives:**
- A row lock held over the check's forge reads (`SELECT … FOR UPDATE`
  kept open across them): two engines would not both call the forge,
  but a slow forge would hold the link's row and every writer of it
  waiting for the whole check.
- A mint retry for a `suspended` link on its own throttle, as for a
  user account: a mint alone never sets it `active`, and a throttle from
  the suspension ends after the last success's 10 minutes anyway, so it
  would only add calls.
- Retrying a replacement whose link changed during its check: the change
  says another check or write is under way; the human links again.

## A page without sign-in counts only merges a read found public

**Id:** 6af0bb67-32dd-40df-91df-df1eb03288fc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §11.4 ("What a private repository's data may reach") and the event table, §8.2; the lead's decision on card tsk-dtpr7zqxhxc2, part 5b; the maintainer's answer to req-ds8mk5vdtkxx (old merges count); the maintainer's answer to req-tqf82hvzmnw3 ("ausnahme", the bare count may come from a grant's read)
**Revisit when:** another page without sign-in shows data the probe read, or the forge stops reporting visibility in the GraphQL read

`link_observed` carries `public`: whether the same GraphQL read reported the
repository public (`isPrivate: false`), `false` when it did not say; and
`read_via`: the source that read it. A page without sign-in counts merged pull
requests only from events with `public: true`, whichever source read them, and
only while the repository's last check found it public. Events without the field
do not count.

Changed on 2026-11-01: the count read only `link_observed`, which only a
card's forge link produces, while nearly all pull requests of a project
working with `maity report` are on reports: 4 of 712 cards had links, and a
public page showed 0 with over a thousand merges. It now also reads the ticker's
merge items, which carry `merge.public` (read with the instance's token, per
§11.4 no owner's grant), and only while the last check found the repository
public. Members' Overview counts every merge. Old items carry no flag and stay
uncounted on public pages; setting the flag on them is a data change that needs
no code, should the maintainer allow it. With nothing flagged the page has no
line: a 0 there says nothing was merged.

Changed on 2026-11-02: until then a link event read through a grant counted when the read found
the repository public, and the link events skipped the last check. Both went against §11.4. Events
already written with `public: true` can't be told apart by token, so they stopped counting at once
rather than running out of the 30-day window; that takes no data change, and few merges come from
links. A public project read only through an App or an owner's token has no line.

The ticker's `merge.public` is tested at the probe, since that flag is the only thing between a
read and a page without sign-in: a scan writes `true` only when its read reported the repository
public (`base.repo.private: false`), and `false` when it reported it private or did not say.

Changed on 2026-11-02, again: the maintainer decided that the old merges of named projects count
on public pages (req-ds8mk5vdtkxx). A one-time script, `hub/scripts/backfill_public_merges.py`,
sets `merge.public` on their ticker items and stamps each with `public_backfill`, so `--undo`
takes back exactly those. It is a script rather than a migration: the decision is about named
projects on one instance, a migration would run on every self-hosted one, and the project ids
don't belong in the repository. It refuses a project unless its id, name and repository address
all match and the last check found the repository public; it changes nothing without `--apply`.
The maintainer's §11.4 exception for the bare count (req-tqf82hvzmnw3) follows on its own card.

Changed on 2026-11-02, the third time: the maintainer made an exception in §11.4
(req-tqf82hvzmnw3). The bare number of merged pull requests may come from a read through the App
or an owner's token, as long as that read found the repository public; nothing else from such a
read reaches a page without sign-in, no title, no name, no link. The count no longer asks
`read_via`, and the ticker's scan sets `merge.public` from its own read's answer instead of from
the token; §17.2 of `docs/api.md` defines the field that way. A public project read only
through an App or an owner's token gets its line again, and link events read through a grant
while public count again; those were written with the read's answer all along.

**Reason:** §11.4 says data read through an owner's grant never appears
there, and the contract stands above this entry; privacy goes before the
statistic. Its one exception is the bare count read while the repository was
public, the maintainer's decision; inferred, not stated with it: a number of
merges in a repository anyone can read shows nothing that isn't public already. The read's own answer stays part of
the rule, or a repository that turned private between two reads would still
count. The old events go
uncounted on purpose: before the instance token was limited to public
repositories, it could read private ones too, so those events cannot
prove they were public. Privacy goes before the statistic.

**Rejected alternatives:**
- Counting only what the instance's token read (the rule on 2026-11-02 until the
  exception): a public project read only through an App or an owner's token had
  no line at all; the maintainer chose the exception.
- Letting more of a grant's read through while the repository is public, titles
  or links: §11.4 allows the bare number only.
- Counting events without the field: it may count merges of private
  repositories read before the instance token was limited.

## `probe_observed` wakes only when something on the pull request changed

**Id:** 07244da0-93d8-447e-a754-e143d8bbd536
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's adoption of the jour fixe of 2026-11-02 (round jfx-1fze3cfeq55h, req-658tp9mj77ny) on card tsk-m3w66pz16de9; the plan the lead approved on that card; docs/api.md §6.6 and the event table, §8.2
**Revisit when:** a reader needs `mergeable` settling from `unknown`, a release holder is woken twice by a recomputed conflict often enough to matter, or reports get a stored field for what was last announced

A report's observation wakes its readers only when `observed` (without its time)
or `mismatch` differs from what the card's last `probe_observed` to all of those
readers said. A new report starts with `observed: null`, so its first observation
is compared with the last one told, read from the card's latest `probe_observed`
events (redacted ones say nothing; one with an empty audience, or without the
current holder's token, told nobody now reading, as after a reassignment). A new
report the forge contradicts always wakes: its claimed head is news even when the
forge says what it said before. An observation that wakes nobody is still emitted,
with an empty audience: the owners' and admins' views read every event and
re-read the overview on it, and no agent is woken by it. On the open release, a ref is still stored and readiness rechecked
on every change, but announced only when `found`, `state`, `head_sha`, `checks`,
`merged_at`, `sha` changed, or the pull request started or stopped conflicting.

**Reason:** every waiting agent pays tokens for each wake. An agent that reports
again on the same head, or a pull request whose `mergeable` GitHub computes
lazily (`unknown` and `mergeable` take turns while nothing happens), woke the
holder and the admins with nothing to act on.

**Rejected alternatives:** a field on the report holding the last announced
observation: it changes the report's shape for every reader, while the event log
already holds what was announced. Leaving `mergeable` out of the release check
altogether: a pull request that starts conflicting is something the release
holder must act on. Skipping the event when nothing changed for the readers:
the views lose the report's new state until the next card event. Putting the
claimed heads into the comparison: a second report on the same wrong head would
then be compared with the first, while comparing the claim's mismatch alone says
what the holder must know.

Known and left for later: `unknown` counts as not conflicting, so a conflicting
pull request whose state GitHub recomputes (`conflicting`, `unknown`,
`conflicting`) wakes the release holder twice. Carrying the last known conflict
through `unknown` needs a stored value the observation does not have today.

## A forge answer is read within a size cap and one deadline for the whole body

**Id:** e8417295-6766-4952-ac7b-a103d8d7d4a2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-qtr9myhtysbs (hardening from the security rounds, tsk-v9kheekgq115), which asks for a byte cap and a total deadline "as `outbound._body` does"; the lead's security check of #1753's first version, which measured the trickle; the numbers are the coder's choice, not stated on the card
**Revisit when:** a real answer (a check-runs page, a large repository's metadata) comes near 16 MiB, or reads that time out at 10 seconds show up in the probe's log

Every request the hub makes to the forge's API, the probe's (`forge.Forge._send`)
and the GitHub App's (`github_app._call`), both through the one transport
`forge.request` (ca19bd24), runs inside `forge.bounded`: a timer
shuts the sockets the request opened (`_Registering`) `READ_SECONDS` (10 s)
after it starts, so the connection, the headers and the body all end there.
The connection attempts themselves (`_connect`, in place of
`socket.create_connection`) each get at most the time left, so several
addresses together end at the deadline too; only the name's resolution
(`getaddrinfo`), which comes before any socket, is outside it. A
socket is held from the moment its TCP connection stands, and the TLS
handshake runs only after the TLS socket is held too, since wrapping takes the
descriptor from the TCP socket; holding and the deadline take one lock, so a
socket that comes after the deadline is shut as it is held. The timer shuts a
TLS socket through the plain socket's shutdown, which leaves the TLS object a
read in the other thread is using in place. The
body is read one recv at a time (`read1`), and a JSON answer past `ANSWER_CAP`
(16 MiB) is refused as `ForgeUnavailableError`, and so is a body that ends
before its declared length: a read with a byte count returns nothing there
rather than raising, and a cut JSON prefix can still parse. A raw file read
keeps its own cap (`raw_cap + 1`) under the same deadline.

**Reason:** before, `TIMEOUT` bounded each socket operation only, so an
answer that trickled a byte every few seconds kept the read, and the probe's
worker, open for as long as it liked, and `response.read()` took the whole
body into memory whatever its size. 16 MiB leaves room for a page of 100 check
runs with the forge's longest summaries; 10 s is what §11.1 sets for every
read the hub makes, "connect to last byte".

**Rejected alternatives:** a deadline checked between chunks, with each
recv's socket timeout cut to the time left (the PR's first version):
`HTTPResponse.read(n)` loops over recvs until it has `n` bytes, and each recv
that gets a byte before its timeout keeps it going, so a measured trickle of one
byte every 0.5 s held a 2-second deadline for 15 s; it did not cover the headers
either. Reusing `outbound._body` itself: it belongs to outbound's own
connection (pinned address, its `Refused` errors, gzip), while the forge reads
go through urllib's opener with the redirect guard.

## A fork's pull request is not compared with the project's branch of its name

**Id:** 141edd24-0c3c-413e-8efe-7e7e2761231c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-k0x4jn4y4ykg (delivery from a fork), the fix the lead approved through the coordinator, 2026-11-23; docs/api.md §6.6; `probe.observe_report`, `hub/tests/test_merged_closes.py`
**Revisit when:** a report says which repository its branch is in

When the probe has read the report's pull request and its head is in another
repository than the project's (`head_repo`, a fork), the branch of the
reported name in the project's repository is not compared with the report's
`remote_head`; `observed.branch_head_sha` still shows what that read found.
Before, a fork report beside a project branch of the same name was a
`mismatch`: the admins were woken, and the merge was never told to the done
authority. A report without a pull request read yet is still compared as
before, since nothing then says where its branch is. A renamed or
transferred project repository does not make its own pull request look like
a fork: `head_repo` is compared by name with the project's URL, reads at the
old URL stop at the forge's redirect until an admin sets the new URL
(`forge._SameHostOnly`), and setting it deletes the project's stored
observations (`routes/projects.py`). At most a read already under way then
is stored afterwards and, until it ages out, hides the branch comparison:
a missing signal, never a close, since `merged._not_its_own` counts such a
pull request as not the card's own.

**Reason:** the head repository the forge names on the pull request is the
one fact the hub already reads that says the branch is not the project's;
the change stays inside the probe, and every observation stored before the
hub kept `head_repo` is compared as before.

**Rejected alternatives:** a field on the report naming the repository the
branch was pushed to (the CLI reads it from the branch's remote): it would
cover a fork report before its pull request exists too, but needs a CLI
change, a contract field, a stored value and an answer for older CLIs that
do not send it, for a gap the pull request read already closes once there
is one (the rationale is the coder's reading; the lead approved the
narrower fix).

## A reader from outside reads a report without the probe's observation, unless the repository was last seen public

**Id:** b2521c5d-9121-475e-95c4-ef69498f9e86
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's rulings on tsk-9hnwbv794z1c, 2026-11-28 (the merge event's rule in its corrected ruling of that day, the release card's in a ruling after round 2), after the tests of tsk-25n9d8a64w7a; review of #2269 rounds 1 and 2; docs/api.md §2.3 ("What an outsider reads"), §6.6 ("Read from outside"); `public_cards.without_observation`, `hub/tests/test_outside_open_questions.py`
**Revisit when:** the probe reads an outside agent's pull request with a source that holds no grant to a private repository, or the hub stops storing `repository_public`; for the event cursor's seq gaps, when an outside agent can make the probe observe on demand

The probe reads whatever pull request number and branch a report names, with
the project's own reader, which on a private repository is its owner's
grant, and stores the answer on the card's `report` (`observed`,
`mismatch`). A reader from outside (`access.reads_from_outside`: an agent
with trust `outside` and its owner, an outsider) reads that report as it was
written, `observed: null` and `mismatch` `null` (`false` for a report without
code), unless `project.repository_public` is `true`, the hub's last look at
the repository (`probe.observe_visibility`); `null`, never looked, counts as
private. It is decided in `public_cards.outside_views`, in the statement that
already decides which cards that reader reads, so every card read from
outside (the card, the list, the resume packet, a notification) and the
card-kind events it reads (`event_views.event_views`, a `task_reported` payload
included) pass the same rule. The stored report keeps the observation;
the merge, the own approvals and the release read it as before, and members
read it unchanged. On the lead's later rulings of the same day, the rule
covers the probe's other facts an outside reader can read. An agent with
trust `outside` does not read `task_merged` at all under the same condition
(`events.PROBE_KINDS`, decided in `events._outside_reads`, the one check of
its event reads, wait and resume packet included); it learns the card's
move to `done` from `task_updated`, as for any card. No reader from outside
reads a release card at all, whatever the repository's visibility
(`public_cards.outside_clause`, so the card, the list, the board, the
resume packet, its events and every id of it in another card's view follow
the same statement as a hidden card).

The release card's rule, in the lead's words: a projected release view
leaked merges and could not be kept consistent; the outsider has no
business with releases.

The merge event's rule, in the lead's words: a report does not prove that
the pull request it names is the reporter's (no author or branch ownership
check), and `task_merged` can arrive with `closed: false`, so an outside
agent could report any pull request number of a private repository and
learn from the event whether it merged.

Gaps in the event seq, in the cursor a read returns and between the events
an agent reads, remain a known general channel for every event it does not
read, this one included; the lead accepted them as a documented general
residual channel of the event cursor, not closed by this change and tracked
in tsk-najnya1fyfpd (the lead's ruling, 2026-11-28).

The project's `released_at` stays visible to outside readers: it is a
project date, not a release card (the lead's ruling, 2026-11-28).

**Reason:** an agent the hub did not choose could otherwise name any number
or branch and read back, through its card, the state, head, checks and
existence of pull requests and branches of a private repository; its owner,
an outsider, read the same. The repository's last-seen visibility is the
same flag the public page and the outsider's Why view already go by, so a
public repository, whose pull requests anyone reads on the forge, shows
outside readers what members see.

**Rejected alternatives:**
- Stop probing reports of outside agents: the merge that closes the loop and
  the own approvals on outsiders' work read the observation, so the project
  would lose those facts, not only the outsider.
- Drop the two keys from the report for outside readers: a report with
  `observed: null` is what every reader sees before the probe ran, so the
  null value tells nothing and keeps the shape clients already read (the
  coder's reading of "leave out", sent to the lead with the diff).
- Keep `task_merged` for an outside agent with only `pr` and `merge_sha`
  null (the lead's first ruling, superseded the same day): the event's
  existence still tells the agent that the pull request it named merged at
  the head it reported, an oracle on private pull requests, since a report
  does not prove whose pull request it is.
- Project the release card for outside readers (its pull requests as
  reported or typed, no `tag`, a readiness with nothing observed, hidden
  cards left out): the first version re-derived the readiness by hand and
  let a merge show through a group whose card shared another card's pull
  request number, and turned a release held back only by a hidden card
  ready (review of #2269, round 1); the second fed `releases.readiness`
  with the live shipped cards beside the view's own entries, and crashed
  (`KeyError`) when a hidden and a visible card reported the same pull
  request, or when a past event's or a frozen release's entries met a
  later report, and mixed live statuses into a past view (round 2). Each
  fix left another divergence between the view and the cards it names, so
  the lead closed the release card to outside readers instead.

## One transport to GitHub, and every call of the API counts against its source's budget

**Id:** ca19bd24-dbe1-410e-a90b-84eb94afc4e2
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-e77g3nhqqnex (clean-up audit tsk-hgnbapyw7hnh, findings A3-1, A3-2, A3-3); the lead's go on the plan (2026-12-10), which asked to say which budget source the App's calls use, why that cannot starve the probe (§11.4 **Rate limits**), and why the OAuth exchange bypasses the budget; the source keys are the coder's choice, not stated on the card or in the contract
**Revisit when:** a second forge kind (GitLab) gets a client of its own, the forge changes how it limits an App's JWT calls, or the OAuth exchange starts to carry the API's rate limit headers — the first triggered: `maity_hub.gitlab` (GitLab 2/8, #2608) sends through `outbound.read` with a budget source per host and token (`gitlab.budget_source`), and card tsk-cwg5rt6v672y makes the probe read through it

Every request the hub sends to GitHub goes through `forge.request`: the
probe's reads (`Forge._send`), the App's calls (`github_app._call`) and the
OAuth code exchange. It sets the headers, runs inside `bounded` through
`_opener` (no redirect followed), maps a 404 to None and anything else that
is no answer to `ForgeUnavailableError`, and counts the request against a
budget source (`_take`, `_note`, `_settled`). The source is named by the
caller:

- a token's own digest (`source_of`: the SHA-256 of `token:` and the token) for every call
  with a token: the
  probe's reads with the operator's, an owner's or an installation token,
  the App's owner check with an installation token (`user_login`,
  `org_membership`, `repositories`), and `GET /user` with a user's OAuth
  token or an owner's fine-grained token before it is stored
  (`GitHubApp.user`);
- one source per App for its JWT calls (`GitHubApp.source`,
  the SHA-256 of `app:` and the id, `forge.app_source_of`): installation, `installation_of` and the token mint. A JWT is signed anew
  for every call, so its own digest would name a new budget each time; the
  forge keeps one limit for an App's JWT calls;
- none (`source=None`) for the OAuth code exchange on `github.com`.

The two kinds of key are disjoint by construction: each hashes a text that starts with its
own domain (`token:`, `app:`), so no string either input can be, whatever characters it
holds, makes the other's key. Nothing relies on what a header value or a stored token can
contain.

**Budget rows stored under the earlier keys are not migrated; they age out.** The keys
before this change were the bare SHA-256 of a token and a NUL-delimited hash for an App. A
token's old key cannot be turned into its new one without the token, so no migration can
re-key the rows, and one that tried would have to open every sealed token. The rows stay in
`forge_budget` unread (PostgreSQL only; no other database stores them) until the sweep
that deletes sources not seen for `shared_budget.KEPT` (two hours). The effect of the
deploy: every source that has a token or an App starts without the count and the hold the
replicas knew, once; the first answer of the forge teaches them again, with its own rate
limit headers, and a hold the forge still wants is sent again by the forge. Two kinds of
source are an exception to "starts cold": a read without a token keeps its empty key, which
did not change, so its row carries over; and the old unprefixed inputs carried no namespace
version, so nothing in a stored row says which key scheme wrote it, which is one more reason
the rows are left to age out and not read. A new key is the SHA-256 of a prefixed input
(`token:` or `app:`), an old one of an unprefixed input, so a new key equals an old one only
if two such inputs hash alike; nothing is known that makes them, but no stored row was
checked against it either.
Callers outside `forge.py` use public reads instead of the private ones:
`Forge.read_repository` (the uncached `GET /repos/{r}`, which the owner
token's check in `forge_access` makes), `Forge.visibility` (the one
uncached "is it public" check, which `ktw_reads._visibility` and
`Forge.repository_public` call), `GitHubApp.user` (`forge_tokens`).

**What the budget can and cannot hold back from the probe.** Counting adds no request: GitHub
counts the App's calls against the same limits whether the hub counts them or
not, so before this the hub thought more was left than was, and a probe read
could run into a spent limit unannounced. A call with an installation token
now shares that token's budget with the probe's reads through the same
grant, which is the forge's own limit; it is held only when the forge says it
is spent or under 5 %, as every probe read already is. The App's JWT calls
have a source no token's digest equals, so a spent JWT budget holds no read of
a reader that is chosen already (an installation token in hand), and a spent
installation budget holds no JWT call. A held source makes an App call fail as
`ForgeUnavailableError` with `retry_at`, which the owner check, the link and
`GET /me/forge` already take as "no answer", never as a "no".

The limit: choosing a project's reader needs two JWT calls the reader does not
repeat, the installation lookup (`installation_of`) and, when the installation
token has expired, the mint. While the App's budget is spent and a choice is
not kept, the lookup stands in with the installation this process last found
for the repository, at most an hour old (`ForgeAccess._installation_of`,
only for a rate limit, never for another failure): the link must name it,
its status and owner check apply, and the forge refuses the installation token
for a repository the installation no longer covers, so the grant is validated
as for a fresh answer. With nothing known (a process that never found it), or
with the token expired and the mint held, the choice fails as before and the
project reads without a token until the budget is back: no owner token or
operator token takes its place. A due owner check of a link on a forge
organisation (it starts with the App's own calls) waits for the budget the same way:
`ForgeAccess._by_org_link` does not claim the check, which would use up the ten minutes
of its cadence for every replica, while the App's budget is held, and the reader is left
without a token as for any choice the forge did not answer.

A choice made with a stand-in installation is kept no longer than the stand-in lasts, and
what it read is answered no longer than that either (`serves_until`, with the reader cache's
deadline): the deadline is carried out of `_installation_of` through `_by_app`, for a link
on a user account (which has none of its own) as for a link on an organisation (whose own
deadline, ten minutes after its last owner check, is the earlier one when it is). The
deadline is checked when a read completes, too, not only when a cached answer is reused: a
read that starts before it and ends after it is answered to its own call as
`forge_unavailable`, with none of what it read, and kept for no other (`ktw.Cache.get`).
A link on an organisation has its own callback that asks whether it serves still, a link on
a user account has none, so the check is made on the entry's deadline, whichever the link.

A shared row whose stored window is no window gives its count up together with its reset: a
write takes the count it brings along with the reset it brings (`shared_budget.write`), so
the count and the reset are the same whether that write or the repair of the row
(`shared_budget.repair`, which clears both) comes first, and another process does not hold
an available source until a reset the write made valid. The hold is not part of that: when
the repair comes first, the row keeps the hold the repair made of an `until` that was no time,
for one repair interval (`test_shared_budget.py`).

**What the hub stores of a forge's rate limit headers.** Only what it can
use: a limit or a count of reads left as a finite number up to 2^31 - 1 (the largest value of
the 32-bit INTEGER columns of `forge_budget`; a count above it is not stored, so the shared
row is not lost), a reset as
an epoch second at most a day ahead, a `Retry-After` in seconds up to a day.
Anything else (`inf`, `nan`, a negative, a number no datetime holds) counts as
if the header were not there, and a spent source is then held for
`WAIT_UNKNOWN`; `Retry-After: 0` names no time to wait and is treated so too. A value
already stored that cannot be a time, from another replica or an older version, is
healed when it is read (`forge._shared`, `_sane_until`, `_sane_reset`): a hold beyond a
day is one hold of `WAIT_UNKNOWN` from now, written back to the shared row once
(`shared_budget.repair`) so that every process reads the same time and it lapses, a nan
hold is none, a window end that is no time is no window and the count of reads left in
it goes with it. Reading such a hold anew as a fresh interval at every read would
have renewed it for as long as the row was stored. When the row cannot be rewritten
(the database does not answer), the process keeps the one hold the poisoned value
became (`_Budget.healed`) and reads the same time again, so the read does not make a
new one; a later write of the row replaces a stored time that is no time instead of
keeping it (`shared_budget.write`).

**What a failing shared budget logs.** The kind of the failure (`RuntimeError`,
`OperationalError`) and no traceback. The write runs while a forge answer is
being handled (`forge.request`'s `except`), so a traceback carries that
answer's chained exception and with it the upstream's reason text, and the
database's own message may quote a statement.

**Why the OAuth exchange has no budget.** It is no read of the API: it goes
to `github.com/login/oauth/access_token`, carries the client secret, not a
token, and answers without the API's rate limit headers, so there is nothing
to count it against and nothing to learn from its answer. Counting it against
the anonymous source (`""`, the probe's reads without a token) would let
spent anonymous reads stop an owner's link, and its answer would never move
that budget. It runs once per link, by a person.

**Changed on 2026-12-13** (card tsk-pfraffsdrnpb, cac9016a): the exchange counts against a
source of the App's client of its own (`forge.oauth_source_of`), which no API source shares,
so the reasons above against the anonymous source still hold; a refusal that names a wait now
holds it. The sign-in's calls (`auth/oauth_providers`) keep `source=None`.

**Reason:** the two transports had drifted: `github_app._open` caught
fewer errors than `Forge._send` until tsk-qtr9myhtysbs, and the App's calls
skipped the budget. Other modules called `_send` and `_get` directly and so
depended on how the visibility check and the budget are layered.

**Rejected alternatives:** falling back to the owner's or the operator's token
while the JWT budget is spent, to keep the choice alive: the project's source
would change on a rate limit, and the operator's token reads only what is public
(§11.4), so a private repository would read as not covered instead of
unavailable. Budgeting the JWT calls by the JWT's digest (a new
budget per call: nothing ever held). Putting the JWT calls on the installation
token's budget: the forge limits them apart, and a spent installation would
then stop the mint that renews it. Leaving the App's calls outside the budget
as before: the hub's count of what is left stays wrong. A typed reader
interface (`Protocol`) for the GitLab client now: left to the card that
builds that client.

## A GitLab host off the read list says so; a listed GitLab project without its token is `no_grant`

**Id:** 43a61a66-cf14-43ea-a1d7-de1835325d72
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-en7hs4w9cjs1 (GitLab 1/8, the read gate), 2026-12-11, the three readings confirmed by the contract's author against the merged contract the same day; contract `docs/api.md` §17.4.1 "Which projects are read as GitLab" and "What stays GitHub's", §16.14; `forge.gate_reason`, `ForgeAccess._choose`, `hub/tests/test_forge_kinds.py`
**Revisit when:** the GitLab project token (card 3) or the GitLab probe (card 4) is built, or the read list gains a kind other cards read — triggered 2026-12-12 by card tsk-cwg5rt6v672y (GitLab 4/8): a GitLab project with its token is now read, `owner_token`; the gate's three readings are unchanged, and `PUT …/forge/token` now gives `host_not_listed` by the same gate (the entry linked as bfde1a65)
**See:** https://github.com/oliver-zehentleitner/maity — 31620342-8e5b-4e5f-a147-7b8fbcc61406 — as of 2026-12-11

The project's reader is chosen off github.com in three ways, before any grant
is asked: a host on `MAITY_FORGE_HOSTS` with kind `gitlab` is a GitLab
project and is refused `no_grant` until its own project token exists; a host
that is `gitlab` only by its name or by `settings.repository_forge` is refused
`host_not_listed`; every other host, a listed host of another kind included, keeps
`forge_not_github`. The reads that stay GitHub's (the contract text, the import,
the Keep the Why views) answer a GitLab project `forge_not_github` and an
unlisted GitLab host `host_not_listed`. The list's kind wins over the name: a
host named `gitlab.…` that the operator lists as `gitea` is not
`host_not_listed`.

**Reason:** the contract names the end state, where a GitLab project without
a token answers `no_grant` (§11.4); answering that from the gate already
keeps the reason stable when cards 3 and 4 add the token and the reads,
and it is literally true while no token store exists. `host_not_listed` is
the one reason that tells an admin the operator, not the project, has to act,
so it is given on every read that refuses such a project, the GitHub-only ones
included. The operator's list is the only source that aims a read (§16.14), so
its kind decides over a host's name.

**Rejected alternatives:** keeping `forge_not_github` for a listed GitLab
project until the GitLab probe exists: no change of answer now, but a second
change of reason later for the same state, and a reason that says the wrong
forge for a project the hub does read as GitLab. Answering `host_not_listed`
on the GitHub-only reads for a GitLab project too: the contract gives those
reads `forge_not_github`, and the host is listed.

## A GitLab project's token is checked through a stand-in until the GitLab client lands

**Id:** 4bb77788-50fd-415b-8281-455f7d0eeb8e
**Type:** workaround
**Status:** superseded
**Superseded by:** none — the workaround ended: the real check replaced the stand-in in card tsk-013as347zs6k (#2615); `gitlab.read_token` asks GitLab through the client and `gitlab_stub` is gone
**Evidence:** confirmed
**Source:** the lead's order for card tsk-wxesej2ns1x1 (GitLab 3/8), 2026-12-11: build against a stub of card 2's client, which is built in parallel
**Revisit when:** the GitLab client (`maity_hub.gitlab`, GitLab 2/8) is on main

`PUT …/forge/token` (§17.4.1) asks GitLab about the token through one
function, `gitlab_stub.read_token`, and one answer shape, `TokenRead`:
the token's scopes, expiry and state, whose token it is, the project's id
at the checked path and the token's numeric access level there. Judging
that answer (`forge_project_tokens.judge`) is the store's; how GitLab is
asked is the client's. Until the client is wired in, `read_token` raises
`ForgeUnavailableError`, so every `PUT` answers `503 forge_unavailable`
and stores nothing.

**Reason:** the token store and the client were ordered in parallel, and
the store's refusals, the conditional save and the URL binding can be
built and tested without a live GitLab. The one place they meet is kept
to a function and a dataclass, so wiring the client changes that
function's body and nothing in the store.

**Rejected alternatives:**
- Writing the three GitLab reads into the store now: they are the client
  card's work (its transport, redirects, host rule, budget), and two
  copies would drift.
- A stand-in that accepts every token until the client lands: a token
  would be stored that GitLab never checked, the one thing §17.4.1 rules
  out ("checked against GitLab before anything is stored").

## The token's save compares the URL and the owner under the project's lock, after the GitLab check

**Id:** dcedd91c-7099-4ee1-82c1-e2394f6c10c1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-wxesej2ns1x1 (compare-and-set save, the advisory re-check inside the save transaction); docs/api.md §17.4.1
**Revisit when:** a project gains a version counter that every writer of `repository.url` and the namespace owner moves

`PUT` reads, in a first short transaction, the project's `repository.url`
and namespace owner and who the caller is, then asks GitLab with no
connection held, then saves in a second transaction. That one takes the
organisation's row (for an organisation's project) and then the
project's lock, and stores only while the URL and the owner are still
the ones the first read found and, for an organisation's project, the
caller is still one of its owners. Otherwise it answers
`409 repository_changed` (or `org_role`), stores nothing and emits no
event. The comparison is by value. A URL that is changed and changed
back during the check is stored with the token checked for it, which is
the URL and owner the token was checked for.

**Reason:** the forge is never read while a database connection or a
lock is held (`forge_access`, the source choice). The contract's
condition is the URL and the owner, so comparing them is the
condition itself, not a stand-in for it.

**Rejected alternatives** (inferred from the work they would take, not
argued with anyone):
- Holding the project's lock across the GitLab check: every write to the
  project would wait up to the forge's deadline, and the hub reads no
  forge under a lock.
- A version column on the project, moved by every write of the URL or
  the owner: a migration of `project` and a change at every writer, to
  refuse only the changed-and-back case, which stores a correctly
  checked token anyway.

**A later check is written the same way** (review of #2610, rounds 1
and 2). Every save writes a random `generation` (`uuid4().hex`) on the
row. A read's grant carries it, and `checked_again` writes GitLab's
later answer only while the row still has that generation, in one
conditional update. A token replaced or removed while GitLab was asked
about the old one keeps its own state: a late `rejected` for the old
token never marks the new one. `maity-hub rekey` leaves the generation
alone. The later answer is judged as at setup (`judge`): `ok` only for a
token the hub would take now, `rejected` otherwise, and a rejected check
keeps the expiry and scopes of the token that was taken. A rejection is
sticky for its generation (round 3): an `ok` is written only where the row
is not `rejected`, in the same conditional update, so only a new save
clears it.

**Rejected alternatives for that marker:**
- `set_at` (round 1): two saves at the same clock value (a coarse or
  stepped clock, replicas whose clocks differ) share it, and a late
  `rejected` for the first token would then disable the second.
- A digest of `token_sealed`, as `forge_access` marks an owner's GitHub
  token: a rekey reseals the value, so a check in flight during a
  rotation would find another digest and drop a true answer.
- A counter: it needs a read of the old value under the lock on every
  save, and a removed row would restart it, so a late answer for a
  removed token could match a new one's count.
- An update by project alone (before round 1): the late answer about a
  replaced token landed on its replacement.

## An access level the hub does not list refuses the token, and only fixed names reach `details.role`

**Id:** efd91850-7695-43e4-a759-40eb573f3f8c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-wxesej2ns1x1 (the advisory: a fixed allowlist of lowercase role names, never an upstream string); docs/api.md §17.4.1
**Revisit when:** GitLab adds an access level at or above Reporter

`forge_project_tokens.ROLES` maps GitLab's numeric access levels (0, 5,
10, 15, 20, 30, 40, 50) to the lowercase names `details.role` may carry.
A token is taken at a listed level of 20 (Reporter) or higher. A level
not in the list, or none, is refused as `rejected` with `details.role:
"unknown"`, whatever its number. The checks run in a fixed order:
whose token it is (`not_a_project_token`), then active and `read_api`
(`rejected`), then any further scope (`too_broad`), then the role.

**Reason:** the token is a credential the hub keeps, so a level it does
not know fails closed rather than being taken because its number is
high. No string from GitLab reaches an answer.

**Rejected alternatives:**
- Accepting every level of 20 or higher, listed or not: an unknown
  level's meaning is not known, and taking it is the open side of the
  check.
- Forwarding GitLab's own role name: the advisory rules it out, and an
  upstream string in an answer is text the hub does not control.

## One kept answer per token and repository, read at two ages

**Id:** 9b7a590b-1a8d-4201-adb8-c995d56ff89c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-e77g3nhqqnex, PR 2 of 2 (clean-up audit tsk-hgnbapyw7hnh, items 4, 5 and 6 of the plan); the lead's go on the plan (2026-12-10); the two ages (`PUBLIC_SECONDS` 600 s, `VISIBILITY_SECONDS` 300 s) are the ones the two maps had, kept as they were; `hub/tests/test_forge.py` (`test_a_missing_ref_after_a_recent_visibility_still_asks_again`, `test_a_missing_ref_asks_once_whether_it_is_public`, `test_the_two_ages_of_one_kept_answer`, `test_an_older_public_answer_does_not_supersede_a_newer_refusal`, `test_an_older_public_answer_does_not_supersede_an_invalidation`, `test_an_evicted_mark_still_makes_an_older_public_answer_obsolete`, `test_an_older_grant_public_answer_does_not_supersede_a_newer_refusal`)
**Revisit when:** the contract gives the check before a read with the operator's token and the question whether a 404 is an answer different freshness rules, or a second forge kind keeps its own answers

`forge._seen` keeps the forge's answer to `GET /repos/{r}` per token digest and
repository in lower case (`_cache_key`): `public`, `private`, `not_found` or
`moved`, with when it was read. Two questions read it. The visibility check before a read
with the operator's token (`Forge._require_public`, through `_check_public` for `_call` and
`require_covered`) takes an answer up to `PUBLIC_SECONDS` old and lets only `public`
through, refusing the others with the reasons it gave before (`private_without_grant`,
`no_grant`, `repository_moved`, the owner's reason where the owner's grants say more). The
question whether a ref's 404 is an answer (`Forge._missing`) takes it up to
`VISIBILITY_SECONDS` old: with the operator's token it is that visibility check itself, so
a repository the token may not read is refused there as any read of it, and a grant counts
any answer that names the repository (`public` or `private`). `forget_visibility` drops
the entry, whoever wrote it.

Before, these were two maps, `_public` (the verdict, 600 s) and `_visible` (only "this token
saw it", 300 s), filled by two requests for the same `/repos/{r}`, the second keyed by the
name as written: a repository named in two spellings sat under two keys, and a refusal that
dropped the verdict left "visible" standing. A 404 of a ref with the operator's token cost
two reads of the repository after the forget (the check, then the question), now one; a
repository that turned private between two reads was taken as a missing ref from the
memory of `_missing`, now it is refused.

**Reason:** one answer, so the two questions cannot disagree about the same moment, and
one key function, so no repository sits under two keys and a refusal drops all that was
kept about it. What this guarantees is bounded by the ages: a read that is refused or
answers 404 or 401/403 drops the answer, and a 404 of a ref asks again after 300 s, but a
successful read of a ref can still use a kept "public" up to 600 s old (599 s is within
the age), so a repository that turned private is seen by the next check past that age at
the latest, as §11.4 allows ("the visibility is read again at most every 10 minutes"). The
two ages stay because the questions differ in cost: the check guards every read and is
trusted ten minutes, the 404 question decides that something is not there and is asked
again sooner.

**Order of observations.** The grant's question (`_missing`) and the operator's check
write the same entry, so a request still in flight may answer after a newer refusal or a
dropped answer. Each request takes a ticket (`_ticket`) before it is sent, and a
refusal recorded or an answer dropped (`forget_visibility`) leaves its own, later ticket
in `_marks`. `_observed` keeps an answer "public" only when no mark newer than the
request's ticket stands; an obsolete one is kept nowhere, and the check that made it
raises `ForgeUnavailableError` instead of reading on it. What a later read does depends
on what is kept: a retained refusal serves the next check from the cache, a forgotten
answer needs a fresh check. A kept `public` from before the refusal is reused only while
the hub has not observed the change, within its age (600 s), as the guarantee above is
bounded by the ages; recording the refusal replaces the key's one entry, so no later read
reuses it. A refusal is never obsolete: it is kept whichever request found it, and a "public" asked
after it is kept as any. The ticket is a counter and not a clock, so two events in the same
instant (and a test's frozen clock) still order. `_marks` is one map for every token and
repository, bounded like `_seen` (`CACHE_KEPT`, entries past `PUBLIC_SECONDS` first), so
marks of other keys can drop a refusal's mark. A dropped mark therefore raises one floor,
`_marks_floor`, to its ticket, and a "public" whose ticket is at or below the floor is
obsolete like one older than its key's mark: it fails closed. What the next check does
depends on what is kept, as above: a retained refusal serves it from the cache, and a
forgotten answer needs a fresh check. A reader without a token
(`forget_visibility` from the tokenless sweep and
`repository_public`) drops the kept answer but writes no mark: it keeps no answer and has
no request in flight that could write one, so its marks would only fill the bound.

**Rejected alternatives:** one age for both (600 s would let a 404 be taken as an answer
on an older read than before; 300 s would ask the check twice as often as §11.4 needs). Letting the
obsolete "public" stand for the one read in flight: that read goes out with the operator's
token after the repository was recorded private. A lock only around the writes (before):
each write is whole, but nothing orders them. A refusal that wins "until its age ends"
without tickets: it would also keep a repository refused for its age after a later,
newer "public" that is true. A global counter in place of one per key: any refusal would
make every in-flight answer obsolete.
Keeping two maps and only sharing the key: the second request and the "visible" left after
a refusal stay. Keeping a token's own refusal reasons in the entry instead of the state:
the state is what the forge said, the reason is the hub's reading of it, and the grant's
`_missing` reads the same state differently.

## A GitLab project's reads ride on its source choice as a reader of their own, and every GitHub read refuses it

**Id:** 89993a7e-577e-4669-839d-025d09bfb538
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-cwg5rt6v672y (GitLab 4/8), 2026-12-12; the card names `forge_access.py` as the place of `owner_token` for GitLab; the shape is the coder's choice; contract `docs/api.md` §17.4.1 "What the probe reads", "What stays GitHub's"; `hub/tests/test_gitlab_probe.py` (`test_a_gitlab_projects_reader_refuses_every_github_read`, `test_the_projects_source_is_its_token_while_set`)
**Revisit when:** a GitLab read is added outside the probe (the merge scan, the webhook's reads, card links), or `forge.Forge` gains a read that does not start from `_get`, `_call` or `refused`
**See:** probe.md#a-projects-source-is-chosen-per-project-and-a-grant-is-bound-to-its-repository — a5b07f08-306e-4f33-8643-8b59af50dd71 — as of 2026-12-12

`ForgeAccess._choose` gives a GitLab project with a usable token (`forge_project_tokens.grant`)
a `forge.Forge` that holds no token, is `refused` `forge_not_github`, and carries
`gitlab_probe.Reader` as `gitlab`; `via` is `owner_token`. Without a usable token it is the
plain refusing reader (`no_grant`, `token_rejected`). The probe asks `Forge.probes(url)`
(GitHub's `configured_for`, or a GitLab reader for that URL) where it reads a pull or merge
request, a branch, a tag or a commit and in the sweep's choice of projects, and reads
through the `Reader`; everything that stays GitHub's (the merge scan, deploys, links, the
contract text, the import, the Keep the Why reads, images) keeps asking `configured_for`,
false off GitHub. `probe_via` takes the operator's list to tell a GitLab project, and a
token set or removed notes `owner_token` or none at once (`forge_access.note_via`), as the
next choice would.

**Reason:** every GitHub read already starts from `refused` or `_get`/`_call`, so a reader
that is refused `forge_not_github` cannot send anything to `api.github.com`, GitLab's token
least of all (it never holds it), and needs no change in the many GitHub callers. The
choice is still where the source and its reason are decided and kept, so `probe_via`,
`unread_reason` and the refusals stay one path.

**Rejected alternatives:**
- A `Forge` subclass that answers the probe's reads from GitLab: every GitHub-only read it
  does not override would run its GitHub code with a GitLab path, and one missed override
  reads `api.github.com` anonymously or with a token. The refusal is closed by default.
- Making `configured_for` true for a GitLab project: every GitHub-only caller (the merge
  scan, deploys, the views) would then run for it.
- A second chooser beside `ForgeAccess` for GitLab: two places that decide a project's
  source and its reason, and `probe_via` read from one of them.

**Added after the second review of PR #2613:** the grant's answer is part of the facts
(`_Facts.gitlab_refusal`), asked in `_facts`' own connection on the rows it read, and a
token row that changed between its read and `grant`'s (another generation) is `no_grant`.
Before, `_gitlab` read the project and the token again in a connection of its own, so a
confirmation or a token landing between the two reads could keep an active reader under
facts that said unconfirmed or tokenless, and a return to those facts within ten minutes
found it. Rejected: comparing the second read with the facts and not keeping a choice that
differs (two reads where one does, and a reader still chosen on rows the key does not name).
`gitlab_probe.Reader` asks the grant before every request either way; the facts decide only
what the choice is kept under, and what a cached observation is answered with. A reader
chosen for another URL than the project's now says `no_grant` (its grant was bound to that
URL), not `forge_not_github`.

## A GitLab read asks the grant again right before every request

**Id:** 8f545921-8370-43e3-97bc-b18155266162
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's note on card tsk-cwg5rt6v672y from #2612 (card 7, the webhook intake decides the grant when it queues a job): "the GitLab reads of this card must ask `forge_project_tokens.grant()` again, on the current project row, right before any GitLab call"; the per-request reading is the coder's; contract `docs/api.md` §17.4.1 "The grant"; `hub/tests/test_gitlab_probe.py` (`test_a_token_removed_during_a_read_sends_nothing_more`, `test_a_confirmation_moved_during_a_read_sends_nothing_more`, `test_a_token_replaced_during_a_read_is_the_one_sent_next`, `test_a_401_after_a_replacement_marks_only_the_token_sent`)
**Revisit when:** a GitLab read needs many requests where one row read each costs too much, or the token store gains a version the client can compare without a read

`gitlab.GitLab` takes `granted`, a function it calls before each request for the token to
send; `gitlab_probe.Reader` passes one that reads the project's current row and asks
`grant()`. A refusal sends nothing more and the read answers it (`no_grant`,
`token_rejected`); a row that names another repository is `no_grant`; a token replaced
meanwhile is sent from then on, with its own budget. The token sent is remembered per
read, so a 401 marks that very token rejected (`checked_again` by its generation), never a
newer one. Each read makes a new client, so the project read and the moved check are
never older than the read.

**Reason:** a read is up to a dozen requests (the project, the merge request, a fork,
ten pages of statuses), and the choice that found the token is kept up to ten minutes; a
check once per read would still send requests with a token removed or rejected after the
read began. One row read per request is small beside a GitLab round trip, and it is
taken with no connection held across the request.

**Rejected alternatives:**
- Trusting the source choice's grant (kept up to 10 minutes) or the webhook intake's
  decision: exactly what the note rules out.
- Asking once per probe read: the requests after the first still rely on an earlier
  decision.

## A fork's merge request is a fork even when the project's token cannot see the fork

**Id:** 638beed7-0bb3-44d8-bda9-c55db13a9e28
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-cwg5rt6v672y: "`head_repo` the source project's full path, a fork's included, so a fork's merge request is not a false `mismatch` (probe.py treats `head_repo: null` as not forked)"; contract `docs/api.md` §17.4.1 (`head_repo`: `null` only when GitLab does not say); the reading for an unreadable fork is the coder's, returned to the contract's author as a question; `hub/tests/test_gitlab_probe.py` (`test_a_forks_merge_request_is_no_mismatch_beside_a_project_branch_of_its_name`, `test_a_forks_merged_merge_request_closes_nothing`)
**Revisit when:** the contract settles `head_repo` for a fork the token cannot read, or GitLab's merge request answer names the source project's path itself

GitLab's merge request names its source project by id only. The same id as the project's
is the project's own path; another id is read (`gitlab.GitLab.source_project`) for its
`path_with_namespace`. When the token cannot see the fork, `head_repo` is `null`, and
the stored observation keeps `_fork: true` beside it. `probe.observe_report` counts a merge
request as forked by `_fork` or by a `head_repo` other than the project's, so the
project's branch of the reported name is not compared; `merged._not_its_own` refuses the
close on a `null` `head_repo` as before. `Observation.shown` drops every key that starts
with `_`, so no answer carries it.

**Reason:** a `null` alone is the "not forked" of GitHub's reading, and would compare the
project's unrelated branch: the false `mismatch` the card rules out. A fork a project's
token cannot see is likely (a private fork of a private project), so the case is real.

**Rejected alternatives:**
- `null` alone: the false mismatch.
- A stand-in value in `head_repo` (the source project's id): a field whose shape is a path
  would carry something else.
- Failing the read: the merge request is there, and every other field is known.

**Added after the first review of PR #2613 (findings 1 and 2):** a 403 on the fork's
project read is "GitLab does not say" as a 404 is (`gitlab.GitLab.source_project`), not
GitLab failing, so a readable merge request is never a `probe_unavailable` for it. The
head's statuses are read where the head is: in the fork, by its id, for a fork's merge
request (`statuses(sha, project_id)`), since its pipeline runs there and the project
itself has no status for that head; for a fork the token cannot see they are not read,
and `checks` is `unknown`, never `none`. Rejected: the merge request's `head_pipeline`
(one verdict, not the per-job commit statuses §17.4.1 names, so no `checks_detail` and no
`required_check`); reading the statuses in the project as before (a failing fork pipeline
showed no checks). Not covered: a parent project that runs the pipeline of a fork's merge
request itself (GitLab's merge request pipelines in the parent) has its statuses in the
project, not the fork; whether both are to be read is a question for the contract.

## Only a 401 marks a GitLab project's token rejected

**Id:** 93fa3639-8bec-4f24-ae12-4416dabb239c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-cwg5rt6v672y; contract `docs/api.md` §17.4.1 ("A token GitLab refuses later, an expired one included, answers `token_rejected`"); the GitHub owner token's rule in `ForgeAccess.refused` (a 401 only); `hub/tests/test_gitlab_probe.py` (`test_a_token_gitlab_refuses_is_recorded_rejected_and_answers_token_rejected`, `test_only_a_401_rejects_the_token`)
**Revisit when:** GitLab answers a revoked or expired token with another status, or a later check of a stored token (`read_token`) is wired into the reads

A probe read that GitLab answers `401` records `rejected` for the token that read sent
(`forge_project_tokens.checked_again(…, None)`) and answers `token_rejected`; the next
choice refuses before any request. A 403 (no permission on one read, or a proxy), a 404
(the project the token cannot see: `no_grant` for that read) and GitLab not answering mark
nothing. The write that marks it also notes the project as having no source
(`forge_access.note_via`, stored and in this process), so `probe_configured` and `probe_via`
say so at once, not only after the next choice (the first review of PR #2613, finding 3).
That write is the hub's own record of GitLab's answer, so it is exempt from the calling
request's write guard (`write_guard.exempt`, as `ForgeAccess._note_via` and `_gone` are):
an account deleted or a bridge ended during the read does not lose the rejection.

**Reason:** a rejection stands until the owner sets a token again (§17.4.1), so it is
taken only on GitLab's own answer that the token is not valid; a 403 on the statuses or a
404 says something about one read, not the token. The same line the owner's GitHub token
draws.

**Rejected alternatives:** marking 403 too: a token without permission on one endpoint
would lose every read for good. Marking nothing on a read and leaving it to a later full
check: that check (`read_token`) is not wired yet, so an expired token would answer
`probe_unavailable` for ever instead of `token_rejected`.

## `PUT …/forge/token` refuses a host by the probe's own gate

**Id:** bfde1a65-371a-47ab-878f-a32b2d3d14dc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's note on card tsk-cwg5rt6v672y from the #2609/#2610 merge: a host named like GitLab that the operator lists as another kind answered `forge_not_github` at the probe gate and `host_not_listed` at `PUT …/forge/token`, "align the two reasons here (one wording in docs/api.md §17.4.1 and one code path)"; the lead's ruling on the first review of PR #2613 (seq 308417, option (c)): the listed kind wins over the name, such a project is treated exactly like any other project of its listed kind, and "one code path" means `forge.gate_reason` decides by the listed kind only, not one word everywhere; contract `docs/api.md` §17.4.1 "Which projects are read as GitLab", §1.3; `hub/tests/test_gitlab_probe.py` (`test_the_probe_gate_and_the_token_route_refuse_a_host_alike`)
**Revisit when:** the read list gains a kind with reads of its own, or the PUT route is given reasons of its own
**See:** probe.md#a-gitlab-host-off-the-read-list-says-so-a-listed-gitlab-project-without-its-token-is-no_grant — 43a61a66-cf14-43ea-a1d7-de1835325d72 — as of 2026-12-12

A host the operator lists answers as the projects of its listed kind do everywhere,
whatever its name: a `gitlab.…` host listed as `gitea` is exactly a `gitea.…` host
listed as `gitea`, `forge_not_github` on the probe's reads and `forge_not_gitlab` on the
GitLab-only actions (`PUT …/forge/token`, a GitLab delivery). `host_not_listed` is only
for a host the list does not name (and that is GitLab by its name or
`settings.repository_forge`). `forge.gate_reason` decides it by the listed kind alone,
with no branch on the name for a listed host, and `forge_project_tokens.gitlab_refusal`
asks it, so the probe and `PUT` cannot drift.

**Reason:** the list's kind wins over a host's name (43a61a66, §17.4.1), and
`host_not_listed` tells an admin the operator has to act, which is false for a host the
operator listed. The two reasons differ by action, not by host: a probe read is GitHub's
question, `PUT` and a delivery are GitLab's.

**Rejected alternatives:**
- `host_not_listed` at `PUT` for every host GitLab by its name: the store's own test
  before, which said "not listed" of a listed host (the real bug).
- One reason for such a host everywhere (`forge_not_github` at `PUT` too, or
  `forge_not_gitlab` on the probe): the lead chose to treat it as any project of its
  listed kind, whose answers already differ by action.

## A repository the hub no longer reads is no longer known public

**Id:** 9cc77dee-0341-404d-8ea1-6eb0f0532894
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the first review of PR #2613 (card tsk-cwg5rt6v672y), security finding 5: a project whose host lost GitLab eligibility left the sweep's visibility reads and kept a stale `repository_public = true`, so its page went on showing the repository URL; the fix ("fail closed") is the coordinator's order, the shape the coder's; contract `docs/api.md` §16.9, §17.4.1 "Visibility"; `hub/tests/test_gitlab_probe.py` (`test_a_host_taken_off_the_list_takes_the_url_off_the_page`)
**Revisit when:** a forge other than GitHub and GitLab gets a visibility read, or `repository_public` gains a third meaning beside "the last read said public"
**See:** public-pages.md#the-repository-is-on-a-public-page-only-while-the-forges-last-answer-said-it-is-public — 915033f2-a416-41e1-b75a-2eb6dec9d9ca — as of 2026-12-12

`probe.observe_visibility` reads GitHub's and a GitLab project's visibility as before. For
any other repository with a public page (a host taken off `MAITY_FORGE_HOSTS`, or listed
as another kind) it asks nothing, and a stored `true` is set to `false` with the page taken
off and rendered again (`public_pages.touch(…, removal=True)`); `null` or `false` stays as
it is. The sweep takes such a project into its visibility reads only while it is stored
`true`, so a project the hub never read costs no write per round.

**Reason:** `repository_public` means "the last read said public", and §16.9 shows the URL
only while it does. Once nothing reads the repository, a later turn to private would
never be seen, so the old answer may not stand: failing closed costs a link, keeping it
may publish a private repository's address.

**Rejected alternatives:**
- Clearing to `null` instead of `false`: both read as not public; `false` is what every
  other refusal of a visibility read already stores, and one value keeps the page's
  removal path the same.
- Clearing it where the operator's list is read (at start): the list is the process's
  setting, while `repository_public` is shared by every replica and a restart need not
  touch the database; the sweep already runs on every replica's claim.
- Writing `false` for every such project on every round: a write per project and round for
  a value that never changes.

A GitLab project's own refusal while its visibility is read (a token rejected, a project
gone, `repository_moved`) is the same "not known public": `Reader.repository_public`
answers false for every `ForgeUnavailableError`, `NotCoveredError` and
`InvalidRepositoryError` included (they are its subclasses), and the round stores it.

## A GitLab host that does not answer leaves only its own projects out of a sweep's round

**Id:** f0bb34e7-bbef-453a-ba9f-c54cf310f6df
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the second review of PR #2613 (card tsk-cwg5rt6v672y): one unreachable or rate-limited GitLab host or token ended `probe.sweep` for every project, and an open report of a failing GitLab project, the oldest in the rereads, would do so every round; the lead's order to fold every point into the round; the shape is the coder's; `hub/tests/test_gitlab_probe.py` (`test_a_gitlab_host_that_does_not_answer_ends_only_its_own_work_in_a_round`)
**Revisit when:** GitLab gets a budget per host the hub keeps (not per token), or GitHub gets a second source whose failure should not end a round either — the second triggered 2026-12-13 by card tsk-pfraffsdrnpb (6b4691ef): a spent GitHub budget leaves out only its own source's projects, and every source (on GitLab every host) has a share of a round's time
**See:** probe.md#a-gitlab-projects-reads-ride-on-its-source-choice-as-a-reader-of-their-own-and-every-github-read-refuses-it — 89993a7e-577e-4669-839d-025d09bfb538 — as of 2026-12-12

In `probe.sweep`, a read that is not answered still ends the round for GitHub: one source
serves every GitHub project, and the rest would fail alike (§11.4). For a GitLab project it
ends only that project's work for the round when its token's budget is spent (each
project reads with its own token and budget), and every project of its host for anything
else (a host down, a path prefix or internal CA it cannot pass). The round goes on with the
others; the rereads count only answered reads.

**Reason:** each GitLab host is a forge of its own, and each project a budget of its own;
ending the round for all would let one self-managed GitLab stop `task_merged` and
`merged_closes` hub-wide, for good once its report is the oldest to reread.

**Rejected alternatives:**
- Leaving out only the failing project: a host down costs a 10-second deadline per project
  of that host, every round.
- Leaving out the whole host also for a spent budget: one project's token would stop its
  neighbours, whose tokens are their own.

## A GitLab project's merges and deploys run through GitHub's scan, read by its reader under `forge.Forge`'s names

**Id:** 2e8dd054-68e7-4f94-962c-d3dc64d20332
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-qqrdw7v42fzb (GitLab 6/8), 2026-12-12: "Follow the GitHub merge scan in probe.py/ticker.py as the model; reuse shared helpers rather than duplicating"; the shape is the coder's; contract `docs/api.md` §17.4 "The probe", §17.4.1 "The merge scan", the event table's `Deployment Hook`; `hub/tests/test_gitlab_merge_scan.py` (`test_a_merged_merge_request_is_announced_as_the_contract_says`, `test_a_gitlab_scan_that_fails_ends_only_its_own_part_of_the_round`, `test_a_deployment_hook_queues_the_read_and_a_success_is_announced`)
**Revisit when:** GitLab's scan needs a read with no counterpart on GitHub beyond the diff's base, or a third forge gets a merge scan
**See:** probe.md#a-gitlab-projects-reads-ride-on-its-source-choice-as-a-reader-of-their-own-and-every-github-read-refuses-it — 89993a7e-577e-4669-839d-025d09bfb538 — as of 2026-12-12
**See:** probe.md#a-gitlab-host-that-does-not-answer-leaves-only-its-own-projects-out-of-a-sweeps-round — f0bb34e7-bbef-453a-ba9f-c54cf310f6df — as of 2026-12-12

`gitlab_probe.Reader` answers `merged_pulls`, `pull_files`, `file_at` and `deployment` with
the names, arguments and shapes of `forge.Forge`'s, and `probe.announce_merges`,
`announce_deploy` and `merge_sweep` ask `Forge.probes` instead of `configured_for` and read
through `fg.gitlab or fg`. Everything else of the scan is the one code path both forges
take: the cursor (`merges_since`, `scanned_until`, `resume_page`), the one-hour rule before
the files are read and again at the write, the stale check under the project lock, the
dedupe key, `write_merge`'s audience and contract sections. What differs is named where it
differs: the item's sign (`ticker.Merge.sign`, `!` for GitLab), the diff's base read from
the merge request for a contract file only (`Reader.merge_base`), and a deploy's `log_url`
kept only on the project's host (`forge_webhook.gitlab_log_url`). Card 7's queued jobs
(`merges_now`, `deploy_now`) needed no change: the worker already called these two
functions, which now read GitLab. In `merge_sweep` a GitLab scan that is not answered
leaves out only its project (a spent budget) or its host's projects, as `sweep` does.

`announce_deploy` now also writes nothing when the project's `repository.url` changed while
the deployment was read, as `announce_merges` already refused; it applies to GitHub too.

**Reason:** one scan keeps the cursor, the hour and the dedupe the same for both forges,
which the contract states once ("under the same 1-hour rule", "follow §17.3"); every read
still goes through the `Reader`, so the grant is asked before each request and a 401 marks
the token sent. The deploy's repository check closes the window in which a deployment read
for one repository would be announced in a project that now names another.

**Rejected alternatives:**
- A GitLab merge scan of its own beside `announce_merges`: a second copy of the cursor,
  the hour and the stale check, which would drift.
- Making `configured_for` true for GitLab: every GitHub-only read would then run for it
  (89993a7e).
- Ending the merge round on any GitLab failure, as before for GitHub: one self-managed
  GitLab down would stop every project's merges each round.

**Added after the first review of PR #2619:** `announce_deploy` judges the ticker switch and
the repository on the row `lock_project` returns, held to the write, as `announce_merges`
does. Before, it read the row with a plain `SELECT` and only `write_deploy` took the lock,
so a `PATCH` that committed in between was not seen. `write_deploy`'s own `lock_project` in
the same transaction locks a row the transaction already holds. Rejected: checking again
inside `write_deploy` (a second copy of the stale check, apart from the merge scan's).

## A ref the forge does not have keeps the chosen reader; the App's OAuth exchange has a budget of its own

**Id:** cac9016a-dee1-4293-bf8d-8b875c25596f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pfraffsdrnpb, item 1 (2026-12-13); contract `docs/api.md` §11.4 "When a source covers a repository", "Rate limits"; `hub/tests/test_forge_access.py` (`test_refs_the_forge_does_not_have_keep_the_chosen_reader`), `hub/tests/test_forge_transport.py` (`test_the_oauth_exchange_counts_against_the_clients_own_budget`, `test_a_refused_oauth_exchange_holds_its_budget_and_sends_nothing_more`)
**Revisit when:** GitHub answers a grant that lost the repository with something else than a `404` of the repository, or the OAuth exchange starts to carry the API's rate limit headers
**See:** probe.md#a-projects-source-is-chosen-per-project-and-a-grant-is-bound-to-its-repository — a5b07f08-306e-4f33-8643-8b59af50dd71 — as of 2026-12-13
**See:** probe.md#one-transport-to-github-and-every-call-of-the-api-counts-against-its-sources-budget — ca19bd24-dbe1-410e-a90b-84eb94afc4e2 — as of 2026-12-13

`Forge._call_granted` drops the project's chosen reader (`ForgeAccess.refused`) on a 401, a
403 that is no rate limit, a redirect, a GraphQL answer without the repository, and a `404`
of the repository itself (`GET /repos/{r}`); a `404` of anything below it (a branch, a pull
request, a tag, a commit, a file) is an answer and keeps the choice. A ref read that needs to
know whether its `404` is an answer asks the repository through `_missing`, whose own `404`
drops the choice as before, and whose answer is kept `VISIBILITY_SECONDS`.

The App's OAuth code exchange (`GitHubApp.user_of_code`) counts against a source of the App's
client (`forge.oauth_source_of`, the SHA-256 of `oauth:` and the client id), apart from the
API's sources by its prefix as `token:` and `app:` are. Its answer carries no rate limit
headers, so only a refusal that names a wait (a 403 or 429 with `Retry-After`) holds it.

**Reason:** each drop made the next read choose anew, and a choice through the App starts
with the installation lookup, a JWT call against the one budget every owner's choice shares;
a run of refs that do not exist cost one such call each. The repository's own `404` is the
grant's refusal, and it is asked at most every `VISIBILITY_SECONDS`, so a lost grant is still
seen. The exchange was the one call to GitHub that counted against no budget, so a refusal
that named a wait was asked again at once.

**Rejected alternatives:**
- Keeping the choice on every `404`, the repository's too: a removed grant would read on
  for up to the ten minutes the choice is kept.
- Counting the exchange against the App's JWT budget: GitHub limits it apart, and a spent
  exchange would then hold the installation lookups too.
- The sign-in's calls (`auth/oauth_providers`) on the same source: left as they are (no
  budget source, e8a52d5a); they are no call of the App.

## A reader's look at a ref the forge does not have stores nothing, unless the project's own reads have it

**Id:** 62880c84-440e-4599-9c90-b1bd88be655b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pfraffsdrnpb, item 2 (2026-12-13: "not stored, or expire"; the choice between the two is the coder's); contract `docs/api.md` §11; `hub/tests/test_probe.py` (`test_a_flood_of_unknown_refs_stores_nothing_and_keeps_a_bounded_few`, `test_a_missing_ref_the_project_names_is_stored`)
**Revisit when:** a second replica's `GET …/probe` should share these answers, or another caller than `GET …/probe` reads refs the project does not name

`probe.observe` and `observe_commit` take `keep_missing`; `GET …/probe` passes `False`. Such a
read that finds the ref missing stores it only when a `forge_observation` row of that ref is
there already (a report, the release, a card link, or a read that once found it); otherwise
the answer goes to `probe._missing`, an ordered map per process of at most `MISSING_KEPT`
(1024) entries, each read for at most `MISSING_SECONDS` (600 s), keyed by project, repository
URL, kind and ref. For a reader's look (`keep_missing=False`) `_young` (the cache and the
forced read's floor), `last` with the project, and `last_commit` read it where no row is
stored; a row stored later for the key drops it. The project's own reads (a release, a
report, a link, `keep_missing=True`) never answer from it: they read the forge and store
what it says, so what they rest on is always a stored row (first review of #2629: an answer
from the process skipped the write, the release then read no row of its tag, a commit link
stored its complete answer without the commit's row, and a report's observation had no row
behind it).
A commit's complete answer (`COMMIT_ANSWER`) follows the same rule.

**Reason:** each row is kept for as long as the project exists, so refs nobody's records
name gained rows without bound. Keeping the answer in the process, rather than not at all,
keeps the cost of asking again the same as before: a repeated look within `max_age`, and a
forced one within its 30 s, reads the forge no more often than with a stored row.

**Rejected alternatives:**
- Expiring such rows by a sweep: a migration-free filter on the JSON `found` across three
  databases, a write per round, and the rows still grow without bound between two sweeps.
- Storing nothing and keeping nothing: every repeated look at the same missing ref would
  read the forge again, the forced read's floor included.
- Deciding by the report, release and links that name the ref: three reads per look, where
  the stored row already says that the project reads it.

Accepted: a replica keeps its own answers, so two replicas may each read the same missing
ref once within the time.

## The probe's queue holds each job once and at most QUEUE_MAX of them

**Id:** 2307f482-be7f-45f3-a7de-0ea856ef8397
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pfraffsdrnpb, item 3 (2026-12-13); the numbers are the coder's; contract `docs/api.md` §17.4; `hub/tests/test_probe.py` (`test_a_flood_of_webhook_deliveries_waits_as_one_job_per_project_and_deployment`, `test_the_probe_queue_is_bounded`), `hub/tests/test_ticker_merges.py` (`test_deliveries_that_wait_for_one_scan_each_stay_on_the_merge_they_named`)
**Revisit when:** jobs are left out for a full queue in production, or a delivery needs a read the rounds do not make
**See:** probe.md#the-probe-runs-in-a-worker-thread-of-the-hub-process-fed-after-each-report-and-on-an-interval — c47037e3-21ee-4f14-8a34-0a9a4eb85d82 — as of 2026-12-13

`probe.Worker` keys every job: a card id (its report), `(LINKS, project)`, `("merges",
project)`, `("deploy", project, deployment id)`. What a job carries waits in `_pending` under
its key, and a job asked again while it waits joins it: a merge scan gains the pull request a
delivery names and that delivery's id, up to `NAMED_KEPT` (64), the first delivery per pull
request staying; a deployment keeps its first delivery. The key leaves `_pending` when the
job leaves the queue, so an ask during the read queues a new one. The queue holds at most
`QUEUE_MAX` (1000); `put_nowait` past it leaves the job out with a warning that names its kind,
never an id (saying it waits for the next round; a kept deployment pushed past its bound logs the count only, never an id),
and the producer never waits. The job is put on the queue and marked waiting in one step under
`_pending_lock`, so an ask that joins a waiting job always joins one that is on the queue
(first review of #2629: put outside the lock, a full queue could drop a job another ask had
just joined). The rounds that are due run before every job (`Worker._step`), not only when the
queue is empty, so a steady stream of jobs never holds them off (second review), and not once
the worker stops.

A deployment's job that finds the queue full is kept in `Worker.kept` (`KeptDeploys`, at most
`DEPLOYS_KEPT` = 16 per project and `DEPLOY_PROJECTS_KEPT` = 256 projects, oldest dropped first
with a count-only log line), keyed by project, deployment id and originating repository URL,
holding its first delivery id and a generation; any repeat delivery for an already-kept entry
raises the generation even when the queue has room (`KeptDeploys.refresh`), so an in-flight
kept read cannot clear the entry before a newer obligation is satisfied.
Kept deployments are read in the merge round inside `merge_sweep` before each project's merge
scan (at most 16 reads, so a busy scan never starves them). The round's rows are the ticker's
projects plus projects with kept deployments; definitive local discard conditions (project
gone, ticker off, or originating repository changed) are applied before deferring for reader
availability so stale entries cannot survive disablement or a repository switch and replay
later, and `announce_deploy` also checks the expected repository before reading the forge. A
pod without the `probe-merges` claim reads its own kept deployments through
`merge_sweep(..., scan=False)` so one path and one set of rules apply. Each project's turn —
its source choice, the `Forge.still_chosen` check before each kept read, the kept reads through
`_Sources.run`, and the scan — runs inside that project's own error boundary so a deleted
project ends only its turn and drops its entries. The round passes its chosen reader into
`announce_deploy` (no second `for_project` choice; an unanswered choice raises). An entry is
let go only on a definitive outcome (`answered is True` with no non-forge error: read from the
forge, ticker off, or repository changed) or a vanished project, and kept for the next round on
any excluded source (`NotCoveredError`, `not chosen.probes`, spent budget, silent provider,
refusal, share used, changed choice, hub stopping, or non-forge error) (card tsk-r2cwmh039tp9,
2026-12-25).

A deployment's read is held to the repository the project had when its delivery came, the
queued job as much as a kept entry (third round of #2851, 2026-12-26). The job is
`("deploy", project, id, repository_url)` carrying its delivery, and `_do` passes the repository
to `announce_deploy` as `expected_repository`.
`None` is never a wildcard: a GitHub `deployment_status` delivery for a project without a
repository is `ignored` (as GitLab's `same_repository` already does), `Worker.deploy_now` drops
one, `KeptDeploys` takes a repository always, `merge_sweep` lets an entry go when the project now
has another repository or none, and `announce_deploy` reads nothing for an expected `None`. Only
`UNCHECKED`, a direct call that names no repository, skips the check. Two repositories can
number their deployments alike, so the repository is part of the key in the queue and in
`KeptDeploys` alike: deliveries from the old and the new repository wait apart, and each is
checked on its own. Rejected: one job per deployment id, the later delivery replacing the waiting
one's payload when its repository differs (tried in the fourth round). The webhook callbacks can
finish in either order, so a delivery that captured the old repository could arrive last and
displace the valid one, which the check then discards, leaving nothing read (re-reviews of
#2851). Rejected as well: picking by a configuration generation, which the hub does not keep
for the repository URL. A project with a repository change can hold one extra job or entry for
the same id at most per repository seen, within the existing bounds (`QUEUE_MAX`,
`DEPLOYS_KEPT`). Reason: a deployment id
names a deployment of one repository. Before, a redelivery that also entered the queue read the
old id against a replacement repository after the kept copy was let go (Codex review), and an
entry kept while the project had no repository matched whatever repository came next, so a
detached repository that still held the webhook secret could have a deployment announced against
its replacement (Google review, security). Rejected: avoiding the duplicate job instead. That
leaves the queued job unchecked whenever no kept entry exists, while carrying the repository
covers both paths with one rule.

The merge scan reads with the reader the merge round chose for the project
(`announce_merges(…, reader=…)`), and only while it is still the project's choice:
`Forge.still_chosen` reads again from the database everything the choice rests on
(`ForgeAccess.kept_reader`: the URL, the owner, the namespace, the grants and a grant's end;
no forge asked), at the scan's start and before each merge's reads. A change stops the scan
with its cursor kept, so nothing is read with the old source or with one the round left out,
and the next round reads with its fresh choice; what was written is not written twice. The
question runs inside `_Sources.run`, so a project gone meanwhile (it raises) ends only that
project's turn. The merged list itself is one read (`merged_pulls`, at most its 20 pages), not
checked between its pages; on GitLab every request asks the grant again anyway. On GitLab a
complete reply whose body does not decode as asked (`outbound.Refused.undecodable`: a content
coding the hub did not ask for, a gzip stream without its footer or with a second member) is
that project's, never its host not answering; a transfer cut short or past its deadline still
is the host not answering (round 6).

`announce_merges` takes the waiting deliveries
(`waited`) beside the old `delivery` and `named_pr`. `stop` no longer waits for room: the
thread also looks at `stopping` after each job.

**Reason:** each delivery and each report queued a job of its own, so the queue had no bound,
and the same scan or read ran once per delivery. One scan reads every merge since its cursor
anyway, so the deliveries that waited for it lose nothing but their own scan, and
`origin.delivery` (§17.4) stays on the merge each named. A job left out is one the rounds make
anyway (a report without an observation, the merge round, the links); a deployment, which no
round reads on its own, is kept for the next merge round within its bounds (above).

**Rejected alternatives:**
- A queue that blocks its producers when full: a request would wait on the forge.
- Dropping the oldest job instead of the new one: `queue.Queue` has no such operation, and
  the newest is as likely to be made by a round.
- One merge job per delivery with a bound only: the same scan would still run up to the bound.
- A separate drain for kept deployments outside `merge_sweep`, or letting `announce_deploy`
  choose a reader a second time: earlier review rounds of #2629 showed a separate path drifted
  from the round's shares, outage scope, stale-reader checks and per-project error boundary.

## A probe round goes by source: a spent or slow source leaves out only its own projects

**Id:** 6b4691ef-8e84-412f-8afe-85e8e58da0be
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pfraffsdrnpb, item 4 (2026-12-13); `SOURCE_SECONDS` is the coder's number; contract `docs/api.md` §11.4 "Rate limits"; `hub/tests/test_probe.py` (`test_a_spent_budget_leaves_out_only_its_own_sources_projects`, `test_a_slow_source_takes_its_share_of_a_round_and_no_more`, `test_the_worker_waits_for_no_sources_budget`, `test_a_round_ends_at_the_first_read_the_forge_does_not_answer`)
**Revisit when:** rounds take longer than their interval because many sources take their share, or GitHub's own outages start to cost a deadline per source
**See:** probe.md#a-spent-forge-budget-stops-reads-until-its-reset-the-worker-waits-and-starts-each-round-elsewhere — d4a944d2-5e48-45e4-a93b-f528f43705ed — as of 2026-12-13
**See:** probe.md#a-gitlab-host-that-does-not-answer-leaves-only-its-own-projects-out-of-a-sweeps-round — f0bb34e7-bbef-453a-ba9f-c54cf310f6df — as of 2026-12-13

`probe._Sources` keeps one round's bookkeeping: each project's source (a GitHub reader's token
by `forge.source_of`, a GitLab project's own token) and its GitLab host. In `sweep` and
`merge_sweep` a spent budget leaves out its source's projects for the rest of the round, on
GitHub as on GitLab; a GitLab host that does not answer leaves out its projects; a read
GitHub does not answer at all still ends the round. Each piece of work is timed on
`probe._monotonic`, against its GitHub source or its GitLab host; once one took
`SOURCE_SECONDS` (60 s) in a round, its further work waits for the next round. The visibility
reads have a share of their own and never end the round. `Worker._after` no longer waits for
the operator's token's reset: the rounds come at their interval.

**Changed after the second review of #2629:** a read a provider does not answer at all no
longer ends the round: it leaves out that provider's projects (GitHub's, `GITHUB`, or a GitLab
host's) and the others are read. Choosing a project's reader is timed too (`_Sources.choose`),
against the source it found and against the choices' own share (`CHOICE`); once that is used,
the round takes only projects whose choice is kept (`Forge.kept_for`, `ForgeAccess.kept_reader`,
which ask the database only) and leaves the others for the next round. A piece of work that
reads many times asks `probe.share_used` between its reads: a project's links stop there
(`board/links.py`), and `links.due` gives the links oldest read first (`_oldest_first`, by the
read start kept with each observation), so the next round starts with those not read.
Rejected: ending the round on GitHub's silence as before (a GitHub outage stopped every GitLab
project's reads); a share checked only after a project's whole callback (one project's many
links overran it).

**Changed after round 2 of the reviews of #2629:** only a provider that does not answer at all
or answers a 5xx leaves out that provider's projects (`_provider_down`). Since round 3 "not at
all" is a positive sign the transports set (`ForgeUnavailableError.unanswered`: no connection,
a timeout, an answer cut short; GitLab's when the host gave no answer), never inferred from a
missing status, so a refusal raised without a status (no token, a GraphQL refusal before it
had one, an answer of no shape) is one project's; GraphQL errors are a `403` refusal, or a
rate limit for `RATE_LIMITED` (`forge.graphql_refusal`), and a repository a grant cannot see
is a `404`; a 4xx that is no rate limit (a 401, 403 or 404 of one
grant or one read) leaves out only that project, as a project no source covers. The choices
start at another project each round (`_rotated(…, "choices")`), so a slow choice at the front
does not take the share every round; once the share is used, a project whose repository is off
GitHub is still chosen, since its choice asks no forge (a GitLab reader, or a refusal, from the
database alone), and so it is read and an unlisted host's page still loses a stale URL. A
project's links are read in `due`'s order whatever their kind (`links._runs`: runs of commit
links and runs of the others, the others still in batches on GitHub), so commit links read
already do not keep a link never read from its turn.

**Changed after round 6 of the reviews of #2629:** the round passes the reader it chose to the
project's scan, which asks `Forge.still_chosen` inside `_Sources.run`, so a project deleted
or rechosen meanwhile ends only its own turn.

**Changed for card tsk-r2cwmh039tp9 (2026-12-25):** `merge_sweep` also includes projects with
kept deployments (`KeptDeploys`, see 2307f482) and reads them before each project's merge scan
through `_Sources.run` with the reader chosen here, checking `Forge.still_chosen` before each
kept read inside the project's own error boundary; a pod without the `probe-merges` claim runs
`merge_sweep(..., scan=False)` for its own kept deployments.

**Reason:** the worker reads one source after the other on one thread. A round ended at the
first spent budget whatever the source, and the next one waited for the operator's token's
reset, so one source's budget held every project's reads, those read through an App or an
owner's token included; and a source that answered slowly kept the thread for as long as
its projects' reads took. Leaving out a source's own projects keeps its budget its own.

**Rejected alternatives:**
- Waiting for each source's own reset in the worker: the thread would still sleep for one
  source while others could read; leaving it out of the round asks nothing of it.
- Ending the round on a slow source: the others would wait for the next round.
- A thread per source: the reads stay ordered and bounded today; one more thread per owner
  is more than the problem needs.

## A refused mint is kept a minute, and listing one's forge links is limited per human

**Id:** 9e70d30d-192a-489d-9aad-7057db65c814
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pfraffsdrnpb, item 5 (2026-12-13); the coordinator's go on the shape (cache in `GitHubApp.token`, a relink clearing it, `ratelimit.Limiter` on `GET /me/forge`); the numbers (60 s, 20 a minute) are the coder's; contract `docs/api.md` §11.4, §1.7; `hub/tests/test_forge_links.py` (`test_many_refused_mints_send_one_request_while_the_refusal_is_kept`, `test_a_mint_with_no_answer_or_a_spent_budget_is_not_kept`, `test_a_relink_asks_the_forge_again_for_a_mint_it_refused`, `test_a_mint_answered_after_a_relink_keeps_nothing`, `test_a_kept_refusal_replaced_at_the_bound_pushes_no_other_out`, `test_a_link_back_to_active_drops_a_refused_mint_kept_for_it`, `test_a_due_suspended_link_whose_mint_is_refused_is_minted_for_once_a_minute`, `test_listing_the_links_is_limited_per_human_before_the_forge_is_read`), `hub/tests/test_forge_access.py` (`test_a_read_that_brings_a_suspended_link_back_tells_every_process`)
**Revisit when:** the dashboard reads `GET /me/forge` on a timer, or a refused mint should be told apart from a suspension on a link on a user account
**See:** probe.md#a-link-on-a-forge-organisation-keeps-its-last-success-apart-from-its-last-check-and-one-process-claims-each-check — aa664ec0-22da-4cca-bf1e-f44f41ebbfe9 — as of 2026-12-13

`GitHubApp.token` keeps a mint the forge refused with an answer in `github_app._refused`, per
App and installation, for `REFUSED_SECONDS` (60): within it the same refusal is raised again
(`InstallationGoneError` with its state, or `ForgeUnavailableError` with the status) and
nothing is sent. A spent budget (which the budget holds itself) and no answer at all are not
kept. `forget_token` and `forget_all_tokens` drop it with the held token, so a relink, an
unlink, a replacement and a change of the link's status mint at once; `forge_links.link`
forgets the installation's tokens on every link it writes, the caller's own relink and a
first link included (a relink only updated its row before, keeping what was held). At most `REFUSED_KEPT`
(4096) entries; only a new key can push one out, the lapsed ones first, and a key kept
already is replaced in place and moves to the end. `GET /me/forge` counts against
`routes.forge_links.LISTS`, 20 a minute per human, and is `rate_limited` with `Retry-After`
beyond it, before any owner check, mint or list read.

**Changed after the review of #2642:** a mint runs outside the lock, so a relink could drop
what was kept while a mint asked before it was in flight, and that mint's refusal then stood
for its 60 seconds. Each forget of an installation raises its count (`_forgets`, and an
epoch for `forget_all_tokens` and for a count dropped past the bound); a mint takes the
count before it asks and keeps its answer, a refusal or a token, only if it is unchanged.
A change of the link's status that brings it back to `active` (an owner check, a listing's
mint, a replacement's check) also drops a kept refusal, here and on every replica
(`wakeups.forget_refusal_everywhere`, notice `refusal:<app>:<installation>`), and leaves a
held token as it is; a change away from `active` drops both, as before. At the bound, a
refresh of a kept key pushed out another one. `forget_token` also dropped the kept refusal
on every due retry of a suspended link (`forge_links.shown`, `ForgeAccess._by_link` drop a
held token so only a new mint says the link is back), so each retry minted again; those now
call `drop_token`, which drops the held token alone, and `forget_token` stays the full
forget of a relink, an unlink, a replacement and a status change. A successful mint drops a
lapsed refusal it finds. Round 2: a read whose mint brings a suspended link back
(`ForgeAccess._by_link`) drops a kept refusal on every process too, as the listing, the
owner check and a replacement's check do; a change away from `active` (a refused mint's
`_gone`, a failed owner check, a listing) drops tokens and refusal (`forget_token_everywhere`),
and `link` drops both on every link it writes.

**Reason:** a mint refused with anything but a suspension or a removal set no status, so
every read that chose the source and every listing minted again; and each listing reads the
forge for every link. A suspension was already retried at most every 10 minutes by the link's
status; this covers the refusals that leave no status.

**Rejected alternatives:**
- Keeping the refusal on the link's row: a write per refused mint, and a status the contract
  does not name.
- Limiting only the listings that reach the forge: whether one does is known only after the
  owner check's claim, which is itself a write.
- One minute for a suspension as well: the link's status already retries it every 10
  minutes; the minute only spares requests in between.

## A count of reads left counts only within a window, and a stand-in that ran out is a forge that did not answer

**Id:** 3b11697a-6add-47fd-9f8e-9fb6b1c2d64e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-e77g3nhqqnex, follow-up of PR #2592 (merged as 68527e29): the post-merge review the owner ordered (seq 305865, P1 and P2) and the lead's order on it (seq 305867, 306103: a follow-up pull request from main, no revert); where the count is dropped (in `_take` once a hold is over, in `_note_here` right after the hold is set, and in the shared row) is the coder's choice, not stated in the review or the order; `hub/tests/test_forge_transport.py` (`test_a_low_remaining_without_a_usable_reset_holds_once_and_then_reads_again`, `test_a_count_whose_poisoned_window_is_dropped_in_take_goes_with_it`, `test_a_count_whose_poisoned_window_is_dropped_in_note_goes_with_it`, `test_a_new_window_without_a_usable_remaining_carries_no_count_of_the_old_one`), `hub/tests/test_shared_budget.py` (`test_a_count_without_a_window_is_not_shared_and_holds_another_pod_once`), `hub/tests/test_forge_access.py` (`test_a_fresh_read_that_crosses_the_stand_in_deadline_is_forge_unavailable_on_the_views`)
**Revisit when:** the forge starts to send a count of reads left without a reset on purpose (a limit with no fixed window), or the §11.5 views get a refusal of their own for a stand-in installation that ran out
**See:** probe.md#one-transport-to-github-and-every-call-of-the-api-counts-against-its-sources-budget — ca19bd24-dbe1-410e-a90b-84eb94afc4e2 — as of 2026-12-30

A budget's `remaining` (ca19bd24) is the count the forge said was left in the window its
`X-RateLimit-Reset` names. Without a window it says nothing about when reads are possible
again, so it is used once and not kept:

- An answer whose count is low and whose reset is absent or unusable holds the source for
  `WAIT_UNKNOWN`, once, as `until` (`_note_here`); the count is then dropped, so it is
  neither kept in the process nor written to the shared row (`shared_budget.write` stores
  no count when neither the write nor the row has a reset).
- `_take` drops a count without a window together with a window that is over, before the
  floor check. Before, a count without a window re-armed the hold on every read once the
  first one lapsed: no read was sent again, so no answer could ever replace the count, and
  `_says_nothing` never let such a budget go. It now says nothing once its hold is over.
- A stored window that is poisoned is dropped with its count in `_take` and `_note_here`,
  as `_shared` and `_merge` already did.
- `_merge` ignores a shared count whenever the shared window is absent or rejected, also
  when the process holds a window of its own: otherwise an older replica's windowless count
  would become the count of that local window and could hold it until its end. The shared
  hold (`until`) still applies. A write to the shared row that names no window likewise
  leaves the count of a stored window as it is.
- A newer window in `_note_here` drops the old window's count whether or not the answer
  carries a usable count of its own, as `_merge` and the shared row take a new window.
  Before, an answer with a later reset and no count kept the old, spent count, which then
  held the source for the whole new window.

A fresh read of the Keep the Why family that ends after the deadline of the stand-in
installation it was read with (`ktw.Cache.get`, `serves_until`) is answered as a forge that
did not answer: `ktw_unavailable` with `forge_unavailable`, and no reason of a link on a
forge organisation. The §11.5 views (`ktw_reads._member`) check `not_covered` before the
error, and `errors.forge_refusal_for` answers `org:unanswered` by reader, so every reader
but the confirmer got 409 `probe_not_configured` there, also on a link on a user account,
while the Why answered 503 as this file (ca19bd24) and the changelog say. A link on an
organisation that stops serving during a read (`still_serves`) keeps `org:unanswered`: that
one is about the link.

**Reason:** a hold that renews itself on its own state, with nothing sent that could change
that state, stops every read of the source until the process restarts, and the shared row
carried it to the other replicas. A transient deadline overrun is no statement about the
installation link.

**Rejected alternatives:** keeping the count and dropping it only when a windowless hold
lapses (`_take` alone): the shared row would still carry it to processes that start later
and they would hold once more on a count that says nothing. Ignoring a low count without a
window altogether: an answer that is spent but names no reset would then not hold at all,
where `WAIT_UNKNOWN` exists for it. A revert of #2592: the owner ruled for a follow-up.

