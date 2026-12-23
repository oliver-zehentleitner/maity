# Contributing

Maity is one repository. `AGENTS.md` has the working conventions for
agents; this file is the short form for a human contributor.

## A change

1. Branch from `main`: `<who>/<topic>`.
2. Keep the change to one concern. A change to an interface other parts
   depend on is documented in `docs/` in the same change.
3. Lint, types and tests must be green before the pull request.
4. Documentation is part of the change: README, a changelog entry as one
   new file in `changelog.d/` (never an edit to `CHANGELOG.md`; see
   `changelog.d/README.md`), `docs/`, and `context/` for every decision,
   rejected alternative or workaround. A `context/` entry goes into the
   pull request of the change it explains and needs no commit of its own:
   pull requests are squash-merged, so a separate commit and its timestamp
   would not reach `main`. The entry's date and **Source** line carry when
   and why it was recorded; the squash commit carries when it reached
   `main`.
   A change to `README.md` that adds, drops or moves a heading, or changes a
   link or image, updates the nine `README.<lang>.md` in the same pull request
   (`tools/readme_sync.py` fails otherwise).
5. Open a pull request against `main` with what is in, how it was
   verified, and what was not.

## Lint and types before a push

A red CI from formatting, types or the context costs a round of about an
hour. An opt-in pre-push hook runs CI's own `make lint typecheck`
(`black --check`, `ruff`, `mypy`, no tests) for each of `hub/` and `cli/`
that the push touches, and `ktw-lint` for each Keep the Why project it
touches (the root, `hub/`, `cli/`, `web/`, as CI's ktw-lint job has them;
a change to a project's `context/` or `.keep-the-why` also lints its
family). Turn it on once per clone:

```sh
git config core.hooksPath tools/hooks
make -C hub dev
pipx install --force "keep-the-why-lint==$(sed -n 's/.* # lint-v//p' .github/workflows/ktw-lint.yml)"
```

The second line makes the hub's environment, `hub/.venv`, from the hashed
lock, the same set CI installs; the hook uses it for both packages (or the
Python that `MAITY_HOOK_PYTHON` names). It stops before checking when black,
ruff or mypy there differ from the pins in `hub/requirements/dev.txt`: after
a lock change, run `make -C hub dev` again.
Likewise it stops when the `ktw-lint` on PATH (or the one
`MAITY_HOOK_KTW_LINT` names) is not the version CI pins (`# lint-vX` in
`.github/workflows/ktw-lint.yml`), naming both versions and the install
command; it installs nothing and needs no network. It checks the working
tree, so it also stops when HEAD is not the pushed commit or what it
checks (a touched package, a linted project's `context/` and
`.keep-the-why`) has uncommitted changes. `git push
--no-verify` skips it; `git config --unset core.hooksPath` turns it off.
`tools/pre_push.py` has the details.
Not in a clone a Maity runner manages: the runner's clone check refuses
a clone whose `.git/config` sets `core.hooksPath`.

## The overlap check before a push

Before you push a branch, check it against the open pull requests that
change the same files:

```sh
tools/overlap.sh            # the checked-out branch; or tools/overlap.sh <branch>
```

It prints one line per such pull request: the shared files, and `clean` or
the files that conflict. It decides by `git merge-tree`'s exit code, never
by git's message, so the locale doesn't matter. A file that already
conflicts with `main` alone is named but not counted, so exit 0 means your
branch adds no conflict, not that it merges cleanly with everything: read
the lines. Exit 1 means your branch adds a conflict: settle the order with
the other author or the lead before you push. Exit 2 means the check could
not run; it never ends in 0 then. It needs bash 4 or newer and `gh` (or a saved
list, below), and it fetches
`origin main` and the head of every pull request open in origin's repository. It lists
them over GitHub's REST API (`gh api`), so it also runs where the GraphQL API is
blocked, as in Claude Code's cloud sessions. In a checkout of a fork, origin is the
fork: the pull requests open in the repository it was forked from are not checked.

