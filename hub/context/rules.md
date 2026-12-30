# Rules

## The hub's generated text is a rules input: a digest per project, counted once at start

**Id:** 0b1f59e8-a61b-4489-8c48-2a5ac48bdbd7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** docs/api.md §6.9 (contract #731) and the coordinator's answers on card tsk-n6b8q0tz9yt2, 2026-10-30 (generated text counts as an input; the storage and the migration number)
**Revisit when:** the generated text grows a part that depends on the caller (then the digest has to cover that input as well), or projects are so many that a start which bumps them all is slow

`rules.generate` renders the text a member reads; its sentences live in constants and inside the
function. `rules.text_digest()` is a SHA-256 over every text constant of `rules.py` and over eight
rendered sample documents (the roles coder, a project role, reviewer and tester, each supervised and
not, with sample `settings.role_rules`), so a sentence written inside `generate` moves it as
well. `project.rules_text_digest` holds the digest the project's `rules_version` last counted. At every
start the hub (`rules.sync_text`, in `start_once`: in the lifespan of a single process, in the parent
of several workers before any is spawned) takes each project whose digest is not the current
one (or is null), under that project's lock claims it with a conditional update, and bumps
`rules_version` once with `rules_changed` (`reason: "generated text"`), so an agent that resumes with
a current cursor reads the new text; a new project is created with the current digest and needs no
bump. `sync_text` runs once per start in `start_once`, after the schema check, in one transaction, and takes the
projects in id order, so two hubs starting together lock them in the same order and cannot deadlock.
The first start after the migration counts every existing project once.

`GET /projects/{slug}/rules` chooses the duty line the way the event stream does: an agent whose session
has a `supervisor` gets §15.11's supervised line, every other caller (a self-waiting agent, a human) the
`DUTY_SELF` line. Rejected: always the self line there (the document an agent reads would then differ from
its resume packet), and a `?supervised=` parameter (the caller could pick a duty its session does not have).

The duty line (`DUTY_SELF`, section `## On duty`) is the same text for every harness: it points at
`hints.wait_timeout` in the resume packet and carries no number, so the document stays one text per
project and role and the digest stays small. A supervised session gets the line of §15.11 instead.

**Reason:** the contract says the text the hub generates is an input like the owner's text. Without a
digest a deployed change of a sentence reaches only agents that resume without a cursor or after the
next unrelated bump, so a running agent would go on with the old rules.

**Rejected alternatives:**
- One digest row for the instance (`instance_setting`): that table is for values an admin sets, with a
  registry; and two hubs starting together would race for one row. A column per project, claimed under
  the project lock, bumps each project exactly once.
- A one-time data migration that bumps every project on deploy: it fires once, not on the next change
  of a sentence, so the next text change would have the same gap.
- Bumping at request time when the digest differs: a read would write, and the bump belongs under the
  project lock with its event, not inside a `GET`.

## Role rules: the reviewer's narrowing is a line of its own, and the errors carry the settings path

**Id:** 8b9bc48b-4f12-4082-8ca5-c8e00b04ca01
**Type:** decision
**Status:** active
**Evidence:** confirmed

A coder, reviewer or tester reads its role lines (§6.1, §6.9) in one section, `## Rules for your
role`, after the naming line and before the owner's text: the subagent line, then under the role's
opening the hub's built-in quality items and the project's checklist. Until the built-in items
(contract #2874) the section held only what the project set and was called `## Set by the project
for your role`; with the items on by default nearly every such member reads it, mostly with the
hub's text, so the lead renamed it rather than split it (card tsk-5hwqyew1ghf6, 2026-12-26): a
section of the hub's items beside one of the project's lines would have to break §6.9's order,
which puts the project's subagent line before the items. For a reviewer with `subagent_per_card`, the narrowing the
contract asks for (the fresh context is a subagent's, never the reviewer's own) is a separate line,
`SUBAGENT_REVIEW`, below the subagent line. The review line itself stays one text for every reviewer.
The role a caller reads its lines for is `rules.rule_role`: a project role read as its base, a
security team as the role it counts as (`scopes.counts_as`), and no lines for any other role.

The refusals name the field with its full path, `settings.role_rules.<key>`,
`settings.role_rules.<role>.builtin_off` and `settings.role_rules.<role>.checklist`, like every other settings error and like pydantic's own
`extra_forbidden` inside the object. The contract first wrote them without `settings.`. The lead
chose the full path and had the contract corrected in the same pull request, so contract and hub
never disagree on main.

**Reason:** one review line per reviewer, whatever the project set, keeps the line and its tests in
one place, and the narrowing reads the same whether or not the review line is changed later. A
settings error without the prefix would be the only one of its kind, and a client that maps errors
to form fields would need a special case.

**Rejected alternatives:**
- Rewriting the review line for a reviewer with `subagent_per_card` ("your own or a fresh
  subagent's" becomes "a fresh subagent's"): two versions of one line, which the digest, the tests
  and any later change of the review line would all have to follow.
- The error fields without `settings.`, exactly as first written: inconsistent with the rest of
  the settings and with the nested path pydantic reports.
- Two sections once the built-in items came, the hub's items apart from the project's lines:
  §6.9's order (subagent line, items, checklist) would not hold.

## Role rules: a value that adds no line is stored and announced, but moves no rules_version

**Id:** 85bd0bcc-59e0-49c9-bd4d-2fbe64df6eb4
**Type:** decision
**Status:** superseded
**Superseded by:** e93c7632-021a-4daa-80c5-033c254dc28b
**Evidence:** inferred
**Source:** review finding nte-w1s31e3ebxrp P3-2 at #1279; the reviews of #1486, 2026-11-08
**See:** rules.md#role-rules-the-reviewers-narrowing-is-a-line-of-its-own-and-the-errors-carry-the-settings-path — 8b9bc48b-4f12-4082-8ca5-c8e00b04ca01 — as of 2026-11-08

A `role_rules` value that adds no rule line (`subagent_per_card: false`, an empty `checklist`, a
role with neither) reads as every rule off, like an absent key. The hub stores it as given and
names it in `project_updated`, but moves no `rules_version` and writes no `rules_changed`
(`routes.projects._effective_role_rules`). Only a change of what the role rules add moves the
version, and only such a change gives a bump the reason `settings.role_rules`; a `PATCH` whose
role rules add nothing leaves the bump, and its reason, to the input that made it.

**Reason:** the version tells running agents to read their rules again; a value that leaves the
text as it was gave them nothing new to read (`{}`, then `false`, then `[]` went from version 1
to 4). Storing it as given keeps §6.1's promise that the hub refuses what it would otherwise drop
and never filters silently, and a `GET` shows back what was sent.

**Rejected alternatives:**
- Dropping a value without effect before storing it, as the plan for the roll-up first said:
  the hub would filter valid input silently, which §6.1 rules out, and a client would read back
  something other than it sent.
- Bumping for every stored change, as before: running agents re-read unchanged rules, and the
  bump's reason named role rules that changed nothing.

## Role rules: a PATCH moves rules_version when a role's rendered lines change, not its stored value

**Id:** e93c7632-021a-4daa-80c5-033c254dc28b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract #2874 (docs/api.md §6.1 "Role rules": the hub compares each role's lines before and after the PATCH); the lead's approval of the plan on card tsk-5hwqyew1ghf6, 2026-12-26
**See:** rules.md#role-rules-a-value-that-adds-no-line-is-stored-and-announced-but-moves-no-rules_version — 85bd0bcc-59e0-49c9-bd4d-2fbe64df6eb4 — as of 2026-12-26

The `PATCH` of `settings.role_rules` renders each of the three roles' lines
(`rules.role_rule_lines`, the function the rules text itself uses) from the value before and the
value after, and bumps `rules_version`, with the reason `settings.role_rules`, only when they
differ (`routes.projects._role_lines`). What 85bd0bcc settled still holds: a value without effect
is stored as given and named in `project_updated`, and moves no version. What changed is how
"without effect" is told: by the lines, no longer by dropping the false and empty fields of the
stored value. With `builtin_off`, emptying a list that had switched items off brings them back and
bumps, while the same keys in another order, or an empty list where nothing was off, bump nothing.

**Reason:** since the built-in quality items the stored value and the text part ways: the absent
key reads as every item on, and `builtin_off` is a set written as a list. Comparing the lines
follows §6.1's wording exactly and cannot drift from what an agent reads, since it is the same
function.

**Rejected alternatives:**
- Extending the stored-value comparison (`_effective_role_rules`) by sorting `builtin_off`: a
  second description of what changes the text, beside `generate`, which every later field would
  have to follow too.
- Comparing the whole generated document per role: it depends on trust, supervision and the
  project role as well, none of which a `role_rules` PATCH touches.

## What the rules say to a member is one call, `rules.for_member`, and the arbiter's name lives in rules.py

**Id:** 4c5601f9-5674-4d32-914c-7623fcd77a68
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-xvj1ytw9tm08 and the lead's approval of its survey, 2026-12-16; docs/api.md §6.9, §2.3
**Revisit when:** a fourth place renders a member's rules, or the rules come to depend on an input a caller holds that `for_member` cannot read itself
**See:** trust.md#a-project-role-that-kept-a-built-in-roles-name-is-told-apart-by-role_base-read-wherever-the-hub-looks-a-role-up — 5073f174-d0b2-451e-8ae9-1aaea027e296 — as of 2026-12-16

`GET …/rules` (`routes/projects.py`), the resume packet and the briefing view render a member's
rules with `rules.for_member(conn, project, membership, *, supervised, bridging_for=None)`. It
takes the trust, the role and `role_base` from the membership, names the contract arbiter
(`rules.arbiter_text`) and reads whether the member lends its hands to anyone; a caller that has
read `bridging_for` already passes it, so the resume and the view read the bridges once. What
stays with each caller: the project row it holds (the route's, the locked one, the resolved one),
where `supervised` comes from (the session's supervisor, the resume's request, an active placement
that is not interactive), and the packet's rule for when the text is sent at all.

`arbiter_text` moved from the projects route module to rules.py. Its imports (`access`, `principals`,
`errors`, and `bridges` for `for_member`) are made inside the functions: `guide` and
`briefing_layers` import `rules`, and the module stays a leaf at import time.

**Reason:** the same seven-argument call was written three times and had to name `base` at each
caller (trust.md 5073f174). A route module was the wrong home for a text the rules print, and two
other route modules imported it from there.

**Rejected alternatives:**
- Leaving `arbiter_text` in `routes/projects.py`: route modules importing each other for a piece
  of the rules text.
- `for_member` deciding `supervised` itself: each caller knows it from a different source, and
  reading it from one of them would change what another answers.
