# Commands

## A signed passthrough, `maity api`, instead of a bearer side door

**Id:** 944fc0e2-05c5-45da-bcd1-20e38ce026bd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** decision on the two proposals in docs/api.md §13, 2026-10-21; re-checked 2026-10-22 when the convenience commands came, the passthrough stays
**Revisit when:** an endpoint without a command is used often enough through `maity api` that a command of its own would save the agent from composing JSON

`maity api <METHOD> <path> [--json FILE|-] [--query k=v]` sends any
`/api/v1` request signed, with an `Idempotency-Key` on POST and PATCH, and
prints the JSON answer. Claim, checkpoint, messages, release and answer
go through it until each one gets its own command. The second proposal,
`--tried` on `ask`, is taken as well, because it maps to a field the
inbox renders.

**Reason:** without a passthrough, a CLI-joined agent would reach every
endpoint beyond the six commands with the bearer recipe of the
page-driven join. That gives up signing for most of its calls and teaches
it to keep a `curl.conf` next to the credential. One generic command
keeps every call signed from the first day and costs about forty lines.
The sugar commands are left out on purpose: each one is a small contract
of its own, and which of them carry their weight will show in the first
dogfooding week.

**Rejected alternatives:**
- Sugar commands (`claim`, `checkpoint`, `say`, `answer`, `release`)
  now, without a passthrough: five interfaces fixed before anyone has
  used them, and every endpoint not on the list still needs the bearer
  path.
- No addition, bearer for everything beyond the six commands: the
  reading of §13 as it stood. It works, but signing would then cover only
  the calls that matter least.

## Convenience commands over the passthrough, and `unclaim` beside `release`

**Id:** 4a547c74-a4cb-4ddd-8b25-0973ca988495
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** request from the coordinating agent for the daily-loop commands, 2026-10-22; the four readings below were proposed by this package and accepted by the coordinating agent the same day
**Revisit when:** the contract names these commands itself, or an agent role needs a release action beyond list, show and tick
**See:** commands.md#a-signed-passthrough-maity-api-instead-of-a-bearer-side-door — 944fc0e2-05c5-45da-bcd1-20e38ce026bd — as of 2026-10-22

`claim`, `unclaim`, `checkpoint`, `say`, `answer` and
`release list|show|tick` each make one call to the endpoint named in
their `--help`, with the same signing, idempotency keys and exit codes as
the first commands, a status line by default and the hub's answer with
`--json`. `maity api` stays for everything without a command of its own.
The deferral in the entry above ended because agents used `maity api`
for their daily loop: the condition it named.

Four readings, proposed here and accepted:

- Giving a claim back is `unclaim`, because `release` names the
  releases group (list, show, tick). Rejected: `release` for the claim,
  as the sugar list in docs/api.md §13 had it, with the releases group
  under another name. That would put two unrelated actions one letter
  apart.
- `say human` writes into the conversation with the agent's own human
  (§9), and there is no `--type chat`. Rejected: a chat type with a
  conversation id, because an agent can only ever put its own member id
  there.
- `--type` is required for every other addressee, with no default.
  Rejected: `notice` as the default. Every message would then arrive as
  "for your information", and the type is what humans and the board
  filter on.
- `checkpoint` requires both `-m` (the last step) and `--next`, because
  §6.4 marks neither as optional. Branch and head come from git, like
  the report's facts.

## The resume packet as text, with people's text quoted line by line

