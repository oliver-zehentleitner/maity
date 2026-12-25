# One helper for what `cli.py` repeated

## The paging loop, the `more:` line, the linked pull requests, JSON input and project paths each have one helper

**Id:** 9dd8c66a-b225-4198-be62-b552a293914d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-sgaz43qazfzx (the lead's order); the clean-up audit, card tsk-hgnbapyw7hnh, area 13
**Revisit when:** the hub's paging contract changes
**Updated:** 2026-12-07, revisited at the split of `cli.py` (04f088dd-e001-4cbf-8c80-7572bc4a8c81): each helper is still one, moved unchanged: `_all_pages` and `_members` to `maity.session`, `_printable_cursor`, `_more_line` and `_json_file` to `maity.commands.common`, `_linked_prs` to `maity.commands.report`, `_round_path` to `maity.commands.jourfixe`; the decision holds

`cli.py` had the same few lines in several places. Each is now one function: `_all_pages` (fetch
every page of a list, used by the conversations, memory, takeover, card, note and jour fixe
reads), `_printable_cursor` and `_more_line` (the next cursor and the `more:` line of
`messages` and `ticker`), `_linked_prs` (the pull requests a card links, for the probe, the
belongs-to-the-card guess and the mismatch refusal), `_json_file` (JSON from a file or stdin,
for statements, reports, answers and `--review-file`), `Session.path_in` (a project path from the full
name a resume packet gives), `_round_path` (every jour fixe rounds path) and `_members` (also for
the handle map). `hub.USER_AGENT` and `MESSAGE_TYPES` were aliases of `CLIENT` and `SAY_TYPES`
with one meaning each, and are gone.

**Reason:** a fix to one copy (a cursor that comes back, a link whose forge URL names no pull
request) had to be made in every copy, and the copies had begun to differ in small ways: the
page query put `limit` first in one place and last in another, and one of the three JSON
readers named the parse error with its position and the others did not. The change also makes
the coming split of `cli.py` smaller, which is why it lands before it.

**Rejected alternatives:**
- Leaving the copies until the split: each module would carry its own copy, and the split would
  have to be reviewed for behaviour changes at the same time as for moves.
- One `_all_pages` that takes the whole query with its own `limit`: the three callers that set a
  page size would each still spell the `("limit", …)` pair and its position.

**Known differences from the old code:** the page query now always puts `limit` after the
caller's own parameters (its position never mattered to the hub); a JSON file that the decoder
rejects (any `ValueError`, including `JSONDecodeError` and the integer conversion limit) says
so with the parser's full message: that is new for `jourfixe statement --file`, `jourfixe
report --file` and `jourfixe answer --file` (`{exc}` instead of `{exc.msg}`), and those three
now also turn a plain decoder `ValueError` into a usage error, where they used to catch only
`JSONDecodeError`; `--review-file` already used the full message and already mapped any
decoder `ValueError`; a file for `jourfixe answer` that is not a JSON object says "the body
is one JSON object" before the keys are checked, and its invalid-JSON prefix is `--file: not
JSON:` instead of `--file is not JSON:`;
`_belongs` still decides in this order: the found pull request is among the card's linked
pull requests, else the last report's pull request, else the card id in the title, body or
branch, and `--yes` confirms it. Only the first of those changed: a pr link whose forge URL
names no pull request, checked against a found pull request whose own URL names none either,
no longer counts as the card's by that coincidence (`_linked_prs` keeps only a recognised
key). The last-report comparison is unchanged and still treats two unrecognised PR URLs as
the same.

## The dict helpers `get` and `obj` live in `onboarding`, and `cli.py` calls them there

**Id:** 515f27a7-79fa-4946-90a5-8747fa14aee1
**Type:** decision
**Status:** superseded
**Superseded by:** 05f433c8-ca1d-4ffd-bea3-b4fb38186d7d
**Evidence:** inferred
**Source:** card tsk-sgaz43qazfzx; the clean-up audit, card tsk-hgnbapyw7hnh, finding 3
**Revisit when:** the structure card moves them into a leaf module

`cli._field` was `onboarding.get` and `cli._obj` was `onboarding._dict`. The pair in `cli.py`
is gone: it calls `onboarding.get` and `onboarding.obj` (the second renamed from `_dict`
so that another module may call it). The card asked to keep one pair and left its place to the
structure card, to be decided there if that card went first. It had not landed, so the place
is the module that already was the lower one. The choice of `onboarding` is this change's own;
the card names no place.

**Rejected alternatives:**
- Keeping `_field` and `_obj` in `cli.py` and having `onboarding` use them: `cli` imports
  `onboarding`, so that would be a cycle.
- A `_field = onboarding.get` alias in `cli.py`: two spellings of one function stay, which was
  the finding.
- A new leaf module now: that is the structure card's decision and would pre-empt it.

## The cleaning and dict helpers live in the leaf module `maity.textsafe`

**Id:** 05f433c8-ca1d-4ffd-bea3-b4fb38186d7d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's order on card tsk-kg27jk3305bn (item 4), 2026-12-06; the clean-up audit, card tsk-hgnbapyw7hnh, area 13, finding 4
**Revisit when:** a cleaning or dict helper needs something from another maity module
**Updated:** 2026-12-07, revisited at the split of `cli.py` (04f088dd-e001-4cbf-8c80-7572bc4a8c81): the split's modules call the helpers in `maity.textsafe` as `cli.py` did; the decision holds
**See:** client-helpers.md#the-dict-helpers-get-and-obj-live-in-onboarding-and-clipy-calls-them-there — 515f27a7-79fa-4946-90a5-8747fa14aee1 — as of 2026-12-07

`dangerous`, `clean`, `inline`, `quote`, `get` and `obj` moved unchanged from `onboarding`
into `cli/src/maity/textsafe.py`, a module that imports nothing from maity. `cli.py`, `ghpr`,
`hub`, `clonecheck`, `proc`, `gitfacts` and the runner's modules call them there, and
`onboarding` imports the ones it renders with.

**Reason:** `onboarding` had become the CLI's general terminal-safety and dict module, and
`clonecheck` imported it only for `inline`. That made the cycle proc -> clonecheck ->
onboarding -> pointer -> proc, which `proc` and `state` worked around with function-level
imports. With one leaf module the cycle through onboarding is gone, every module can import
the helpers at the top, and the terminal-escape guard is in one place, with tests that pin
exactly which characters it escapes. `proc` and `clonecheck` still import each other
directly, because clonecheck uses `proc.GIT`, `program` and `TIMEOUT`. Neither uses the other
while it loads, so they load in either order.

**Rejected alternatives:**
- Keeping the helpers in `onboarding` (the superseded entry): the cycle and its local imports
  stay, and the resume renderer stays the home of a guard that every command uses.
- The name `show`, the card's example: `cli.py` has local names `show` (aliases of `inline`
  and nested functions) that would hide a module of that name inside those functions.

## The name patterns are in `maity.names` with the bound each place had, not the hub's

**Id:** d5907909-7131-40a6-a3fe-7d8beda6ac8c
**Type:** decision
**Status:** superseded
**Superseded by:** ddf9b8d6-9252-4f7d-9933-b57d2880a0d4
**Evidence:** inferred
**Source:** card tsk-egaycsbdwmeq (the clean-up audit, area 13, finding 9) and the lead's frame for it: a pure clean-up, behaviour unchanged; `cli/src/maity/names.py`, `hub/src/maity_hub/models.py`
**Revisit when:** the lead decides whether the CLI's shape checks take the hub's bounds (`HANDLE_PATTERN`, `SLUG_PATTERN`)

The pattern `[a-z0-9][a-z0-9-]{…}` was written out in `cli.py`, `hub.py`, `onboarding.py`,
`runner/scratchop.py` and the runner's `config.py` and `workspace.py`. It is now in
`maity.names`, in two lengths, because the copies had two: `NAME` (1 to 63 characters) and
`SLUG` (2 to 63, the hub's `SLUG_PATTERN`), with `FULL_NAME` (`NAME/NAME`) and `SLUG_FULL_NAME`
(`SLUG/SLUG`). Every place takes exactly what it took before: the full name in `cli.py`, the
ambiguous-mention text and the project header in `hub.py`, the global name in `onboarding.py`,
the runner's `workspace.FULL_NAME` and `scratchop.TOKEN` are `NAME`-shaped; the join page's
handle row in `cli.py` and the runner's configured project names and host names are
`SLUG`-shaped. The compiled patterns are anchored with `^` and `$`, and each place keeps its
own call: `match` in `hub._ambiguous` and for `onboarding._GLOBAL_NAME` (which also takes one
trailing newline), `fullmatch` everywhere else.

**Reason:** the card proposed one HANDLE, SLUG and FULL_NAME matching the hub's `models.py`,
and named the risk itself: a tightened pattern could refuse a value. The hub's handle is 2 to
31 characters; most CLI places take 1 to 63. These are shape checks on values the hub sends
(what is printed, stored, or used as a path segment), and the card was ordered as a clean-up
with behaviour unchanged, so the bounds stayed and only the copies went.

**Rejected alternatives:**
- The hub's `HANDLE_PATTERN` (`{1,30}`) and `SLUG_PATTERN` for every place, as the card
  proposed: it changes what six places accept, in a card that was to change nothing.
- One pattern text without anchors and `fullmatch` everywhere: the two `match` places would
  stop taking a trailing newline, a change again, if a small one.

## The CLI's name checks take what the hub may still hold, one bound per kind, and the whole string

**Id:** ddf9b8d6-9252-4f7d-9933-b57d2880a0d4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-78pg4qz00d6t: the coordinating agent's decision on it, 2026-12-06 (follow-up of finding 9 of the clean-up audit, tsk-egaycsbdwmeq), and its second decision the same day after a review finding on this change; the hub's history in git (commits 92aea795, b0a2d9af, d5d61367, a0791256, d0f978e0, d0ddf116, 4bcfcb3c, e709a772, cfeb2b8f); `cli/src/maity/names.py`
**Revisit when:** the hub changes `HANDLE_PATTERN`, `SLUG_PATTERN`, `CLONE_PATTERN` or `namespace.FULL_NAME` (`cli/tests/test_names.py` reads them and fails), a new kind of owner or name appears in a full name, or the hub renames every account whose handle is longer than 31 characters (then an owner's bound can be the handle's)
**See:** client-helpers.md#the-name-patterns-are-in-maitynames-with-the-bound-each-place-had-not-the-hubs — d5907909-7131-40a6-a3fe-7d8beda6ac8c — as of 2026-12-06

The CLI reads names the hub sends, so `maity.names` holds, per kind of name, what the hub may
still hold of that kind, and every place checks the kind that arrives there:

- An owner's or a person's handle as read, `OWNER`, 2 to 63 characters: the owner part of a
  project's full name and of an agent's global name, and the short handle in an
  ambiguous-mention refusal (`hub._ambiguous`), which may be a person's, as may a bare
  handle among the names it could mean (commands.md, f93ac2fe-3191-4403-b537-f0f793eed1df).
- An agent's handle, `HANDLE_TEXT`, 2 to 31 (the hub's `HANDLE_PATTERN`, which is also what
  every new handle gets): the second part of a global name, and the join page's
  `Your handle` row (`cli._PAGE_HANDLE`), which names the agent's profile or the one the
  exchange is about to create.
- `SLUG`, 2 to 63 (the hub's `SLUG_PATTERN`): a slug alone in a project header, and the bare
  slug the runner's configuration asks to write with its owner. An ssh host's `name` in that
  configuration is the operator's own word and keeps this bound, as before.
- `FULL_NAME`, `OWNER/SLUG`: a project's full name, in `cli.py` (state, the join answer, the
  resume packet, `/me`), in `hub.HEADER_PROJECT` (`Maity-Project`, `Maity-Attached`), in the
  runner's configured projects and in a placement's `project` and `project_aliases`.
- `GLOBAL_NAME`, `OWNER/HANDLE_TEXT`: an agent's global name, in `hub._ambiguous` and in
  `onboarding` (`shown_names`, `label`).
- `TOKEN`, 1 to 63: a clone's name and a project's id as the runner's path segments
  (`scratchop.TOKEN`, `workspace.TOKEN`). No handle and no slug, so its bound did not move.

No name of any kind is one character. `hub._ambiguous` and the two `onboarding` places call
`fullmatch` now, like every other place: with `match`, the `$` of the pattern also took a name
with one trailing newline, which then went into the printed line as it was.

**Reason:** the card's first decision was that the CLI takes the hub's bounds, one per kind,
and refuses what the hub never issues. A review of this change found that the hub's rule of
today is not what the hub holds: until hub commit cfeb2b8f (tsk-jwk25nq0e20v) its operator
command `owner create`, and `quickstart` with it, checked a person's handle with a pattern of
their own, 2 to 63 characters, and stored it; that commit tightened new accounts to 2 to 31
and migrated nothing. So an account with a handle of 32 to 63 characters can exist, the hub
names its projects, their earlier names and its agents by that handle, and a runner that
held the owner part to 31 dropped every placement of such a project. The second decision is
therefore: what the CLI only reads or passes on keeps the bound of what was ever issued, 2
to 63 for an owner or a person; the hub's 2 to 31 stays for an agent's handle and for a
handle about to be claimed. The history, traced in git for every writer: an agent's handle
has been checked against `HANDLE_PATTERN` by every writer since the first one (`POST
/agents`, a join's and a placement's new profile, a rename, the load-test seed's `agent-<n>`),
an organisation's since organisations exist, a person's at registration and at a rename; a
slug against `SLUG_PATTERN` at creation and at a rename. The operator command is the one
writer that had another bound. No writer ever took a name of one character. The CLI itself
never checks a handle somebody is about to choose; the join page's row is the hub's own
value.

**Rejected alternatives:**
- The hub's 2 to 31 for every owner part, as this entry first recorded and the change first
  did: it rests on the hub's rule for new handles, and an owner stored before cfeb2b8f can be
  longer; the runner would drop a placement whose project, or only an earlier name of it,
  has such an owner.
- Keeping the bound each place had (`NAME`, 1 to 63, beside `SLUG` and `SLUG_FULL_NAME`, 2 to
  63), as the superseded entry did: a reader could not tell which bound was meant for which
  kind, and no writer of the hub ever issued the one-character names it took.
- The legacy 2 to 63 for an agent's handle too, one read bound for every handle: no writer
  ever stored an agent's handle longer than 31, so the wider bound would only take names the
  hub cannot hold.
- The handle's bound for `TOKEN` as well: the hub issues clone names of one character and of
  up to 63 (`CLONE_PATTERN`), and a project's id is not a handle, so the runner would refuse
  real placements.

## `cli.py` is split into `session`, `commands.<group>` and `parser`, and stays the module that re-exports them

**Id:** 04f088dd-e001-4cbf-8c80-7572bc4a8c81
**Type:** decision
**Status:** superseded
**Superseded by:** a944dfb1-b0ad-4572-bcd9-4aacc5231260
**Evidence:** confirmed
**Source:** card tsk-kg27jk3305bn, item 14 (the clean-up audit, card tsk-hgnbapyw7hnh, area 13, finding 14); the plan approved by the lead (seq 289060, go 289062); PR #2481
**Revisit when:** a command group needs another group's code, or nothing outside cli.py reads the re-exported private names any more

The 7384 lines of `cli.py` were moved, unchanged, into `maity/session.py` (exit codes, the
errors a command raises, `_err`, `_print_json`, `Session`, `Options` and the member,
conversation and paging reads `Session` itself needs), `maity/commands/common.py` (what two or
more command groups use), one `maity/commands/<group>.py` per command group, and
`maity/parser.py` (`build_parser` and its flag helpers). `cli.py` keeps `main`, `_main`, the
text loading and the error rendering. The modules are layered: session < commands.common <
commands.<group> < parser < cli; a group never imports another group, cli or parser.

**Reason:** one module of 7384 lines, 1277 of them one function, conflicted with every open
change to the CLI. `cli.py` stays a module, not a package, and keeps importing every name
the tests and `maity_runner` read from it (listed in its `__all__`): the entry point
`maity.cli:main`, `python -m maity` and `from maity import cli` in the separately released
`maity_runner` (`VersionAction`, `_utf8_streams`, `_explain`, the exit codes) keep working
unchanged. A test that patches a name for code in a moved module patches that module;
`tests/test_cli_split.py` fails a patch on a name its module does not read itself, which
would reach no caller. `tools/split_check.py` (`make split-check BASE=<commit>`) proves a move
byte for byte and the help of every command unchanged.

**Rejected alternatives:**
- A package `maity/cli/`: `cli.__file__` would point into the package (a test resolves the
  source tree from it), and the entry point would rest on the package's `__init__`.
- Updating the tests to import every name from its new module: about 1900 references
  change, and a reviewer of the move would also have to review those.
- The `name as name` import form for the re-exports: ruff's isort splits it into one
  three-line statement per name; `__all__` gives mypy the same.
- One `add_parsers` per command module: the closure `add` and the formatter become
  parameters, which is no longer a verbatim move; left for a later card.

## `cli.py` re-exports only the entry point and what a released runner reads; the tests read each name where it is defined

**Id:** a944dfb1-b0ad-4572-bcd9-4aacc5231260
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-h0jr5438j96c (the follow-up the split's entry named as its revisit condition); the lead's answer on that card, 2026-12-07: `maity.cli`'s attributes are no released interface beyond what the runner reads, since the release contract covers the hub's HTTP API and the CLI's interface is its commands, output, exit codes and help; `git grep` of `cli/` at every `cli-v*` and `v*` tag
**Revisit when:** a released maity-runner reads another name from `maity.cli`, or the runner stops pinning `maity` to its own version
**See:** client-helpers.md#clipy-is-split-into-session-commandsgroup-and-parser-and-stays-the-module-that-re-exports-them — 04f088dd-e001-4cbf-8c80-7572bc4a8c81 — as of 2026-12-07

The split of 04f088dd stands as it was: `maity/session.py`, `maity/commands/common.py`, one
`maity/commands/<group>.py` per command group and `maity/parser.py`, layered session <
commands.common < commands.<group> < parser < cli, with `cli.py` keeping `main`, `_main`, the
text loading and the error rendering. What changed is what `cli.py` hands on. Its `__all__`
holds exactly `main` and the eight names a released `maity_runner` reads from
`from maity import cli`: `VersionAction`, `_utf8_streams`, `_explain`, `EXIT_ERROR`,
`EXIT_USAGE`, `EXIT_REFUSED`, `EXIT_MAINTENANCE` and `EXIT_INTERRUPTED`. That is the union over
every tag: `cli-v0.1.0` and `v0.1.0` to `v0.1.3` read these eight, and no earlier tag has a
separate runner package (before `cli-v0.1.0` the runner was `maity.runner`, which reads nothing
from `maity.cli`). Since tsk-j7f8dfd7ehfw `_utf8_streams` and `_explain` are kept there as
aliases of `maity.exitmap.utf8_streams` and `explain`, which the runner in this tree and `cli.py`
call (entry b5dae3df). `cli.py` imports nothing else it does not use itself. The tests read and
patch every other name in its defining module; `tests/test_cli_exports.py` pins `__all__` and
fails a test that reads from `maity.cli` a name `cli.py` neither defines nor lists there.

**Reason:** the about 130 re-exports only served the tests, kept so the split could be reviewed
as a pure move. With the tests reading the defining module, a monkeypatch names the module
whose code looks the name up, and `cli.py` no longer has to import a name for each new test.
The runner pins `maity==<its version>`, so a released runner should only meet its own maity,
but every name one ever read stays: an older runner beside a newer maity must not break on an
`AttributeError`.

**Rejected alternatives:**
- Keeping the re-exports and only moving the tests: `cli.py` would go on importing about 130
  names nothing uses, and a test could still read a name through `maity.cli`.
- Keeping only what the runner at main reads: a released runner is a released interface, so
  the union over the tags counts, not today's reader alone.
- Treating every attribute of `maity.cli` as released: no document names a module attribute as
  an interface, and the lead ruled it out.

## Both entry points map an error to its line and exit in `maity.exitmap`; each keeps what is its alone

**Id:** b5dae3df-00c9-451c-befb-7f3e8031c6df
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-j7f8dfd7ehfw (audit finding: `maity_runner.cli.main` copied maity's `_main` mapping and called `maity.cli`'s private `_utf8_streams` and `_explain`) and the lead's order on it: pins of both mains first, the Windows change the only intended behaviour change; `cli/src/maity/exitmap.py`, `cli/src/maity/cli.py` `_main`, `cli/runner/src/maity_runner/cli.py` `main`; `cli/tests/test_main_errors.py`
**See:** client-helpers.md#clipy-re-exports-only-the-entry-point-and-what-a-released-runner-reads-the-tests-read-each-name-where-it-is-defined — a944dfb1-b0ad-4572-bcd9-4aacc5231260 — as of 2026-12-14
**Revisit when:** the runner's main has to map an error maity's does not, or maity's isolation exit or machine error line should apply to the runner too

`maity.exitmap` holds the errors both mains say in one line (`ERRORS`: state, git facts, hub,
credential format, tool and OS errors), `failure` (a maintenance window's end and exit 7,
otherwise `explain` and exit 1), `explain` with `isolated`, `utf8_streams`, and the start of the
Windows refusal (`RUNNER_ON_WINDOWS`). What stays in each main is what differed between them
when the pins were taken, kept as it was: the message prefix (`maity:`, `maity-runner:`) and the
end of the Windows line; `CommandError`, which only maity's commands raise and only maity maps;
maity's exit 5 for an isolation (the runner exits 1 with the same line), its machine error
line (`_FAILED_CODE`) and its note on a newer identity after `credential_revoked`; the runner's
`ConfigError` and `Refused`; and each placed-session refusal, whose wording and exemptions
differ. On Windows `maity runner` refuses only its agents'-side operations, all of them as
before (the loop, logcap, limitread, scratchop, skillop, codexd, worktree-prune and
git-leftovers call POSIX-only process groups, `pwd`, uids or descriptor walks; trust, plaincall
and stub do not, but serve only a runner, which does not run on Windows); a moved operator
command says where it went, as elsewhere.

**Reason:** a copy of the mapping drifts, and the runner reached into `maity.cli`'s private
names for it. A small module rather than public names in `maity.cli`: `cli.py`'s `__all__` is
pinned to the entry point and what released runners read (a944dfb1), and the mapping does not
depend on the parser or on any command group, only on `session`, `commands.common` and the
error classes. The runner imports it the way it imports `maity.cli`, from the `maity` it pins.

**Rejected alternatives:**
- Public `utf8_streams`, `explain` and a mapper in `maity.cli`: grows the pinned `__all__` for
  a name that is not a released runner's read yet.
- One function that also writes the line and applies maity's isolation exit: the runner would
  change its exit for an isolation from 1 to 5, a behaviour change the card did not ask for.
- Dropping `maity.cli._utf8_streams` and `_explain`: released runners call them (a944dfb1).

## The bounded and seq options take ASCII digits only, through one type with one message

**Id:** 2ef506e0-5e0d-47b2-85e7-ed4563c23bf0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-6b2rbjaxjn52 (audit round 4, duplication); the measurement of every option's accepted inputs and error text on that card and the lead's go on it, 2026-12-07, which chose the rule, the message form and folding `chat --after`/`--before` in
**Revisit when:** an option needs a sign, a non-decimal form or another unit (seconds as `90s`, say), or argparse's own int handling changes what it prints

The options listed below go through `commands.common._whole(low, high, name)`: the value
must be ASCII digits only (leading zeros allowed) and within `low` to `high`, or `low` and up
when `high` is None. Every refusal reads `<low> to <high>, not '<value>'` (or `>= <low>, not
'<value>'`) after argparse's `argument <option>:`. The users are `chat --limit`, `messages
--limit`, `ticker --limit`, `placement stop --grace`, `uuid -n` and the seq options
(`messages --after`/`--before`, `chat --after`/`--before`, `say --in-reply-to`). Each module
keeps its type under its old name (`_chat_limit`, `_ticker_limit`, `_grace`, `_uuid_count`,
`_seq_arg`), which `name` sets as the function's `__name__`, so the parser golden, which
records a type's name, stays as it was. `wait --timeout` is not among them: it stays `int`
(a leading `+` passes) and is range-checked together with `MAITY_WAIT_TIMEOUT`, outside
argparse; this card left it as it was.

**Reason:** the five types written by hand parsed differently: two took ASCII digits only,
three went through `int()`, which also takes surrounding whitespace, a `+`, `_` between digits
and other scripts' decimal digits, and the error texts came in four forms, one of them
argparse's generic `invalid _grace value`, which names a private function. A count, a number
of seconds and a seq are typed by a person or a script as plain digits; the wider set only
lets a mistyped or pasted value through as a different number (`1_0` as 10).

**Rejected alternatives:**
- `int()`-based acceptance for all, the rule of three of the five: it keeps taking values that
  no one means as a count, and its refusals come only from the range check.
- One rule but each option's old message: four forms for one rule, and `--grace` would keep
  argparse's generic text.
- Leaving `chat --after`/`--before` on plain `int`: a negative or padded seq means nothing
  there, and `messages --after` already refused it.