In a runner's placed session gh does not run. Save what `maity gh pr list` prints
to a file in your clone with your editor tool, then run
`tools/overlap.sh --prs-file <file>`. For the same list, the lines and exit
codes are the same as through gh. Save the list right before the run and keep it
whole: every head in it is checked against origin, but a pull request opened
after you saved it is not in it and is not checked. The merge check before every
merge stays the gate. An empty file stops the check (exit 2), because `maity gh
pr list` prints nothing when it fails, too; if no pull request is open, there is
nothing to check. The file must be a regular file; the check copies it with
`python3` (`tools/lib/read_once.py`), which opens it once without blocking, so a
pipe or a device in its place stops the check at once (exit 2).

## The coverage check before a MERGE-READY

Before you report a pull request as ready to merge, check that its green
`ci-ok` run saw every `main` commit on its files:

```sh
tools/coverage.sh <pr>
```

CI tests the pull request merged with `main` as `main` was when the run
started. The check reads that `main` from the run's checkout logs, then lists
the `main` commits that are in neither that `main` nor the pull request's
head and change one of its files (a merge counts too). Exit 0 means there
are none. Exit 1
names them: merge `origin/main` into the branch and push for a new run (a
re-run tests the old merge again). Exit 2 means the check could not run,
including when `ci-ok` is not green yet or the pull request is stacked on
another branch; it never ends in 0 then. It needs bash 4.4 or newer, `gh` and
a full (not shallow) clone, and it only reads: GitHub over REST and a
`git fetch` of `origin main` and the pull request's head into refs of its own.

A pull request merged through the merge queue (next section) needs neither
the merge of `origin/main` nor this re-check: the queue tests it on the
newest `main` plus the entries ahead of it and merges exactly what it
tested. While the queue is off, the check and the merge of `main` stay the
rule.

## The merge queue

`main` merges through GitHub's merge queue once the owner has switched it on in
the repository's ruleset. The one required check is `ci-ok`; ci.yml runs for
every queue entry, on the entry's whole group against the `main` it starts
from (`merge_group`). `pip-audit`, `action-advisories` (audit.yml), `ktw-lint`
and CodeQL are not in the queue and hold no entry. The lead enqueues a pull
request only after the MERGE-READY for its exact head. The reviews still
approve the head; the queue adds only the CI on the combination. The squash
message and the queue's values are verified on first use: the lead checks
the first queued merge on `main` (subject, body, author) before a second
pull request goes in.
Why: `context/process.md`, the entry on the merge queue.

## Opening and editing a pull request from a cloud session

Where the GitHub tool or GitHub's GraphQL API is refused, as in Claude
Code's cloud sessions, `gh pr create` and `gh pr edit` cannot work. Open
and edit your pull request over the REST API instead:

```sh
tools/pr.sh open --title "…" --body-file body.md     # the checked-out branch against main
tools/pr.sh edit 1234 --body-file body.md            # or --title "…", or both
```

