# Briefings

## The account's and the project's texts are rows keyed by scope, owner and path, with every version in a table beside them

**Id:** 7007871f-3e80-4a79-93fb-5df05e3c4984
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-12-06 (tsk-ssd3gcxvnrkm, the hub part of `docs/api.md` §6.28); the lead's approval of the plan (seq 285792)
**Revisit when:** a text of a third scope is added, the versions of one text grow large enough to need pruning, or a project role is renamed
**See:** https://github.com/oliver-zehentleitner/maity — 3060de10-a03e-4d8a-a847-064f16f9da15 — as of 2026-12-06

`briefing_text` holds the current version of each text, keyed by `scope`
(`account` or `project`), `scope_id` (the human's or the project's id) and
the text's contract path (`global`, `project`, `roles.<role>`,
`guides.trust.<trust>`, `guides.role.<role>`). `briefing_text_version`
holds every version, the current one included. A removal is a row with
`markdown` null, so its version goes on counting and "back to the
default" is a version too. The membership's own briefing stays on the
membership and in `member_briefing` (§6.2). The lengths are counted in
characters, as the Markdown bodies of §1.7 are; the contract gives them
in KiB without saying which.

**Reason:** one shape for both scopes keeps one write path, one version
read and one event for every text, and the path the contract already
names is the key, so a `PATCH` maps to rows without a translation. A
null row keeps the version line unbroken, which the contract asks for a
removal.

**Rejected alternatives:**
- The texts in `project.settings` and a JSON column on `human`, as the
  onboarding briefing was: no per-text version or writer, and every write
  of a text rewrites the whole settings object.
- One table per scope: the same columns twice, two write paths.
- Only the versions table, the current one read as the highest version:
  every resume would read a `max` per text instead of one keyed row.

## The packet keeps its shape and `legacy` fills it from the assembled layers until the transition is decided

**Id:** d1757c2a-4459-444f-8b22-6aa9ca35b550
**Type:** decision
**Status:** superseded
**Superseded by:** 53eaada3-8f9e-4884-9d8a-31a4106bb60c
**Evidence:** confirmed
**Source:** the lead's go for PR 1 (seq 285792): "Do NOT change the resume packet shape of membership.briefing/guide … Build assemble so the packet switch is one small step afterwards"; the transition is open with the maintainer as req-yg92aqzf1knw
**Revisit when:** req-yg92aqzf1knw is answered
**See:** briefings.md#the-accounts-and-the-projects-texts-are-rows-keyed-by-scope-owner-and-path-with-every-version-in-a-table-beside-them — 7007871f-3e80-4a79-93fb-5df05e3c4984 — as of 2026-12-06

