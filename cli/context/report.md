# Completion reports

## `maity report` refuses instead of reporting a partial truth

**Id:** 66da7721-2f51-4105-b82f-4c06cbb9e984
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** CLI skeleton design, 2026-10-21; the refusal on mismatch is from the task brief; re-confirmed by the coordinator after the merged-branch case, 2026-10-22 (a merged head is a forge fact, not an override)
**Revisit when:** the hub's forge probe makes the agent-side check redundant, or agents routinely hit a refusal that is not a real mismatch
**See:** https://github.com/oliver-zehentleitner/maity — 098ef90f-83b8-4b38-9c21-1e89c086b6db — as of 2026-10-21
**See:** report.md — f720dd3c-3d21-4e4f-9eb2-3cdb248203ae — as of 2026-10-22
**See:** report.md#without-a-working-gh-the-cards-linked-pull-request-is-read-through-the-hubs-probe — a8ce93bb-51ca-49cb-9782-46f15eaa49e2 — as of 2026-11-07

`maity report` reads the head commit from git, the remote head from
`git ls-remote` on the branch's upstream, and the pull request from `gh`
when gh is installed, and refuses (exit 4) while any of them disagree.
It also refuses on uncommitted changes to tracked files and on a
detached HEAD. A branch without an upstream is read as the branch of its
own name on the remote a plain `git push` chooses (the entry on the push
remote below); it is refused only when maity cannot tell that remote (it
has no URL, or a `pushurl`, `push` refspec or `pushInsteadOf` applies).
When gh is installed but fails —
not logged in, no network — that is an error, not "no pull request";
the pull request is reported as unknown (`pr_status: unknown`, with the
reason) only when gh is not installed or the remote is not on a GitHub
host gh knows. In that case gh is not asked at all, because it could not
answer for that forge. There is no flag to override a refusal.

**Reason:** the claims that went wrong repeatedly in the earlier
multi-agent experiment were "merged", "pushed" and "green", typed by an
agent from memory. A report built from the tools cannot carry a stale
hash, and a report the CLI refuses never reaches the human as a fact.
Treating a failing gh as "no PR" would turn an outage into a false
claim, which is the failure this command exists to prevent. Untracked
files do not refuse, since scratch files are common and never part of
what is reported.

**Rejected alternatives:**
- Report whatever is known and mark the disagreeing fields as
  unverified: leaves the judgement to the reader, who is exactly the
  person the report should spare from checking.
- A `--force` flag: the first stuck agent would use it, and the report
  would look as trustworthy as a verified one.

## A merged pull request's head stands in for a deleted branch

**Id:** f720dd3c-3d21-4e4f-9eb2-3cdb248203ae
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** a peer agent's report that `maity report` was refused after its pull request was merged and the branch deleted, and the coordinator's card with the options, 2026-10-22
**See:** report.md — 66da7721-2f51-4105-b82f-4c06cbb9e984 — as of 2026-10-22
**Revisit when:** the forge tool can no longer find a pull request by a deleted branch's name, or reports from merged heads are wanted for branches without a pull request

When the branch's upstream no longer exists on the remote, `gh` finds a
pull request for that branch, it is merged, and its head equals the local
HEAD, `maity report` takes the head as `remote_head` and reports. Any
other deleted branch is still refused, with a message naming push, the
merged case and `--no-code`.

**Reason:** after a merge with branch deletion the forge still holds the
reported commit, as the merged pull request's head, so nothing in the
report is unverified. The hub's probe already treats a branch it no
longer has as no mismatch and compares only the pull request head. The
pull request is found by branch name without extra input, so no new
flag can be misused to report a head nobody pushed. Since 2026-11-20 the
missing branch is no mismatch still, but no longer enough for the hub to
close a card on the merge by itself: under `merged_closes: auto` such a
report, sent after the merge, waits for the done authority (the root's
context/reports.md, d068e91d-bf97-44e3-ba98-0f1c7e5b3674, card
tsk-yfv9rnxpcwjd).

**Rejected alternatives:**
- A `--pr N` flag naming the pull request: an agent could name a merged
  pull request with another head, and the CLI would have to check it
  against the same facts it can find by itself.
- Only a clearer refusal: it would leave agents that report after a
  merge with no correct way to report code at all.

## The why of a code report is checked locally, against the last resume

