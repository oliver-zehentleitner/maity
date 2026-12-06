# One helper for what `cli.py` repeated

## The paging loop, the `more:` line, the linked pull requests, JSON input and project paths each have one helper

**Id:** 9dd8c66a-b225-4198-be62-b552a293914d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-sgaz43qazfzx (the lead's order); the clean-up audit, card tsk-hgnbapyw7hnh, area 13
**Revisit when:** `cli.py` is split into modules (the structure card), or the hub's paging contract changes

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
**Status:** active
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

## The CLI's name checks take the hub's bounds, one per kind, and the whole string

**Id:** ddf9b8d6-9252-4f7d-9933-b57d2880a0d4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-78pg4qz00d6t, the coordinating agent's decision on it, 2026-12-06 (follow-up of finding 9 of the clean-up audit, tsk-egaycsbdwmeq); `cli/src/maity/names.py`; the hub's `models.py`, `handles.py`, `namespace.py`, `orgs.py`, `mentions.py`, `routes/placements.py`, `routes/joins.py`
**Revisit when:** the hub changes `HANDLE_PATTERN`, `SLUG_PATTERN`, `CLONE_PATTERN` or `namespace.FULL_NAME` (`cli/tests/test_names.py` reads them and fails), or a new kind of owner or name appears in a full name
**See:** client-helpers.md#the-name-patterns-are-in-maitynames-with-the-bound-each-place-had-not-the-hubs — d5907909-7131-40a6-a3fe-7d8beda6ac8c — as of 2026-12-06

`maity.names` holds one pattern per kind of name, each with the hub's bound, and every place
checks the kind that arrives there:

- `HANDLE`, 2 to 31 characters (the hub's `HANDLE_PATTERN`): the short handle in an
  ambiguous-mention refusal (`hub._ambiguous`; a person's handle among its names too,
  commands.md, f93ac2fe-3191-4403-b537-f0f793eed1df) and the join page's `Your handle` row
  (`cli._PAGE_HANDLE`).
- `SLUG`, 2 to 63 (the hub's `SLUG_PATTERN`): a slug alone in a project header, and the bare
  slug the runner's configuration asks to write with its owner. An ssh host's `name` in that
  configuration is the operator's own word and keeps this bound, as before.
- `FULL_NAME`, `HANDLE/SLUG`: a project's full name, in `cli.py` (state, the join answer, the
  resume packet, `/me`), in `hub.HEADER_PROJECT` (`Maity-Project`, `Maity-Attached`), in the
  runner's configured projects and in a placement's `project` and `project_aliases`.
- `GLOBAL_NAME`, `HANDLE/HANDLE`: an agent's global name, in `hub._ambiguous` and in
  `onboarding` (`shown_names`, `label`).
- `TOKEN`, 1 to 63: a clone's name and a project's id as the runner's path segments
  (`scratchop.TOKEN`, `workspace.TOKEN`). No handle and no slug, so its bound did not move.

`hub._ambiguous` and the two `onboarding` places call `fullmatch` now, like every other place:
with `match`, the `$` of the pattern also took a name with one trailing newline, which then
went into the printed line as it was.

**Reason:** the decision is the card's: the CLI takes the hub's name bounds, one bound per
kind, and refuses what the hub never issues; the `match` places accepted one trailing
newline. Which kind arrives at which place is read from the hub's code, not decided: a
person's, an organisation's and an agent's handle are all held to `HANDLE_PATTERN`, at
creation and at a rename, so aliases are too; a project's slug to `SLUG_PATTERN`; the hub
itself resolves a full name only as `HANDLE/SLUG` (`namespace.FULL_NAME`); a clone's name is
`CLONE_PATTERN`, 1 to 63, and a project's id is no name at all. Both hub patterns have had
these bounds since `models.py` was first written, so no shorter or longer name was ever
issued.

**Rejected alternatives:**
- Keeping the bound each place had (`NAME`, 1 to 63, beside `SLUG` and `SLUG_FULL_NAME`, 2 to
  63), as the superseded entry did: a reader could not tell which bound was meant for which
  kind, and the CLI accepted names the hub never issues.
- The handle's bound for `TOKEN` as well: the hub issues clone names of one character and of
  up to 63 (`CLONE_PATTERN`), and a project's id is not a handle, so the runner would refuse
  real placements.
