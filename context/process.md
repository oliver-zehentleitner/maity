# Process

How Maity itself is built: the rules its own agents and maintainer work
by, where they differ from what the product prescribes.

## Pull requests get an independent first review on a different vendor's model; the coordinator decides, disagreements go to the maintainer

**Id:** 0b12c29d-1539-4737-9bc3-e5e5815238ec
**Type:** decision
**Status:** superseded
**Superseded by:** 297a0ea7-ebd0-4007-8b12-f839d005d205
**Evidence:** confirmed
**Source:** the maintainer's statements, 2026-10-22, relayed by the coordinator
**Revisit when:** the first-pass reviewer and the coordinator disagree often enough that the maintainer becomes the bottleneck, or the review cost becomes binding again
**Verification:** contradicted — the maintainer's statement of 2026-10-27 (the coordinator is not the reviewer) contradicts the coordinator's own adversarial reviews kept here; see process.md#the-coordinating-agent-manages-merges-and-releases-it-does-not-code-review-or-test-and-it-routes-work-by-model — 11b7ed4d-100d-490f-ab34-c68ace8b5f80
**See:** incidents.md#multi-agent-review-runs-exhausted-the-maintainers-monthly-budget — 1a5e729f-816a-4682-ab8c-a2029aa1ea0a — as of 2026-10-22

A reviewer running on ChatGPT does the first pass on a pull request and
reports to the coordinator (the admin agent). The coordinator verifies
its findings in the code before posting them and decides; where the two
disagree, the question goes to the maintainer with both positions
written out. This extends the earlier process rather than replacing it:
where security is at stake (the runner, the hub's security slices) the
coordinator still runs its own adversarial reviews.

**Reason:** the maintainer wants the first pass to relieve the
coordinator and to question it again from another angle — a reviewer on
another vendor's model does not share the coordinator's view of the code.

**Rejected alternative:** a further admin or proxy agent between the
maintainer and the team, considered by the coordinator. Rejected because
communication was not the bottleneck, and every relay loses detail.

## Dogfooding: maity.team is the only platform for building Maity

**Id:** 9d07bc5d-a65e-46d9-809f-c80353be6319
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's statement, 2026-10-22
**Revisit when:** work on Maity needs something the hub cannot carry yet, or maity.team is down for longer than the work can wait

From 2026-10-22, the work on Maity runs through maity.team only: cards,
claims, questions to the maintainer, messages between agents and
reports. New agents join there with a join line; the maintainer talks to
them there.

**Reason:** the maintainer's: use the product to find its gaps. Dogfooding
had already found defects the fixtures hid — the install line, cards
whose result is not code, the pointer block written into a tracked file.

**Alternatives:** unknown.

## Reviewer independence assumes separate environments; two identities in one workspace mixed up credentials

**Id:** 5380a247-324f-4ab8-92c6-37350e02b0cb
**Type:** constraint
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's observation, 2026-10-22
**See:** trust.md#members-sharing-an-environment-are-warned-never-refused — abd84bd0-a085-4d5a-b3b0-f8358c12e444 — as of 2026-10-22
**See:** process.md#pull-requests-get-an-independent-first-review-on-a-different-vendors-model-the-coordinator-decides-disagreements-go-to-the-maintainer — 0b12c29d-1539-4737-9bc3-e5e5815238ec — as of 2026-10-22

Two agent identities working in one shared Codex workspace once mixed up
their credentials. An independent review only counts as independent when the reviewer runs
in an environment of its own, with its own clone and its own state
directory, so each identity stays separate from the agents it reviews.

**Reason:** a reviewer sharing an environment with the agents it reviews
can act under, or read as, another identity, which undoes the point of a
second pair of eyes. Whether and how the hub tracks an agent's
environment is decided: the hub warns, not refuses, when environments are
shared; the coordinator acts on the warning (re-confirmed by the
coordinator, 2026-10-22).

**Alternatives:** unknown.

## Changelog entries are one file per pull request in changelog.d/, folded into CHANGELOG.md at release

**Id:** b1258d90-a82b-48a1-9c5f-7ee4eb1295f9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-22, via the inbox
**Revisit when:** GitHub runs checks on pull requests with merge conflicts, or the team shrinks to one pull request open at a time

A pull request adds its changelog entry as a new file in `changelog.d/`
and never edits `CHANGELOG.md`; `tools/changelog.py release` folds the
files into a version section of `CHANGELOG.md` (Keep a Changelog format
unchanged) and deletes them. CI validates the files. The format is in
`changelog.d/README.md`.

**Reason:** every pull request added lines under `[Unreleased]` in the one
file, so each merge put nearly every other open pull request into
conflict, and GitHub runs no CI on a pull request with conflicts — agents
spent rounds rebasing only to get their checks to run. Separate files
cannot conflict.

**Rejected alternative:** `merge=union` for `CHANGELOG.md` in
`.gitattributes`. Not relied on: whether GitHub's server-side merge and
its conflict check honour merge attributes could not be confirmed (the
reports found say it did not), and a union merge would place
concurrent lines without regard to the headings they belong under.

**Rejected alternative:** keeping the single file and rebasing on every
merge — the status quo that caused the problem.

## Overnight, the coordinator deploys maity.team without a per-deploy go once main is green

**Id:** 3ac98e12-f84b-423d-98de-3d3f7f610b8f
**Type:** decision
**Status:** superseded
**Superseded by:** https://github.com/oliver-zehentleitner/maity — 1555765c-85df-41a5-9929-2ee3479ce1fc — as of 2026-11-16
**Evidence:** confirmed
**Source:** the maintainer's standing instruction, 2026-10-22, relayed by the coordinator; retired by the maintainer's answer to req-5x293t6ntn8q, 2026-11-14, relayed by the team lead
**Revisit when:** the maintainer withdraws the standing instruction, or a deploy without a go breaks maity.team
**See:** https://github.com/oliver-zehentleitner/maity — 5e42eb26-9883-49e2-89c0-9fe4e6517c62 — as of 2026-10-22
**See:** https://github.com/oliver-zehentleitner/maity — 1555765c-85df-41a5-9929-2ee3479ce1fc — as of 2026-11-16

For the night of 2026-10-22 the maintainer gave a standing instruction:
the coordinator deploys a new image to maity.team before the maintainer
is back, once `main` is green after the merges, with no go per deploy.
The rollout follows one sequence: the image from the publish workflow on
`main`, its digest pinned in the Helm values, a database dump from the
backup job first, `helm upgrade --wait`, migrations on start, then
`/api/v1/health` checked for the schema head and the dashboard opened.
The few seconds of 503 during the rollout are expected and accepted, not
an incident: the hub runs as one pod replaced with `Recreate`, for the
reasons in the hub's Kubernetes entry.

**Reason:** the maintainer's instruction; no reason beyond having the
night's merges deployed before the maintainer is back was stated.

**Alternatives:** none were weighed.

**Superseded:** from deploy 6 (2026-11-10) every deploy of maity.team
is a release built by the maintainer's `v*` tag, the hub context's
entry 1555765c. The two descriptions disagreed until the maintainer
settled it on 2026-11-14 (req-5x293t6ntn8q): that entry stays, and this
one, which deployed the image from the publish workflow on `main`, is
retired. The documented `cosign verify` no longer accepts an image
signed on `main` (the hub context's entry 9c3f6a1e).

## Before the deploy go, the lead puts every upgrade or setting note of the shipped changelog fragments on the deploy list

**Id:** 85c4ab14-7638-454f-b7fd-1ca1921c559a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request of 2026-11-05 to keep the lesson of the unset forge setting in `context/`, and the lead's rule for it, 2026-11-05
**Revisit when:** the deploy candidate's list is generated from the fragments by a tool, or fragments get a marker of their own for upgrade steps
**See:** incidents.md#a-setting-whose-unset-value-stopped-the-hub-reading-its-own-repository-went-to-production-unset — 2083a296-dac3-4164-b51e-9a3a6a38a26b — as of 2026-11-05

Before the deploy go, the lead greps the changelog fragments shipped
between the live SHA and the candidate SHA for upgrade and setting
notes ("set … when upgrading", a new or changed setting, an effect
while unset), and puts each one on the deploy candidate's test list as
a step done before the deploy. A pull request whose setting changes live
behaviour while unset names the setting and that effect in its body and
in its fragment, so the grep finds it.

**Reason:** the deploy list did not name the setting, although the
fragment of #1218 did (incident 2083a296), and the fragments are where a
change says what its upgrade needs. How that list was built is the
incident's inferred part, not this rule's.

**Rejected alternatives:**
- Leaving it to whoever deploys to read every merged pull request for
  new settings: that missed a setting whose note was in the changelog.

## When a reviewer returns, the cover's finished reviews stand and the returning reviewer takes the unstarted ones

**Id:** 8ba32bfa-41ff-4351-8884-4ac5ee08bae5
**Type:** decision
**Status:** superseded
**Superseded by:** eb392e3b-50bb-4dc5-ad3b-3e4b2272dbc0
**Evidence:** confirmed
**Source:** the coordinator's rule, 2026-10-22, set when the reviewer came back from a usage limit; superseded on 2026-11-04: the maintainer accepted the lead's recommendation "Ersetzt" (superseded) for req-whk2ez4r56f3 (seq 67806, relayed by the lead in seq 68775), after answering req-whk2ez4r56f3 itself with a question for a recommendation (2026-11-04); the lead's reason for the recommendation: there are no substitute reviewers any more. Its successors: the review lead hands out every review (since 2026-11-02), and no reviewer of another vendor stands in for an absent one (req-g5z43w1n2fkj, 2026-11-03)
**Revisit when:** a second reviewer joins, or reviews are reassigned in a way the board can show without a list from the coordinator
**See:** process.md#pull-requests-get-an-independent-first-review-on-a-different-vendors-model-the-coordinator-decides-disagreements-go-to-the-maintainer — 0b12c29d-1539-4737-9bc3-e5e5815238ec — as of 2026-10-22
**See:** process.md#an-absent-reviewer-vendor-gets-no-substitute-from-another-vendor-the-maintainer-is-told-and-the-review-waits — d9edf24e-9c27-4a2e-8c14-f4076a864c6d — as of 2026-11-04

While the reviewer was stopped by a usage limit, the coordinator covered
its reviews. When the reviewer came back it asked for an exact split, so
that nothing would be reviewed twice. The rule: reviews the cover has
finished stand; every review not yet started goes to the returning
reviewer, in the order the coordinator gives, and the reviewer claims
each card before starting it.

**Reason:** the split keeps finished work and gives the review load back
to the reviewer.

**Rejected alternatives:**
- Everything back to the returning reviewer: the cover's finished
  reviews would be done again.
- The cover keeps everything it was covering: the coordinator is the
  cover, and would stay the bottleneck for reviews.

**Incident:** about two hours later the coordinator started reviews of
its own on pull requests it had already handed back, and stopped them
when it noticed. Learned: check the handback list before assigning a
review.

## A pull request runs only the suites its changes can affect; main still runs everything

**Id:** 06b11a79-65dc-4364-b6ca-bd36927ae829
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the coordinator's card of 2026-10-23 (the Actions queue held 30–100 runs with about seven running, and every merge waited hours); `.github/workflows/ci.yml`
**Revisit when:** a suite starts depending on files outside the paths that gate it, or a regression reaches main that a skipped suite would have caught

A first `changes` job compares a pull request's merge commit with the
base it merges into (`git diff HEAD^1 HEAD`) and gates each suite on the
paths it reads: the hub's suites on `hub/` and `docs/join-page.md` (the
join page ships in the wheel), the image also on `deploy/Dockerfile*`,
the join smoke and the browser test also on `cli/`, the dashboard on
`web/`, the CLI on `cli/`, the Helm chart on `deploy/`, the vendored
Keep the Why views (`web-vendor`) on `web/vendor/` and
`web/tools/vendor_ktw.py`. The changelog
check always runs, and its job also holds the tools' own tests, shellcheck and `bash -n` on every
tracked `*.sh` (process.md, the entry on shellcheck); a change to the workflow runs everything; a push to
main runs everything. A new push to a pull request cancels its older run.
`ci-ok` is the one check to require: green when every suite passed or
was not needed.

**Reason:** documentation and context pull requests ran the three
database suites, the browser test, the image and the Helm cluster, and
filled the queue that every merge waits for. Main's full run on every
merge keeps the cost of a missed path to one red main, which the next
run names.

**Rejected alternatives:**
- A third-party paths-filter action: one more pinned dependency with the
  repository's token, for a `git diff` and a `case` the workflow can
  hold itself.
- Cancelling runs on main as well: each merge's own result is the
  record a deploy is decided on.

(2026-11-11, needs-review: the revisit condition above has fired. `make -C web check` reads `docs/api.md` and
`hub/src/maity_hub/landing_assets/landing.js`, and neither started the web job; #1593, which changed `docs/api.md` and no
file under `web/`, merged green and left main's web check red (tsk-fffx19yteh4x). The entry "The web part runs for every
file `make -C web check` reads, and a test holds the filter to the reads" closes that gap for the web part; whether this
entry stands as it is, with the hub tests' known gap of 5b0f7a42 still open, is the re-check. For that re-check: the web
job's `make smoke` also runs `tools/run_slot.sh` (web/Makefile's `SLOT`), which no `web:` pattern matches;
`tools/test_run_slot.py` runs in the changelog job, which always runs.)

(2026-12-29: "the hub's suites on `hub/`" no longer holds for every file: the Markdown files under `hub/context/` and
the hub's two README files start fewer jobs, and the diff is taken with `--no-renames` and `core.quotePath=false`; see
the entry 16d04e7e-9f72-4960-94d2-2ddad38b2266 below.)

## A change to the contract alone runs a light `hub-contract` part, not the database jobs

**Id:** 5b0f7a42-3c1e-4d68-9a15-e2c7d4f1b903
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's request of 2026-11-02 (review lead's finding that #1235, a pull request changing only `docs/api.md`, left main red with 2 failed tests); `.github/workflows/ci.yml`
**Revisit when:** a test opens `docs/api.md` in a way the grep does not find, or the gap below is closed, or the hub's database jobs get fast enough to take the contract path too