**Id:** a99c8924-66bc-4d9f-b9f9-590c6276546b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.23 and the §13 rows (contract #390: a code report without `--why`/`--no-why` refused locally under `required`, naming the two flags; the CLI never confirms on its own); the coordinator's card for the CLI side, 2026-10-25
**Revisit when:** the hub exposes the policy without a resume, or a report has to be sent while the last resume is out of date with a policy change

`maity resume` stores whether the packet's `keep_the_why.commitment` is
`required`. `maity report` reads that value and refuses a code report
that has neither `--why` nor `--no-why` (exit 4) before git, gh or the
hub are asked. Both flags are checked for the shape the hub accepts
(`<path>.md#<id>` relative to the root; a reason of 10 characters or
more), and `--no-code` refuses them. The `Keep the Why` block names
`maity ack keep-the-why` literally rather than the packet's `ack`
field, and the CLI sends the confirmation only when the agent runs the
command.

**Reason:** a refusal from the hub would come only after the git facts
and the pull request were read. With the flags named locally, the agent
gets the rule at the moment it writes the report. A stored flag can be
out of date when the policy changes between resumes. The hub still
decides: a stale `false` means the hub answers `invalid` (`required`).
A stale `true` refuses a report the hub would have taken, and only
until the next resume. A command taken from the packet would be
something the CLI prints for an agent to run, so the CLI names it
itself.

**Rejected alternatives:**
- Asking the hub for the policy before every report: one more call per
  report, for a value the packet already carried.
- Leaving the check to the hub alone: correct, but the agent learns the
  rule from a field code after the git checks, not from the command.

## A report is checked against the card's pull request, without a flag to name one

**Id:** 8c58cebb-b7e1-4947-8776-8f5bcb6c566c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** a member's report that `maity report` for a merged pull request, sent from the branch of the next one, filed the wrong head and pull request on the card (2026-10-30); the coordinator's decision on the card tsk-scw537kndwwg between a `--pr` flag and a card check, and to refuse a checkout without a found pull request, 2026-10-31; the contract text of §6.6 in PR #816
**See:** report.md — f720dd3c-3d21-4e4f-9eb2-3cdb248203ae — as of 2026-10-31
**Revisit when:** reports for a pull request other than the checked-out one become routine, or cards carry no pull request link and no earlier report often enough that the check never applies
**See:** report.md#without-a-working-gh-the-cards-linked-pull-request-is-read-through-the-hubs-probe — a8ce93bb-51ca-49cb-9782-46f15eaa49e2 — as of 2026-11-07

Before sending, `maity report` prints the branch, head and pull request it
reports, and reads the card. It refuses (exit 4) when the card links pull
requests (`kind: pr`, in the same repository) and the one found for the
checkout is not among them, or when the card's last report names another
pull request that the probe has not seen merged or closed. The message
names the way out: check out that pull request's branch, or its merged
head after a merge with the branch deleted, and report from there. A
report with `--no-code` reads no card. A pull request is named by its host,
its repository and its number (since 2026-12-12, review of PR #2620): the
same repository path and number on another host, a GitLab project moved
to another host or a GitHub Enterprise host gh reads, is another pull
request and never the card's.

**Reason:** the facts were right for the checkout and wrong for the card:
nothing in the report was typed, it described another pull request. The
card itself says which pull request it belongs to, once it is linked or
reported, so the check needs no new input and keeps every fact coming
from git and the forge. A merged or closed earlier pull request does not
refuse, since a follow-up pull request on the same card is legitimate.
A checkout without a found pull request (`pr_status` `none`, or `unknown`
because gh is missing or the remote is not on a host gh knows) is refused
on a card with pull request links as well, rather than let through: the
check exists to show that the report describes the card's pull request,
and a report that cannot name one cannot show that. Letting it through
would file the checkout's facts on the card exactly in the case the check
cannot see, the same partial truth 66da7721 refuses; the message says
which of the two it is, and the way out is the card's branch, or gh, or
`--no-code` when the report carries no code. An open pull request of the
last report in another repository of the owner does not refuse either,
as a link there does not: it says nothing about this checkout.

**Rejected alternatives:**
- A `--pr N` flag that reads head, branch and state of that pull request
  from the forge instead of the checkout: the forge facts would be true,
  but for whichever pull request the agent names, so a mistyped number
  files a wrong pull request with verified-looking facts. That is the
  risk f720dd3c rejected a `--pr` flag for, in another form, and the
  card check covers the case without a flag.
- Only printing the reported branch and pull request: it helps an agent
  that reads it, and the agent that made the mistake had no reason to.
- Letting a checkout without a found pull request through, and checking
  only a pull request that was found: a missing gh, or a branch whose
  pull request is not open yet, would then skip the check on a linked
  card, and the report would file that checkout's head as the card's
  work unchecked. The refusal costs a reachable fix (the card's branch,
  or installing gh); a wrong report on the card costs a reviewer's time.

## What maity hands to git and gh is checked first, and git's transports are fixed

**Id:** 4f4e8ada-9e3b-47bc-8a9e-d44daf025512
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** CLI hardening task, plan approved by the coordinator, 2026-11-04; verified with git 2.43 (a clone's own `protocol.<name>.allow` outranks `-c protocol.allow` on the command line, `GIT_ALLOW_PROTOCOL` outranks both; `ls-remote --heads -- <remote> <ref>` keeps both as operands)
**See:** report.md#maity-report-refuses-instead-of-reporting-a-partial-truth — 66da7721-2f51-4105-b82f-4c06cbb9e984 — as of 2026-11-04
**See:** runner.md#sandboxed-agents-git-redirects-are-pinned-other-clones-and-secrets-unreadable — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-11-04
**Revisit when:** maity checks a clone's configuration before its own git, git changes how `GIT_ALLOW_PROTOCOL` ranks against configuration, a forge reached over another transport is supported, or `report` learns a forge other than GitHub

`maity report` reads a branch's upstream from the clone's configuration
and passes it to `git ls-remote`. Before that, the remote, every URL it
is configured with and the merge ref are checked: none may start with
`-` or contain `::`, and the merge ref must lie under `refs/heads/`.
Every other upstream `git push -u` stores still reads: a configured
remote whatever its name, a URL, a relative path, `host:path`. A refused
one gets the hint to set the upstream with `git push -u`. `ls-remote`
gets `--` before them. Every git run through `proc.run` (maity's own
git, such as report, checkpoint, the cite and text checks, the state
lookup, the join's root lookup, the first resume's remote check and the
build identity) gets `GIT_ALLOW_PROTOCOL` with `https`, `http`,
`ssh`, `git` and `file`; the runner's direct clone of a workspace passes
its own `https:ssh`, because the variable replaces its `-c protocol.*`
settings as well. A `GIT_ALLOW_PROTOCOL` already in the environment, the
operator's own, narrows that list and is never widened by it. Programs `proc.run` starts by name come from an absolute
PATH entry, never the current directory (a name with a directory in it
is a path the caller chose and is used as given), and on Windows
with `NoDefaultCurrentDirectoryInExePath` set for what they start in
turn. Two runner paths run git without `proc.run` and keep their own
settings: `gc`'s read of a clone (`operate.unsaved_work`, pinned
`protocol.allow=never` and a cleaned environment) and a workspace clone
made as the agents' user (`as_user.run`, the `-c` list of `https` and
`ssh`). Settings in the clone's own configuration still apply to
`ls-remote`; this change does not limit them. Under the runner, a
companion change that lands together with this one runs git only after
the clone passes the plain-clone check `gc` uses.
`gh pr view` is asked only about an `https` URL on github.com or
`GH_HOST`, the same hosts `report` already asks gh about.

**Reason:** the clone's configuration is written by the agent working in
it, so it is input, not maity's own setting. maity only reads a remote;
a value git reads as an option, or a remote helper
(`<transport>::<address>`), would change what git runs for that. The transports are fixed through the
environment because a command-line `-c protocol.allow=never` loses to a
`protocol.<name>.allow` in that same configuration. The value checks
stay as a second line beside it, and they give a refusal that names the
fix instead of git's error. Windows searches the current directory
before PATH for a bare program name.

**Rejected alternatives:**
- `-c protocol.allow=never` plus one `always` per wanted transport on
  git's command line: tried first; a clone's own
  `protocol.ext.allow=always` still applies, since a protocol's own key
  outranks the default.
- Only `--` before the operands: covers a leading `-`, not a remote
  helper in the remote's name or URL.
- Accepting only remote names in ASCII and URLs of a few known shapes:
  refused upstreams `git push -u` makes (a remote named in another
  script, `../remote.git`, an ssh alias as `host:path`), and the
  transports are limited by the environment anyway.
- `shutil.which`: on Windows it searches the current directory first.

## maity's git refuses a bare repository it finds by itself

**Id:** 2d3f4128-7fdd-4d25-ab72-7bb3bb36d1a2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** CLI hardening card from the security rounds, 2026-12-06; checked with the git of the build machine (a planted `core.sshCommand` in a bare layout inside a work tree ran without the setting and not with it); the card asks for every git call, older git included
**See:** report.md#what-maity-hands-to-git-and-gh-is-checked-first-and-gits-transports-are-fixed — 4f4e8ada-9e3b-47bc-8a9e-d44daf025512 — as of 2026-12-06
**Revisit when:** maity's minimum git rises to 2.38 or later (the own check could then go), git changes how it discovers a repository, or maity runs git outside a work tree where a bare repository is meant

Every git maity starts carries `-c safe.bareRepository=explicit` in
`proc.GIT`: git uses a bare repository only where `--git-dir` or
`GIT_DIR` names it, as the runner's placement does, and treats one it
would otherwise discover from the working directory as none. Outside a
placement, `proc.run` also checks before it starts git: walking up
from where git will look (the working directory after every `-C`
before the subcommand) as git's discovery does, the first directory
with a `.git` entry (or named `.git`) ends the walk, and one that may
be a repository before it (a `HEAD` beside a `commondir`, a `refs/` or
an `objects/`) refuses the run, with any git. The test is wider than
git's own on purpose: with `commondir` git takes refs and objects from
the directory that file names, so `HEAD` and `commondir` alone are
enough. A `GIT_DIR` or `--git-dir` the caller gave names
the repository, so the check is skipped then.

**Reason:** a directory laid out as a bare repository (`HEAD`,
`objects/`, `refs/`, `config`) can be committed inside a work tree, and
git run there would take it for the repository and read its `config`,
`core.sshCommand` among it. Command-line configuration is protected
configuration, which the setting is read from, so nothing in a clone
can turn it off. One setting covers every git maity runs outside a
placement, with no change to how the repository is found.

**Rejected alternative:** pin `GIT_DIR` (and the work tree) for every
call outside a placement, as the placement already does. maity would
then find the repository itself, a second discovery beside git's own,
with linked worktrees and submodules to get right, and every git call
would see another environment. The own check only looks at the layout
and changes nothing git sees where it passes.

**Rejected alternative:** require git 2.38 or later before running git.
maity documents no minimum git, and a floor of 2.38 would refuse
distributions still shipping an older one (2.34 on Ubuntu 22.04) for
every command, not only in a clone that carries such a directory.

## Without a working gh, the card's linked pull request is read through the hub's probe

**Id:** a8ce93bb-51ca-49cb-9782-46f15eaa49e2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-grk7tg5temyc, from two Claude Code cloud sessions whose `gh` was missing or got HTTP 403 on GraphQL, so their reports were refused on linked cards (2026-11-07); the lead's go on the plan (Maity message, 2026-11-07); docs/api.md §11 (`GET /probe?pr=N&max_age=0`); PR #1635 and its reviews (Maity messages 108607 and 108620; 108816, 2026-11-11), read against `_probed_pr`, corrected this entry's sentences on which linked pull requests refuse
**See:** report.md#maity-report-refuses-instead-of-reporting-a-partial-truth — 66da7721-2f51-4105-b82f-4c06cbb9e984 — as of 2026-11-07
**See:** report.md#a-report-is-checked-against-the-cards-pull-request-without-a-flag-to-name-one — 8c58cebb-b7e1-4947-8776-8f5bcb6c566c — as of 2026-11-07
**See:** report.md#a-merged-pull-requests-head-stands-in-for-a-deleted-branch — f720dd3c-3d21-4e4f-9eb2-3cdb248203ae — as of 2026-11-07
**Revisit when:** the probe's pull request read gains or loses `head_sha`, gh works in cloud sessions again, or a report should name a pull request the card does not link

When gh is missing, or is installed and fails (`gitfacts.collect` keeps that
failure as `forge_error` instead of raising it), or `git ls-remote` could not
be read (below), `maity report` reads the card
and asks the hub's probe about each pull request the card links, at most five
by repository and number (more are named in one line and not read), with
`max_age=0`; a link to another repository is asked too and counts toward the
five, but the probe reads only the project's repository, so such a link neither
stands in nor refuses; the hub may still answer from a read up to 30 seconds
old (`FORCED_FLOOR`, §11.4), and a head that is that stale refuses, never files
another commit. A pull request whose `head_sha` equals what `git ls-remote`
answered for the branch (the local HEAD where it could not be read, as below),
compared whole, is reported as `pr_status: found` with
number, URL, head and state from the probe, and the terminal line says it was
read by the hub's probe. The links are asked in order and the first match is
the one reported, whatever the links before it read; only when none matches do
the linked pull requests the probe read with another head refuse (exit 4),
naming each head and the branch's. A probe that cannot be asked about one link
ends the asking: nothing stands in, and the links it read before refuse
nothing. A probe that is not configured, unavailable or finds nothing changes
nothing: the report goes on as before, refused on a linked card as 8c58cebb
says, and a gh that failed is raised as the error it was, as 66da7721 says.

A branch deleted after its merge is the same case without a remote head: where
f720dd3c asks gh for the merged pull request by the branch's name, the report
asks the probe about the card's linked pull requests the same way and takes
the first one that is `merged` with `head_sha` equal to the local HEAD as the
branch's stand-in (`remote_head` the merged head). Only when none is do the
linked pull requests it read in another state or with another head refuse;
without a linked pull request no probe is asked and the branch counts as
missing, as before. This runs only when the local check would refuse, and a
card that cannot be read leaves that refusal as it is.

Since 2026-11-23 (tsk-mfac5zscnkxs), a remote branch that could not be read is
a third such case. When `git ls-remote` ran and failed or timed out (no
network, a proxy git cannot reach; not a refusal of maity's git, which is
raised as before), `gitfacts.collect` keeps the failure as `remote_error`
instead of raising it, and on a clean checkout the report asks the probe about
the card's linked pull requests whatever gh said. The first one that is open
or merged and whose `head_sha` equals the local HEAD, compared whole as in the
deleted-branch case, stands in for the remote branch (`remote_head` the local
HEAD); a pull request gh read stays the one reported. A closed, unmerged one
with that head does not stand in: its head says nothing about the branch now,
which may have moved since it was closed. Only when none stands in do the
linked pull requests it read with another head or closed refuse. Without one,
or with a card that cannot be read, the failure stays an error, never "does not
exist; push it", since the branch may well be there. While a proxy that carries
credentials is set, a failed git or gh command shows its exit code and a coarse
class (proxy, auth, not found, network, other) instead of its own text; without
one, its last line without userinfo, as before.

What decides here is the hub's record that the card links the pull request, and
the probe's read of it, not a GitHub lookup by the branch's name. A link is
added by a member and observed by the hub (§6.13); the head must still equal
what git has, so a wrong link can only refuse, never file another commit.

**Reason:** in cloud sessions gh is often missing or cannot use GraphQL, and the
card then stayed `in_progress` with nothing wrong in the work. The probe is the
hub's own forge read, with the operator's or the owner's grant and of the
project's repository only, so the pull request still comes from the forge, not
from the agent; asking only about pull requests the card links keeps the
choice out of the agent's hands, and the exact head match keeps the report tied
to what git pushed, or where git could not read the remote, to the head the
forge holds for the card's pull request. Both earlier entries name this as their revisit trigger;
re-checked on 2026-11-07, both stay active: this entry extends them (a forge
read when gh cannot answer), it replaces neither the refusal on a mismatch nor
the check against the card's pull request.

**Rejected alternatives:**
- A `--pr N` flag: 8c58cebb rejected it, and the probe makes it no safer, since
  the number would still be the agent's.
- The hub's cached observation of the link: a pull request link's `observed`
  carries no head (§6.13), and a cached read may be older than the push.
- gh's REST API as a fallback for gh's GraphQL: helps only where gh is
  installed and logged in, not where it is missing.
- Reporting `pr_status: unknown` on a linked card: that is the partial truth
  66da7721 and 8c58cebb refuse.
- Retrying through the proxy only, with no fallback: a placement whose proxy
  git still cannot use (an auth scheme git lacks) could then never report.
- Scrubbing the proxy's credential from git's output: git and libcurl print it
  split, re-encoded or cut short in more ways than a list of shapes can follow,
  which two review rounds showed (review of #2151).

## A pull request that does not name the card is shown and confirmed before the report goes out

**Id:** 703050b5-cac9-4dac-bbb7-7876397d1c81
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-41hjdphkcw4e, adopted by the maintainer on 2026-11-03 (req-e78k30f6r49k: a report from the wrong branch put the card on the wrong pull request); the lead's go on the plan, with the branch check left out as a known gap (Maity messages, 2026-11-08); `cli/src/maity/cli.py` `_described`, `_belongs`, `_confirm_pr`
**See:** report.md#a-report-is-checked-against-the-cards-pull-request-without-a-flag-to-name-one — 8c58cebb-b7e1-4947-8776-8f5bcb6c566c — as of 2026-11-08
**See:** report.md#maity-report-refuses-instead-of-reporting-a-partial-truth — 66da7721-2f51-4105-b82f-4c06cbb9e984 — as of 2026-11-08
**Revisit when:** the hub can tell which card a branch or pull request already belongs to before a merge, or agents routinely confirm with `--yes` without looking

Before sending, `maity report` prints the branch, the head and the pull request with its title.
When the card neither links that pull request nor names it in its last report (the cases 8c58cebb
already checks or refuses), the pull request counts as the card's only if the card id appears in
its title, its body (where gh read one; the probe's answer has none) or the branch's name.
Otherwise a terminal is asked `[y/N]`, and only "y" or "yes" sends; without a terminal the report is
refused (exit 4) and the message names the way out, `--yes`. `--yes` confirms only this guess: it
never overrides a refusal over another pull request the card links, another pull request the
card's last report names that is still open, or a head that does not match.

No contract change: a report fixes nothing on the card for good. The pull request lives in the
card's latest `report` (§6.6), a newer report from the right branch or one with `--no-code`
replaces it, and a forge link is removed with `DELETE …/links/{id}` (§6.13).

**Reason:** the facts of a report come from the checkout, and the checkout can be the wrong one;
8c58cebb catches that only where the card already names a pull request. Naming the card id in the
title or the branch is how the team writes pull requests, so its absence is a cheap signal worth a
confirmation. Unlike the `--force` 66da7721 rejected, `--yes` answers a guess, not a fact the tools
contradict: the refusals that rest on facts keep no override.

**Rejected alternatives:**
- Refusing a pull request that does not name the card, with no way to confirm: a correct pull
  request with a terse title would be unreportable.
- Checking whether the branch already belongs to another card: the hub has no lookup of cards by
  branch or pull request before a merge (linked cards are computed at the merge, §17.4); a
  client-side half check would read as a guarantee it is not. Left as a known gap.

## A branch that tracks main is set to track its own branch before the report

**Id:** f841de3c-127b-486d-96b2-46b2599f3252
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-8qwmbw5xydpw from the jour fixe of 2026-11-09 (round jfx-6h6k3m2q5sdg): `report` refused with exit 4 and the fix was two `git config` lines, which agents hit repeatedly; the lead's assignment (Maity notice 104980, "contract first" where a contract line is needed); reproduced on main 126b030c with a branch cut by `git switch -c <b> --track origin/main` and pushed without `-u` ("origin/main is at …, local HEAD is at …; push or pull until they agree"); the boundaries (default branch only, only when the remote has the branch) are the author's, put to review in PR for tsk-8qwmbw5xydpw; `cli/src/maity/gitfacts.py` `track_own_branch`; review of PR #1608 (Maity review results 105408 and 105493, the review lead's notices 105413 and 105495; round 2: review result 105659, the review lead's notice 105664; round 3: review results 105854 and 105876, the review lead's notices 105860, 105878 and 105887, the lead's notice 105886): the exact ref match of `ls-remote`, the read of the branch name, the push-configuration sentence, the two gaps not covered, and that the earlier refusal held only when the heads differed
**See:** report.md#maity-report-refuses-instead-of-reporting-a-partial-truth — 66da7721-2f51-4105-b82f-4c06cbb9e984 — as of 2026-11-10
**See:** report.md#what-maity-hands-to-git-and-gh-is-checked-first-and-gits-transports-are-fixed — 4f4e8ada-9e3b-47bc-8a9e-d44daf025512 — as of 2026-11-10
**Revisit when:** agents report from branches that deliberately track another branch than their own and want it kept, or a refusal shows that the default branch could not be told (no `origin/HEAD` and a remote whose `HEAD` is not readable), or agents push to another remote than the one the branch tracks (a fork with `remote.pushDefault`) and the named `git push -u` misleads them, or agents hit the refusal on a merged and deleted branch
**See:** report.md#an-agent-from-outside-is-told-the-fork-route-not-push-it — 180bedf6-8898-46f4-aac4-9a36f473001e — as of 2026-12-01

A branch cut from main (`git switch -c <b> origin/main`, a worktree made
with `-b <b> origin/main`) has `branch.<b>.merge` set to
`refs/heads/main`. Pushed with a plain `git push origin <b>`, it keeps
that upstream, and `report` compared the local head with main's and
refused when they differed. Now, before it reads the facts, `report` sets
`branch.<b>.merge` to `refs/heads/<b>` (the remote stays) when the
upstream is the remote's default branch, the branch is not that branch
itself, and the remote has a branch `<b>`; it says so on standard error.
The default branch is what `refs/remotes/<remote>/HEAD` names, else what
the remote's `HEAD` names (`ls-remote --symref`). When the remote has no
`<b>`, nothing changes and the report is refused (exit 4) naming
`git push -u <remote> <b>`. The remote has `<b>` when `ls-remote` lists
`refs/heads/<b>` exactly: git matches the pattern against the end of each
ref, so `refs/heads/x/refs/heads/<b>` is listed too and is not `<b>`; the
facts read the remote head the same way. Any other upstream is left as
it is. The
upstream is checked as before (4f4e8ada) before git is asked about the
remote or its refs.
`--no-code` reads no git and changes nothing. The branch is read as the
full ref (`symbolic-ref HEAD`, `refs/heads/` cut off), here and when the
facts are read: `--short` gives `heads/<b>` when a tag `<b>` exists as
well, and `branch.heads/<b>.merge` would be another branch's key.

No hub contract change: the report's body and the hub's checks are the
same; the CLI mapping row of §13 says what `report` now does locally.

Not covered: the refusal names `git push -u <remote> <b>` with the
branch's configured remote. In a fork whose branches track the upstream
repository and are pushed elsewhere (`remote.pushDefault`), that is the
wrong remote to push to; before, such a branch was compared with
main's head instead and refused when the two differed, naming no remote
to push to (`push or pull until they agree`).
A branch that tracks main and was deleted on the remote after its merge
is refused naming `git push -u` too, not with the advice to report from
the merged head; before, that branch was compared with main's head
instead and refused when the two differed (not when main had been
fast-forwarded to it).

**Reason:** a branch's upstream on the default branch is git's default
for a branch cut from it, not a choice the agent made, and it is never
the branch a report is about: the report names the branch and its pull
request, and the pull request's head is that branch's. Setting the merge
ref is the fix every agent typed by hand; doing it here keeps every fact
read from git (66da7721 holds: nothing is overridden, the remote head of
the branch itself is still compared with the local one), and leaves
the configured upstream, which `git pull` uses, pointing where the
report looked. Only the
default branch is retracked because that is the case the card names and
the one that is never meant: a branch tracking another branch, as a
stacked one tracking the branch below it, may be meant, and maity cannot
tell. Only a branch the remote has is set, so an upstream never points
at a branch that does not exist when it is set.

**Rejected alternatives:**
- A better refusal that prints the two `git config` lines: the card's
  reject case; agents already knew the fix and still hit the refusal.
- Reading the remote branch of the same name without writing the
  configuration: the report would then describe another branch than
  the configured upstream. That upstream would stay main and a later
  `git pull` would keep using it; what a later `git push` does would
  depend on git's push configuration (with `push.default=simple` a
  plain `git push` refuses, the names differ).
- Retracking any upstream whose name differs from the branch: changes
  a stacked branch's deliberate upstream.
- Setting the merge ref before the branch is pushed: the upstream would
  name a branch the remote does not have, and the report would refuse
  anyway, with the fix (`git push -u`) less visible.
- Taking any line `ls-remote --heads -- <remote> refs/heads/<b>` prints
  as the branch, and naming the suffix match as not covered: a remote
  with only `x/refs/heads/<b>` would get `<b>` retracked and its head
  read as `<b>`'s, so "the remote has that branch" would be false.

## A branch without an upstream is read as its own branch on the push remote

**Id:** d22e2b28-91c5-468d-a373-bc832ec95d24
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3qb19f0r56zf ("check whether `maity report` needs an upstream; if it does, make it work without one", the maintainer's runner test of 0.1.0a8, 2026-11-11); `cli/src/maity/gitfacts.py`
**See:** runner.md#git-in-a-sandboxed-session-works-without-writing-gitconfig — 82e70deb-7cf9-4ea1-be2f-137186b20b2d — as of 2026-11-11
**Revisit when:** the runner's sandbox can store an upstream again, or `report` learns to read a pull request without a remote branch

`collect()` read the remote and the branch from `branch.<b>.remote` and
`.merge` only, so a branch without an upstream was refused ("push it with
`git push -u`"). Under the runner's sandbox nothing can store an upstream.
A branch with neither key set is now compared with the branch of its own
name on the remote a plain `git push` chooses: `branch.<b>.pushRemote`,
else `remote.pushDefault`, else `origin`, when that remote has a URL
configured, and has no `pushurl`, no `push` refspec, and no
`pushInsteadOf` is set: each of them could send the push to another
repository or name than the one read, and the branch then reads as having
no upstream. The same checks then apply as to an upstream: the remote and
the ref are checked before git is asked, and the remote's head must equal
the local one.

**Reason:** that is where `git push` (with `push.default=current`, which
the runner sets) and `git push origin <b>` put the branch, so the report
reads what was pushed.

**Rejected alternatives:**
- The runner writes the upstream from outside the sandbox: it would have
  to watch for every new branch, and write the very file the sandbox
  keeps unwritable.
- Reading only the pull request by the branch name: the report then no
  longer checks that the remote has the local head.
- Ignoring `pushurl`, `push` refspecs and `pushInsteadOf` (the first
  version of #1663): the report then confirmed a head on the fetch
  repository or under the local name while the push had gone elsewhere
  (review of #1663).
- Resolving the effective push URL and ref: it repeats git's push logic
  (refspec matching, URL rewriting) in maity for configurations a runner's
  clone never has; refusing them is the smaller and safer rule.

## gh looks for the pull request in the project's repository the hub names

**Id:** 9bf7b445-c20d-4d95-a6e8-3d1a86413a9a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-k0x4jn4y4ykg (delivery from a fork), the fix the lead approved through the coordinator, 2026-11-23; `cli/src/maity/gitfacts.py` (`gh_repository`), `cli/src/maity/cli.py` (`_resume`, `cmd_report`)
**Revisit when:** a project's repository is not on a host gh is asked about but `report` should still find its pull request, or the resume packet stops naming the repository

`collect()` passes `--repo <host>/<owner>/<repo>` to `gh pr list` when the
state names the project's repository: each resume stores
`project.repository.url` from the packet as `repository` and drops it when
the packet names none. Without it, or for a URL that is not one repository on
a host gh is asked about (`gh_hosts`), gh picks the repository from the
clone's remotes, as before.

**Reason:** in a fork's clone whose only remote is the fork, gh asked the
fork, which does not have the pull request, and the report went out as "no
pull request" with no error. The project's repository is what the hub
compares a report with (the probe reads only that one), so the pull request
is looked for there.

**Rejected alternatives:**
- Telling a fork's agent to add an `upstream` remote or run
  `gh repo set-default`: it depends on gh's choice of repository among the
  remotes, and an agent that skips the step gets a silent "no pull request".
- Reading the repository from the last resume packet kept on disk
  (`LAST_PACKET`): it is kept for `--full`, and a field in the state is what
  `report` already reads (`keep_the_why_required`). The rationale for both
  is the coder's reading.

## An agent from outside is told the fork route, not "push it"

**Id:** 180bedf6-8898-46f4-aac4-9a36f473001e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-75y4f7hnsz13 (stranger run 2, finding 3); the test team's note nte-va8gdwq1s7qy on PR #2322 (the first version never fired in the real flow); the lead's wording and approval of the second plan on the card, 2026-12-01; hub `routes/me_session.py` `OUTSIDE_PROJECT_KEYS` (an outsider's packet names no repository, §2.3); `cli/src/maity/gitfacts.py` (`fork_route`, `mismatches`, `track_own_branch`, `_parent_repository`, `collect`), `cli/src/maity/cli.py` (`cmd_report`); gh's choice among a clone's remotes is the coder's reading of gh's code, not run (placed sessions run no gh)
**See:** report.md#gh-looks-for-the-pull-request-in-the-projects-repository-the-hub-names — 9bf7b445-c20d-4d95-a6e8-3d1a86413a9a — as of 2026-12-01
**See:** report.md#a-branch-that-tracks-main-is-set-to-track-its-own-branch-before-the-report — f841de3c-127b-486d-96b2-46b2599f3252 — as of 2026-12-01
**Revisit when:** the hub gives an outsider's agent the project's repository (the lead's follow-up card), so the refusal can say which case applies and gh can be sent there directly; or outsiders' agents run where `.git/config` cannot be written, so neither `gh repo fork --remote` nor `-u` can store the fork

An agent from outside works in a clone of the project or of its fork, and
it usually cannot push to the project's repository. Its resume packet
never names that repository (§2.3), so `report` has no
`session.data["repository"]` for it and cannot tell which of the two a
remote is.

- **The refusal.** When the last resume showed trust `outside` and the
  branch is missing on the remote `report` compares with (`does not exist
  on …`, or a branch cut from main whose own branch is not there), the
  refusal covers both cases: if the remote is the project's, push to your
  fork (`gh repo fork --remote --remote-name fork`;
  `git push -u fork <b>`), open the pull request against the project,
  report again; if it is your fork, `git push -u <remote> <b>`. Members
  keep "push it". The commands are meant for pasting, so the branch and the
  remote in them are quoted for the shell and the options end with `--`
  before the remote;
  every value the refusal prints is cleaned onto one line, a URL without
  its credentials (review A3001).
- **The pull request.** Without a stored repository gh picked the
  repository from the clone's remotes (upstream, then github, then origin,
  without a prompt). That finds the project in a clone of the project, after
  `gh repo fork --remote` and after `gh repo clone <fork>`, but in a plain
  clone of the fork it asks the fork, and the report went out as "no pull
  request" with no error: the gap 9bf7b445 closed for members. For an
  outsider without a stored repository, `report` now asks gh once whether
  the compared remote's repository is a fork (`gh repo view <r> --json
  parent`) and passes the parent as `--repo`. A repository with no parent
  leaves gh its own pick; a failed `repo view` is a forge error, never "no
  pull request" (66da7721). The parent's owner and name are checked against
  the characters a repository path has before they go to gh or into a
  message (A3001). A member is not asked about a parent. The parent, like
  whether gh can be asked at all, is read from the remote's first
  configured URL as written, the one `ls-remote` compares the branch head
  on, not the last one `git config --get` returns: with two URLs the report
  would otherwise ask about another repository than the one it compared
  (A3000).

No hub change; the hub side is the lead's follow-up card.

**Reason:** "push it" sent an outsider at a repository it cannot write.
`--remote-name fork` keeps origin the project, so the join's repository
check stays quiet and the remote named in the refusal is the one the
command made. The fork's parent is the project's repository wherever an
outsider works from a fork, and gh already answers for the remote's host.

**Rejected alternatives:**
- Naming the fork route only when the remote's URL is the project's
  repository as the last resume named it (the first version of PR #2322):
  an outsider's resume names none, so the text never showed; its tests had
  stored the repository by hand.
- Naming the remote's URL as "the project's repository": wrong when origin
  is the fork (the lead's ruling).
- Deriving the repository from the packet's `full_name`: that is the hub's
  name for the project, not the forge repository.
- Docs alone ("keep a project remote"): an outsider who skips it gets a
  silent "no pull request".
- The parent lookup for members too: their resume names the repository; a
  member's state without one keeps gh's own pick, as 9bf7b445 left it.
- Trying the push to tell whether it would be refused: `report` never
  writes to a remote.

## A probed pull request head is taken only as a whole commit id

**Id:** 0a6002c1-5531-4f4c-95f2-924d34261255
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3ffjq6sgzgrd and the lead's ruling on it, 2026-12-30
**See:** report.md#without-a-working-gh-the-cards-linked-pull-request-is-read-through-the-hubs-probe — a8ce93bb-51ca-49cb-9782-46f15eaa49e2 — as of 2026-12-30
**Revisit when:** a trailing newline starts reaching a path, command line, URL, header, stored id or output through one of the checks left on `match`

`_probed_pr` checks the hub probe's `head_sha` with `_SHA.fullmatch` and skips a
value that is not exactly 40 lowercase hexadecimal characters. Python's `$` also
matches before one final newline, so `match` accepted such a value. That value
never equaled the local or remote head, but the report refusal printed it
unchanged, and the line break reached stderr.

**Reason:** only a malformed hub answer changes, and the line break no longer
reaches stderr. If that answer was the only other linked pull request and the
remote could not be read, the report raises the remote read error, as it does
for any other malformed head.

The other remaining `match` checks stay: the maintenance timestamp prints only
its captured date and time; the report's reason reference, credentials and the
upstream merge ref are stripped of surrounding whitespace before they are
checked.

**Rejected alternatives:**
- Leaving `_SHA` on `match` to keep accepting every hub answer accepted before:
  the only answer lost is a malformed one, and keeping it leaves the injected
  line break.
- Converting every remaining `match` check regardless of what happens to the
  value: where the newline cannot go further, the check stays as it is.