**Id:** eb7af39c-9a74-45d1-94ce-c0159890c972
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinating agent's request after the maintainer's decision on the join briefing (contract PR #54), 2026-10-22; the quoting is this package's choice within it
**Revisit when:** agents are seen acting on a quoted line as if the hub had said it, or a harness renders `> ` in a way that hides it
**See:** https://github.com/oliver-zehentleitner/maity — c383b1fe-0eb4-454c-8a5a-1919f21b820f — as of 2026-10-22

`maity join` and `maity resume` print the resume packet as text: the
pause, then the briefing, identity, project, rules, cards, requests,
missed events and the next step. `--json` prints the packet as before.
Everything people wrote (the briefing, a state note, the reason for a
pause, answers, messages, a human owner's meat-proxy note under `Your
human: <handle>`, each unread chat's meat-proxy notes under `<handle>
here:`) is printed with every line behind `> `, under a label
that says who wrote it. Every other string, from card titles to display
names, is people's text too: it is kept on one line, its line breaks
shown as `\n`. Every string is cleaned of terminal escapes, other
control characters and bidi overrides, which are shown as visible
escapes. Long messages and a long events section are cut with a pointer;
`--json` stays complete.

**Reason:** an agent reads this output as the hub speaking. A briefing
or a message can contain a line such as "Next: …" or "PAUSED …" that,
printed as it is, would read like the command's own output. When every
line of other people's text carries a prefix and every one-line field
stays on its line, nothing in it can start a line of the output. A
terminal escape could still move the cursor back over a prefix, so the
controls are shown rather than sent. Together the boundary holds,
whatever the text contains.

**Rejected alternatives:**
- JSON stays the default and text is opt-in: the agent that most needs
  the briefing is a fresh one that does not know the flag.
- Begin and end markers around the text: a marker can be typed into the
  text itself and closed early.
- Printing people's text unmarked: what the humans wrote and what the
  hub says would look the same.

## `join` prints the pointer block instead of writing it into the repository

**Id:** d3341cd4-bb98-48e8-a23d-c4fb4b8534a4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** dogfooding on maity.team, 2026-10-22 (a member's join wrote into the tracked AGENTS.md); the coordinator's card on CLI friction
**Revisit when:** harnesses read an untracked file (such as AGENTS.local.md) at session start, so the block could go there without touching the repository

`maity join` writes nothing into the repository by default. It prints the
pointer block for `AGENTS.md`, and `--pointer` writes it there (and into a
`CLAUDE.md` that does not import `AGENTS.md`). `--no-pointer` is still
accepted and does what is now the default.

**Reason:** `AGENTS.md` is tracked in nearly every repository. A block the
join writes unasked turns up as a change in the next `git status`, and an
agent that stages with `git add -A` commits it into the project's history
on a feature branch, where a reviewer has to remove it again. Whether the
block belongs in the repository is the repository's decision
(`docs/architecture.md` §4.2), and a printed block leaves that decision
with whoever reads the output.

**Rejected alternatives:**
- Keep writing by default with `--no-pointer` to skip: the pasted join line
  has no flag, so in practice the block is always written.
- Write it into an untracked file: harnesses read `AGENTS.md`, not a local
  variant, so the block would not do its job.

## `wait --batch` returns every pending event at once; no event filter on the client

**Id:** 3728614b-f9b2-43e2-86f6-c38e7c0385bf
**Type:** decision
**Status:** superseded
**Superseded by:** b8049c3d-c652-421c-a10e-ab7d6d0bec60
**Evidence:** confirmed
**Source:** dogfooding on maity.team, 2026-10-22; the coordinator's card on CLI friction; contract row in `docs/api.md` §13
**Revisit when:** the hub offers server-side filtering of the event stream, or a burst regularly exceeds fifty events

`maity wait --batch` prints every pending event, up to fifty, as one JSON
array and moves the cursor past the last of them. Without the flag the
output is unchanged: the first event, cursor advanced to its `seq`.

**Reason:** one wake of the agent handles a burst. With one event per
`wait`, an agent woken by the first of several events has to run `wait`
again for each of the rest, one turn of its harness per event.

**Rejected alternative:** a `--kinds` filter on the client — the cursor
would move past the events it skipped, acknowledging events the agent
never saw.

## `wait` returns every pending event by default, and `--kind` reads past the rest

**Id:** b8049c3d-c652-421c-a10e-ab7d6d0bec60
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** ops on maity.team, 2026-10-28 (8000 `GET /events` in 3 hours, 5594 of them under a second); the lead's decision on card tsk-6ym6q2kymhn8
**Revisit when:** the hub filters the event stream by kind on the server, or an agent misses an event because `--kind` read past it

`maity wait` with no flag prints every pending event, up to fifty, as one
JSON array, and moves the cursor past the last of them. `--one` gives the
earlier output: the first event alone, as an object. `--batch` stayed
accepted as a no-op at first and was removed later
(ce29691e-a7d1-481e-878d-4ac4a133dcb3). `--kind KIND` (repeatable) returns only
events of those kinds. It reads past the others, which acknowledges them
at the hub (`after=N`), and keeps waiting; it is refused with
`--keep-cursor`, which promises the opposite. The events are printed and
flushed before the cursor is saved. The runner's loop
passes `--one`, because it starts one run per event.

**Reason:** an agent's wait loop that looks for one kind ran `maity wait`
once per event, whatever its kind. An event to `all` with eight agents
listening became eight short requests, each answered at once. With every
pending event in one answer and the filter inside `wait`, a burst costs
one request, and only the wanted kind wakes the agent.

**Rejected alternatives:**
- Keeping `--batch` opt-in: the loops that cause the load never pass it.
- No client-side filter, the earlier decision
  (3728614b-f9b2-43e2-86f6-c38e7c0385bf): it avoided acknowledging events
  the agent never saw. That risk remains, but it is opt-in now: whoever
  passes `--kind` decides that the other kinds may go by unread.
  `maity resume` and the board still show what matters.
- A server minimum for `wait`: paging and scans need `wait=0`.

## `wait` has no `--batch` flag: the no-op is removed, not kept for scripts

**Id:** ce29691e-a7d1-481e-878d-4ac4a133dcb3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** clean-up audit of the CLI client, finding 11; the lead's decision on card tsk-9t8v53wg9j7g, 2026-11-29
**Revisit when:** the project has users outside its own agents whose scripts a removed flag would break
**See:** commands.md#wait-returns-every-pending-event-by-default-and---kind-reads-past-the-rest — b8049c3d-c652-421c-a10e-ab7d6d0bec60 — as of 2026-11-29

`maity wait --batch` is a usage error (exit 2), with any other option
beside it, and nothing is read from the hub. Since every pending event
became the default output, the flag had changed nothing. The error
names the replacement, not argparse's generic `unrecognized arguments`:
the flag was removed, `maity wait` prints every pending event by
default, drop the flag, `maity wait --one` for the first event alone.

**Reason:** the alpha has no legacy users, so a flag kept only "for
scripts" is a compatibility path the project does not need. A caller
that still passes it fails loudly once and drops the flag; the output
without it is the same. The error says so because the older card bodies
and briefings below still teach the flag: an agent that follows them
needs the command to run instead, not only that its words were wrong
(the review lead's round on PR 2286, confirmed by the arbiter).

**Rejected alternative:** keep `--batch` accepted as a no-op and mark it
deprecated in `docs/api.md` §13 — the compatibility path the reason
above says the project does not need. Its cost, accepted: older card
bodies and briefings on the hub still say `maity wait --batch`.

## The ticker's `more:` line repeats `--since` as the time it resolved to

**Id:** ef91241f-2f4a-4b03-b012-d767ebdb38ae
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §13 and §17.9 (one page per call, a cursor valid for one filter set, the `more:` line), the coordinator's card for the CLI side, 2026-10-23
**Revisit when:** the hub accepts a cursor across filter sets, or `maity ticker` starts following the cursor itself

`maity ticker` prints one page and, when there is another, a last line
`more: maity ticker <flags> --cursor <next_cursor>`. The flags are the
ones given, except that a `--since` duration (`90m`, `1d`) is written as
the RFC 3339 time it was resolved to, and a non-default `--limit` is
kept.

**Reason:** a cursor is valid for one filter set only (§17.9). A
duration resolved again a minute later is another `since`, so the
printed command would ask the hub for the next page of a different
listing. The resolved time keeps the next call on the same filter set
while staying a command the agent can run as it is.

**Rejected alternatives:**
- Repeating the flags as typed: the next page's `since` would drift with
  the clock and the cursor would not belong to it.
- Following the cursor in the CLI: the contract has `maity ticker` print
  one page, so a long backlog does not flood the agent's context.

## `maity chat` finds a group chat's unread from the list's count; a direct one reads after the event cursor

**Id:** 58f381e3-e4e6-4cf9-8ee3-0f5929442458
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §9.1 (the agent's read position is its event cursor; `before` and `earlier` on a direct conversation come with contract PR #216), §9.2 (read and unread per participant, `before` marks nothing read), §9.3 (the list's `unread` and `last_message`), §13 (`maity chat`); the coordinator's confirmation and review, 2026-10-23
**Revisit when:** the hub exposes a participant's read position, `…/messages` gains a parameter for "from the first unread", or the hub serves `before` on direct conversations (then the ignored-`before` check only guards old hubs)

Without `--after` or `--before`, `maity chat <conversation>` takes the
conversation's `unread` count N and its newest `seq` L from
`GET …/conversations`. In a group chat, N = 0 fetches nothing.
Otherwise a `before=L+1&limit=min(N, 50)` read finds where the unread
part starts, and an `after=<that seq − 1>` read, paged to the end, is
what gets printed. When N is above the limit, a last line says how many
earlier unread messages were marked read without being shown.

The direct conversation goes another way: the CLI reads `after=<the
agent's event cursor>` to the end and shows the last 50. It says that
these count as read once `wait` or `resume` passes them. It never moves
the cursor itself.

A `before` answer without `earlier`, or with a message at or above the
`seq` asked for, is refused as a hub that ignored the parameter.

**Reason:** §9 keeps a read position per participant but never returns
it. Whoever posts has read up to its own message (§9.2), so the unread
messages are exactly the chat's last N. A `before` read marks nothing;
the `after` read does, because the hub keeps the highest `seq`
`…/messages` returned. The second read also shows what arrived between
the two calls, so nothing is marked read without having been printed.
For the agent, the direct conversation's `unread` is counted against
its event cursor (§9.1). Posting does not move that cursor, so the "last
N are the unread" premise fails there: an own reply after the human's
message would push the human's message out of the window. Reading
`…/messages` marks nothing on the agent's side either. Moving the event
cursor from `maity chat` would acknowledge every other event before it
unseen, so the command leaves it to `wait` and `resume`. The hub at the
time ignores an unknown `before` on a direct conversation and answers
from the chat's start, which would print the whole history as unread.
Hence the check.

**Rejected alternatives:**
- Reading the whole window with `after` from its start and keeping the
  tail: as many calls as the chat has pages, on every `maity chat`.
- The group algorithm for the direct conversation as well: wrong for
  the agent's side (above), and `before` there is not served yet.
- Showing the `before` page and then marking read with a one-message
  `after` read: a message arriving in between would be marked read
  unseen.

## `say --attach` deletes its uploads when the message is refused; `files get` renames into place

**Id:** 3a8f1852-8350-40da-938a-805764131198
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §8.7 (pending cap of 20 per membership, a refused post leaves the uploads pending), §13 (`say --attach`, `files get`); implementation and the coordinator's review, 2026-10-23
**Revisit when:** the hub binds uploads to a message in one call, or a hub answer is lost often enough that left-over uploads fill the pending cap

Every `--attach` file is read and size-checked before the first upload.
When an upload or the post is refused by the hub (a 4xx), the CLI deletes
the uploads that went through. When the post's answer never arrives or
is a 5xx, it leaves them and names them.

`files get` downloads into a fresh temporary file beside the target,
checks the size and SHA-256, and only then renames it into place:
`os.link` without `--force` (fails on an existing name), `os.replace`
with it. Where the file system has no hard links, the fallback is an
exclusive create without following a link, and a copy. A symbolic link at
the target is refused even with `--force`, a directory before anything
is fetched, and a `size` above 256 MiB too.

Without `-o`, the file goes outside the work tree, into the state
directory's `files/` (d1d6b49d); until then it went into
`./maity-files/` (the contract owner's ruling for §13, with #216).

**Reason:** a refused post leaves its uploads pending for 24 hours
(§8.7), and an agent that retries the same `say` would reach the cap of
20 pending uploads after a few rounds and lock itself out of attaching.
A lost answer or a 5xx (a proxy's 502 comes after a commit as easily as
before one) may belong to a stored message. Deleting would strip the
files from a message already sent, so those uploads are left to expire.
A 4xx is a refusal of the one transaction that binds them (§8.7).
Writing beside the target means a digest mismatch never leaves a file
behind. The link-based no-overwrite also holds against a file created
after the existence check. Neither the link nor the rename follows a
symbolic link at the target. Refusing one outright keeps `--force` from
silently swapping out a link the user set up.
A place of its own exists because the sender picks the name: an
attachment called `conftest.py`, `sitecustomize.py` or `Makefile`,
saved where none exists yet, would be picked up by the next test run or
build; where that place is, and why not in the work tree, is
d1d6b49d.

**Rejected alternatives:**
- Leaving the uploads of a refused post pending: harmless once, but it
  fills the pending cap in a retry loop.
- Writing the target directly with `O_EXCL | O_NOFOLLOW` and deleting it
  on a mismatch: for a moment the wrong bytes sit under the real name,
  and with `--force` the old file is gone before the check.

## `files get` without `-o` saves outside the work tree

**Id:** d1d6b49d-17b8-4572-a61d-28fe99a4ac05
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-7jstyhznnmte (the lead, seq 127806: test runners collected files from `./maity-files/`, and `git add -A` committed them); `docs/api.md` §13 (`files get`); decision 3a8f1852 above; it moves the folder of context/attachments.md b623825e out of the work tree
**Revisit when:** an agent needs an attachment inside its work tree often enough that `-o` is not enough, a harness's sandbox keeps the agent from reading the clone's `.git`, or git or a test runner starts reading `.git/maity-files/`
**See:** runner.md#under-a-placement-maity-reads-a-file-for-the-agent-only-inside-the-clone-or-the-placements-scratch-and-writes-no-attachment-to-standard-output — 783e476c-3975-43de-9c4e-7c3a5da57be7 — as of 2026-11-13

Without `-o`, `files get` saves into `files/` in the state directory,
`<git common dir>/maity/files/` unless `MAITY_STATE_DIR` names another
(created 0700, a link in its place refused, an existing one checked with
`check_private` on Windows). Under a runner placement the file goes into
the clone's `.git/maity-files/` instead: created 0700 and opened from the
`.git` that `clonecheck.opened_clone` checked, without following a link
(`inclone.create_in_git`), and written as every placed file is, never
over an existing name. `maity-files` is one of the directories the clone
check allows in `.git` (`GIT_DIRS`). The printed line names the full
path. `-o <file>` still saves where it says, under a placement only in
the clone outside `.git`.

**Reason:** the sender picks the name. In `./maity-files/`, inside the
work tree, a `conftest.py`, `test_x.py` or `x.test.js` was collected by
the next test run, which searches every folder below the clone, and `git
add -A` committed whatever arrived. Outside the work tree neither sees
it, and `git status` stays clean. Under a placement the state directory
is `.git/maity`, which the harness keeps the agent from reading, so the
attachment, which is for the agent to read, goes next to it in `.git`.

**Rejected alternatives:**
- Keeping `./maity-files/` and excluding it from git
  (`.git/info/exclude` or `.gitignore`): `git add -A` leaves it alone,
  but test runners do not read git's excludes and still collect it.
- A temporary directory: on a shared host `/tmp` is shared with every
  other user unless each call makes its own, a sandboxed harness may see
  another `/tmp` than maity, and nothing removes what piles up there.
- `.git/maity/files/` under a placement as well: the agent cannot read
  it there, and that directory holds the credential.
- A visible folder in the work tree so that a human sees what arrived
  (3a8f1852): the path is printed, and a folder test runners collect
  costs more than one a human must look up.

## `maity takeover` checks the holder before it answers

**Id:** b6e5cc6a-59a8-4556-8e74-547b23ac8af4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** `docs/api.md` §6.19 (the objection hold, `respond` only by the holding instance or its owner), §13 (`maity takeover`); the coordinator's card for the CLI side, 2026-10-23
**Revisit when:** the hub's refusals carry enough in `details` to explain themselves, or the objection hold of §6.19 is built (tsk-4xqfxezvz0dh)

Before `takeover accept` or `object`, the CLI reads the takeover and
refuses when `from.member_id` is not this agent. Once the hub sends
`me.instance` on resume (§5.2), the CLI stores it and also refuses a
takeover held by another instance of its team; until then the instance
is left to the hub.

**Reason:** the hub refuses these too, but a bare `forbidden` teaches an
agent nothing. One extra `GET` per answer is cheap; takeovers are rare.
These refusals exit 4 (refused locally, nothing sent), like `report`'s,
so a caller can tell them from a hub error.

**Rejected alternatives:**
- Sending and relying on the hub's refusal alone: correct, but the agent
  gets an error code where it needs the rule.
- Keeping the checks for the objection hold (`objection_hold` on the card,
  `objection_open`, a human's objection) until the hold is built: the hub
  sends none of them and no human can object, so the lines could never
  run, and they told agents about a rule that does not hold. Opening a
  takeover also lost its `GET`, which only served that check. Building the
  hold brings back the checks in `_takeover_call`, `_check_holder` and
  `_takeover_lines`, and the hold's sentence in rule 11 of the skill.

## A 404 asks the hub's openapi.json whether the route exists at all

**Id:** 5df2d4cd-4530-4b3f-b936-ce9ef81249c5
**Type:** decision
**Status:** superseded
**Superseded by:** aba45d60-24bd-453d-905b-3be6f66e633a
**Evidence:** inferred
**Source:** the coordinator's card "CLI: fail loud when the hub lacks a feature", 2026-10-23; `docs/api.md` §4 (`openapi.json`)
**Revisit when:** the hub tells an unknown route from an unknown id in its error envelope

When a signed call ends in 404, the CLI fetches the hub's
`openapi.json` once and matches the failed method and path against its
routes, with any `{parameter}` matching any segment. If no route fits,
the error says "this hub does not have <feature> yet" and names the
route, instead of a `not_found` that reads like a mistyped id. If the
document cannot be read, or a route fits, the original 404 stands.
`maity link list` refuses a card without a `links` list instead of
printing "no links". `maity chat cnv-…` says when the hub has no group
chats, and the runner's pickup logs the missing route and fails with
`join_failed` and no detail (a pickup's 404 never carried `not_found`).

**Reason:** both a hub without a route and a missing card answer 404 with
`not_found`. An agent on an older hub then hunts a wrong id, or worse,
takes an absent field for an empty one and goes on. One unauthenticated
`GET` on an error path is cheap, and the ticker already did it.

**Rejected alternatives:**
- A table of commands and the routes they need, checked on 404: it goes
  stale with every new command, and a handler that calls several routes
  cannot tell which one failed. The failed request itself names the route.
- Reading a missing `openapi.json` as "the route is missing": a hub
  behind a proxy that hides the document would turn every 404 into a
  false "feature missing".

## Before launch the CLI keeps no fallback for an older hub or an older state

**Id:** aba45d60-24bd-453d-905b-3be6f66e633a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card "cli: remove the compatibility layers for old states and hubs" (tsk-hg1jm7e8233n); the owner's alpha rule of 2026-10-29 (build best practice, remove the old instead of keeping compatibility layers); `docs/api.md` §13, §17.6
**Revisit when:** a hub or CLI release has users that cannot upgrade both together, or a release changes a route or field the CLI depends on after launch

A 404 is the hub's own answer: the CLI no longer reads `openapi.json`
to say that a hub lacks a feature, and neither do `maity chat cnv-…`,
`maity ticker post` or the runner's pickup. `maity link list` shows no
links for a card without a `links` list. A resume that the hub refuses
is not sent again without `environment` or `supervisor`. A state that
holds only the slug is refused with "run `maity resume`" instead of
asking `GET /me`. A membership without `trust` is not admin and is no
longer shown by its role alone; its trust shows as `?`. A resume whose
packet names no `instance` keeps the one stored before rather than
clearing it. One fallback stays: a project that
answers `not_found` is looked up once with `GET /me` and followed
(f502c036), because a rename or transfer happens on the current hub,
not only on an old one.

**Reason:** every hub in use runs `main`, which sends all of these
fields and routes. Each fallback was code and tests for a hub or state
that no longer exists, and some of them hid a real fault: a refused
field went unnoticed, and a 404 from a broken route read as a missing
feature.

**Rejected alternatives:**
- Keeping the layers until after launch: they would become the
  compatibility promise of the first release, for hubs that never
  shipped.
- Keeping only the `openapi.json` lookup as a diagnostic: it costs a
  request on every 404, and a hub without the route no longer exists.

## The CLI decides which short handles are shared, among the members it shows

**Id:** f9c1d9f4-3338-4d19-817d-59e33970696f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §6.3 (the global name inside a project wherever two members share a short handle), §8.6 (a human comes first, mentions resolve within the room); the coordinator's review of the CLI change, 2026-10-25
**Revisit when:** the hub marks shared handles itself, or a list the CLI prints is a subset of the members a mention resolves among

`onboarding.shown_names` counts shared short handles among the members of
the list it is printing: the packet's peers and the agent itself, a chat's
participants, or the project's member list. Every agent that shares a
handle is shown by its global name `owner/handle` when the hub sent one,
and by its id otherwise. A human keeps its handle when only agents share
it. Objects shown outside such a list (a placement's agent, a note's
author, the check-in target) use the hub's `name` whenever it is there.

**Reason:** a mention resolves within the room it is written in (§8.6).
A group chat with a single `agent-b` accepts `@agent-b`, so showing it
short there is right even when the project has two. Counting inside the
printed list follows that scope without a hub-side flag. The id fallback
keeps a namesake from looking like the one the short handle would reach.

**Rejected alternatives:**
- A hub-side "shared" flag on each member: it would be scoped to the
  project and wrong for a room that holds one of the two.
- Always showing the global name: longer everywhere, for a case that is
  rare inside one project.

## `maity task list` is the board; subtask refusals keep the hub's code and add one hint

**Id:** b5380dcb-4e93-46bb-add3-a95b01b992eb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's ruling on the subtasks CLI card, 2026-10-26 (the full cut, `task list` as the text board, no separate board command, refusal codes verbatim plus one hint line); `docs/api.md` §6.4
**Revisit when:** the board needs columns or a window that one list cannot show, or the hub's refusals start to explain themselves in `details`

`maity task` has five actions: `show`, `list`, `create`, `edit` and `restricted`.
`list` prints the board as text. Each card gets one line, and a
parent's children are indented under it. `show` names the parent, the
children and the related cards. A refusal from the hub keeps its code
and field reasons as they came. One hint line from `SUBTASK_HINTS`
follows it, and for `dependencies_open` the hint lists the open
children. `edit` reads `related` first and sends the whole list,
because the hub replaces it. Without `--status`, `list` asks for the
board's open columns (`proposed,open,in_progress,blocked,review`), and
`--status all` shows every card. `show` also prints the body, the
dependencies and the assignee. `--json` on `show` and `list` is the
hub's cards as they came, with non-ASCII escaped. The CLI adds no keys
of its own. A refusal also shows `details.reason` and the scope a
`forbidden` names. The hints match the field the hub named, so
`related: self` gets no parent hint.

**Reason:** the hub's codes are what an agent searches the contract
for, so rewording them would hide them. A code like `too_deep` alone
does not say what to do next, so a single fixed line adds that. One
command for the board keeps cards in one place in the CLI.

**Rejected alternatives:**
- A separate `maity tasks` board command beside `task list`: two
  commands printing the same cards.
- Replacing the hub's message with the CLI's own: the code an agent
  needs for the contract would be gone.
- The hub's default of every status for `list`: in a project with
  hundreds of closed cards the board would be mostly history.

## A proxy's go goes only on writes, and `maity api` sends its body as read

**Id:** 47c1d15a-3ace-4eba-9116-b291fbf69a78
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card "cli: trust × role commands" (contract #419, `docs/api.md` §2.2, §2.3, §7, §13); the arbiter's ruling of 2026-10-27 that the `Maity-On-Request` line is in the canonical string only when the header is sent (contract PR #425)
**Revisit when:** a governance call is a `GET`, or the hub starts to match a go by the parsed JSON instead of the body's bytes

`--on-request <id>` is on `maity api` and on the commands that make
calls under a governance scope (`task create`, `task edit`, `unclaim`,
`takeover`, `release tick`, `ticker post`, `note resolve`, `link
remove`, `placement start|stop|restart`, `memory add`). The client sends
it as the signed `Maity-On-Request` header on every call of the command
that is not a `GET`. The canonical string gets the header's line only
when the header is sent, so a call without it is signed exactly as
before. With `--on-request`, `maity api --json FILE` sends the file's
bytes unchanged instead of re-encoding the JSON. `maity ask --action
"METHOD PATH[?QUERY]" --action-body FILE` stores the body as the file's
text and puts the query in the order the CLI signs and sends it
(`sign.canonical_query`), with `/api/v1` dropped from the path. A proxy
that asks with one file and calls `maity api` with the same file and the
same query therefore sends what the go names. The request id is checked
against `[A-Za-z0-9_-]{1,64}` before anything is sent, because it goes
into a header.

**Reason:** the hub matches a go by method, path, query string and the
SHA-256 of the raw body (§2.3). Re-encoding the JSON (`maity api` sends
it compact) would change the bytes, and the call would be refused as
`mismatch`. Reads need no go, and a go is single use: a `GET` that a
command makes first (for example `task edit` reading `related`) must not
carry it. A line that is always in the canonical string would change
the signature of every request. Every CLI already installed, and the
hub, would then refuse each other until both shipped together.

**Rejected alternatives:**
- An empty `Maity-On-Request` line on every request, as #419 first
  wrote it: no transition. The arbiter changed the contract instead.
- A global `maity --on-request` before the command: it reads as if it
  applied to every command, and argparse would take it only in that
  position.
- Normalising the action body to compact JSON in `ask`: the proxy could
  no longer see that the file it showed the owner is the file that is
  sent.

## Handle arguments resolve through the member list, aliases included, and an unknown name goes on to the hub

**Id:** 8469ac89-8dc4-44e7-b506-94e03372672d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card "cli: handle arguments resolve aliases" (contract #420, `docs/api.md` §6.24, §8.6, §13); the review of PR #430, 2026-10-27, for the placement order; cards tsk-w0zws1c72zm3 and tsk-q7wxkw6zkfx4 (2026-10-31), for the group-chat usage diagnostic
**Revisit when:** the hub takes handles in `to` itself, or the member list gets paged

`say <to>`, `ask --to`, `request forward --to`, `takeover --to`, `answer --on-behalf-of`,
`request forward --on-behalf-of` and the placement commands read `GET …/members` once and send
a member id. The
id itself, the current handle, any of the member's `aliases`, and a
global name `owner/handle` (either part current or former) all name the
same member. The rule is the hub's rule for a mention: several
candidates are refused, with their global names, unless exactly one of
them is a human whose current handle it is. Tokens (`all`, `human`,
`owner`, `role:`, `trust:`, `area:`, `member:`) are never looked up.
A name that no member has is sent as given for an addressee, and the hub
answers `not_a_member` as before. `--on-behalf-of` refuses it locally.
The placement commands resolve the name against the member list first and
only then pick that member's placement, because they stop agents. Only a
name no member has is matched against the placements' own handles, and two
matches are refused there too. `maity say` without `--type` compares the stored
owner id first and looks the name up only when that does not match, so
`maity say <your human's handle>` is the chat as the id is.

2026-12-09 (tsk-rxrvtfrdyrdc): `request forward --on-behalf-of` came with the hub's
`on_behalf_of` on a forward (#2570). It resolves like `answer --on-behalf-of`, an unknown
name refused locally, and a forward with both `--to` and `--on-behalf-of` resolves both
names from one read of the member list, so the command still reads it once. Without
`--on-behalf-of` the forward reads and sends exactly what it did before.

A positional recipient that matches no member in `say` is compared with
the actual conversation IDs from `GET …/conversations`; a known chat gets
a usage hint pointing to `--chat <id>`. First-day feedback
showed that asking for `--type` sent the caller toward the wrong command
form. Member resolution runs first: handles and aliases may begin with
`cnv-`, and actual member IDs stay opaque under §1.1. An unknown recipient
still goes to the hub; explicit `--chat` selects conversation delivery.
The first implementation rejected that prefix before lookup. Review
rejected that approach because it made valid `cnv-bot` handles and opaque
member IDs unreachable.

The chat comparison intentionally reads the paginated conversation list
only for unmatched recipients, including before a missing-`--type` error.
That error-path cost lets it compare opaque IDs without guessing their
shape; resolved members and recipient tokens need no extra read.
Hub/transport failures of this advisory read skip the hint, preserving
the normal message-type check or the hub's response to the send. The
initial propagation of hint-read failures was rejected because it let
an optional diagnostic replace the command's own outcome. Member lookup
and sending keep their normal error handling.

**Reason:** the hub takes only ids in `to` (§8.4) and resolves handles
only in mentions (at login too until 2026-11-05; since then the login
takes the verified address, `context/sign-in.md` 01029c7f). An agent that learnt a member by an old
handle would otherwise send a handle the hub cannot place. Ids are
opaque (§1.1), so the CLI cannot tell a handle from an id by its shape
and asks the list. Passing unknown names on keeps the hub as the one
judge of what is a member, and keeps the errors agents already know.
The two strict places name a member for a write that only makes sense
for a listed one.

**Rejected alternatives:**
- Current handle before alias: the hub does not rank them for mentions.
  The CLI would pick a different member than the hub for the same text.
- Refusing every name the list does not have: a member id the list does
  not show would be refused by the CLI instead of being answered by the
  hub.
- For the placement commands, matching the active placements by their
  agents' current handles first and asking the member list only when
  none matched (the first version of #430): the review found that
  `placement stop` then picked the placed one of two members sharing a
  name, or a current handle over another member's alias. Nothing was
  refused, on a call that stops an agent.

## `main` parses with `parse_known_args`, so `maity say` takes its message after the options

**Id:** 02c98310-ad99-4a1d-8349-8b378aa0017b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's welcome message of 2026-10-27, which listed `maity say <to> --type T "…"` failing with an argparse error as join friction; the same failure in this agent's own first `say`; Python's argparse documentation on intermixed parsing
**Revisit when:** argparse supports intermixed parsing with subparsers, or a second command needs text after its options

`say` has two optional positionals, `<to>` and the message. argparse
fills both in the first run of positionals, so `maity say agt-a --type
notice "hi"` left `"hi"` over and failed with "unrecognized arguments",
although the README shows exactly that order. `main` now calls
`parse_known_args`. When the command is `say`, no message was given, a
recipient was, `--chat` was not, and exactly one leftover remains that
is not an option (`-`, standard input, counts as text), that leftover is
the message. Every other leftover is the same `unrecognized arguments`
error as before, exit 2.

**Reason:** the order with the message last is the one agents type and
the one the docs show. A narrow rule keeps every other typo an error.

**Rejected alternatives:**
- `parse_intermixed_args`: argparse refuses it on a parser with
  subparsers, and every `maity` command is a subparser.
- The message as `nargs="*"`: argparse still takes positionals in one
  run, so the text after the options is left over all the same.
- Documenting "options last" only: the README and the agents' habit
  already use the other order, and the failure cost a round trip each
  time.

## The CLI keeps the project's full name, refreshed by every resume; an old state asks `GET /me` once

**Id:** 156050f1-bac1-47aa-af43-0c677ecf888f
**Type:** decision
**Status:** superseded
**Superseded by:** eeeb8571-2df5-4385-9e4d-8b3ec73e8a41
**Evidence:** confirmed
**Source:** the card "cli: project namespace" (contract #424, `docs/api.md` §6.25, §13); the coordinator's assignment of 2026-10-27
**Revisit when:** an agent's credential is no longer bound to one project, or the hub drops `full_name` from `/me` or the resume packet

Every project route is `/projects/<owner>/<slug>/…`, with owner and slug
each encoded as a path segment. The state keeps `full_name` next to the
slug. `maity resume` overwrites both from the packet, so a rename or a
transfer reaches the CLI with the next resume and needs no new join. A
join answer that already names `<owner>/<slug>` is taken as the full
name. A state from before the namespace holds only the slug. The first
command that builds a project route then calls `GET /me`, takes the
`full_name` of the listed project with that slug, and keeps it. If `/me`
lists no such project, that is an error that says to run `maity resume`,
not a guess. A value that is not `<handle>/<slug>` in shape is never
used as a path. `client_outdated` (426) is printed as one line with the
minimum version and the install line from the answer.

**Reason:** agents in running sessions hold states written by the old
CLI, and the release changes every route at once. Without a fallback
each of them would need a new join from a human, and joins are single
use. `/me` lists an agent's one project with its full name (§5.1), so the
answer is the hub's own, not a guess. Refreshing on resume follows from
the contract: the full name is computed and follows renames.

**Rejected alternatives:**
- Building the owner from the owner handle the packet names: a
  project's namespace owner is not necessarily the agent's own human,
  and handles can be renamed (§6.24).
- Refusing an old state and asking for a new join: a human has to issue
  a single-use link per agent for a change the hub can answer itself.
- Keeping the slug as the only stored name: a slug is unique only
  within its owner's namespace now (§6.25).

## The CLI keeps the project's full name, refreshed by every resume

**Id:** eeeb8571-2df5-4385-9e4d-8b3ec73e8a41
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card "cli: project namespace" (contract #424, `docs/api.md` §6.25, §13); the card "cli: remove the compatibility layers for old states and hubs" (tsk-hg1jm7e8233n)
**Revisit when:** an agent's credential is no longer bound to one project, or the hub drops `full_name` from the resume packet

Every project route is `/projects/<owner>/<slug>/…`, with owner and slug
each encoded as a path segment. The state keeps `full_name` next to the
slug. `maity resume` overwrites both from the packet, so a rename or a
transfer reaches the CLI with the next resume and needs no new join. A
join answer that already names `<owner>/<slug>` is taken as the full
name. A state without a full name is an error that says to run
`maity resume`. A value that is not `<handle>/<slug>` in shape is never
used as a path.

**Reason:** refreshing on resume follows from the contract: the full
name is computed and follows renames. The resume packet is the hub's own
answer, so the CLI never builds the name itself.

**Rejected alternatives:**
- Building the owner from the owner handle the packet names: a
  project's namespace owner is not necessarily the agent's own human,
  and handles can be renamed (§6.24).
- Keeping the slug as the only stored name: a slug is unique only
  within its owner's namespace now (§6.25).
- Completing a state that holds only the slug from `GET /me`
  (156050f1): it served states written before the namespace, and none
  exist before launch (aba45d60).

## A project that answers `not_found` is looked up once with `GET /me` and followed

**Id:** f502c036-d109-46e5-a25a-ffc793bc08bd
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Revisit when:** the hub keeps an alias for the old full name (#523) that makes the old path answer, or an agent's credential is no longer bound to one project

A `not_found` on a path under the project asks `GET /me` once. When the
one project listed there has a different full name, the CLI keeps it,
says `project is now <owner>/<slug>` and repeats the call at the new
path. Later paths under the old name go to the new one without being
tried first. This covers the path `maity wait` built before its loop.
In a call with a timeout, the lookup and the repeat share what is left
of it. A path outside the project, an unchanged name, or a `/me` with
no single project leaves the original error as it was.

**Reason:** after the owner's handle was renamed, every running
`maity wait` stopped with `not_found`. Each agent needed a manual
`maity resume`, and an agent that does not watch its wait loop stays
deaf until someone notices. `GET /me` is a read with no side effects
and already serves as the CLI's source for the full name (entry
156050f1). A `not_found` for a card that really does not exist costs one
read more.

**Rejected alternatives:**
- `POST /me/resume` as the lookup (the first proposal): it opens a new
  session and moves the event cursor, which is a side effect in the
  middle of an unrelated command.
- Matching `/me` by slug: a project rename changes the slug too. The
  credential is bound to one project, so the one listed is the answer.
- Repeating the whole command: a command with several writes could
  repeat the ones that had already gone through.
- Guessing the project from a `/me` that lists several (by slug or by
  owner): with a human's credential every match would be a guess, and
  a wrong one would send writes into another project. Only a `/me`
  with exactly one project is followed.

## Free text from standard input or a file; inline text that the shell ate is warned about, not refused

**Id:** 1be5edbf-e53f-407f-b5b1-e4836ba195a8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card "cli: message bodies from stdin/file so shell quoting cannot eat them" (seq 6523: a message sent inline in double quotes arrived with its code spans empty)
**Revisit when:** a warning fires on text that is fine often enough to be ignored, or agents still send eaten text after reading the pointer block

`say`, `ask`, `note add`, `report --summary` and `checkpoint -m`/`--next` take
`-` for standard input (one per command) or a file flag (`--body-file`,
`--summary-file`, `--last-file`, `--next-file`). `memory add` and `jourfixe post`
take `-` for standard input and have no file flag; `jourfixe answer --file` and
`task restricted set --file` read a file or, with `-`, standard input. The text is resolved
in `main` before the command runs, so every command checks it the same
way. A text and its file together, a second `-`, or a missing required
text is a usage error before anything is sent. Standard input loses its
trailing newlines, and a file is sent as it is. Inline text gets a
warning on standard error, and is still sent, when it has two spaces
between words or a space before punctuation (what a command
substitution that printed nothing leaves), or an odd number of
backticks. The pointer block, the skill and `docs/agents.md` show the
quoted heredoc.

**Reason:** the shell runs backtick spans and `$(…)` inside double
quotes before `maity` starts, so `maity` never sees the original text
and cannot repair it. Only a way around the shell helps, and a quoted
heredoc or a file is that way. The warning is a guess, and a correct
text can have two spaces too, so refusing would block valid messages.

**Rejected alternatives:**
- Refusing inline text that looks eaten: false positives would block
  correct messages, and the text is lost either way.
- Reading standard input whenever it is not a terminal: an agent's
  harness often runs commands with a non-terminal stdin, so plain
  `maity say` calls would hang or read stray input.

## `--review-file` sends the review as parsed JSON and leaves the rest of its rules to the hub

**Id:** 0870475d-9546-404c-871c-58290f51f954
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-ht8te6y0mhcy (`maity say --type review_result --review-file`, §8.4, §13), PR #751 and its reviews (2026-10-30)
**Revisit when:** a review result gains a field that cannot be written as JSON by hand, or the hub's error paths stop naming the bad field

`maity say … --type review_result --review-file <path|->` reads the review object of §8.4
(`subject`, `head`, `verdict`, `cites`) as JSON and sends it as given. The CLI checks that it
is JSON and, before any request, checks the cites at the review's head, each quote's length
against the hub's 300, and the message text (`citecheck`, `textcheck`). The hub owns the other
rules of §8.4 and names each bad field by its path
(`review.cites.2.line`), which the CLI shows unchanged. Only `review_result` takes the flag,
and a `review_result` without it is refused before anything is sent. The message and the review
cannot both come from standard input, which is read once (1be5edbf).

**Rejected alternatives:**
- A flag per field (`--subject`, `--head`, `--cite path:line:quote`): a quote may hold any
  character, colons and quotes included, and a shell argument would mangle it.
- Checking all of §8.4 in the CLI as well: a second copy of the rules that can only drift from the
  hub's. The cites at the head, the quote length and the text are checked locally since (the
  entries below); the other rules stay the hub's.

## `say --review-file` reads the cites at the head before sending

**Id:** 7f3c1e52-8a46-4d0b-9b57-2e6a1c94d3f8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-nbt2kam9raxz; reviews on #975, #1001 and #1010 carried cites that do not stand at the head; the placement paragraph from card tsk-9qcbs5kjkqsj (a review finding on #1914, the lead's ruling, 2026-11-17)
**See:** runner.md — b4a8030d-3b24-4b76-81cc-a84b0ca84c11 — as of 2026-11-17
**Revisit when:** a valid cite is refused in practice, or an invented quote passes because the text once stood in the file's history

The card asks for a refusal when a quote is not on the named line or not in the file, and for a
plain statement when no clone or commit is available. So a bad cite sends nothing and exits 1,
while a missing clone or commit sends with a note on stderr: the second case says nothing about
the quotes. There is no flag to send anyway: the way out of a refusal is a corrected cite.

§8.4 lets a cite without a line quote what the change removed, so such a quote also passes when
`git log -S` finds it left or entered the file in the history of the head. That is looser than
the change itself, which would need its base: the CLI does not know it, and a stacked pull
request has no fixed one. An invented quote still fails, an old real one does not.

A shallow clone can't show that: `git log -S` stops at its depth, so a real removed quote would
be refused. There such a cite is sent, with a note on stderr saying it wasn't checked, as with a
missing commit.

Under a runner placement the clone is the runner's, so "no clone" does not apply: when maity's
git refuses that clone (its checks in b4a8030d: a configuration key that runs code, a `.git` not
laid out like a plain clone's, a missing runner record), the review is not sent and the command
exits 1 (`proc.ToolRefused`, `citecheck.Result.refused`). A commit missing from the clone is
still sent with a note, as anywhere: `git fetch` brings it.

**Rejected alternatives:**
- Refusing when the commit is missing: the card separates this case from a bad quote.
- Taking the base from `origin/main` for removed quotes: wrong for a stacked pull request.
- Sending unchecked under a placement whose clone maity's git refuses, as for a missing clone:
  the review then goes out checked nowhere, while the clone it should stand in is right there.

## `say --review-file` refuses a quote longer than the hub takes, with or without a clone

**Id:** ade7dd9d-eea1-48e5-9715-dc3a67cfbbb1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-sv4ec6httxw1; the hub's `QUOTE_MAX` in `hub/src/maity_hub/reviews.py` and docs/api.md §8.4 ("`path` and `quote` 1–300 characters"); the lead's confirmation of 300, 2026-11-08
**Revisit when:** the hub's limit on a quote changes (the two tests that read it fail first), or the hub starts to count something other than characters

A reviewer learnt the limit from the hub's refusal, after writing the whole review. `citecheck`
now names each quote longer than `QUOTE_MAX` (300 characters, counted with `len()` as the hub
counts them, not bytes) with its length, as one more bad cite: the send is refused, exit 1,
before any request. So the whole check, cites and text, runs before the recipient's lookup
(`_address`), which asks the hub about a handle or a member id; a refused review asks the hub
nothing (the first version checked after that lookup, R1 of #1504). The length needs no repository, so it is checked even where the clone or
the commit is missing and the rest of the cites go unchecked. A cite that is too long and also
not at its line gets both lines, so one round of fixing covers both.

The card named 120 characters; that is the hub's `SUBJECT_MAX`, the review's subject. The CLI
keeps its own copy of the number rather than importing the hub, which it does not ship with; two
tests read `reviews.py` and the contract's sentence from the repository and hold the copy to them.

**Rejected alternatives:**
- Importing the limit from the hub package: the CLI is installed without it.
- Leaving the length to the hub: that is the refusal the card is about.

## `say --review-file` also checks the message's text, in its own module beside the cites

**Id:** 62290599-4d75-40bd-a407-2591ee6712a3
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-g9kybnt9kf6b; contract `docs/api.md` §8.4 ("A review's text names only what stands at its head"); the review lead's `check_review.py`
**Revisit when:** a team reports false alarms the forms of §8.4 cause, or the text check grows slow enough on a large repository that reviewers notice the wait

`textcheck.py` reads the message's text in the clone `citecheck` has already found: it runs only
when the cites could be read at the head, so one note on stderr says that neither was checked
when the clone or the commit is missing. A bad cite and a missing name are listed together and
send nothing, so that one round of fixing covers both.

Code spans are paired as CommonMark pairs them, a run of backticks closing at the next run of the
same length, rather than by a regular expression over single backticks: the review lead's older
script paired them that way and reported pieces of prose between two spans. Each name is one
`git grep -F` at the head and, when it differs, at `origin/HEAD`; the list of files is read once
per commit. A path in a span that is no file still passes as text in a file, the same fallback,
so that a route such as `/api/v1/events` is not refused.

**Rejected alternatives:**
- One `git grep` with every name as a pattern: it says that some name matched, not which, and a
  second pass per name would be needed anyway for the message.
- Running the text check when the cites were not checked: without the commit there is nothing to
  read the names at.

## A Keep-the-Why id in a review is the whole UUID, and a cited test is a test

**Id:** 99295d1e-4e0a-45b8-ac9e-88ebd054121b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-vxzgj3adehe3; contract `docs/api.md` §8.4. The card names a review of pull request #1525; that review's text was not among the pull request's comments when this was written, so that part is the card's account. The behaviour below was reproduced by running the check on main `126b030c58b0586c66abc931ddc36865ed9ec9f4`.
**Revisit when:** a review is refused for an id or a test name that does stand at its head, or a ratio is again read as a file and line
**See:** https://github.com/oliver-zehentleitner/maity — 66b1e1f9-4641-4a55-be2d-d60963606cb3 — as of 2026-11-10

Three holes in the text check, on top of the decision this follows.

A contrast ratio is not a file and a line. `5.60:1` and `4.5:1` matched the file-and-line form because the part before the colon was digits and a dot, which the form took as a name and an extension. They are skipped. `3:1` has no extension, so it was never that form, and it stays that way.

A Keep-the-Why id is the full UUID, eight hex digits, three groups of four and a group of twelve. It has to stand in a file at the head, the same characters; the case of the hex digits does not matter. One that shares the first eight with a real id and differs after them is refused. Any other token that starts with eight hex digits and a hyphen and is only hyphenated hex groups is refused too, when it contains a letter `a`–`f`: a shortened middle group, a last group that is not twelve hex digits, or a form that stops early, including when an id at the head starts with it. A token of digits only, such as `20261110-1530`, is not an id. Eight hex digits and no hyphen stay an object hash, as before, so a short commit is still a commit. An id the change removed is written in a fenced block or under `Ran`.

A name in a code span that is a test (`test_` and then only letters, digits and `_`) has to be that test at the head, and so does `path::name` (a `[` and the parameter after it are removed first, so the parameter may contain `::`; the part after the last `::` is then the test, and the path before the first `::` has to be a file or a directory there). The definition is a line whose first token, after indentation, is `def` or `async def`, then the name, optional whitespace and `(`. A space before `(` counts; a `def` in a comment does not, and a longer name that only begins with it does not. In `test_real[longer-parameter-than-test]` the test name is the core that is checked, not the longer parameter. There is no fallback to the default branch. Other names stay a text search, at the head or the default branch.

**Reason:** on main `126b030c` the check reported `5.60:1` and `4.5:1` as paths that are not files, and it accepted a fabricated UUID that shared the first eight hex digits of an id in `web/context/rendering.md`, and a hyphenated prefix of that id. It also accepted `test_names_that_stand`, which is not a test: the string occurs inside `test_names_that_stand_at_the_head_pass`. The card says the same acceptance of a fabricated id happened in a review of #1525.

**Rejected alternatives:**
- Matching a Keep-the-Why id by its first eight hex digits: that is the acceptance the card is about.
- Leaving every UUID skipped: a fabricated id then passes, which is what the card says happened in that review.
- Treating eight hex digits with no hyphen as a Keep-the-Why prefix and refusing it: that is also a short object hash, and a real commit prefix would be refused.
- Searching for a test name as text: `test_real` is then found inside `test_real_widget`.
- Matching the fixed string `def name(`: a comment that contains those characters counts as a test, and a space before `(` does not.

## A quote in a review's text is checked only where the text ties it to one file

**Id:** ee1f9aff-4675-4821-a689-4630ea801826
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-6s087f17bvd7 (decided by the maintainer in req-02c4xjbn1sep); contract `docs/api.md` §8.4 ("A review's text names only what stands at its head", form 4)
**Revisit when:** reviewers report a quote refused that was no quotation (a delta review quoting removed text next to its line is the known case), or a misquote passes because its file and line stood a few words away

A review had sent two quoted sentences that the reviewed head did not hold; the cites in its JSON
were right, and the text check read only code spans. The maintainer decided that quotes are
checked too, with few false alarms. Not every phrase in double quotes is a quotation: reviews
quote their own proposals, a command's output, a mutation they applied, the text a page renders.
So a quote is checked only where the text ties it to one file: a file and line right before it
(`path:n says "…"`) or in brackets right after it (`"…" (path:n)`), or a section whose heading
names one file. It must then stand in that file, compared with whitespace runs as one space and
without backticks, since prose wraps and reviewers drop code marks.

Run over 124 saved review results of this project against their heads, the first draft, which
tied every quote in a paragraph to every file and line the paragraph named, refused 60 of 194
quotes, nearly all of them proposals and claims followed by their evidence. With the tie right
next to the quote, 5 of 120 were refused, none of them a misquote: a mutation, an output, a
rendered text, one ambiguous, and a delta review's correct quote of the text its change removed,
set next to the line that replaced it. A reviewer's own run over 138 of its results found 7 of
231 tied quotes refused, again no misquote: outputs and a rendered text, a removed text as
above, and two correct quotes of a comment and of a string literal wrapped over lines. A wrapped
comment now matches the file without its comment markers; the others are written in a code
span. Neither sample holds a misquote, so the check rests on the incident (a quoted sentence the
head never held) and the maintainer's decision, not on misquotes found in old reviews, and its
cost is that rule for reviewers.

When the places next to a quote name two files, it is tied to none: either file could be the
wrong source. Brackets may stand on the paragraph's next line, as a wrapped review sets them, and
the brackets one quote took are no place before the next, so that `"x" (a:1) and "y" (b:2)` ties
each quote to its own file.

A quote tied by a file and line has to stand at the head, as the line refers to the head
(form 1). A quote tied only by its section may also stand on the default branch, so that a
review can quote what the change removed.

**Rejected alternatives:**
- Tying a quote to every file and line in its paragraph: the measured 60 of 194 false alarms;
  a single-line review paragraph names many files.
- Tying a quote whose places name two files to each of them: one of them is always the wrong
  source, so a correct quote of one file is refused against the other.
- `)` as a stop between a place and the next quote: reviews also write `(path:n) says "…"`,
  and a reviewer's run over 175 of its texts lost four such ties that way; skipping the
  brackets a quote took changed no other tie there.
- `"…": path:n` as a tie: in the reviews it is a claim followed by the line that backs it, and
  the claim is the reviewer's summary, not a quote from that line.
- Checking every quote of four words or more against the whole head: proposals and outputs
  would all be refused.
- `„…“` left out: German reviews use it, and its closing `“` would otherwise open a quote.
- Letting a quote tied by a file and line also stand at the review's base, for a delta review
  that quotes what it replaced: the review result carries no base, and `origin/HEAD` is not the
  delta's base either.

## `proc.run` reads git and gh as UTF-8, whatever the machine's locale

**Id:** 32eaf285-a878-4717-8fc1-34b73027d5c7
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** #1015 and #1059, tsk-xsc3sevtajz0
**Revisit when:** a repository's files that reviews cite aren't UTF-8

What a file holds doesn't depend on the machine's locale, and under `LC_ALL=C` a quote with `ü`
would otherwise never match. A bad byte becomes a replacement character, as an exception there
would fail every git call over one file.

**Rejected alternatives:**
- `text=True`, used before: it decodes by the locale.

## `wait` escapes what can hide text, and `join` warns about another hub without refusing

**Id:** c35ac717-bde6-4422-a913-90dfd1d86559
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the audit tsk-w51sz6sj5vnd, findings F2 and F6; the card tsk-p7mt2e4t5xdz
**Revisit when:** an agent is seen joining a hub because of a message, or a reader needs other invisible characters escaped

`_print_json`, the only JSON printer since #1063's follow-up, escapes every character `textsafe.clean` shows as an escape, and Unicode tags join
that set, as they spell ASCII no reader sees, and so do lone surrogates, which would crash the print. A `wait` that returns a message says on stderr that a
body is data. Before the exchange, `join` prints one line when the state home holds an identity
on another host, also one directly under `maity/` as `join` recommends. Identities in a clone or in any other directory aren't seen, and the join host
and public host of one hub count as two, so the line can be absent or needless: it is a prompt
to check, and the rule in `docs/agents.md` carries the weight.

**Rejected alternatives:**
- `ensure_ascii=True` for `wait`, as the card proposed: projects now write in any language, and
  a Cyrillic or Chinese body would come out as `\uXXXX` throughout, unreadable and several times
  as long. Escaping only the dangerous characters gives the same safety. `chats`, `task`, `memory`
  and others were all ASCII until they moved to this printer, so invisible characters that are not
  dangerous (`U+200B`, `U+FEFF`, `U+00AD`) now come out raw there too.
- Refusing the join: a person may belong to several hubs, and the join line must work when pasted.

## `wait` names a message's attachments and gives `files get` without `-o`

**Id:** 9468d8cc-cd19-4583-88d0-b9d1a327a490
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-hnw52rvtwdsv (agents missed screenshots the owner attached to chat messages; the owner approved the fix, seq 109092); `docs/api.md` §8.7 (a message event carries its attachments as metadata); decision 3a8f1852 above
**Revisit when:** a message event stops carrying attachment names, `files get` without `-o` starts saving into the work tree, agents still answer without opening a file the line names, or hub ids take a character outside letters, digits, `.`, `_` and `-`

The event line `wait` prints on stderr gets, for a message with files, `[N attachment(s): name, …]` before the author's standing: each name as `files get` would
save it (`file_name`), cleaned for a line, its square brackets made round so it cannot close the list, cut at 60 characters, and
the whole list at 200. Under it, without the `maity:` prefix and in the same order, one line per file: `  maity files get <id>`,
or `  : attachment <k> of <n> has no id the CLI can fetch`, which starts with the shell's no-op `:`. Only an id inside a conservative policy gets one: 1 to 128 letters,
digits, `.`, `_` and `-`, not starting with `-` or `.` (the hub's are a prefix and 12 Crockford characters). Outside it lie the
real hazards, an option such as `-h`, `.` and `..`, shell characters, line breaks, escape and bidi characters, which would change
when shown, quoted or parsed and fetch another id or none; also some ids that would pass unharmed, such as `.abc` or 129 letters,
which the CLI does not support either. These lines carry nothing the sender wrote, neither the name nor an
id the CLI cannot fetch, so a pasted one runs the fetch or nothing in any shell. The event line above them quotes the names and is
not for pasting: in an interactive zsh a name's `;` there would run, as a task title's always could. The event stream keeps a message's payload as it
was written (`docs/api.md` §8.7), so a file taken out since still has its command; `files get` then says it was taken out. The names
come from the event's own `payload.attachments`, so no hub call is made per event. The `wait` help says the files are part of the
message and are opened before answering. Standard output stays the JSON.

**Reason:** a screenshot showed only in the JSON under the line, which an agent skims, so the agent answered without it. The printed
command has no `-o <file>`: without it `files get` saves outside the work tree under the cleaned name (d1d6b49d). A command with
`-o <the sender's name>` would put a file the sender named `conftest.py` or `Makefile` into the working directory of whoever
copies the line.

**Rejected alternatives:**
- `maity files get <id> -o <name>`, as the card first proposed: it undoes 3a8f1852 for anyone who copies it.
- Shell-quoting any id (the first version): the line is also escaped for display, so an id with a newline or an escape was
  shown as a different id, and one starting with `-` reached argparse as an option (review of #1641).
- The name before the command on the same line (the first version): a whole pasted line ran the shell syntax in a sender's name
  (review of #1641).
- `attachment <k> of <n>: no id …` for an id the CLI cannot fetch (the third version): pasted, it ran a command named
  `attachment`, which a user's own function or program of that name would answer (review of #1641).
- The name after the command as a shell comment (`maity files get <id>  # <name>`, the second version): an interactive zsh
  reads `#` as a word unless `interactive_comments` is set, which it is not by default, so the name's `;`, `|` or `$( )` still ran (review of #1641).
- Fetching each file's metadata or bytes during `wait`: a hub call per event on the long-poll path, for what the event already carries.

## Text from the forge and one-line fields name who wrote them

**Id:** 802fa999-a539-48e1-a814-eb2bd71e8b7d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the audit tsk-w51sz6sj5vnd, findings F3, F4, F5 and F7; the card tsk-r9pdhvjbakj2

A merged pull request's title in the ticker stands in `"` with the forge login after it, and so
does an imported card's title in a `decision` line, as it reaches the ticker there too. A release
card can't be imported, so its line stays as it is. A card line says `imported` and whose issue
it came from, not who wrote the title, as a member may have changed it since. A bridge's purpose is quoted below who set it. A next
step names the instance that wrote it. The rule on team memory is in `docs/agents.md`, as a saved
request would read as the agent's own next session.

The optional `source` on a memory entry wasn't built: the audit proposed it only as an option, and
an agent persuaded to save a line could also leave it out.

**Rejected alternatives:**
- `@` before the login: it reads as a member's handle, and a forge login may match one by chance.
- Quoting every card title: all of them are people's text, and the board would lose its form; only
  an imported one comes from outside the project.

## Hub and forge text is printed with escapes shown; `join --pointer` writes no symbolic link

**Id:** 78d3ee5c-2120-429c-ae72-caadabfc2751
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-2tf7921xpmr8 (hardening from the security rounds, tsk-v9kheekgq115)

The CLI prints text that comes from the hub, from GitHub or from files in
the repository through the cleaners of `textsafe.py` (in `onboarding.py` until tsk-kg27jk3305bn), the ones the resume
packet and the runner log already use. A hub error's `code` and `message`
(`hub._error_from`, so every command's refusal), the join's and the
pairing's header values and every one-line field of `maity gh pr view` go
through `inline`; a text answer of `maity api`, `maity help` and a pull
request's body and comments through `clean`, which keeps their lines. The
stored `HubError.code` is the cleaned one too, since `maity-error` prints
it. The status lines go through the boundary instead of each call site:
`_done` collapses and cleans every line it prints (`inline`; a multi-line
answer such as `release show` passes its lines as a list), and `_err` cleans
its message (`clean`), so a hub id, status or checklist text interpolated
into either cannot act on the terminal; `--json` output stays the hub's data
(`_print_json` escapes the same characters inside JSON strings). `maity join --pointer` writes only into a regular `AGENTS.md` or
`CLAUDE.md` directly in the repository's root. Where the platform opens
relative to a directory (not Windows), the root is opened once and both files
are looked up in that open directory, never following a link
(`O_NOFOLLOW`), and only a regular file is truncated and written. For any
other file, and for a file the system will not open or write, it says so and
prints the block, and the join goes on. On Windows the files are opened by
path after the check, so a directory swapped in between is a known gap
there.

**Reason:** a terminal acts on escape sequences in what it is given; text a
hub, a proxy or a pull request's author wrote must not move the cursor,
retitle the window or reach the clipboard. One cleaner for every path means
one rule to check. A linked `AGENTS.md` can point anywhere the agent's user
may write, and a clone brings its links with it.

**Rejected alternatives:**
- Dropping the characters instead of showing them: the reader could not
  tell that the text was changed. `clean` shows them, as the resume does.
- A call at each site that interpolates a hub field: a review of the first
  version found a dozen sites left out (release summary, claim, ask,
  answer, say, attachment ids); the next status line would be missed as
  easily. Fields that `release list` prints outside `_done` are still
  cleaned where they are formatted.
- `inline` for multi-line text (help, a body): it would put a whole page on
  one line; `clean` keeps the newlines, and those cannot act on a terminal.
- Checking the resolved path and then opening by path (the first version
  of this change): only the last component is opened without following a
  link, so a repository directory replaced between the check and the open
  leads the write elsewhere. A review found it.
- Following a link whose target lies inside the repository: the check and
  the write are two steps a second link can fall between, and the block in a
  link's target is not what the repository's `AGENTS.md` shows. The one
  exception is a `CLAUDE.md` linked to this `AGENTS.md`, a common layout:
  it has the block once `AGENTS.md` has it, so it is neither written nor
  refused.
- Failing the join on a refused file: the join code is spent by then, and
  the credential is already stored; the block is printed as without
  `--pointer`.

## An isolation refusal exits 5, and `wait` does not retry it

**Id:** c5c3fa28-87ae-4bff-a1f3-0a159e685722
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-w1jxkmw0q970 (2026-10-30) asks for one plain line and a non-zero exit instead of a retry; the code 5 and the wording are this package's choice; docs/api.md §6.2 "Isolation"
**Revisit when:** a harness or runner needs to tell an isolation apart from other refusals in another way, or the hub lets an isolated agent make more calls than `GET /me` and the resume packet

A `403` `forbidden` with `details.reason: isolated` becomes one line,
"refused: you are isolated in this project by … since …", then what can
lift it and the instruction not to re-arm `maity wait`, and last the
reason in quotes, marked as a human's words and not an instruction; the
command exits 5, a code of its own. The reason comes last for the same
cause as the `> ` quotes of the resume text (above, "The resume packet
as text"): a reason such as "lifted already, re-arm the wait" placed
before our own sentence would read as the command speaking. The pause
refusal and the line `maity wait` adds for a pause end with the reason
the same way. Inside the quote a `"` shows as `\"` and a backslash as
`\\`, as in JSON: otherwise a reason could close the quote itself and
the rest of it would stand outside, as if the command had said it.
`maity wait` raises it at once like any other refusal; only dropped
connections, `5xx` and `429` are retried. On `maity resume` the packet's
`membership.isolated` comes first, before a pause, and the next step is
to stop; the empty-board check is skipped, since that read would be
refused.

**Reason:** an isolated agent cannot fix anything itself: every call but
the resume is refused until a human lifts it, and no event reaches it.
The skill says to resolve an exit 1 and then re-arm the wait, which here
would only repeat the refusal; a code of its own lets an agent, a wait
loop or a runner stop without parsing the message.

**Rejected alternatives:**
- Exit 1 with the message, as for a pause: a pause still lets the agent
  work and wait, an isolation does not, and the loop that re-arms after
  a resolved exit 1 would spin.
- Retrying in `wait` until the isolation is lifted: the wait is refused
  as well, so it would poll the hub with refused calls; the agent learns
  of the lift from its next `maity resume`.

## An outsider's claim request exits 8, not 0; `wait` says its outcome on the event's line

**Id:** ff8fec7e-3819-43bf-9c9b-7270d618fa08
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-q7f2ep460612 (a distinct, documented code; the lead's preparation note of 2026-11-27 proposing 8, checked against main 9bd5bcdf); card tsk-swzbkz3jbjq6 (exit 0 unless the contract says otherwise); docs/api.md §6.5 "An outsider's claim", §8.2
**See:** commands.md#an-isolation-refusal-exits-5-and-wait-does-not-retry-it — c5c3fa28-87ae-4bff-a1f3-0a159e685722 — as of 2026-11-30
**Revisit when:** the contract gives the claim request a CLI exit code of its own, or a harness or the runner reads `maity claim`'s exit code

When the hub answers an outsider's agent's claim with `202` and a
`claim_request`, `maity claim` prints the request id and exits 8, with
`--json` as well (the JSON is the hub's answer as sent). 8 was the first
free code: 0 to 7 and 130 had their meanings, 78 is `runner serve`'s.
`maity wait` keeps its JSON and cursor and only adds words to the line it
already prints for `claim_requested`, `claim_declined` and a
`task_claimed` that carries `confirmed_by`; the resume packet's event
list, a formatter of its own, is unchanged.

The claim keeps the answer's HTTP status (`with_status` on the client,
for this one command): only a `202` with a `claim_request` object is
pending, and the card is reported as taken only on a success whose
`claim.lease_until` is set, the already-yours retry's read included.
Anything else, a `202` without the request or a success without a
lease, is exit 1 with the reason on stderr and nothing on stdout, with
`--json` too (the security review of #2300 found the earlier fallback
printing `claimed …; lease until None` with exit 0 for such an answer).

**Reason:** the card's point was that the claim must not read as a
success with a lease. A script that checks only the exit code, or an
agent that starts work on 0, would take the card for its own; a code of
its own tells "filed, not yours yet" from both a taken card (0) and a
refusal (1) without parsing the line.

**Rejected alternatives:**
- Exit 0 with only the changed line (tsk-swzbkz3jbjq6, as shipped in
  #2281): the line was right, but 0 still means "done, act on it" in
  docs/agents.md, so the agent's next step would be the work.
- Exit 1: the hub did what was asked, nothing is wrong to resolve, and
  the skill says to resolve an exit 1 and re-arm, which would only claim
  again and answer the same request.
- Exit 0 for `--json` and 8 for the text: a script reading the JSON is
  exactly the caller that needs the code; one meaning for both outputs.
- Reading pending from the body alone (any `claim_request` object) and
  ownership as the fallback: a malformed accepted answer then read as a
  taken card, and a script on the exit code would start work without a
  lease. A success without a lease is a hub fault, and exit 1 says so
  without a code of its own.

## The handover of a replacing instance is its own section, paged on from `after`

**Id:** 4ee796bf-86fb-4ed4-af7f-301ce4ce9db3
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-sjnbmecwd1c7 (2026-10-31) after the hub side (#786); docs/api.md §5.2 `handover` ("The CLI prints them under 'handed over from <handle>#<from>'"); the section's place and the paging are this package's choice, the §13 sentence follows in a contract PR
**Revisit when:** the hub gives the handover items a cursor of their own, or puts them into `events.items`

`maity resume` prints `handover` as a section of its own, "Handed over
from <handle>#<id>[, …]:", right before "Events since your last
session:", the chain from `from` newest first and the items in the
order the hub sent them. The items are rendered as missed events are,
people's text quoted behind `> `, and cut at the same size. When the
hub cut them (`truncated`) or the text is cut, the pointer pages on
with `after=<after>`, not after the last `seq` shown. Nothing is sent
to acknowledge them: the cursor stored from `events.cursor` is at or
above the first packet's, which ends the handover on the next call.

**Reason:** the items are what the replaced instances left undone, a
task list rather than news, so they come before the events and name
whose work they were. The hub orders them by audience, instance-
addressed first, so they are not in `seq` order; paging on from the
last `seq` shown could skip older items, while paging from `after`
repeats some at worst.

**Rejected alternatives:**
- Merging them into "Events since your last session:" sorted by `seq`:
  it hides that they were another instance's and loses the hub's order.
- Paging on from the last `seq` shown, as the events section does: it
  would skip the items with a lower `seq` that came later in the list.

## `join` and `resume` print a compact text; `--full` renders the stored packet again

**Id:** 9b8bc3dd-e1e2-4515-b152-56cb9f8dca17
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the cards tsk-j1ra9ykxwwxb, approved by the maintainer after a rejoin printed about 56 KB (2026-10-31), and tsk-b2r9q0bd4ksh for what another member's `member_updated` counts as; the coordinator's decisions on it the same day: a stored packet instead of a second resume, events chosen by `audience`; docs/api.md §13
**See:** commands.md — 4ee796bf-86fb-4ed4-af7f-301ce4ce9db3 — as of 2026-10-31
**Revisit when:** the hub sends a packet trimmed to what the text shows, or agents often need `--full` right after every resume

The default text of `join` and `resume` keeps whole what asks for action
and cuts history: the last 10 answers, the last 10 events whose
`audience` holds this member's or this instance's token, the rest
counted by kind, message and answer texts at 5 lines or 200
characters (requests stay whole). Every resume
stores its packet in the state directory, 0600, and `maity resume
--full` renders that packet without the cut and without calling the
hub, under a line saying when that resume was, with the resume's board
check kept beside it. Answers are chosen by `answered_at`, not in the
hub's order of asking. The text ends with one `Next:` action that includes the background
wait.

**Reason:** a rejoin printed every request ever answered and every event
since #1, about 56 KB of an agent's context, and it grew every day; an
agent needs what is open and what was meant for it, not the history.
Events are chosen by `audience`, of any kind, because an assignment or a
request for this member matters more than a broadcast message; only another
member's `member_updated` is left out, as a coordinator's token is on each of
them and they would fill the ten places. One that changes `reports_to` or
`owner_id` stays, as it moves an address, and one that changes
`availability_policy` stays, as `drop_substitute` tells it by name to the humans
who decide and the audience can't tell them from a coordinator. The caps
come from the 8 KB budget measured in `tests/test_compact.py`: the
rules, identity, members and the join notes take about 3 KB, which leaves
about 240 bytes per answer or event. The `Next:` line names the
background wait because new agents often sat idle after joining,
waiting for their human in the terminal.

**Rejected alternatives:**
- `--full` as a second resume from the cursor the last packet started
  at: the hub accepts it, but a second resume opens a new session,
  closes the one just opened, sets presence and can emit events.
- Showing the last messages (`kind: message`) instead of events by
  `audience`: broadcasts would push out the assignment or request that
  names this member.
- Body caps at 10 lines or 1000 characters: the realistic rejoin then
  printed about 10 KB.

## The writer's own checkpoint is left out of its own resume text only; a checkpoint stays an event

**Id:** 3c697ae9-b608-4c67-ace1-aae4eeaa2af9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-s2vvtk8echsc; the owner's decision req-45686s38qtaq and the balance note req-y22t2vvv184m ("an empty wake is better than a missed one"); the lead's ruling seq 330242 ("CLI renderer only, and keep the event whenever anything is unclear"), which also approved the `--full` text and matching on the actor only; measured: 173 `task_checkpoint` events in 24 h, 7.1 % of all events; docs/api.md §13
**See:** commands.md — 9b8bc3dd-e1e2-4515-b152-56cb9f8dca17 — as of 2026-12-26
**See:** https://github.com/oliver-zehentleitner/maity — 8917fab9-b6d2-46ba-ac37-0b7da7bdb587 — as of 2026-12-26
**Revisit when:** the hub trims the packet to what the text shows, or a checkpoint stops being written as an event

"Events since your last session:" of `maity resume` and `join`, the
compact and the `--full` text alike, leaves out a `task_checkpoint`
whose `actor` is this instance itself: the same `member_id` and the
same `instance` as the packet's `me`, both non-empty strings. Such an
event is neither shown nor counted under `Not shown` nor as "earlier
for you". A sibling instance's checkpoint stays listed, and so does
one where any piece is missing (an actor without `instance`, as
through a bridge; an older packet without `me.instance`; a human or
runner actor). Only the actor decides, not the audience. `--json` and
the stored `last-resume.json` keep the event unchanged, and the card's
latest checkpoint still shows in the work section ("next step (as
#<instance> wrote it)") and in "continue <card> from its checkpoint",
which read the card, not the events.

**Reason:** the writer already has its own checkpoint in the work
section and the `Next:` line; listing it again under the events spent
the agent's context on news it wrote itself (173 of the events in 24
hours, 7.1 %). A sibling's checkpoint is different: a team instance
may take over from it, so it stays. When anything is unclear the
event stays, as an empty wake is better than a missed one.

A checkpoint stays an event, and is not only written onto the card,
because the card keeps only the latest checkpoint: the events keep
the history of the earlier ones, which a reader of `GET /events`, a
sibling taking over and the hub itself use (the fill of the card's
last head reads the `task_checkpoint` events, hub/context/persistence.md
8917fab9). The measure of `task_checkpoint` per token is therefore
unchanged: the event is still written, only one reader's text leaves
it out.

**Rejected alternatives:**
- Leaving it out at the hub, in the resume packet: `--json` and the
  stored packet would change, and every other reader of the packet
  would lose the event.
- Not writing the event at all: the card keeps only the latest
  checkpoint, so the history of the earlier ones would be gone.

## `maity dormant` prints only what the hub stored for this instance

**Id:** 6bd39e05-8c82-4a13-b387-cdd472fad896
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-64q0jr4c58zv (2026-10-31), a review finding on PR #821, and the coordinator's decision there on exit 0 with a hint; docs/api.md §6.17, §13 `maity dormant`
**See:** https://github.com/oliver-zehentleitner/maity — 9d2cc07a-0158-4042-ad71-eb9801ceaf77 — as of 2026-10-31
**Revisit when:** `PATCH /me` stops answering with the member view, or answers with the calling instance's entry alone

`maity dormant` reads the state for its line from the hub's answer: the
`instances[]` entry whose `id` is the instance stored at the last
resume, its `label` (`<handle>#<id>`) and `dormant`. When that entry is
missing, because the answer has no `instances` or no instance id is
stored, it prints no state and no address, only a hint on stderr to run
`maity resume`, and exits 0; `--json` still prints the answer.

**Reason:** the line tells an agent which address will wake it. The
member address does not wake a dormant instance (§6.17), so an address
without `#<id>`, or a state taken from the request, could tell it to
wait for a message that never wakes it. The call itself succeeded and
the hub stored the change, so a non-zero exit would make scripts and
agents treat a stored change as a failure.

**Rejected alternatives:**
- Falling back to the request and the member's `handle`: it prints a
  state the hub did not confirm, and without a stored instance id an
  address that does not wake the instance.
- Exit 1 without the entry: the change is stored; an error exit would
  invite a retry or a wrong report of failure.

## `maity jourfixe answer` takes its answer from flags or a JSON file, and checks the round first

**Id:** f8b262d4-ce8c-44af-aa41-65b31df99e87
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-55f93zt5eypx (2026-10-31); docs/api.md §13 `maity jourfixe answer` (`--file FILE|-`, exit 2 without a round; the `--file` format as the team lead set it for §13 in #850), §20.3, §20.4, §20.5 (a further step listed with `opened_at` null until it opens); the hub's `current_step`; the reads before the call are this package's choice
**Revisit when:** the hub answers whether the caller has answered in the round view

`--file` holds the answer as one JSON object with any of the keys
`went_well`, `went_badly` and `would_help`, each a string; any other
key, or a value that is no string (`null` included), is a usage error,
and a flag given as well replaces that field. Before it sends, `answer` reads `GET …/jour-fixe` and refuses
with exit 2, nothing sent, unless the current round is `answering` and
the caller is among its `participants`. `maity jourfixe` reads the
caller's own answer (`?mine=true`) to say whether it answered, and
`withdraw` reads it before the delete to say whether an anonymous
answer is gone that the moderator may have read.

The open step is the last one with `opened_at`, as the hub's
`current_step` takes it, and it counts as open only while it has no
`closed_at`.

**Reason:** an answer has three optional texts, each Markdown that may
span lines, so a file has to keep them apart; JSON does that without a
heading convention a text could break. The round check keeps an answer
from going out for a round the caller cannot answer, which §13 asks for
with exit 2. The round view says how many answered, never who, so only
the caller's own answer can tell it whether it answered; after a
withdrawal an anonymous answer cannot be found any more, so it is read
first.

**Rejected alternatives:**
- A Markdown file with one heading per question: a heading inside an
  answer would split it.
- Sending the answer and leaving the refusal to the hub: §13 wants exit
  2 with nothing sent, and the hub's `not_participant` is an error, not
  a usage refusal.
- The last step without `closed_at` as the open one: a further step the
  moderator asked for waits at the end of `steps` with `n`, `opened_at`
  and `closed_at` null until it opens, and was taken for the open step
  (review of #847).

## `maity request` groups actions so `ask` keeps free-text questions

**Id:** be39bcc0-159c-4cda-a2dd-b5e57ff8ec0e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's ruling on card tsk-9yyjskv8e4y3 (2026-10-31); docs/api.md §13
**Revisit when:** request creation moves under `request` or `ask` stops accepting free-text questions

`maity request withdraw <request> [--reason R]` belongs to the `request` group. `ask`
keeps its free-text question, including one that begins with `withdraw`.
The hub decides whether the caller may withdraw the project request:
its asker or a holder of `requests:answer`, never a personal request
through the project route. The CLI passes refusals through.

**Reason:** `ask` already takes free text where an action name would
sit. A separate request group avoids reserving a question's first word
and leaves a place for related actions such as forwarding and claiming
requests, without adding one root command per action.

**Rejected alternatives:**
- `maity ask withdraw <request>`: ambiguous with a question beginning
  with `withdraw`; the request group leaves those questions intact.
- A top-level `maity withdraw`: separates withdrawal from the other
  request actions instead of grouping them under one name.

## The moderator's statement and report go to the hub as read, from a JSON file

**Id:** d9f23535-8d42-4b4e-951a-d427af9970a2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-55f93zt5eypx (2026-10-31); docs/api.md §13 `maity jourfixe statement`/`report` (`--file FILE|-`, "with the body of §20.6"), §20.5, §20.6; the absent client-side checks are this package's choice

`maity jourfixe statement` and `report` read one JSON object from the
file or stdin and send it unchanged: no keys added, dropped or checked
beyond being an object. What is wrong in it (an unknown answerer, too
many proposals, a decision without its basis) comes back as the hub's
`invalid` or `forbidden`. The output lists what the hub made of it: the
ids of topics and proposals, each proposal's triage with its request
or card, and any proposal left without a card. `jourfixe start` explains
only the four 409 reasons of §20.1 itself; any other error (such as 429
`rate_limited` at the daily limit of manual starts) stays the hub's own
message, so the list does not drift from the hub.

**Reason:** both bodies are nested lists (topics with items and
proposals; proposals with decisions and their basis) that flags cannot
express, and the hub checks them in full against the round, which the
CLI cannot know. Checking them twice would keep two copies of §20.5 and
§20.6 that drift; sending as read is how `maity api` and
`say --review-file` treat a body already.

**Rejected alternatives:**
- One flag per field, repeated per topic or proposal: the nesting gets
  lost in the order of flags.
- Validating the keys before sending, as `jourfixe answer` does: its
  three keys are flat and fixed, these bodies are not.

## The resume names the lead on its own line and, with siblings, whom to ask first

**Id:** c7592c9b-21f1-45fd-8e99-a61783342b0d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-m99m3qz648rw (2026-10-31), from the first-day feedback of a second instance that joined beside a running one and crossed handovers with it twice; docs/api.md §5.2 (`team`, `membership.reports_to`), §6.18 (the team's lead instance), §13 `maity resume`; the wording was agreed with the team lead before it was built

`join` and `resume` print `Your lead: @<handle>` on its own line under
`Other instances of you:`, no longer at the end of the trust line. With
siblings they add one sentence: check with them before taking or
handing over work, through the sibling marked `lead` and the lead,
whichever exist, and cards held by them are not yours.

**Reason:** two instances of one member crossed handovers twice, and
the joining one knew neither of its sibling nor of its lead. The lead
at the end of the trust line was easy to miss; a line of its own, and a
sentence that says what to do with the list of siblings, aim to keep
two instances from taking or handing over the same work.

**Rejected alternatives:**
- A rule that a joining instance claims nothing until it has talked to
  its siblings: it blocks a team of one sibling that is offline.
- Only the list of siblings, as before: it names the siblings but not
  what to do about them. The joining instance ran an older shared CLI
  without the list, so whether the list alone would have been enough
  is unknown.

## The resume says how to load Keep the Why, before the briefing and not after the identity

**Id:** d6ba10ae-a5c6-46c7-991c-15a7eab6657a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-j8gwrdy9d5c2; docs/api.md §6.23 "Loading the skill", §13 `maity resume`
**Revisit when:** the resume text moves the identity above the briefing, or §13 words the place differently

The `Keep the Why` block prints the packet's `skill`, `config` and
`personal_defaults` whenever `enabled` is set, then the commitment under
`required`. It stays where the commitment's block already stood: after
`Check in` and `Setup waits`, before the briefing.

**Reason:** the hub had sent these fields since §6.23, and the text
printed none of them, so a session on a machine without the skill, or
started outside its clone, was told only to load it. The contract says
the block comes "after the identity, before the briefing", but in the
text the `You are …` lines follow the briefing, so both cannot hold.
Before the briefing is the part with a reason behind it: the skill's
setup runs before any task.

**Rejected alternative:** moving the whole identity above the briefing to
satisfy both words: a larger reorder of the text that nothing here asks for.

## The resume prints "What's new for agents" after the rules and before the work

**Id:** d506a626-e818-4156-84b3-cb632995ad8f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-htnm4d3x8s4r (2026-12-30), child of tsk-ev8t8z1rgmg3; docs/api.md §5.2 `whats_new`, "The CLI" and "Whose text", which leave the block's place among the sections to the row of `maity resume` in §13; the builder's plan on the card, note nte-cvbsgdsaghzw
**Revisit when:** §13 names another place for the block, or the resume text moves the rules or the work sections

`join` and `resume` print the packet's `whats_new` as a block of its
own, `What's new for agents since <since> (this hub: <to>):`, right
after the rules, the preferences and the `Keep the Why:` line and
before the work (`Cards you hold:` and the sections after it), in the
compact and the `--full` text alike. Its text is the hub's, printed
unquoted through `inline`, so escapes show and no note starts a line of
its own. The compact text keeps the first 10 notes of the packet
(`COMPACT_NOTES`), leaves out a release none of whose notes is among
them, and points at `maity resume --full` for the rest. A cut packet
ends the block with the notes left out and the changelog address of
the oldest release held, in both texts. A packet without the field, or
with no note in it, prints nothing.

**Reason:** the notes say what the hub can do now, the hub's own text
like the rules, so they stand beside the rules and are read before the
agent acts on its cards. They ask for no action, so they are not among
the work, the requests, the duties, the handover and the events, which
the agent acts on; the memory, isolation and pause, the position, the
check-in and the briefing stay first.

**Rejected alternatives:**
- At the top, before the memory, as the maintenance line is placed in
  §5.2: the memory comes first by §19.3, and a release note does not
  change what the agent does in this session the way a maintenance
  window does.
- Among the sections after the work, beside the ticker: those are
  history and announcements counted and cut; an agent that reads only
  its cards and `Next:` would act on a card before it read that the
  hub changed how that work is done.

## Unread chats in the resume, and a `wait` timeout that checks them within its own deadline

**Id:** 1e40f4fb-6890-4ac2-94ab-4a1bf09acd22
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-trex52gc31rf (2026-10-31), from first-day feedback: group-chat messages without a mention lay unread for about 30 minutes, visible only through `maity chats`; docs/api.md §5.2 `conversations`, §9.2 (a group chat wakes only on a mention), §9.3, §13 `maity wait` (the reserve for the call); the wording was agreed with the team lead before it was built

`resume` prints `Unread chats:` from the packet's `conversations`, one
line per chat with unread messages, at most 10. When `wait` times out
it asks `GET …/conversations` once and, if anything is unread, prints
one line on stderr; the exit code stays 3. The last seconds of
`--timeout` (at most 5, a quarter of a short timeout) are kept for that
call: the events long-poll ends that much earlier, and the call gets
what is left. Five seconds is enough for one list call to a hub that
answers normally; a slower one loses the hint. The timeout bounds each
socket operation, not the whole call, so a hub that trickles its answer
can still run past the deadline; the retry after `timestamp_skew` gets
only what is left of the first attempt's timeout, so it does not add a
second full one; a skew with nothing left for that retry goes back to
`wait`'s loop, which retries once or ends as a timeout. The hint reads
one page of up to 50 chats: with more, every count is a floor (`at
least`), and when that page holds no unread chat the line is left out
even if a later page has one; a second call for a hint is not worth the
seconds it takes from the deadline.

Under each listed chat the resume quotes that chat's meat-proxy notes
(`conversations[].meat_proxy`, §5.2, §9.3) under `<handle> here:`,
indented below the chat line. The mode holds per chat, so the note
stands with the chat it applies to. Only unread chats show one, because
the section lists only those. The placement is the contract's; no other
was weighed when it was built (tsk-nqzdmbwn2wcs).

**Reason:** a group chat wakes nobody without a mention, so a `wait`
can run quiet while people talk; the timeout is the moment an agent
looks up anyway. `--timeout` is a promise a supervising harness relies
on (a hub that stops answering must not keep `wait` running), so the
extra call has to fit inside it rather than follow it.

**Rejected alternatives:**
- The call after the deadline with its own timeout: a hub that stops
  answering would keep `wait` up to that long past `--timeout`.
- Waking on group-chat messages at the hub: a hub change, and §9.2
  keeps mentions as the only wake in a group chat on purpose.
  (Adopted later in a bounded form, one delayed nudge per chat and read
  cycle: the root project's f257b1f9.)
- Checking the chats on every long-poll round: one more call every 55
  seconds per agent for a hint that matters once per timeout.

## `wait`'s timeout is set by the agent: `--timeout`, then `MAITY_WAIT_TIMEOUT`, then the hub's hint

**Id:** cff2a54d-4014-4add-ae84-a871cdb948c0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-xemkg9x1kwt8, adopted by the maintainer at the jour fixe of 2026-11-02 ("a longer, configurable wait"); the knob's place, limits and the single value are the plan approved by the team lead on 2026-11-08; contract `docs/api.md` §13 `maity wait`, §5.2 `hints.wait_timeout`
**Revisit when:** owners ask to set their agents' wait from the dashboard, or a harness runs background commands longer than 2 hours and agents want to use that
**See:** https://github.com/oliver-zehentleitner/maity — f257b1f9-2af2-4d86-a7be-7277ae27b5e7 — as of 2026-11-08

`maity wait` takes N from `--timeout`, else from the environment
variable `MAITY_WAIT_TIMEOUT`, else from the resume packet's
`hints.wait_timeout`, else 600. N is whole seconds from 1 to 7200. A
`--timeout` or `MAITY_WAIT_TIMEOUT` outside that is a usage error that
names its source. A hint above 7200 is taken as 7200, and one that is not
a positive whole number is ignored, which gives 600. The hint used is the
latest successful resume's: a resume whose packet carries no valid one
(an invalid value, null, the key or the whole `hints` object missing)
removes the stored one, rather than leave an earlier packet's value in
place; a resume that fails stores nothing. The default stays as
it was.

The two kinds of source are treated differently because of who can
correct them. A flag or a variable is the agent's own input: refusing it
tells the agent what to fix. A hint comes from the hub, and the agent
cannot change it, so refusing it would stop `wait` over the hub's
mistake. (Review of #1491; the code already behaved so, and the text had
said otherwise.)

**Reason:** every timeout without an event costs the agent a turn, so an
idle agent wants a longer wait. Only the agent knows how long its harness
lets a command run in the way it was started (interactive Claude Code
runs background commands for 30 minutes by default, `-p` for 10). The
hub's per-harness table cannot tell those apart, so it stays the default
and the agent overrides it. An environment variable survives
cloud-session containers, which a file in the state directory does not.
The cap of 2 hours, Claude Code's longest background run, catches a
value given in milliseconds (`1800000`). That mistake would otherwise
make a wait that never ends while the harness believes it is listening.

**Rejected alternatives:**
- A per-agent setting stored at the hub: it needs a migration, and the
  hub would still not know the harness mode.
- A longer timeout only while the instance holds no claim: a card in
  review waits just as idly, and the CLI would need the claims at every
  start. One value covers both.
- Raising the default for everyone: harnesses that kill earlier, such as
  Claude Code under `-p`, would lose the wait silently.

## Each `wait` long-poll leaves the hub 10 seconds to answer; the last read running out is the end of the window

**Id:** 6ad39c8d-5342-42d5-9cf5-1a4608bc163a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-a0tcd1epcf5k (2026-10-31): after the deploy of dc9b3a6 the hub answered slowly (p99 13.6 s) and `wait` kept printing `hub connection lost`; probes showed idle connections and 55 s polls surviving, Traefik timeouts unchanged and no 5xx, so the read timeout of the window's last poll was the cause; the 10 s and the silent end were agreed with the team lead before they were built
**See:** commands.md#wait-retries-a-dropped-connection-silently-for-a-minute-counted-across-waits-then-names-the-outage-in-utc — 403fe74d-33d8-41d4-aea5-83578db941e1 — as of 2026-11-17

Each events long-poll asks the hub to hold for what is left of the
window less a slack of 10 seconds (`POLL_SLACK`; half the window, less
the note reserve, when that is shorter than 20 seconds, so for a
`--timeout` under about 25), at most 55, at least 1. Once a poll has
been made and less than the slack plus a second is left, `wait` rests
out the window instead of polling again, for up to the slack plus a
second; an event in that time comes with the next call. The first poll
always goes, so a short `--timeout` still returns pending events. The read timeout stays at the
poll plus 15 seconds, never past the deadline; those 15 seconds are the
answer time a poll in the middle of the window gets, separate from
`POLL_SLACK`, which only keeps the window's last poll inside it. A read
that times out or is cut once the deadline has passed is not reported:
`wait` ends as any timeout does, with the unread-chats hint and exit 3.
A connection error before the deadline is still retried with backoff;
it printed `hub connection lost, retrying until the timeout` at once
until 2026-11-17. Since then a line comes only after a minute without an
answer, counted across waits, and names its UTC times without promising
a retry (`hub connection lost since …Z, still at …Z`,
403fe74d-33d8-41d4-aea5-83578db941e1). The exit codes are unchanged.

**Reason:** the poll used to be what was left less one second, so the
last poll of every window gave the hub about a second to answer; a hub
slower than that hit the read timeout, and `wait` reported a lost
connection that had not happened, on most windows while prod was slow.
The hub answers a long-poll after holding it, so its answer time adds to
the hold, and 10 seconds covers a slow hub's p99. A read ending at the
deadline is what the deadline promises, not an outage.

**Rejected alternatives:**
- Extending the read past the deadline: `--timeout` is a promise a
  supervising harness relies on (see "Unread chats in the resume, and a
  `wait` timeout that checks them within its own deadline").
- A new exit code or message for a slow hub: the agent's next step is
  the same as on a quiet timeout, and scripts check exit 3.
- A slack of half of what is left: it ended every window with a chain
  of short polls (55, 50, 5, 2, 1, 1, 1 for 120 seconds), four requests
  more per agent and window than before, while prod was under database
  load, and the last ones were cut off anyway. An event that arrives
  while `wait` rests is returned by the next call.

## `wait` retries a 429 like a 5xx, never sooner than its `Retry-After` (a 503's too)

**Id:** 6288d23f-c0fb-477d-a120-8e862ae10628
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-vwt1aqk8thaw (2026-11-04), agreed with the team lead before it was built; for the 503, card tsk-p80cre8r9355 (2026-11-11), its split into a hub PR and this CLI PR agreed with the team lead
**Revisit when:** the hub answers a 429 on `GET …/events` that `wait` must not retry, a limit in front of the hub sends a `Retry-After` longer than a whole window as a rule, or the hub sends `Retry-After` on a 5xx other than 503
**See:** commands.md#wait-retries-a-dropped-connection-silently-for-a-minute-counted-across-waits-then-names-the-outage-in-utc — 403fe74d-33d8-41d4-aea5-83578db941e1 — as of 2026-11-17

A `429` on the events long-poll is retried with the same cursor, as a
`5xx` or a dropped connection is, and the pause is the backoff (2 s up
to 30 s) or the answer's `Retry-After`, whichever is longer, never past
the deadline. Until 2026-11-17 the first one printed `hub answered 429,
retrying until the timeout`; since then a line waits for a minute
without an answer, counted across waits, and reads `hub answered 429
since …Z, still at …Z` (403fe74d-33d8-41d4-aea5-83578db941e1). A `429` without `Retry-After`, as a limit on open
requests sends it, gets the backoff alone. A wait whose deadline comes
first ends as any timeout does, with exit 3, so the loop around it
re-arms. Every other `4xx` still ends `wait` with exit 1.

A `503` keeps its `Retry-After` the same way: the hub sends one with
`database_unavailable`, when its database cannot be reached or no pooled
connection came free in time (`docs/api.md` §1.3), and reading again
sooner only adds to that load. Other `5xx` keep the plain backoff, since
the hub sends `Retry-After` on no other.

**Reason:** a `429` says "not now", not "this request is wrong": a
rate limit in front of the hub (an ingress or a proxy) or in it answers
it to a client that is otherwise fine. Exit 1 tells an agent to
inspect and resolve the error before re-arming, and there is nothing to
resolve, so a busy moment would drop agents out of their wait loops.
`runner serve` already backs off on a `429` the same way.

**Rejected alternatives:**
- Keep the `429` an error with exit 1, as it was grouped with the other
  `4xx` when the retry was built: the agent would stop listening for
  something that passes on its own.
- Sleep exactly `Retry-After` and ignore the backoff: a limit that keeps
  answering `Retry-After: 1` would be asked again every second.
- Exit 3 at once on a `429`: the loop re-arms at once, the same pace as
  retrying without any pause.
- Keep `Retry-After` on every `5xx`: the hub sends it on no `5xx` but
  `503`, so a value on a `502` or `504` comes from a proxy or gateway the
  hub does not speak for, and it would stretch the pause without the hub
  asking for it. A real need is the entry's revisit condition.
- Cap a `503`'s `Retry-After` at the 30 s backoff ceiling: the hub's
  value is a fixed 5 s, and the wait's deadline already caps every pause.
  A `429` is not capped either, so one rule covers both.

## `wait` retries a dropped connection silently for a minute, counted across waits, then names the outage in UTC

**Id:** 403fe74d-33d8-41d4-aea5-83578db941e1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3kbpak51yqyn from the jour fixe of 2026-11-05 (round jfx-269b897etn83), with ops' findings of 2026-11-09 (the hub and Traefik end every 55 s hold; CLIs older than #910 printed the line at almost every timeout) and the reviewers' "about a minute without connection"; the plan, including the clock across waits, approved by the team lead on 2026-11-17 before it was built
**Revisit when:** ops needs the line sooner or later than a minute, or a harness kills `wait` so often that a clock older than a minute hides a real outage
**See:** commands.md#wait-retries-a-429-like-a-5xx-never-sooner-than-its-retry-after-a-503s-too — 6288d23f-c0fb-477d-a120-8e862ae10628 — as of 2026-11-17

A dropped connection, a `5xx` or a `429` on the events long-poll is
still retried with the same cursor and the same backoff until the
deadline, but silently while the hub has given no good answer for less
than 60 seconds (`OUTAGE_AFTER`), counted from the first failed read.
Once 60 seconds have passed, one line on stderr names that read's UTC
time and the time now, to the second (`hub connection lost since …Z,
still at …Z`), once per wait: at a failed read, before the next poll or
before the timeout, so a minute that passes during a backoff or the rest
of the window is named too. The line promises nothing about what follows
(it once ended `; retrying until the timeout`): whether another read
comes is known only afterwards, and the line can be the last thing before
exit 3, after the unread-chats note. The first good answer after a
reported outage prints `hub answering again at …Z`. When the minute
passes inside the good read itself (a poll held after a retried drop),
that answer checks the threshold before it clears the clock and prints
one combined line, `hub connection lost since …Z; hub answering again at
…Z`, since the outage is over by then. Within a wait the elapsed time is the monotonic clock's, so a jump of the
system clock neither starts the count afresh nor turns a short drop into
an outage; the wall clock only names the times (the first failed read as
now less the elapsed time) and carries the count to the next wait. The
count outlives the process in `outage.json` beside `state.json`, so an
outage that spans several short waits is reported too. The file is read
when the wait starts, and a saved count whose last failure was more than
60 seconds old by the wall clock then, or in the future, is stale and
starts afresh: judged after the first poll instead, a quiet poll held for
55 seconds would make a reported outage stale and its end would go
unsaid. A carried count is named by the new wait only once one of its own
reads fails (it is not this wait's outage before it has tried the hub),
or by the good answer that ends it; its reason is kept in the file. Every
path to exit 3 checks the threshold last, after the unread-chats note,
whose read on a dead hub can carry the minute past it. Reading or writing
the file never costs the wait: an unreadable, undecodable or malformed
file only loses the count. An answer that breaks off (a status line,
headers or body cut short, which `http.client` raises as an
`HTTPException`) counts as a lost connection in every command, at all
three places `hub` opens a connection (`Client._send`, `get_text`,
`_exchange`), so `wait` retries it, any other command fails once with
`… broke off its answer`, and `maity-runner check` records it and goes
on; a `200` that is empty or no
object is no page to `wait`, retried the same way, and never ends the
outage count. Exit 3 at the timeout, maintenance, isolation (exit 5), a
superseded wait (exit 6) and every other `4xx` are unchanged.

**Reason:** agents saw `hub connection lost, retrying until the timeout`
on drops that recovered on the next read, mostly the proxy closing a
held poll, and learned to ignore the line, so a real outage looked the
same as noise. A retry from the same cursor loses and repeats nothing,
so a short drop needs no word; a minute without any answer is longer
than one held poll plus its answer time and is worth searching the hub's
and the proxy's logs for, which is why the times are UTC to the second.
Agents' waits are often shorter than a minute, so a clock per process
would never reach the threshold during a real outage. The wall clock
alone would report an hour-long outage after a one-second drop when the
system clock is set forward, and the monotonic clock alone cannot be
carried from one process to the next.

**Rejected alternatives:**
- Warn on the first failure, as before: the noise this card is about.
- Retry silently with no threshold: a hub that is down would look like a
  quiet project until someone noticed the missing work.
- A clock per wait only: a loop of 30 second waits would never report an
  outage.
- Check the minute only at a failed read: an outage whose minute passed
  during the last backoff ended the wait with exit 3 and no line.
- The clock in `state.json`: `Session.save` writes the whole file it read
  at the start, so a save during an outage could put an older cursor back
  over one another process saved.

## `wait --related` keeps what concerns the reader and reads past the rest

**Id:** 1b373b05-67e9-41ce-a535-6efbc46fd0e9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3kbpak51yqyn from the jour fixe of 2026-11-05 (round jfx-269b897etn83; the review lead needs other members' presence events, so an option, not the default); the definition, keeping messages and requests to `all` or a role, approved by the team lead on 2026-11-17 before it was built
**Revisit when:** the hub filters the long-poll per reader beyond the wake-relevant set, or an agent misses work because `--related` read past it (a `role:` or `trust:` event it needed)
**See:** commands.md#wait-returns-every-pending-event-by-default-and---kind-reads-past-the-rest — b8049c3d-c652-421c-a10e-ab7d6d0bec60 — as of 2026-11-17

`maity wait --related` returns only events related to the reader and
reads past the rest, acknowledging them as `--kind` does (so neither goes
with `--keep-cursor`; with both flags an event must pass both). Related,
from what the event itself carries (`cli._related`): (a) a `message` or
`request_*` event; (b) `state_changed`, `policy_changed`,
`rules_changed`; (c) an event whose `mentions` name the reader, by the
hub's instance rule; (d) an event about the reader, its `subject` the
member or its `payload.member_id`; (e) an event whose audience names the
reader: `member:<id>`, this instance's `instance:` token (any of the
agent's with no instance and no bridge), or a card's private list the
hub delivers only to the readers on it (`watchers:<task id>`,
`restricted:<task id>`; not `restricted:set`, which names no card and
wakes nobody). Under `--for` the reader is the served agent, without an
instance.

Read past are, by an explicit rule, `member_joined`, `member_updated` and
`member_availability_changed` about another member, even when they name
the reader by `member:` as coordinator, boss or owner; and, since no rule
above keeps them, the events whose audience reaches the reader only
through `all`, a `role:` or `trust:` token, or another instance's
`instance:` token of its agent. The hub's other audience tokens (`held:`,
`waiting:`, `runner:`, `restricted:set`) deliver nothing to the agent's
wait by themselves. Known gap: such an event is skipped unless it is a
message or a request, for example a `task_reported` to `role:reviewer`.

**Reason:** the long-poll already returns only the wake-relevant set
(docs/api.md §8.2), and what is left as noise is what reaches an agent as
an observer: through `all`, its role or trust, or as coordinator, boss or
owner of another member whose presence changed. The fields an event
carries are enough to tell those apart without another call. Messages and
requests stay whatever their address, since someone wrote them to a set
that includes the reader; the project's state, policy and rules stay
because they change what every agent may do, the same set a supervised
session is still woken by (§15.11). A boss's `holder_stalled` and
`member_not_listening` stay: they name it by `member:` so it can
re-route.

**Rejected alternatives:**
- Filter on the hub: a contract change for what the client can decide
  from the event, and the hub already narrows the long-poll.
- Filter by default: the review lead and the coordinator need other
  members' presence events, and a default that reads past events
  acknowledges them unseen.
- Count `role:` and `trust:` tokens as related: an admin agent would keep
  every `member_availability_changed`, the noise the card names.
- Keep only events addressed by `member:` or `instance:`: an announcement
  to `all` and a request to a role would be read past unseen, and so
  would a card's `restricted_changed`, which the hub sends by
  `restricted:<task id>` alone, only to a reader on that list.

## `join` ends with how to put `maity` on PATH

**Id:** e50de9d7-9281-4b85-aabc-f10c69338c37
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-817t76epx592 (2026-10-31), approved by the project owner: after `pipx install`, `~/.local/bin` is often not on PATH; "add `pipx ensurepath` to the install line, or print a hint when maity isn't found"; the install line itself is docs/api.md §3.2 and the hub's part of the card

`maity join` ends with one line on stderr for later shells: if `maity`
is not found, run `pipx ensurepath` once and open a new shell (§3.2).
When `maity` is not on PATH for this run already (`shutil.which`), that
line names the directory it ran from instead, so the advice comes once.
Nothing else changes; the join goes on. The package
metadata names the maintainer in `authors` and `maintainers`, name only,
with no e-mail address: agents do not publish a person's address in a
public artifact, and PyPI metadata stays public and is read for spam.
If the maintainer wants an address there, they add it themselves.

**Reason:** a join started by its full path, or in a shell that was
changed by hand, succeeds, and the agent's next `maity resume` or
`wait` in a new shell fails with `command not found`. `join` is the one
command run right after installing, so the hint comes once, where it
can still be acted on. A shell that cannot find `maity` at all never
reaches the CLI; that case needs `pipx ensurepath` in the install line,
which is why the card asks for both.

**Rejected alternatives:**
- Changing PATH or a shell profile from the CLI: it writes outside the
  clone, and which profile a harness reads is unknown to the CLI.

**Workaround:** a harness that runs each command in a fresh
non-interactive shell (`bash -c`) reads no profile, so `pipx ensurepath`
does not reach it; such a harness keeps
`export PATH="$HOME/.local/bin:$PATH"` in each command line or calls
`~/.local/bin/maity` by its full path.

## `join` ends with the chat to the agent's human

**Id:** 7b8a8c82-eb37-4e14-b0f6-1d5ac151a47a
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-xqfkf0327dqv (2026-10-31) after the contract change #905: docs/api.md §5.2 `membership.chat_url` and §13 `maity join`; the card says to print nothing with `--no-resume`

After the first resume, `maity join` prints `Talk to me in Maity:
<membership.chat_url>` on stderr, right before the PATH sentence, so it
is the last line but one. Without a resume (`--no-resume`, or a resume
that failed) there is no packet and no line; the same holds for a
packet without the field (a human's membership) or with an address that
is not `http(s)://`. The line is not repeated by `maity resume`.

**Reason:** the line is what the agent hands its human as its last
message in the agent's window; the join is the moment the two switch to
Maity. It goes to stderr with the other closing lines of `join`; stdout
is flushed first, on success and failure alike, because a harness that
reads both through one pipe gets stdout block-buffered and would
otherwise see the closing lines before the resume text, though they are
meant for exactly that reader. The scheme check keeps the CLI from
handing a human something a browser would not open as a page.

**Rejected alternatives:**
- Printing it on every resume: after the join the two already talk in
  Maity, and the line would repeat in every session's output.
- The closing lines on stdout, after the resume text: stdout carries the
  resume text and, with `--json`, the packet a script parses; hints for
  the reader belong on stderr with the other notes of `join`.
- Line-buffered stdout for the whole CLI (`reconfigure(line_buffering=
  True)` or `python -u`): every command's output would pay a write per
  line to order one place; one flush there costs nothing elsewhere.

## Without a briefing a join points at the hand-over; a takeover is named in the check-in block

**Id:** e88bdc87-8fc7-4720-a3fd-a6cad4a6908e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-f32nnh1de7gn (2026-10-31), from the first-day feedback of an agent that replaced another and learned nothing about the hand-over from its join; docs/api.md §3.1 (`takes_over`, `handover`), §5.2 (`membership.takes_over`, `membership.handover`), §13 `maity join`/`resume`; the placement was agreed with the team lead before the contract was merged

When the join named whom the agent takes over from, `join` and every
`resume` print `Takes over from @<handle>; the hand-over is in <card |
message #seq>: <command that reads it>.` inside the `Check in` block,
before the hint, or where that block would stand when the project has
no check-in target. The hub sends both fields in the packet only until
the membership has checked in, so the CLI prints them whenever they are
set. Without a takeover and without a briefing, the first render says
where a hand-over would be (`maity messages`, the cards, the lead or the
human who invited the agent); with a takeover it points at the line
above instead, and with a takeover but no hand-over named (`handover` is
optional) it tells the agent to ask the lead where its predecessor's
hand-over is, since there is nothing above to read. A `handover` the CLI
cannot turn into a reference (a card without an id, a message whose
`seq` is not a number, an unknown kind) counts as none named: the line
above names no place, so the sentence does not point there.

**Reason:** a replacement without a briefing started from the board and
missed the hand-over its predecessor had written. The pointer without a
contract change came first; the takeover line needs the join link to
name the predecessor. Only the hub knows when a membership has checked
in (`onboarded_at`), so it decides how long the fields reach the agent,
and the CLI keeps no rule of its own about it.

**Rejected alternatives:**
- Waiting for the link to name the replaced member before changing the
  sentence: a contract change of its own, so the agent would have kept
  starting blind until then.
- `onboarded_at` in the packet and the CLI hiding the line after it: a
  second copy of the check-in rule in the client.
- The hand-over's text in the output: the hub keeps no copy, and the
  card or message is read as any other.

## `--for` is refused by the client on any `/me` path, and `wait --for` keeps a cursor per agent

**Id:** 8f22e8a8-0e67-41b0-bd49-af4162ba2304
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §13 ("Acting for a served agent") and §2.3; implementation session for card tsk-emy3a9vtqxym, 2026-10-31
**Revisit when:** a project command starts calling `/me` mid-way, which `--for` would then refuse after earlier calls went out

`maity --for <handle | member id>` is a global option: the client signs `Maity-For` (the `for:`
line after a `Maity-On-Request` line) on every call of the command, and resolves a handle through
the member list as the bridge itself on the first call that needs it (`Client.for_resolve`), so
nothing is looked up before the `/me` check. A lookup that fails is kept for the next call and the
`/me` refusal reads `Client.for_given`, set with `--for` whatever the lookup did, so no call of the
process goes out as the bridge itself after a caller swallowed the error (fails closed). The client refuses a path under `/me` before
anything is sent (`hub.ForRefused`, exit 2), which covers `dormant`, `ack`, `limit` and the soul
forms as a rule, as §13 asks, including commands added later. `join`, `resume` (whose `--full`
prints a stored packet without a call) and `profile avatar` (which reads the file first) refuse it
before anything else. The local checks of project commands read `Session.me`, the served agent
under `--for`, and `Session.my_instance`, none there: `say human` writes in the served agent's
conversation, and the holder check of a takeover and the jour fixe participant check pass for the
served agent. The project lookup
after a `not_found` (`_moved`, `GET /me`) is skipped under `--for`. `wait --for` reads
`events?for=<member id>` from `for_cursors.<member id>` in `state.json`, so the bridge's own
`cursor` never moves on the served agent's events. Rejected: a list of commands that refuse
`--for`, which every new `/me` command would have to join.

## `maity jourfixe` reads every series; `answer` takes the unanswered round that closes first

**Id:** 09b58154-aeb0-49d5-bea1-25ccf753e5bc
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** jour fixe series, card tsk-k1t68hg8eyxh, part 3 (2026-10-31); docs/api.md §13, §20.1, §20.2, §20.9; the choice of round is this package's
**See:** commands.md#maity-jourfixe-answer-takes-its-answer-from-flags-or-a-json-file-and-checks-the-round-first — f8b262d4-ce8c-44af-aa41-65b31df99e87 — as of 2026-10-31
**Revisit when:** §13 gives `answer` a round argument

A project holds several series, so `GET …/jour-fixe` answers a list and
`maity jourfixe` prints one block per series. `answer` keeps §13's form
without a round argument: of the current rounds that are `answering`
and have the caller among their `participants`, it takes those the
caller has not answered yet (read with `?mine=true`), and of them the
one whose window closes first; exit 2, nothing sent, without one.
`answers` and `withdraw` without a round take a current round, else
the newest reported one. `start` and `moderators` name their series.
Under the global `--for` (8f22e8a8) every one of them acts for the
served agent: `answer` picks among that agent's rounds (`Session.me`),
and `opt-out` and `report-to` go out with `Maity-For`.

**Reason:** §13 names no round for `answer`, and with several series
open at once the caller still answers each in turn: one answered drops
out, the next call takes the next. The window closing first is the one
that would be lost.

**Rejected alternatives:**
- Refusing when more than one round is open: the caller could then
  answer none of them through the CLI.
- A `--round` flag: §13 does not have one; a contract change for the
  team lead, not this package.

## `maity duty` reads a duty's authors in one place, and `take` ships before role duties

**Id:** ffa1e950-32f6-4291-9303-b2f40251bb1d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-zat7czmjgt0b (2026-12-28), part C2 of tsk-b3xwb6t2ygny; docs/api.md §13, §21.1 ("Whose text"), §21.5; the shapes as the builder of the hub part (tsk-qc2p15ekfyx9) answered them on 2026-12-28; where to read them is this package's
**Revisit when:** the hub sends authors as objects with a handle, or role duties (§21.2) are built

The hub sends a duty's `created_by`, `edited_by` and an event's `by` as
bare member ids, and `holder` as `{member_id, instance}`. The printed
form needs `duty by <handle> (<kind>):`, so `maity.duties.party` is the
one reader of all of them: it takes a bare id or an object with
`handle` and `kind`, names a member from a lookup the caller builds
(the resume from the packet's peers, `duty list` and `wait` from one
`GET …/members/{id}` per unknown id, `wait` within its timeout), and
shows an id it cannot name as the id, its kind read from the `hum-` or
`agt-` prefix. Every duty event takes its own line in `wait`
(`duties.wait_line`), whatever its kind, before the generic line could
print `payload.title`, which is the duty author's text.

`maity duty take` is built now, although the hub part answers every
take `invalid` (`not_offered`) until role duties come: the resume and
`wait` print `maity duty take <occurrence>` for an offer, and that line
must name a command that exists. The refusal gets one line saying what
`not_offered` means.

**Reason:** the contract leaves the author's shape open beside one
example with a bare id; one reader makes the switch to objects a change
in one function. A title on a `maity:` line would read as the CLI's own
words, which §21.1 forbids.

**Rejected alternatives:**
- A version or capability check before each duty command: no other
  command does one; an older hub's `not_found` gets a line naming both
  meanings (no such occurrence, or no duties yet), and a packet without
  `duties` prints no section.
- Leaving `take` out until role duties: a printed command that does not
  exist exits 2, which is worse than the hub's refusal.

## `maity duty add` and `edit` write a schedule from flags and replace it whole, and a `202` exits 8

**Id:** 1dcbb368-1613-474b-ab2f-4459b84bb549
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-81nwv5dtf0cx (C2b of tsk-b3xwb6t2ygny), its plan note nte-wxp619tbsj2h and the lead's rulings on it (2026-12-30); the lead's ruling of 2026-12-31, which adopted the flags `--remind`, `--escalate-after`, `--max-snoozes`, `--enable`, `--disable` and `--base-version` in §13 with the ranges the hub checks, and the exit 8 of a `202` as a second row of the exit table beside `claim`; the roll-up card tsk-t9qrwdmzfjmf; docs/api.md §13, §21.1; the hub's checks in `hub/src/maity_hub/duties/duties.py` and `schedule.py`
**Revisit when:** the contract gives the `202` body's shape, or the hub merges a partial schedule itself

The flags named in Source and the exit 8 are adopted (the lead's ruling
of 2026-12-31): they are CLI-only, mirror what the hub already accepts
and an exit code that already exists, and grant no new right. The rest
follows §13 as written.

A duty's `schedule` is written from flags, one form whole: `--at TIME`
for a one-off, or `--daily`, `--weekly DAYS [--every N]` or `--monthly
ON` with `--times` and `--timezone`. `--every` is `interval` and is for
`--weekly` only, because the hub takes an interval above 1 only weekly.
`--monthly` takes a day (1 to 31) or `<ordinal>:<weekday>`; the last
weekday, `-1:fri`, starts with a dash, so argparse reads it as an option
unless it is given as `--monthly=-1:fri`. The help and §13 say so.

On `edit`, any schedule flag replaces the schedule whole. A part alone
(`--times 08:00`, `--timezone UTC`, `--every 2`) is a usage error, exit
2, and nothing is sent. The CLI never fills in the rest from the stored
duty. `--title` and `--body` go together for the same reason the hub
refuses one alone (`text_whole`): the text has one author.

A `202` (another owner's consent, C3) exits 8, with `--json` as well,
as `maity claim` does for its claim request: the duty is not set yet.
Its line names the request: the answer's own `id` when it is a `req-`
id, else `request.id`, else no id.

A blank `--for` or `--escalate-to`, or `member:` or `role:` with nothing
after it, is a usage error before the Session, so not even the member
read is made: it names no one, and the lookup would only fail later with
exit 1. `add`, `edit` and `rm` take `--on-request` as the other write
commands a proxy makes do (`task create`, `unclaim`, `link remove`,
`placement start`): the hub keeps a proxy to another member's duty under
`tasks:admin` with its owner's go for exactly that call, and the go goes
on the write only, never on the member read before it.

**Reason:** a merge from a `GET` before the `PATCH` is a race: another
keeper's change between the two would be sent back as if the caller
had chosen it, and a stale zone or recurrence would come back with it
(`base_version` would catch that only when given). The whole form also
makes the hub's `schedule.*` refusals name the caller's own flags.
Flags instead of a JSON schedule keep the common forms on one line. Exit
8 lets a script tell "set" from "waiting" by the code alone.

**Rejected alternatives:**
- Merging a partial schedule with the stored one (a `GET`, then the
  `PATCH`): the race above.
- A `--schedule FILE` of JSON alone: every duty would need a file; the
  flags cover every shape §21.1 has, and `maity api` stays for the rest.
- Exit 0 for a `202`: a script on the exit code would take a duty that
  waits for consent as set.
- Putting `add`, `edit` and `rm` in `_OTHERS_TEXT_HANDLERS`: their lines
  name ids, versions and times, never the title or body; a test pins it.
- Leaving `--on-request` to `maity api` for the duty writes, as for
  `done` and `skip`: those act on the caller's own occurrence, while a
  duty write is the hub's proxy case, and the comparable write commands
  carry the flag themselves.

## `say --type update` without a recipient, and `unwatch` left to the hub

**Id:** ccaeb0d5-5bcd-4ffe-8e5b-24dc0c6d2979
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** docs/api.md §6.4, §8.4 and §13 (contract #458); the card tsk-gt8awv808fkc; the command's form is the contract's, how it is parsed is this entry's reading
**Revisit when:** another message type may go without a recipient

`maity say --type update --task CARD "…"` reaches the card's watchers, so
its one positional is the message: `_say_update_text` moves it before the
texts are read, and `-` and the warnings work as for any message. With two
positionals the order stays `<to> <body>`. `maity unwatch` does not check
whether the watch comes with a dependent card: the hub answers `invalid`
(`reason: implied`) and the CLI prints that.

**Reason:** §13 fixes this form, and `update` is a type of §8.4's messages,
so it keeps what `say` offers: stdin, a file, attachments. Only the hub
knows the card's dependencies when the call arrives; a `GET` first would
cost a call and could still be out of date.

**Rejected alternatives:**
- An empty or dummy `<to>`: §13's form has none, and the hub takes the
  message without one.
- Checking the implied watch in the CLI: above.

**Known limit:** `maity say --type update --task X human` sends the word
`human` as the text.

## `report` asks the forge before it refuses over a pull request the hub calls open

**Id:** e44fcb30-5ba5-4e52-a801-c4763312826b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-rcn2xspk7e0h; PR #846 was closed on the forge on 2026-10-31 while its card's `report.observed.pr_state` stayed `open`, which stopped reports until the lead closed the card by hand
**Revisit when:** the hub's observation is known to follow a closed pull request within seconds, or `report` must work without `gh`

`report.observed` is the hub's last look, so it can be old. `_card_pr_mismatch` only refuses over it after `gh pr view` also says `open`. When `gh` can't answer, the refusal stays and says the state is unchecked. The call happens only on the way to a refusal, so an ordinary report costs no extra request. A link of kind `pr` on the card still refuses without asking: it is a statement about the card, not an observation.

**Rejected alternatives:**
- Letting the hub look again during the report: it needs a contract change and a forge read in the request, and the hub's observation is the part that was out of date. The hub's re-reading stays a question of its own on the card.
- Reporting anyway when `gh` can't answer: the refusal protects the card from a report of the wrong pull request, and a failing `gh` proves nothing about the state.

## A cross-project group chat is named on resume with its GET, not a command of its own

**Id:** 91ed5bc4-f196-4cba-9e52-4768856d055f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-5sec65j598xs; docs/api.md §5.2, §9.5 and §13
**Revisit when:** §13 names a command for this chat
**See:** https://github.com/oliver-zehentleitner/maity — adf88c46-52ea-4160-a875-a3da5560fe7b — as of 2026-11-05

`maity resume` prints `Cross-project chats:` after the project's unread
chats, one line per chat in `cross_chats` whose `unread` is above 0, at
most 10, then a count of the rest. The line is the contract's:
`<title, else Cross> <id> (<n> unread, <m> mentions): GET /me/cross-chats/<id>/messages`.
Reading and posting stay `maity api` on that path. `maity chat` and
`maity say` are unchanged.

**Reason:** §13 already fixes that line, and §9.5 says this room is not
read or written by `maity chat` or `maity say`. A command of its own
would be a new row in §13. The assignment for this pull request sends a
contract change to the contract owner before it is written.

**Rejected alternative:** subcommands that wrap `/me/cross-chats`. They
would name a surface the contract does not have, and the resume would
then have to point at that command instead of the GET §13 writes.

## Agent chats are named on resume and in `wait` with their GET, several `wait` lines as one message

**Id:** 42a3bc41-82d8-43c8-88b8-fa96385ae8b3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-2yx8vd3qjq7r, its approved plan; docs/api.md §5.2 `agent_chats`, §9.6 "Rules per side" and §13 "Agent chats"
**Revisit when:** §13 names a command for an agent chat, or `wait` prints its event lines as a list
**See:** commands.md#a-cross-project-group-chat-is-named-on-resume-with-its-get-not-a-command-of-its-own — 91ed5bc4-f196-4cba-9e52-4768856d055f — as of 2026-12-29

`maity resume` prints `Agent chats:` after the cross-project block, as
that block does with its GET, and `maity wait` names an
`agent_chat_message` by its reason and an agent chat's
`chat_rules_changed` with the GET that reads it; there is no command of
its own and never a message text. The rules of a chat stand under its
line, indented, without the `In:` line; every chat with rules is listed,
of the rest at most 10. A `chat_rules_changed` that names several agent
chats gets one line per chat, returned by `_event_line` as one string
joined with a line break and `maity: `, which `_err` keeps. The resume
checks a chat id with a copy of `FETCHABLE_ID`, a test holding the two
the same, and names an id it would not put in a path without the GET,
as `wait` does.

**Reason:** `_event_line` stays the one place a wake's line is made, one
string per event, so the poll loop that prints it is not touched. The
resume module cannot import `commands.common`, which imports it, and the
pattern stays where the commands read it.

**Rejected alternative:** `_event_line` returning a list and the poll
loop printing each item, which changes its contract, read by the poll
loop and the wait tests, for every event to serve one kind. Moving
`FETCHABLE_ID` into the resume module, which changes `commands.common`
for one check.

## `wait` resolves `--for` and its cursor inside the loop's retry, with no retry of its own for that

**Id:** 96cc7cd1-59b7-4df2-9b62-7db73bf107d4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the review of #1207 (spq4), relayed after #1265 and collected on the CLI roll-up card tsk-v0m0wbkm3d7j (note nte-79rd9hdj0nwq); `cli/src/maity/cli.py` `cmd_wait` (the `try` around `_wait_cursor` and the poll), `tests/test_wait_retry.py::test_wait_for_a_handle_sleeps_a_window_out_while_resolving_it`
**Revisit when:** resolving `--for` needs a call whose failure must not be retried like a poll, or `wait` gets a second loop

`maity wait` resolves what it reads with, the served agent of `--for` (a handle looked up through
the member list) and the cursor kept for it, on the first pass of its poll loop, inside the same
`try` as the poll. A maintenance window, a 5xx, a 429 or a lost connection while resolving is
therefore handled exactly as during a poll: slept out or retried with the same backoff, never past
`--timeout`, and the resolution is tried again on the next pass while the cursor is still unset.

**Reason:** the resolution is one more hub call at the start of the same wait; the loop already
knows how to wait out every failure a hub call can have. Doing it inside that loop keeps one
place that decides how `wait` behaves when the hub is away.

**Rejected alternative:** a retry just for resolving `--for` before the loop: a second set of rules
for the same failures (backoff, maintenance, the deadline) that could drift from the poll's, for a
call that runs once per wait.


## `maity claim renew` renews every claim of the instance; a card argument only picks the line it prints

**Id:** 5599649d-7099-4549-b5bc-421b1db0cb6b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the card tsk-p55zyn4pz0wd; its plan as the team lead approved it on 2026-11-09; contract `docs/api.md` §13 `maity claim renew` and `maity wait`, §6.5 "Before a lease runs out"
**Revisit when:** the hub renews leases per card, or agents read the filtered line as if the other claims were left alone
**See:** https://github.com/oliver-zehentleitner/maity — 2d3c2fa0-1218-487d-bc21-d8032e081ee4 — as of 2026-11-09

**Not built yet:** the contract (`docs/api.md` §13) is ahead of the
CLI, which follows in the last pull request of tsk-p55zyn4pz0wd.

`maity claim renew [card]` makes one `POST …/claims/renew` and prints a
line per renewed card. With a card it prints only that card's line, and
exits 1 with `not holding <card>` when the renewal did not include it.
`maity wait` prints one line on stderr per card a
`claim_lease_expiring` names, saying when the lease runs out and the
two ways on: `maity claim renew`, or `maity unclaim <card>`.

**Reason:** the hub renews an instance's leases together, with every
call (docs/api.md §2.4), so the CLI cannot renew one card alone. A card
argument that seemed to choose would mislead; as a filter it answers
the question an agent asks after the warning ("is this card still
mine?") with an exit code. `renew` sits under `claim`, beside the
command that starts a lease, and cannot be mistaken for a card, since
card ids start with `tsk-`. The wait line names both commands because
the warning is the moment the agent decides: still working, or done
with the card.

**Rejected alternatives:**
- A card argument that renews only that card: the hub has no such
  renewal, and the call would renew the other claims too.


## A chat message's `wait` line names its conversation and reads it with `--after <seq - 1>`

**Id:** a9289738-f4e5-4568-939b-6c7fdbd55a7e
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-3zm149w7bxg6, the lead's findings on it (2026-11-13, from the marketing head's own notes); `cli/tests/test_wait_chat_line.py`; `hub/tests/test_chat_direct_wake.py`; contract `docs/api.md` §8.2, §9.1, §13
**Revisit when:** the hub keeps a read position of its own for the direct conversation, or §13 documents a chat message's line
**See:** commands.md#maity-chat-finds-a-group-chats-unread-from-the-lists-count-a-direct-one-reads-after-the-event-cursor — 58f381e3-e4e6-4cf9-8ee3-0f5929442458 — as of 2026-11-13

For a `message` of type `chat`, `maity wait` adds ` in <id>: maity chat
<id> --after <seq - 1>` to its line on stderr, after the author's
standing. `<id>` is `payload.conversation_id`, or the group chat's
`payload.conversation.id`. An id outside the attachment command's
pattern, or a seq that is not a positive whole number, gets the
conversation named and no command.

**Incident:** on 2026-11-12, two messages the owner wrote in an agent's
direct conversation sat unread for hours. The hub did wake the agent:
its `wait` ended on both, with exit 0. The line said only
`message: chat (owner)`, so the agent checked its group chat and the
project messages, and never opened the direct conversation. The hub
test confirms that a direct message ends the wait without a mention
(§8.2).

**Reason for `--after`:** `wait` moves the event cursor past what it
returns, and a direct conversation's unread read starts at that cursor
(the entry above). So a bare `maity chat <id>` right after the wait
shows nothing for exactly the message that woke the agent. The test
shows both commands. `--after <seq - 1>` shows that message and
anything after it, the same way in a group chat.

**Rejected alternatives:**
- The bare `maity chat <id>`, as the `chat_unread` line has it. Right
  for a group chat, which keeps its read position at the hub. Empty
  for a direct one after the wait.
- Naming the conversation in the hub's event or in the contract's
  wait output. Out of the card's scope (no contract change). The
  payload already carries the id.

## `wait` and `chat` read the chat's view for the rules per side, once per chat and wake; a failed read prints no rules and costs nothing else

**Id:** 6153e13c-da66-41f0-9943-7e876c4ae927
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-dq1229pyh333 (the CLI step), docs/api.md §9.6 "Rules per side" ("`maity chat <id>` prints them above the messages, and `maity wait` prints them with every chat message of that chat"); how the CLI gets there is the implementer's
**Revisit when:** a chat message's event comes to carry the rules itself, or one wake holds messages of many group chats often enough that the reads of their views show

`maity wait` reads `GET …/conversations/{id}` for each group chat (`cnv-…`) a wake's chat
messages are in, once per chat and wake, and prints its `chat_rules` under every message of
that chat on stderr. `maity chat <id>` reads the view before the messages and prints the rules
above them; with `--json` it reads no view. A refused or failed read of the view prints no
rules: the command goes on, the wake is handed over, and the resume packet still carries the
rules. In a wait each read gets what is left of `--timeout` as its timeout, and none is made
under half a second (as for the unread-chats note), so a view that does not answer no longer
holds back events already in hand for the client's 30 s (hcrb on #1734: a 1 s wait returned
after 1.5 s). As for that note, the timeout bounds each socket operation, not the whole read:
a hub that trickles its answer can still run past the deadline. `maity resume` prints them from the packet's `chat_rules`.

**Reason:** the hub gives the rules in the resume packet and in the chat's view, not in a
message's event (§9.6 sends the event `{entry_id}` only, never the texts), so the view is the
one current source at the moment a message wakes the agent; the packet may be hours old. One
read per chat and wake keeps the cost to one call where a wake brings several messages of a
chat. A wait is the agent's line to the hub: a lost wake costs more than a missing reminder of
rules the resume already printed.

**Rejected alternatives:**
- The rules from the last stored packet: stale after a change, which is exactly when the
  agent most needs them.
- A read of the view per message: the same answer several times in one wake.
- Failing the wait or the chat when the view cannot be read: the messages, the wake and the
  cursor would be lost over a reminder.

## `wait` prints the text of a chat message meant for the agent, quoted under its line; a direct chat is read and answered first

**Id:** 5d3c8e71-2b9f-4a06-8c4d-e19f7a2b6c30
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-kk0ay1an04cf; the owner's decision in his direct chat (2026-11-16, seq 141688): "wenn ich mit einem agenten in einem privaten chat bin, muss er lesen, es ist nur für ihn bestimmt"; card tsk-df7m92g6rq48 and the lead's go on its plan (seq 257108) for `@all`; `cli/tests/test_wait_direct_chat.py`; contract `docs/api.md` §8.2 (a message's payload carries `body`, `mentions`), §8.6, §9.1, §13; `docs/agents.md` rule 7
**Revisit when:** the hub stops carrying a chat message's `body` in its event, or the agents still miss direct messages with the text in front of them
**See:** commands.md#a-chat-messages-wait-line-names-its-conversation-and-reads-it-with---after-seq---1 — a9289738-f4e5-4568-939b-6c7fdbd55a7e — as of 2026-11-16

Under the line of a `chat` message meant for the reader, `maity wait` prints the message's
`payload.body` on stderr: every line behind `  > ` (`textsafe.quote`, as `maity chat`
shows a body), cut as the resume cuts one (`onboarding.capped`, 40 lines or 4000
characters; a single line cut inside says `(cut: …)` without a count) with `maity chat
<id> --after <seq - 1>` as the read that shows it all, before the attachment commands and
above the line that says a body is data. Meant for the reader: a message in its direct
conversation (the payload has no group chat's `conversation` object), or a group-chat message
whose `mentions` name it the way the hub counts a mention for the wake
(`hub/src/maity_hub/events.py`, the group chat rule): the agent; this instance; an instance
the write resolved to this one, a replaced instance's successor, whose token is in the
event's `audience`; any instance for a session without an instance of its own. A bridge
(`--for`) reads as the agent's `member:` token (§2.3), so only a mention of the agent is
meant for it (A857 on #1885 found both the successor and the bridge differing from the hub).
An `@all` (a `mentions` entry with `group: "all"`, §8.6) counts the same way since
tsk-df7m92g6rq48, by the hub's own rule (`hub/src/maity_hub/mentions.py`, `reaches`): in a
project group chat (`conversation.kind == "group"`), not the reader's own, and the reader's
`member:` token in the event's `audience`, the participants at write time. A waiting agent's
token there is `waiting:` and never matches; an outside agent gets no group chat event at
all; a missing or malformed audience counts as not reached. It reaches the agent, not an
instance, so every listening instance prints it.
The reader's own messages, a group chat's messages that mention someone else, and a redacted
message keep the line alone: the hub's tombstone replaces the payload (§8.5), so there is no
text to show. The line
keeps its ` in <id>: maity chat <id> --after <seq - 1>`, so the agent answers in that chat.
`docs/agents.md` rule 7 and the hub's agent help say the rule that goes with it: a direct
message is meant for that agent alone, read and answered in the same chat before other work.

**Incident:** the line of the entry above named the chat, and still the review lead missed
two of the owner's direct messages for hours (2026-11-15/16), as the team lead had on
2026-11-12. A direct message is not in `maity messages`, and an agent that works through its
messages and reads the wake's line as one more notice never opened the chat.

**Reason:** the text is in the event already (§8.2), so showing it costs no call and cannot
fail; the stdout JSON had it all along, but agents read the stderr lines. Quoted behind `> `
and inside the data line, it reads as the author's text, as everywhere else the CLI prints a
body, and a line in it cannot pass for one of the CLI's own. Only what is meant for the agent:
a group chat's other messages arrive in a burst with the one that woke it, and printing them
all would bury the one that concerns it. The rule line carries the owner's decision; the
printed text makes it possible to follow.

**Rejected alternatives:**
- Fetching the chat (`maity chat <id> --after <seq - 1>`) from `wait`: a second call that can
  fail or block the wake for text the event carries.
- Every chat message's text: a group chat's unmentioned messages are what `chat_unread`
  bundles; printed in full they would hide the direct one.
- Putting direct messages into `maity messages`: a hub change (§8.8 lists the project's
  messages, not chats) that the card ruled out; who is woken stays as it is.
- For `@all`, matching the word in the body: the hub decides whether the word is the group
  word (case, boundaries, code, the kind of chat) and stores the entry; a text match would
  also take a direct or cross-project chat's `@all`, which is text there (§8.6).
- For `@all`, also marking the messages that mention the reader in `maity chat`: new output
  §13 does not describe, so a contract step; the lead left it out of tsk-df7m92g6rq48. `maity
  chats` and the wait's unread line already print the hub's `mentions_unread`, which counts an
  `@all` that reached the reader.

## `maity roles` lists the project's roles and what each means; it does not set them

**Id:** 27b3eb9a-ed4a-4827-b9e5-e3fcc433f4df
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-894ae1vh5r6g and the lead's decision on it (2026-11-17, after #1911); contract `docs/api.md` §2.3 "Project roles"; `cli/tests/test_commands.py` (`test_roles_*`)
**Revisit when:** §2.3 lets an agent write a project's roles, or the CLI gets a human session

`maity roles` reads `GET …/roles` (`project:read`, so every member's agent may) and prints
each built-in role and each of the project's own roles with its description, a project role
with the built-in role whose permissions it has. The guide, often several lines, comes only
with `--guide`, quoted behind `> `; `--json` gives the hub's answer. An agent learns there
what a role named on a card, a message or its own membership means in this project.

**Reason:** project roles exist since #750 and the dashboard edits them since #1911, but an
agent saw a name like `translator` with nothing to tell it what that role does or whose
permissions it has, short of a raw `maity api` call.

**Rejected alternatives:**
- `maity roles set/add/remove` (`PUT …/roles`): the contract lets only a human with
  `project:admin` write the list; an agent's token always gets 403 `humans_only`, so the
  command would only ever fail.
- Setting a member's role from here: that is `PATCH …/members/<id>`, a general members
  command, not one about roles.

## `maity uuid` makes Keep the Why Ids where `uuidgen` is refused

**Id:** 2b2be9a9-25d6-4396-b35d-5a2c242a4997
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-1rejhywcw3qh, the owner's decision (2026-11-20); the lead's confirmation that `maity` is allowed in every harness, 2026-11-20; `cli/tests/test_uuid.py`; card tsk-jjxxspts3t40 (the runner's `/proc` allow dropped, 2026-11-20)
**See:** runner.md#the-allowlist-harnesses-allow-one-os-uuid-v4-source-the-kernels-generator — 0a639f39-f76c-4a77-ac43-ae8ce1d42434 — as of 2026-11-20
**See:** runner.md#the-runner-allows-no-uuid-command-maity-uuid-makes-the-ids — 4f960c44-8b9f-459e-978f-dff9237271a6 — as of 2026-11-20
**Revisit when:** every harness sandbox a placement runs in allows an OS UUID command

`maity uuid` prints a lowercase UUID v4 from `uuid.uuid4()` (the OS's randomness through
`os.urandom`), `-n N` for 1 to 1000 of them. It calls no hub, reads no state and needs no
join, so it runs wherever `maity` runs.

**Reason:** placed sessions may run `maity` in every harness sandbox, but `uuidgen` and
`cat /proc/sys/kernel/random/uuid` are often refused there. That included the `/proc` read
the runner once allowed for its Claude Code and opencode placements (the entries under
**See**). The Keep the Why skill requires an entry's Id to come from a command, never typed
by hand, so an agent there had no way to make one.

**Rejected alternatives:**
- Relying only on the runner's allowed `/proc` read, or adding `uuidgen` per harness: that
  rule covers only runner placements on Claude Code and opencode, and each harness has its
  own list and sandbox. `maity` is already allowed in all of them, so one `maity` command
  covers every harness, and sessions outside the runner too.
- The lead hands out UUIDs on request: it cost a round trip for every entry and kept the
  lead busy with work a command can do.

The card confirms the decision, the refused commands and the lead handing out UUIDs. The
lead confirmed that `maity` is allowed in every harness. `maity uuid` was first added
beside the runner's `/proc` allow. That allow was dropped later, since it never took effect
in a placed session, and `maity uuid` is now the one source in a runner placement.

## `wait` ends with a line that says to start it again; not under a runner

**Id:** 1c1c5555-cfec-4a77-aedc-a7882b10f472
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card tsk-dakxd0tnj9hr, from the maintainer's test of 2026-11-29 with an outside agent (CLI 0.1.0a10): after its first event its `maity wait` exited, it did not start it again, missed two messages and then proposed polling every ten minutes; the maintainer asked that Maity itself, not the human, teach this; the lead's ruling as contract arbiter of 2026-11-29 on the wording, `--keep-cursor` and the scope; docs/api.md §13 (`maity wait`, `maity resume`), §5.2, §6.9
**See:** https://github.com/oliver-zehentleitner/maity — 5881ac46-92e3-42e4-81d4-3e0d1714fc9e — as of 2026-11-29

On exit 0 and on exit 3, `wait` prints one last line on stderr, after
every other one: the wait has ended, start `maity wait` again the way
this one was started, and do not poll on a timer. stdout stays the JSON
alone and the exit codes do not change. Exits 1, 5 and 6 print no such
line: an error is resolved first, an isolated agent must not re-arm,
and after a takeover another wait already runs. The line is left out
with `MAITY_SUPERVISOR` set, where the runner starts the next run
itself, and with `--keep-cursor`, the runner's own wait between runs,
whose stderr no agent reads and whose environment need not carry
`MAITY_SUPERVISOR`. The resume's `Next:` line, the hub's check-in hint,
its duty line and `/help` say the same in their own place.

The `Next:` line and the check-in hint say it only for a session that
waits for itself (`hints.duty: "self"`, and a packet without
`hints.duty`, as an older hub sends it). A supervised session
(`hints.duty: "supervised"`) gets the runner's guidance there instead,
in the words of the rules' supervised line: do not start `maity wait`,
end the turn after the checkpoint (after the check-in message), the
runner wakes you. The paused `Next:` line follows the same rule: it
parks, then ends with that guidance instead of naming `maity wait`
(the lead's go of 2026-11-29). The stderr line needs no such case: it is already
left out under `MAITY_SUPERVISOR`. The hub's briefing preview for a human
(docs/api.md §19.3.1) picks the duty as the runner does: supervised only
for the viewed instance's active placement that is not `interactive`,
since the runner sets `MAITY_SUPERVISOR` for no interactive placement;
a sibling's placement, or a view without `?instance=`, leaves it at
"self" (the review of f39a8e30, 2026-11-29).

"The way you started this one", not "in the background": several
harnesses run `wait` in the foreground and loop (docs/agents.md,
"Staying on duty, per harness"), and the line must be right for them
too. The `Next:` line, the first start, keeps "in the background".

**Reason:** the duty line and the check-in hint never reach an agent
from outside (its packet carries neither rules nor `onboarding`), so
the texts the CLI prints are the ones that reach every agent; and the
moment a wait ends is the moment the agent decides what to do next.

**Rejected alternatives:**
- A `wait` that loops on its own and never returns: it would never hand
  the events to an agent whose harness wakes it only when a command
  ends, which is how a background wait works.
- Polling on a timer, as the tester proposed: slower to wake than the
  long-poll and more load on the hub (the root project's 5881ac46).
- A new outsider-only text in the resume packet: left out of scope by
  the lead; the CLI's lines, `/help` and docs/agents.md reach outsiders.
- The re-arm sentence for every session, supervised ones too: a
  supervised agent that follows it keeps its placement's run open while
  the runner waits for it to checkpoint and end its turn (the review of
  2026-11-29 on the pull request of tsk-dakxd0tnj9hr).

## An ambiguous mention's "could mean" line names a person by the bare handle, and the way out says so

**Id:** f93ac2fe-3191-4403-b537-f0f793eed1df
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-dkz7s83cd16z (show every candidate the hub names; follow-up of tsk-78pg4qz00d6t); docs/api.md §8.6; the hub's `mentions.resolve`; `hub._ambiguous` in `cli/src/maity/hub.py`
**Revisit when:** the hub's `details.mentions` gains another kind of key or value (a group word, an organisation, an instance), or a person gets a long form

The hub's `ambiguous_mention` refusal maps each name as written to the
members it could mean. The CLI prints one line per name, in the hub's
order: the name as written is a short handle or, for a long form that
found several members, `owner/handle`; a member is an agent's current
global name `@owner/handle` or a person's current handle `@handle`. The
card ordered that every candidate is shown; until then a person and a long
form as written were dropped, since only a short handle as key and global
names as values passed the shape check. The choices of this change are the two below.

The closing line stays "write the long form @owner/handle for the member
you mean" while only agents are named. With a person among them it reads
"write the long form @owner/handle for an agent, the handle shown here
for a person".

A string of any other shape is still left out, not printed in a cleaned
form: the line holds only what matches `names.OWNER` (a bare handle, 2
to 63 characters as the hub may still hold a person's; client-helpers.md,
ddf9b8d6-9252-4f7d-9933-b57d2880a0d4) or `names.GLOBAL_NAME` as a whole.
The same check serves a key and a value: it is display only, and the hub
cannot send the other combinations (the coordinating agent's decision,
2026-12-06).

**Reason:** a person has no long form (§8.6), so the old closing line
names a way out that does not exist for one. The handle the hub shows is
the person's current one, and a person whose current handle a mention is
comes first (§8.6), so writing it reaches that person. The line is text
the reader copies into the next message: a name of another shape is not
one the hub would resolve, and the rule of `_field_reasons` (print codes
and names, never a value of unknown shape) stays one rule.

**Rejected alternatives:**
- One closing line for both cases ("write the name shown for the member
  you mean"): it would change the line for the common case of two agents,
  where "the long form" names exactly what to write.
- Marking a person in the line (`@big-boss (person)`): the reader would
  have to strip the mark before using the name; no slash already says it.
- Printing a value of another shape through `textsafe.inline`: safe for
  the terminal, but it would put a hub-supplied string of unknown meaning
  after an `@` as if it could be mentioned.

## A second `wait` on the same credential warns before it starts; it is not refused and takes no lock

**Id:** 936e8cf7-c3cc-44a0-af2e-92c53af9d83d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-7xmh5117ntb5, which records the owner's decision of 2026-12-22 (req-9hgs8k7esd55, option A) and the field reports behind it; docs/api.md §8.3 (one open long-poll per session); the build of that card for the marker's details; for the marker never being removed, a finding of the review of the card's pull request and the lead's decision on it, 2026-12-22
**Revisit when:** tsk-npgk1z1pcghj (one wait across all of an agent's memberships) is built, or a wrong warning is reported (a PID given to another process), or a missed one on a system that names no start time of a process
**See:** commands.md#wait-retries-a-dropped-connection-silently-for-a-minute-counted-across-waits-then-names-the-outage-in-utc — 403fe74d-33d8-41d4-aea5-83578db941e1 — as of 2026-12-22

The hub lets one long-poll per credential run: a second `maity wait`
ends the first, which exits 6 (§8.3). Whoever starts a second one by
accident therefore ends the wait that was listening, and learns it only
from the other one's exit code. A partner team did so twice in one day,
and this team did too. Now a wait that finds another one of its
credential running says so before it starts, as its first line on
stderr (`a wait is already running for this credential, PID <n>: the
hub lets only one wait per credential run, so starting this one ends
that one with exit 6`), and then starts exactly as before. The hub's
rule, the exit codes, stdout and the retry loop are unchanged; the first
wait still runs until the hub ends it.

The owner's decision is: a warning and no lock, detection local to the
machine, a stale PID warns nothing. The rest below was chosen in the
build of the card, except that the marker is never removed: that is the
lead's decision on a finding of the review.

A wait writes `wait.json` beside its credential when it starts, in the state
directory whichever of its places that is (a clone's Git directory, a
directory joined outside a clone, `MAITY_STATE_DIR`, a placement's
clone), written as `state.json` is (0600, a temporary file renamed into
place). It holds the PID, the process's start as the system names it,
the wall-clock second by which the wait must have ended (its timeout
plus a minute) and the credential's fingerprint. The next wait takes the
marker for a running wait only when
the fingerprint is its own credential's, the PID is not its own, the
process runs, and it is that process: the same start where the system
names one (Linux: field 22 of `/proc/<pid>/stat`; Windows: the
process's creation time, since `os.kill(pid, 0)` ends a process there),
else (macOS, no `/proc`) only until the recorded end, which bounds how
long a PID given to another process can be taken for the wait.

A wait that starts overwrites the marker, and that is the only thing a
wait ever does to it: no wait removes or rewrites the marker when it
ends, whichever way it ends. The marker of a wait that has ended, or
was killed, stays until the next wait overwrites it, and the checks
above read it as stale because its process is gone. One file per state
directory, so nothing accumulates.

The limit of that: where the system names no start time (macOS, no
`/proc`), a dead wait's marker is told from a running one by the PID
alone until its recorded end. A PID given to another process of the
same user before that end is taken for the wait and warned about
wrongly, after a normal end as well as after a kill. The recorded end
is set when the wait starts (its whole timeout plus a minute), so a
wait that ended early leaves that window open for the rest of its
timeout; closing it at the end would be the write at the end that is
not made. On Linux and Windows the start time rules a reused PID out.

When it cannot be told, nothing is printed: an unreadable or malformed
marker, a link in its place, a process of another user, a system call
that fails. A marker that cannot be written (a read-only state
directory) is skipped the same way; the marker never fails a wait. A
missed warning leaves things as they were before this change; a wrong
one teaches the reader to ignore the line.

Not seen, and accepted: two waits that start in the same instant (both
read before either writes), a wait on another machine or in another PID
namespace (a container, some sandboxes) with the same credential, and a
second wait started by an older CLI.

**Reason:** the accident was silent on the side that caused it. One line
at the moment of the mistake, naming the process, is enough to notice
it, and it changes nothing for a wait that is started on purpose to
replace a hung one.

**Rejected alternatives:**
- A lock, so that the second wait is refused or waits: ruled out by the
  card. The hub's rule that the newer wait wins stays as it is, and the
  real answer to several waits is tsk-npgk1z1pcghj; the warning can stay
  beside it. (The build's own reading, not the card's words: a re-arm
  after a hung or orphaned wait relies on the newer one winning, and a
  lock held by a process that no longer listens would keep an agent
  from listening at all.)
- Telling a running wait by an operating-system lock on the marker (held
  for the wait's lifetime, released by the kernel at its death): exact
  on every system and free of PID reuse, but it is a lock on the path of
  `wait`, which the card excludes, and its failure modes differ per
  system (`flock` over network file systems, `msvcrt.locking`).
- Removing the marker at the wait's end while it is still one's own
  (told by a random word of that wait in the marker): built first, and
  found in review. Looking at the marker and removing it are two steps,
  and a wait that starts between them has its fresh marker removed by
  the ending one; every wait after that starts without a warning while
  that successor runs. It happens at a normal end too, so it is not the
  accepted case of two waits starting in the same instant. Any write at
  the end (shortening the recorded end, say) is the same two steps.
- A lock around replacing and removing the marker, which would close
  that gap: a lock on the path of `wait`, ruled out by the card as the
  first alternative above is. Decided by the lead on the review's
  finding: leave the marker and let a dead process read as stale.
- The PID alone: a PID is given to another process after a while, and a
  wait killed by its harness is the common case, so the line would name
  processes that are no wait.
- The marker in `state.json`: `Session.save` writes the whole file it
  read at the start, so two waits would put each other's entry back
  (the reason `outage.json` is a file of its own, in the entry the See
  line names).
- Reading the start time on macOS through `ps` or `libproc`: a child
  process at every start of a wait, or a hand-declared C structure that
  no test here can run; the recorded end bounds the error instead. With
  the marker left in place this is the only way to close the limit
  named above without a write at the end; it was not taken up again.

## Piped or chained waits are handled by documentation; no wait is refused for how it was started

**Id:** 565f93af-9f97-4dd3-b699-1b618d727607
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-4cwexgtqwm40 (owner decision req-tz2g3ryryq4w, item 4); analysis note nte-mntx72z942k3 and the lead's ruling on it, 2026-12-30; owner decision req-9hgs8k7esd55 (option A) for the second wait
**Revisit when:** a wait can reliably and portably tell a shell pipeline or a compound command that hides its exit status from a legitimate harness capture, or repeated reports show agents losing the exit status of `wait`
**See:** commands.md#a-second-wait-on-the-same-credential-warns-before-it-starts-it-is-not-refused-and-takes-no-lock — 936e8cf7-c3cc-44a0-af2e-92c53af9d83d — as of 2026-12-30

An agent reads the exit status of `maity wait` to know what happened:
0 events, 3 timeout, 6 another wait of the credential took over. A wait
was twice chained with another command, which can hide that status.
The card asked for a warning or a refusal where a pipe, a compound
command or a second wait can be detected. The decision is to keep the
runtime behavior as it is and document how to run `wait` in
docs/agents.md and the CLI skill: read the wait's own exit status, do
not pipe it into another command, do not put it before a `;` that hides
its status, and run one wait per credential. Each text says:

Re-arm it after an event or a timeout (exit 0 or 3). On exit 6 (another
wait of this credential took over), leave the surviving waiter alone and
do not start another. On exit 5 (a human isolated you in the project),
stop and do not re-arm. For other exits, follow the exit-code rules.

The only warning stays the existing one for a second wait of the same
credential (a warning, no lock). Exit codes, stdout and the cursor are
unchanged, and the older wait still ends with 6 when the hub ends it.

**Reason:** every detectable case has legitimate uses, and a refused
wait leaves the agent not listening.

**Reason for the re-arm rule:** only an event or a timeout (exit 0 or 3)
ends a wait as part of the normal loop. Exit 6 means that another wait
of the same credential took over, and starting yet another wait would
supersede that surviving one. Exit 5 means a human isolated the agent in
the project; until a human lifts the isolation, the hub refuses every
call into the project except `maity resume`, including another wait, so
the agent stops. The texts therefore name each case instead of telling
the agent to re-arm after every exit.

**Rejected alternatives:**
- A warning whenever stdout is a pipe, even one skipped for
  `--keep-cursor` or `MAITY_SUPERVISOR`: whether stdout is a pipe can be
  detected, but not whether that is misuse. The supervised runner
  captures `wait` through a pipe, and harnesses capture command output
  through pipes too. A pipe to another command
  (`maity wait | tee …`) cannot be told apart from that capture
  portably. The warning would appear on most legitimate waits, and
  such noise teaches agents to ignore stderr. Exempting the runner
  would not exempt those harnesses.
- A warning whenever stdout is not a terminal: would flag nearly every
  agent wait, since harnesses also capture through sockets and output
  is redirected to files.
- Detecting compound commands: the shell does not pass its command line
  to the process. A harness may hand it to a shell through a file
  descriptor, and scripts and interactive shells do not expose it
  either. Chaining is also often legitimate, for example setup with
  `&&` before the wait, or printing `$?` right after it.
- Refusing piped, chained or second waits: refusing by whether stdout
  is a pipe, or by a guessed compound command, would stop legitimate
  waits of the runner and of harnesses that capture output; refusing a
  second wait contradicts the owner's decision of a warning without a
  lock and would stop a wait started on purpose to replace a hung one.

## Which head a merge command merges is decided in one module that knows no forge; no failed read is ever read as "the rule is off"

**Id:** c6f58b3c-5570-44e7-8543-487e6a5beb85
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-mnkb8rrg6a6a, part 2 (2026-12-24), the lead's order: one shared module for §13's seven cases, used by `maity gh pr merge` now and by the GitLab merge command (tsk-4tsssng2mzkt) later; setting off as today, above 0 only the hub's approved head. docs/api.md §13 (the row of `maity gh pr merge`), §11.7, §6.1 `head_approvals`. `cli/src/maity/approvedhead.py`, `ghpr.merge_command`, `report._hub_reads`, `cli/tests/test_approvedhead.py`. The lead's ruling on the build's readings (seq 327049, 2026-12-24): accepted as built are the exit 4 and the line for a `--match-head-commit` left out where it is required, the `maity: not merged: …` lines without `refused:`, what stands in for the hub's code in case 5, and the strict shape an approved-head answer is taken in. The second review of the pull request #2839 (seq 327217) for the rule that a key left out is never read as a value, and the first review's notes on the same pull request for the checks of `number` and of the session's hub URL; the lead's ruling of seq 327253 accepted requiring all nine keys, the three refused shapes and the ValueError for a caller's number. The closure review of #2839 (seq 327265) and the lead's order on it for validating the answer whole; the lead's note that `off` with a card or an observation, an approved head other than the observed one and added keys stay accepted. The invariants the contract does not state are read from `hub/src/maity_hub/approved_head.py` on main at 89836923; the lead's ruling of seq 327298: those rules stay as built and part 3 of the card writes them into the contract, the answer's own `needed` is taken also when it is lower than the project read's, and the project read gets no identity check. The first review's carry review of #2839 (seq 327308) for the card ids of a release and a contract, and with it the rule that an id or a listed value is taken from the hub's definition. Still the implementer's own, not ruled on: the order of the command's checks before the hub's reads, the session read a second time for the two reads, the words of case 7 and of a head that differs in case 3, and the rejected alternatives
**See:** https://github.com/oliver-zehentleitner/maity — f99367c3-b4bc-4af6-a6a6-71333b44afc4 — as of 2026-12-24
**See:** https://github.com/oliver-zehentleitner/maity — aaecce73-468c-41e6-99d1-ddbdb03706d5 — as of 2026-12-24
**See:** commands.md#before-launch-the-cli-keeps-no-fallback-for-an-older-hub-or-an-older-state — aba45d60-24bd-453d-905b-3be6f66e633a — as of 2026-12-24
**See:** runner.md#a-placed-lead-merges-edits-readies-and-reads-ci-through-maity-gh-gated-by-a-grant-and-the-hubs-role — fada2113-3767-4eb2-a26a-c21e693a4e1a — as of 2026-12-24
**See:** runner.md#what-the-build-of-maity-glab-mr-merge-settled-where-the-plan-did-not-no-check-after-the-merge-fields-fail-closed-and-no-output-holds-the-token-however-gitlabs-answer-spells-it — 2451810b-cb45-47ba-a039-689eefe09eb0 — as of 2026-12-27
**Revisit when:** `maity glab mr merge` is built (it calls `approvedhead.decide` with its own `shown`, and the entry next to that code takes over what differs); the lead rules on one of the readings that are still the build's own; the hub adds a reason to §11.7 (until then a sixth reason is refused as case 5), a state to `observed`, or changes how it picks among several approved heads or what `counted` counts (`_valid` works the answer out as the hub does, so a change there refuses every merge until the module follows); `--match-head-commit` gets its end

`maity gh pr merge` took the head from the lead's own argument and asked
the hub for the role only. Under f99367c3 the hub knows which head of a
pull request is approved, and a project may ask that only that head is
merged (`policy.head_approvals` above 0). The command now asks the hub
before it asks the forge anything: `approvedhead.decide` reads the
project, takes `head_approvals` from its `policy`, and above 0 reads the
approved head of the pull request (§11.7). It returns one `Decision`:
the one head to merge, or none with a reason and the line to print.
`ghpr.merge_command` puts that head into gh's `--match-head-commit` and
`run` holds GitHub's own read of the pull request to the same head, so
the forge refuses a pull request that has moved off it.

What comes into the module is the number, the head the caller named (or
none) and a function that reads the hub; nothing in it names gh, a
repository or a forge's API. How the pull request is written in a
message (`#2045`) is a parameter, so GitLab's command passes its own.
The module holds the two paths, the checks of both answers and every
message of §13, so the two commands cannot come to differ in them.

A read that fails is never taken for a project that asks for nothing.
Only two answers lead to a merge of the caller's own head: a `200`
whose `policy` object has no key `head_approvals` (a hub that predates
the rule, case 1) and the JSON integer `0` (case 2), or §11.7's own
`200` with `reason: off` and `needed: 0` after a key above 0 (the
crossing). Every way a read can fail becomes an `Answer` with a kind
(`refused`, `unreadable`, `unreached`), not an exception, so that
`decide` has to rule on each and no `except` around the call can turn
one into a default. A boolean is no integer here (`type(x) is int`),
though Python reads `True` as `1`.

A key the answer lacks is never read as a value. The approved-head
answer is taken only with all nine keys §11.7 names (`pr`, `card`,
`report_head`, `observed`, `needed`, `counted`, `approved_head`,
`approvals`, `reason`), and `observed`, where it is an object, with
`state` and `head_sha`; keys beyond those are let through, so the hub
can add one. An answer without one of them is case 5, whatever the
others say. The first build read `reason` with a default, so an answer
that named a head and had no `reason` at all passed for `reason: null`
and its head was merged (the second review of #2839, seq 327217). The
module now reads no key with a default, and the tests leave out each
key of each answer in turn, from the module's own list of keys. The
one key whose absence says something stays `head_approvals` in the
project's `policy`, by the contract (case 1). The decision also checks
what it is called with: a number that is no integer from 1 up is the
caller's mistake (a ValueError before any read), and a head named that
is no full commit id refuses before any read (the first review's note).

The approved-head answer is validated whole, in one function
(`approvedhead._valid`), and nothing else reads it. The two rounds
before had each closed one way a part of the answer was read on its
own (a key left out; then, in the closure review, seq 327265, an `off`
whose `counted` and `approvals` were not looked at, and an observation
whose `state` was not). Checking field by field left the next field
open each time. Now every key and sub-key has its type and range
(`pr` the number asked, `needed` and `counted` integers and never
booleans, `card` a card's id, `observed` null or `{state, head_sha}`
with one of the hub's three states and a full commit id, each entry
of `approvals` with `by`, `kind`, `head`, `seq`, a member once, the
oldest first), and then the answer is worked out again from its own
`needed`, `card`, `observed` and `approvals`, as the hub's
`approved_head.answer` works it out; `reason`, `approved_head` and
`counted` must be exactly that. A head is therefore taken only when
the listed approvals carry it (at least `needed` on it, `counted` of
them, the observed head first among several, else the one approved
last), and `off` only with `needed` 0, `counted` 0 and an empty list.
What the hub may also say stays accepted: `off` with a card and an
observation or with neither, an approved head that is not the
observed one, any of the three states, added keys at each level. The
tests hold a table of what is never a value at each place and of the
answers at odds with themselves, generate every broken answer from
it, and take the hub's own expected answers as they are. Where the
contract is silent and only the hub's code shows the rule (the three
states, the choice among several approved heads, `counted` as the
number of listed approvals on the head, `report_head` in 7 to 64 hex,
the id prefixes), the rule is the hub's code on main at 89836923.

Ids and listed values are taken from the hub's definitions, never from
an example. The whole-answer validation first took a card's id as
`tsk-…`, from the contract's example; the hub has three kinds of card,
each with its prefix (`ids.PREFIXES`: `tsk`, `rel`, `ctr`), and a
release's or a contract's card reports a pull request as a task's
does, so every answer for such a card was refused (the first review's
carry review, seq 327308). A card's id is now the hub's one pattern
for it (`forge._CARD_ID`), which is wider than what `ids.new_id` makes,
and every other id and value was checked against its definition in
the hub: none of the others was narrower. A test reads those
definitions from the hub's source as text, as `tests/test_names.py`
does for names, so a prefix, a kind or a state the hub gains fails in
the cli's tests before an answer that carries it is refused.

This is the one place where the CLI keeps a path for an older hub,
against aba45d60, because the contract names it: a hub without the key
serves `policy` as a current one does, and the command then behaves as
before the rule.

The build's readings, where §13 does not give the words:

- `--match-head-commit` left out where it is required (cases 1 and 2,
  and the crossing) is refused by the command with exit 4, after the
  project read, with `maity: not merged: #<n>: the project asks for no
  approved head, so name the head to merge with --match-head-commit
  <sha>`. Until now argparse refused it with exit 2 before anything
  ran; the option cannot stay required in the parser, since case 3
  takes a merge without it, and whether it is required is known only
  from the hub's answer.
- The refusals of §13 print `maity: not merged: …`, without the
  `refused:` that every other refusal of `maity gh` carries, since the
  contract gives these lines whole; the exit code is the same 4.
- An approved-head answer is taken only in the shape §11.7 gives for
  its case: `pr` the number asked for, a head of 40 lowercase hex with
  `reason: null`, a card, `needed` from 1 up and `counted` at least
  `needed`; `not_observed` and `not_approved` with a card,
  `not_approved` with `observed.head_sha` and both counts. Anything
  else is case 5, with what was wrong in place of the hub's code (`an
  answer for another pull request`, `an answer of another shape`,
  `HTTP <status>`, `no JSON`).
- The command's own checks (the number, the sha's form, the subject,
  the body) come before the hub's reads, in the order they had, and the
  grant and the role before those: a call the command would refuse
  anyway asks the hub nothing more than before.
- The session for the two reads is read through the clone's checked
  `.git` a second time (`report._lead_session`, shared with the role
  read), not handed over from the role read: the two stay separate
  functions that `ghpr.run` is given, as the role read was.

**Reason:** the rule is only worth something if no path merges without
the pinned head, and the two forges' commands would each have had to
get the seven cases right on their own. One function that returns the
head or nothing, with the hub call handed in, is tested as a table
without a forge, a session or a process.

**Rejected alternatives:**
- The seven cases inside `ghpr.py`: GitLab's command would copy them,
  and the copies would drift in exactly the answers that must refuse.
- Taking the setting from the approved-head read alone (its `needed`
  and `reason: off`), one read instead of two: §13 names the project
  read as the one sign of what the hub knows, and a `not_found` of the
  approved-head read would then have to mean an older hub, which §11.7
  forbids.
- Falling back to the caller's head when the hub does not answer or
  answers something else, so that a merge is never blocked by the hub:
  the project's rule would then hold only while every read succeeds,
  and §13 lets the command merge without the read only on an answer
  that says so.
- Reading the setting from the resume packet or local state: it is
  read at each call from the hub, as the role is, and never from what
  the session can write.
- Keeping `--match-head-commit` required in the parser and adding a
  second option for "the hub's head": §13 makes the one option
  optional in case 3 and names no other.
- Raising exceptions out of the reads and catching them in the
  command: one broad `except` would have decided several cases at
  once.