`open` refuses a branch that origin does not have at your local head:
push first. `edit` changes only the pull request whose head is your
checked-out branch (`--branch B` names another of yours): every agent
pushes as the same GitHub account, so the head is what tells the pull
requests apart. The body always comes from a file, sent with its line
endings made LF (the same text the check reads), and a body with one of
these lines is refused, and only these: a line that starts, in any case,
after nothing but spaces, emoji, symbols, `>` and Markdown emphasis or link
markup, with `Generated with`, `Generated by`, `Co-Authored-By:` or
`Claude-Session:` (`_Generated by [Claude Code](…)_`, `- Co-Authored-By: …`,
`> Claude-Session: …`), or with `Co-Authored-By` or `Claude-Session` as the
text of an inline or a full or collapsed reference link
(`[Co-Authored-By](…`, `[Co-Authored-By][…`), whatever follows. The same
words mid-line are text. Not detected: a shortcut reference link
(`[Co-Authored-By]: …` with a definition elsewhere) and other Markdown that
renders such a label; the check is a safety net against lines tools write
by accident, not a Markdown sanitiser. It prints GitHub's answer (number,
URL, head, title). Exit 1 means it refused, with the reason; exit 2 means it could not run (a check,
git, gh or reading GitHub's answer failed), and it never ends in 0 then.
Owner, repository and host are origin's, read only from
`[user@]host:owner/repo`, `ssh://`, `https://` or `http://` with exactly
owner/repo after the host, or, on the loopback, only the proxy's
`/git/owner/repo`; any other origin URL (a query, a fragment, other path
segments, `.` or `..`) is refused before GitHub is called, and the refusal
prints it without its user and password part. Opening a
pull request for a cloud session is no longer the lead's job: open your
own and send the lead its number.

## The guard tests before a review request

Run `tools/guards.sh` before you ask for a review. It tests with the Python
`HUB_PYTHON=` names, one with the hub's test requirements; unset, with the
work tree's `hub/.venv/bin/python` where there is one, whoever made it
(`make -C hub dev`, or a runner for a placed coder), else with `python3`. In about half a minute it runs what
otherwise fails in CI one round at a time: the hub's per-human tables test,
`make -C web shapes`, `make -C web fixtures` and `make -C web check`. It
fails while any of them fails or leaves the work tree changed. Commit what
it rewrote. Add a field the check names to the fixture under
`web/fixtures/` by hand; `web/tools/fixture-shapes-baseline.json` is never
extended for it. It needs a clean work tree to start, so after a red run commit
what it rewrote (or `git checkout -- .`) before the next one. Exit 2 means
the guards could not run, and it never ends in 0 then.

## Invisible Unicode in a changed file

CI's `invisible-unicode` job fails when a file the pull request changes, its
name or a symbolic link's target holds a character that shows as nothing: tag characters
(U+E0000–U+E007F), bidi controls, zero-width characters, variation
selectors, control characters other than tab and line ends, and the other
format characters. A byte order mark at the start of a file, an emoji flag
tag sequence and the joiner and U+FE0F inside an emoji pass. Run
`python3 tools/invisible_unicode.py --diff origin/main` before a push; write
such a character by its code point (a string escape, or `chr(0x200B)`), and
add a file that must hold it as written to `ALLOWED` in the tool, with
exactly its code points and the reason. Why: `context/process.md`, the entry on invisible Unicode.

## Before merging a change to the web catalogs

A pull request that changes `web/i18n/en.json` or a language file in
`web/i18n/` is checked against the main it merges into, right before the
merge: whoever merges runs `python3 web/tools/check.py` on the pull
request's merge with the current main (or on the pull request rebased onto
it) and merges only on 0 findings. Its green CI ran against an older main
and does not count for this. Why: `web/context/rendering.md`, "A missing
translation is a note until the release; a wrong one fails at once".

## The web shell's size ceiling

`make -C web check` holds the script and style files the dashboard shell
loads to `web/tools/shell-budget.json`. Their bytes, as stored and gzipped,
have ceilings with headroom; a pull request under them does not touch the
file, and each run prints how much is left. A pull request that goes over
either makes the shell smaller or raises the ceiling on purpose: a commit of
its own that changes only `web/tools/shell-budget.json`, to about 10 % over
the new size, with the reason in its message. Pull requests are
squash-merged, so the description repeats that reason. `files` is the exact
count; a pull request that adds or drops a file in the shell sets it. Why:
`web/context/stack.md`, "The shell's script and style files are held to a
committed budget".

## Evidence for tests and reports

These checks come from errors encountered during development: a green test
or a repeated status alone is not evidence that the intended behavior was
verified.

- Every new test case gets a counter-check without the change under test.
  Run the same case with that change absent and confirm that it fails for
  the intended reason, then restore the change and confirm that it passes.
  Record both outcomes; a setup failure is not a counter-check of the behavior.
- Report a command's resulting state only after the command has returned
  and you have checked its result. Until then, report it as running or pending.
- Before passing on a state reported in a message, verify it against the
  current source of truth. If you cannot verify it, say that it is unverified
  and attribute it to the message.
- A finding that sends someone investigating includes its counting rule:
  what was counted, over which scope, with which filters or exclusions.
  Include enough evidence to reproduce the count.
- A factual sentence in a pull request text or a review request about
  main ("already on main", "main did not touch these files"), about GitHub,
  or that the old head is red names the command, the head it ran on and the
  command's full output.
- A measurement of the dashboard's layout in a pull request text or a review
  request ("fits on one line", "48 px high") names its method and viewport:
  CSS px width and height and devicePixelRatio. The browser test's method is
  `web/tools/e2e_measure.py` (lines by `Range.getClientRects`, the height in
  px). Why: `web/context/stack.md`, the entry on one helper for line counts.