`briefing_layers.assemble` decides every layer of one membership (the
sources of §6.28's table, the holds of another owner's agent, "discuss
first"); `layers` renders them as the contract's target and `legacy` as
the packet of today: `membership.guide` from the `guide_trust` and
`guide_role` layers (so a human's guide text reaches the agent now),
`membership.briefing` from the membership's own text, else the `project`
layer. The resume and the view of §19.3.1 call `legacy`; the layers
`own_owner_global`, `owner_global` and `role` and the "discuss first"
sentence reach no agent until the packet changes. `briefing_version` of a
project briefing is now the `project` text's version, no longer the
onboarding setting's, which also counted changes of `check_in_with`.

**Reason:** `membership.briefing` turning from a string into an object is
a change of meaning within `v1` of a released project (§1.6), and an
older CLI would print the object as the humans' text. Until the
maintainer decides how the packet changes, the old fields stay; reading
them from the same assembly keeps one source, so the switch later is the
call of `layers` in place of `legacy`.

**Rejected alternatives:**
- Switch the packet to the layers now: refused by the lead until the
  transition is decided.
- Keep the old fields read from their old sources (the guide constants,
  the onboarding setting): the texts written through the new routes would
  not reach the agent at all, and two code paths would decide the guide.
- Fold the global and role briefings into the one-text `briefing`: the
  writer and version of that field would name one of several texts.

## The onboarding briefing and the `project` text are kept one text, written either way, and the old stores are still read where no text exists

**Id:** 11cafcf8-db08-448f-bad1-c3c30f2f0310
**Type:** decision
**Type:** workaround
**Status:** superseded
**Superseded by:** 53eaada3-8f9e-4884-9d8a-31a4106bb60c
**Evidence:** inferred
**Source:** implementation session, 2026-12-06 (tsk-ssd3gcxvnrkm); the lead's go (seq 285792): "do not refuse settings.onboarding.briefing until Oliver answers"
**Revisit when:** req-yg92aqzf1knw is answered and the setting refuses `briefing` as `moved`, or the release after the migration has no older pod left to write the old stores
**See:** briefings.md#the-packet-keeps-its-shape-and-legacy-fills-it-from-the-assembled-layers-until-the-transition-is-decided — d1757c2a-4459-444f-8b22-6aa9ca35b550 — as of 2026-12-06

A change of `settings.onboarding.briefing` through `PATCH
/projects/{owner}/{slug}` writes the next version of the `project` text
by the same writer (`routes/briefings.from_onboarding`), and a change of
the `project` text writes the setting with its own version and
`project_updated` (`onboarding_briefing`, which writes only the briefing
and does not check `check_in_with` again). The migration copied every
onboarding briefing and every project role's stored guide into texts and
left both in place. Where a project has no `project` row at all, the
assembly still reads the setting's briefing, and where a project role has
no `guides.role.<name>` row at all, its guide as stored in `project.roles`.
Before either store changes, the firewall's snapshot is taken (the
onboarding `PATCH` takes it before it writes the setting) and a setting
without a `project` row is first made that row (`seed_onboarding`), so
what other owners' agents had is a stored version, or nothing (the
review of #2448: the setting written first let a first briefing through
before the owner's go).

The entry carries two types on purpose, one `**Type:**` line per value
as the Keep the Why spec has it ("a second line rather than a
comma-separated list"): keeping the two stores one text is a decision,
and reading the old stores where no row exists is a workaround for a
rolling deploy.

**Reason:** the setting must keep taking the briefing until the
transition is decided, and the dashboard and API clients read it there;
two stores that could disagree would give an agent one text and a reader
another. The fallback covers a row an older pod writes during a rolling
deploy, after the backfill ran, and the tests that write the settings
directly.

**Rejected alternatives:**
- Refuse `settings.onboarding.briefing` as `moved` now: what the contract
  targets, held back by the lead until the maintainer answers.
- One store with the setting read through from the texts on every project
  read: every project view would read the texts table.
- No fallback: a briefing an older pod wrote after the migration would
  vanish from the packet until written again.

## The packet carries the layers and the onboarding setting refuses the briefing, a break within `v1` without a transition

**Id:** 53eaada3-8f9e-4884-9d8a-31a4106bb60c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision via inbox request req-yg92aqzf1knw, 2026-12-07 (option 3, "breaking is OK during the beta"), relayed with card tsk-dm49920zkhdq; implementation session of that card
**Revisit when:** the project leaves the beta, or a later change of a packet field is asked to break `v1` the same way
**See:** briefings.md#the-packet-keeps-its-shape-and-legacy-fills-it-from-the-assembled-layers-until-the-transition-is-decided — d1757c2a-4459-444f-8b22-6aa9ca35b550 — as of 2026-12-07

The resume packet's `membership.briefing` is the layered object of
`docs/api.md` §5.2 and §6.28 (`briefing_layers.layers` over `assemble`),
in one step: `membership.guide` and the one-text fields
(`briefing_source`, `briefing_by`, `briefing_version`) are gone from the
packet and from the view of §19.3.1, and `legacy` is deleted. A
`briefing` in `settings.onboarding` is `invalid` with `"moved"`; the
setting no longer shows a stored briefing, and the setting no longer feeds
the `project` text; until 0.1.6 it keeps an unread copy of it for a rollback
(6488d96d). The CLI renders the
layers in the same pull request, and still renders an older hub's packet
its old way. `docs/api.md` §1.6 names this as the second exception to "no
change of meaning within `v1`".

Kept from the superseded entry 11cafcf8 as a workaround: where a project
has no `project` text, the assembly still reads a briefing left in the
setting, and every change of the setting makes it the `project` text
first (`seed_onboarding`), so a briefing an older pod wrote after the
backfill is not lost; the setting then keeps it as the copy of that text
(6488d96d).

**Reason:** the maintainer answered the open question of how the packet
changes shape: a break is acceptable while the project is in beta, so
neither an opt-in nor a second field is carried. One shape means one
renderer in the hub and one in the CLI, and the layers that reached no
agent until now (`own_owner_global`, `owner_global`, `role`, "discuss
first") reach them.

**Rejected alternatives:**
- An opt-in field in the resume request (`accepts: ["briefing_layers"]`)
  with the old shape as the default: the option the maintainer did not
  choose; it keeps two renderings and `legacy` alive for every client.
- A new field (`membership.briefing_layers`) beside the old ones, the old
  ones later removed: also not chosen; two fields saying the same thing
  until a removal that is a break anyway.
- `v2` under its own path, as §1.6 says for a change of meaning: a second
  API for one field during the beta.

## Until 0.1.6 the onboarding setting keeps an unread copy of the `project` text for a 0.1.4 hub

**Id:** 6488d96d-1f5d-4c9b-9470-a033caaacece
**Type:** decision
**Type:** workaround
**Status:** active
**Evidence:** confirmed
**Source:** review findings on PR #2512 (round 1: a 0.1.4 writer cleared the project briefing after a check-in-only edit; round 2: with the copy, a whole 0.1.4 request without a briefing still removes it; both reproduced on SQLite against the c7a638b9 route); the lead's decisions of 2026-12-07 on the two proposals (card tsk-dm49920zkhdq)
**Verification:** corroborated — the limited guarantee below is what the round 2 reproduction showed and what the test of the whole 0.1.4 request in `hub/tests/test_project_onboarding.py` holds
**Revisit when:** 0.1.6 drops the mirror
**See:** briefings.md#the-packet-carries-the-layers-and-the-onboarding-setting-refuses-the-briefing-a-break-within-v1-without-a-transition — 53eaada3-8f9e-4884-9d8a-31a4106bb60c — as of 2026-12-07

`settings.onboarding.briefing` is kept equal to the `project` text on every write of that
text (`routes/briefings.write_project` → `briefing_texts.mirror_onboarding`), every write of
the onboarding setting and every removal of a named check-in target
(`onboarding.replace_setting` → `briefing_texts.mirrored`). The copy is never read: `GET`
leaves it out, the assembly reads the `project` text, and a `briefing` in a `PATCH` is still
refused as `moved`. A removed text and an empty one (which `parse` stores as a removal) have no
copy. It is written silently: no version of the setting, no event. A project without the key
that gets a text gets `{"check_in_with": "coordinator"}` with the copy, which reads as the
default on both versions.

**Reason:** a 0.1.4 `PATCH` of the onboarding setting replaces the setting with the fields it
sends and then writes the setting's `briefing` (or a removal, for none or an empty one) as the
next `project` text (`onboarding.replace_setting` and `routes/briefings.from_onboarding` at
c7a638b9). Without the copy, a 0.1.4 hub after a rollback shows an empty briefing in its
dashboard's onboarding form, and the next save there removes the briefing 0.1.5 had written.
With the copy, 0.1.4 shows that briefing in the setting, so its dashboard, which sends the
form's briefing back, and any client that sends back the setting it read keep it.

**What it does not cover (round 2, the lead's ruling):** a 0.1.4 request that sends the
setting without a briefing still removes the `project` text: that is 0.1.4's documented "the
object replaces the previous one", and no step on the 0.1.5 side changes what a 0.1.4
instance does with a request. Clients written for 0.1.5 send no briefing. So the guarantee is
only: the upgrade uses the full stop of `deploy/scripts/helm-upgrade.sh`, so 0.1.4 and 0.1.5
never write side by side; after a rollback, onboarding changes go through the 0.1.4 dashboard
or carry the briefing, and open tabs are reloaded; a removed text stays a version, and
`docs/upgrade/0.1.5.md` has the step that sets it again. An earlier version of this entry
claimed the copy also covered a rolling deploy and every check-in change on 0.1.4; the round 2
reproduction showed that was too much. The mirror goes in 0.1.6, when no supported version
reads the setting's briefing any more.

**Rejected alternative:** no copy and a reconcile step on the upgrade page only: copy every
project's text into the setting by SQL before a downgrade, and change no check-in until then.
It needs JSON SQL that differs between PostgreSQL, MariaDB and SQLite, relies on the operator
running it before 0.1.4 takes a write, and 0.1.4 offers no API to restore the copy (re-saving
the same `project` text there is a no-op that copies nothing).

## An agent with trust `outside` gets no project briefing layer

**Id:** d5865f77-0944-4d16-a6d9-e214902d9697
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-12-07 (tsk-dm49920zkhdq); `docs/api.md` §2.3 "What it reads" (an outsider's agent reads no project text, `GET …/briefings` is members-only) and §6.28 ("an agent with trust `outside`, whose packet carries no project text")
**Revisit when:** §2.3 lets an outsider's agent read the project's briefings, or a public project's briefings become public (§6.28, the public agent page)
**See:** briefings.md#the-packet-carries-the-layers-and-the-onboarding-setting-refuses-the-briefing-a-break-within-v1-without-a-transition — 53eaada3-8f9e-4884-9d8a-31a4106bb60c — as of 2026-12-07

`layers(…, outside=True)` leaves out `owner_global`, `role` and `project`
for an agent with trust `outside`, in the packet and in the view of
§19.3.1; its guides, its own owner's global text and its own text stay.

**Reason:** the one-text packet gave such an agent its own text and
never the project's briefing; the layers keep that line and add no text
it could not read before. The guides stayed, as `membership.guide` gave
them before, and its own owner's text is its owner's.

**Rejected alternatives:**
- Every layer, as a member gets them: would hand an outsider's agent the
  project owner's global and role texts, which no route lets it read.
- Only the hub's defaults for the guides as well: would change what such
  an agent got before the layers, beyond what the break was for.

## The firewall compares each other owner's agent's layers before and after a change, and a waiting layer keeps its text in a hold

**Id:** 6d610fda-f582-485b-8a16-a670831bf710
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-12-06 (tsk-ssd3gcxvnrkm, `docs/api.md` §6.28 "Another owner's agent", §6.3 `project_texts`)
**Revisit when:** the transfer of a project is counted as a change of the layers it swaps (not built), the organisation rule is confirmed or changed, or the fan-out over a namespace's projects proves slow
**See:** https://github.com/oliver-zehentleitner/maity — 3060de10-a03e-4d8a-a847-064f16f9da15 — as of 2026-12-06

Around each write of a project text or of the project owner's account
text, `briefing_firewall.snapshot` reads, for every active agent of
another owner in each project the text reaches, the source of each layer
the firewall covers (`guide_trust`, `guide_role`, `owner_global`, `role`,
`project`) with `briefing_layers.current`, the resume's own function;
`after` reads them again and acts on each layer whose text, version or
place changed. Under `consent_at_join` it files the owner a hub notice
with the old and the new text, and updates an open one; under
`consent_per_change` it files a hub consent request and writes a
`briefing_hold` row with the text the layer keeps (a stored version, the
hub's default, or none), which the assembly shows with `pending_version`
until `go` removes the row. Both requests carry a proposal of their own
kind (`briefing_notice`, `briefing_layer`), so the open one of a layer is
found and settled through the proposals registry. An agent counts as
another owner's when its owner is not the namespace's human, or in an
organisation's namespace not one of its owners.

After the review of #2448: the comparison runs under the locks of every
project it reaches, taken before the human's row (the project-before-
account order the deletion uses), so no join falls between its two reads.
A change under `consent_at_join` ends a hold left from
`consent_per_change` and supersedes its open consent; switching the
setting alone ends none, as §6.3 says a waiting version keeps waiting. A
removal ends the member's holds and withdraws its open requests; a role
or trust change does so for the layers that follow them. The request
keeps both texts whole in its proposal and shows them as
`briefing_change` in `GET /requests/{id}`, which only its addressee and
the agent read, and the summary says where it cut. For an agent with
trust `outside`, whose packet carries no project text, the request
carries the versions alone. After a `no` nothing is pending, so no
`pending_version` shows.

**Reason:** comparing what the agent receives, by the function that
builds it, catches every way a text reaches a layer (a project text
replacing an account text, a removal bringing a default back, a project
role falling back to its base) without a second table of which path
reaches which member. The hold keeps the old text where it was written,
so nothing is copied.

**Rejected alternatives:**
- Derive the affected agents from the path alone (a `roles.coder` change
  reaches the coders): misses a project text that shadows the account
  text, and duplicates the fallback rules of the assembly.
- Copy the kept text onto the membership: the contract says no text is
  copied onto the membership, and the version would lose its writer.
- Count the organisation's every agent as another owner's: every agent of
  an organisation's own owners would file notices on each change; the
  contract names the organisation rule as inferred, so it is the open
  question here too.
- Clear the holds when the owner switches `project_texts` to
  `consent_at_join`: §6.3 keeps a waiting version waiting across the
  switch; the next change ends it instead.
- Leave an agent from outside out of the firewall: its layers would change
  without its owner knowing; naming the versions keeps the notice without
  showing texts the owner does not read.
- Refuse a text past what the summary can hold: §6.28's caps are larger
  than one request summary for two texts; the whole text in the request's
  own view keeps the caps.

## A project role that kept a built-in role's name reads no text by that name

**Id:** d8e15c10-3240-4418-b347-1d4f527cadea
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the review of #2448 (tsk-ssd3gcxvnrkm), 2026-12-06
**Revisit when:** a project text gets a path of its own for a project role, or §2.3 lets a project role be renamed
**See:** trust.md#a-project-role-that-kept-a-built-in-roles-name-is-told-apart-by-role_base-read-wherever-the-hub-looks-a-role-up — 5073f174-d0b2-451e-8ae9-1aaea027e296 — as of 2026-12-06

The path `guides.role.marketing` or `roles.marketing` means the built-in
role, as every other input with that name does. A project role that kept
the name (`marketing`, its base another role) reads its guide as stored
in `project.roles` and then its base's, never a project or account text by
the name; the backfill copies no guide of such a role.

**Reason:** keyed by name alone, the kept role's stored guide became the
built-in role's project text, and the built-in role's members got it.

**Rejected alternative:** a path of its own for the kept role
(`guides.role.marketing@custom`): a name the contract does not have.

## "Discuss first" lives on the human row, not on the preferences row

**Id:** e47a0a37-a92f-4cf3-8b8b-3470b090dc40
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation session, 2026-12-06 (tsk-ssd3gcxvnrkm, `docs/api.md` §19.4)
**Revisit when:** a human without preferences gets a `preferences` row by default

`human.discuss_first` (default false) is the preference, and
`membership.discuss_first` (nullable) the owner's override for one agent;
`PATCH /me/preferences` sets the first without a new version of the text.

**Reason:** the `preferences` row exists only once the human wrote a text
(its `markdown` is not null), and the switch must be settable before
that.

**Rejected alternative:** a column on `preferences`: would need a row with
an empty text, which the version-0 view of a human without preferences
does not have.