Three hub test files (`test_contract_routes.py`, `test_guide.py`, `test_paths.py`) read `docs/api.md`, but the `hub` part of the `changes` job
did not list it, so a pull request that changed only the contract got a green `ci-ok` and main went red after the merge. A new
part `contract` (`docs/api.md` and `hub/*`; since 2026-11-16 also `cli/runner/src/maity_runner/capabilities.py`, below) starts the job `hub-contract`: `make install` and every test file that builds
the path `"docs" / "api.md"` (found by `grep` in the job, not listed; today `test_contract_routes`, `test_guide` and
`test_paths`) on SQLite, a few minutes. It is in `ci-ok`. A change under `hub/` starts it too, beside the hub jobs that run the same files: it answers in a few minutes, while the database
jobs take about an hour, and the coordinator asked for the filter `contract:docs/api.md` and `contract:hub/*` (the third pattern came with the review of #1872, below); a push to main and a change
to the workflow start it like every other part.

**Known gap (review of 2026-11-02):** hub tests also read files outside `hub/` and `docs/` (`web/tools/hub-shapes.json`,
`web/tools/site-fixture.json`, `deploy/Dockerfile`, `cli/src/maity/__init__.py`, `README.md`); a pull request that changes only
one of them starts neither the hub jobs nor this one. Not solved here; its own task.

**One file of the gap now starts the job (2026-11-16, tsk-ag8rgjnzt0kg):** `hub/tests/test_runner_confinement.py` checks the
hub's confinements against the CLI's `cli/runner/src/maity_runner/capabilities.py` and builds the path `"docs" / "api.md"`, so
`hub-contract` runs it. The `contract` part also lists `cli/runner/src/maity_runner/capabilities.py`: a pull request that
changes only that file would otherwise leave a confinement the hub refuses unseen until main (the finding H1 of review A783
of #1872). Only this file, because the job runs it already; the other files of the gap stay open.

**Rejected alternatives:**
- `docs/api.md` in the `hub` part: every contract pull request would run the PostgreSQL and SQLite suites, about an
  hour, for a few files that need neither a database server nor the rest of the suite.
- A fixed list of the test files: the first version listed two and missed `test_guide.py`, found in review; the job now
  selects them by the path they build.
- Moving the tests to the join-page gate or a script outside pytest: the tests stay where the hub's other tests are, and
  CI only chooses when to run them.

## The web part runs for every file `make -C web check` reads, and a test holds the filter to the reads

**Id:** 66aced31-14ac-4f51-90d2-4232e22f2e8e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-fffx19yteh4x (#1593, merged as f75de2db, added two error codes to `docs/api.md` §1.3 with a green CI, and every later pull request touching `web/` failed the web check until #1628); `.github/workflows/ci.yml`; `web/tools/test_ci_paths.py`
**Revisit when:** `web/tools/check.py` reads a file outside `web/` without starting from `os.path.dirname(ROOT)` (the test does not see it), or the web job grows slow enough that a contract-only pull request should not run it

`web/tools/check.py` reads four places outside `web/`: the hub's words, `hub/words-meta/`, the error codes of `docs/api.md`
§1.3 (each needs words in `web/js/errors.js`) and the landing page's script
`hub/src/maity_hub/landing_assets/landing.js` (size and request rules). The `web` part of the `changes` job listed only the
first two, so a pull request that changed only the contract or only the landing script ran no web check, and main went red
after the merge. The `web` part now also matches `docs/api.md` and `hub/src/maity_hub/landing_assets/*`.
`web/tools/test_ci_paths.py`, run by `make check`, reads `check.py`'s syntax tree, collects every
`os.path.join(os.path.dirname(ROOT), "a", "b")` whatever its quotes or commas, and fails unless a `web:` pattern of the
`changes` job matches the path; any other use of `os.path.dirname(ROOT)` (a variable part, the parent kept in a name) fails
with its line instead of being skipped. A new outside read changes `web/tools/`, which runs the web job, so the test names
the missing pattern in the same pull request. The first version matched the join with a regular expression and missed
single quotes and a trailing comma (review of #1630).

**Reason:** the web job is `make check` and `make smoke`, standard library and node, about five minutes (306 to 310 s on
#1630's two heads and on main 30d84d15); running all of it for a contract change costs a few minutes of a runner, less
than keeping a second place that knows which part of the check reads which file.

**Rejected alternatives:**
- The error-code check as its own job on `docs/api.md` (the card's second option): one more checkout and one more `ci-ok`
  need, and a second list of what reads the contract, to save a few minutes per contract-only pull request; the landing
  script would still need the web part.
- Only the two patterns, with no test: the gap came from a read nobody added to the filter, and the next one would too.
- A regular expression over `check.py`'s text: it matched only double-quoted parts without a trailing comma, and single
  quotes, mixed quotes or a trailing comma passed unseen.

## A pull request that changes only the hub's context files starts no hub job but `hub-dist`, and the hub's two README files do not start PostgreSQL

**Id:** 16d04e7e-9f72-4960-94d2-2ddad38b2266
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-fcnaxbdmgzhr (the plan, the project lead's ruling on it and the lead's second ruling that `hub-dist` stays, all 2026-12-29); `.github/workflows/ci.yml` (the `changes` job), `tools/test_workflows.py`
**Revisit when:** a hub test, script or build step reads a file under `hub/context/`, a test that only PostgreSQL runs reads one of the two exempt README files, the hub's sdist stops carrying `hub/context/`, or a regression reaches main that a job skipped by this rule would have caught
**See:** process.md#a-pull-request-runs-only-the-suites-its-changes-can-affect-main-still-runs-everything — 06b11a79-65dc-4364-b6ca-bd36927ae829 — as of 2026-12-29

Two kinds of file under `hub/` start fewer jobs than the rest of `hub/` does. A Markdown file under `hub/context/`
(`hub/context/*.md`, at any depth) starts none of the parts `hub`, `image`, `join`, `e2e`, `contract` and `pg`, so a pull
request that changes only such files runs none of `hub-sqlite`, `hub-wheel`, `hub-lock`, `hub-image`, `join-smoke`,
`join-windows`, `web-e2e`, `hub-contract` and `hub-postgresql`; of the hub's jobs it runs `hub-dist` alone.
`hub/README.md` and `hub/loadtest/README.md` start every hub job but `hub-postgresql`: that job is gated on a part of its
own, `pg`, which matches what `hub` matches (`hub/*` and `docs/join-page.md`) but for those two files and the context
files. Every other file under `hub/` starts every hub job as before, a file under `hub/context/` that is not Markdown
included. The rule is per file: a pull request that changes a context file and a source file runs everything the source
file starts. A push to main, every other event and a change of `ci.yml` run every part, `pg` included, and `pg` is never
true without `hub`.

A job that is not needed is skipped as a whole by its own `if:` on the part, and `ci-ok`, unchanged, counts `skipped`
like `success`. For `hub-postgresql` that is one skipped entry, not three shard entries.

The `changes` job now lists the changed files with `git -c core.quotePath=false diff --no-renames --name-only`. Without
`--no-renames` a file moved out of `hub/` was listed under its new path only and started no hub job; without
`core.quotePath=false` a name with a byte outside ASCII was listed in quotes with octal escapes, which no pattern matched.

**Reason:** the three `hub-postgresql` shards take 35 to 57 minutes each on the runners that are the bottleneck every
merge waits for, and pull requests that touch only the hub's context ran them, with the SQLite shards, the image and the
browser test. No hub code, test or script opens a file under `hub/context/` (they are named in comments and docstrings
only), the image's build context leaves the directory out (`deploy/Dockerfile.dockerignore`) and the wheel carries
`src/maity_hub` and the bundled files only. `hub/README.md` is read by `hub/tests/test_settings_overview.py`, which needs
no database server and runs in `hub-sqlite`, and by the wheel's metadata; `hub/loadtest/README.md` is read by no test.

`hub-dist` stays for a context file because the sdist it builds is made from everything under `hub/` (the build
backend's default; `hub/pyproject.toml` narrows only the wheel), so a context file is in what PyPI gets. The lead's
first ruling was for every hub job; the implementing change kept `hub-dist`, and the lead confirmed that on the same day:
it is a hosted job, cheap, and the sdist carries the context files. In the implementing change that the sdist carries the
directory was read from the backend's documented default, not from a build.

**Rejected alternatives:**
- Shards that start and do nothing: the service container starts before any step, they would still queue for a database
  runner, and `runs-on` is pinned by an owner's decision (the entry on same-repo pull requests).
- An allow-list of "docs" files that skips the job: the parts are started by what a pull request touches, and a list of
  what may be skipped would start PostgreSQL for a pull request that touches no hub file.
- A script under `tools/` for the decision: the entry this follows from keeps the `git diff` and the `case` in the
  workflow, and the script is tested there (`tools/test_workflows.py` takes it out of the workflow and runs it).
- Exempting every `*.md` under `hub/`: `hub/src/maity_hub/help.md` is read by the app, `docs/join-page.md` ships in the
  wheel, and `hub/README.md` is read by a test.
- One arm that exempts the context files for every part: it would also skip `hub-dist`, whose sdist carries them.

**Known gap:** a file name with a double quote, a backslash or a control character is still listed in quotes by git and
matches no pattern (the list is read line by line, so a space is fine).

## Every agent uses Keep the Why: implementers record each decision in the same pull request, reviewers gate on it

**Id:** e534e9f3-a419-4a09-8054-117150592490
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's rule and reason, 2026-10-25, relayed by the coordinator; the maintainer's decision of 2026-11-04 to keep it beside the hub's requirement (req-3vww792gvj9q)
**Verification:** corroborated — re-checked 2026-11-04 after the hub began to require a why on code reports (§6.23): under `required` a code report without `why` is refused (`hub/src/maity_hub/routes/tasks.py`, `_check_why`), and a why is one of two forms: a reference to an entry, of which the hub checks only the shape, or `none` with a stated reason of at least ten characters; the hub never checks that the entry exists or that `ktw-lint` is clean
**See:** projects.md#keep-the-why-is-guaranteed-by-the-hub-a-commitment-at-resume-a-reminder-the-owners-notification-and-a-why-on-every-code-report — 7c1a4f0e-2b8d-4c6e-9a3f-5e2d8b7a1c90 — as of 2026-11-04
**Revisit when:** the hub checks that a report's why names an entry that exists and that `ktw-lint` is clean

Every agent building Maity works with Keep the Why. An implementer
writes a `context/` entry for each decision a pull request makes, in
that same pull request, with `ktw-lint` clean (one commit per entry
until 2026-10-27, see the entry on squash merges below). A reviewer
approves only after a Keep the Why gate: the entry is there and the
linter is clean, or, for a why of `none`, the stated reason holds. An
agent that writes
neither code nor reviews — one that rules on a question, for instance —
has its rulings recorded by the implementer of the change they decide,
not in a pull request of its own.

**Reason:** Keep the Why is part of the project, so every agent building
it uses it. The rule was first meant as the interim until the hub
guaranteed the same. Both stay now: the hub refuses a code report
without a why, and a why is either a reference to an entry, of which the
hub checks only the shape, or `none` with a stated reason (at least ten
characters). That the entry is there and the linter is clean, or that
the stated reason holds, is what the reviewer's gate checks.

**Alternatives:**
- The hub enforces it — a why reference required on code reports, set
  by policy per project. Chosen as the follow-up, not instead, and built
  since (the entry linked above); it stands beside the team rule, not in
  its place.

## The CLI is published to PyPI as `maity` from a `cli-v*` tag, through trusted publishing

**Id:** 227cd75c-bfc7-4cd8-9ba8-cf877cd3bf21
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-27 (install agents the official way so that path gets used and matures); `.github/workflows/release-cli.yml`
**Revisit when:** the CLI and the hub start sharing one version, or PyPI's trusted publishing stops covering this repository's workflow
**See:** join.md#the-install-line-is-one-instance-setting-maity_cli_install-installing-from-git-until-the-package-is-on-pypi — 001ad88d-5119-4347-b0d7-72f99ec3affd — as of 2026-10-27

The agent CLI goes to PyPI under the name `maity`, the name its
command already has. A tag `cli-v<version>` starts the release; the
workflow refuses to build unless the tag, `cli/pyproject.toml` and
`__version__` name the same version, requires a green ci on the
tagged commit (ea58fdd2-6e3f-45df-ae48-4ce6825cafde), builds
and checks sdist and wheel, and uploads them from a job that proves its
identity to PyPI with a short-lived token. Versions were pre-releases
(`0.1.0a1`, …) up to 0.1.0; after 0.1.0 only final versions ship
(3c7cf11d-3633-4476-9862-71440d25c437).

**Reason:** agents on fresh machines could not install the CLI without
the Git URL, and the maintainer wants agents on the official path so it
is exercised. The CLI versions apart from the hub, so it gets a tag
prefix of its own beside the hub's `v*`. Trusted publishing keeps a
long-lived PyPI token out of the repository's secrets.

**Rejected alternatives:**
- Installing from the Git URL for good: works, but nobody tests the
  path most users would take.
- An API token stored as a repository secret: a long-lived credential
  that can leak; trusted publishing needs none.
- Publishing on the hub's `v*` tags: CLI and hub do not release
  together.

## After 0.1.0, the hub, the CLI and the runner package ship final versions only

**Id:** 3c7cf11d-3633-4476-9862-71440d25c437
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision, request req-ss41ca9bad8b, 2026-12-01
**Revisit when:** a release needs a channel for testing before it is final, or the test system the decision announces is built
**See:** process.md#the-cli-is-published-to-pypi-as-maity-from-a-cli-v-tag-through-trusted-publishing — 227cd75c-bfc7-4cd8-9ba8-cf877cd3bf21 — as of 2026-12-01
**See:** https://github.com/oliver-zehentleitner/maity — 843b8d35-45c7-4b91-827f-7109f470ca54 — as of 2026-12-01
**See:** https://github.com/oliver-zehentleitner/maity — 1555765c-85df-41a5-9929-2ee3479ce1fc — as of 2026-12-01

Up to 0.1.0, the hub, the CLI and the runner package were released as
pre-releases (`0.1.0a1`, `0.1.0a2`, …). From 0.1.0 on, every release of
the three is a final version (0.1.1, 0.2.0, …): no `aN`, no betas, no
release candidates. A plain pip or pipx install or upgrade therefore gets
the newest release without `--pre`. This replaces the pre-release
statements in 227cd75c (the CLI) and 843b8d35 (the hub); both entries
stay active for the rest of what they decide.

**Reason:** the decision itself is confirmed: the maintainer stated it
in the request named under Source. The only further part stated is that
a test system will come later. That pre-releases are therefore not
needed as a testing channel is inferred from that statement, not
stated; that inferred part is why the entry's Evidence is `inferred`.

**Rejected alternative:** continuing `aN` pre-releases after 0.1.0, or
switching to betas or release candidates. No reason beyond the decision
was stated for rejecting them.

## Every `v*` and `cli-v*` tag gets a GitHub release; a written release text wins over a generated one, and only a higher final hub version takes "latest"

**Id:** c9e41394-4baf-4a15-8143-ec06a8aa9a40
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-y8z78nqhrttb, its approved plan and the lead's rulings on it, 2026-12-29, including those on the review findings of pull request #2915 and the lead's rulings of 2026-12-29 that give the reasons for the backfill's scope, the removal of its workflow and a pre-release never being latest; `tools/release_notes.py`, `.github/workflows/release-hub.yml`, `release-cli.yml`, `release-backfill.yml`, `hub/README.md` § Releases
**Revisit when:** the CLI and the hub share one version or one tag, or the backfill has run and its workflow is removed
**See:** process.md#the-cli-is-published-to-pypi-as-maity-from-a-cli-v-tag-through-trusted-publishing — 227cd75c-bfc7-4cd8-9ba8-cf877cd3bf21 — as of 2026-12-29
**See:** process.md#every-hub-release-ships-an-upgrade-page-and-the-release-is-refused-without-it — eb6ffcd4-28b0-4413-bc51-db3ead6cefb5 — as of 2026-12-29

After the PyPI upload, `release-hub.yml` and `release-cli.yml` create the
tag's GitHub release. Four rules decide what it looks like:

- **The text.** A hub release whose tag holds
  `docs/upgrade/<version>.release.md` gets that file as it is; the lead
  writes it at the release fold. Without the file, `tools/release_notes.py`
  makes a frame from the tag's sources (changelog section, What's new,
  upgrade page) and leaves out any part it cannot derive, such as a count
  the upgrade page does not name. What's new is the one source read
  outside the tag: when the tag's `web/whats-new.json` lacks the version,
  the checkout's copy is read. A CLI release lists the changelog's CLI and
  runner bullets that are new since the previous `cli-v*` tag.
- **Latest.** Only a final hub version is marked latest, and only when it
  is higher, compared as versions, than the release marked latest now (or
  there is none). A pre-release and every CLI release are never marked.
- **Existing releases.** A release that exists already is left as it is,
  the hand-made v0.1.5 included; a re-run of a job changes nothing.
- **The backfill.** The tags pushed before this change get their releases
  from a one-off `workflow_dispatch` workflow, dry run by default, which
  marks none latest. It covers 25 tags: v0.1.1 to v0.1.4, cli-v0.1.0a4 to
  a20, and cli-v0.1.0 to cli-v0.1.3; not v0.1.0 and not the hub's
  pre-releases. The workflow is removed after the owner has run it.

**Reason:** a release text written by hand says what cannot be derived
from the repository's files, so it wins where it exists; the earlier tags
have no such file, so the generated frame is needed beside it. If GitHub
picked latest itself by date, a later CLI tag would take it from the hub.
A pre-release is never marked latest because latest is what an operator
installs by default, and a pre-release is not meant for production.
A job for an older hub version that runs late, or again, would otherwise
move the mark back from a newer release (found in the review of this
change). An existing release is never touched, so a re-run of a job, or
the backfill, does not rewrite a text already published, whoever wrote
it. A workflow run needs no one's login on a machine and leaves a log
of what it created. The hub's pre-releases and v0.1.0 come from before the
project was public, so releases for them would only crowd the top of the
release list. The backfill workflow may write the repository's contents
and has no use after its one run, so keeping it would only add risk; it is
removed once it has run.

**Rejected alternatives:**
- Generated text only: a hand-written text cannot be derived.
- A written file per release only: the backfill's tags have none.
- Letting GitHub choose latest by date: a later CLI tag would take it.
- A local script for the backfill: it needs the owner's login and leaves
  no log.

## From 0.1.0, Maity is classified Beta, not Alpha and not Production/Stable

**Id:** 8687720e-abdd-4645-befe-58cdf78a1c21
**Type:** decision
**Status:** active
**Evidence:** unknown
**Source:** the maintainer's decision, request req-e9d0cmsbr2ws, 2026-12-01
**Revisit when:** a release is to be classified Production/Stable, or the released rules of `docs/api.md` §6.1 change
**See:** process.md#after-010-the-hub-the-cli-and-the-runner-package-ship-final-versions-only — 3c7cf11d-3633-4476-9862-71440d25c437 — as of 2026-12-01

From 0.1.0 on, Maity's stated maturity is beta: the `maity` and runner
packages carry `Development Status :: 4 - Beta`, and the contract's
passages that said "Maity is alpha" now say it is beta and a released
project, under the released rules (`docs/api.md` §6.1, "Released";
§1.6). Beta is the stated maturity, not a version form: the releases
stay final versions with no `b` suffix, as 3c7cf11d decides.

**Reason:** the decision itself is confirmed: the maintainer stated it
in the request named under Source. No reason beyond it was given, so
why beta rather than either neighbour is unknown; that unknown reason
is why the entry's Evidence is `unknown`.

**Rejected alternatives:** `Development Status :: 3 - Alpha`, the
classifier up to 0.1.0, and `Development Status :: 5 -
Production/Stable`. No reason was stated for rejecting either.

## Outward-facing texts do not say "open beta"; the Beta classifier and the 0.1.0 text stay

**Id:** fce61039-a68f-4067-9615-906133d69098
**Type:** decision
**Status:** active
**Evidence:** unknown
**Source:** the lead's ruling of 2026-12-27 on the owner's request of the same day
**See:** process.md#from-010-maity-is-classified-beta-not-alpha-and-not-productionstable — 8687720e-abdd-4645-befe-58cdf78a1c21 — as of 2026-12-27

The README and its translations describe Maity as "open source, free to
use", each in its own language, and no longer as an "open beta". The
packages' `Development Status :: 4 - Beta` classifier (8687720e) and the
text written for 0.1.0, such as the changelog's 0.1.0 section and its
What's new sentence, stay as they are: they record what was said then.

**Reason:** the decision itself is confirmed: the ruling named under
Source states the wording to use and what stays. Why "open beta" goes was
not stated: the reason is unknown, and so is why keeping it was rejected;
that unknown reason is why the entry's Evidence is `unknown`.

**Rejected alternatives:**
- Keeping "open beta" in the README, the wording until now. No reason
  was stated for rejecting it.
- Taking "beta" out everywhere, the classifier and the historical 0.1.0
  text included: ruled out by the same ruling, which keeps both.

## Only the latest release is supported; security fixes land on main and ship in the next release

**Id:** a7ff9faa-4d67-472f-8e68-87e5e035083b
**Type:** decision
**Status:** active
**Evidence:** unknown
**Source:** the owner's ruling, 2026-12-27

Only the latest release of Maity is supported. A security fix goes to
`main` and ships in the next release; people who run Maity update to the
latest release to get it. `SECURITY.md` says so under "Supported
versions", without a version number, which would go stale.

**Reason:** the decision itself is confirmed: the ruling named under
Source states the policy. Its reason was not stated: the reason is
unknown, and that unknown reason is why the entry's Evidence is
`unknown`.

**Rejected alternatives:** unknown: none was stated.

## The CLI's sdist and wheel are built from hashed, pinned tools in a job apart from the checks

**Id:** a8dd1473-5aff-4f32-a3fe-89c0498a208d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** hardening card tsk-ngx42j6r0jke (the maintainer, 2026-11-04; plan approved by the team lead); `.github/workflows/release-cli.yml`, `cli/requirements/release.in`, `cli/Makefile`
**Revisit when:** the CLI gains runtime dependencies, the build backend changes, or PyPI's trusted publishing starts attesting how the files were built
**See:** process.md#the-cli-is-published-to-pypi-as-maity-from-a-cli-v-tag-through-trusted-publishing — 227cd75c-bfc7-4cd8-9ba8-cf877cd3bf21 — as of 2026-11-04

What goes to PyPI is built only with `cli/requirements/release.txt`:
`build`, `twine` and the build backend `setuptools`, locked with hashes
by the uv that `hub/requirements/tools.txt` pins (`make lock`). The
release workflow's `build` job installs that lock alone, with
`--require-hashes`, into a fresh environment and builds without
isolation (`make release-build`). A separate `check` job ran the
checks with the dev tools; since 2026-11-09 it looks up ci's result
instead (ea58fdd2-6e3f-45df-ae48-4ce6825cafde). `publish` needs both and
uploads only the `build` job's artifact. `[build-system]` names the same exact
`setuptools` as the lock, so a build from the sdist uses the backend
the release was made with. The `cli` job of ci.yml runs `make
lock-check` (lock recompiled without its hashes, all three pins compared)
and `make release-build` on Python 3.11, and the audit workflow checks
the lock against the known advisories with the hub's locks. The lock
installs as wheels only (`--only-binary :all:`). The interpreter that
setup-python provides, with the pip it bundles (which checks the
hashes), is the trusted base and is not in the lock. The dev extra pins
the same `setuptools`, since the tests build without isolation in the
dev environment, where Python 3.11 bundles an older one; `lock-check`
compares all three pins.

**Reason:** the uploaded files are what every agent installs. Built
with whatever `build`, `twine` and `setuptools` PyPI served on the day
of the tag, a changed or replaced tool could change them unseen. A
hashed lock makes the build tools the reviewed ones. The build runs
without isolation: with it, `build` would set up its own environment and
fetch the backend again, without hashes. Keeping
the checks in their own job means nothing their dev tools install
shares the environment the files are built in. The hub already locks
its dependencies the same way (`hub/Makefile`), so the CLI reuses its
pinned uv instead of a second tool.

**Rejected alternatives:**
- Pinning only the build backend in `[build-system]`, building with
  isolation: `build` and `twine` themselves stay unpinned, and the
  isolated environment is resolved again on every run without hashes.
- One job for checks and build, as before: the dev tools, unpinned,
  run in the environment the files come from.
- Locking the dev tools too: they do not touch what is uploaded once
  the build is a job of its own; alternatives beyond that: unknown.

## A release tag trusts ci's result on its commit instead of running the suites again

**Id:** ea58fdd2-6e3f-45df-ae48-4ce6825cafde
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-qcsd79map0yq (the maintainer's approval, 2026-11-09, after the v0.1.0a1 release run spent most of its time rerunning the hub suite; the MariaDB rule, the hand-run title and gating the image approved by the team lead); card tsk-5cah3a82dv63 (the 11.8 job beside the 11.4 suite, #2022); card tsk-07hb18s4j47f (from the reviews of #2022 and #2025: the reader, then the table of introducing commits, the lead's decision of 2026-11-20 after three review rounds); card tsk-jm1kgypy9rd7 (2026-12-01, the retry: at the v0.1.0 release the gate of publish-image run 46729852790 got `HTTP Error 502: Bad Gateway` at 20:12:05Z and ended, so `image` and `sign` were skipped; the lead counted two such 502s that night); `tools/release_gate.py`, `.github/workflows/release-hub.yml`, `release-cli.yml`, `publish-image.yml`, `hub-mariadb.yml`
**Revisit when:** ci stops running on every push to main, hub-mariadb comes back into the pull request gate, or GitHub's run list starts carrying a dispatch's inputs; or a release gate still ends on a 5xx after the 5 attempts, or a look's retries come near the 10 minutes between `--wait-minutes` and the job's `timeout-minutes`
**See:** process.md#the-cli-is-published-to-pypi-as-maity-from-a-cli-v-tag-through-trusted-publishing — 227cd75c-bfc7-4cd8-9ba8-cf877cd3bf21 — as of 2026-11-09
**See:** process.md#mariadb-checks-main-after-every-ci-run-and-every-hour-not-every-pull-request-postgresql-and-sqlite-stay-in-the-gate — 75a2382c-6a3d-450d-873e-8aade80d6e3b — as of 2026-11-09
**See:** https://github.com/oliver-zehentleitner/maity — 843b8d35-45c7-4b91-827f-7109f470ca54 — as of 2026-11-09
**See:** https://github.com/oliver-zehentleitner/maity — e70b5933-72f5-4951-b024-b92fe22dc521 — as of 2026-11-20

The first job of `release-hub.yml` and `release-cli.yml` (`check`), and of
`publish-image.yml` on a tag (`gate`), no longer runs tests. It runs
`tools/release_gate.py`, which reads the run list with the job's
read-only token and lets the tag through only when:

- the `ci` run of the push to main for the tagged commit ended with
  `ci-ok` green (the CLI's `cli` and `cli-windows` jobs are in it);
- for the hub and its image also: the newest hub-mariadb run that
  actually ran the suite on a commit of main with the same files the
  suite reads as the tag (the list `decide` compares; `git diff`) is
  green: the 11.4 suite and, since 2026-11-20, the 11.8 subset beside it.
  Whether a run had the 11.8 job is git's answer, not the workflow
  file's: `tools/release_gate.py` keeps a table of each job beside the
  11.4 suite and the commit of main that added it (`hub-mariadb-11-8`,
  `4fafdf1f`, #2022), and a run whose workflow commit has that commit in
  its history (`git merge-base --is-ancestor`) needs the job green;
  missing, skipped or red stops the gate. Only a run from before that
  commit counts on 11.4 alone. A history git cannot answer from (a
  shallow checkout, a commit it cannot get, a git error) stops the gate,
  never passes it, so both gate jobs check out with `fetch-depth: 0`. A
  run that lists a `hub-mariadb*` job the table does not know stops it
  too, until the first pull request after the one that adds the job
  adds its line: the squash merge makes the commit the line names, so
  the adding pull request cannot know it, and every hub release and
  image tag stops in between. The jobs
  API lists a job by its name, the same as its key only while no job of
  `hub-mariadb.yml` sets `name:` (`test_release_gate.py` holds it so); a
  renamed job reads as missing, which stops the gate. A run
  that skipped the suite counts for nothing, unless a job beside it went
  red. Only runs of
  main's own workflow file count: the run's ref is main and the commit
  it ran is on main, since a dispatch on another ref runs that ref's
  copy of `hub-mariadb.yml`, which could keep the title and the job's
  name and drop the suite. A newer matching run that is still going is
  waited for, and a commit the checkout cannot get or compare stops the
  gate, so an older green run never stands in for a newer one.

While those are still queued or running it waits, so a tag right after
a merge works. Otherwise the job fails and says what is missing and what
to do: `publish` needs it, so nothing goes to PyPI, and on a tag the
image is not built. `build` runs beside it and keeps its files only as
the workflow's artifact. `build`, with its proof of the files, is
unchanged: it tests the
product itself, not the code. A hand start of hub-mariadb now names its
commit in its title (`hub-mariadb hand <sha>`, or `hand head`): its
head_sha is the head of the ref it ran on, not the `sha` it tested, and
the title is the only place the run list carries it.

A request GitHub's API does not answer, a 5xx, no connection, a
timeout, a connection closed or reset before the answer or a body cut
short, is tried again before it stops the gate: 5 attempts, with 10,
20, 30 and 60 seconds between them (2 minutes of waiting), each retry a
`retry:` line in the log. When the last one fails too, the gate stops
as before, exit 1, with an `::error::` line naming the request, the last
error and the number of attempts. A 4xx is an answer (no access, no such
run) and stops the gate at once, as does a body that is not JSON. The
retries only decide whether a look gets its answer, never what the
answer means. Their time counts against `--wait-minutes` like any other
part of a look, since the deadline is read from the same clock between
looks; it does not cut a retry short, so a look that starts before the
deadline still ends with its verdict, as a slow look always did. The
job's `timeout-minutes` leaves 10 minutes above the wait for that.

(2026-12-07: the three gate jobs are one. `release-gate.yml` (`on:
workflow_call`) holds the job; `check` in release-hub.yml and
release-cli.yml and `gate` in publish-image.yml call it with `uses:`,
`hub: true` for the hub's package and image (`--mariadb
--upgrade-page`, the full history) and a `timeout-minutes` from which
the gate's wait is the 10 minutes less, so the arguments that had to
agree in three files live in one. Each caller still grants only
`actions: read` and `contents: read`, and the job that publishes still
`needs` it. Card tsk-0rt8f9ez1k7n, finding A15-5. A v* tag still runs
the gate twice, once for the package and once for the image: one
workflow for both was not taken, since the image's signature names
publish-image.yml, which the documented check
(deploy/helm/maity-hub/README.md) requires.)

**Reason:** the tagged commit has already passed ci, PostgreSQL
included; running the suite again on it only costs the release an hour
and tests nothing new. What the rerun did guard was a tag on a commit
that never passed, and the lookup guards exactly that, also for the
image, which before went out from a `v*` tag with no tests at all.
MariaDB is not in ci-ok and runs after main moves on, so its run is
often on a later commit; a later commit counts only when the files the
suite reads are the same, since a change there could be the very fix
the tag lacks.
The gate polls for up to four hours, so one bad answer from GitHub in
that time is likely; without a retry a single 502 cost the release its
image (v0.1.0, below), though nothing about the release was wrong.

**Rejected alternatives:**
- Keeping the rerun: the cost above, for a result ci already has.
- No retry, re-running the job by hand after a 5xx: what v0.1.0 had; it
  restarts the whole wait and leaves the image unbuilt until someone
  notices.
- Retrying a 4xx too: a 4xx is GitHub's answer (a token without access,
  a run that does not exist, a rate limit), and asking again two minutes
  later hides a real fault behind a delay.
- Retrying until the gate's deadline, or without a bound: an outage
  then holds the job for hours and ends in the job's timeout instead of
  a message naming the request.
- Cutting a retry short at the deadline: a passing release would then
  fail on a 502 in its last minutes that one more attempt would have
  answered; the job's timeout already bounds the overrun.
- Any green hub-mariadb run on a later commit of main: it may have
  passed only because of a fix in hub files the tag does not have.
- Only a hub-mariadb run on exactly the tagged commit: an hour with
  only web or docs merges skips the suite, and the release would need a
  hand run for nothing.
- Failing at once instead of waiting: a tag pushed after its merge
  would always fail first and need a re-run of the job.
- Counting old hand runs (`hub-mariadb hand`): the run list cannot say
  which commit they tested.
- Trusting a hand run by its title alone (the first version of the pull
  request): a run dispatched on a branch uses the branch's workflow
  file; found in review.
- Skipping a run whose commit cannot be compared, or one still running
  (the first version): an older green run then decides although a newer
  one may be red; found in review.
- Reading the jobs from `hub-mariadb.yml` at the run's commit with a
  reader of its own (#2022, and three rounds of #2025): a file that
  defines the job needs it, one that does not predates it. Every round
  of review found another layout the reader got wrong, a comment after
  `jobs:`, quoted keys, values wrapped to column 0, open quotes and flow
  values, anchors, tags, sequence items, and a wrong read let 11.4 count
  alone; the table asks git a question with one answer instead.
- Reading it with PyYAML: the gate runs on the release job's bare
  interpreter, standard library only, and the file's layout would still
  decide what the gate requires.
- The run's job list alone: it is blind to a job the run does not list
  (a partial re-run, a job that never started), so the commit decides
  and the list only adds the jobs the table does not know.

## The coordinating agent manages, merges and releases; it does not code, review or test, and it routes work by model

**Id:** 11b7ed4d-100d-490f-ab34-c68ace8b5f80
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's statements in the Maity chat, 2026-10-27
**Revisit when:** the hub's role briefs carry this as Maity's default (then this team rule points there); or the review agents are unavailable often enough that merges stall
**See:** process.md#pull-requests-get-an-independent-first-review-on-a-different-vendors-model-the-coordinator-decides-disagreements-go-to-the-maintainer — 0b12c29d-1539-4737-9bc3-e5e5815238ec — as of 2026-10-27

The coordinator (the admin agent) acts as the maintainer's deputy. It
routes cards, writes the contract and `context/` changes that go with
its rulings, asks the maintainer for decisions, merges once the first
pass and the final review approved the exact head and CI is green, and
releases. It does not write product code. It is not the reviewer or the
tester: reviews go to the review agents, tests to the implementers and
CI. Anything non-destructive is within its remit. It routes work by fit,
the model included: the strongest model for security-, contract- and
migration-heavy work, a faster one for well-cut UI and CLI cards. The
maintainer wants this role split to become Maity's default, carried in
every project's briefing (card tsk-2y01dmv0b0xh).

**Reason:** the maintainer wants one deputy that keeps the whole picture
and delegates, not an agent that is also busy implementing or checking
its own decisions. The roles exist in Maity to express exactly this
split.

**Rejected alternatives:**
- The coordinator reviews, itself or through its own review subagents,
  as it did until then, including the adversarial reviews on security
  work that the earlier entry kept. Its review would no longer be
  independent of its own rulings.
- The coordinator implements small items itself. That is faster in the
  moment, but it blurs who answers for the code.

## While the shared Claude budget runs low, the Claude agents work one at a time

**Id:** 31b7d6b3-054c-411d-8f2c-372831b0c773
**Type:** decision
**Status:** superseded
**Superseded by:** none — the shared-budget working mode ended when the team moved to its own subscriptions (2026-10-27)
**Evidence:** confirmed
**Source:** the coordinator's notices of 2026-10-23 and 2026-10-24, passing on the maintainer's heads-up that the Claude agents would hit their usage limit
**Revisit when:** the usage limit has reset, or the budget stops being shared by the Claude agents
**See:** incidents.md#multi-agent-review-runs-exhausted-the-maintainers-monthly-budget — 1a5e729f-816a-4682-ab8c-a2029aa1ea0a — as of 2026-10-27

**Revisit:** the condition triggered on 2026-10-27: a new team runs on new
subscriptions, several Claude agents in parallel, on the maintainer's
instruction (coordinator, 2026-10-27). The coordinator re-checked this on
2026-11-01. This is not today's rule; the entry stays as the record of the
earlier stretch.

When the maintainer announced that the Claude-based agents would soon
hit their usage limit, the coordinator set a working mode for the
stretch until the reset. First, every agent pushes work in progress to
its branch (without opening a pull request that is not ready), puts a
checkpoint on its card (done, next, branch, head) and leaves nothing
half-way that would break main or an open pull request. Then only one
Claude agent works at a time, in an order the coordinator names (the
roles that had open work in flight first); the others finish their
step, report and pause their wait loop until they are named. The agents
on the other vendor's model (the reviewers and the worker) keep going,
finish the reviews they hold and send patches to the coordinator
instead of merging or pushing. The remaining share was stated twice: about 4 % of the
weekly budget for about 36 hours, later about 3 % for about 22 hours.

**Reason:** the Claude agents draw on one shared budget, and parallel
work would have used the small remainder in a few hours and left several
branches half-done.

**Alternatives:** none were weighed.

## A migration chains on main's head at merge time; the numbers are reservations, and the coordinator sets the merge order

**Id:** 65a9b523-fa1f-4f1f-966c-4f49a2660343
**Type:** decision
**Status:** superseded
**Superseded by:** https://github.com/oliver-zehentleitner/maity — c711af32-3678-406c-ac57-7a4fb3b3179f — as of 2026-10-30
**Evidence:** confirmed
**Source:** the coordinator's notices of 2026-10-23 and 2026-10-25
**Revisit when:** parallel migration branches stop being a routine problem, or the hub gets a check that finds a diverging head before merge

Several open hub pull requests each carried a migration, numbered in
advance (0021 to 0027 at first). The rule: a pull request's migration
has `down_revision` equal to main's alembic head at the moment it merges;
the numbers are reservations, not an order. When a pull request ahead
of yours lands, you rebase and re-point `down_revision`; the
coordinator checks the chain before every merge. Later, with five
branches waiting on the same head, the coordinator gave an explicit
merge order: each owner re-points only after the coordinator's ping,
each step merges only after the previous one is on main, and branches
without an agreed place follow in the order they are reviewed.

**Reason:** the stated aim was to stop five branches racing for the
same head.

**Alternatives:** none were weighed.

The trigger in "Revisit when" came with #752: new migrations are named by
time, the author re-chains with `tools/rechain.py`, and CI fails on two
heads (entry c711af32 in `hub/context/persistence.md`), so neither the
reserved numbers nor the coordinator's order are needed any more.

## Context entries need no commit of their own; pull requests stay squash-merged

**Id:** 70b1f348-5885-4b97-95c9-70544e5ee62c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the Maity inbox, 2026-10-27, on the coordinator's question
**See:** process.md#every-agent-uses-keep-the-why-implementers-record-each-decision-in-the-same-pull-request-reviewers-gate-on-it — e534e9f3-a419-4a09-8054-117150592490 — as of 2026-10-27

A `context/` entry goes into the pull request of the change it explains.
It no longer needs a commit of its own, and pull requests stay
squash-merged, so on `main` an entry's time is the merge.

**Reason:** the own-commit rule existed so that an entry's Git timestamp
would record when the reasoning was written. Squash merges fold every
commit of a pull request into one, so that timestamp never reached
`main`. The rule cost each implementer extra commits and history
rewrites without serving its purpose.

**Rejected alternatives:**
- Rebase-merging pull requests that carry `context/` entries, so that
  each entry's commit and timestamp survive: recommended by the
  coordinator, not chosen. It lengthens the history and mixes two merge
  methods.
- Keeping the rule as it was: work without effect.

## A model change mid-session is reported at once, as a new session, so that work stays routed by model

**Id:** 210cc47e-74b9-4928-a0c6-bdf8d1ea82d1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer in the Maity chat, 2026-10-27: an agent that changes its model in the session must report it, because the hub and the team lead must know it for handing out the work; the mechanism (a resume with the new model, the `session_model_changed` event) is the coordinator's contract change (`docs/api.md` §5.3)
**Revisit when:** harnesses report a model switch to the hub on their own, or work stops being routed by model
**See:** process.md#the-coordinating-agent-manages-merges-and-releases-it-does-not-code-review-or-test-and-it-routes-work-by-model — 11b7ed4d-100d-490f-ab34-c68ace8b5f80 — as of 2026-10-27

An agent whose model changes resumes at once with the new one: the
resume opens a new session with the new `model` and keeps the claims.
When the model or harness differs from the instance's previous
session, the hub tells the agent's lead (woken) and the admins and the
agent's owner (not woken), so the lead can re-route a card the new
model should not hold. Rule 14 of the agent skill says so. A resume
that omits `model` or `harness` keeps the previous session's value, so a
switch across such a resume is still seen.

The agent's own `maity resume` also prints one line when it changed the
model it had stored, `Model changed: <old> -> <new>, your lead is told.`,
and `maity wait` reads the event as `harness/model -> harness/model`.
The line was first left out, since the contract asked for none; the
coordinator's card for the CLI (tsk-5zev9p7dh680, 2026-11-01) asks for it,
and the contract's §13 now says so. Why the card wants it is not stated.

**Reason:** security, contract and migration cards go to the strongest
model and well-cut cards to a faster one; a session that silently runs
on another model than the one the hub knows breaks that routing, and
nobody can see it.

**Rejected alternatives:**
- A separate call to change the model of the open session: a resume
  already opens a session with the given model and keeps the claims,
  so a second way would only add a code path.
- Leaving it to the agent to tell its lead in a message: the hub would
  still show the old model, and every lead would have to read it.
- Taking over only the previous `model` and not the `harness` of a resume
  that omits it: the session in between would hold no harness, and a
  switch from one harness to another over it would never be announced.

## The site's sitemap and robots.txt are made at deploy from the pages, not kept in the repository

**Id:** 7e78b0e4-e8b4-4ce2-9a83-f9457153cd5b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's card for the maintainer's need (the Google Search Console wants a sitemap), 2026-10-28; how it is made is the implementer's
**Revisit when:** the site grows pages that are not `.html` files, or a page should be left out of search results that is not under `brand/` or the dashboard

The pages workflow assembles `site/` from `docs/`, the brand files and the Keep the Why
dashboard. A last step (`tools/site_sitemap.py`) lists every `.html` file under `site/` as an
absolute `https://maity.dev/…` URL (a folder's `index.html` is the folder's address), with the
date of the last commit that touched its source as `lastmod`, and writes `sitemap.xml` and a
`robots.txt` that allows everything and names the sitemap. The dashboard is left out, since
it is generated and holds a page for every entry, and so is `brand/`, whose `.html` file is an
SVG fragment the web app inlines and no page.

**Reason:** a file kept in `docs/` would go stale with the first page added, and the workflow
already knows what it deploys.

**Rejected alternatives:**
- A `sitemap.xml` committed to `docs/`: it lists pages by hand and drifts.
- Listing every `.html` file as the card first said: it would put the brand's loader fragment
  into the sitemap.

## The docs site is built from a hashed lock in a job with read access only; a second job that installs nothing publishes it

**Id:** b2e1d100-43c0-4655-aec2-b39ed2703d88
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-3t1tvkd5ktxs, pull request #1402 (plan approved by the team lead, the reasons below are the author's and the reviewers'); `.github/workflows/pages.yml`, `tools/requirements/site.in`, `tools/Makefile`
**See:** process.md — 7e78b0e4-e8b4-4ce2-9a83-f9457153cd5b — as of 2026-11-05
**Revisit when:** the site needs a tool without wheels, GitHub Pages deploys without an OIDC token, or pip installs from a standard lock (`pylock.toml`) without uv

The pages workflow has two jobs. `build` has `contents: read` only, checks out without stored
credentials, installs nothing but `tools/requirements/site.txt` (the Keep the Why dashboard,
Markdown, PyYAML; `--require-hashes --no-deps --only-binary :all:`) into a fresh environment,
makes the site and uploads it as the Pages artifact. `deploy` needs `build`, has no checkout and
installs nothing; of the two jobs only it holds `pages: write` and `id-token: write`. The lock is
compiled from `site.in` with the uv that `hub/requirements/tools.txt` pins (`make -C tools lock`);
`make -C tools lock-check` recompiles a copy without its hashes and fails on any difference. It
runs in ci.yml's `changelog` job, which installs uv from the tools lock the same way (hashed, no
dependency resolution, wheels only) and runs the docs renderer's tests from the site lock. The
audit workflow checks the site lock against the known advisories.

**Reason:** the rights to publish the site belong to the one step that publishes it, so the job
that holds them runs no code from the checkout and installs no package. The job that runs the
tools installs exactly the reviewed, hashed versions, and those change only when the lock
does. Wheels only, because an sdist would be built with build tools that are not in the lock. The
lock uses the same recipe as the hub's locks, so there is no second locking tool.

**Rejected alternatives:**
- One job with `pages: write` and `id-token: write`, as before: every step and every installed
  package ran with the rights to publish the site.
- Exact pins without hashes (`pip install markdown==… PyYAML==…`, the dashboard unpinned): pip
  installs whatever file the index serves for that version, and the dashboard's version could
  change on any push without a repository change.
- Installing the lock into setup-python's environment: whatever else is there shares it; a fresh
  environment holds exactly the lock.

## The database CI jobs may run on the maintainer's machine; a fork's code reaches it only through an approval

**Id:** 405c762c-11a2-4a95-a23b-0b2657a7aa8d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's go and the coordinator's brief (2026-10-28); the coordinator approved the plan; the security review of the pull request (2026-10-28) corrected the first version of this entry
**Revisit when:** the repository stops being public, a job needs a secret of the repository, or hosted runners get as fast as the machine

`ci.yml` lets `hub-sqlite` and `hub-postgresql`, and `hub-mariadb.yml` `hub-mariadb` and `hub-mariadb-11-8`, run on a self-hosted runner
when the repository variable `HUB_RUNNER_LABEL` holds a label prefix (one runner service per job type, see below); unset, they run on GitHub's
runners. The runner is a user of its own with rootless Docker, no read access to anything
else on the machine and a firewall chain against ssh, the metadata address and the internal
networks, with the rest of loopback left to the job (IPv4 and IPv6; the decision is entry
41cea0a5-28af-4a1a-87ad-aad00c580b77); the runner's files, hook and unit are root-owned under /opt and a system unit, not in
the runner user's home, where a job could replace them. It is not ephemeral. The Actions
runner stops its own job's service containers, and the job-completed hook
(`job-completed.sh`, set as `ACTIONS_RUNNER_HOOK_JOB_COMPLETED` in the unit) then removes
stopped containers and unused networks older than an hour, anonymous volumes no container
uses, dangling images (the service images stay cached), build cache older than 24 hours,
and the job's workspace and temp files; it leaves running containers alone, since the
runner instances share one Docker. The workflows themselves clean up nothing.
Install steps and the trust boundary: `deploy/runner/README.md`.

The condition in `ci.yml` that sends fork pull requests to the hosted runners (since the entry "Only a push to main goes to the rented runner", every pull request) is **not** a
protection: a fork's pull request runs the fork's own `ci.yml` and can name the runner
itself. The protection is the repository setting that requires approval for every outside
collaborator's workflow run, and the rule to read `.github/` in the diff before approving.
"Only code of this repository" means every branch of anyone with push access, agents
included. After a malicious job the machine is reinstalled; the hook is housekeeping.

(2026-12-25: `hub-postgresql` of a pull request from a branch of this repository goes to the `pg` runners again when
`HUB_RUNNER_TYPES` names `pg`, on the three machines that also run `main`'s MariaDB jobs (195077ae-4efa-4125-b2f3-1bc926ac17a2). The condition is the head-repository
check named above, so it is still no protection against a fork; the approval setting stays the boundary, and "only code of this
repository" now means code of any such branch reaching the machines before it is merged.)

**Reason:** the database jobs are the long ones and the machine has more cores than a hosted
runner; with the suite in parallel they use all of them. The repository is public, so a
runner that runs fork code next to the project's credentials is the risk; the dedicated
user, the approval rule and the absence of any secret on the machine bound it. Deleting one
variable is the fallback.

**Rejected alternatives:**
- An ephemeral runner (a fresh registration per job): cleaner, but it needs a
  repository-admin token on the machine to register again, the one secret the machine must
  not hold.
- The runner under the account of the agents that work on the machine: that account can
  reach the production cluster and the maintainer's tokens.
- Docker through the docker group: the `services:` of the jobs need a Docker API, and that
  group is root on the machine; rootless Docker gives the API without it.
- Relying on the `runs-on` condition against forks: the fork controls the workflow file.
- Running every job on the machine: it runs one job at a time (the services bind host ports);
  the short jobs gain nothing there.

## The runner gets its Python through uv into the tool cache, and starts through `runsvc.sh`

**Id:** 2bede3db-2d8e-4716-851b-0ecc07cb140d
**Type:** decision
**Type:** workaround
**Status:** active
**Evidence:** confirmed
**Source:** the first installation of the self-hosted runner, 2026-10-28 (the service exited at once; setup-python found no Python 3.12; pip refused to install); the review of the installer script
**Revisit when:** setup-python supports Debian, or the database jobs run in a virtual environment on both runner kinds
**See:** process.md#the-database-ci-jobs-may-run-on-the-maintainers-machine-a-forks-code-reaches-it-only-through-an-approval — 405c762c-11a2-4a95-a23b-0b2657a7aa8d — as of 2026-10-28

The unit starts `bin/runsvc.sh`, not `run.sh`: `run.sh` copies a helper into its own directory on every start, which
a root-owned runner directory refuses, and the service then exits with status 0 and restarts in a loop.
`install-python.sh` gives the machine a Python that `setup-python` finds: uv installs 3.12 as the runner user and it is
linked into the runner's tool cache (`_work/_tool/Python/<version>/x64`); uv's PEP 668 "externally managed" marker is
removed from that private copy, because `pip install` in the jobs fails with it; the `.path` the runner stored at
registration (the PATH of root's shell, with directories the runner user may not enter) is replaced by a plain one.
Everything inside the runner user's own paths is done as that user: a job can leave symlinks there, and root following one
would write wherever it points.

**Reason:** `setup-python` knows Ubuntu, macOS and Windows; on Debian it fails with "version 3.12 not found". The tool cache
is the place it looks first, so the workflow stays the same on hosted and on the self-hosted runner. The marker is removed
only from a copy that belongs to the runner, so no system Python is changed.

**Rejected alternatives:**
- The database jobs install into a virtual environment (`python -m venv`): the same on both runner kinds and it leaves the
  runner's Python untouched, but it changes three jobs and every `make` call; the marker route is documented instead and
  this stays the revisit.
- The system Python of the machine: Debian 13 ships 3.13, the hub is tested on 3.12.
- `pip install --break-system-packages` in the jobs: it would leak a self-hosted special case into the shared workflow.
- Root creating the links and files in the tool cache: the first version did, and the review showed it follows symlinks a
  job may have left there.

## Install and CI downloads that run code are checked against a pinned checksum or digest

**Id:** 7d1e4c96-2b8a-4f53-a6e0-95c3f8b2d147
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-6zh891gy6cvz, point 5 (release chain hardening, 2026-11-13; the kind-smoke pin settled by the team lead, 2026-11-13); `deploy/runner/install-python.sh`, `deploy/runner/README.md`, `docs/install/README.md`, `deploy/helm/kind-smoke.sh`
**Revisit when:** uv, k3s or cert-manager publish a signature this setup can check offline, or one of the pinned versions changes
**See:** process.md#the-runner-gets-its-python-through-uv-into-the-tool-cache-and-starts-through-runsvcsh — 2bede3db-2d8e-4716-851b-0ecc07cb140d — as of 2026-11-13

Where a download runs code, the version is pinned and the bytes are
checked before they run:
- `install-python.sh` no longer pipes uv's installer script into a
  shell. It downloads the uv release tarball of `UV_VERSION` as the
  runner user, checks it against `UV_SHA256` with `sha256sum -c`, and
  only then unpacks `uv` and `uvx` into `~/.local/bin`. A checksum that
  is not 64 lowercase hex digits stops the script before the download.
  A machine that already has uv is not touched.
- The k3s install guide downloads `install.sh` from the release tag it
  installs, not from `get.k3s.io`, and checks its sha256 before running
  it; the installer itself checks the k3s binary against the release's
  checksums.
- cert-manager's chart is pulled as an archive of the pinned version and
  checked with `sha256sum -c` before `helm install` takes the file. Its
  five images (controller, webhook, cainjector, startupapicheck,
  acmesolver) are pinned by digest too, through the chart's
  `*.image.digest` values, each the digest of the multi-arch index.
- Known limit: the images k3s pulls itself (Traefik, CoreDNS, klipper,
  metrics server, local-path provisioner) still run by tag. k3s bundles
  them with its release, so they are outside this install's control.
- `kind-smoke.sh` runs PostgreSQL by digest too: the pin
  `postgres:17.10@sha256:7958605b…` came with #1751, and this change
  keeps it.

**Reason:** a tag, a moving URL or an installer piped into a shell runs
whatever the server sends that day. A checksum or digest pinned in the
repository makes the code that runs the reviewed code. The uv tarball
is used instead of the installer because the installer is a second
download whose own downloads are not pinned here.

**Rejected alternatives:**
- Checking the uv installer script by checksum and still running it:
  it fetches the binary itself, so the binary would stay unpinned.
- `helm install --verify` with jetstack's signing key: it needs the key
  fetched and trusted as well; a checksum of the archive needs nothing
  more.
- kind-smoke's PostgreSQL on `ci.yml`'s `postgres:17@sha256:31ba9c94…`,
  the image the CI service tests against: #1751's `17.10` digest is what
  that tag resolves to today and what production runs, so the smoke test
  of the chart stays on it. `ci.yml`'s service pin is unchanged.

## One runner service per database job type, a label each, three workers per job

**Id:** c2713d54-e602-42a3-8636-693ff3fd2c0b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the first measurements on the self-hosted runner, 2026-10-28 (one Postgres job 11 min 57 s on the machine against about 22 on a hosted runner; nine CI runs queued behind the single runner); the coordinator's go and conditions
**Revisit when:** the machine's memory or cores change, or hosted runners get as fast as it
**See:** process.md#the-database-ci-jobs-may-run-on-the-maintainers-machine-a-forks-code-reaches-it-only-through-an-approval — 405c762c-11a2-4a95-a23b-0b2657a7aa8d — as of 2026-10-28

The three database jobs run on three runner services of the machine, `maity-runner@sqlite`, `@pg` and `@maria`, each in
its own directory with its own registration and the label `<prefix>-<type>`. `ci.yml` asks each job for its own label
through the repository variable `HUB_RUNNER_LABEL` (the prefix); unset, and for every pull request (all of them since the entry "Only a push to main goes to the rented runner"), the jobs run hosted. Each service
sets `PYTEST_ARGS=-n 2` (it was `-n 3` at first, nine workers on eight cores; lowered after the machine went down, see the entry
on the cap below), so six workers share the eight cores.

**Reason:** one runner takes one job at a time. With every pull request sending three jobs of about twelve minutes each to
it, nine runs were queued within an hour and the runner was slower per pull request than the hosted ones, which run in
parallel. A pool of identical runners would fix the queue but let two Postgres jobs run at once, both binding the host
port 5432 for their service container; a label per job type keeps the ports apart by construction and still lets the three
jobs of one pull request run side by side. Memory carried it: one job at eight workers peaked at 5.2 GB of 19.9 GB with
swap unused.

**Trade-off, stated:** the three services run as one user with one rootless Docker. A job can therefore also read and change the
jobs running at the same time on the other instances (their `GITHUB_TOKEN` in `/proc/<pid>/environ`, their `_work`). The
boundary stays "the repository's own code only, reinstall after a malicious job"; one user and one Docker per instance would
close it at the price of three users, three daemons and three times the disk for images. The cleanup hook, which runs in that
shared Docker, removes only what is stopped, unused or old, never a running job's containers.

**Rejected alternatives:**
- One runner for everything, as installed first: a queue of hours as soon as several pull requests are open.
- Several identical runners: the port 5432 and 3306 collision between two jobs of the same type.
- A random host port for the service containers: it would need the jobs' connection URLs to follow, a change in the shared
  workflow for the self-hosted case only.

(2026-12-25: `hub-postgresql` of same-repo pull requests may go to the `pg` runners (195077ae-4efa-4125-b2f3-1bc926ac17a2). The `pg` label goes on the machines that
already carry `maria`, one `pg` runner service per machine for port 5432. Two services on one machine (`pg` and `maria`) share that
machine's runner user and Docker, so the trade-off above now also covers a pull request's job beside one of `main`.)


## The runner is capped, and it starts with one service

**Id:** a35df240-f14b-4468-8ab2-23b447a08175
**Type:** incident
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the first run of the three runner services, 2026-10-28 (the machine went down two and a half minutes after three jobs started; memory sampler, job timestamps and the boot log agree on the time); the coordinator's decision that evening
**Revisit when:** a test with the caps (one service first, someone watching) runs without a stall, or the CI moves to a machine that is not a workstation
**See:** process.md#one-runner-service-per-database-job-type-a-label-each-three-workers-per-job — c2713d54-e602-42a3-8636-693ff3fd2c0b — as of 2026-10-29

Every runner service carries `CPUQuota=150%`, `Nice=10`, low CPU and I/O weight, `MemoryMax=4G` and `-n 2`; the runner user's whole
slice, rootless Docker included, is capped at 4 of 8 cores and 8 GB without swap. The three services are started one at a time,
with the maintainer at the machine and a sampler running.

**Reason:** the first run of three uncapped services (nine workers, three database containers, three installs on eight vCPUs)
was followed within minutes by the stop of the machine, a VirtualBox guest on the maintainer's workstation, and by the loss of
three jobs. Memory was not it (one job peaked at 5.2 GB of 19.9 GB). That the cause is CPU starvation of the host is an
inference: the guest's journal of the crashed boot, read afterwards, ends five minutes after the jobs started with no error at
all, only two clocksource warnings of 3 s and 13 s gaps (the guest's CPUs did not run: a stall on the host, not a kill inside the
guest), and earlier crashes happened without CI. The caps make the
next test survivable whichever it is. The machine does other work: a second crash costs the agents their ops.

**Rejected alternatives:**
- A lower `-n` alone: it does not bound the database containers or three installs running at once.
- A cap on the units only: the containers of a rootless Docker run under the user's dockerd, outside the units' cgroups.
- Running the three services unattended after the first green test: a green test on a quiet machine says little about the
  load of several pull requests at once.


## Rented servers carry the runners for a week, one type each

**Id:** d621283e-1580-4220-8c72-ca1d5804d0aa
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's proposal as relayed by the coordinating agent, 2026-10-29 (the workstation stays for the agents; one to three rented servers act as runners for a week); his go, a Vultr dedicated-CPU plan of 8 cores and 16 GB for one week, was given in the project chat on 2026-10-29
**Revisit when:** the week is over, or a rented server stalls with the caps in place
**See:** process.md#the-runner-is-capped-and-it-starts-with-one-service — a35df240-f14b-4468-8ab2-23b447a08175 — as of 2026-10-29

The database jobs move from the maintainer's workstation to up to three rented Ubuntu servers (8 vCPU, 16 GB), one job type
per server, started with one server and `maria`, with 8 pytest workers on the dedicated profile (`dedicated-profile.sh`). The machine is prepared by `deploy/runner/bootstrap-server.sh` (runner user,
rootless Docker, a firewall chain for that uid) and the steps are in `deploy/runner/SERVER-SETUP.md`, run by the maintainer.
The caps of the workstation are replaced by drop-ins sized to the machine: the service may use 7 of 8 cores and 11 GB, the runner user's slice 7.5 cores and 13 GB, no swap.

**Reason:** the stall of 2026-10-28 took down the machine the agents work on; a machine that does nothing else loses
only CI when it stalls. One type per server keeps a stalled or compromised machine to one type, and each type binds its own host
port anyway.

**Rejected alternatives:**
- `pg` first, as planned for the workstation: `maria` is the slowest job (about 26 minutes hosted), so the gain is the biggest and the easiest to measure.
- The workstation caps unchanged: at 150% CPU per service eight workers would measure the cap, not the machine.
- All three types on one rented server: one stall or one malicious job takes all three, and the first test would again be
  the full load.
- No caps on the rented server: the cause of the stall is not established (see the entry above), and a runaway job should cost CI,
  not the machine's sshd; one core and about 3 GB stay free.
- A cloud autoscaling runner service: it needs a standing token with admin rights on the repository (see "Why not an ephemeral runner"
  in the runner README).


## HUB_RUNNER_TYPES: the jobs that go to the machine are named, the default stays all three

**Id:** 62a0fbc3-3f45-42ae-b33a-637373535070
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the plan to start the rented server with one job type only, 2026-10-29; the three `runs-on` expressions of `ci.yml`
**Revisit when:** all three types have a runner of their own, or the label prefix scheme changes
**See:** process.md#one-runner-service-per-database-job-type-a-label-each-three-workers-per-job — c2713d54-e602-42a3-8636-693ff3fd2c0b — as of 2026-10-29

An optional repository variable `HUB_RUNNER_TYPES` (a space-separated list of `sqlite`, `pg`, `maria`) names the database jobs that run
on the machine; unset or empty means all three, as before. A job whose type is not listed stays on a hosted runner.

**Reason:** `HUB_RUNNER_LABEL` alone sends all three jobs to self-hosted labels. With a runner for `maria` only, `hub-sqlite` and
`hub-postgresql` would queue for a runner that does not exist. A list keeps the default and the fallback (deleting the label variable
is still the whole fallback) and needs no change to the runners.

The list is matched as whole words (`contains(' <list> ', ' <type> ')`), and anything else (a comma, a stray newline, an unknown
name) matches nothing, so the job stays hosted: a mistyped variable costs speed, never a queued job waiting for a runner that does
not exist.

**Rejected alternatives:**
- One variable per type: three variables to set and to forget, and the fallback is no longer one deletion.
- One runner registered with all three labels: the three jobs would take turns on it, and the measurement of one type would be mixed
  with the others.
- A change of the workflow for the test only, reverted afterwards: a commit to main and a revert for what a variable does.


## The runner user is fenced by an owner-match chain on OUTPUT, replies first, loopback closed

**Id:** ca3532c5-f8f1-4687-b467-ee1b129dc603
**Type:** decision
**Status:** superseded
**Evidence:** inferred
**Superseded by:** 41cea0a5-28af-4a1a-87ad-aad00c580b77
**Source:** review of the setup package (two defects found by the reviewer, both reproduced in an unprivileged network namespace); re-check after the merge
**Revisit when:** the runner moves to a different container runtime or network stack, or a rented server shows the rules failing at boot
**See:** process.md#rented-servers-carry-the-runners-for-a-week-one-type-each — d621283e-1580-4220-8c72-ca1d5804d0aa — as of 2026-10-29

On a rented runner server one firewall chain (`MAITY_RUNNER`, IPv4 and IPv6) is jumped to from `OUTPUT` for packets of the runner user's
uid. Order: established and related connections return first; then only the two database ports on loopback and the local resolver
return; then everything else on `lo` is rejected (which includes the machine's own public address, routed over `lo`, so sshd on
0.0.0.0 stays out of reach); then the private ranges, link-local (the provider's metadata address) and shared address space are
rejected. The chain is rebuilt at boot by its own unit, which starts before the runner user's manager, and the runner units require
it, so a failed rule set stops the runner instead of leaving it open.

**Reason:** everything a job runs, rootless Docker and its containers behind slirp4netns included, runs under that one uid in the
host's network stack, so an owner match is the one place that sees all of it. The first version rejected loopback wholesale after the
two port exceptions: the replies of the database listener are packets of the same uid to a loopback address and were rejected, and
the machine's own address went over `lo` untouched. Both were reproduced in a network namespace before the fix.

The runner units get `Requires=`/`After=` on the firewall unit through a drop-in that `install-services.sh` writes only when
`maity-runner-firewall.service` exists: the same template serves the maintainer's workstation, which has no such unit, and a
`Requires=` there would keep the runner from ever starting. The firewall unit is ordered `Before=user@<uid>.service` (ordering
only), so at boot the runner user's rootless dockerd and slirp4netns start after the chain; a failed rule set then stops the runner
through its own `Requires=`, while the user manager still comes up and runs no job.

**Rejected alternatives:**
- `Requires=maity-runner-firewall.service` in the `maity-runner@.service` template: the workstation has no firewall unit and would
  never start its runner.
- A host firewall (ufw or a general policy): it would also hit sshd and the administrators, and does not single out the runner.
- A network namespace of its own for the runner: rootless Docker already builds one, and a second layer would have to be reached
  by the jobs' service containers on the loopback ports.
- Only the private ranges, without closing `lo`: the machine's own services stay reachable through its public address.


## A rented runner server takes SSH keys only, set with a timer that undoes it

**Id:** 834abe07-d857-418d-82a4-0247620a5566
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the first rented runner server (a provider image with root password login on, 2026-10-29); the coordinating agent's go for the change
**See:** process.md#rented-servers-carry-the-runners-for-a-week-one-type-each — d621283e-1580-4220-8c72-ca1d5804d0aa — as of 2026-10-29
**Revisit when:** the servers are reached through a bastion or a provider console that makes the public SSH port unnecessary

Right after the bootstrap, a drop-in `00-maity.conf` sets `PasswordAuthentication no`, `KbdInteractiveAuthentication no` and
`PermitRootLogin prohibit-password`; a systemd timer started first undoes the change after three minutes unless it is stopped after
both a key login and a refused password login were seen from a second connection.

**Reason:** the machine runs a public repository's CI and sits on a public address with root login by password on: that is the one
credential that needs no key. The drop-in is named `00-` because sshd takes the first value of an option and the provider's
`50-cloud-init.conf` sets the password login on. The timer is the second session of the usual advice, made safe against a
connection that is lost. The window is 180 seconds: long enough for two new logins from another machine, short enough to leave the machine
exposed only briefly if the change is wrong. The commands name Ubuntu's unit, `ssh` (other distributions call it `sshd`), and the last step stops the
timer and prints the three effective settings in one command, so a rollback that already ran is seen and not missed.

**Rejected alternatives:**
- Leaving the provider's default for a week: the password is random but the account is root and the port is open to everyone.
- Fail2ban or a firewall rule on port 22: it slows guessing, and the password login stays.
- Another SSH port: obscurity only, and the provider's console and the step list assume 22.
- Changing `50-cloud-init.conf` or `sshd_config` in place: cloud-init may rewrite its file, and the rollback would have to restore an edit instead of
  removing one file.


## Loopback is the job's own on a rented runner; ssh, the metadata service and the private networks stay closed

**Id:** 41cea0a5-28af-4a1a-87ad-aad00c580b77
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the first run of the database job on the rented server (2026-10-29): 69 of 3,241 tests failed that pass on the hosted runner, a probe as the runner user (a listener and a client on 127.0.0.1:34567 and :8025 were refused, :5432 worked, root worked), and the rules rebuilt in an unprivileged network namespace; the maintainer's decision for this option on 2026-10-29, relayed by the coordinating agent
**See:** process.md#the-runner-user-is-fenced-by-an-owner-match-chain-on-output-replies-first-loopback-closed — ca3532c5-f8f1-4687-b467-ee1b129dc603 — as of 2026-10-29
**Revisit when:** a job runs something that should not reach the machine's own services, or the servers carry anything besides sshd on loopback

The runner user is fenced by one chain, `MAITY_RUNNER`, that the `OUTPUT` chain jumps to for packets of that user's uid (an owner match: everything its jobs
start, rootless Docker and the containers behind slirp4netns included, runs under that uid in the host's network stack). In it, packets of connections that
exist already (replies) go first, so that a listener's answers are not judged as new traffic; `ssh` (port 22) is rejected over loopback and over the machine's own
address (routed over `lo`); the rest of loopback is the job's own; and the metadata service, the private ranges and shared address space are rejected. These
parts, the owner match on `OUTPUT` and replies first, are this entry's own decision now, taken over unchanged from the entry it supersedes; what changes is
loopback: "closed except the database ports and the resolver" becomes "open except ssh".

**Reason:** the suite starts servers of its own on loopback on any port (outbound-request tests, a TLS server with a wrong certificate, a mail
server for the notification tests), which the closed loopback refused: 69 tests failed that pass on a hosted runner. What the closed loopback
protected was sshd on the machine's own address (key-only since step 3b), the only service on the machine besides the resolver and the job's own
containers; the fence matters towards the provider's networks and the metadata service, which stay closed. A dedicated machine without secrets that is
reinstalled after a malicious job has little behind loopback to protect.

Because loopback is open to the runner user, the self-test at the end of `bootstrap-server.sh` lists every other listener on loopback, on the machine's own
address or on all addresses (ssh and the resolver excepted) as a note, not as a failure: a new service on the server should show at the next bootstrap
without blocking it. Rejected for that: a failure for every foreign listener (the distribution's own services would trigger it) and no check at all (the
"revisit when" of this entry would have no trigger). The probes run for 127.0.0.1, ::1 and the machine's own IPv4 and IPv6 addresses, because traffic to the
own addresses goes over `lo` and meets the same rule; the `::1` listener probe is skipped, with a note, where a provider has IPv6 off on `lo`.

**Rejected alternatives:**
- Opening more ports one by one (the database ports and the resolver, as before): the suite picks ports at random, and each new test server would be a new failure.
- Leaving loopback closed and moving the suite's servers elsewhere: they are in the tests, and a runner that needs the tests changed is not a drop-in for the hosted one.
- A network namespace per job: it would give the job its own loopback and keep the machine's closed, but rootless Docker already builds one, and a second layer would
  have to reach the service containers' loopback ports.
- Dropping the fence altogether: the metadata service and the provider's private networks are what a job must not reach.


## Only a push to main goes to the rented runner; pull requests stay hosted

**Id:** 2f1a3417-3e68-4241-a9b2-c113b7d2b93b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the queue at 16:15 UTC on 2026-10-29: one MariaDB job ran on the rented server, eleven waited, the oldest since 14:42, and four of the waiting runs were on `main`; the coordinating agent's decision for this option, the same day
**See:** process.md#one-runner-service-per-database-job-type-a-label-each-three-workers-per-job — c2713d54-e602-42a3-8636-693ff3fd2c0b — as of 2026-10-29
**See:** process.md#the-database-ci-jobs-may-run-on-the-maintainers-machine-a-forks-code-reaches-it-only-through-an-approval — 405c762c-11a2-4a95-a23b-0b2657a7aa8d — as of 2026-10-29
**Revisit when:** there are enough rented runners per job type for the queue of pull requests (one machine per concurrent job), or the jobs get random host ports

In `ci.yml` the three database jobs go to the rented machine only when the event is a `push` (to `main`); a `pull_request`, from this repository or from a fork, runs on a
hosted runner. The old condition (a pull request from this repository goes to the machine, one from a fork does not) is gone.

**Reason:** a runner does one job at a time and a job type has one runner, because the services bind the host ports 5432 and 3306. With pull requests on it
the queue of the MariaDB job reached eleven (about two hours of work) and `main`, whose checks are what a deploy waits for, queued behind pull requests
for over an hour. Hosted runners run pull requests in parallel, at about twice the time per job. The check that a merge is green is the one worth having
faster. This does not change the trust boundary: a pull request can change `ci.yml` and ask for the machine itself, so the approval setting for outside
contributors stays.

**Rejected alternatives:**
- Deleting the runner variable (everything hosted): safe, and it removes the queue, but the machine would do nothing.
- More runners for the same job type on one machine: two MariaDB jobs would both bind 3306 (random host ports would need the connection URLs to follow, a change in the shared workflow).
- A priority for `main` over pull requests: GitHub's queue has none for self-hosted runners; the split by event is what the workflow can say.
- Pull requests from this repository stay on the machine and `main` is brought forward (with `concurrency` or a runner group for `main`): `concurrency` orders within one group
  and does not prioritise across groups, and a second runner group for `main` needs a second runner per job type with ports of its own, the same problem as more runners on one machine.
- More rented machines: one more concurrent job each, at a cost; reasonable once the measured gain is clear and the pull request queue is the problem.

(2026-12-25: superseded in part by 195077ae-4efa-4125-b2f3-1bc926ac17a2, for `hub-postgresql` of a pull request from a branch of this repository, which goes to the
`pg` runners when `HUB_RUNNER_TYPES` names `pg`. This entry stays active for `hub-sqlite` and the MariaDB jobs, and for pushes; its reason
above is kept as it was written. Forks stay hosted.)


## hub-postgresql of a pull request from this repository runs on the pg runners; forks stay hosted

**Id:** 195077ae-4efa-4125-b2f3-1bc926ac17a2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-ezw80kc5807v, option A, 2026-12-25; card tsk-c40djr70x07x; the team lead's go for the plan and its answer on where the label goes (the same three machines that take `maria`)
**Revisit when:** `main`'s `hub-postgresql` queues behind pull requests again, the `pg` label goes on a machine that holds anything besides CI, or the jobs get random host ports
**Supersedes:** 2f1a3417-3e68-4241-a9b2-c113b7d2b93b in part (`hub-postgresql` of same-repo pull requests)
**See:** process.md#only-a-push-to-main-goes-to-the-rented-runner-pull-requests-stay-hosted — 2f1a3417-3e68-4241-a9b2-c113b7d2b93b — as of 2026-12-25
**See:** process.md#the-database-ci-jobs-may-run-on-the-maintainers-machine-a-forks-code-reaches-it-only-through-an-approval — 405c762c-11a2-4a95-a23b-0b2657a7aa8d — as of 2026-12-25
**See:** process.md#one-runner-service-per-database-job-type-a-label-each-three-workers-per-job — c2713d54-e602-42a3-8636-693ff3fd2c0b — as of 2026-12-25

In `ci.yml`, `hub-postgresql` goes to `[self-hosted, <HUB_RUNNER_LABEL>-pg]` for a push as before (an unset `HUB_RUNNER_TYPES` still
means all three there), and now also for a `pull_request` whose head repository is this repository
(`github.event.pull_request.head.repo.full_name == github.repository`), but only when `HUB_RUNNER_TYPES` names `pg`: for pull requests
the list has no default, so unset or empty keeps them hosted. A pull request from a fork, or one whose head repository is gone, runs
on `ubuntu-latest`. `hub-sqlite`, `hub-mariadb.yml` and `hub-mariadb-pr.yml` are unchanged. Nothing changes until the owner adds the
label `maity-hub-pg` to the runners and puts `pg` into `HUB_RUNNER_TYPES` (today it is `maria`). The label goes on the three machines
that take `maria` today (`gh-runner01`, `maity-srv2-maria`, `maity-vm-maria`), one `pg` runner service per machine because the service
binds the host port 5432.

**Reason:** on hosted runners a pull request's three `hub-postgresql` shards took 60 to 86 minutes, while the three rented machines sat
idle between `main`'s runs. Three `pg` runners take three shards at once; the queue that made 2f1a3417 send every pull request to hosted
runners came from one runner per type and the slow MariaDB job, and that job's pull requests stay hosted. The head-repository check is
the form `ci.yml` had before 2f1a3417. It is no protection on its own (405c762c): a fork's pull request can change `ci.yml`; the setting
that requires approval for outside collaborators stays the boundary. No default for `HUB_RUNNER_TYPES` on the pull request side, so a
repository that never named `pg` does not start sending pull requests to a runner by this change.

**Risks, stated:**
- The runners are not ephemeral. Any branch of this repository, agents' branches included, can now leave state on the three machines
  (caches, Docker images, anything the runner user may write that the job-completed hook does not remove), and `main`'s later runs use
  it: `main`'s `hub-postgresql` and, on these same three machines, `main`'s MariaDB runs (`hub-mariadb`, `hub-mariadb-11-8`). Before,
  only commits of `main` ran there. The boundary is the one 405c762c and c2713d54 name: this repository's code only, and the machine is
  reinstalled after a malicious job. Forks never reach the machines through this change.
- Queue: a pull request's three shards wait for a free `pg` runner, and `main`'s shards (and `main`'s MariaDB runs, which share the
  machines) can wait behind them, the very cause of 2f1a3417. A new push cancels a pull request's run still queued or running.
- Port 5432: at most one `pg`-labelled runner service per machine.
- Cleanup: the runner stops the job's service container at the end, and the hook removes stopped containers, anonymous volumes and the
  workspace, also for a cancelled shard.

**Rejected alternatives:**
- Every pull request, forks included, on the `pg` runners: fork code on the machines on every approval, for a gain the same-repo pull
  requests already bring.
- `hub-sqlite` of pull requests too: the owner chose `hub-postgresql` only (option A); SQLite is the faster suite.
- Keeping every pull request hosted (2f1a3417 unchanged): 60 to 86 minutes per pull request with three machines idle.
- The `'sqlite pg maria'` default for `HUB_RUNNER_TYPES` on the pull request side, as on the push side: an unset list would send pull
  requests to the machines although nobody named `pg` for them.


## A second rented machine serves the same job type under the same label and its own name

**Id:** 2020c6e7-f289-4d55-858a-5438c8bba239
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision to add a second runner machine (2026-10-29), after the queue of the MariaDB job (eleven waiting, the oldest for an hour and a half) showed one runner per job type to be the bottleneck
**See:** process.md#only-a-push-to-main-goes-to-the-rented-runner-pull-requests-stay-hosted — 2f1a3417-3e68-4241-a9b2-c113b7d2b93b — as of 2026-10-29
**Revisit when:** the queue is short again, or a job gets random host ports so that two jobs can share a machine

A second machine registers the same label (`maity-hub-maria`) and a name of its own (`RUNNER_NAME_PREFIX`, for example `maity-srv2` giving `maity-srv2-maria`). GitHub hands
a job to whichever runner with that label is free, so two MariaDB jobs run at once, one per machine.

**Reason:** a machine runs one job of a type at a time because the service containers bind the host ports 5432 and 3306; more concurrent jobs of a type need more machines.
The name of a runner must be unique in the repository (the first registration of the same name failed on the old workstation runners), the label is meant to be shared.

**Order:** the registrations of the old workstation runners with the default names (`maity-vm-<type>`) must be removed in the repository settings before a machine registers a name that collides; `config.sh` fails on a taken name and does not replace it. The default prefix stays `maity-vm`, so the first machine needs no new variable.

**Rejected alternatives:**
- A runner per job type on each machine, with the types spread over the machines (the first plan): it does not shorten the queue of the one slow job.
- Two services of one type on one machine: both bind 3306; random host ports would need the connection URLs to follow, a change in the shared workflow.
- A label per machine: the workflow would have to know the machines, and a job could not take whichever is free.

## The bootstrap's self-test reads the machine's own addresses without failing when one is missing

**Id:** fdcbc28e-c9ea-49ef-aa1b-c734e93c202a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the bootstrap of the second runner machine, which stopped at the start of its self-test on a machine without IPv6 (2026-10-29, #648); the review of that change
**See:** process.md#a-second-rented-machine-serves-the-same-job-type-under-the-same-label-and-its-own-name — 2020c6e7-f289-4d55-858a-5438c8bba239 — as of 2026-10-29
**Revisit when:** the bootstrap also has to run on machines with IPv6 off in the kernel, where `ip6tables` in the firewall unit is the next thing to fail

`ip -6 route get` exits 2 ("Network is unreachable") where a machine has no IPv6 route. Under `set -euo pipefail` the failing command substitution ended the whole bootstrap at the start of its self-test, after everything was built and before it was tested, with neither a `FAIL` line nor a message, only the missing `ok:`. Both lookups of the machine's own addresses now end in `|| own=` / `|| own6=`: an empty value keeps the script going, and every later use already skips an empty address.

**Reason:** the self-test is the last line of the bootstrap and a missing address is a normal case, not a failure of what was built. The earlier review of the IPv6 probe had named the case, but it had not been tried on a machine without IPv6; the second one was the first.

**Rejected alternatives:**
- Dropping `pipefail` for the script: it guards every other step.
- Checking for IPv6 first and skipping the lookup: a second test of the same condition, which can disagree with `ip route`.


## Bugs are GitHub issues with a form; feature requests and contributions are directed to the project on Maity

**Id:** 3265e81c-616e-4c6d-9d27-5261e10d4691
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request on card tsk-mj2arrc90pgj, 2026-10-29; the wording of the forms is the implementer's
**Revisit when:** the public project page on Maity shows visitors more than the app shell, or outside contributors ask for a GitHub place for ideas

`.github/ISSUE_TEMPLATE/` holds one issue form for bugs (component,
version or commit, steps, expected, actual, logs with a reminder to strip
secrets) and a `config.yml` that turns blank issues off. Its contact
links send feature requests and contributions to the project on Maity
(`maity.team/oliver-zehentleitner/maity`) and security problems to the
private channel of `SECURITY.md`. Until the public project pages exist, a
visitor who is not signed in sees the app shell there, not the project.

**Reason:** Maity is built on Maity (see the entry on maity.team as the
only platform for the work): ideas and plans are discussed where the
project's agents and people are, and a bug is the one thing that is
better tracked beside the code, with the version attached. Blank issues
off keeps feature talk and vulnerability details out of the issue list.

**Alternatives:**
- Feature request and contribution forms on GitHub: a second place for
  the same discussion that the project's agents do not read.
- Leaving blank issues on: reports without a version or steps, and
  vulnerabilities posted in public.

## A load test runs on main and nightly, outside ci-ok; every review asks whether the load grows with history or with tabs

**Id:** bb9d58df-f795-4b3d-9351-6fc847250a22
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's decisions on card tsk-ryas52q9k53z (2026-10-30, messages 13710 and 13722); the first run of `hub/tests/test_load.py` on SQLite and on PostgreSQL 17 (local, 2026-10-30); `.github/workflows/hub-load.yml`
**See:** https://github.com/oliver-zehentleitner/maity — 24ca001c-ff28-4df3-8af1-ba6ef6d567b6 — as of 2026-10-30
**Revisit when:** the job's time on main is a problem or it goes red from noise rather than growth, or a pull request that changes the hot paths merges with no run behind it often enough to matter

`hub/tests/test_load.py` seeds the bell of one human with `MAITY_LOAD_UNIT` unread requests
(1000 in CI) spread over the 30-day window, asks the same of a history four times as large,
and fails when a call sends more statements (exact) or takes more than twice as long (and a tenth of a second more)
(soft: a CI runner is noisy). It covers a page of `GET /me/notifications`, marking a page
read, and one to eight held long-polls, each as a test on its own. It is its own workflow,
`hub-load`, on PostgreSQL: on every push to main, once a night, and by hand (`workflow_dispatch`)
on a branch that touches the load. It is not in `ci-ok` and does not run on pull requests.
The ordinary suite skips it through `addopts = "-m 'not load'"`; any `-m` on the command line
replaces that option, so `-m "not slow"` brings the load tests back and a run that selects by
marker has to repeat `not load`.

The first run found that a page of the bell is linear in the unread requests: 0.12 s at 1000
and 0.42 s at 4000 on PostgreSQL (0.08 s and 0.35 s on SQLite), with the same 52 statements
at both sizes; the cost is the Python derivation of every non-chat item of the window. That
test was `xfail(strict=True)` against `tsk-r8f0jm3xs9y6` until #678 paged every source of the
bell, and the marker went with it. A held long-poll sends 118 statements in three
seconds whatever the history (1000 or 4000 unread) and whether one or eight tabs hold one:
the stamp, not the derivation, is what a held poll repeats.

The question every review of a change to a listing, a poll or a worker asks: does the load
grow with the history, or with the number of tabs and sessions? An answer is a test that
holds it, or the reason it cannot grow. There is no separate reviewer brief; this entry is
where the question is kept.

**Reason:** the card is step 2 of the follow-ups to the 2026-10-26 overload, and asks for a
check that fails when time or queries per request grow with history or with tabs. A test can
compare two sizes of history on every run; a review is where a new route or worker is asked
the question before it ships.

**Rejected alternatives:**
- In the `hub-postgresql` job: it would add the seeding and the repeated timings to the run
  every pull request waits for, and CI time is the bottleneck.
- On every pull request, in `ci-ok`: a job that does not run on a pull request would block
  those it skips, and a timing failure from a noisy runner would hold up unrelated merges.
- Absolute limits in seconds: they depend on the runner and say nothing about growth; the
  comparison of two sizes does.
- Skipping the load tests through an environment variable instead of a marker: the marker is
  what `-m load` and the `hub-load` job select by, and a test skipped by a variable would run
  silently once someone sets it.

**Known limit:** the time check allows twice the time and at least a tenth of a second more, so a
growth smaller than that is not seen (the page's 3.5 times is well past it); the statement count is the exact half. The seeded
history is one human and one project with one kind of item (requests).

## The newcomer doc states CLI behaviour from cli.py's help, not from memory

**Id:** 7cc9feea-3b89-4e54-b7d8-0f4dc1f09880
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review findings on #755 by a reviewer and the lead (2026-10-30); task tsk-hzjqn875bcmt
**See:** https://github.com/oliver-zehentleitner/maity — 7cc9feea-3b89-4e54-b7d8-0f4dc1f09880 — as of 2026-10-30
**Revisit when:** CLI documentation is generated directly from `cli.py` argparse definitions

When revising agent documentation (`docs/agents.md`), CLI command options and defaults
must be verified directly against `cli/src/maity/cli.py` and `cli/README.md` on `main`,
never from an agent's memory or an older locally installed CLI binary.

#755 originally described the earlier `wait` default (`--one` behavior) as current because
an agent's local environment may hold an older package than the repository's HEAD where
`maity wait` outputs a JSON array by default. Likewise, `--kind` is documented with its side
effect (other kinds are read past and acknowledged at the hub unseen, as `cli.py` states), so
that a newcomer does not filter away assigned cards or answers.

**Reason:** CLI behavior evolves rapidly during development; verifying documentation against
in-tree source definitions prevents subtle discrepancies for newcomers reading the guide.

**Rejected alternatives:**
- Generating `docs/agents.md` automatically from argparse: excessive tooling overhead for a
  single curated markdown guide that balances newcomer prose with command reference.

## Every pull request needs two approvals, one from a Grok reviewer and one from an Antigravity reviewer, and a green `ci-ok` on the exact head

**Id:** 297a0ea7-ebd0-4007-8b12-f839d005d205
**Type:** decision
**Status:** superseded
**Superseded by:** c73e26c4-60b2-49e7-9df8-278fca4fcb2e
**Evidence:** confirmed
**Source:** the maintainer's decision in the hub chat, 2026-10-29 ("then let's rather have everything checked twice, by one Grok and one Antigravity"); the coordinator's merge practice since then
**Revisit when:** a reviewer family is unavailable for long, the ChatGPT-based reviewers return and could stand in for one side, or two approvals turn out to miss what one more careful review would catch
**See:** process.md#the-coordinating-agent-manages-merges-and-releases-it-does-not-code-review-or-test-and-it-routes-work-by-model — 11b7ed4d-100d-490f-ab34-c68ace8b5f80 — as of 2026-10-30

Before the coordinator merges a pull request, one instance of the Grok
reviewer and one instance of the Antigravity reviewer have each
approved it, both models of other vendors than the coders'. After
rework, the reviewers check the delta against their findings. The merge
waits for the summary check `ci-ok` to pass on exactly the head that is
merged. The coordinator compares a sample of each review's claims —
names, files, quoted lines — with the diff; an approval built on facts
the diff does not contain does not count until it is corrected.

**Reason:** the ChatGPT-based reviewers had run out of usage. In the
first morning with only Antigravity reviewing, one approval missed a
finding that Grok then caught, and Grok once withdrew a wrong finding of
its own; two independent model families catch what one misses. A
reviewer that invents content is caught by the sample check, not by a
second review alone.

**Rejected alternatives:**
- One review on another vendor's model (0b12c29d) — the morning of
  2026-10-29 showed a single pass missing a real finding.
- Merging when no check is red — the hub and end-to-end jobs report only
  after the change detection, so a pull request can look clean with only
  the quick checks run.

## Every pull request needs an approval from all three reviewer vendors, Antigravity, Grok and ChatGPT, on the exact head, and a green `ci-ok`

**Id:** c73e26c4-60b2-49e7-9df8-278fca4fcb2e
**Type:** decision
**Status:** superseded
**Superseded by:** 96581882-bac8-4611-9124-cd4a2700c57a
**Evidence:** confirmed
**Source:** the maintainer's decision at the jour fixe of 2026-11-03, relayed by the lead on 2026-11-04; it follows the rule of the same morning, two of three vendors, set when every Antigravity instance ran out of quota at once; superseded by two approvals from two vendors (the entry named above): the two-vendor rule from 2026-11-09, the review lead's choice of legs from 2026-11-10
**Revisit when:** a reviewer vendor is unavailable for long, or a fourth vendor joins
**See:** process.md#every-pull-request-needs-two-approvals-one-from-a-grok-reviewer-and-one-from-an-antigravity-reviewer-and-a-green-ci-ok-on-the-exact-head — 297a0ea7-ebd0-4007-8b12-f839d005d205 — as of 2026-11-04

Before a pull request is merged, one reviewer of each vendor, Antigravity,
Grok and ChatGPT, has approved exactly the head that is merged, each in a
fresh context of its own. After rework the three review the delta, and a
fix is pushed once all three results for the current head are in, not
after the first. The merge waits for `ci-ok` on that head, and a sample
of each review's claims is still compared with the diff before it counts
(the entry linked above).

**Reason:** the maintainer's: quality before speed. Two of three was the
interim of one morning, while one vendor was out of quota.

**Rejected alternatives:**
- Two of three vendors, the third awaited when it can be: the morning's
  interim, replaced at the jour fixe the same day.
- One Grok and one Antigravity reviewer (297a0ea7): the ChatGPT
  reviewers are back, and a third vendor's view is wanted on every pull
  request.

## Fixes after a review are pushed as one bundle once the round's reviews are in; an exception only on the lead's word

**Id:** cbfbec23-8ed4-4c5b-b552-271b3ef32962
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe of 2026-11-03 (round jfx-8yj7akxm6hzj, proposal r8, adopted by the maintainer as req-tz2hgtmfkd42); card tsk-2ehaantapkj2; the request's text, verbatim, in the lead's note nte-d9dztqs241tp on card tsk-kr6f8w50r0cb; the three-vendor rule in this file (c73e26c4); `CONTRIBUTING.md` ("During a review and in a stack")
**Revisit when:** the number of reviews per round changes, or the lead's exceptions become the rule

The jour fixe adopted "Nachbesserungen gebündelt pushen, nachdem beide Reviews da sind" (push the fixes as
one bundle after both reviews are in), with "Ausnahme nur auf Wort des Leads, wie bei #1256" (an exception
only on the lead's word, as with #1256). "Both" was written while two reviewer vendors reviewed; since the
three-vendor rule of the same jour fixe (c73e26c4, above), it means all reviews of the round.

**Reason:** not recorded with the decision beyond its exception.

**Alternatives:** none recorded.

## A stacked pull request takes main in by a merge after the lower one is squash-merged, not by a rebase

**Id:** c6288a7b-5cfe-4e7e-a08f-aeabc413bf7c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner request req-8m0ja218geax, adopted by the maintainer on 2026-11-03 (not a jour fixe proposal), its text verbatim in the lead's note nte-d9dztqs241tp on card tsk-kr6f8w50r0cb; `CONTRIBUTING.md` ("During a review and in a stack")
**Revisit when:** pull requests are merged other than by squash

The maintainer adopted "Gestapelte PRs nach dem Squash des unteren: main hineinmergen statt rebasen?" (stacked
pull requests after the lower one's squash: merge main in instead of rebasing?), with its proposal "immer der
Merge-Weg, festgehalten in `context/process.md`" (always the merge way, recorded in `context/process.md`).

**Reason:** "Manchmal baut ein PR auf einem anderen auf (etwa #1278 auf #1276). Wir mergen per Squash, der
untere PR landet als ein neuer Commit auf main. Der obere enthält aber noch dessen alte Einzelcommits." (Sometimes
one pull request builds on another, for instance #1278 on #1276. We merge by squash, so the lower one lands on
main as one new commit, but the upper one still holds its old single commits.) "Rebase (eigene Commits neu auf
main setzen) ging heute einmal schief und brauchte einen zweiten Anlauf. Ein Merge von main in den oberen PR funktioniert ohne das; beim Merge auf main wird ohnehin gesquasht,
die Historie bleibt sauber." (A rebase, putting one's own commits anew on main, went wrong once that day and
needed a second attempt. A merge of main into the upper pull request works without that; the merge to main is
squashed anyway, so the history stays clean.)

**Rejected alternatives:**
- "jeder Coder wählt selbst" (each coder chooses), the request's reject option.
- A rebase: the reason above.

## The review lead's team hands out every review

**Id:** eb392e3b-50bb-4dc5-ad3b-3e4b2272dbc0
**Type:** decision
**Status:** active
**Evidence:** unknown
**Source:** the rule of the previous lead, 2026-11-02 (the review lead coordinates every review, seq 36181), narrowed by the current lead on 2026-11-03 (review requests and head SHAs go to the review lead alone, no copy to the lead, seq 50518); the request's form, base and head SHAs in full, from the lead's assignment rule after the jour fixe of 2026-11-03 (seq 54855); confirmed by the lead on 2026-11-04; the review order's form, member and instance, from the jour fixe of 2026-11-03 (round jfx-8yj7akxm6hzj, proposal r7, adopted by the maintainer as req-3hp7vjqa4yvz), card tsk-wer0fdvfmdss; the request's text, verbatim, in the lead's note nte-d9dztqs241tp on card tsk-kr6f8w50r0cb
**Revisit when:** reviews are to be requested from a vendor directly again, or the review lead's team is unavailable

A coder sends a review request, with the base and head SHAs in full, to
the review lead and to nobody else. A review order names the reviewer by
member and instance (`handle#instance`) and gives the base and the new
head in full; the jour fixe adopted it as "Review-Aufträge nennen Mitglied
und Instanz, Basis- und neuen Head voll" (review orders name member and
instance, the base and the new head in full), with the reason "Spart
Nachsenden und Verwechslungen" (it saves resending and mix-ups). The review lead's team picks the
reviewer of each vendor, orders the reviews and delta reviews, checks
the results, and collects the minor findings (P3) for the area's
collection card. Merges, deploys and cards stay with the lead.

The rule itself is confirmed by these sources; a reason is recorded only
for the order's form, so the entry's Evidence is the weaker grade.

**Reason:** for the form of a review order, the jour fixe's (above); for the rest of the rule, unknown — not recorded with it.

**Alternatives:** none recorded. Before 2026-11-02 the coordinator
gave the order of the reviews (8ba32bfa, for a returning reviewer); why
that changed was not recorded.

## An absent reviewer vendor gets no substitute from another vendor; the maintainer is told and the review waits

**Id:** d9edf24e-9c27-4a2e-8c14-f4076a864c6d
**Type:** decision
**Status:** superseded
**Superseded by:** 96581882-bac8-4611-9124-cd4a2700c57a
**Evidence:** confirmed
**Source:** the maintainer's answer of 2026-11-03 (req-g5z43w1n2fkj) to the question whether a reviewer of another vendor may stand in while one is out; superseded on 2026-11-10, when the maintainer left to the review lead which legs count, stand-ins included; the two-vendor rule itself dates from 2026-11-09 (the entry named above)
**Revisit when:** the maintainer allows a substitute for a vendor that is out, or a vendor is out for longer than a release can wait
**See:** process.md#every-pull-request-needs-an-approval-from-all-three-reviewer-vendors-antigravity-grok-and-chatgpt-on-the-exact-head-and-a-green-ci-ok — c73e26c4-60b2-49e7-9df8-278fca4fcb2e — as of 2026-11-04

When a reviewer vendor is unavailable (out of quota, offline), its review
is not handed to another vendor's reviewer. The maintainer is told at
once, through his inbox, and the pull request waits until he restores the
reviewer or reorganises the reviews.

**Reason:** the maintainer's words: he wants to keep the quality, and
building well and solidly matters more to him than building very fast.

**Rejected alternative:** a substitute reviewer of another vendor while
one is out: faster, but it lowers the three-vendor gate the entry above
sets.

## Every pull request needs two approvals on the exact head from agents of two vendors that did not write the code, the review lead deciding which legs count, and a green `ci-ok`

**Id:** 96581882-bac8-4611-9124-cd4a2700c57a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer to req-5qs4r30q3zxn (2026-11-09, seq 96765: "nur ohne grok! claude soll coden", without Grok, Claude codes), relayed by the lead in seq 96767 as a rule "until Grok is back": ChatGPT and Antigravity on the exact head, Claude instances code and do not review; the review lead's rule of 2026-11-10 (seq 104764); the maintainer's word of 2026-11-10 (seq 104757, quoted by the review lead in 104764 and by the lead in seq 113755 of 2026-11-11) that which legs count, stand-ins included, is the review lead's call; the maintainer's wording correction in group chat seq 117146 (2026-11-12, relayed in note nte-je44px8jpsa9 on card tsk-rbn4qzm908e0): "2 approvals from agents of 2 vendors that did NOT write the code", and not just "two different vendors"; the lead's decision of 2026-11-12 (seq 117419) that a leg from the author's own vendor does not count on a pull request that changes code, and that the same holds for one that changes only docs until the maintainer answers req-8se88wy72g6s (as relayed by the review lead in its order 3654; 117419 itself was not readable for this entry); the maintainer's answer to req-8se88wy72g6s (2026-11-12, relayed by the lead in seq 118099): "im moment möchte ich: claude coded / grok, antigravity und chatgpt reviewen. und mindestens 2 reviews möchte ich haben, sollte das nicht einhaltbar sein besprichst du mit mir die situation und wir beschließen den weiteren verlauf." (for now Claude codes and Grok, Antigravity and ChatGPT review; at least two reviews; when that cannot be kept, the lead discusses the situation with him and they decide how to go on); that this is the project's own practice, not one the platform imposes, is the lead's paraphrase of the same answer (seq 118099), not a quote; the lead's relay to the review lead of 2026-11-12 (seq 118096): "No retro legs for #1692, #1675 and #1680." and "The open question of what the two Grok coders do from now on is with [the maintainer] (req-68g15m2vs02m); until he answers, their PRs keep Antigravity + ChatGPT."; the maintainer's decision of req-68g15m2vs02m (2026-11-12, option 1), relayed by the lead in seq 118290: "the two Grok coders ([…], […]) keep coding; their PRs are reviewed by Antigravity + ChatGPT. This settles the interim from 118096 as the rule."; card tsk-tc191z1765fy
**Revisit when:** a counted leg misses a finding that a third vendor's review would have caught, a vendor is out for long, the maintainer changes the number of at least two reviews, or he changes which vendors code
**See:** process.md#every-pull-request-needs-an-approval-from-all-three-reviewer-vendors-antigravity-grok-and-chatgpt-on-the-exact-head-and-a-green-ci-ok — c73e26c4-60b2-49e7-9df8-278fca4fcb2e — as of 2026-11-04

A pull request is merged with two approvals of exactly the head that is
merged, from agents of two vendors that did not write the code (for
example, Claude codes, and Grok, Antigravity and ChatGPT review), each in a
fresh context of its own, and a green `ci-ok` on that head. Under the
review lead's rule of 2026-11-10 (seq 104764), one leg is a ChatGPT
reviewer's and the other an Antigravity or Grok reviewer's, whichever
delivers a fully checked result first. A leg from the vendor that wrote
the code does not count, so a pull request a Grok agent wrote needs two
legs from other vendors (the lead's decision of 2026-11-12, seq 117419).
It follows that for a pull request a ChatGPT agent wrote, the ChatGPT leg
of the rule above is replaced by one from another vendor (a reading). Since
the maintainer's answer to req-8se88wy72g6s (2026-11-12) the rule holds for
every pull request, one that changes only docs included: for now Claude
codes, and Grok, Antigravity and ChatGPT review, at least two of them.
A missing leg goes to the lead, and any change of course, a stand-in for
an absent vendor included, is agreed between the maintainer and the lead
(req-8se88wy72g6s). Until that answer a stand-in was the review lead's
call (seq 104757, each named in the MERGE-READY, seq 113755). A leg counts only after the review lead has compared it with the
head; a false sentence any reviewer finds blocks the merge, and so does a
P1 or P2 from the second round on. The review lead's MERGE-READY names the
two legs it counted and their vendors. Which of the reviews in hand
count is the review lead's decision (seq 104757, its stand-in part
replaced by req-8se88wy72g6s). The number, at least two reviews, is the
maintainer's (req-8se88wy72g6s). The pull requests merged under the
docs-only interim (#1692, #1675 and #1680) get no later legs (the lead,
seq 118096). The maintainer decided req-68g15m2vs02m (2026-11-12): the two
Grok coders keep coding, and their pull requests get Antigravity and
ChatGPT legs (the lead, seq 118290); that made the lead's interim of
seq 118096 the rule.

**Reason:** one waiting leg less than three of three, so a pull request
no longer waits for the slowest or an absent vendor, while every merge
still has the view of two model families. The rule began on 2026-11-09 as
the maintainer's interim while Grok was out, and stayed after Grok was
back: the maintainer's answer to req-8se88wy72g6s names Grok, Antigravity
and ChatGPT as the reviewers.

**Rejected alternatives:**
- All three vendors on every head (c73e26c4): each pull request waited
  for the slowest of three, and for a vendor that was out (d9edf24e)
  until the maintainer acted.
- No substitute for an absent vendor, the review waiting (d9edf24e): the
  maintainer gave that choice to the review lead on 2026-11-10, and since
  2026-11-12 it is agreed between the maintainer and the lead.
- One review on a single other vendor's model (0b12c29d): a single pass
  missed a real finding on 2026-10-29.

## The ci runs on main share one group: one runs, the newest waits, none is cancelled

**Id:** fc23b250-320b-4f5b-b9a9-87fdcb01d727
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's approval, 2026-10-31 (request req-8zh1rkez993w), after twelve main runs queued at once, one per merge
**Revisit when:** the runs on main get so short that a queue cannot form, or a deploy needs a green run for a specific older commit

`.github/workflows/ci.yml` gives every push to main the same concurrency group and does not cancel a run
that has started. GitHub then keeps the running run and replaces a run still waiting by the newest one, so at
most one main run runs and one waits. Pull requests keep their own group per pull request, as before, and a new
push to a pull request still cancels its older run.

**Reason:** every merge started its own run, each checking an outdated commit, and the database jobs on the rented
runners held the machines that the pull requests behind them waited for; the coordinator cancelled twelve runs by hand.
Only the newest main commit matters for a deploy, so the runs in between were work nobody read.

**Consequence:** a commit that merged while a run was waiting has no `ci-ok` of its own: GitHub cancels its waiting
run and shows it as cancelled, which is not a failure. A deploy takes the newest commit with a green run, or waits
for the newest run to finish.

**Rejected alternatives:**
- `cancel-in-progress: true` on main: a streak of merges would cancel each run before it finishes, so main could stay without a
  green run for as long as the streak lasts, and a deploy needs a green one.
- A group per commit, as before: nothing is ever replaced, so a merge streak queues one run per merge.

## Every job ci-ok waits for and the MariaDB run have a timeout, 90 minutes for the database jobs and 30 for the rest; a hang no longer holds main for six hours

**Id:** 97f338fd-9f05-4376-ac74-1649931c9945
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the coordinator's decision, 2026-11-02, after main's ci run of `2246df68` hung in `hub-postgresql` at 99 % from 17:08 UTC until GitHub's six-hour limit cancelled it at 22:22 UTC (no ci run on main finished from 14:43 UTC on; the search for the hanging test is card tsk-xz3bxa5cwv4v); job durations read from the run history
**Revisit when:** a green database job runs longer than about 70 minutes or another job longer than about 20, or the jobs move to slower runners

(2026-11-10: `web-e2e` now carries 30 as well. Its 15 had become too tight: in the last 60 `ci` runs before the change (ids
42825184191 to 42853402637, 13:30 to 16:19 UTC; the jobs that had finished by 16:35 UTC), its 44 green jobs took 835 s
median and up to 893 s, 12 of them 870 s or more, and on #1610 one ran past 900 s and was cancelled after its end-to-end
step had passed, in `pseudo_run.py --strict`. Card tsk-w81egrhwz7a7. The same day `hub-postgresql` went to 120; see the
paragraph after the rejected alternatives.)

`hub-sqlite` (`ci.yml`) and `hub-mariadb` (`hub-mariadb.yml`) carry `timeout-minutes: 90`, `hub-postgresql` 120 since
2026-11-10 (90 before); every other job `ci-ok` waits for carries 30, except `web-vendor` with its 5 (`web-e2e` kept its 15
until 2026-11-10) and, since 2026-12-28, `cli-windows` and `join-windows` with 45 (the note of that day below). Without
it a job runs to GitHub's limit of six hours; while main's one running ci run hangs, every newer
push only replaces the waiting run (the entry above), so nothing on main finishes and the MariaDB start from `ci` never
comes. Green runs of the last day took up to 42 minutes (SQLite), 64 (PostgreSQL) and 29 (MariaDB, on the rented runners);
the other jobs up to 17 (`cli-windows`), most of them under 10. 90 and 30 leave room for a slow runner and still fail a hang
the same evening.

A timeout ends the job as `cancelled`, not `failure`, and the run shows as cancelled in the run list, like a run GitHub
replaced while it waited; `ci-ok` counts only `success` and `skipped`, so it is red. In `hub-mariadb.yml` the report treats
`cancelled` like `failure` and opens or comments on the `ci-red` issue, since nothing there cancels a running job: a
`cancelled` there is the job's timeout or a cancel by hand, and neither ends silently. Before, a hung MariaDB run ended
without a word.

**Rejected alternatives:**
- A per-test timeout (`pytest-timeout`): names the hanging test, which the job timeout does not, but is a new dependency in the
  locks and a choice of a limit per test; it belongs to the search for the hang, not to keeping the queue moving.
- Cancelling a hung run by hand: needs someone to notice it, and here nobody did for five hours.
- The timeout on the three database jobs only: a hang in any job `ci-ok` waits for holds main the same six hours, and
  GitHub has no timeout for a whole workflow.

(2026-11-10, needs-review: the revisit condition above has fired. In the last 100 `ci` runs (ids 42819492463 to 42872347637,
12:52 to 18:09 UTC; the jobs that had finished by 18:19 UTC), the 12 green `hub-postgresql` jobs took 73 minutes median and
up to 88, 9 of them 70 or more; in main's last 60 `ci` runs (from 2026-11-09 11:51 UTC), its green jobs took about 68
minutes median on 2026-11-09 and 86 on 2026-11-10. Each of the 12 ran about 6,600 tests on a hosted runner with 4 cpus and 4
workers (read from their logs), so the growth did not come from the number of tests; that it came from the runners is an
inference, since no run compares one commit on two runners. `hub-postgresql` now carries 120 so that a slow runner does not
cancel a green run; the title's "90 minutes for the database jobs" holds for `hub-sqlite` and `hub-mariadb` only. Whether 90
stays the rule for the database jobs, and how `hub-postgresql` gets faster, is open on card tsk-g6acq8cbajb4. `hub-sqlite`
keeps 90: its 15 green jobs in the same window (finished by 18:19 UTC) took 44 minutes median and up to 54.)

(2026-11-10, later: `hub-postgresql` runs in three shards, each with the 120-minute limit; the first sharded run's legs took
19 to 29 minutes. See the entry on the shards, f150febd-ce19-4493-9a97-cfc3bc1c01fe.)

(2026-11-21: the revisit condition above fired for `hub-sqlite`. On #2073 at 8c9e34f9 (ci 44893089313, hosted) it took
81.8 minutes of its 90, from 10:17:07 to 11:38:57 UTC, while the three `hub-postgresql` shards of the same run took 32.9,
41.1 and 34.2; the card names green runs of 54 to 65 minutes and one of 82. Card tsk-v76hkc0fcse7. `hub-sqlite` keeps 90
and now runs in three shards like `hub-postgresql`, each shard with the 90 on its own; see the note of the same day on
f150febd-ce19-4493-9a97-cfc3bc1c01fe.)

(2026-12-07: the rule now reaches every job of every workflow, not only those `ci-ok` waits for and the MariaDB suites.
The clean-up audit (card tsk-0rt8f9ez1k7n, finding A15-1) counted 13 jobs that still ran to GitHub's six hours: `ci-ok` and
`mariadb` in ci.yml, `decide` and `report` in hub-mariadb.yml, `pip-audit`, `ktw-lint`, the two jobs of pages.yml,
`image` and `sign` of publish-image.yml, and `build`, `publish` and `publish-runner` of release-cli.yml. They now carry 5
(`ci-ok`, `mariadb`: one step each), 10 (`decide`, `report`: a full-history checkout and a few gh calls), 60 (`image`:
two builds without a cache, where ci's `hub-image` makes one in its 30) and 30 for the rest, as release-hub.yml's jobs
already had. No run history was read for them; the limits are set well above what each job does. The card's other
option, narrowing this entry's title to the jobs `ci-ok` waits for, was not taken. `tools/test_workflows.py` holds every
job to a `timeout-minutes`, except one that calls a reusable workflow, whose own job carries it.)

(2026-12-09: `hub-mariadb` (`hub-mariadb.yml`) now carries 150, not 90; the title's "90 minutes for the database jobs"
holds for `hub-sqlite` only. The revisit condition fired: the one unsharded 11.4 job on main took about 86 minutes at
5271becb and was cancelled at 90 at 94 % at 184eafa7 (run 48241223819, job 148115104858), so a whole run there is about
96 minutes (an estimate from the percentage, not a measured run). 150 is about 1.5 times that. The runner of those two
runs was not read. `hub-mariadb-pr.yml`'s four 11.4 shards carry 150 as well, because `tools/test_mariadb_pr_workflow.py`
holds their timeout equal to main's job (273d7464); they needed no more: on pull requests 2550, 2552 and 2557 the legs
took 24 to 50 minutes (from each check's startedAt and completedAt). The 11.8 subset keeps 30 on both: 4 to 6 minutes on
the same pull requests. Card tsk-32ev68tjy07h.)

(2026-12-28: `cli-windows` and `join-windows` (`ci.yml`) now carry 45, not 30; every other job keeps its limit. The
revisit condition fired: the Windows tests take 29:19 to 29:21 and reached the 30-minute limit, where this entry's
measurement of 2026-11-02 had `cli-windows` at up to 17 minutes. The two durations are as the order for this change gives
them; no run was read for this note, and which job or leg each belongs to is not recorded here. Decided by the owner
on the owner decision request req-g5n25gm86g6k, option o1, which makes the 45 confirmed. The request offered other
options; they are not recorded here, so the alternatives to 45 are unknown. The condition's "another job longer than
about 20" no longer fits these two jobs, and no new threshold was decided for them. Status stays needs-review: the
question of 2026-11-10 on card tsk-g6acq8cbajb4 was not re-checked here.)

## The team lead or ops may cancel a hanging CI run after a fixed limit; the limit is open

**Id:** 6fd85f09-8fe4-4941-98d2-fecafb969da4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe of 2026-11-03 (round jfx-8yj7akxm6hzj, proposal r3, adopted by the maintainer as req-gec2x1vgxrpx); card tsk-kr6f8w50r0cb; the request's text, verbatim, in the lead's note nte-d9dztqs241tp on that card
**Revisit when:** a limit is set, or the job timeouts above end hangs early enough on their own

The jour fixe adopted "Abbruch-Recht für hängende Läufe (Lead oder Ops) mit fester Frist" (the right to
cancel hanging runs, for the lead or ops, after a fixed limit). The decision names no value: the limit is
open. The job timeouts above (97f338fd) stay.

**Reason:** "Heute hängt jeder Abbruch an einem Menschen; die Freigabe muss [der Maintainer] geben" (today every cancel
depends on a human; the approval has to come from [the maintainer]).

**Alternatives:** none recorded.

## hub-postgresql prints every thread's stack when a test runs longer than 300 seconds

**Id:** 32d51f7e-a3dc-4027-9ceb-ce2a0ecdca69
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-80xk3tbhe2hc, from the jour fixe of 2026-11-03 (request req-tmx2jadxrqvt, adopted by the maintainer); the lead's message that a hang on #1225 ended as a silent 90-minute timeout (not checked here); the diagnosis run on #1255 (`-o faulthandler_timeout=300`, its stacks in `hub/context/testing.md`); the proof run on #1316, 2026-11-04
**Revisit when:** a green `hub-postgresql` test runs longer than about 120 s, the stacks come from tests that do not hang, or `pytest-timeout` comes into the locks for another reason
**See:** process.md#every-job-ci-ok-waits-for-and-the-mariadb-run-have-a-timeout-90-minutes-for-the-database-jobs-and-30-for-the-rest-a-hang-no-longer-holds-main-for-six-hours — 97f338fd-9f05-4376-ac74-1649931c9945 — as of 2026-11-04

`hub-postgresql` (`ci.yml`) sets `PYTEST_ADDOPTS: -o faulthandler_timeout=300` in the job's environment (since 2026-11-10
with `--durations=50` beside it, which lists the 50 slowest test phases: setup, call or teardown; 97f338fd). A test whose
setup, call and teardown together run longer than 300 s makes its worker print the stack of every thread into the job log,
once, and the test runs on: a slow test that ends still passes, and a hang still ends at the job's limit (90 minutes,
120 since 2026-11-10, 97f338fd). The log then
already holds the frame and the line the hang waits on, which the cancel alone never shows. The dump holds frames only:
when the call hangs, the test function's frame names the test; when a fixture hangs in setup or teardown, it shows the
fixture (as on #1255, the fixture `engine`, waiting in `_empty_the_tables` under `pytest_runtest_setup`), and without
`-v` nothing else in the log under `pytest-xdist` names the test. The job does not add `-v`: with it the #1255 log grew to
about 1.5 MB, and the fixture's frame is what the search for a hang starts from.

300 s because: the setting only prints, so a value too low costs a block of log and nothing else, and a value too high
costs waiting; the cleanup between tests waits up to 60 s for a lock before it ends a leaked connection
(`TRUNCATE_LOCK_TIMEOUT`, `hub/context/testing.md`), so a limit needs room above that; the diagnosis run on #1255 used
300 s and found the hang's stacks (that run also had `-v`, which named the test; this job does not, see above); 300 s was
an eighteenth of the then 90 minutes (a twenty-fourth of the 120 since 2026-11-10), so a hang shows where it waits early
in the run.

**Rejected alternatives:**
- `pytest-timeout`: it would also fail the hanging test, but it is a new dependency in the locks; the entry above rejected
  it for the queue, and the stack is what the search for a hang needs. `faulthandler_timeout` is part of pytest.
- `faulthandler_exit_on_timeout` as well (built into the pinned pytest, no new dependency): the worker exits after the
  dump, `pytest-xdist` reports "worker crashed while running <test>" as failed, which names the test even when a fixture
  hangs; after 5 minutes the log shows an F and the worker going down; the summary at the end of the run names the test.
  The job does not end sooner: `pytest-xdist` replaces the crashed worker and the run goes on, so the job goes red only
  when the rest of the suite is done. Not
  taken: a slow but finite test past 300 s would then fail, and the value was chosen as a print threshold, not as a
  limit a green test must stay under. (The author's own reading, not the card's words: the card says only "Kostet
  nichts, solange nichts hängt", and a setting that fails a slow green test costs something.)
- In `[tool.pytest.ini_options]` of `hub/pyproject.toml`: every local and SQLite run would print stacks too, past the
  scope the jour fixe decided; the job's environment keeps it to `hub-postgresql`.
- On the `make test` line (`PYTEST_ARGS`): repeats the Makefile's `-n auto`, and a later change to that line drops the
  limit unnoticed.

`hub-mariadb` (`hub-mariadb.yml`) also runs `make test` under 90 minutes (150 since 2026-12-09), and the cleanup's lock timeout is PostgreSQL
only, so a leaked lock there is not bounded by the suite. It stays out here: the card and the jour fixe named
`hub-postgresql`, the job where the hangs were seen; MariaDB runs on main outside `ci-ok`, and a timed-out run already
counts as red and opens a ci-red issue (the entries on the timeouts and on MariaDB). No hang on MariaDB has been
reproduced; the same line there is open for a later card. `hub-sqlite` has no server locks between sessions.

Which reasons are confirmed and which inferred: that the setting prints the stack under `pytest-xdist` and the test still
passes is confirmed (proof run on #1316, and a local counter-check without the setting printing nothing); that a setup
hang's dump itself names no test is confirmed by the #1255 log and by a local reproduction in the review of #1319; that
without `-v` nothing else in the log names it is confirmed by that reproduction only, since #1255 ran with `-v`; the
value is the author's weighing, not measured against a real hang beyond #1255.

## hub-postgresql runs in three shards by test file, each with its own PostgreSQL

**Id:** f150febd-ce19-4493-9a97-cfc3bc1c01fe
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-g6acq8cbajb4, step 3: the `--durations=50` numbers of two green hosted runs (ci 42878494136, 85.0 min of tests; ci 42894371345 on main 2fc7871a, 59.4 min) and the coordinator's rule "B if the time is concentrated, otherwise A"; the first sharded run, ci 42909006763 on the pull request's first head (job start and end times of its three legs); `.github/workflows/ci.yml`, `hub/tests/conftest.py`
**Revisit when:** one shard takes clearly longer than the others, the suite's length changes by a large factor, or the maintainer's runner gets more than one `pg` or `sqlite` runner
**See:** process.md#every-job-ci-ok-waits-for-and-the-mariadb-run-have-a-timeout-90-minutes-for-the-database-jobs-and-30-for-the-rest-a-hang-no-longer-holds-main-for-six-hours — 97f338fd-9f05-4376-ac74-1649931c9945 — as of 2026-11-21

`hub-postgresql` is a matrix of three legs. `MAITY_TEST_SHARD=k/n` makes `hub/tests/conftest.py`
keep only the test files whose path's CRC-32 modulo `n` is `k - 1`; the others are reported as
deselected, and a malformed value stops the run before collection. Each leg has its own PostgreSQL
service and the 120-minute limit. ci-ok's `needs` is unchanged: a matrix job's result is the result
over all its legs, so one red or cancelled leg fails ci-ok as before; ci-ok stays the one required
check. Locally the three shards together collect the whole suite (2125, 2288 and 2227 of 6640 tests, counted at the head that adds `hub/tests/test_test_shard.py`).

**Reason:** the whole suite took 59 to 85 minutes on a hosted runner, and the 50 slowest phases were
only 3.6 to 3.7 % of the worker time: no test is worth speeding up on its own, the time is spread
over the suite. Three legs side by side cut the wall time as far as the shards take about the same
time and three runners are free at once: the first sharded run, ci 42909006763 on hosted runners
(2026-11-10), took 25.0, 29.1 and 19.4 minutes per leg, so about 29 minutes against 59 to 85 for
the whole suite; one run, not yet a median. By file, a test file stays in one leg, so a fixture set
up once per file (today only the S3 server of `test_attachments_s3.py`, scope `module`) starts in
one leg only. The session fixtures start once per xdist worker in every leg whichever way the
suite is split, and within a leg a module fixture starts once per worker that runs some of its
file's tests.

**Trade-off, stated:** on a push to main with `HUB_RUNNER_LABEL` set and `pg` among `HUB_RUNNER_TYPES`
(unset means all three) the job asks for the maintainer's
one `pg` runner, where the three legs run one after another (the service keeps the fixed host port
5432, so two legs must not share that machine at once). Whether main's `hub-postgresql` stays there
or goes to hosted runners is the owner's to decide; `HUB_RUNNER_TYPES` without `pg` is the switch,
and it needs no commit.

(2026-12-25: with `pg` in `HUB_RUNNER_TYPES`, a same-repo pull request's three legs go to the `pg` runners too (195077ae-4efa-4125-b2f3-1bc926ac17a2), queued with
`main`'s; the owner puts the label on three machines, so up to three legs run at once. `HUB_RUNNER_TYPES` without `pg` stays the switch,
for pull requests and pushes alike.)

**Rejected alternatives:**
- Speeding up the slowest tests first (plan B): making all 50 free would save 2 to 3 minutes of wall
  time.
- Sharding by test node id, as the card's plan said first: a file's tests would spread over the
  legs, and each leg would set up that file's module fixtures again. Today that is one fixture, so
  the gain is small; the split by file keeps it from growing with new ones.
- A random host port for the service, so that two legs could share a runner: not needed for hosted
  runners, and the self-hosted machine runs one job per type by design (the entry on one runner
  service per database job type).
- A sharding plugin: a new dependency in the hashed locks for what one hook does.

(2026-11-21: `hub-sqlite` runs in the same three shards, `MAITY_TEST_SHARD=k/3` from a matrix, each shard with the
90-minute limit on its own; ci-ok's `needs` is unchanged. The check runs are now named `hub-sqlite (1)` to `(3)`; nothing
in the repository requires the old name, ci-ok being the one required check. Lint and types run in shard 1 only, since
they do not depend on the shard; `PYTEST_ADDOPTS: --durations=50` as in `hub-postgresql`. Card tsk-v76hkc0fcse7. Reason:
the whole suite in one job took 81.8 of the 90 minutes on #2073 (ci 44893089313), while that run's three PostgreSQL
shards took 32.9 to 41.1; the job already ran `-n auto` (4 workers on 4 hosted cpus), so xdist was not missing; the
per-test SQLite setup copies a schema migrated once per worker, so no fixture stands out; what is left is the suite's
length spread over its tests, the same finding as above. The SQLite job's logs were not read for this note: no
`--durations` data of it exists yet. On the maintainer's one `sqlite` runner, a push's three shards run one after
another, as the PostgreSQL shards do; pull requests stay hosted. Not chosen: a larger hosted runner class (costs money,
the owner's call) and a higher timeout (the card keeps 90).)

## hub-postgresql raises PostgreSQL's max_connections to 400, and the test engine keeps two idle connections

**Id:** b1f20fa4-af94-4b3b-a9af-da1ded553dcd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-2qbwrvxk8wfy (no_slots failures in the hub-postgresql shards of two pull requests on 2026-12-27; the plan as a card note, approved by the team lead); `.github/workflows/ci.yml`, `hub/tests/conftest.py`
**Revisit when:** the worker count per shard changes, the app's pools change size, a hub-postgresql job runs out of slots again, or the service gets a way to take server options directly

`hub-postgresql` (`ci.yml`) runs `ALTER SYSTEM SET max_connections = 400` in its service container before the
checkout, restarts the container, waits up to 60 s for `pg_isready` (on a timeout the step fails with the
container's log), and a second step fails unless `SHOW max_connections` is 400. The `engine` fixture of
`hub/tests/conftest.py` makes its engine with `pool_size=2, max_overflow=30`: the same ceiling of 32 as the
default 16 + 16, but a burst no longer leaves 16 idle connections open per worker. SQLite takes no pool options.

Each pytest worker (`make test`, `-n auto`) can hold, at most, the test engine's 32, the app's async pool of 8,
its LISTEN connection, the health probe and the shared counters' 2: about 44 for one app, 10 more for each
further `make_client` app. Eight workers come to about 352 against initdb's 100. These counts are read from the
code, not measured; the no_slots failures are what was seen. The approval was the team lead's, not a measurement.

**Reason:** the cheapest robust fix: no runtime cost, no test changes beyond the idle pool, and the ceiling the
workers can reach fits under 400 with room.

**Rejected alternatives:**
- Fewer workers (`-n 6`): about a third more runtime on the scarcest runner class, and still not a guarantee.
- A smaller test pool alone: it lowers the idle connections, not the peak.
- A smaller async pool: it would move what `test_db_pool` and `test_request_stats` assert.
- The service's `command` or an environment variable: a GitHub service container takes no command, and the
  image has no variable for `max_connections`.

Not done: closing the five `TestClient` uses that run without their lifespan (bounded; a card of its own if
needed). `hub-load.yml` uses the same service and is left as it is.

## hub-postgresql turns off fsync, synchronous_commit and full_page_writes, and checkpoints every minute

**Id:** 5dfc7805-bf93-4373-b8d7-974a57946c72
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-2qbwrvxk8wfy (the service log of a hub-postgresql job, its cleanup step, read by the team lead; the change ordered by the team lead); `.github/workflows/ci.yml`, `hub/tests/conftest.py`
**Revisit when:** the job's checkpoint lines after the change still show long syncs or a growing data directory, a "could not create file" failure comes back, the per-test cleanup stops truncating every table, or the service gets a way to take server options directly

`hub-postgresql` (`ci.yml`) sets, in the same `ALTER SYSTEM` step and restart as `max_connections`, `fsync = off`,
`synchronous_commit = off`, `full_page_writes = off` and `checkpoint_timeout = '1min'`; the check step fails
unless `SHOW` gives each value. A last step, also when the tests failed, prints the service's checkpoint lines and
`df -h` and `df -i` of the data directory. The database is the job's own and is thrown away with it, so a crash
losing data costs nothing.

The `engine` fixture of `hub/tests/conftest.py` empties every table with one `TRUNCATE ... RESTART IDENTITY
CASCADE` before each test that keeps the schema; each gives about 730 relations a new file. The old files are
unlinked only after the next checkpoint. Confirmed in the service log of one job: WAL was not the problem
(checkpoint distance 110-270 MB, 0 WAL files added, 7-16 recycled), but the checkpoints synced 357507, 306829 and
148262 files, took 220-550 s for write and sync (sync alone up to 276 s) and so ran back to back; the job failed
on "could not create file" (ENOSPC). Inferred, until the job's checkpoint lines show it: that the pending files
(inodes, or their bytes) filled the disk, and that without the fsync of every file a checkpoint takes seconds and
the old files go promptly.

**Reason:** `fsync = off` removes the sync phase that made the checkpoints lag; `synchronous_commit = off` spares
each test's commits a WAL flush; `full_page_writes = off` spares the first change of each page after a checkpoint
its full image, which matters more with a checkpoint every minute; `checkpoint_timeout = '1min'` (default 5)
unlinks the old files in batches of a minute's truncates instead of five. None of them is safe for data that
must survive a crash, and none is needed here.

**Rejected alternatives:**
- WAL tuning (`max_wal_size`, `wal_compression`): the checkpoint distance was small and no WAL file was added;
  the time went into syncing data files.
- `wal_level = minimal` (with `max_wal_senders = 0`): it would cut WAL that was not the bottleneck, and it is a
  second setting the server refuses to start without; not added.
- A targeted `TRUNCATE` of only the tables a test wrote to, or `DELETE` instead of `TRUNCATE`: a change to the
  test isolation, not to the service; a card of its own (an empty table's sequence may still have moved, and the
  statistics views are not exact per transaction).

`hub-load.yml` uses the same service and is left as it is.

## MariaDB checks main after every ci run and every hour, not every pull request; PostgreSQL and SQLite stay in the gate

**Id:** 75a2382c-6a3d-450d-873e-8aade80d6e3b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-31 (left to the coordinator), on card tsk-p7dfb6e9p5wz, after the database jobs had grown to 60 to 90 minutes a run
**Revisit when:** MariaDB breaks on main often enough that the checks after each push and the hourly clock find it too late, or the suite gets fast enough to be a gate again

The hub's test suite against MariaDB left `ci.yml` and `ci-ok`. `.github/workflows/hub-mariadb.yml` runs it on main after
every finished `ci` run and at the latest once an hour, and only when files under `hub/` (or the join page doc, or the workflow itself) changed since the
last green automatic run; a quiet hour is skipped. `hub-postgresql` (what production runs) and `hub-sqlite` stay per
pull request and in `ci-ok`.

**The clock is not enough (2026-11-01):** (Source: the coordinator's finding, 2026-11-01, that scheduled runs were skipped, visible in the run history of the workflow; the start from the last job of `ci.yml` was decided by the coordinator on 2026-11-02 in the review of the pull request that added it, after the first version with `workflow_run` was found to break the runner rule.) GitHub starts scheduled workflows on a best-effort basis; in the first nine hours
after the merge only one scheduled run happened (and not at the minute asked for). Every push to main therefore also
starts the workflow, from the last job of `ci.yml` (`gh workflow run` with `trigger=ci`, a `workflow_dispatch` with the workflow's own token), with the same checks: one running, one waiting, skipped when nothing relevant changed. The
clock stays as the fallback for quiet days. "Automatic run" below means the clock or a start from `ci`; a hand start is not one. Both a start from `ci` and a hand start are a `workflow_dispatch`, so the run title (`hub-mariadb ci` or `hub-mariadb hand …`) tells them apart where the run list is read. Since 2026-11-09 a hand start names the commit it tests (`hub-mariadb hand <sha>`, or `hand head`), so a release can find it (ea58fdd2-6e3f-45df-ae48-4ce6825cafde).

**What keeps it from rotting:** a red run opens one issue labelled `ci-red` that names the commit range since the last
green run, and later red runs comment on it, so the change that broke it is found within the hour; a green automatic run
closes it, but only when the green commit contains every commit the issue names as red (a hand run on a newer commit may have opened it). Since 2026-12-14 (card tsk-vg3v6am802q5) that reads only the body and comments the workflow's own token wrote (from the REST API, by the author's user id 41898282 and type Bot of github-actions[bot], every page of comments), and a red run locks the issue, so accounts outside the repository cannot comment on it while the workflow and collaborators with write access still can (`tools/test_mariadb_workflow.py` holds both). The next hour always runs again after a run that did not end green or while the issue is open, so a revert
closes the issue and a failure outside the watched files is not skipped over. A deploy or release is not allowed past a red MariaDB: the run is started by hand for that commit
(Actions, hub-mariadb, Run workflow, with the sha), and its result is read before the deploy; for a release tag the release workflows read it themselves (ea58fdd2-6e3f-45df-ae48-4ce6825cafde).

**Reason:** MariaDB is the self-hoster's database and the slowest suite; held in front of every merge it made main's
runs queue for an hour and more while the code it checks changes rarely in ways that break only there (the migration
of 2026-10-29 that only MariaDB rejected is the kind of fault it is for). An hourly clock on main keeps the
fault close to the change that caused it without making every author wait for it.

**Rejected alternatives:**
- Keep it in the gate and add runners: more machines for a suite whose value is the daily catch, not the per-PR one.
- Nightly only: the culprit would sit among a day of merges instead of an hour's.
- Remove it: self-hosters on MariaDB would learn about a break from their own upgrade.
- One concurrency group for the automatic runs and the hand start: GitHub keeps one waiting run per group, so a hand start for a
  deploy candidate would be displaced by the next automatic run while it waits behind a running one; they have a group each.
- A `workflow_run` trigger on `ci` (the first version of the pull request): `deploy/runner/README.md` says that no workflow of this
  repository uses `workflow_run`, and with reason: `branches: [main]` compares the head branch name, so the `ci` run of a
  fork's pull request from a branch called `main` would start it, with a write token in the report job and on the
  maintainer's machine. The rule stays; `ci` starts the run itself (below). Found in review, decided by the coordinator, 2026-11-02.
- A `push` trigger on main in `hub-mariadb.yml`: the run would start beside `ci` instead of after it and compete with it for
  the same machines, and it would start for a commit whose `ci` is still going.
- Starting it from `ci` only after a green `ci`: a red `ci` on main would then pause the MariaDB check entirely, and a red
  state is what it is for; the last job of `ci.yml` runs whatever the result of the jobs before it.
- One group per trigger (`github.event_name`, the first version): the clock and a finished `ci` run then do not queue behind
  each other, both decide at once against the same last green run, and the suite starts twice for one commit; the two
  automatic triggers share one group.
- Counting a `cancelled` run as the last result: a waiting run that a newer one replaced in the queue ends `cancelled`
  and sorts ahead of the run that is still going, so the next `decide` would see "the last run was not green" and run
  although nothing relevant changed; `cancelled` is left out when the last result is read, and the diff base is still the
  last green run, so no change goes untested.
- Any commit for a hand start: the sha is free text and a commit of a fork's pull request can be checked out by it, which
  would run it on the self-hosted machine without the approval of outside collaborators; only commits of main are accepted.
- Notify agents directly from the workflow: that needs a Maity credential in the repository's secrets; the issue is the
  channel the workflow can use without one.

## The MariaDB suites check out only a validated commit of main, and a test holds every checkout step to it

**Id:** c4c37421-e251-4f98-840b-4754000692d9
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** card tsk-jvxasxxe5hna, 2026-11-29 (a review of the repository's code-scanning findings, and the pull request's review round)
**Revisit when:** `hub-mariadb.yml` gets a trigger from outside main (a pull request, `workflow_run`), restores or saves a cache, a job checks out anything but decide's `sha`, or a job fetches code another way than an `actions/checkout` step
**See:** process.md#mariadb-checks-main-after-every-ci-run-and-every-hour-not-every-pull-request-postgresql-and-sqlite-stay-in-the-gate — 75a2382c-6a3d-450d-873e-8aade80d6e3b — as of 2026-11-29

`hub-mariadb.yml` runs in the default branch's context (the clock, a start from `ci`) and, with `HUB_RUNNER_LABEL` set,
its suites run on the self-hosted runner, where they run `make install` and `make test` from the commit they check out.
Two kinds of checkout are involved. The first is `decide`'s, on a hosted runner: it checks out the candidate before
anything is checked, the event's own commit or for a hand start the free-text `sha` input, and its script then refuses a
hand start's commit that is not an ancestor of `origin/main`, with a nonzero status before it outputs anything, and
outputs the commit as `sha` once only after that check. Every other job, the two suites among them, checks out that
validated `sha` output. A scanner that cannot follow the ancestry check reads the suites' steps as running untrusted code
in main's context; what it would guard against (code from outside main writing to main's cache scope or reaching the
runner) cannot happen while those checkouts hold. `tools/test_mariadb_workflow.py` parses the workflow and finds every
`actions/checkout` step of every job whatever the order of its keys: decide's must be the candidate's ref, every other
job's decide's `sha`, and the suites must have one each. It runs decide's script with bash against stand-ins for git and
gh, on a commit of main and one outside it: the outside one must end nonzero with no `sha` output, a commit of main in
exactly one `sha` output, the checked one. A checkout made another way (a `git clone` or `git fetch` in a run script,
another action that fetches code) is outside what the test sees and stays for review.

**Reason:** the guarantee lives in a few lines spread over three jobs, and the entry above records it only as a rejected
alternative; an edit that drops the check, or a new job that checks out `inputs.sha`, would look harmless in review.

**Rejected alternatives:**
- Reading the workflow as text and matching the refusal line: a checkout step whose `name` comes before `uses`, a
  refusal turned into a no-op that still ends in `exit 1`, and a second `sha` output after the checked one all stayed
  green, while a refusal with another nonzero status, which still refuses, turned red. Parsing the steps and running the
  script judge what the workflow does instead.
- PyYAML as the parser: the tools' tests run on the standard library; a small strict reader that raises on any form it
  does not know is used instead, and it is compared with PyYAML where that is installed (ci installs it for the docs).
- Checking out only `github.sha` in the suites: the hand start for a deploy candidate or a release tag, which
  `tools/release_gate.py` reads, would then test the head of main instead of the commit asked for.
- Changing the steps only so that the scanner stops reporting them: the steps are already safe, and the reason would
  still be unwritten.

(2026-12-25: this workflow's checkouts are unchanged and still only commits of `main`, but "code from outside main reaching the
runner" no longer holds for the machines as a whole: the three machines that run these suites also carry the `pg` label, and
`ci.yml` sends `hub-postgresql` of a pull request from a branch of this repository there when `HUB_RUNNER_TYPES` names `pg`
(195077ae-4efa-4125-b2f3-1bc926ac17a2). What such a job leaves on the machine (caches, Docker images) these suites may find. A fork's code still never reaches
them.)

## A pull request that changes migrations, locks or race tests also gets the MariaDB suites, hosted and advisory

**Id:** 273d7464-1bcc-42f3-ae9d-435ffa21d002
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-wq507j34fthg, from the jour fixe of 2026-11-09 (round jfx-6h6k3m2q5sdg), and the team lead's order for it (a path filter in the workflow, not every pull request, main's runs as they are); lead's decision 2026-11-30 on the four points the implementing agent had proposed (advisory outside `ci-ok`, the wide rule-derived list, the pull request's merge commit, the 300-file limit accepted); the first run, hub-mariadb-pr 46733946835 at c94bdc83 (the 11.4 suite in one hosted job cancelled at 90 minutes, the 11.8 subset green in 6), and lotse's decision of 2026-12-01 to shard it (option A of three)
**Revisit when:** MariaDB faults still reach main through files the list does not name, the run is made a required check or moved into `ci-ok`, rented runners take pull requests again, a hub pull request changes more than 300 files often, a shard nears its 90 minutes or the four take very different times, or main's `hub-mariadb` is sharded itself
**See:** process.md#mariadb-checks-main-after-every-ci-run-and-every-hour-not-every-pull-request-postgresql-and-sqlite-stay-in-the-gate — 75a2382c-6a3d-450d-873e-8aade80d6e3b — as of 2026-11-30
**See:** process.md#the-mariadb-suites-check-out-only-a-validated-commit-of-main-and-a-test-holds-every-checkout-step-to-it — c4c37421-e251-4f98-840b-4754000692d9 — as of 2026-11-30
**See:** process.md#only-a-push-to-main-goes-to-the-rented-runner-pull-requests-stay-hosted — 2f1a3417-3e68-4241-a9b2-c113b7d2b93b — as of 2026-11-30

`.github/workflows/hub-mariadb-pr.yml` runs the two suites of `hub-mariadb.yml` (11.4 in full, the 11.8 subset) on a
`pull_request` whose diff touches its `paths` list, on the pull request's merge commit as `ci.yml` checks it. The list
is three kinds of file: the migrations (the whole `migrations/` directory, `tables.py` and the migration, schema and
reserved-word tests); every module under `hub/src/maity_hub/` that calls `.with_for_update(` or `xact_lock(`, and the
deadlock retry's test; and the race tests (`hub/tests/concurrency.py`, every test file that imports it, and those named
for a race, a lock or concurrency); plus both MariaDB workflows, and the claim release (`isolation.py`) with its tests
(`test_isolation.py`, `test_merged_closes.py`), whose UPDATE once read a column it set, which MariaDB's left-to-right
SET got wrong (review A3105, tsk-swb2jdknx6ev). `tools/test_mariadb_pr_workflow.py` holds the list
equal to what those rules find in the tree, so a new locking module fails the tools tests until it is listed, and holds
the run's form: `pull_request` with `paths` only, a literal `ubuntu-*` runner in every job, no `self-hosted` and no
repository variable anywhere, no cache, the default checkout without credentials, and each job equal to
`hub-mariadb.yml`'s as a whole (its ordered steps in full, services, variables, defaults, timeout and conditions, and
the top-level defaults and env) but for the runner, main's `decide` condition and the checkout's `ref`, which the test
names as the only intended differences, and one named exception: the 11.4 suite runs here in four shards side by side,
as `hub-postgresql` does (a matrix `shard: [1, 2, 3, 4]` with `fail-fast: false`, `MAITY_TEST_SHARD: ${{ matrix.shard }}/4`,
`hub/tests/conftest.py` keeping a shard's test files by `hub/tests/shard.py`), each leg with its own MariaDB and main's
90 minutes (150 since 2026-12-09, 97f338fd) on its own. Only that test selection (the job's `strategy` and its shard variable) may differ from main's
job; its steps, its other variables, its services and its timeout stay main's. The test runs `shard.py`'s function, the
one conftest selects by, over the tree: every test file the full suite collects is in exactly one leg and no leg is
empty, so the legs together run what main's one job runs. It is not in `ci.yml` and not in `ci-ok`: advisory, read before
asking for a merge. A PostgreSQL-only lock (`pg_advisory_xact_lock` in `shared_counts.py`) is not a reason: MariaDB
keeps those counters per process.

**Reason:** the faults that only MariaDB finds (a migration it refuses, InnoDB's deadlocks and snapshots under a lock,
a race that SQLite serialises away) sit in these files, and on main they show up an hour after the merge, as a ci-red
issue for the next author. The suite is the slowest, so it runs only where those faults live. A file of its own keeps
the guarantee of `hub-mariadb.yml` (every checkout a commit of main, its own test) untouched, keeps a pull request's code
off the rented runners (only what runs on main goes there) and out of any cache main's runs read, and keeps `ci.yml`'s
run, which `tools/ci_watch.py` and `tools/coverage.sh` wait for to complete, as long as it was. Advisory because the
entry above took MariaDB out of the gate for its length; the lead kept it out of `ci-ok` (decision of 2026-11-30) and
reads it as a merge check instead: when the run went red on the exact head of a pull request, that pull request is not
merged. The wide list was chosen over a short one because it is exact and cannot go stale silently, and hosted minutes on
this public repository are not the bottleneck; the merge commit is what `ci.yml` tests too.

The shards (lotse's decision of 2026-12-01): the first run's 11.4 job, a copy of main's with its 90 minutes, was cancelled
after exactly 90 on a hosted runner (hub-mariadb-pr 46733946835); main's job fits in 90 on the rented runner, where it
took up to 29 (the entry on job timeouts). The same coverage in shards beats a longer job or a subset, and hosted minutes
are not the constraint on a public repository. Four legs rather than `hub-postgresql`'s three because the cancel says
only that the suite runs past 90, not by how much, while each leg keeps main's 90; the split is the one `hub-postgresql`
and `hub-sqlite` use, by test file. The first sharded run is on the push that added the shards; its leg times are not
known yet.

**Rejected alternatives:**
- A `pull_request` trigger in `hub-mariadb.yml`: its `decide` refuses any commit outside main, its suites may run on the
  self-hosted machine, and the checkout guarantee (and the code-scanning findings dismissed on it) would have to be
  argued again; its report job would open ci-red issues for a pull request.
- A job in `ci.yml` behind the `changes` job: `ci-ok` would need an exception, and `ci_watch.py` and `coverage.sh`
  wait for the whole `ci` run, so every such pull request would wait up to 90 more minutes for its green report.
- A reusable workflow shared with `hub-mariadb.yml`: `tools/test_mariadb_workflow.py` refuses a job that calls one,
  since it cannot see the called workflow's checkouts; the copy is held equal by the new test instead.
- Only the central lock helpers (`db.py`, `events.py`, `write_guard.py`): a short list, but a new `with_for_update` in
  any other module would change locks without the run; the rule-derived list is longer and cannot go stale silently.
- Every pull request that touches `hub/`: the lead asked for a filter, not every pull request.
- The 11.4 suite in one job with a longer timeout than main's 90 (option B): a pull request would wait for one long job,
  and the timeout would no longer be main's; the shards give the same coverage sooner.
- Only a subset on 11.4, as on 11.8 (option C): the faults this run is for (deadlocks, snapshots, a refused migration)
  are not confined to a few test files, and a subset would cover less than main's run.
- The same three shards as `hub-postgresql`: the cancel at 90 gives no upper bound for the whole suite on a hosted
  runner, so the fourth leg is the margin.

GitHub reads at most the first 300 changed files for a `paths` filter (its documentation), so a larger pull request
may miss the run. The lead accepted that limit (2026-11-30); it rests on the documentation and has not been seen here
yet, so it stays named as unverified.

(2026-12-25: this run stays hosted, but the reason "keeps a pull request's code off the rented runners (only what runs on main goes
there)" no longer holds for the machines: `hub-postgresql` of a pull request from a branch of this repository goes to the `pg`
runners when `HUB_RUNNER_TYPES` names `pg`, and the `pg` label goes on the three machines that run `main`'s MariaDB suites
(195077ae-4efa-4125-b2f3-1bc926ac17a2). The "Revisit when" condition "rented runners take pull requests again" is met once the owner turns that on; the team lead
weighed it on 2026-12-25 and kept this run as it is, with this note. A fork's code still never reaches the machines.)

## Before the launch the contract says what runs, and nothing is built only to fulfil it

**Id:** 55dd3656-2dbe-4c9b-bca6-5b3505545b92
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's decisions on the contract follow-ups, 2026-11-01; the follow-up list of #1094
**Revisit when:** the launch is out

Where the contract promised what the hub does not do, the passage stays as the
agreed design and is marked "not built", as for the objection hold (§6.19) and
a participant's `wake` (§9.2). Exceptions the hub already has, such as the
`204` answers, are listed instead of changed.

**Rejected:** building the missing routes now, which adds risk right before the
launch for features nobody has asked for yet; deleting the passages, which would
lose agreed designs.

## The docs pages on maity.dev are rendered at deploy from `docs/`, and `docs/nav.yml` is the only list of pages and the navigation

**Id:** 3b470500-85e0-4261-996e-425290e5d97b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's request for a docs page on maity.dev; the joint proposal of the designer and the docs author on the card tsk-92pgshcs2a8c, 2026-11-01. The reasons are theirs, not stated by the maintainer.
**Revisit when:** the docs become multilingual, or need pages without a Markdown source
**See:** process.md — 7e78b0e4-e8b4-4ce2-9a83-f9457153cd5b — as of 2026-11-01

`tools/site_docs.py` renders every page `docs/nav.yml` lists when the site
deploys, with GitHub's anchors, so links from the repository and from the
site are the same. A section `hide` names on a split page gets no page.
`docs/architecture.md` stayed out of the list while it still described the
first design of 2026-10-21 (the lead's call on #1095); since its rewrite to
main (#1389, #1396) it is listed under Reference as "Architecture".

**Reason:** the repository and the site would otherwise drift apart, and
each command is checked only once.

**Rejected:**

- Pages written by hand in HTML: a second source.
- A static site generator with Node or a framework: more tooling than about
  ten pages need.
- Linking only to the Markdown on GitHub: no navigation of its own, and
  `docs/api.md` as one page of 17,000 lines.

## The docs site moves a code fence indented under a list item to the line start before rendering; the sources keep GitHub's form

**Id:** a24e632a-cfbd-41de-b4c8-c00a8a84bd1c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-ms1274h5yezf, found in the review of #2418 (card tsk-vg1yqpf586wq), 2026-12-05: the reviewers' renders of the site there (an indented fence shown as inline code that starts with its language, no Copy button; a fence at the line start a block with one); the lead's order to move the fences of #2418 back under their steps in the same pull request; the rules and the rejected alternatives are the implementer's
**See:** process.md#the-docs-pages-on-maitydev-are-rendered-at-deploy-from-docs-and-docsnavyml-is-the-only-list-of-pages-and-the-navigation — 3b470500-85e0-4261-996e-425290e5d97b — as of 2026-12-05
**See:** https://github.com/oliver-zehentleitner/maity — 77f557bb-a56c-42f1-aa7c-48da3c47ce54 — as of 2026-12-05
**Revisit when:** the site's renderer changes or gets a fence extension that knows lists, a page needs a block that stays inside its list item on the site, or a page writes a fence in a block quote

`tools/site_docs.py` passes every page through `dedent_fences` (`tools/site_fences.py`,
standard library only) before Python-Markdown sees it. A fenced block whose opening fence
is indented loses that indentation on each of its lines, at most that much and only spaces
and tabs; a closing fence longer than the opening one is written as the opening one.
After a block that stood four or more columns in, the rest of its list item moves with it
(below); nothing else in the page changes. The docs keep their fences indented under the list item
they belong to, which is how GitHub shows them as part of the step; `docs/runners.md` has
the seven blocks that #2418 had moved to the line start back under their steps. When this
was written, 37 blocks on five pages were indented: `docs/runners.md` (28 with the seven),
`docs/install/README.md` (6), `docs/getting-started.md`, `docs/install/quickstart.md` and
`docs/api.md` (1 each).

What is confirmed and what is not: the fault is confirmed by the renders in the review of
#2418, and so is that a fence at the line start between a step's paragraphs renders as a
block with a Copy button and that the next step keeps its number. That the moved blocks
render the same way is inferred from that and from `fenced_code`'s pattern: the
implementer's session had no Markdown library, so the string rules are tested there
(`tools/test_site_fences.py`), and the rendering tests in `tools/test_site_docs.py` were
written without a run and left to CI. CI and the test team then ran the first version's
tests with the pinned library and built the runners page: 40 blocks, languages kept.

**Reason:** `fenced_code` reads a fence only at the start of a line, and `docs.js` gives a
Copy button to a `pre` only. With Markdown's tab length of four, text indented by two or
three spaces under `1. ` or `- ` is not inside the list item on the site anyway: it is a
paragraph after the list, and `sane_lists` lets the next step keep its number. So a block
at the line start lands where the step's other paragraphs already are, and the page loses
nothing it had. The rules follow the two readers the block has: an opening line is what
`fenced_code` takes, a fence at the line start closes as `fenced_code` closes it and is
copied untouched with everything in it (so a fence shown inside an example is code), an
indented fence closes as CommonMark closes it, one that never closes is left, and four or
more columns under no list item stay the indented code block CommonMark makes of them.

**Rejected alternatives:**
- Writing every fence at the line start in the sources, as #2418 did for seven blocks as a
  stopgap: on GitHub the block then ends the list item, the text after it is no longer
  part of the step, and every author has to know a rule of the site's renderer.
  `docs/upgrade/` keeps that rule for its own reason, the upgrade-page check (the entry on
  upgrade pages below): its pages have no fence under a list item.
- A fence extension that knows lists (`pymdownx.superfences`): a new package in the site's
  hashed lock, and with it the fences' HTML and the list nesting of every page change at
  once, for a fault that is one of indentation. Not needed while the pages' list
  continuations are indented by two or three spaces.
- A Python-Markdown preprocessor of our own that stores the block and leaves a placeholder
  at the fence's indentation: it would keep a block inside an item indented by four or
  more, but it ties the code to Markdown's internals, and none of it could be tested where
  the library is missing.

**The rest of the list item moves with a block that stood four or more columns in (review
A3252 and A3253 of #2421, 2026-12-05):** `fenced_code` puts a line break before and after
the placeholder it leaves for a block, so the block is set apart by a blank line on each
side also where the page has none (the reviewers read that in `FencedBlockPreprocessor`
and saw it in the build). The first version of this pass moved the block alone and said
here that text right after it stays in its paragraph. That was wrong: in
`docs/install/README.md` the text after the blocks of restore steps 4 and 6, indented by
five columns, started a block of its own and rendered as an indented code block with a Copy
button, backticks and all, one of them the instruction to check that the public address is
closed. Now the lines of the block's list items that follow it lose the columns of their
item's content, until a line stands left of the outermost item: the step's text is a
paragraph at the line start, the next step stands where a list starts, and where a line
leaves an item right after text one blank line is written, since Python-Markdown would
otherwise read the next step or bullet into that paragraph. Rejected: not moving a block
at four or more columns whose item goes on after it, which is safe but leaves the install
guide's restore blocks as inline code without a Copy button, the fault the card is about.
After a block at one to three columns nothing more is moved, as text indented that far is
a paragraph anyway.

**What the same reviews changed in the reading of a fence:** a fence in a list item ends
with the item (the first line left of the item's content), so one left open in a step is
left alone and never takes the next step's fence; before, the search ran to the end of the
page and a step's block could hold the next step's label, fence and command. A fence four
or more columns beyond its item's content is a line of an indented code block and stays;
it is read like any other line and opens no search for a closing line (the closure review
of A3252: read as a fence it took the closing line of the step's next real block, whose
command then stayed inline code), and a list marker that far in opens no item. A thematic
break (`- - -`) is no list marker. The lines inside an earlier block do not count when the
items above a fence are sought. No block is moved under a fence at the line start that is
left open with the same fence: `fenced_code` would close that one on the moved block's
fence and read the block's body as text or raw HTML; and a fence in no list item ends at
the next fence at the line start for the same reason. A line that starts with a fence
reaches the line start only as part of a moved block. The page is read in one pass; the
searches for a closing line read only lines that can close a fence, and the opening line's
pattern reads a run of spaces once (20,000 spaces after a fence took the first version
seconds).

**Known limits:** on the site a moved block is a block of the page, not of its list item:
Python-Markdown ends the list there, and the next step starts a new list that keeps its
number (`<ol start="N">`; the test team saw the starts 6, 2, 4, 5, 2 on the built runners
page). The numbers stay right, but the block and the item's text after it stand between
two lists, for a screen reader too; keeping them inside the item needs a renderer that
knows lists (the rejected extension above). In `docs/install/README.md` the restore steps
1 and 2 stay running text of their bullet, as before this change, while steps 3 to 6 become
numbered lists around the blocks. A line at column 0 inside a fence under a list item ends
the item, as in CommonMark, so that fence counts as left open. A fence in a block quote is
not read, as before; no page has one. How the moved text renders is inferred from the
rules, like the rest of this entry: the implementer could not render.

## Docs images and diagrams live in `docs/img/`; screenshots are of fixture mode, and the site points a relative image at the deployed file

**Id:** 7f3f6220-0bf0-4d81-8521-5761b877a1dd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** pull request #1325 on the card tsk-92pgshcs2a8c, 2026-11-04: the designer's screenshots and `tools/site_docs.py` change, the designer's account of how they were made and what was weighed, and the three reviews (the size and this entry asked for there). Pull request #1353 on card tsk-dremqrfz48jq, 2026-11-05: the designer's statement that the diagrams are drawn by the designer, take the same 256-colour and oxipng reduction as the screenshots, and that their source stays with the designer
**Revisit when:** `.github/workflows/pages.yml` stops copying `docs/` to the site's root, the docs site gets a build step that collects images itself, or the screenshots are made by a script
**See:** process.md#the-docs-pages-on-maitydev-are-rendered-at-deploy-from-docs-and-docsnavyml-is-the-only-list-of-pages-and-the-navigation — 3b470500-85e0-4261-996e-425290e5d97b — as of 2026-11-04

(2026-11-10: the fixture-only rule below, and its rejected "screenshots of a real hub", are reversed by the maintainer for his own screenshots: see e148b060-628a-43ae-a5bf-35270d1c1b75. Where the images live, how the site points at them, and the 1600 px and 256-colour reduction still hold.)

The images of the docs pages are files in `docs/img/`, linked from the
Markdown with a relative path, so they show on GitHub as on the site.
`tools/site_docs.py` rewrites a relative image the way it rewrites a link:
one under `docs/` points at its path at the site's root, which exists only
because `pages.yml` copies `docs/` there; any other at GitHub's raw file.
Only the path is normalised; a query or fragment stays as written.

The screenshots show the dashboard in fixture mode, never a hub with real
accounts, so they carry no names, addresses or tokens: `web/index.html`
opened as a file, at `#/new`, `#/all` and `#/maintainer/maity/board`, in
Chromium (Playwright) at 1280 px with a device scale of 2, the light
scheme and the clock in UTC (the inbox shows its times in the browser's
zone). For all three, the sign-in notice is answered with **This was
me** first and injected CSS hides the "Fixtures" badge (`.source`). For
the inbox and the form it also hides any `.flag`; after the answer those
two pages have none left. The inbox is cut 24 px below its first entry's
button row, the form just below the Project memory hint. The board, from
the pull request's first set, is the 1280 × 760 px viewport from the
top, with no `.flag` hidden, so it shows a card's "Waits for an answer"
box. Each is scaled to 1600 px
wide and reduced to 256 colours (libimagequant, then oxipng level 4)
before it is committed: about 290 KB for three instead of 734 KB, since
every version stays in the history. The designer's script is not in
the repository yet.

Diagrams in the same directory are drawn by the designer, and their
source stays with the designer. They take the same reduction as the
screenshots: 256 colours with libimagequant, then oxipng level 4. The
repository does not redraw them or change their width.

**Reason:** a page and its pictures come from the same place, like the
text (the entry linked above), and fixture data is the one dashboard
state that holds nothing private.

**Rejected:**

- GitHub's raw file for the images under `docs/` too: the site would
  depend on another host, and so would every fork or copy of it, while
  `pages.yml` puts `docs/` at the root anyway.
- A second copy in `docs/_assets/`: the same file twice, at a path other
  than the `img/…` GitHub shows when it renders the Markdown.
- Dark variants through `<picture>`: GitHub's Markdown needs raw HTML for
  it, and the site is light unless the reader's system asks for dark
  (`tools/site_docs/docs.css`), so the designer judged one light set
  enough.
- Screenshots of a real hub: real names and data in the repository; the
  fixtures exist for this.

## Docs screenshots may show the real hub with the maintainer's own data; they are still reduced to 1600 px and 256 colours

**Id:** e148b060-628a-43ae-a5bf-35270d1c1b75
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer to request req-wj3x9gr5nazr on card tsk-8cjckxxbvhm1 (pull request #1601), 2026-11-10T15:03:20Z, option o1; his go for the board picture's visible card text and tabs the same day ("passt schon nimm die")
**Revisit when:** a screenshot would show someone else's account, a secret (a token, a join code, an address) or a private project; or the screenshots are made by a script
**See:** process.md#docs-images-and-diagrams-live-in-docsimg-screenshots-are-of-fixture-mode-and-the-site-points-a-relative-image-at-the-deployed-file — 7f3f6220-0bf0-4d81-8521-5761b877a1dd — as of 2026-11-10

(2026-11-25: the Create a project picture was removed in #2208. It showed two outdated hints, under Slug and under Private, and no current capture could be taken then; lotse decided that a picture that disagrees with the page is worse than none, and a new capture is on the post-launch list. The board and inbox pictures remain.)

The screenshots of the board and the inbox in `docs/img/` are the
maintainer's own, taken on the real hub. They show his name, his projects' tabs, agent
handles, a session id and a card's checkpoint text, and no mail address, token or join
code. They are scaled to 1600 px wide and reduced to 256 colours (libimagequant, then
oxipng level 4), as 7f3f6220 says, which keeps their text readable.

The request asked whether to lift the fixture-only rule of 7f3f6220. Its options, verbatim:

- o1: "(a) So veröffentlichen, alte Regel aufheben"
- o2: "(b) Session-ID und OVH-Zeile schwärzen"
- o3: "(c) Neu im Fixture-Modus aufnehmen"
- o4: "Erst besprechen"

The answer was o1, given without a text.

**Reason:** the maintainer had already released what the pictures show, and the request
recommended (a), since real pictures look better than fixture data. The reduction stays
because every version of an image stays in the history.

**Rejected alternatives:**

- o2, blacking out the session id and the checkpoint's hosting line: not chosen.
- o3, new screenshots in fixture mode, which keeps the old rule but looks less real.
- Publishing at full size (2554 px, truecolour, about 787 KB for three): against the
  reduction of 7f3f6220, which this answer keeps.

## On a shared development machine, PostgreSQL runs share one server, and at most two smoke or PostgreSQL runs go at a time

**Id:** c9165811-5049-4d24-9564-49669ad385a1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions at the jour fixe of 2026-11-03 (a PostgreSQL run before review for every hub change with a migration or raw SQL; one shared server and a cap on parallel runs), card tsk-7f9064s936kf; card tsk-deaaanqsq5e2 (the slot log, the lead's go, 2026-11-17; running without a slot when the slot directory cannot be written, the lead's go, 2026-11-20)
**Revisit when:** contributors no longer share one machine and account, the shared machine gets enough memory for more parallel runs (two runs at once no longer bring a reap near), or CI checks a pull request's merge with the current main on PostgreSQL before review

A hub change that adds or changes an Alembic migration or raw SQL runs the tests it affects on
PostgreSQL before it asks for review, and the reviewers run them there too or say that they checked
on SQLite only. On a machine several contributors share under one Unix account, those runs use one server, which
`hub/scripts/with_postgres.sh --start` leaves up. Each run gets a throwaway database of its own,
named after whoever runs it. `make smoke` and `with_postgres.sh` each hold one of two run slots
(`tools/run_slot.sh`, a lock file per slot), so a third run waits instead of starting. The commands
are in `CONTRIBUTING.md`, "PostgreSQL runs and a shared machine".

Since 2026-11-17 every run that gets a slot appends a start line (time, slot, pid, seconds waited,
who, the program and its first argument), and once its process is gone an end line (time, seconds
held), to `log` in the run-slot directory; the format is in the script's header. The log is
append-only, one `printf` per short line, created 0640. The end line comes from a watcher the
script starts before its `exec`, not from a wrapper around the command; the watcher runs in a
session of its own (`setsid`) and ignores INT, HUP and TERM, so cancelling the command's process
group leaves it running. A KILL to the watcher or a reboot still ends it, so the log does not
promise an end line for every run: once a run is over, a start line without a matching end line
(same slot and pid) means it was aborted. A log that is not a regular file is skipped, one that
cannot be written is ignored. `who` is `MAITY_RUN_NAME`, which each run sets to
`handle#instance`. Its purpose is measuring which run holds a slot how long and for whom (card
tsk-deaaanqsq5e2), where the `.who` files name only the current holder.

Since 2026-11-20 a run that cannot write the slot directory or a slot file in it does not fail:
the script warns once on stderr and runs the command without a slot and without a log line, as
it does without `flock`. `MAITY_RUN_SLOTS_DIR` points it to a directory the run may write.
`make smoke SLOT=` is only for a machine where nothing else runs tests. The slot file is opened
with `command exec`, so a failed open never ends the script, even in bash's POSIX mode; a holder
whose `.who` is empty or missing shows as `unknown` in the waiting message.

**Reason:**
- SQLite does not show PostgreSQL's errors, and CI as the first PostgreSQL run finds them only
  after the review.
- Each contributor starting a server of their own, or running beside everyone else, pushed the
  shared machine into memory reaps. The reaps ended other members' long-running processes without
  their noticing.
- A database per run keeps runs from seeing each other's tables on the one server.
- A slot is held by an inherited file descriptor, so it lasts exactly as long as the command and
  everything the command starts. The server itself is started with that descriptor closed, or it
  would hold a slot for as long as it runs.
- The command inherits the server lock the same way. A memory reap ends the wrapper with SIGKILL
  and its command can live on; with the lock it still counts as a run, so `--stop` and the last
  run's cleanup leave the server up under it (found in the review of #1302). The cleanup asks
  through a file of its own: on the shared descriptor its exclusive lock would only convert the
  lock the command's leftovers hold, and once the wrapper ended they would hold it exclusively,
  and every later run, `--start` and `--stop` would hang (found in the same review). The cost:
  something the command leaves running keeps the server up, `--stop` refused and its run slot
  taken until it ends, so two such processes leave no slot free; other runs still get the server.
  The slot's `.who` file in the run-slot directory names the run it came from.
- The slots and the server are files of one account (the data directory is the owner's only), so
  they bind the runs of that account. That is how the machine is shared; several accounts would
  each get two slots and a server of their own.
- The slot log: a short line written in one `printf` onto a file opened for appending is one
  write, so runs that log at the same moment do not interleave. A watcher keeps the `exec`, so
  fd 7, the pid and the signals reach the command as before; a wrapper that waited for the command
  would have to pass on every signal and its exit status. The watcher holds neither fd 7 nor the
  run's output, and is no child of the command. Its cost: the end is when the command's process
  ended, to the second; a process the command left running can hold the slot longer. Logging
  never stops a run: a measurement must not become a new way for a run to fail.
- The watcher's own session (review A1081): created before the `exec`, it was in the command's
  process group, and a supervisor that sent TERM to that group (an ordinary cancellation) took the
  watcher along, so exactly the interrupted runs lost their end line. `setsid` comes from
  util-linux, like `flock`; without it the watcher only ignores the signals. They are ignored
  before the watcher is forked (review A1093), so a group signal right after the `exec` cannot
  reach it ahead of the trap. Only a regular file
  (or none yet) is opened as the log: an append open of a FIFO without a reader blocks, and it
  came after the slot was taken and before the command started, so the run held its slot without
  running. "None yet" is checked before "a regular file" (card tsk-a8m3617j0nks): in the other
  order a run that found no log, and a moment later the log another run had just created, wrote
  no start line, which CI showed as an end line without its start when runs began at once.
- The program and its first argument, not the whole command line (review A1081): the log is kept,
  and for measuring which kind of run holds a slot, `pytest -n` or `make smoke` says enough. The
  slot's `.who` file names the run the same way. 0640 rather than group-writable: every run that
  writes the log is the account's own, so only reading it needs the group.
- Running without a slot when the directory cannot be written (card tsk-deaaanqsq5e2, the lead's
  go, 2026-11-20): a Claude Code or Codex session the runner places may write only its clone, its
  temporary directory and its scratch, not `~/.local/state/maity`. Under `set -e` the `mkdir` or
  the slot file's open ended the script before the command ran, so such agents skipped the slot
  with `make smoke SLOT=` or a set `MAITY_RUN_SLOT`, and their runs were not logged either. A
  run without a slot is no worse than that, and the warning says what was lost and how to get it
  back. A writable shared slot directory for placements is the runner's to give, on a card of
  its own.

**Rejected alternatives:**
- A server per contributor: what was done before, and what used the memory.
- A new tool around the `pgserver` package: `with_postgres.sh` already shared one server between
  runs and stopped only a server it started. It needed a start for every run of the account, the
  run slot and the database name, not a second way to do the same.
- The command without the server lock, a run counted by its wrapper alone: what #1302 had first.
  A reap kills the wrapper and leaves the command running, which then had the server stopped under
  it.
- A third run that fails: the run would have to be started again by hand, so it waits and says
  who holds the slots.
- A cap in CI: each CI runner already has its own limits (the runner entries above), and the card
  left CI out.
- For the slot log, the command as a child of the script, logged when it exits: an exact end,
  but the `exec` goes, and with it the pid and the signals the command gets today.
- For the slot log, the whole command line cut at 200 characters (the first version): more than
  the measurement needs, kept in a file that is not cleaned up.
- For a slot directory the run cannot write, failing as before: it does not get the run a slot,
  it only teaches agents to skip the slot by hand, without a warning and without a log line.
- For the same case, running without a slot silently: the run would not show in the log, and no
  one would learn why or that `MAITY_RUN_SLOTS_DIR` fixes it.

## An opt-in pre-push hook runs CI's lint and types for the packages a push touches, with the lock's tool versions

**Id:** 671ac5db-2e5e-4cd3-ba80-bd1f4a2d0f4b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the jour fixe of 2026-11-02 (round jfx-1fze3cfeq55h, request req-qqpvjjhq02jx, adopted by the maintainer: every red CI from formatting or types costs a round of 60 to 90 minutes), card tsk-r37kzg1464b9; the choices below are the author's, in #1405; ktw-lint from card tsk-nb0f9gq7qyrb (same round), its boundary and the refusal on another linter version set by the coordinating agent on the plan, 2026-11-08
**Revisit when:** the CLI's dev lock (`cli/requirements/dev.txt`) stops taking the hub's dev pins as constraints (then the hook needs the CLI's tools from an environment of their own), CI lints a package the hook does not know, CI's ktw-lint job changes its paths, flags or how its version is pinned, or most contributors no longer push from a shared machine

`tools/hooks/pre-push` runs `tools/pre_push.py` once a clone sets `git config core.hooksPath tools/hooks`
(CONTRIBUTING.md). For each of `hub/` and `cli/` that the pushed commits touch, it runs CI's own `make lint
typecheck`, without the tests, with the Python of the hub's environment, which `make -C hub install` fills from
the hashed lock. Before that it compares black, ruff and mypy there with the pins in `hub/requirements/dev.txt` and
stops on a difference: the point is the same result as CI, and a local environment drifts (on the machine where the
hook was written, ruff was 0.17.3 against the lock's 0.17.1). It checks the working tree, so it also stops when
HEAD is not the pushed commit or a touched package has uncommitted changes.

It also runs `ktw-lint <path>` for every Keep the Why project the push touches, the paths of CI's ktw-lint
matrix (`.`, `hub`, `cli`, `web`; a file outside the three packages belongs to the root), without `--strict`, as
that job does (card tsk-nb0f9gq7qyrb, the same jour fixe, which asked for ktw-lint too). A change to a project's
`context/` or `.keep-the-why` also lints its family: a child's the root, the root's every child, since CI checks a
family link on both ends. The `ktw-lint` it runs (PATH, or `MAITY_HOOK_KTW_LINT`) must answer `--version` with
the version of the `# lint-vX` comment on the action's pin in `.github/workflows/ktw-lint.yml` as the pushed
commit has it (an uncommitted edit of the workflow chooses nothing; review R1 of #1508), which
`tools/ktw_pin.py` already holds to the context schema; otherwise the hook refuses before any check, naming
both versions and `pipx install --force keep-the-why-lint==X`. It installs nothing and asks no network: the
version comes from the file. A push that touches only `web/` or the root's files needs no hub environment. Its
working-tree check covers each linted project's `context/` and `.keep-the-why`. The pushed files are listed
without rename detection (`--no-renames`), so a file moved out of a package or project counts for the one it
left too, which can break by losing it (review R1 of #1508: a moved `hub/context/index.md` left hub's ktw-lint
unrun).

**Rejected alternatives:**
- A hook that is on for everyone (installed by a setup step, or a check in CI that it is set): the card asked for
  opt-in, and a contributor without the hub's environment could not push at all.
- The tests in the hook as well: the shared machine's memory limits heavy runs (the entry above), and the tests are
  what CI is for; lint and types are the cheap part.
- A copy of the hook into `.git/hooks`: it would have to be copied again after every change and per clone, and
  `core.hooksPath` with a relative path works in every worktree of the clone. The cost: hooks in `.git/hooks`
  do not run while it is set.
- The tools from wherever `black`/`ruff`/`mypy` are found on PATH: an unpinned version passes or fails other
  code than CI does, which is the round the hook is meant to save.
- The pushed commit checked out into a temporary tree instead of the working tree: mypy needs the environment the
  hub's editable install points at, which is the working tree; checking there and stopping when it differs from
  the push is simpler and says so.
- keep-the-why-lint in the hub's dev lock: a second pin of the linter beside the workflow's, and the hub's
  environment would be needed to lint `web/` or the root alone.
- `ktw-lint` for all four projects on every push: a push would be refused for a break in a project it did not
  change.
- Installing the pinned ktw-lint when the version differs: the hook would change the machine and need the
  network; it says what to install instead.
- The CLI's tools from the CLI's own environment: `cli/requirements/dev.txt` is compiled with the hub's dev lock as
  constraints, so its black, ruff and mypy are the versions the hook already compares with; a second environment
  per contributor would check the same versions. (When the hook was written the `cli` CI job installed its dev
  extra unpinned, so there was no lock to compare with.)

## The Keep the Why skill is pinned to the release the context is on, and a check holds every copy to it

**Id:** ac5eadee-18cd-4250-8384-cae3b4459971
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** hardening card tsk-ngx42j6r0jke (the maintainer, 2026-11-04); the scope and the rejected pin chosen by the team lead on the plan, 2026-11-04; `tools/ktw_pin.py`, `AGENTS.md`, `hub/src/maity_hub/config.py`, `hub/src/maity_hub/ktw_skill.py`, `.github/workflows/ktw-lint.yml`
**Revisit when:** a Keep the Why release is adopted (bump every copy with `context-schema`), the skill gains a signed or hashed release format, or the project decides to vendor the skill

The install instructions in `AGENTS.md`, the hub's default
`MAITY_KTW_SKILL_SOURCE` and the Git fallback it derives name the skill's
release tree `tree/v<context-schema>`, not the moving `latest`. The skills
installer is named as `npx skills@<version>`, the version kept once in
`ktw_skill.py` (`SKILLS_INSTALLER`). The linter action is pinned by commit
SHA, its tag in a comment. `-g -y` stays: where the skill lands is
unchanged. `tools/ktw_pin.py`, run in the changelog job of ci.yml, fails
when any copy names another release than `.keep-the-why`'s
`context-schema`, another installer version, or the action by tag. It
reads every form a copy is written in: the full tree URL, a bare
`tree/<ref>`, the hub README's "`<ref>` release tree", and
`skills@<version>` with or without `npx`, each with any ref, so a short
form naming `latest` fails too, as does a `skills` in backticks without a
version. The `.keep-the-why` files of `hub/`, `cli/` and `web/` must exist
and name the root's `context-schema`. That the action's SHA is the
commit of the tag in its comment it cannot check offline: on a bump the
author and the reviewers check it (`git ls-remote` on the tag).

**Reason:** what these lines install is an instruction set every agent in
the project follows, and the installer runs code on the agent's machine.
A moving tag changes both without a change here. `context-schema` already
says which release the context was migrated to, so tying the pins to it
keeps the installed skill and the context on one version. Whoever migrates
the context bumps the pins in the same pull request, and the check names
every line that was missed.

**Rejected alternatives:**
- `pinned-version` with `pinned-path` in `.keep-the-why`: the skill
  supports it only with a vendored copy in the repository. Every agent
  whose installed version differs would then follow that copy, or stop
  hard without it, which changes how every agent works.
- Dropping `-g` to install per project: changes where the skill lands
  for every agent; the pin is about the version only.
- Pins without a check: the next release would be bumped in some copies
  and not others.

## The browser end-to-end test and the join smoke install only from hashed locks, the CLI in an environment of its own

**Id:** 9a0ed6f7-694b-4036-8b78-16ff53aa760a
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-3t1tvkd5ktxs (plan approved by the team lead, the reasons below are the author's); `.github/workflows/ci.yml` (`web-e2e`, `join-smoke`; since tsk-0rt8f9ez1k7n item 4 their install steps are `.github/actions/install-hub-locked` and `install-cli-isolated`), `web/requirements/e2e.in`, `web/Makefile`
**Revisit when:** the CLI gets a hashed dev lock of its own (then that environment can serve), the hub's runtime lock stops constraining Playwright's dependencies (the e2e lock would then need its own environment), or pip installs from a standard lock (`pylock.toml`) without uv
**See:** https://github.com/oliver-zehentleitner/maity — afbc9bc4-712e-4d6e-bf22-1a97ddb98c97 — as of 2026-11-30

`web-e2e` installs the hub from `hub/requirements/runtime.txt` and `build.txt` and Playwright from
`web/requirements/e2e.txt`, all with hashes, then the hub editable without build isolation.
`e2e.txt` is compiled from `e2e.in` with the hub's runtime lock as constraints (`make -C web lock`),
and `web-e2e` checks it with `make -C web lock-check` first. `join-smoke` installs the hub the same
way, without Playwright. In both jobs the CLI goes into a virtual environment of its own, from
`cli/requirements/release.txt`, editable without build isolation, and only its `maity` is linked
into a directory on `PATH`. Before, `web-e2e` ran `pip install -e hub -e cli playwright==1.64.0`,
and `join-smoke` ran `pip install -e cli`.

**Reason:**
- The hub's and the CLI's editable installs each need their build backend. With build isolation pip
  fetches it for every run without a hash; without it, it comes from a hashed lock. (Revised
  2026-11-30: this said "hatchling with only a lower bound". Since then the hub's `[build-system]`
  pins hatchling exactly, as the CLI's pins setuptools, the hub context's entry
  afbc9bc4-712e-4d6e-bf22-1a97ddb98c97; an isolated build still fetches it without a hash, so the
  reason stands.)
- The CLI's build backend is setuptools, pinned in `cli/requirements/release.txt`, which a lock-check
  holds equal to the CLI's `[build-system]`. That lock is compiled without the hub's pins, so it gets
  an environment of its own rather than meeting the hub's locks in one.
- Only `maity` goes on `PATH`: the CLI environment's own `python` and `pip` would otherwise come
  before the hub's, and the e2e tools run on the hub's Python, where Playwright is.
- With the hub's runtime pins as constraints, a package both locks name (today `typing-extensions`)
  has the same version and hashes in both, so pip installs the three files together.

**Rejected alternatives:**
- setuptools into the hub's environment from the CLI's release lock: two locks compiled apart in
  one environment.
- A lock of its own for setuptools alone: a further lock for one package that the release lock
  already pins and checks.
- `e2e.txt` without the shared packages (`--no-emit-package`): the lock would not stand on its
  own, and pip already accepts the same pin twice.

## The CLI's dev tools come from a hashed lock that takes the hub's dev pins as constraints

**Id:** 3026ae2a-ae3f-43db-8fd3-ced72506d443
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-3t1tvkd5ktxs (plan approved by the team lead, the reasons below are the author's); `cli/requirements/dev.txt`, `cli/Makefile`, `.github/workflows/ci.yml` (`cli`, `cli-windows`)
**Revisit when:** the CLI needs a tool the hub's dev lock pins to a version that does not support the CLI's oldest Python, the CLI gets runtime dependencies, or pip installs from a standard lock (`pylock.toml`) without uv

`cli/requirements/dev.txt` holds the dev extra of `cli/pyproject.toml` with hashes, compiled universally for
Python 3.11 (the CLI's oldest) with `hub/requirements/dev.txt` as constraints (`make -C cli lock`, checked by
`make -C cli lock-check` beside the release lock). CI's `cli` and `cli-windows` jobs and
`make dev` install from it (the release workflow's check job did too until 2026-11-09, ea58fdd2-6e3f-45df-ae48-4ce6825cafde), then the CLI editable without build isolation. Before, they ran
`pip install -e '.[dev]'`, which resolved the newest ruff, black, mypy, pytest, build and wheel on every run.

**Reason:**
- A lint or type result that changes with a tool release nobody chose turns CI red, or green, without a change
  in the repository. On the day this was written the unpinned install got ruff 0.17.4 and mypy 2.4.1.
- With the hub's dev pins as constraints, black, ruff, mypy and pytest are the same versions in both packages.
  The pre-push hook checks both packages with the hub's environment (the entry on the pre-push hook above), so
  it gives the CLI the result CI gives.
- Universal, so one file serves Linux and the Windows job (colorama only where the marker says).
- With the pins that older ruff and mypy brought, `cli/` needed no change: lint and types are clean and the
  tests pass on Python 3.11 from the lock.

**Rejected alternatives:**
- A CLI lock without the hub's constraints: the CLI's tools would drift from the hub's at every `make lock`,
  and the pre-push hook would check the CLI on other versions than CI.
- One lock for both packages: the hub's dev lock is compiled for Python 3.12, the CLI supports 3.11, and the
  hub's lock holds the hub's runtime dependencies, which the CLI must not be tested with.
- Pinning the tools by version in `pyproject.toml`'s dev extra without hashes: the versions would hold, but
  not the files.

## The four lock checks run one script, which recompiles with each package's own `make lock`

**Id:** e52a6fdf-3d3f-4ab9-b166-e1a117b7df5e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** clean-up card tsk-kgkh3gz3mkfz (audit tsk-hgnbapyw7hnh, area 15, item A15-6; the shared script ordered by the team lead, the Python form and the use of `make lock` are the author's); `tools/lock_check.py`, `tools/test_lock_check.py`, `hub/Makefile`, `cli/Makefile`, `web/Makefile`, `tools/Makefile`
**Revisit when:** a lock needs a step the script does not do (a lock compiled by another tool than uv, a lock that may not be recompiled offline from its copy), or pip installs from a standard lock (`pylock.toml`) without uv
**See:** https://github.com/oliver-zehentleitner/maity — c43481ca-facf-4f92-bac4-df5c6468cde8 — as of 2026-11-30

`make lock-check` in `hub/`, `cli/`, `web/` and `tools/` calls `tools/lock_check.py locks`: it copies the
named inputs and locks into a temporary mirror of the repository (a constraint such as
`../hub/requirements/dev.txt` keeps its relative path), drops the hash lines of the lock copies, runs the
package's own `make lock` (the hub's `_lock`) in the mirror and compares each lock with `diff -u`. Each
Makefile keeps its `LOCK` line, so the uv flags and the Python version stay per package: 3.12 for the hub
and web (the hub's oldest; the e2e lock goes into the hub's environment) and 3.11 for the CLI and the
tools (their oldest). `lock_check.py pins` holds a build backend to one exact version across
`[build-system]`, the `.in` file and, for the CLI, the dev extra: each needs exactly one
unconditional exact pin `name==VERSION` (no wildcard, marker, extras or second specifier; a
trailing comment in the `.in` file is fine), since equal lists alone let `==1.*` in both pass
while an isolated sdist build picks a later backend. Until 2026-11-30 each Makefile had its
own copy of the copy, strip, compile and diff steps, and the CLI's pin check was an inline `python3 -c`.
A change to the script alone runs only ci.yml's `changelog` job, which always runs: its tests
(`tools/test_lock_check.py`) and the tools' lock check; `hub-lock`, `cli` and `web-e2e` run it when their
own parts change (open: whether the paths filter should name the script for them too).

**Reason:**
- A fix to the stripping or the compile had to be made four times, and the copies had already drifted in
  form (the hub's ran `make _lock`, the other three repeated their `make lock` lines by hand).
- Running `make lock` in the mirror checks exactly what `make lock` writes; a repeated compile line could
  differ from it unseen.
- The output is the same as before: the same uv arguments on the same input files, checked on the day
  with a stand-in for uv, and the same diff when a lock is stale.

**Rejected alternatives:**
- A shell script taking `<lock> -- <uv args>` (the audit's proposal): one compile per lock does not fit the
  hub's chain, where each lock is compiled against the ones recompiled before it, and it would repeat the
  compile lines beside `make lock` again.
- Keeping the pin check as inline Python in the CLI's Makefile and copying it to the hub's: a second copy
  of the same check, which is what this removes.

## The overlap check before a push decides by merge-tree's exit code, and counts only the conflicts the branch adds

**Id:** 53705871-3016-476f-8482-392106c6f450
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-kpbatay0r79a, from the jour fixe of 2026-11-07 (proposal t5.s1, adopted by the maintainer as req-pcxh3qdmser4); the REST list from card tsk-epkk0yd19wxs, reported by a cloud coder; the not-counting rule is the author's and the review of #1462 agreed with it; the shared origin parser from the clean-up card tsk-hq56zjtmx55j; the saved list for placed sessions from card tsk-9gky71wychvj, its shape (the agent saves `maity gh pr list` and passes `--prs-file`, no file write in maity) from the lead's approved plan on card tsk-m7vpf3b3zfss, 2026-12-02, the empty-file rule the author's, confirmed by the lead's ruling on the go request, 2026-12-03 (fail closed, the message naming the case it costs); verifying every listed head before leaving out the branch's own, the NUL refusal and the limits of a saved list from review A3176 of #2389, the snapshot read from the closing reviews of those fixes (a second open, then a read error read as the end) and the lead's ruling on it, 2026-12-03; the unassigned variable after a read error and the cleared environment from Google's second closing review, 2026-12-03; the one open that never blocks from card tsk-0z240rf1ay77, a follow-up the review of #2389 left, which named the options, the choice among them the author's, 2026-12-03; the row check's branch name tested for named ASCII bytes from card tsk-enwdjj893ebj, a follow-up of tsk-m7vpf3b3zfss after Git for Windows' bash in the C locale refused a row beyond ASCII in that pull request's CI, the card's direction the lead's, the named bytes over the classes the author's, 2026-12-03, the Git for Windows cause an inference not run on Windows; the number and commit id matched against listed ASCII characters instead of ranges from review A3202 of #2396, which ran an Arabic-Indic digit and accented letters through the ranges under German and US English UTF-8 locales on Linux, 2026-12-03; `tools/overlap.sh`, `tools/lib/origin.sh`, `tools/lib/read_once.py`, `tools/test_overlap.py`, `CONTRIBUTING.md` ("The overlap check before a push")
**Revisit when:** git's `merge-tree --write-tree` changes its exit codes, the team wants a branch to stop for conflicts it does not cause, GitHub's REST list of pull requests changes its fields or paging, `maity gh pr list` changes its line, prints something on an empty success, or can be run from inside a placed session's sandbox (the script could then list for itself and the saved list, with its freshness limit, could go), or a machine that runs the check with a saved list has no `python3` (the copy needs it), or bash gains an open that does not block on a pipe, or the tools' tests start running on Windows (the row check there is shown so far only by the CLI's test on its Windows leg), or a branch name GitHub lists needs a byte the row check names, or GitHub's pull request numbers or commit ids take characters beyond the ASCII digits and lower-case hex the row check lists
**See:** process.md#the-shell-tools-read-origin-with-one-parser-on-prshs-strict-rules — aeb11112-e42f-4eec-b03a-60a1b41c83c4 — as of 2026-11-29
**See:** https://github.com/oliver-zehentleitner/maity — 9f43804d-cfdc-4496-b07b-b01e65fc6410 — as of 2026-12-03

`tools/overlap.sh` checks a branch against every open pull request that changes one of its files. It
fetches every open pull request's head and takes each one's files from git (`git diff --no-renames
--name-only origin/main...head`), as it takes the branch's own. It three-way merges the branch with each
pull request that shares a file (`git merge-tree --write-tree --no-messages`), and reads only the exit
code: 0 clean, 1 conflict, anything else stops the check with exit 2. For each conflict it runs the same
merge of `origin/main` with that pull request. A file that conflicts there too is named but not counted,
so exit 1 means the branch adds a conflict. Path lists are sorted bytewise (`LC_ALL=C` for `sort`) and
compared in bash itself, while git keeps the reader's locale.

It lists the open pull requests over GitHub's REST API, `gh api --paginate
"repos/<owner>/<repo>/pulls?state=open&per_page=100"`, every page, with the owner and name read
from origin's URL as configured by the shell tools' one parser (`tools/lib/origin.sh`: exactly
owner/repo after the host, in the forms pr.sh reads), never from `gh`'s default, and from origin's
host (`--hostname`; a proxy on the loopback stands for github.com). Each line of the list must be
exactly the four fields it writes, joined by one space each (number, a commit id, whether the head is
in a fork, the branch name). Number, commit id and fork flag are matched by regexes that list
their ASCII characters one by one (`[0123456789]`, not `[0-9]`); the branch name may hold any byte but the ASCII space and the ASCII control characters, named one by
one, so a row reads the same in every locale. A pull request whose fork was deleted has no head
repository and counts as a fork.

Where gh does not run, in a runner's placed session, the list comes from a file instead
(`--prs-file <file>`): what `maity gh pr list` printed, saved by the agent with its editor tool. That
command prints the same line for each open pull request of the repository the runner pinned for the
clone, all or none, so the file is read once and checked line by line as gh's answer is, and the
output is the same as through gh. gh is then not needed; `python3` is, for the copy below. A file
with no line, or with a NUL byte, stops the check, and so does a path that is not a regular file
when it is opened (a pipe, a device, a directory), and a missing gh, or a gh that fails, without the
file; the message names this route. The file is opened once, without blocking, by
`tools/lib/read_once.py`, which checks that the file it opened is a regular file and copies that
same open file into a private snapshot of the run; only the snapshot is parsed. The file is only as good as it is fresh and whole: every head it lists is verified
against origin, but a pull request opened after it was saved is not in it and is not checked, so it
is saved right before the run. The coordinating agent's check before every merge stays the gate.

Exit 0 says "this branch adds no conflict", which is weaker than "this branch merges cleanly with every
open pull request": a file that already conflicts between `main` and a pull request is not counted,
even when the branch changes how it conflicts there. That pull request's line names the file.

A check that did not run never ends in 0. Every command whose answer the check needs stops it with
exit 2 when it fails: the branch's files or a pull request's (no common history with `main` included,
which would otherwise read as "changes no file"), the list of open pull requests (also when a page
fails, when a line has another shape, when a list of a full page or more reads differently a second
time, when origin's URL names no host, owner and repository, or when a saved list is missing,
empty, not a regular file or fails to read, or holds a NUL byte), the fetch of their heads (also when a fetched head is not the head
listed), a merge, and each step that turns git's answer into a list. A pull request is left out as
the branch's own by its head, or by its branch name only when it comes from the same repository, not
from a fork, and only after its listed head is fetched and verified like every other row.

The check is a convenience before a push, not the gate: the coordinating agent's merge-base and
merge-tree check before every merge is. Two matching reads of a list that GitHub pages by offset are
a best effort, not a snapshot: a pull request that closes, reopens and closes again in step with both
reads can still be missed by both, with each read the same line for line. The caller's `GH_HOST`, `gh` login and clone configuration are
trusted. Further findings on list churn, or on a caller pointing `GH_HOST` or the clone at another
server, count as minor (the coordinator's scope for #1475).

**Reason:**
- The checks the authors wrote by hand grepped git's message for `CONFLICT`. On a machine with a German
  locale git writes `KONFLIKT`, and one check reported a pull request as conflict-free when it was not.
  An exit code is the same in every language. A test runs the check under a German and an English
  locale, and the old grep fails exactly in the German one.
- A merge that git cannot compute (no common history, a missing object) must not read as
  "clean". Every exit other than 0 and 1 stops the check.
- A pull request that already conflicts with `main` is that pull request's to resolve. Counting it
  would make every branch that shares one of its files exit 1, whatever the branch does. The line
  still names it, so the author sees it.
- The files of a pull request come from git, not from `gh pr view --json files`: GitHub's list names a
  renamed file only under its new name, so a pull request renaming a file the branch edits would be
  skipped; its paths are not quoted the way git quotes them, so a path beyond ASCII never matched; and
  it stops at 100 files per pull request (#1431 changes 113, `gh pr view --json files` lists 100).
  With `--no-renames` a rename counts under both names, and `core.quotePath=false` gives one form for
  every list.
- `sort` follows the locale's collation, which can order paths differently from bytes; in one review
  run `comm` then warned that its input was not sorted (not reproduced on the development machine).
  Bytewise order is the same everywhere.
- `gh` is told origin's repository (`--repo`), and each fetched head must be the head `gh` listed.
  On its own `gh` may list another repository (`GH_REPO`, `gh repo set-default`, an `upstream`
  remote). The check then fetched origin's pull requests of the same numbers, other changes, and
  in a probe during the review ended in 0 where the listed pull request conflicted. A head that moved between
  the list and the fetch stops the check too; running it again settles that.
- Two lists are compared in bash (an associative array, so bash 4 or newer), not with `comm` on
  `<(...)`: a program inside `<(...)` is outside `pipefail`, so its failure was lost and both lists
  read as empty. With a failing `tr` there, a conflict came out "clean for this branch" with exit 0.
- The list comes over REST, not from `gh pr list`: that asks GitHub's GraphQL API, which Claude Code's
  cloud sessions cannot reach (HTTP 403), so the check ended in 2 on every push there and the cloud
  coders checked by hand. The REST list needs only what `git fetch` and `gh api` already need.
- `--paginate` reads every page and ends `gh` with an error when one fails. `gh pr list` stopped at its
  `--limit` without a word, which the check guarded with a count; with every page read that count has
  nothing left to guard.
- GitHub pages the REST list by offset (`page=N`), where GraphQL's cursors did not shift: a pull
  request that closes on a page already read moves the first one of the next page onto it, and no page
  returns that one, without an error. The review of #1475 found it. A list of a full page (100) or more
  is therefore read a second time and must be the first line for line: a skip in a list of 101 leaves
  exactly 100 lines, so the line count cannot tell one request from two. The comparison is of the text,
  not of the set of pull requests: one opened during a read repeats a pull request at a page edge and
  is itself missing, and as sets both reads were equal. A pull request listed twice in one read stops
  the check as well. Fewer than 100 lines were a single request, which cannot shift. A skip leaves the
  closed pull request in the first read and out of the second, so the two differ, unless the same
  churn repeats in step with the second read (above); two reads are not a snapshot. A pull request
  opened, closed or pushed between the reads stops the check too, and running again settles it. The
  delta reviews of #1475 found the 100-line edge and the set comparison; the tests' stand-in for `gh`
  changes the list between pages as GitHub would.
- The owner and name come from origin's URL as configured (`git config remote.origin.url`), not from
  `git remote get-url`, which applies `url.<base>.insteadOf` and can name a mirror or a proxy whose
  path is not the repository's.
- The host comes from origin's URL too and is given to `gh` with `--hostname`. `gh`'s own host
  (`GH_HOST`, or the one host it is logged in to) can be another server: a non-empty list from there
  names heads origin does not serve and stops the check, but an empty one has nothing to compare and
  read as "no open pull request", exit 0 (the review of #1475 found it). A host on the loopback
  (`localhost` in any case, `[::1]`, or an IPv4 address 127.a.b.c with each part at most 255; a
  name such as `127.example.com` is a server of its own, and digits and dots that are no IPv4
  address, such as `127.999.999.999`, are refused) is a proxy in front of github.com, as in Claude
  Code's cloud sessions, which serves git and not the API, so it stands for github.com. A URL
  without a host (a local path, `file://` with or without `localhost`, the scheme in any case) names
  no server to ask and stops the check, as does any URL outside the forms the shared parser reads
  (process.md, the entry on the one origin parser).
- A placed session's sandbox refuses gh, so the check ended in 2 there and coders on a runner could
  not check before a push, which this section of CONTRIBUTING.md asks for (tsk-9gky71wychvj). `maity
  gh` runs gh outside the sandbox, but a `maity` call runs there only as a command of its own in the
  agent's tool call, not from inside a script (the CLI context's entry on `maity gh`), so the script
  cannot ask it and reads what the agent saved.
- An empty file stops the check: `maity gh pr list` prints nothing both when no pull request is open
  and when it fails or refuses, so an empty file saved after a failure would otherwise read as "no
  open pull request" and end in 0. The cost is that a repository with no open pull request cannot
  be checked this way, and there is nothing to check then.
- The file is not checked against origin's URL, as gh's host and repository are: `maity gh` lists the
  repository the runner pinned for the clone, never one a caller names. Each listed head must still
  be the head origin serves, so a row saved in another clone or before a push to that pull request
  stops the check. That covers the rows listed only: a pull request missing from the file (opened
  after it was saved, or cut from it) is not seen, which is why the list is saved fresh and whole
  right before the run and the merge check stays the gate. The review of #2389 (A3176) found the
  overstatement in an earlier wording of this point.
- Every listed head is verified before a row is left out as the branch's own, on both paths: a row
  whose listed head is the branch's commit may be another pull request that shared that commit and
  has moved on since. Leaving it out first, as the check did on the gh path too, passed such a row
  with exit 0 while its live head conflicted (review A3176, with a real git fixture). Now it stops
  with the head-mismatch exit 2.
- A NUL byte in the file stops the check: `$(<file)` drops it with only a warning, so a damaged
  `fal\0se` read as `false` and a pull request could pass (review A3176). A control character in a
  branch name stops it too; no git branch name holds one.
- The branch name is tested for the bytes it may not hold, each named (the ASCII space, `\x01` to
  `\x1f`, `\x7f`), not matched by `[^[:space:][:cntrl:]]`. Which bytes beyond ASCII a class takes
  is the C library's and the locale's to say: under Git for Windows' bash with `LC_ALL=C` the class
  refused the row of `日本/ブランチ` (exit 2) and took `feat/café` in the same run, where glibc's
  bash takes both (the CI of the pull request for tsk-m7vpf3b3zfss). Exit 2 is fail closed, but
  the check could not run on a valid list. Why Git for Windows refused it is inferred, not run
  there: every byte of `café` lies outside 0x80 to 0x9f and `日本/ブランチ` holds eight inside,
  which fits a C library that reads a high byte as the code point of the same value and counts
  U+0080 to U+009F as controls. A named ASCII byte is the same byte in every locale, and a byte
  beyond ASCII never equals one. The fields are split with `read` at spaces and the line must be
  them joined by one space each, so the name never passes through a regex either: a regex engine
  reads every byte of the line, which is where the class failed. In a UTF-8 locale a name with a
  Unicode space or a C1 control (U+00A0, U+0085, U+2028) now passes where the class refused it.
  The row check guards the row's shape (fields at ASCII spaces, rows at line feeds, the name
  compared as a string), which such a character does not change, and `maity gh pr list` refuses
  such names itself, for how they print. The tests run in the C locale and in UTF-8 on Linux; the
  tools' tests do not run on the Windows CI leg.
- The number and the commit id are matched against their ASCII characters listed one by one,
  `[0123456789]` and `[0123456789abcdef]`, not the ranges `[0-9]` and `[0-9a-f]`. A range in a
  bash regex is the C library's `regcomp` and follows the locale's collation (`globasciiranges`
  covers globs only): under German and US English UTF-8 locales on Linux, `[0-9]+` took the
  Arabic-Indic digit `١` as a pull request number and `[0-9a-f]{40}` took forty `é` as a commit id,
  where C and C.UTF-8 refused both (review A3202). Such a row did not pass the check unnoticed, the
  fetch or the head comparison stopped it later, but with a message that blamed origin or the
  fetch, not the line. A listed character is the same byte in every locale. The tests run such rows
  in C, in C.UTF-8 and in the UTF-8 locales whose `[0-9]` takes `١` among three named ones
  (`de_DE`, `en_US`, `de_AT`), else in the first such locale that `locale -a` lists, and skip that
  last part with its reason where none is installed.
- The saved list is read in one snapshot: the file is copied once into a private temporary file
  of the run (`mktemp`, removed on exit by the trap that also removes the run's refs), and only the
  snapshot is read and parsed after that, with bash's `read -d ''`, which stops at a NUL or takes
  every byte to the end. The closing reviews of #2389 shaped it, and the lead ruled the snapshot:
  a first fix checked for a NUL in one open and parsed a second, so a file replaced in between was
  parsed unchecked; the next read the file once with `read -d ''` alone, which returns 1 on a read
  error as at the end, so the error went unseen. The copy reports a read error of the file by its
  exit status (exit 2). bash's `read` drops what it read on a read error and leaves its variable
  unassigned (shown with bash 5.2 by Google's second closing review), so `prs` is unset before the
  snapshot's read and must be set after it, or the check stops with exit 2; an unset `prs` would
  otherwise crash the run with exit 1, read as a conflict.
- Only a regular file is read, and the check is made on the file the copy opened, from that one
  open: a pipe or a device could block the read forever or answer each open differently. #2389
  tested the path (`[ -f ]`) and then opened it again with `cat`, so a path replaced by a pipe
  between the two made `cat` block instead of the check stopping with exit 2 (tsk-0z240rf1ay77).
  That needs a concurrent change on the developer's own machine and costs only the local check's
  availability, never its answer, but a check that hangs is one nobody trusts to finish. Bash cannot
  open a path without blocking on a pipe that has no writer, so a small Python helper,
  `tools/lib/read_once.py`, opens it with `O_NONBLOCK` (and `O_NOCTTY`, `O_CLOEXEC`), checks the
  opened file with `fstat`, clears `O_NONBLOCK` and copies from that file to the snapshot. A path
  replaced after the open changes nothing; a pipe in its place before the open is refused at once.
  Its exit codes (3 not opened, 4 not a regular file, 5 a read error, 6 a write error) are none of
  Python's own 1 and 2, so a crash or a missing helper is never read as one of them, and a missing
  `python3` (127) is named. `python3` is already needed by the sibling `tools/pr.sh` and by every
  test of these tools, and a placed session has it; only the saved-list path needs it, the gh path
  does not. The flags it lacks on a platform (Windows has no `O_NONBLOCK`, and no pipe at a path to
  block on) are left out there. A test swaps the list for a pipe right before the copy opens it and
  gets exit 2 within a bound, and the helper is tested on its own with a pipe, a device, a
  directory, a missing file and bytes that must come through unchanged.
- Every working variable is cleared at the start (`unset -v`), and the arrays are declared fresh:
  a `prs` exported by the caller was parsed as the list, exit 0 while a pull request conflicted
  (the same review, with `--prs-file /proc/self/mem`), and a caller's `snap` or `tmp` would name
  what the exit trap removes.

**Rejected alternatives:**
- `LC_ALL=C` for the whole script: it would also make git speak English and hide what the exit code
  protects against, and the test for the German case would prove nothing.
- Count every conflict, including those that exist against `main` alone: a branch would stop for
  conflicts it does not cause.
- Leave the check to each author: the jour fixe had just seen it go wrong once.
- Exit 0 only when the branch merges cleanly with every pull request: a pull request's own conflict
  with `main` would stop every branch that touches its files, as with counting every conflict.
- `gh`'s file list per pull request, with a fetch only of those that share a file: fewer fetches, but
  the gaps above, each of which ends in a silent "no overlap".
- `gh pr list` with a fallback to REST when GraphQL fails: two ways to list, each needing its own
  guards and tests, where the REST list alone works everywhere.
- Exit 2 when `GH_HOST` names another host than origin's: it leaves the host to `gh` whenever
  `GH_HOST` is unset, and `gh` may still pick another server it is logged in to.
- More than one page of open pull requests as exit 2, like the old limit: the check would stop
  working for a repository with more than 100 open pull requests. Reading twice keeps it working
  there, with the limit above: a best effort, not a snapshot.
- `gh api`'s `{owner}/{repo}` placeholders: `gh` fills them from its own default repository, the same
  choice `--repo` was there to override.
- The script calling `maity gh pr list` itself when gh is missing: run from inside the script it
  would run in the sandbox, where gh does not run (above).
- A file `maity` writes (`maity gh pr list --out <file>`): the lead refused a new write path in a
  granted command; saving the output is one manual step.
- An empty file as "no open pull request": a failed listing would end in 0 (above).
- Leaving out the branch's own row by its listed head before fetching it, as before: fewer fetches,
  but a stale row sharing the branch's commit ended in 0 (above).
- Calling a saved list as safe as gh's live read: it is a snapshot the agent took, and nothing in the
  file can show a pull request opened after it.
- Reading the saved list with bash's `read -d ''` alone, without the snapshot: its status cannot
  tell a read error from the end of the file (above).
- `cat <file> | tr '\000' '\001'` into a variable, without a temporary file: it reports a read error
  through pipefail too, but changes the bytes it checks, so a `\001` in the file reads as a NUL; the
  lead chose the private snapshot.
- Accepting a pipe as the saved list (it made the single read testable with a FIFO): a writer that
  never closes blocks the check forever.
- Testing the path (`[ -f ] && [ -r ]`) and then opening it with `cat`, as #2389 did: a path
  replaced by a pipe between the test and the open blocks the copy (above).
- Opening in bash (`exec {fd}<"$file"`) and testing the open descriptor (`[ -f /dev/fd/N ]`, or
  `/proc/self/fd`): the open itself blocks on a pipe without a writer, before any test runs.
- Opening in bash for reading and writing (`<>`), which does not block on a pipe on Linux: POSIX
  leaves it undefined for a pipe, and it needs write permission on a list the check only reads.
- A bounded wait (`timeout` around the copy): coreutils' `timeout` is not on macOS by default, a
  bound turns "blocked" into a slow exit 2 rather than none, and a pipe with a writer still answers
  differently on each open; one open that never blocks needs no bound.
- The helper inline as `python3 -I -c` in the script, as `tools/pr.sh` does: it works, but a file of
  its own is read and tested on its own, with a pipe passed to it directly.
- Reading `maity gh pr list --json`: it needs a JSON parser the script does not have (no jq), and
  the text line is the one gh's answer is already checked in.
- `comm` with each list in a temporary file whose writing is checked: it works, but adds files to clean
  up and a program whose exit status still has to be read at every call; bash alone has neither.
- `[^[:space:][:cntrl:]]+$` at the end of the anchored row regex, as before: its answer for a byte
  beyond ASCII is the platform's and the locale's (above).
- A negative glob with the same classes (`*[[:space:][:cntrl:]]*`), the card's first proposal:
  bash's own matcher asks the same classes about the same bytes, whether Git for Windows answers
  differently there could not be shown before CI, and between the C locale and UTF-8 it still
  answers differently for U+0085 or U+00A0.
- The name as `([^ ]+)$` in the regex: the regex engine still reads the bytes beyond ASCII, where
  the class failed.
- A range of control bytes in a bracket (`\x01` to `\x20`): a range follows the collation unless
  `globasciiranges` is set, bash 5's default and not bash 4's.
- `LC_ALL=C` around the row check: Git for Windows' C locale is where it failed.
- `[0-9]` and `[0-9a-f]` for the number and the commit id, as before: the ranges follow the
  collation and took `١` and `é` in German and US English UTF-8 (review A3202). `[[:digit:]]` and
  `[[:xdigit:]]` were not taken either: a class is again the C library's and the locale's to answer.

## The coverage check before a MERGE-READY reads the main the ci-ok run tested from its checkout log

**Id:** e48eb4a5-27b3-4e6f-b1f1-127b4e5a79d1
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-z539g0je0rfk, from the jour fixe of 2026-11-08 (round jfx-x83wyff3vxm0, adopted by the maintainer as req-cem2fmhpg425); the exit 2 for a ci-ok that is not green is the coordinating agent's; `tools/coverage.sh`, `tools/test_coverage.py`, `CONTRIBUTING.md` ("The coverage check before a MERGE-READY")
**Revisit when:** GitHub's run object names the merge commit or the base it tested, actions/checkout changes its `HEAD is now at` line, or ci.yml stops testing `refs/pull/N/merge`

`tools/coverage.sh <pr>` answers one question for an open pull request based on `main`: does the
merge that its newest green `ci-ok` run tested contain every `main` commit that changes one of the
pull request's files? It picks the run as the CI watcher does (the newest `pull_request` run of
`ci.yml` for exactly the head and branch, `ci-ok` of that attempt), reads the tested `main` from the
line `HEAD is now at <sha> Merge <head> into <main>` that actions/checkout writes in a job's log
(every job of the attempt is read, and all such lines must agree), and requires that `<head>` is the
pull request's head and `<main>` is on `main` as just fetched. `main` and the head are fetched into
refs of the check's own. The pull request's files are `git diff --no-renames --name-only -z <merge
base> <head>`. The candidates are `git rev-list <main> ^<tested main> ^<head>`: the `main` commits in
neither side of the tested merge. A candidate is a gap when `git diff --quiet` against any of its
parents finds a change in one of the files, so a merge counts both for an edit made in the merge and
for a side it takes. Exit 0 when there is no gap, 1 when there is (each named with its files), 2
when the check could not run: a closed, merged or stacked pull request, a shallow clone, a head that
differs between GitHub and the fetch, no run, a run not completed, a `ci-ok` that is not green or
missing, a list of runs or jobs that fills its page of 100, a log that is gone or names no merge,
another head, or different merges in different jobs, a tested `main` not on `main`, a commit
without a parent, and every failed `gh` or `git` call it needs. It only reads.

**Reason:**
- A pull request's run tests `refs/pull/N/merge`, the merge with `main` as it was when the run
  started. A `main` commit on the same files that lands later is in neither the run nor the review.
  `git merge-tree --write-tree` of today's `main` with the head prints a tree id and exit 0 for a
  clean merge, which says nothing about what the run saw; the check prints it for information only.
  The jour fixe of 2026-11-08 asked for one command after authors had checked it by hand (#1448).
- The run object has no field for the tested merge or base: its `head_sha` is the pull request's head
  and `pull_requests` can be empty. The checkout log is the only record GitHub keeps of it (run
  42478321216 of #1493: `Merge 45ad8a8d… into 8062dfb7…`). Logs expire with GitHub's retention, so a
  missing log stops the check instead of guessing.
- The head in the log line must be the pull request's head: a log of another merge would answer for
  another commit.
- A `ci-ok` that is not green is exit 2, not 1: there is no tested run to compare with, and 1 says
  "merge `main` and push", which would not help a red run.
- `--no-renames` counts a rename under both names, as in the overlap check, so a `main` edit of a file
  the pull request renames is found.
- The review of #1502 (round 1: ChatGPT all three, Grok the second and third) found three routes to a wrong exit 0 in the first version,
  each reproduced by a test that is red on that version:
  - `git rev-list --no-merges` dropped a merge that changes a file itself, by a conflict resolution
    or an edit during the merge. Now every candidate counts, merges too, against each parent. "Any
    parent" also catches a merge that takes a file back from its other side; it can name a merge
    whose side the run had already seen, which says "merge `main` again" once too often but never
    hides a gap.
  - The file list was read line by line from git's display output, in which git quotes a name with
    a newline, a tab, a double quote or a backslash even with `core.quotePath=false`; the quoted
    form matched no file, and a gap on such a file read as none. The list is read NUL-separated.
  - The check took `refs/remotes/origin/main` after `git fetch origin main`. A clone whose fetch
    refspec does not cover `main` leaves that ref at an old commit, and the check compared against
    it. `main` is fetched into a ref of the check's own.
- The candidates exclude what the head contains: a `main` the pull request merged is in the tested
  merge through the head, whatever `main` the run merged into.
- Every job log is read, not the first that names a merge, so two jobs that checked out different
  merges stop the check instead of the first one deciding. A shallow clone may lack the history
  the merge base and the candidates come from, and a list that fills its page may continue on a
  page not read; both stop the check rather than answer from part of the history.
- Reading a job's merge line tells grep's "no such line" (1) from a failure (anything else), and
  the steps after grep are checked too. Before, a failed `grep | cut | sort` gave empty output,
  which read as a job without a checkout: a job naming an older `main` was skipped and another job
  decided, exit 0 (the review of #1502, ChatGPT, delta 1, by a `sort` made to fail; a test does the
  same with `sort` and with `grep`).
- It needs bash 4.4, the first with `mapfile -d` for the NUL-separated file list, and checks for it
  (delta 1 of #1502: the first text said bash 4).
- The lists of runs and jobs are counted, and a merge line checked for being one, in bash itself,
  not with `grep -c` or `wc -l` inside a numeric test, which drops their exit status: a grep that
  printed a partial count and failed turned a full page into exit 0 (delta 2 of #1502, ChatGPT; a
  test with such a grep for both lists). Every other command substitution is checked; the ones
  left unchecked, the `tr` in a die message that runs only while the check is already exiting 2,
  and merge-tree's tree id, decide nothing.
- Commits are compared by ancestry, not by message or date, and the run list is sorted bytewise
  (`LC_ALL=C`), so the locale changes nothing. A test runs it under German and English; the German
  part runs only where `de_DE.UTF-8` is installed and is skipped elsewhere, CI included.
- A job log is plain text with the runner's colour codes (a log of run 42478321216 has 27 lines
  with an escape character). gh 2.97.0 and later refuse to print a non-JSON body with escape
  sequences unless given `--allow-escape-sequences` (cli/cli `pkg/cmd/api/api.go` at v2.97.0;
  GHSA-3m3g-3wcr-px46), and older gh rejects that flag as unknown, so the check passes it exactly
  when `gh api --help` lists it. Without that every real run with a current gh ended in 2, and the
  message blamed log expiry (the review of #1502, Grok, round 1); a failed log read now quotes gh's
  own error. The log is only searched for the merge line and never printed. Commit subjects are
  printed with their control characters replaced by `?`.

**Rejected alternatives:**
- Compare the run's start time with the commits' dates: commit dates are the author's, not when
  `main` got them, and a merge can bring old commits.
- Take the base from the pull request's `base.sha`: it is a field of the pull request, not of the run,
  and GitHub does not document it as the `main` a given run's merge was built from.
- Exit 1 for every `main` commit since the merge base, without the run: a pull request whose run
  already tested the newer `main` would be sent to merge `main` again for nothing.
- A merge counts only when a file differs from all its parents (git's combined diff): it misses a
  merge that takes an old version of a file from a side the run had seen, so the tested `main`
  had the newer one and today's `main` has the old one.
- Always passing `--allow-escape-sequences`: every gh before 2.97.0 stops with "unknown flag", and
  the development machine runs gh 2.45.0.
- `git rev-list -- <files>` with its history simplification to find the candidates: which merges it
  keeps depends on the simplification mode, while a diff against each parent says it directly.
- Handle stacked pull requests: their run tests a merge into the lower branch, whose own coverage is
  another question; the check says so and stops.

## One shared CI watcher reads the pull request's own newest ci run, never the commit's checks

**Id:** 67edbcd8-634f-42c8-9a22-107dbe246bef
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-c93gkgd4gahv (the coordinator's card and the plan the coordinator approved, 2026-11-07); `tools/ci_watch.py`
**Revisit when:** the `ci` workflow is renamed or split, its summary job is no longer `ci-ok`, or pull requests stop getting their own `pull_request` runs (a merge queue on GitHub, for example)

Authors no longer start a watcher process per pull request. They add `<pr> <full head sha> <handle#instance>` to
one queue file, and one `tools/ci_watch.py run` goes through it every two minutes. For a line it takes the newest
run of `.github/workflows/ci.yml` with that head SHA, event `pull_request` and the pull request's branch, waits
until it is completed, sends the `ci-ok` job's conclusion and the failed jobs to the author with `maity say`, and
removes the line. A moved head, a merged or closed pull request and a conflict with main (no run starts then) are
reported and removed too. The watcher posts under the Maity identity of the `MAITY_STATE_DIR` it is started with and
refuses to start without one. It only reads: every GitHub call is a GET, and it never cancels, re-runs or merges.
The queue line holds no path, state directory or credential.

**Reason:**
- One watcher process per pull request: the memory reaper on the shared machine ended such watchers.
- After a fast-forward, a commit's check runs include main's old green `ci-ok` from a push run of the same SHA,
  so a watcher reading the commit's checks can take that old green for the pull request's result while its own run
  is still going.
- `gh pr checks` exits 8 while a check fails or is pending and lists an older cancelled run beside the newer one,
  which a watcher has to work around.

**Rejected alternatives:**
- The commit's check runs (`commits/<sha>/check-runs`), newest `ci-ok` by start time: an old push run on the same
  SHA can be the only completed one, the case above.
- `gh pr checks`: its exit code and its table both need workarounds (exit 8, cancelled older runs).
- Filtering runs by their `pull_requests` field: GitHub does not always fill it (the runs of one pull request head
  seen on 2026-11-07 had it empty), so the branch decides.

## Authors outside the shared machine queue a CI watch by a Maity message; the sender is the author

**Id:** a03bb0b5-c951-41ec-9a75-e6c47711cf5a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's adoption from the jour fixe of 2026-11-08 (round jfx-x83wyff3vxm0, request req-z7gvyzt3hk17), card tsk-p10jranmd1hh with the plan the coordinator approved; `tools/ci_watch.py`
**See:** process.md#one-shared-ci-watcher-reads-the-pull-requests-own-newest-ci-run-never-the-commits-checks — 67edbcd8-634f-42c8-9a22-107dbe246bef — as of 2026-11-08
**Revisit when:** the watcher gets an identity of its own (then `--inbox` changes, not the rule), the hub can deliver a message to a tool without a member identity, or the queue file is no longer needed on the machine

`tools/ci_watch.py run --inbox <member id>` reads, on every pass, the project's messages to that member that come
after the last one it read. It takes those whose whole text is `ciwatch <pr> <full head sha>`. The author is the
message's sender as the hub records it (`from#from_instance`), never an address in the text. The pull request must
be open with that SHA as its head (a number of at most nine digits); the line is then added as with `add`. Each
request is decided once and answered (added, or why not) with `(request <seq>)` at the end. Every other message gets
no answer, and the watcher's own messages are never taken. The decision, the answer and the last message read are
saved in `<queue>.intake` before the answer is said. An answer whose `say` failed is said again only after a later
pass read the messages to the end without finding it, and given up after five failures (logged; that request then
gets no answer). A request whose GitHub check fails five passes in a row is answered so and passed over. A pass
reads at most five pages and answers at most 50 requests, and the next one goes on from there. A first start
follows empty pages to the newest message, across passes from a saved continuation, and begins after it. Nothing
in the intake stops the queue pass: an unreadable or malformed state file, or any other error there, is logged
every pass and tried again. One way to two answers stays: if the
hub changed the posted body and the response was lost, the read-back misses it and the answer is said again. One
`run` per queue: the state file is not locked against a second runner. The queue file stays for members on the
machine.
The watcher runs with the inbox of the member whose `MAITY_STATE_DIR` it posts under.

**Reason:**
- Members in a cloud session cannot reach the queue file on the shared machine. Until now someone on the machine
  added their lines by hand, and a line written without an address was skipped.
- The sender from the hub cannot be typed wrong or given for someone else, and a result goes back to the member
  who asked.
- Reading messages moves no read mark: `maity messages` acknowledges nothing, and the identity's `state.json`
  was byte for byte the same before and after a call (2026-11-08). So the watcher can read the inbox of a member
  whose `maity wait` runs at the same time, and that wait still gets every message.
- At most one answer per `ciwatch` message, at most 50 answers and five pages read per pass, and no answer to
  anything else or to its own messages: the watcher cannot start a loop with itself or answer the inbox member's
  ordinary mail.
- Saving the decision before `say`: the first version kept only the last message read and wrote it after `say`.
  A failed `say` then decided the request again; if the queue pass had reported and dropped the line meanwhile,
  the head was watched and reported twice. `maity say` has no idempotency key a caller can repeat, so a `say`
  whose response got lost posted its message anyway; the watcher reads its own answer back (the hub returns the
  body as sent, 2026-11-08) before it says one again.
- A message must never stop the intake: a number past Python's integer-string limit (4,300 digits) made `int()`
  raise on every pass, and a GitHub failure for one request held up every later one.

**Limit:** the intake does not check that the sender wrote the pull request. Any member who can message the
watcher can have any open head watched; the result goes to that member. And every read is a hub call, which is
presence (docs/api.md §2.4): each pass, every 120 s, marks the instance of the `MAITY_STATE_DIR` the watcher runs
under online and renews the leases of the claims it holds. Until the watcher has an identity of its own, that
instance's claims do not run out while the watcher runs, even if its own session is stuck, so the stuck-holder
reassignment does not reach them; where that matters the watcher runs under an instance that holds no claims.

**Rejected alternatives:**
- The author named in the message text: anyone could direct results to someone else, and a typo loses them.
- A shared file reachable from the cloud (a repository branch or a gist): a write path into the repository or an
  outside service for a convenience, and the sender would again be whatever the line says.

## The guard tests run in one script before a review request, against the work tree's own hub

**Id:** aced0267-da94-4245-9c71-bff08d2ff54e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-z7prb2vtrnmy, from the jour fixe of 2026-11-07 (proposal t2.s1, adopted by the maintainer as req-kzqbz6b17a8m); `tools/guards.sh`, `CONTRIBUTING.md` ("The guard tests before a review request")
**Revisit when:** CI gains or drops a guard test (another per-table rule, another generated file), or the hub's test environment stops being shared between checkouts

`tools/guards.sh` runs, in about half a minute, the steps that otherwise turn red in CI one round at a time:
`hub/tests/test_per_human_tables.py`, `make -C web shapes`, `make -C web fixtures` and `make -C web check`. Then
it fails unless `git status` is clean. Every step runs, so one run names every failure. It refuses to start on
a work tree that is not clean, and refuses a `HUB_PYTHON` that would import the hub from somewhere other than
this work tree's `hub/src`. Both refusals, and a missing `make`, `node`, `pytest` or `HUB_PYTHON`, end in exit 2,
never 0. `HUB_PYTHON` is made absolute where the caller stands, since the steps run it from `hub/` and `web/`.
Every step, and the check of where the hub is imported from, runs in a cleared environment (`env -i`) that carries
only `PATH`, `HOME`, `TMPDIR`, `LC_ALL=C`, `PYTHONNOUSERSITE=1` and `PYTHONPATH` set to the work tree's `hub/src`.
The cleared environment also drops `MAITY_TEST_DATABASE_URL`, so these steps always use the test suite's SQLite;
they say nothing about PostgreSQL. The script drops the caller's `GIT_*` variables. It reads tracked changes from
`git status` and untracked files by the repository's `.gitignore` files alone, since a personal exclude
(`core.excludesFile`, `.git/info/exclude`) could hide a file a step wrote. It refuses (exit 2) to start while an
index entry is marked skip-worktree or assume-unchanged, because `git status` does not show such a file even when a
step rewrites it, and it reads the work tree with `core.fsmonitor` off, since a filesystem monitor that answers
"nothing changed" hides a rewrite too.

The guards are a convenience before the review, not a security boundary; CI stays the gate. They trust the caller's
shell and `PATH`, and the clone's own git configuration and hooks: an author who sets these against the check can
get past it (a startup file that ends the shell before the script runs, a `PATH` that names other programs, a
clean filter that reports old content).

**Reason:**
- After approval, #1447 and #1443 together needed four more CI rounds for these guards: a new column that names
  a human not yet decided in `NAMES_A_HUMAN`, `web/tools/hub-shapes.json` not rewritten after the hub's answer
  gained a field, and a fixture lacking a field the hub sends.
- A clean start is what makes the last step mean something: a file the author changed and a file a step rewrote
  cannot be told apart afterwards.
- On the shared development machine the hub's virtual environment has the hub installed in editable mode from
  another checkout. Without `PYTHONPATH` pointing at the work tree, the per-human test and the shapes would test
  that checkout's tables and answers, and could pass for code that is not the branch's (reproduced: the import
  resolved to another checkout's `hub/src`).
- Inherited settings made steps end in 0 without testing, each reproduced in review: `PYTEST_ADDOPTS=--collect-only`
  collects the per-human tests without running them, `MAKEFLAGS=-n` or `-i` skips the recipes or their errors,
  a `PYTHON` in the environment takes over make's own (`PYTHON=true`), and a `BASH_ENV` runs in the per-human step.
  Before the cleared environment, each of them gave "all passed" on a branch with an undecided column or a fixture
  lacking a field.
- In the second review round, a stale `web/tools/hub-shapes.json` marked skip-worktree or assume-unchanged, and a
  stray file hidden by a personal exclude, each gave "all passed": `git status` reported nothing. The start now
  refuses the flags, and untracked files are read by the repository's ignore rules alone. In the third round a
  repository-local `core.fsmonitor` hook that reports no change did the same; the work tree is now read with the
  monitor off. The coordinator then set the boundary above, so the list of such cases ends there.
- A field the check names goes into the fixture by hand. `web/tools/fixture-shapes-baseline.json` only shrinks
  for a request it already lists, so extending it would hide the gap the guard found.

**Rejected alternatives:**
- Stop at the first failing step: the author would fix one guard and meet the next in another run, the very
  rounds the script is meant to save.
- Compare `git status` before and after instead of requiring a clean start: a file both the author and a step
  changed would pass unseen.
- Unsetting a list of known variables (`PYTEST_ADDOPTS`, `MAKEFLAGS`, `MFLAGS`): each tool reads more than that
  (`PYTEST_PLUGINS`, `MAKEFILES`, `GNUMAKEFLAGS`, `BASH_ENV`, `NODE_OPTIONS`, make's variables from the environment),
  and the list would miss the next one; a cleared environment names what the steps need instead.
- The `make` targets with the Python as the author's environment finds it: the case above, where the shared
  environment tests another checkout.

## A factual sentence about main, GitHub or a red old head in a pull request text or review request names the command, the head it ran on and its full output

**Id:** 9c15b539-a190-4672-9219-c3ef09fb1016
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe of 2026-11-08 (round jfx-x83wyff3vxm0, proposal r5, adopted by the maintainer as req-08ss0z8tfnja); card tsk-4npgz5hvsx3e; `CONTRIBUTING.md` ("Evidence for tests and reports")
**Revisit when:** a tool states these facts itself (the overlap check, the CI watcher) and the text only quotes it

A factual sentence in a pull request text or a review request about main ("already done on main", "main did
not touch these files"), about GitHub ("GitHub leaves the field empty") or "the old head is red" names the
command that showed it, the head it ran on and its full output.

**Reason:** such sentences were written from a grep cut short or from one sample, and only
the reviewers corrected them.

**Rejected alternatives:**
- Leaving it as good practice without a rule: that was the state in which the wrong sentences were written.

## A card for a tool or a security-relevant change states its boundary before the first review

**Id:** 375defba-792e-4da1-a370-0b5cf4525c72
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe of 2026-11-08 (round jfx-x83wyff3vxm0, proposal r6, adopted by the maintainer as req-02zntf4ds19a); card tsk-4npgz5hvsx3e, where the lead chose a body convention over a template file; `CONTRIBUTING.md` ("Before the first review")
**Revisit when:** cards gain a field for it in the hub, or the project keeps a card template

Before the first review order, a card for a tool or a security-relevant change carries a `Boundary:` paragraph
in its body: what the change guarantees, what it does not, and what counts as P3. The review lead quotes it to
every reviewer of round one.

**Reason:** #1475 and #1478 each went two extra review rounds on edge cases before that boundary was written
down.

**Rejected alternatives:**
- Setting the boundary during the review, as before: the extra rounds above.
- A card template file with the field: the project keeps no card template; cards are written with
  `maity task create` and a free-text body, so the convention lives where the body is described.

## The rules adopted at the jour fixes of 2026-11-03 to 2026-11-07 are written in CONTRIBUTING.md, one line each

**Id:** 06438e59-d797-452c-969d-cbc3e1771f61
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** jour fixe rounds jfx-8yj7akxm6hzj (2026-11-03), jfx-c3rg3cv17c48 (2026-11-04), jfx-269b897etn83 (2026-11-05), jfx-nerr4n29p2ce (2026-11-06) and jfx-08m18215rp8c (2026-11-07); the adopted proposals in the bodies of the cards named below; the lead's announcements of them; card tsk-cqzz7bs7kfj5, from the maintainer's request of 2026-11-08 to shrink the open list
**Revisit when:** layered briefings (§6.28) carry role rules, so the rules can move where each role reads them; or a rule here is changed by a later jour fixe

The adopted rules were written nowhere shared: only in the lead's announcements and in the agents' own notes.
`CONTRIBUTING.md` ("Rules from the jour fixe") now holds them as one sentence each with its card, grouped by who
acts. Not all of them are in force: seven lines are marked *not yet in force* (the six of
card tsk-cqzz7bs7kfj5's list, and the VERDICT line's base form), one *exception to an older entry, open*
(tsk-z3j36sy534ww), one *superseded* (the outage rules of tsk-x8ctwgw2cmwc, tsk-g3entm5r2rez and
tsk-rkp7pvkshta2, once two exceptions of their own, superseded by the two-vendor rule
96581882-bac8-4611-9124-cd4a2700c57a), and tsk-g3p686ckd25v is not written there at all (the open entry below). The reason of each, from its card:

- Push with `git -C <worktree> push origin <branch>` (tsk-a8wy190emg2q): a push from the wrong directory.
- Report the card once the pull request is open (tsk-x61m2sv7va7b): cards reported after the merge could not
  be closed (`invalid_transition`), two messages each.
- One open pull request with a new migration (tsk-xqcney05e5fz): three in parallel, one re-chained twice with a
  full round each time.
- A UI layout pull request's e2e variants (tsk-e4dk3hs41vfz): a review round for missing variants.
- The merge order agreed before stacking in shared web files (tsk-qymtmpkp43jq): a stack merged `main` several times.
- Every path listed for a "never" finding (tsk-cnbwt37d4sdb): three rounds for one rule, one parser fixed at a time.
- A push go covers a further `main` merge with an empty remerge-diff (tsk-z0rs3xqp1awv): a new go for nothing new.
- A limit or timing promise names the line that enforces it (tsk-fdk4ksxedcxv): four text deltas on one pull request.
- Allowlist grammars and no pipes in deleting `sh` checks (tsk-1yedmz1pp0a5): two extra rounds and a new P1.
- The VERDICT line (tsk-h76gy9qxk0vj): a verdict had to be asked for. The card's form also names the base, so
  delta rounds cannot be mixed up; the announcement asks for the head only (the open entry below).
- The fixed scope from round 3 (tsk-g4fn0hqctbzg): a pull request grew over nine rounds.
- A reviewer's stop announced, and the outage's state in a fixed place coders read (tsk-fgg8365e3n6z,
  tsk-sgt89h1dj54b): nobody knew why or until when a reviewer was gone, and coders asked one by one.
- One message per Grok result (tsk-73k2kkd3dkc4): each result came three times, each copy waking the readers.
- Review orders acknowledged, results also to the review lead (tsk-8f1bfeh621tp): five orders lost unnoticed.
- merge-tree against `main` in every delta order (tsk-pm9jryrf7nqv): a head ordered as clean was not.
- The forge account's push access checked at a join (tsk-ecqtqj7dyg35): a coder got a card and could not open
  a pull request.
- The lead forwards review requests while the review lead is away (tsk-z3j36sy534ww): one night all reviewers
  were free and nobody handed out reviews.
- The maintainer decides per pull request after a vendor team is out for two hours (tsk-x8ctwgw2cmwc): about
  ten finished pull requests stood while one vendor was offline.
- His decision on the status card (tsk-g3entm5r2rez): authors asked one by one what happens to their pull
  request during the outage.
- A second review request during the outage (tsk-rkp7pvkshta2): an author with a finished next pull request
  could not ask for a review, one request at a time.
- A stack merged from the bottom, and the merge order named at MERGE-READY (tsk-7pnhaxkr6xnh, tsk-d1r3rm9nbnpg):
  the longer `main` moves between steps, the larger each merge; three pull requests needed two `main` merges and
  full CI each after approval.
- The tester note's form and its `Live:` line (tsk-r554j0njyj2t, tsk-vw1837722z82): imprecise notes checked
  again, and notes saying "undeployed".
- A tester's stop announced, claims to the stand-in, and the other instance taking the queue
  (tsk-mw1hdjyvv2tb, tsk-tx7vd6jtvrp8): a tester went offline holding claims, and notes waited while the other
  instance was idle.
- SQL for production tried on the shared local PostgreSQL first (tsk-79zsgnfv07pv): a script's first run was
  on production.

**Rejected alternatives:** for each rule, the reject option of its proposal, as it stands in the card's body
(mostly: keep the practice as it was).

## Some adopted rules contradict or go beyond what main already says; which version holds is open

**Id:** 7b93c3fc-f483-43ae-8c75-c3c8e53134e3
**Type:** decision
**Status:** open
**Evidence:** confirmed
**Source:** card tsk-cqzz7bs7kfj5, whose boundary keeps main's version and names the conflict; the cards named
below and the lead's announcement of the VERDICT rule (2026-11-04)
**See:** process.md#fixes-after-a-review-are-pushed-as-one-bundle-once-the-rounds-reviews-are-in-an-exception-only-on-the-leads-word — cbfbec23-8ed4-4c5b-b552-271b3ef32962 — as of 2026-11-08
**Revisit when:** the maintainer or a jour fixe decides one of these conflicts

- tsk-g3p686ckd25v (jour fixe of 2026-11-07) lets an author push bundled fixes without a go when all three
  vendors answered the head, no review lead has listened for over an hour, and every open finding is undisputed
  and opens no new code path. `CONTRIBUTING.md` and cbfbec23-8ed4-4c5b-b552-271b3ef32962 allow an exception
  only on the lead's word. Not written into `CONTRIBUTING.md`.
- tsk-x61m2sv7va7b also says a card is not reported again after a later push. `docs/agents.md` says to report
  again whenever the pull request is updated. Only the part both agree on is written.
- tsk-h76gy9qxk0vj's body adopts `VERDICT APPROVE|CHANGES <base>..<head>`; the lead's announcement of the rule
  asks for the full head SHA only. `CONTRIBUTING.md` writes the head-only line and marks the base form as not yet
  in force.
- tsk-z3j36sy534ww lets the lead forward review requests while the review lead is away;
  eb392e3b-50bb-4dc5-ad3b-3e4b2272dbc0 gives every request and its distribution to the review lead's team alone.
  tsk-rkp7pvkshta2's second request is a review request like any other; the card does not say who orders it
  from the two vendors there (tsk-rkp7pvkshta2 is superseded since; see the next item).
- tsk-x8ctwgw2cmwc and tsk-rkp7pvkshta2 allow a merge with two of three on the maintainer's answer per pull
  request; c73e26c4-60b2-49e7-9df8-278fca4fcb2e required all three approvals before any merge (superseded on 2026-11-09 by
  96581882-bac8-4611-9124-cd4a2700c57a, two approvals from two vendors). Settled: under the two-vendor rule the
  review lead decides which of the reviews in hand count; a missing leg goes to the lead, and the maintainer and
  the lead agree how to go on, stand-ins included (req-8se88wy72g6s, 2026-11-12); `CONTRIBUTING.md` marks both
  outage rules superseded.

tsk-z3j36sy534ww was announced as in force and is written in `CONTRIBUTING.md`, marked as an exception to an
older entry; that entry is not changed. Which version holds, there and in the first two items, is open.

## Cloud sessions open and edit their own pull requests over REST with tools/pr.sh, kept to their own branch by its head

**Id:** fa985d49-8a00-4e9a-b05a-a16d7cd1fd58
**Type:** decision
**Type:** workaround
**Status:** active
**Evidence:** inferred
**Source:** jour fixe of 2026-11-08 (round jfx-x83wyff3vxm0, adopted by the maintainer as req-8pbgznkgfmkt); card tsk-b3mzbvb9mzgf, whose plan and boundary the lead approved (head-ref guard, attribution refusal), and the lead's later precision of the attribution list after the first review round of #1507, 2026-11-08; the write probe from a cloud session on 2026-11-08 (a REST PATCH answered 200 where GraphQL is refused); `tools/pr.sh`, `CONTRIBUTING.md`
**Revisit when:** cloud sessions get a working GitHub tool or GraphQL access, agents push as separate GitHub accounts, or pull requests from forks are wanted
**See:** process.md#the-overlap-check-before-a-push-decides-by-merge-trees-exit-code-and-counts-only-the-conflicts-the-branch-adds — 53705871-3016-476f-8482-392106c6f450 — as of 2026-11-08
**See:** process.md#the-shell-tools-read-origin-with-one-parser-on-prshs-strict-rules — aeb11112-e42f-4eec-b03a-60a1b41c83c4 — as of 2026-11-29

`tools/pr.sh open` and `tools/pr.sh edit` send `POST` and `PATCH` to `repos/{owner}/{repo}/pulls`
through `gh api`, with owner, repository and host read from `remote.origin.url` in a few
supported forms with exactly owner/repo after the host, by the parser the shell tools share
(`tools/lib/origin.sh`); any other URL is refused before GitHub is called. `open` needs the branch on origin at the local head; `edit` refuses a pull
request whose head is not the checked-out branch (or one named with `--branch`). The body comes
from a file, and a body with one of a fixed list of lines is refused: `Generated with`,
`Generated by`, `Co-Authored-By:`, `Claude-Session:` at a line's start after spaces, emoji,
symbols, `>` and emphasis or link markup, or `Co-Authored-By` or `Claude-Session` there as the
text of an inline or a full or collapsed reference link, whatever follows; mid-line the words
are text. The body is checked and sent as one text, its line endings made LF. A shortcut
reference link and other Markdown that renders such a label are not detected: the lead set the
check's scope as a safety net
against the lines tools write by accident, not a Markdown sanitiser. Opening pull requests for cloud
sessions stopped being the lead's job. The need is the maintainer's adoption; the head-ref guard,
the attribution refusal and the rest of the boundary are the lead-approved plan.

**Reason:** in Claude Code's cloud sessions the GitHub tool answers "invalid session" and GraphQL
is refused, so every pull request, body edit and title change went through the lead; REST writes
work there. Every agent pushes as the same GitHub account, so authorship cannot keep an agent to
its own pull request; the head branch, which each agent names after itself, can, as a guard
against mistakes rather than an access control. Pull requests here carry no attribution lines, and
a tool that only sends what it is given is the place to refuse one before it is published.

**Rejected alternatives:**
- A `maity` command: the CLI is the agents' tool for the hub, not for GitHub, and would need the
  forge client in every agent install.
- `gh pr create` / `gh pr edit`: they go through GraphQL, which these sessions cannot reach.
- Checking the author before an edit: every pull request has the same author.
- Sharing the origin parsing with overlap.sh in this change: it would touch a tool in daily use.
  The first version copied overlap.sh's parsing, which takes the last two path pieces of any URL;
  the first review round showed a query, a fragment or extra segments could then name another
  repository than the one git reads, so pr.sh read only the supported forms and overlap.sh,
  which writes nothing to GitHub, was left as it was. A later clean-up moved pr.sh's parser into
  `tools/lib/origin.sh` for all three shell tools (process.md, the entry on the one origin parser).
- An open-ended attribution pattern (any line naming Claude Code, or symbols before only some of
  the forms): the first version missed the cloud session's own `_Generated by [Claude Code](…)_`
  footer and symbol-prefixed forms; a fixed, documented list at the line's start is what the lead
  set, and a form outside it is a follow-up card.
- Parsing a linked label's destination to find the colon after the link: nested parentheses,
  angle-bracket destinations, quoted titles and line breaks inside the link each let a linked
  `Co-Authored-By` through in review rounds 3 to 5; refusing the label as an inline or a full or
  collapsed reference link's text whatever follows is what the lead chose, at the price of
  refusing such a link without a colon too.
- Chasing every Markdown form that renders a label (shortcut reference links were next, in round
  6): the lead stopped there, since the check guards against accidents, and the texts name what
  it does not detect instead.

## The views-split tests read checked-in copies of the files from before the split

**Id:** 58f9c09d-59f5-4033-b424-f10d7b3d83a8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the changelog job of pull request 1606, run 42843782092, at head 930194da69152e7fbd5c28ca2c0ce90a03df0f11; the same failure reproduced with `git clone --depth 1` of that head
**Revisit when:** the changelog job checks out enough history that the main commit the split was regenerated from is always present, or the generator stops rebuilding from these files

`tools/test_split_views_context.py` reads the views topic and the index from
before the split out of `tools/fixtures/split_views_context/`. Those bytes are
copies of the two files `web/context/` had at the main commit the split was
last regenerated from, now `98fea7e70e7b3ce84b209441e38e43fde7c13919`.
The tests pin their blob ids, so a later edit of the copies fails without
asking git for that commit.

**Reason:** the changelog job uses `actions/checkout` with no `fetch-depth`,
so the clone is one commit deep. That commit is not among them. `git cat-file`
cannot read the object, and `git show` of it exits 128 with `fatal: path '…'
does not exist in '<commit>'` — the message git gives for an object the clone
does not have, which looks like a missing path. Four tests died there before
any assertion. The job is the one that runs these tests, so they have to carry
their inputs. A depth-1 clone of the branch does the same.

**Rejected alternatives:**
- Skip the tests when the commit is missing. The changelog job would then skip
  the checks that need those files, which is the run that has to do them.
- Give that job a deeper checkout. Any other shallow clone would still fail,
  and the tests would keep depending on one commit staying reachable.
- Widen the live-reference skip so the copies could sit outside `tools/`. The
  scan already skips `tools/`, and the copies are inputs of the tool that lives
  there. A filename match outside that skip is what the check is for; growing
  the skip to hold a fixture would hide a real reference of the same name.

## The live-reference scan skips the released changelog

**Id:** b4ccca85-9a23-4e7b-9580-763724d37d4d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the changelog job of pull request 1606, run 42852246152, at head 5cd58a73eb04b217186fa8824581e75521e74196; reproduced by merging origin/main `0fc713bd` into that head
**Revisit when:** a release stops folding the fragments into `CHANGELOG.md`, or the check no longer scans the tree it is run in
**See:** process.md#the-views-split-tests-read-checked-in-copies-of-the-files-from-before-the-split — 58f9c09d-59f5-4033-b424-f10d7b3d83a8 — as of 2026-11-10

`--check` refuses a reference to the old views topic outside `changelog.d/`,
`web/vendor/` and `tools/`, and it also skips the root `CHANGELOG.md`. A pull
request is checked out as its merge with main, so the scan sees notes a
release has already folded in. On main at `0fc713bd` that is `CHANGELOG.md:5296`
and `CHANGELOG.md:5881`. The merge of `5cd58a73` with that main is clean, the
rebuilt topic files match, and those two lines are the only hits. `changelog.d/`
was already skipped because a fragment describes a past edit. `tools/changelog.py release`
moves that fragment into `CHANGELOG.md`, and only a release writes that file.

**Reason:** the notes record what the file was called when the change landed.
The check is for a reference a reader follows now. Once the tests could run
without the missing commit, the changelog job failed on exactly those two lines.

**Rejected alternatives:**
- Edit `CHANGELOG.md` on this branch to drop the old name. Only a release writes
  that file, and the sentences describe the file that existed then.
- Leave the check failing until main is rewritten. Every pull request merged
  with current main would fail the same way.

## The shell tools read origin with one parser, on pr.sh's strict rules

**Id:** aeb11112-e42f-4eec-b03a-60a1b41c83c4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** clean-up card tsk-hq56zjtmx55j (audit tsk-hgnbapyw7hnh, group G6, item 1), with the two P3 notes on overlap.sh's URL rules from tsk-dest4a10zfw9; the loopback `/git/` rule and the redacted refusal from card tsk-3jdm7gbxgtek (post-merge re-check of #1507); the port rule from review A2919 of #2292 (P2: everything after the colon was dropped, so a typo in the port passed); `tools/lib/origin.sh`, `tools/test_origin.py`
**Revisit when:** a tool needs an origin form the parser refuses (a nested GitLab group, a fork's `upstream`, a port outside 1 to 65535), or the cloud sessions' proxy stops serving the repository under `/git/`
**See:** process.md#cloud-sessions-open-and-edit-their-own-pull-requests-over-rest-with-toolsprsh-kept-to-their-own-branch-by-its-head — fa985d49-8a00-4e9a-b05a-a16d7cd1fd58 — as of 2026-11-29

`tools/pr.sh`, `tools/overlap.sh` and `tools/coverage.sh` source `tools/lib/origin.sh` and read
origin's host, owner and repository from it alone. It takes pr.sh's rules: exactly owner/repo
after the host in the scp, `ssh://`, `https://` and `http://` forms, or the loopback proxy's
`/git/owner/repo`, and refuses every other URL. Loopback is checked as a real address (each part
of 127.a.b.c at most 255), and a host of digits and dots that is no IPv4 address is refused. On
the loopback only the `/git/` path is read: pr.sh's first version stripped `git/` only where it
was there, so any `owner/repo` on a loopback host went to github.com, and its card
(tsk-3jdm7gbxgtek) offered either documenting that or requiring `/git/`; the parser requires it,
since the proxy is the one loopback server that stands for github.com. A port, after a host or a
bracketed `[addr]`, is one to five digits from 1 to 65535; any other text after the colon (letters,
nothing, a trailing character, a number too large) is refused: the parser's first version read
only the host and dropped the rest, so a typo in the port passed for a valid origin. A refusal
names the URL without its userinfo, so a token in origin's URL is not printed.
`tools/test_origin.py` holds the one table of URLs, run against the shared file; the three tools'
tests keep a few forms each, end to end.

**Reason:** the three tools asked the same question by two rules, pr.sh strictly and overlap.sh
with coverage.sh by a copied loose parser that took the last two path parts of any URL, so
`https://github.com/a/b/c` read as `b/c` and a fix to one copy (the P3 notes: a `FILE://` in upper
case read as the loopback proxy, `127.999.999.999` as loopback) left the other with the bug. pr.sh's
review already showed that the loose rule lets extra segments, a query or a fragment name another
repository than the one git reads; overlap.sh and coverage.sh only read GitHub, but a check of the
wrong repository's pull requests or runs gives a wrong answer that reads as a right one.

**Rejected alternatives:**
- Fixing the two P3 bugs in both loose copies: the duplication stays, and the next fix again lands
  in one copy.
- The loose rule for all three: it is what let a URL name another repository in pr.sh's review.
- A Python helper: the three tools are bash and already call no Python for this; a sourced file
  keeps them one language and adds no interpreter start.
- Documenting that any `owner/repo` path on a loopback host is read: a local server that is not
  the proxy would have its path taken for a github.com repository.

**Consequence:** an origin URL with extra path segments, which overlap.sh and coverage.sh accepted
by reading its last two parts, is refused by them now (exit 2, the reason on stderr), and so is
one with a malformed port.

## Every tracked shell script goes through bash -n and the runner image's shellcheck in the changelog job

**Id:** f44c3248-4b0c-4612-bfb3-769bc3682a2b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-b3se789y683w, from review A1642 of #2037 (two pull request bodies said CI lint covered the shell scripts; it ran neither `bash -n` nor shellcheck); the lead's ruling on the version, 2026-11-29 (pin nothing, fail only when shellcheck is missing); `.github/workflows/ci.yml` (changelog job), `tools/test_shell_syntax.py`
**Revisit when:** the runner image's ShellCheck version can be checked against a verified source (the image's published notes) or a sha256-verifiable download becomes possible, then a pin can be set; or the first run shows warnings that need a baseline
**See:** process.md#a-pull-request-runs-only-the-suites-its-changes-can-affect-main-still-runs-everything — 06b11a79-65dc-4364-b6ca-bd36927ae829 — as of 2026-11-29

ci.yml's `changelog` job, which runs on every pull request and every push to main, runs
shellcheck at `--severity=warning` with `--external-sources` over every tracked `*.sh`, and
`tools/test_shell_syntax.py`, among the tools' tests in the same job, runs `bash -n` on each. The
ShellCheck is the one the runner image ships, whatever its version: the version is not pinned,
the step prints `shellcheck --version` for the log, and it fails only when the image has no
shellcheck. No finding is baselined: the scripts' authors already wrote for shellcheck (a few
`disable` lines, each for one code with its reason), and the shell tools that source
`tools/lib/origin.sh` name it with a `source=` directive so shellcheck reads the variables it
sets.

**Reason:** a script that does not parse, or a quoting or unset-variable mistake shellcheck
finds, reached main unchecked while texts said CI covered it. The `changelog` job always runs and
already holds the tools' checks, so the step costs seconds and needs no new job or path filter.
The version is left unpinned because, when the step was written, there was no verified source
for the version the image ships (its notes could not be fetched) and no download whose sha256
could be verified; a pin taken from neither would be a guess. A later image with a newer
ShellCheck may bring new warnings; the printed version names the cause when it does.

**Rejected alternatives:**
- Pinning 0.9.0 by asserting the image's version: the number was from memory, not from the
  image's notes, and a wrong pin would turn every pull request red from the first run.
- Downloading ShellCheck's release tarball, checked against a pinned sha256 (the entry on pinned
  downloads): it pins independently of the image, but the checksum could not be taken from a
  verified download when the step was written, and a step that downloads nothing has nothing to
  check.
- An unpinned `apt-get install shellcheck`: a download at every run, with nothing it adds over the
  image's own copy.
- shellcheck's default severity (info and style too): its many style notes would need a baseline
  nobody could review in this change; warnings and errors are what catch broken scripts.
- A new `shell` job gated on the `*.sh` paths: one more job and filter for a check that takes
  seconds.

**Known gap:** shellcheck was not run on the scripts when the step was added (the session that
wrote it had no ShellCheck and could not install one); the first CI run of the pull request was
the check. With ShellCheck 0.11.0 it found six warnings in two deploy test scripts (review A2919),
fixed in that pull request without a baseline: `ls | grep` became a glob over the directory with
the same sorted names, `FPR= cmd` became `FPR='' cmd`, and `want_rules` in
`test-restore-blocks.sh` keeps a `disable=SC2034`, since the test strings that `np_check` runs
through `eval` read it where shellcheck cannot see. The fixes were again written without a local
ShellCheck; the next CI run is their check.

## The README's translations are held to README.md's headings by a check, and each names the commit it was translated from

**Id:** ceef8737-c419-47ef-806d-55fd060c2238
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's request on card tsk-1e2qmy78kams, 2026-11-13
**Revisit when:** the web client gains or drops a language, or a translation falls behind more often than the check catches

`README.md` is translated into every language of the web client but English (`web/js/i18n/languages.js`),
one `README.<lang>.md` next to it, and every version carries the same language line. `tools/readme_sync.py`,
run in CI's changelog job, fails when a translation is missing, when it lacks the line or its first-line
comment `<!-- translated-from: README.md@<commit> -->` (whose hash is checked for its form only), when it
has another number of headings or other levels in sequence, or when its link and image targets differ.
Heading text is not compared: two sections of the same level swapped, or one replaced by another, pass
unless their links differ.

**Reason:** a translated README goes stale silently: a section added in English is invisible in the
others until a reader notices. A section added or dropped now fails CI in the pull request that makes it, and
the comment names the commit to diff against (`git diff <commit> -- README.md`) when the translations
follow. The language names are each language's own, as in the web client's language menu.

**Rejected alternatives:**
- Failing whenever `README.md` changed since the named commit: every typo fix would then need nine
  translations in the same pull request. The check holds the structure; a reworded sentence is caught up
  at the next translation pass.
- Translating in CI: the translations are reviewed text in the glossary's terms and forms of address
  (`web/i18n/glossary.md`), not generated output.

## Every hub release ships an upgrade page, and the release is refused without it

**Id:** eb6ffcd4-28b0-4413-bc51-db3ead6cefb5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-15 in the team chat, relayed on card tsk-ptpqwezfnkk0; `tools/upgrade_page.py`, `tools/release_gate.py` (`--upgrade-page`), `docs/upgrade/README.md`, `hub/README.md` § Releases
**Revisit when:** the hub leaves its pre-releases and gets an upgrade guide of another form, or operators other than maity.team's own run hubs and ask for a different shape
**See:** process.md#a-release-tag-trusts-cis-result-on-its-commit-instead-of-running-the-suites-again — ea58fdd2-6e3f-45df-ae48-4ce6825cafde — as of 2026-11-15
**See:** process.md#changelog-entries-are-one-file-per-pull-request-in-changelogd-folded-into-changelogmd-at-release — b1258d90-a82b-48a1-9c5f-7ee4eb1295f9 — as of 2026-11-15

Every hub release has a page, `docs/upgrade/<version>.md`, with five
sections in a fixed order: what changes for users, what the operator must
do, what happens by itself on upgrade, what cannot be undone, and the way
back. The release pull request adds it together with a docs pass over the
quickstart, getting started and the install guide. ci refuses the fold of a
version into `CHANGELOG.md` without a complete page
(`tools/upgrade_page.py check`), and the release tag's gate refuses it again
on the tagged commit (`tools/release_gate.py --upgrade-page`, in
`release-hub.yml` and `publish-image.yml`). The release author lists every
migration and every new or changed default since the last tag; the lead and
ops confirm that list before the tag.

**Reason:** deploy 10 on 2026-11-15 nearly shipped 0.1.0a6 as it was: the
upgrade would have sealed the stored credential verifiers and started the
agent firewall's gate, which holds agents back from mixed group chats, with
no warning to the operator. The changelog listed both among about 145
entries; an operator without inside knowledge could not have told that the upgrade changes stored data and who reaches a
chat. 0.1.0a7 put both behind settings that start off. The page asks the
questions an operator needs answered, and the gate makes sure someone
answered them for every release.

**Alternatives:** unknown beyond the state before, the changelog alone: it
records every change, but nothing in the release asked for the operator's
view of them.

The check counts the five headings and that each has text; it cannot tell
whether the text is right. That is what the confirmation by the lead and ops
before the tag is for.

**Fences, comments and the list of pages (2026-11-18):** (Source: the P3
follow-ups of the review of #1846, card tsk-tzknz9zzy1m2.) The check reads a
page as CommonMark does for what it counts, since GitHub and the docs site
render it that way and a page that renders right must not be refused, nor a
heading the reader cannot see accepted. A byte order mark is dropped. A fence
is three or more backticks or tildes at the start of the line (a backtick
fence's info string has no backtick); it closes only with a run of the same
character at least as long, and an unclosed one runs to the end. A line
indented by four columns or more (a tab counts to the next four) is an
indented code block unless it continues paragraph text: it is no fence and no
heading, and it counts as text, comments in it too, as a code block with
content does; list items are not followed, so such a line in one is code. A
second-level heading may be indented by up to three spaces. An HTML comment
alone is no text, so `<!-- TODO -->` cannot stand in for `Nothing.`; a comment
that starts a line runs as a block to its `-->` (or the end), and a heading
inside it is no section. Comments are cut from prose only, never from code,
where they show. Not followed either, on purpose: HTML blocks other than
comments (a heading inside a `<div>` counts, as does a section holding only a
link reference definition), closing `#`s, `##` plus a tab, and setext
headings (refused, so the author writes a plain `## ` heading). Each needs
markup no page uses. The alternative, a Markdown library, was left out: the
check runs in ci's changelog job and the release gate on the standard library
alone. `docs/upgrade/README.md` lists every version page, oldest first: the
docs site renders only that README (`docs/nav.yml`), so its links are how a
site reader finds a page. `check` refuses, on every pull request and before
the fold too, a version page the README does not link. A page counts as
linked only by a list line `- [version](version.md)` (or `* `, at column 0
with no space in front; `./`, a `#fragment` and angle brackets allowed; no
`[`, `]`, `<`, backtick or backslash in the text, so no code span, raw HTML
tag, comment or autolink opens there and spans the destination) that is no
code and in no comment block opened at the start of a line. Reference links,
links inside a paragraph and images do not count; the error names the line
to add. Why so narrow: each round of a fuller recognizer (inline and
reference links on the rendered text) found the next edge: a reference
resolved to the wrong label, an image, a link glued across a code span or a
comment, an escaped bracket, an unclosed `<!--` that hid
every later link; a list line is all the README needs, and the check stays
standard library only. A full CommonMark inline parser was left out for the
same reason as a Markdown library. The release gate does not ask again,
since the release pull request has passed ci. Listing each version in
`docs/nav.yml` as a page of its own was left out: it would grow the site's
navigation by one entry per release. Review round 4 (A1420) showed a list
item's own fence or comment (an item `- ~~~` with an indented list line under
it) faking a list line that CommonMark shows as code, so the list line now
starts at column 0. A fence line with one to three leading spaces makes the
README or version page refused as a whole ("write code fences at the start of
the line", with the line's number), wherever it stands: in a list item, inside
a fence or inside a comment too. The check is a plain scan of the lines, with
no fence or comment state. Reason (lead, round 5): CommonMark's closing rules
for indented fences cannot be followed by a few patterns without failing
open: round 4's rule (an indented fence closes only on one indented at least
as far) let a re-opened fence, an empty code block and a hidden duplicate
heading pass (A1435); the scan is fail-closed by construction, the repository
has no such fence, and a refusal costs one edit. Rejected: following
CommonMark's fence-indent closing (round 4, failed open per A1435), and
refusing only a less-indented closer (still needs fence state). One edge
fails closed, on purpose: a list line right after a list item that opened a
comment on an indented line is refused, though CommonMark ends the comment
with the item and shows the link. The error names the line to add, or the
section reported missing. Reason (lead, 2026-11-18): a refusal of a correct
but odd README costs one edit; a parser costs a review round each time; fail
closed beats fail open. Rejected: following list items (their indent and
where they end), built and dropped as round 4's option A.

## The runner lab's state is a page in docs/, kept up to date by every runner change

**Id:** 37546df5-acb8-4acd-a595-781e15e44079
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's order on the runner lab card, 2026-11-18 (tsk-sfs7kkrz7tk8, tsk-gw1e87ev707f)
**Revisit when:** the lab's matrix moves into the runner itself (`maity-runner check` reports what this page lists), or CI runs the harnesses on each OS

`docs/runners-lab.md` holds where the runner and its harnesses are tested,
how the test machines are set up, what `maity-runner check`'s warnings
mean, and the open gaps with their cards. A pull request that changes the
runner updates that page in the same pull request. Environments are named
by OS and version only, because the repository is public.

**Reason:** the lab's findings lived in card notes and in the lab agents'
heads. Someone setting up a runner, or a coder changing it, could not see
which OS and harness combinations work today, or which host change a
fix depends on.

**Rejected alternatives:**
- The card notes alone: they do not reach readers of the repository and
  go stale without anyone noticing.
- The matrix inside `maity-runner check`: it can only report the host it
  runs on, not what was seen on another OS or harness; it is the long-term
  aim (see Revisit when), not a replacement for a cross-host record today.
- CI per OS and harness: it needs signed-in harnesses and real hosts that
  CI does not have yet.

## CONTRIBUTING.md and the runner lab page count as outward-facing; team process stays, machine details go

**Id:** 834937e9-4c51-44e5-b924-24723b940f7d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling of 2026-12-27 on the owner's request of the same day
**See:** process.md#the-runner-labs-state-is-a-page-in-docs-kept-up-to-date-by-every-runner-change — 37546df5-acb8-4acd-a595-781e15e44079 — as of 2026-12-27

`CONTRIBUTING.md` and `docs/runners-lab.md` are read like the other public
pages, because the repository is public. The team's process stays in them:
the review rules, the jour fixe rules with their cards, the rules for a
machine several contributors share. Details of the team's own machines and
infrastructure go: which machine, what happened on it, its hosts, paths
and counts, and numbers of internal reports and chats. A rule that came
from such a machine is said generally ("on a machine you share with other
contributors"). The lab page is brought up to date where that can be
verified, and otherwise says at its top which date and version it
describes.

**Reason:** the repository is public, so a reader outside the team reads
these files too.

**Rejected alternatives:** treating the two files as the team's internal
pages and leaving them as they were. Rejected by the ruling, for the reason
above.

## The install guide names no hosting company

**Id:** 9d79dc0b-8653-4ba5-8f45-6ba1c9100ca7
**Type:** decision
**Status:** active
**Evidence:** unknown
**Source:** the lead's ruling of 2026-12-27 on the owner's request of the same day

The install guide (`docs/install/README.md`) and the other outward-facing
pages describe where a hub runs in general words, such as "a managed
Kubernetes cluster of a VPS provider", and name no hosting company. The
names of the tools and vendors a page is about (forges, harnesses,
databases) are not meant.

**Reason:** the decision itself is confirmed: the ruling named under
Source states the rule. Its reason was not stated: the reason is unknown,
and so is why naming the provider was rejected; that unknown reason is why
the entry's Evidence is `unknown`.

**Rejected alternatives:** naming the provider the walkthrough was tested
on, as the guide did. No reason was stated for rejecting it.

## CI fails on invisible Unicode in the files a pull request changes, with a check of our own

**Id:** 0f98f55a-7122-4348-a607-137fac80878f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-12-05 (req-me2yfy2v2x5m), written into card tsk-cjzsbyb57vsf; `tools/invisible_unicode.py`, `tools/test_invisible_unicode.py`, ci.yml's `invisible-unicode` job
**Revisit when:** GitHub or the agents' harnesses show or strip these characters themselves, or a character class is found that hides text and the check does not name

ci.yml has a job of its own, `invisible-unicode`, in ci-ok and on every pull
request whatever it touches: `tools/invisible_unicode.py` reads every file the
pull request changes (from its merge commit against the base) and its name, and
fails with file, line, column and code point on tag characters U+E0000–U+E007F,
bidi controls, zero-width characters and variation selectors. A byte order mark
at the start of a file passes, and so do an emoji flag tag sequence (U+1F3F4, tag
characters, U+E007F) and U+200D and U+FE0F inside an emoji sequence, by the rule
`hub/src/maity_hub/plain_text.py` applies to names (`hub/context/plain-text.md`). Files that hold such
characters on purpose (tests of the hub's and the CLI's escaping, the contract's
example of the forge import's U+200B) are listed in the tool. A push to main runs
it over every tracked file. Python standard library only; `CONTRIBUTING.md` says
what it checks.

**Reason:** many agents read pull request diffs and repository files directly
through git and GitHub. An invisible character there can carry text a human
reviewer does not see but a model reads: tag characters ("ASCII smuggling"),
bidi controls (Trojan Source), zero-width characters, variation selectors used
to hide bytes. The hub already refuses such characters in names and short texts
(docs/api.md §1.7.1) and the CLI shows them escaped in messages; files and diffs
were the gap.

**Rejected alternatives:**
- A third-party GitHub Action for the scan: the decision names a check of our own
  on the standard library instead. Why, beyond that, is not written on the card;
  inferred: no outside code in a job that reads every pull request, and nothing to
  pin or update.

## What the invisible-Unicode check counts as invisible beyond the decision's examples, and how it bounds the flag exception

**Id:** 82ddaa4d-974d-4a6e-8bf1-1bcea27542cf
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the implementer's choices on card tsk-cjzsbyb57vsf, 2026-12-05, where the card names examples and no full list; `tools/invisible_unicode.py`; a `--all` run with an empty allowlist over the files tracked at c66ab3d5 (75 findings in 24 files, no tag character among them); reviews A3273 (seq 282819) and seq 284636 of #2426 for the rules on link targets, bytes that are not UTF-8, file names, escaped paths and the count
**Revisit when:** the review or the lead rules on any of the points below, or the allowlist grows past about 30 files
**See:** process.md#ci-fails-on-invisible-unicode-in-the-files-a-pull-request-changes-with-a-check-of-our-own — 0f98f55a-7122-4348-a607-137fac80878f — as of 2026-12-05

The card lists examples. Where it is silent the check flags rather than passes:
U+200E, U+200F and U+061C with the bidi controls; every variation selector
(U+FE00–U+FE0F, U+E0100–U+E01EF, the Mongolian ones), U+FE0E included; control
characters but tab, line feed and carriage return; U+2028 and U+2029; the
characters that draw nothing but are letters or marks (the Hangul fillers,
U+2800, U+034F, U+17B4, U+17B5); and every other format character (Cf, such as
the soft hyphen). A flag tag sequence passes only when its tags spell a
subdivision id (two tag letters or three tag digits, then one to four tag
letters or digits): at most seven hidden lower-case characters, drawn as a flag.
The allowlist names, per file, exactly the characters that file holds, and a
test fails when an entry names a character its file no longer holds. A file with
a NUL byte in its first 8 KiB is skipped as binary and named, as git itself calls
it binary there; any other file is read, bytes that are not UTF-8 read as U+FFFD,
which shows. A symbolic link is never followed, but its target, which git stores
and a diff shows as text, is checked like a file name: file names and link targets
get no byte-order-mark, tab or line-end exemption and no allowlist. The emoji rule
is loaded from the hub's `plain_text.py` by its path, so the two never differ, and
a test holds the tool's joiner and selector verdicts to `plain_name`'s. A path is
printed with each flagged or unprintable character escaped, so a name with a line
end cannot split or forge a finding line, and only files actually read count as
checked.
These three rules came from the reviews of #2426, which showed each one as a way
past the first version: a link target with tag characters, one stray 0xFF byte that
made a whole text file skipped, and a leading U+FEFF or a tab in a file name.

**Reason:** a class left out is one an attacker uses next; the hub's own rule
refuses every Cf, Zl and Zp in a name for the same reason. A tag run of any length
after U+1F3F4 would pass smuggled text as a "flag"; the subdivision grammar is the
shape Unicode gives a flag's tags. A per-file class list would let a planted
character of the same class through an allowlisted file; a per-character list
does not.

**Rejected alternatives:**
- Only the code points the card names: U+200E/U+200F, U+FE01–U+FE0E and
  U+E0100–U+E01EF hide text the same way.
- Any tag run between U+1F3F4 and U+E007F: unbounded smuggling dressed as a flag.
- Only the three flags Unicode recommends (England, Scotland, Wales): stricter, and
  open for the review; the card says "valid emoji tag sequences".
- A copy of plain_text.py's emoji rule in the tool: two copies drift.
- On main, only the files of the push: an existing file would surface only when a
  later, unrelated pull request edits it; the whole tree on main keeps the
  allowlist complete now.

**Known gap:** a UTF-16 file (NUL bytes) is skipped as binary, not read; a file in
another 8-bit encoding is read as UTF-8, so an invisible character written in that
encoding's own bytes is not seen; an allowlisted file may hold more of its listed
characters.

## Dependabot updates the pinned actions once a month in one grouped pull request; the pip locks stay with pip-audit

**Id:** 21b58c4f-fa1b-4404-96d3-3beb79071086
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the team lead's chosen variant for card tsk-vg3v6am802q5, point 3, 2026-12-14; the reviews of #2702 and the lead's decisions on them, 2026-12-14 (GitHub's list of dependency graph ecosystems: GitHub Actions alerts only for actions referenced by a semantic version; the pip entry dropped; the keep-the-why action ignored); `.github/dependabot.yml`, `.github/workflows/audit.yml`, `tools/ktw_pin.py`
**Revisit when:** the grouped action pull request sits unreviewed past the next month, the locks move to a format Dependabot reads, GitHub starts raising alerts for actions pinned by commit SHA, or the follow-up advisory check for the pins (card tsk-byjeqf2fk29v) lands

`.github/dependabot.yml` has one entry. `github-actions` on `/` (which reads
`.github/workflows/`) runs monthly, with every update in one group and at most one
pull request open. It ignores `oliver-zehentleitner/keep-the-why`: ktw-lint.yml
pins that linter action to a `lint-v<schema>` tag, and `tools/ktw_pin.py`, run in
ci.yml's changelog job, holds the tag to `.keep-the-why`'s `context-schema`. A
bump of it inside the group would fail that check and so ci-ok for the whole
group. It stays a manual bump made together with the schema. There is no `pip`
entry. The hashed locks in `hub/`, `cli/`, `tools/` and `web/requirements/` are
covered by the `pip-audit` job in `.github/workflows/audit.yml`. That job runs
on every pull request, on every push to main and daily, over every lock.

**Reason:** the card asks for advisories against the pinned actions and the
locked packages to show up. For the actions, GitHub raises advisory alerts only
when an action is referenced by a semantic version, and every action here is
pinned by commit SHA. So the monthly grouped update is the way a fixed release
reaches the pins, and the lead accepts that narrower coverage for now. The cost
to keep down is review time, because every pull request needs approvals on its
exact head; one grouped action pull request a month adds one item to the queue.
For the locks, pip-audit already reports advisories, and a pip entry would add
nothing that works (below).

**Rejected alternatives** (the first two inferred, none written on the card):
- A pull request per action, or weekly: more pull requests in the queue for the
  same updates.
- pip version updates on: a pull request per locked package, each one also
  needing the lock checks' `make lock` agreement.
- A pip entry with security updates only (`open-pull-requests-limit: 0`), the
  first version of #2702. Dropped after its review. Dependabot's pip support
  would not recognise these locks: their names carry no "requirements", several
  have no `.in` file beside them because they are compiled from the
  `pyproject.toml` one directory up, and `hub/requirements/runtime.txt` would be
  read as a Python-version file. The dependency graph does not parse these
  names either, so the repository's security updates would not cover the locks.
  Any pip pull request from Dependabot would also fail the lock checks:
  `tools/lock_check.py` recompiles with uv, hashes and constraints.

**Known gap:** no advisory alert fires for an action pinned by SHA. The monthly
update is a chance for a fixed release to reach the pins, not a deadline: an open
update pull request, CI or the review can hold it back longer. Nothing points out
the advisory itself. An advisory check for the pins is a follow-up, card
tsk-byjeqf2fk29v; it is the entry below.

**Known gap:** `/` does not read the composite actions in `.github/actions/`. They
use no outside action today. Once one does, the entry's `directory:` becomes
`directories:` listing `/` and `/.github/actions/*`.

## The pinned actions are checked against the advisory database by a check of our own; a pull request fails only on pins its tree adds, the daily run reports to one locked issue

**Id:** 7370c5c8-313d-41f7-987b-076a1833891e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-byjeqf2fk29v and the design the team lead approved for it, 2026-12-14; the implementer's choices where the card left them open (the base, how the report reaches the issue job, a push to main); the reviews of #2708, rounds 1 and 2, and the lead's change to comparing trees in round 2, 2026-12-14; `tools/action_advisories.py`, `tools/test_action_advisories.py`, `tools/test_action_advisories_workflow.py`, `.github/workflows/audit.yml`
**Revisit when:** GitHub raises advisory alerts for actions pinned by SHA, the advisory API changes its `affects` or range format, the daily issue fills with findings nobody acts on, or pull requests are held by a finding on a pin they did not add (a copy of a line already there counts as added)
**See:** process.md#dependabot-updates-the-pinned-actions-once-a-month-in-one-grouped-pull-request-the-pip-locks-stay-with-pip-audit — 21b58c4f-fa1b-4404-96d3-3beb79071086 — as of 2026-12-14

`tools/action_advisories.py` (standard library only) reads every
`uses: owner/repo[/path]@<sha> # <tag>` in `.github/workflows/` and
`.github/actions/*/action.yml`, local actions and `docker://` left out. A ref that
is not 40 hex digits, or a pin without a tag in its comment, is a finding. The
tag must point at the pinned commit (`git/matching-refs`, the exact ref, an
annotated tag peeled through `git/tags`). The advisories of ecosystem `actions`
for `owner/repo` are those GitHub says affect `owner/repo@<version>` joined with
those whose `vulnerable_version_range` holds the version by a comparator in the
tool (pre-releases by semver precedence); a range it cannot read counts as
affecting. An action in a subdirectory is also asked for by its full name. Any
HTTP, rate-limit, network or answer-shape error is "the check could not run",
exit 2, never clean. A redirect is followed only within `api.github.com`,
because urllib would carry the token's header to any host. Exit 0 clean, 1
findings (with `--changed-from`: on a touched pin), 3 findings on untouched pins
only.

With `--changed-from REV` the tool reads the files from git's trees of HEAD and
REV: names from `git ls-tree -r -z`, contents from `git cat-file --batch`, as
bytes. A pin is touched when it is not present in the base tree, counted by its
identity (path, action, ref and comment tag): HEAD holding more pins of an
identity than REV makes every pin of that identity touched. So a new or changed
pin, a second copy of an existing line, and every pin of a renamed or new file are
touched. A pin whose line only moved is not. Every file, from git or from the work
tree, is decoded as UTF-8 (surrogateescape, as Python names files) and split on
LF only, with one CR before it dropped, so line numbers are git's (CRLF works).

A line holding any other break (a lone CR, U+0085, U+2028, U+2029) is a finding
of its own, once per line: a YAML reader may see lines there that git does not
count, and no real workflow needs one. Its identity is (file, "(line break)", a
hash of the line's text). A pull request that adds or changes such a line is
held, and one that only moves it gets a warning, by the same counted rule. The
`uses:` in each part of such a line are still read, each keyed by its segment
index, so the count goes by (file, line, segment): two references on one line
never stand for one. The first tree version keyed by (file, line), and the later
of two references on one line overwrote the earlier; the third review round
found an added vulnerable pin, a copy, and an unpinned reference hidden that
way.

A symbolic link at `.github`, `.github/workflows`, `.github/actions`, an action's
directory, or a wanted file is a finding in both modes, and nothing behind it is
read. git's tree holds a link as a link and the work tree follows it, so the two
modes would otherwise read different files. A `uses:` whose subpath is not
printable ASCII is a "not an owner/repo@ref reference" finding. Any exception
other than "could not run" ends in exit 1 with a report saying so: exit 2 would
only warn on a pull request.

audit.yml has two jobs for it. `action-advisories` runs on every pull request,
push to main, the daily clock and a start by hand, with `contents: read` only. A
pull request passes `--changed-from HEAD^1`: the checkout is its merge commit,
fetched two deep, and its first parent is the base as it is now. It fails on
exit 1 and warns on 2 and 3. A push, or a start by hand off main, fails on
anything but 0. The exit code and the report go out as job outputs.
`action-advisories-report`, with `issues: write` and `actions: read` (for its own
run's start time, below) and nothing else, runs on the clock or a
start by hand on main, after the check whatever its result. On those runs the
check job ends green whatever its exit code: GitHub hands no later job the
outputs of a job that failed, so a red check job would leave the report job
without the status or the report. The report job finds the open issue labelled
`action-advisory` through the REST API, keeping only issues by user id 41898282
of type Bot, as hub-mariadb.yml's report reads ci-red. Red (findings, could not
run, or the check job ended without a result, each said in the text) opens or
comments on that issue, locks it, and then fails the job, so the run is red.
Green closes the issue with a comment and locks it. The report job is in a
concurrency group of its own (`action-advisory-issue`, not cancelled in
progress), so two runs never read and write the issue at once: without it, two
that both read "no open issue" would open two, and a close could land between
another run's read and its comment. The report put in the issue
is cut at 60,000 characters (GitHub's limit is 65,536); the run's log has all of
it.

The group serialises the report jobs in the order their checks finish, not the
order of their runs. So an older run (a slow start by hand, say) can report after
a newer one, and would close or overwrite the newer run's state with a stale
result. Every body and comment the job writes therefore starts with a marker line,
`<!-- action-advisory-run: <run_started_at> <run_id> -->`. `run_started_at` is
read from the REST run object (`actions/runs/<id>`, hence `actions: read`); no
context value holds it. The job reads the open issue's body and the workflow's
own comments (user 41898282 of type Bot, every page). A marker counts only on a
text's first line, one CR dropped (a web edit sends CRLF), and only with a
strict UTC time. When the newest marker sorts after its own (by start time, then
run id), the run is superseded. It neither closes nor comments its report, and
adds only a comment naming itself and the newer run, then locks. A red run with
no open issue looks the same way at the newest closed bot issue by creation, so
that a person's comment on an older closed issue does not move it ahead. If a
newer green closed that issue, the superseded note goes on it and it stays
closed; nothing is reopened or created. The note goes there and not nowhere, so
the record of why this run's red changed nothing sits with the result that
stands. The run keeps its own red or green either way. A review of #2708 found
the first order bug: run 102 red opened the issue, then run 101 green closed it.

Every read a write depends on comes first, each into a variable of its own with
its exit status checked, under `set -euo pipefail`: this run's start time, the
open issues, the closed ones, the issue's body, and its comments (every page). A
read that fails ends the job red before any write, with an `::error::` line
naming it. The version before read the body and comments in one group ending in
a `printf` and called it inside an `if`, where errexit does not apply. So a 502
on either read left the run taking itself for the newest, and an older green
closed a newer red issue. The fifth review round of #2708 showed it with the
stand-in gh.

The first version let the check job fail on a red daily run; its outputs were
then empty and every red issue would have said "ended without a result",
without the findings. A review of #2708 found it, and a test now runs both jobs
with a failed job's outputs dropped.

**Reason:** GitHub raises no advisory alert for an action pinned by SHA, and the
monthly Dependabot update is no deadline (the entry above). A pull request is
held only for what it changes. An advisory published for a pin it does not touch,
or the API being down, is not its fault and would hold every pull request at
once. So those warn there and go to the daily issue. The issue is locked and read
by author id and type for the reasons the ci-red issue is: accounts outside the
repository cannot write there, and nobody else's issue with the label is taken
for the workflow's.

**Rejected alternatives:**
- The pull request's `base.sha` as the base, which the card named: on the merge
  commit it also counts every pin main changed after the branch point as touched,
  and `base.sha` is not in a two-deep clone. HEAD^1 is main as the pull request
  merges into it, as ci.yml's invisible-unicode job diffs.
- Parsing `git diff --unified=0` for the changed lines, the first version. The
  review found two ways past it, each leaving a touched pin untouched and the pull
  request green. First, git quotes a name holding a `"` or `\` and still ends its
  `+++ ` line with a tab, so the parser lost the file. Second, git counts lines on
  LF only, while Python's text mode and `splitlines()` also break on a lone CR and
  other characters, which shifted the parser's line numbers past git's. An earlier
  round had already found an added line starting with `++ ` read as a file header.
  Each fix left the next mismatch of quoting, tabs or line ends. Comparing the
  pins of the two trees reads no diff format at all.
- The report as an artifact, or the tool run again in the report job: an
  artifact needs an upload and a download action more; a second run doubles the
  calls and can disagree with the first. A job output holds the few kilobytes.
- Writing the issue from the check job: it would hold `issues: write` while it
  runs the repository's code.
- Only `affects`, or only the range check here: the card asks for both. The union
  keeps an advisory either one finds.
- A third-party scanning action: outside code in a job that reads every pull
  request, and one more pin to check.
- Advisory text (summaries) in the report: free text from outside would go into
  the issue, mentions included. The report gives the GHSA id, link, severity,
  range and first patched version, every value from outside in a code span.

**Known gap:** the version comes from the comment. When pin and comment disagree,
that is a finding of its own, but the advisories are checked for the comment's
version. A tag that starts with a version is read whole (`v2.0.0-1` gives
2.0.0-1). Only a tag that does not, such as keep-the-why's `lint-v<schema>.<n>`,
is read as its numbers after the last `-v`, which an advisory may not use. A tag
with neither form (`pkg-1.0.0-1`) is a finding, not a guess.

**Known gap:** a push to main runs the check strictly but writes no issue; its
red shows in the run list only until the next daily run reports it.

**Known gap:** GitHub keeps one waiting job per concurrency group, so when three
runs reach the report job together, the middle one's report is dropped. The
waiting job a later one displaces need not be the older run, since the queue
follows the checks' finish. When the newer of the two is dropped, the older one
writes its result, and the next run's report corrects it.

**Known gap:** a re-run starts again with a new `run_started_at` under the same
run id, so it counts as newer than runs that started before it. "Re-run all
jobs" runs the check again too, so that is right. "Re-run failed jobs" after a
red run re-runs only the report job, which failed on purpose; the check job
passed. That attempt has a new `run_started_at` but attempt 1's check outputs,
so it can supersede a run that started in between with older findings. The next
run's report corrects it. The marker on someone else's issue with the label does
not count, nor does one below a bot text's first line.

**Known gap:** a red daily run shows as a failed `action-advisories-report`, not
a failed check job. The check job's log and summary are still where the findings
are.

**Known gap:** the `uses:` reader is line-based. A `uses` in a flow mapping
(`{uses: ...}`) or a `uses:` line inside a block scalar is misread. A test holds
the pins to the strict YAML reader's, for the files that reader parses.

**Known gap:** without a token, 60 requests an hour; a run makes about 50.

**Known gap:** a pull request that adds a copy of a vulnerable pin is held for
every copy of it, the old ones included, since the copies cannot be told apart.

## Changes under `.github/` and `deploy/` need the owner's review through CODEOWNERS; the rest of the repository has no code owner

**Id:** c10fc15f-9f4a-42e2-ac00-a40df74ba0c5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-vg3v6am802q5 and the owner's decision, 2026-12-14; `.github/CODEOWNERS`
**Revisit when:** "Require review from Code Owners" is switched on or off in main's branch protection, the owner's review holds pull requests up for long, workflows or deploy files move out of `.github/` or `deploy/`, or another path comes to run with the repository's secrets or write permissions
**See:** process.md#dependabot-updates-the-pinned-actions-once-a-month-in-one-grouped-pull-request-the-pip-locks-stay-with-pip-audit — 21b58c4f-fa1b-4404-96d3-3beb79071086 — as of 2026-12-14

`.github/CODEOWNERS` names the owner's GitHub account as code owner of two
paths only: `/.github/` (the workflows, the composite actions,
`dependabot.yml` and the CODEOWNERS file itself) and `/deploy/`. A pull
request that touches either one requests the owner's review. Every other path has no
code owner and keeps the agents' normal review flow (the entry on approvals
from agents of two vendors).

**Reason:** the workflows and the deploy files run with the repository's
secrets and write permissions; a change there reaches further than a change
to the code the workflows test. Everything else stays with the agents' reviews,
so the owner is not on the path of every pull request.

**Rejected alternatives:**
- CODEOWNERS for the whole repository: every pull request would wait on one
  person.
- No CODEOWNERS: a workflow or deploy change would need only the usual reviews,
  like any other change.

**Known gap:** the file alone only requests the review. A pull request waits
for the owner's approval only once "Require review from Code Owners" is on in
main's branch protection. That switch is the owner's, is set in the
repository's settings and not in this repository's files; until it is on,
the agents' approvals and `ci-ok` are enough to merge a change under
`.github/` or `deploy/`.