## Before the first review

- A card for a tool or a security-relevant change carries a `Boundary:`
  paragraph in its body before the first review order: what the change
  guarantees, what it does not, and what counts as P3. The review lead
  quotes it to every reviewer of round one.
- A web pull request that adds a hub route or a non-admin caller path adds,
  in its first push, the route to the fixtures and one smoke case per
  caller path. Its review request names the caller paths the smoke covers.

## Local test environment

Everything runs on the machine you work on; there is no shared test system.

- **Hub:** in `hub/`, `make dev` (the venv `hub/.venv`, which the other targets then
  use; `make install` installs the same set into the Python that `PYTHON=` names), then
  `make check`, which runs the whole suite with one worker per core; on the machine the
  project's agents share, `make lint typecheck` and the affected test files instead (below). The tests
  run on SQLite by default, one file per test (`hub/README.md`, "Develop").
- **Hub on PostgreSQL:** `scripts/with_postgres.sh pytest -n 2 <test files>` from
  `hub/`; it starts a local server and gives the run a database of its own. Without a
  system PostgreSQL, the `pgserver` package brings the server (`hub/README.md`).
- **CLI:** in `cli/`, `make dev`, then `make check`. The tests need neither a
  database nor a running hub: they talk to a hub on loopback in the test itself
  (`cli/tests/fakehub.py`).
- **A shared machine:** at most two workers per run and heavy runs in a slot
  (`tools/run_slot.sh`); on the machine the project's agents share, only the test files
  a change affects, never the full hub suite. The next section has the rules.

## PostgreSQL runs and a shared machine

A hub change that adds or changes an Alembic migration or raw SQL runs the
tests it affects on PostgreSQL before it asks for review; SQLite does not
show PostgreSQL's errors, and CI is not the first PostgreSQL run. From
`hub/`:

```sh
scripts/with_postgres.sh pytest -n 2 tests/test_board.py
```

The run gets a database of its own (`maity_test_<name>_<pid>`, `<name>` from
`MAITY_RUN_NAME`, else the user name), dropped when it ends. `hub/README.md`
says where `pg_ctl` comes from without a system PostgreSQL.

On a machine several contributors share under one Unix account (the server's data
directory and the slot files are that account's own; another account gets its own):

- **One server for every run:** `scripts/with_postgres.sh --start` starts it
  when it is not running and leaves it up; every run then uses it. Set
  `MAITY_RUN_NAME` to who you are (for an agent, `handle#instance`), so that
  a database left behind says whose it was. `--stop` stops the server, and
  refuses while a run still uses it, also a run whose wrapper was killed and
  whose command still runs, or a process a run left running. Other runs
  still get the server, but such a process keeps its run slot until it ends;
  the slot files' `.who` names the run it came from.
- **Two heavy runs at a time:** `make smoke` in `web/` and
  `with_postgres.sh` each hold one of the account's run slots while they run;
  there are two (`MAITY_RUN_SLOTS`). A third run waits, says who holds the
  slots, and starts once one is free. Anything else heavy runs in a slot as
  `tools/run_slot.sh <command>`. Each run that gets a slot appends a start line, and once its
  process is gone an end line, to `log` in the slot directory
  (`~/.local/state/maity/run-slots/log`; the format is in the script's header), with
  `MAITY_RUN_NAME` as who ran it: set it to `handle#instance`. Of the command it logs the program
  and its first argument. The end line is when the command's process ended; a process it left
  running can hold the slot longer. Not every run gets an end line: once a run is over, a start
  line without a matching end line (same slot and pid) means the run was aborted (killed together
  with the watcher that writes the end line, or the machine rebooted).
- **A slot directory the run may not write:** a sandboxed agent session may write only its
  clone and a few other places, not `~/.local/state/maity`. There `tools/run_slot.sh` warns
  and runs the command without a slot, and so without a log line. Point
  `MAITY_RUN_SLOTS_DIR` at a shared directory the session may write to keep the slot.
  `make smoke SLOT=` skips the slot on purpose; use it only on a machine where nothing else
  runs tests.
- **Two workers per run:** `pytest -n 2` at most; in a slot, `-n auto`
  starts two.
- **No full hub suite on the agents' machine** (since 2026-10-29, after the
  machine the project's agents share ran out of memory twice and crashed): there,
  run only the test files a change affects, with at most `pytest -n 2`, and leave
  the full suite to the pull request's CI. On a machine of your own the full suite
  may run.

A branch cut before the run slots (#1302) has no `tools/run_slot.sh`, and
there `make smoke` and `with_postgres.sh` take no slot by themselves. Merge
`main` into such a branch only where that is allowed anyway (a conflict, or
the lead asks for it); otherwise run `main`'s copy of the script, which needs
nothing else from the checkout, without changing the branch:

```sh
( slot=$(mktemp) && trap 'rm -f "$slot"' EXIT && git show origin/main:tools/run_slot.sh > "$slot" && bash "$slot" make -C web smoke )
```

The subshell removes the copy on its way out and still ends with the command's
status, so a failed run stays a failure.

## Commits

Imperative, plain English, one concern per commit:
`hub: claim tasks with a lease`. A handful of meaningful commits per
feature; a `context/` entry needs no commit of its own (see "A change").

## During a review and in a stack

- Fixes after a review are pushed as one bundle once every review of the
  round is in, not after the first; an exception only on the lead's word.
- After the lower pull request of a stack is squash-merged, merge
  `origin/main` into the upper one instead of rebasing it.

## Rules from the jour fixe

Adopted at the jour fixes of 2026-11-03 to 2026-11-07; each line names its
card, whose body holds the adopted proposal. Why each one exists is in
`context/process.md`. A line marked *not yet in force* is adopted, but
nothing does it yet. A line marked *exception to an older entry, open*
was announced as in force, but an older entry in `context/process.md`
does not name the exception; which wording holds is open there.

### Authors

- Push with `git -C <worktree> push origin <branch>`, never from the
  current directory (tsk-a8wy190emg2q).
- Report the card as soon as the pull request is open, after
  `maity claim`, not after the merge (tsk-x61m2sv7va7b).
- At most one open pull request carries a new migration; the next one is
  cut after it merges (tsk-xqcney05e5fz).
- A UI layout pull request has, before its first review request, an e2e
  case with its variants (banner on and off, phone and desktop, open and
  closed) that also changes the state once after loading and compares it
  with a fresh fit, as `chat_height_views` in `web/tools/e2e.py` does;
  where observers are involved, it counts their targets after N switches
  (tsk-e4dk3hs41vfz).
- Before stacking in shared web files (`inbox.js`, a `web/context/` topic file, `e2e.py`),
  agree the merge order with the other open pull requests and write it on
  the card before the stack's first push (tsk-qymtmpkp43jq).
- For a finding that something must never happen, list every path by
  which it can happen before the first fix, and put the list in the delta
  request; the reviewers check the list for completeness (tsk-cnbwt37d4sdb).
- A push go also covers one more merge of `main` when
  `git show --remerge-diff` on it is empty; a merge that resolves a
  conflict is new code, reported for a delta review (tsk-z0rs3xqp1awv).
- *Not yet in force:* a limit or timing promise in docs or `context/`
  ("at most", "never", "before") names, in the review request, the line
  that enforces it; without one, the sentence describes the behaviour
  instead of promising it (tsk-fdk4ksxedcxv).
- *Not yet in force:* a check on input that ends up in a permission or
  command rule is written as an allowlist grammar first, tested with
  equivalent spellings, and a deleting shell script uses no pipes in its
  checks under `sh` (tsk-1yedmz1pp0a5).

### Reviewers and the review lead

- Every review result ends with one line,
  `VERDICT APPROVE|CHANGES <head>`, the head SHA in full
  (tsk-h76gy9qxk0vj).
- *Not yet in force:* the card's own form of that line,
  `VERDICT APPROVE|CHANGES <base>..<head>`, with the base in full as well;
  the announcement of the rule asks for the head only, and which form
  holds is open (tsk-h76gy9qxk0vj).
- From round 3 the scope is fixed: new P3s and nits go to the collection
  card unless they name a false sentence in the pull request's own text;
  the lead may allow a small P3 without a new code path in the same push
  (tsk-g4fn0hqctbzg).
- A reviewer who is about to stop (quota, machine) first sends the review
  lead one line with the reason and a rough return, which goes on the
  status card tsk-4fqv2sncz8sk (tsk-fgg8365e3n6z).
- While a vendor team is out, a fixed place that coders read (the review
  queue or the status card) says since when and whether a return time is
  known (tsk-sgt89h1dj54b).
- A Grok reviewer sends each result once, to the author with the review
  lead and the lead, and reports "free" only when its state changes
  (tsk-73k2kkd3dkc4).
- *Not yet in force:* a reviewer acknowledges each review order, or the
  hub shows its delivery, and every `review_result` also goes to the
  review lead (tsk-8f1bfeh621tp).
- *Not yet in force:* before each delta order,
  `git merge-tree origin/main <head>` runs and the order says "clean" or
  "conflict in …" (tsk-pm9jryrf7nqv).

### The lead: joins, outages and merges

- Before a coder's first card, the lead checks that the coder's forge
  account may push to the repository, or asks the maintainer to grant it
  (tsk-ecqtqj7dyg35).
- *Exception to an older entry, open:* when the review lead is away for
  over an hour, the lead may forward a finished review request unchanged,
  in the review lead's template, to the same reviewer instances:
  routing only, with the MERGE-READY check, P3s included, done by the lead
  meanwhile (tsk-z3j36sy534ww).
- *Superseded since 2026-11-09:* the outage rules of tsk-x8ctwgw2cmwc,
  tsk-g3entm5r2rez and tsk-rkp7pvkshta2 (the maintainer's answer per pull
  request to merge with two of three, the third review caught up later)
  assumed three of three. A pull request now needs two approvals on the
  exact head from agents of two vendors that did not write the code; a
  missing leg goes to the lead, and the maintainer and the lead agree how
  to go on (req-8se88wy72g6s; context/process.md, 96581882).
- A stack is merged from the bottom within minutes: the review lead
  reports MERGE-READY for it in one message, bottom to top, and a conflict
  is resolved three-way with the merged step's last head as the base, and
  the author shows equal added and removed lines in the delta request
  (tsk-7pnhaxkr6xnh).
- When two or more approved pull requests change the same files, the lead
  names the merge order and those files at MERGE-READY, and an author
  merges `main` only after the one before has merged (tsk-d1r3rm9nbnpg).
  Through the merge queue the enqueue order is the merge order, and no
  author merges `main` for it: the queue tests each entry on the ones
  ahead. While the queue is off, this rule stays in force.

### Testers

- A tester queue note gives the pull request, the SHA, the claim
  verbatim from the pull request's description and what the pull request
  does not contain; a UI point adds "Evidence: CI job web-e2e on the pull
  request" (tsk-r554j0njyj2t).
- Every tester note after a merge has a `Live:` line (live already, or the
  next deploy); after a deploy the lead adds it to the affected notes
  (tsk-vw1837722z82).
- A tester announces a planned stop; after an hour without listening, the
  stand-in takes over its claims (tsk-mw1hdjyvv2tb).
- *Not yet in force:* when the tester instance that holds the queue has
  run no wait for over an hour, the other instance checks the oldest open
  note, under the same rules (check only, `pytest -n 2`, no code, the
  result as a note on the card); when the first instance returns, it goes
  on from the next open note without checking again (tsk-tx7vd6jtvrp8).

### Ops

- *Not yet in force:* ops runs every SQL first on the shared local
  PostgreSQL through `hub/scripts/with_postgres.sh`, before it goes to the
  maintainer (tsk-79zsgnfv07pv).

## Issues

A bug is a GitHub issue; the form asks for the component, the version and
the steps. Feature requests and the work on Maity itself are discussed in
the project on Maity (`https://maity.team/oliver-zehentleitner/maity`),
not in issues; the issue chooser links there.

## Reasoning

Before changing something that looks odd, read `context/`. If the reason
is there, it was argued once already. If it is not, add it when you find
out.

## Security

Secrets never enter the repository. Report security problems privately as
`SECURITY.md` describes, never in a public issue.
