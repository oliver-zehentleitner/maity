# Trust and role

## A proxy keeps the single role's scopes until the owner's go per call is in place

**Id:** 75d1458d-83a0-46b4-b478-f95be80d0453
**Type:** decision
**Status:** superseded
**Superseded by:** 0f3b8a52-6c1e-4d7a-9b24-7e1c5d90a3f6
**Evidence:** confirmed
**Source:** implementation session, 2026-10-28 (trust × role, first of the stacked pull requests for #419; the split agreed with the coordinator)

`scopes.py` gives a member with the role `proxy` the coder's scopes and
`requests:answer`, whatever its trust, and nothing else of the governance
scopes, until the hub checks the owner's go per call (`Maity-On-Request`,
docs/api.md §2.3 "The proxy").

**Reason:** the migration turns every old `proxy` into trust `admin`, role
`proxy`. Read literally, trust `admin` adds every governance scope, so a
proxy would gain `tasks:admin`, `agents:propose` and the rest on the day
the model lands, before the rule that binds each such call to the owner's
decision exists. maity.team runs on real data; a proxy must not hold more
than it held under the single role while the guard is missing.

**Rejected alternatives:**
- Grant the full trust `admin` scopes now and add the guard later: the
  contract's order, but for the time in between a proxy acts as an admin
  without the owner's go.
- Land trust × role and the proxy go in one pull request: one change of
  roughly fifty files plus the signed header and the action binding,
  too large to review as one piece.

## A request's `to_role` holds the whole token

**Id:** e4aab1dd-1c04-420e-aa09-59760ef88bc9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** implementation session, 2026-10-28 (migration 0067)
**Revisit when:** a request needs to address something that is neither a member, the owner, a trust nor a role

A request filed `to: trust:admin` or `to: role:designer` is stored with
`to_kind: role` and `to_role` holding the token itself (`trust:admin`,
`role:designer`); migration 0067 rewrote the bare old values (`admin` →
`trust:admin`, `owner` → `trust:owner`, `member` → `role:coder`, the rest
`role:<role>`).

**Reason:** the addressee is compared with the tokens a membership answers
to (`scopes.tokens_of`) everywhere else (event audiences, onboarding,
messages); storing the token lets requests use the same comparison, and
`String(16)` holds the longest token.

**Rejected alternatives:**
- A new `to_kind: trust` with the bare trust in `to_role`: the table's
  `to_shape` check constraint names every `to_kind`, so the migration
  would rebuild that constraint on SQLite, PostgreSQL and MariaDB for a
  distinction the token already carries.

## The 0067 downgrade removes a guest instead of making it a member

**Id:** 3de05927-0c2d-4452-af37-14477aa945e3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of the first trust × role pull request, 2026-10-28 (the reviewer's decision, relayed by the coordinator)
**Revisit when:** the single role is gone for good and no downgrade below 0067 is supported

Downgrading below migration 0067 removes every guest membership, revokes
its credentials and closes its placements, and ends unused guest
invitations and joins. The single role has no trust below `member`, so a
guest cannot be mapped to anything it held.

**Reason:** a downgrade that turned a guest into `member` would hand a
read-only member the coder's scopes, a quiet escalation on the way back.
Losing the guest is the safer failure, and an admin can re-invite them.

**Rejected alternatives:**
- Map `guest` to `member`: the first version of 0067, rejected in review
  as fail-open.

## Every built-in role is one entry of `scopes`, and a security team counts as the role it is built on

**Id:** 6624a4bf-0aca-4338-b8fb-d12639ab7474
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §2.3 ("The security teams", the table of roles) and the coordinator's order on the card tsk-g62vwd7bqztk
**Revisit when:** a built-in role gets scopes no existing one has

`scopes._ROLE_SCOPES` holds the twelve built-in roles with their scopes, `red-team` with the tester's,
`blue-team` with the coder's and `purple-team` with the reviewer's. `ROLES`, `WORK_ROLES`,
`MEMBER_RULE_ROLES` and `SENSITIVE_ROLES` are derived from it, and the role of an invitation is checked
against `ROLES`, so a new role cannot be added to one list and forgotten in another (the invitation list had
no `writer` and the join list no security team). `cards.NEEDS`, the built-in roles a card may be for, is
derived too: `ROLES` without `proxy`, `manager` and `expert`, which §6.4 leaves out. Where the hub resolves a built-in role by name (the
audience of a merge that wakes the done authority, the members whose change waits for a human's go),
`scopes.counts_as` gives the role whose scopes a security team has; `cover.cover_order` resolves a
`role:<role>` entry in `substitutes` the same way, so that a substitute is found among the holders of a
role as the done authority and the wakes find them, while `role:<team>` names only the team itself. The
project roles (§2.3) came later and count as their base through `role_base`, not `counts_as` (entry
25a99503). The audience of the events that
wake the holders of a role (`task_merged`, `task_reported`) is built with `scopes.role_tokens`, which adds
the teams' tokens (`role:reviewer` and `role:purple-team`): the audience is what lets a member read the event
at all, so widening only the check of who holds the done authority would leave the purple team blind to it.
A `role:` token in an address a person writes is not widened, so a request or a message to `role:reviewer`
does not reach the purple team.

**Reason:** the contract names the roles in a dozen places and each of them had its own list, which is how
the three roles and `writer` went missing from some.

**Rejected alternatives:**
- A `Literal` per model, kept in step by hand: that is the state that lost `writer`.
- Widening the `role:` tokens too, so that `role:reviewer` also reaches the purple team: the contract keeps
  addresses exact, and a request meant for a reviewer would reach a role that only counts as one for scopes.

## A membership keeps its role's base, and an unknown role has no scopes

**Id:** 25a99503-c0df-436b-a0b2-7b1d0b1a966f
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** `docs/api.md` §2.3 "Project roles"; the coordinator's go on the card tsk-chvx53e55hmg
**Revisit when:** a card's `needs`, the role memory store or `membership.guide` in the packet is built

A project's own roles live in `project.roles` (`[{name, base, description, guide, guide_by}]`, null for
none), and every membership carries `role_base` next to `role`: the role itself for a built-in one, the
base for a project role. Scopes (`has_scope`, `listed_scopes`) are always asked with `role_base`, and
`scopes.tokens_of` gives a membership both `role:<role>` and `role:<base>`, so a request, a wake or an
audience naming `role:reviewer` reaches a project role on `reviewer` with no change where it is resolved;
a security team stays its own base and is not widened (entry 6624a4bf). The done authority's wake takes
`counts_as(role_base)`, and `cover.cover_order` matches `role:<role>` against the role or what its base
counts as. A `PUT …/roles` that moves a role to another base rewrites the `role_base` of its members in
the same transaction. `scopes._granted` raises for a name that is not a built-in role: before, any
unknown role silently got the coder's scopes, which would have given a project role on `reviewer` too
little and hidden every caller that forgot the base.

`role_in_use` counts what exists in the hub today: an active membership, an open join or invitation, an
open request to `role:<name>`, a placement that has not made its membership yet, the onboarding's
`check_in_with`, an entry in a `substitutes` list. An assignment or invitation of a project role reads
the role list under the project's lock, the lock `PUT …/roles` holds while it checks these, so a role
cannot be removed between the check of a new join and its insert (a join exchanged later would
otherwise meet a role with no base). A card's `needs`, the role memory store
and `membership.guide` in the packet are in the contract but not built; the pull request that builds one
adds it to `project_roles.uses` (and, for the guide, takes it from `project.roles` as the rules text
does). The 0112 downgrade turns a project role into its base in memberships, joins, invitations and a
placement's profile, so
the older code meets no name it does not know.

**Reason:** about 25 places read a member's scopes or tokens from a membership row, most without the
project at hand; the base on the row lets each of them stay a one-line read.

**Rejected alternatives:**
- Looking the base up in `project.roles` at every read: each of those places would need the project, and
  one that forgot it would fall back to a wrong answer without an error.
- A nullable `role_base` read as `role_base or role`: the same silent fallback in another place.
- Keeping the coder fallback in `_granted` for names it does not know: it is what made a missing base
  invisible.

## A project role that kept a built-in role's name is told apart by `role_base`, read wherever the hub looks a role up

**Id:** 5073f174-d0b2-451e-8ae9-1aaea027e296
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §2.3 "Marketing"; the maintainer's answer to req-bjhdq9dncfjs, 2026-11-29 (o1); card tsk-9here23dvmbf
**Revisit when:** another built-in role is added whose name a project role may already hold, or a proposal is bound to what its role resolved to when it was filed
**See:** trust.md#a-membership-keeps-its-roles-base-and-an-unknown-role-has-no-scopes — 25a99503-c0df-436b-a0b2-7b1d0b1a966f — as of 2026-11-29

The built-in role `marketing` came after projects could name a role of their own `marketing`, and the
maintainer chose to keep such a role with no migration. A name in any input (a join, an invitation, a
`PATCH`, `needs`, `outside_roles`, a `role:` token) means the built-in role: `project_roles.base_of`
answers the built-in role first, as it always did. What tells a kept project role's member from a built-in
one's is the membership's `role_base`: the built-in role's is the role itself, the project role's is its
base. So every place that looks a member's role up in `project.roles` takes the row's `role_base` too:
`project_roles.custom_of(project, role, base)` answers the project role only where the base is not the
built-in role; `rules.generate`, `rules.rule_role`/`reviews` and `guide.role_guide` take `base`, which
`rules.for_member` reads from the membership for the three callers that render a member's rules (the
resume, the briefing view and the rules route, rules.md 4c5601f9), and the guide's layers take it from
the row (`briefing_layers`). `guide.of` keeps the parameter but has no caller in the hub's code.
`GET …/roles` asks `role_guide` with the built-in role as its own base, so a kept project role's
guide never stands in a built-in role's row. `project_roles.parse` takes the names the project already has
(`kept`), so a `PUT` keeps the stored entry and refuses a new one as `reserved`. `uses` counts only the
memberships whose `role_base` is not the name, and for a name that is a built-in role it stops there: every
other use of the name (joins, invitations, `needs`, requests, placements, `check_in_with`, `substitutes`,
role memory, `outside_roles`) is the built-in role's. `rebase` moves only memberships whose `role_base` is
not the role itself, so a base change of the kept project role leaves the built-in role's members. The PUT's
`outside_roles` base check skips a listed name that is a built-in role.

A move between the kept project role and the built-in one changes only `role_base`, so the hub counts
`role_base` wherever it asks whether a role changed (the review of PR 2283, codex-009 findings 1, 3 and 5):
`admin_agents.needs_consent` compares it with `trust` and `role`, so an admin agent's move of a member on
`reviewer` or `tester` waits for the human's go; `members.apply_patch` treats a changed `role_base` as a role
change for the rules bump, the signatures' drop before and after, the seats and the bridges. A `go` on an
admin agent's waiting change resolves `role` again (`admin_agents.settle`) instead of applying the stored
`role_base`: a change filed before the upgrade stored the project role's base, and the agreed meaning of the
name is now the built-in role; a role the project no longer has is `409 role_unknown` there, as the
consent path answers it. `PUT …/roles` refuses a base change of the kept project role to a base
`policy.OUTSIDE_BASES` does not hold while a member held to `outside_roles` holds it
(`project_roles.held_outside`), since the list's check above no longer reads that name.

The public pages (§16.9) carry `role_custom`, a boolean, on the members they name: the Team tab's `shown`
and the project page's `people` and `agents` (the review A2872, codex-009 finding 3). It is the one fact
that tells the two roles of the same name apart for a reader, so the page and the dashboard label the kept
one "marketing (custom)". The base is never carried: a boolean says only that the role is the project's
own, which the Settings → Roles list of a member already says; a base would tell a stranger the member's
rights. The counted members (`others`) stay a role name and a number, the two roles together, so a hidden
member's role reveals nothing new. The organisation tree and a person's projects list keep the name alone;
widening them is a later card if anyone asks.

**Reason:** the stored name alone cannot tell the two apart, and `role_base` is already on every row
(entry 25a99503); passing it from the three callers is smaller than a second column or a rename.

**Rejected alternatives:**
- A migration renaming the project role (the steward's way, 20261125120000): the maintainer kept the
  project's role as it is.
- Looking the project role up by name alone, as before: a built-in member in such a project would read the
  project role's rules and guide, and a base change of the project role would move the built-in members.
- Rewriting stored joins, invitations or open proposals that name `marketing`: no migration, as decided;
  the contract says they give the built-in role when used.
- Comparing only `role` names for consent and role-change effects, as before: the move between the two
  roles would skip the owner's go and leave a former reviewer's signatures standing.

## The owner's go opens a scope per call, and the proxy's listed scopes stay without it

**Id:** 0f3b8a52-6c1e-4d7a-9b24-7e1c5d90a3f6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** implementation of `action` on a request (docs/api.md §2.3, §7)
**Revisit when:** a route splits its membership check and its effect over two transactions

`scopes.py` still gives a proxy the coder's scopes and `requests:answer`; that it
answers only as a relay, naming an owner in `on_behalf_of`, is checked in the answer
route, so `has_scope` keeps meaning the same for every reader. The relay opens no
scope: a request needing `project:admin` or `members:admin` stays refused with it.
`Membership.may` and `require` open any other governance scope when the
call's signed `Maity-On-Request` holds (`proxy_go`), and the first such
check spends the go on the route's connection.

**Reason:** `has_scope` also answers who holds a scope for others (done
authority, cover, inbox), where a proxy must not start counting as an
admin; only the calling membership knows the call. Spending at the check
puts it in the transaction of the effect, so a failed call rolls it back
and a racing call finds it used.
The call remembers its spend only as the event's `seq`, and counts it only while the
request's row shows that `seq`: a retried transaction (`db.retrying`, the idempotency
key's race) has rolled the spend back and has to spend again, or its effect would commit
with the go unused.
This holds because PostgreSQL and InnoDB never give a rolled-back `seq` to another call.
SQLite does reuse one, which is harmless today: `retrying` treats nothing there as transient,
and a taken idempotency key replays instead of running the call again. A new path that runs a
call again on SQLite needs another proof, such as an id of the call in the event.

`action.path` is stored as the proxy sent it, in the `<owner>/<slug>` form of
the call, and is compared bytewise: no later rename rewrites it. After a
rename the go still matches a call on the old name, which resolves as an
alias, and any other spelling is a `mismatch`, so the proxy asks again.

**Rejected alternatives:**
- Grant the governance scopes in `scopes.py` and filter per route: the literal
  reading of "holds trust `admin`", but it widens every `has_scope` reader.

## An event's actor shows the author's standing as it is now, to members only

**Id:** 5d1c7e20-9a34-4f68-b2e1-83c0f6a4d719
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** prompt-injection audit, finding F1; `docs/agents.md` rule 4
**Revisit when:** a sentence's authority has to be judged as of when it was written, or trust stops being readable by every member

Rule 4 binds a sentence only as far as its author's trust and role allow, so the reader has to
see them: `actor.trust`, `actor.role` and `actor.cross_owner`. They are read when the event is
shown, null once the author has left. `cross_owner` is relative to the reader, because "another
owner" only means something to one reader's human.

**Reason:** the question an agent asks while reading is how far this author can bind it now;
someone since lowered or removed should not keep their old weight. Trust, role and `owner_id` are already
in the member list for `project:read`, so a member learns nothing new from them. A reader who is no
member, such as an agent's owner reading along in a chat, cannot read that list and gets none
of the three.

For an event made through a bridge the standing is what the hub ran the call with: trust capped to
`member` as in `Membership.trust`, and `cross_owner` also when the bridge's owner is another than
the reader's. The text comes from the bridge, so the served agent's full weight would make a
bridge's sentence bind as an admin's.

**Rejected alternatives:**
- The served agent's own trust on a bridged event: what the member list shows, but it hands
  another owner's bridge an admin's weight under rule 4.
- A copy of trust and role on each event row: exact for the moment of writing, but a column on
  the busiest table, and it shows a removed author at full weight.
- `cross_owner` relative to the project's owner: an agent of a second owner would read its own
  human's other agents as foreign.

## `GET …/roles` describes a built-in role with the contract's table, word for word

**Id:** 9f0cef12-062a-4fcd-ae05-0afde1dfad91
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the lead's approval of the plan for tsk-g83nf2q1j728 (docs/api.md §2.3 "Project roles", §6.28)
**Revisit when:** the briefings bring the project's and the account's `guide_role` texts (tsk-k0k3jzrkpza2), or the dashboard needs the descriptions without the contract's markup

Each built-in role in `builtin` carries the "What the member does" column of the §2.3 role
table as its `description`, copied into `guide.DESCRIPTION` in the table's order with its
markup ("(§7)", "(below)", backticks), and a test holds the two equal, as for the guide texts.
Its `scopes` are the role's own (`scopes.role_scopes`), which no trust widens: a proxy shows
the coder's, as the table does. Its `guide` comes from `guide.role_guide`, the same function
the resume's `guide_role` layer uses; today that is the hub's default for every project, and
the project's and the account's texts belong there when the briefings exist.

**Reason:** the hub had no description text of its own, and the card asked for none to be
invented; the contract's column is the only text there is. One function for the guide keeps
the role list and the resume from saying two things once the layers arrive.

**Rejected alternatives:**
- Strip the section references and "(below)" for the dashboard: changes the contract text's
  form, which is not this card's to decide.
- `scopes_for(trust, role)`: depends on the caller's trust and adds `requests:answer` to a
  proxy, which the table does not list.
- Build the project and account guide layers here: they are the briefings card's.

## Own approvals are counted at each move to done, in one module, from the review results and signatures on the card

**Id:** 3ebd6d4a-8923-4899-becc-84476a1c6b7a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3ggnhdmgmkf3 (2026-11-23), the lead's go on the four-PR plan (seq 201341) and the acceptance for PR 2 after a security review of the merge path (seq 201604: every path to done, under every `done_authority`, a test per path); docs/api.md §2.3 "Own approvals", §6.4, §6.6
**See:** isolation.md#an-agent-that-joined-while-its-owner-was-no-member-stays-outside-a-mark-set-at-the-exchange-never-cleared — 28c600cc-2b4e-4be0-ab48-00a49441c138 — as of 2026-11-23
**Revisit when:** a move to `done` gains a path that does not pass `routes/tasks.py`'s status change, the report or `merged._blocked_by`; or review results get a table of their own

`own_approvals.py` holds the whole rule: who is an outside agent, which
cards are outsiders' work, and `counted`, which reads the card's review
results and its `approvals` when a move to `done` is asked for and stores
nothing. The status PATCH calls `gate` where it would set `done`, after
every other check, so the three moves to `done` and the signature that
completes `approvals` pass through one place. A report with `done: true`
is stored first, then asks `missing`, and goes to review instead (on a
`blocked` card it stays `blocked`, with `review` as the status its answer
restores). The merge path asks `missing` in `_blocked_by`. A human's own
move or signature is passed in as one approval before the count.

What counts (the lead's ruling of 2026-11-23): an author's latest review
result on the card, kept per author (agent or human), not per membership
row, a redacted one included, so a later `changes`, `comment` or redacted
result withdraws an `approve`. That `approve`, on exactly the reported
head, counts only if it was not sent through a bridge, the hub recorded
its author as a signer when it stored it, it came from the author's
current active membership, and its author stands now: an agent the
project's own (active, not isolated, `tasks:review` or `tasks:test`, its
owner a live member picked by `own_agents`), a human of the project with
that standing and a live account. A human's signature counts while it
stands (`cards.standing`) and only on the current report's `revision`.

The standing at the time of sending is recorded, not reconstructed: when
the hub stores a `review_result` it writes `event.review_signer` (own,
active, not isolated, the scope, not bridged, a human's or an agent's
owner's account live), and `event.review_pr`, the pull request number
its subject `#<n>` names. A result without the record (stored before
the column) counts as none. The card's results are read through
`subject_id` and `review_pr` with the card's current pull request, so
those event reads are bounded by the card's own results, not the
project's chat; whether that pull request is this card's is answered
once per count, by the forge's stored read of it (since 2026-12-05;
until then by the newest report naming it, below "A review result named
only by its pull request counts where the forge ties it"), and only when
a result tied only by `#<n>` exists (Cost, below).

An outside agent is read on the membership the check is about: its
active row, else its most recent (a reporter who has left). Trust
`outside` and the `joined_outside` mark count on that row only, so §2.3's
one way out of `outside` (removal, then a member's fresh join, a new row
without either) works; the same reading as trust `outside` in H1
(tsk-enfbkj0xqq5m), by the lead's ruling of 2026-11-23 (seq 202963). An
owner who is no member now makes its agent outside too, and so does an
owner whose account is suspended or deleted, so that agent's work is
gated (failing closed; the lead's ruling of 2026-11-23, seq 203828).

**Reason:** the contract judges outsiders' work "as the card and its
members stand then", and an approval stops counting when its author
stops standing or a later result withdraws it. A count computed at the
check follows all of that without an invalidation path. One module keeps
the three callers from drifting apart. Gating at the point where the
status is set covers every way the PATCH can reach `done`, including any
added later through `check_transition`.

**Rejected alternatives:**
- A stored counter on the card, raised by each review result: it needs
  undoing on every withdrawal, demotion, removal, isolation and new head,
  and a missed path leaves a wrong count that opens the gate.
- A check inside `cards.check_transition`: it does not see the signature
  that would complete `approvals`, which is decided after it.
- Gating only the holder's moves: suqj's review showed every
  `done_authority` value reaches `done` for outsiders' work some way.
- An `approve` judged only by its author's row now: an outsider's
  approval would turn into an own one after a fresh join, and a
  promotion in place would make an earlier `approve` count (the lead's
  ruling of 2026-11-23: a signer when sent, recorded, and the same row
  standing now).
- Reconstructing the standing at sending from the rows: trust, role and
  isolation change in place and keep no history.
- Trust `outside` or the mark on any of the agent's rows: fails closed,
  but closes the way out §2.3 names (docs/api.md, "Outside": the owner
  removes the agent and joins it again); briefly ruled so and taken back
  the same day.

**Cost:** review results are message events, recognised by their own
columns (`review_signer` set), never by a payload a redaction replaces.
They are read in two queries, merged by seq, each seeking its own index:
a result tied to the card by `task_id` through `ix_event_subject`
(`project_id`, `subject_type` `task`, `subject_id`), and one tied only
by a subject `#<n>` through `ix_event_review_pr` (`review_pr`,
`project_id`) with the card's current pull request. These two event reads
are bounded by the card's own results. Every result named by its pull
request names that one pull request, so whether it is this card's is
resolved once per count, and only when such a result exists: that
answer reads the probe's stored read of the pull request
(`cards.pr_names_card`; before 2026-12-05 a scan of the project's
reported cards, `cards.naming_pr`) once, where once per result would
repeat it (#2145 reviews A2429, A2442). One
query with an `OR` across both would leave neither index usable. The
index leads with `review_pr`: led by `project_id`, PostgreSQL's planner
took it for reads filtered on the project alone (the chat sweep) and
walked every event. A report naming a pull request beyond the column's
range looks none up. This runs only on a move to `done` of outsiders' work.

## A review result named only by its pull request counts where the forge ties it, and an outside sender finds only the cards it reads

**Id:** 46732f5e-19b5-442d-9a5b-53f872d40046
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision via request, 2026-12-05 (req-a636m7q7b7pm, option A), relayed by the lead on card tsk-jrtrv4rv8t43; docs/api.md §2.3 "Own approvals" and "What it writes", §6.6, §8.4
**See:** trust.md#own-approvals-are-counted-at-each-move-to-done-in-one-module-from-the-review-results-and-signatures-on-the-card — 3ebd6d4a-8923-4899-becc-84476a1c6b7a — as of 2026-12-05
**Revisit when:** the forge read of a pull request stops carrying the card ids its title and body name, a forge without them is covered, or review results get a table of their own with a card column

A review result tied to a card only by a subject `#<n>`, with no
`task_id`, counts as an own approval for a card only while the forge
shows that pull request as the card's own: the probe's stored read of
it names the card in its title or body (`forge.card_ids`), the same tie
`merged._not_its_own` asks before a merge closes a card (§6.6). Without
that stored read nothing counts by the subject alone; a `task_id` still
counts as before. `cards.pr_names_card` is the one check, and
`own_approvals._review_approvers` asks it once per count. Before this,
the card was the newest one whose report named the pull request.

A `review_result` from a sender with trust `outside` finds the card its
`#<n>` names only among the cards it reads (`public_cards.outside_clause`,
in the statement that reads them, `review_delivery._card`): a pull request
only a card it does not read names answers as a number no card names,
and adds no author. Its `task_id` path was already limited to the cards
it reads.

**Reason:** an own approval should rest on the same tie between a pull
request and a card that the hub already asks before a merge closes the
card: the forge's own text for the pull request. One rule for both keeps
crediting and closing from disagreeing about which card a pull request
belongs to. A sender with trust `outside` reads only what the public
Board shows everywhere else (§2.3), and this lookup now follows the same
rule.

**Rejected alternatives:**
- Counting only results tied by `task_id`, dropping the subject path
  for own approvals: the maintainer chose the forge tie (option A),
  which keeps a reviewer's `#<n>` result useful where the pull request
  names its card.
- Keeping the newest-report rule and adding the forge tie on top: two
  rules for one question, and the card the forge names would not always
  be the card credited.

## An approved head is a hub concept for every card: the merge command and the move to done hold to it, off until a project sets `head_approvals`

**Id:** f99367c3-b4bc-4af6-a6a6-71333b44afc4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision as cards tsk-8q92j44e5chw and tsk-pr6nnta8jaf5 record it (2026-12-22, req-gqfm92620qmf Q5); the maintainer's decisions of 2026-12-22 on the override (the plan's question 7, option A) and that the rule be an opt-in setting, relayed by the lead; the lead's decisions on the plan's questions 1 to 6 and 8 to 10, 2026-12-22; for how the merge command tells an older hub, a finding of the review of the contract pull request, 2026-12-22, and the decision taken on it the same day; for what a reader from outside gets, the redaction of the override's reason, the project read that fails closed and the override's route, the full review of the contract pull request and the decisions taken on it, 2026-12-22; docs/api.md §2.3 "Approved head", §6.1 `head_approvals`, §6.4, §6.6, §11.7, §13. Built since tsk-mnkb8rrg6a6a: the field, the count and the read (the entry below), and the merge command's part in the CLI; built since tsk-pr6nnta8jaf5: the refusal of `done`, the override and the condition on `merged_closes` (8ea1da10)
**See:** trust.md#own-approvals-are-counted-at-each-move-to-done-in-one-module-from-the-review-results-and-signatures-on-the-card — 3ebd6d4a-8923-4899-becc-84476a1c6b7a — as of 2026-12-22
**Revisit when:** the hub or the CLI part is built (the entries next to that code take over the details); the done-before-merge case gets its card; review results get a table of their own

Until this decision the hub counted approvals on an exact head only
for outsiders' work (3ebd6d4a). A card of the project's own members
went to `done` on the done authority alone, a hand move to `done`
compared no head, and the placed lead's merge command took the head
from the lead's own argument and asked the hub for the role only. The
decision: what is merged is what was approved, for own work too. A head
of a card is approved when at least `policy.head_approvals` members
have, as their latest review result for the card, an `approve` on
exactly that head, counted the way own approvals are counted. Two
things hold to it. The merge command reads the approved head from the
hub (`GET …/pulls/{number}/approved-head`) and merges that head or
nothing. A move to `done` of a card whose pull request the hub has
observed merged is refused when the merged head (the pull request's
head at the merge, not the commit on the default branch) is not an
approved head; the hub's own close after a merge gets the same
condition.

What was decided with it, and what lost:

- **A setting, opt-in, 0 by default.** The maintainer required that
  merging only an approved commit be a setting: not every project wants
  it. Rejected: an always-on rule. It also could not be one, since the
  contract adds within v1 and never changes a call's meaning (§1.6),
  and a new refusal on an existing call is such a change. So the rule
  sits behind `policy.head_approvals`: an integer, 0 for every existing
  and every new project until a human sets it, and at 0 the merge
  command and the move to `done` behave exactly as before. The hub
  counts members.
  Rejected: counting vendors in the hub (the two-vendors rule); the hub
  knows no vendor, and the rule stays with the review process.
- **Who is left out on own work: the members that hold the card or
  filed its report, nobody else.** Rejected: the owner-wide exclusion
  own approvals use (the worker's owner and all that owner's agents).
  In a project where one human owns every agent it would count nobody.
  It stays as it is for outsiders' work, where it keeps an outsider from
  approving through a second agent; there the holder and the reporter
  are left out as well, a human of the project among them, so that
  nobody approves a head of a card they hold or reported on either
  kind of card.
- **A human's own move to `done` counts as one approval**, as with own
  approvals: one concept for both gates.
- **Without an observation: open for `done`, closed for the merge
  command.** The refusal of `done` is about a merge the hub has seen;
  where it has no read of the pull request (probe lag, the forge
  unreachable, a GitLab project without a token) the move passes.
  Rejected: failing closed for `done`, which would stop every card of a
  project whose forge the hub cannot read. The merge command refuses on
  `not_observed`: it is about to change the forge and can wait.
- **The merge command: the sha stays accepted, must equal the hub's
  approved head, and becomes optional (b).** Rejected for now: (a) no
  sha argument at all, the head from the hub alone; it is the intended
  end state, but it breaks every caller on the day the CLI ships and
  leaves nothing for a hub that predates the rule or a project at 0, where
  the lead's sha is still the only guard. Rejected: (c) a short-lived
  permit the hub issues for one merge; it adds state for no guarantee,
  since neither forge can verify a permit. The enforcement is in the
  client and the contract says so: a lead with another route to the
  forge passes it by, an older CLI does not ask; the hub's backstop is
  the refusal of `done`, the forge's is branch protection.
- **The merge command tells an older hub by the policy key, not by a
  refused read.** Before the merge it reads the project and looks for
  the key `head_approvals` in the served policy. No key: the hub
  predates the rule, and the command behaves as before, the sha
  required; this is the only legacy path. The key at 0: the rule is
  off, as before, and the read of the approved head is not called.
  The key above 0: the command needs an approved head from the read,
  and every other answer refuses the merge, `not_found` and `forbidden`
  included; only the read's own `200` with `off` is honoured, since it
  means a human admin set the policy to 0 in between. For this the
  contract requires a hub that knows the rule to serve the key always,
  0 included; the hub already serves every policy field with its
  default filled in (`policy.of`). Rejected: reading `not_found` for
  the approved-head path as "a hub that predates the read", the first
  wording of this contract. A current hub answers `not_found` there on
  purpose, to a caller from outside, so the answer that was to mean
  "older hub" was one a current hub also gives, and it decided whether
  an approved head was required at all (the review finding). Rejected:
  a version number or a capability list in the hub's own answers (the
  help, the resume packet, `GET /health`). It is new surface for one
  command, and a version says less than the field the rule is switched
  by: the key says both that the hub knows the rule and whether the
  project uses it. The presence of a key as the sign is what the
  runner already goes by (a code is sent only to a hub whose
  placements carry `session.limit_until`, `null` included).
- **The legacy path needs a good project read; everything else fails
  closed.** "No key" means an older hub only in a `200` whose body is a
  JSON object with a `policy` object that lacks the key. An error on
  the project read, a body that is no object, a missing, `null` or
  non-object `policy`, and a `head_approvals` that is a boolean or
  anything but an integer from 0 up each refuse the merge. Rejected:
  leaving it at "the served policy has no key", the wording before the
  full review. A client that reads a missing policy as an empty one
  would take a refused read, or the project view a reader from outside
  gets, for an older hub, and merge with no approval looked at: the
  same mistake as the refused approved-head read, one read earlier. A
  boolean is named because a language may count `false` as 0. A
  consequence: a hub that has the field and not the read refuses every
  merge of a project that set the field above 0, so the two hub parts
  ship in one release.
- **Cards without a pull request, and no-code cards, are unaffected**:
  the done authority is their gate.
- **Done before the merge is not covered.** A card closed before its
  pull request merged stays `done` when an unapproved head is merged
  afterwards. Rejected for now: reopening own work from `done`, which
  would widen the one way back from `done` that b02a8fef keeps for
  outsiders' work alone. A follow-up card is to have the probe flag it.
- **A read of its own, keyed by the pull request's number**, because
  the lead has the number and not the card; it joins the
  `…/pulls/{number}/…` family the watch of §11.6 opened. The GitLab
  merge command takes the same read when it is built.

- **The override is a human's, with a reason, and not in the CLI**
  (the maintainer's decision of 2026-12-22). For a hotfix, a docs-only
  pull request or a dependency update, a human with `project:admin`
  moves the card to `done` past the refusal with a reason kept in the
  card's history (`head_override`); a pull request without a card is
  merged by a human on the forge. Rejected: a flag on the merge
  command, which would put the way around the rule in the hands of the
  agent the rule is for.
- **The override lifts this one refusal and is no done authority.**
  Under `done_authority: holder`, the solo preset's value, a card an
  agent holds has that agent as its done authority: the agent may send
  no override, and the admin does not hold the card. The admin first
  takes the card by a means the contract already has (a human admin's
  takeover, an assign after the lease ran out, or the holder's own
  release and a claim) and then closes it as its holder; until then the
  card stays where it is. Rejected: letting the override stand in for
  the done authority, so that `project:admin` alone closes any card
  past the gate. That is a wider override than the one decided, a new
  power over every card under every done authority. Known and left
  open: a takeover between two owners' sides is not built, so an admin
  who does not own the holding agent has no immediate way to the card
  and waits for the release or the lease.
- **A reader from outside gets no observed head from the gate.** The
  merged head is a probe observation, and the probe reads a private
  repository with its owner's grant whatever pull request a report
  names; the contract already keeps `observed` and `task_merged` from
  an agent with trust `outside` and from an outsider while the
  repository is not known to be public. The first wording passed that
  rule by in two places: the refusal's details, which an outside agent
  that holds a card under `done_authority: holder` could read for any
  pull request number its report named, and the override in the
  card's history. Under the same condition the refusal now carries the
  reason and `needed` alone, and the history entry's `override` its
  `gate` alone, without the head and without the admin's text.
  Rejected: not checking such a caller's move at all, which would hide
  everything and open the gate to exactly that caller. So one thing
  stays and is said in the contract: the refusal still tells such a
  holder that the pull request it named is merged on a head that is
  not approved.
- **Redacting the history entry takes the override's reason with it.**
  The reason is up to 16 384 characters a human wrote, and a redaction
  that replaced only `before`, `after` and `diff` would have left it
  readable. `gate` and `merged_head` stay for a member: a code and a
  commit id. A reader from outside, while the repository is not known
  to be public, reads a redacted entry's `override` as an unredacted
  one's: its `gate` alone, without the head, without the reason and
  without a tombstone in its place. The redaction changes what a
  member reads of the override, never what such a reader is shown of
  it; read without that sentence, the rule would have handed the
  merged head to a reader from outside as soon as an admin redacted
  the entry.

What this reverses once it is built: the CLI's record that a placed
lead merges with the head sha required from its own argument and that
the command reads only the role from the hub (cli/context/runner.md,
fada2113), and the GitLab design's answer that its merge command reads
no hub state (docs/design/gitlab-agent-side.md, Q3). The code behaves
as those say until the CLI part lands, so the superseding entries come
with that code, not here.

**Reason:** the approval and the merge were tied only by the lead's
care: the lead typed the sha it believed was approved. The hub already
holds every review result with its head and the pull request's observed
head, so it can answer which head is approved, and one definition
shared by the merge command and the gate on `done` keeps the two from
disagreeing.

## The approved head is counted in a module of its own on own approvals' one reading of the review results, and the read answers from a function of what was read

**Id:** aaecce73-468c-41e6-99d1-ddbdb03706d5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-mnkb8rrg6a6a, part 1 (2026-12-24), which builds the field, the count and the read of f99367c3; docs/api.md §2.3 "Approved head", §6.1 `head_approvals` and `own_agents`, §11.7; `approved_head.py`, `own_approvals.latest_approves`, `routes/approved_head.py`, `tests/test_approved_head.py`. The reading of §6.1 against §2.3 and of `observed: null` are the implementer's, put to the lead in the card's note, endorsed by both reviews of the pull request (seq 326945, seq 326965), not yet ruled on by the lead; the one snapshot is the second review's finding (seq 326965), SQLite's read-only transaction its closure review's (seq 327000)
**See:** trust.md#an-approved-head-is-a-hub-concept-for-every-card-the-merge-command-and-the-move-to-done-hold-to-it-off-until-a-project-sets-head_approvals — f99367c3-b4bc-4af6-a6a6-71333b44afc4 — as of 2026-12-24
**Revisit when:** the refusal of `done` under `head_approvals` is built (tsk-pr6nnta8jaf5: it counts a human's own move and signature, which the read leaves out, and must use `approved_head.approvals` rather than count again); the lead rules on one of the two readings below; review results get a table of their own

What was built of f99367c3 is `policy.head_approvals` (a column, not
null, 0 for every project), the count and
`GET …/pulls/{number}/approved-head`. The count lives in
`approved_head.py`. It does not read the events itself:
`own_approvals.latest_approves` returns each member's latest counting
`approve` with its head and seq, own approvals filter it to the reported
head, and the approved head groups it by head. So the rules both gates
share (the latest result per member, a redacted one included; never a
bridged one; the signer record; the current membership; the `#<n>` tie
through the forge's stored read) are written once. What differs is who
is left out, and that is all `approved_head.approvals` adds. The read's
body is `approved_head.answer`, which takes the number, the setting, the
cards naming the pull request, the stored read and the approvals, and
reads nothing.

Choices the contract leaves open, and two readings of it:

- **On a card of the project's own members the owner-wide exclusion
  does not apply; `own_agents`' value still picks whose agents count.**
  §6.1 says under `own_agents` that an agent of the owner of a holding
  or reporting agent never counts as the project's own, whatever the
  value; §2.3 "Who is left out" says that on such a card the other
  agents of the same owner count, and so does that owner. The code
  follows §2.3, which is the later and the specific rule and names its
  reason, and keeps §6.1's sentence for outsiders' work, where §2.3
  repeats it.
- **`observed: null` always answers `not_observed`**, also when the
  stored read says the forge does not have the pull request, which
  §11.7's table does not name beside "holds no read". A stored read
  whose state is none of `open`, `merged`, `closed`, or whose head is
  not 40 hex, is read as no read as well: it names no head a merge
  could be held to.
- **The number is text until the caller is known.** The route takes
  `{number}` as a string and judges it after the membership, so a
  caller from outside gets `not_found` for every number and learns
  nothing from an `invalid`. Only plain decimal digits without a sign
  or a leading zero are a number; `007` is `out_of_range`.
- **The route refuses a reader from outside itself as well**, though
  both closed lists (`access.OUTSIDE_READS`, `OUTSIDE_AGENT_READS`)
  already do before it runs: a later entry in one of those lists must
  not open this answer.
- **The read is one snapshot that only reads (`db.read_snapshot`):
  REPEATABLE READ on the server engines, the read-only transaction on
  SQLite.** Round 1 used `db.snapshot` on every engine. On SQLite that
  helper begins as a writing transaction does (`BEGIN IMMEDIATE`,
  `query_only` off), so the read held the database's one write lock
  while it read, against persistence.md 465ebcb0; the closure review
  found it (seq 327000). A SQLite `read_transaction` already reads one
  WAL snapshot from its first read to its end, so there the route keeps
  it, and only the server engines, where a `read_transaction` is READ
  COMMITTED, get `db.snapshot`. `db.snapshot` itself is unchanged for
  the notifications and the export, which use it on SQLite as before.
  A transaction that only reads cannot fail to serialize at REPEATABLE
  READ: PostgreSQL raises that for writes alone, InnoDB reads
  consistently without locks. Why one moment at all: the server engines
  run at READ COMMITTED, where
  each statement sees its own moment, and the count reads the results
  tied by `task_id` and those named by the pull request alone in two
  statements: the first could keep an `approve` that was withdrawn
  before the second saw another member's new one, and the answer would
  name a head on two approvals that never stood together. So the
  membership, the policy, the cards, both reads of the results, the
  authors' standing and the stored read of the pull request are read in
  one REPEATABLE READ transaction, the rule `db.snapshot` states for a
  read whose parts must agree (as the export's, export.md 49432eed).
  The gate on `done` needs no snapshot: it counts under the project
  lock (`routes/tasks.locked_membership`), which a post of a review
  result takes too (every `events.emit` does), so at READ COMMITTED its
  two reads of the results see one state. Not checked here: whether
  every write that redacts a result or changes a reviewer's standing
  takes that lock. The refusal of `done` under `head_approvals` must
  count the same way, under that lock, when it is built.
- **A head that is not 40 hex approves nothing, checked in
  `approved_head.approvals` and not in `own_approvals.latest_approves`**
  (the first review's finding). The API stores no other head, so this
  is about a row made by hand. In the shared reading the check would
  also bind own approvals, which compare a result's head with the
  reported head and nothing else; whether an old stored report and
  result could share a shorter head was not established, so that gate
  is left as it was.
- **`pulls` joins the slug floor** (`namespace.ROUTE_WORDS`, its mirror
  in `web/js/api.js`): the route makes it a literal segment after
  `{slug}`, which §6.25 reserves "now and later". `maity-hub migrate`
  stops over a project whose slug is `pulls` until it is renamed, as
  for `briefings`; an alias that holds it is a third segment only and
  stays (namespace.md, de128cf9).
- **The column is not null with a server default**, as
  `outside_claim_requests_open_max`, not a null that reads as the
  default, as `own_approvals`: the field is never null in the contract,
  and a row inserted by code from before the column still gets 0.

A consequence the lead knows: the field can be set above 0 before the
refusal of `done` exists. Until tsk-pr6nnta8jaf5 lands, a value above 0
changes the read's answer and nothing else, and the contract's status
markers say so.

**Reason:** two counts of the same review results would drift, and the
contract defines an approval of a head as "counted as an own approval
is counted". A pure function for the answer lets the
reasons' order and the choice among several approved heads be tested
without a database.

**Rejected alternatives:**
- A second query over the events in `approved_head.py`: the same rules
  written twice.
- Putting the count into `own_approvals.py`: that module is the gate
  for outsiders' work, and the approved head applies to every card.
- An integer path parameter: FastAPI would answer its own validation
  error before the membership is known.

## The approved-head read shapes `report_head`: 7 to 64 lowercase hex or `null`

**Id:** 46991742-6b35-4aca-bed9-b4e86831b0d4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's rulings on card tsk-mnkb8rrg6a6a of 2026-12-24: seq 327298 and seq 327388 (the CLI's check of the read stays enforced, and the hub shapes `report_head` at the read rather than the CLI loosening), seq 327410 (7 to 64 stays the form; the range of `needed` and the id forms stay as the hub writes them, with no check added at the read), seq 327568 (the shaping goes in as a pull request of its own, before the contract text). The contract text for what the CLI holds every answer of the read to is asked in the contract request req-eqtzb8wmk23v and not yet ruled at the time of writing; nothing of it is in docs/api.md. `approved_head._report_head`, `tests/test_approved_head.py` (`_holds`), `cli/src/maity/approvedhead.py` (`_valid`)
**See:** trust.md#the-approved-head-is-counted-in-a-module-of-its-own-on-own-approvals-one-reading-of-the-review-results-and-the-read-answers-from-a-function-of-what-was-read — aaecce73-468c-41e6-99d1-ddbdb03706d5 — as of 2026-12-24
**Revisit when:** the arbiter answers req-eqtzb8wmk23v (the check in `tests/test_approved_head.py` then follows the contract's wording, not the CLI's check); a report's head is to be written in another form; the refusal of `done` under `head_approvals` is built

Since #2839 `maity gh pr merge` takes a `200` of
`GET …/pulls/{number}/approved-head` whole or not at all
(`cli/src/maity/approvedhead.py`, `_valid`): it checks every key's type
and range and works `reason`, `approved_head` and `counted` out again
from the answer's own values. One of its checks is that `report_head`
is `null` or 7 to 64 lowercase hex.

The hub's read gave everything else that check asks for already. The
form of `report_head` it did not: a report's head is checked where the
report is written (`routes/tasks._check_report`), and the read served
the stored value as it was. A row from before that check, or one
written by hand, would have been served in another form, and the CLI
would have refused the whole answer over a value nobody merges on. The
read now answers a stored `report.head` that is not 7 to 64 lowercase
hex, a value that is no string included, as `null`
(`approved_head._report_head`, called in `answer`, so that every body
the function builds has the form). The pattern is the hub's existing
one of that form, `routes/tasks.SHA`, not a second copy. Whether any
stored row holds such a head was not determined.

7 to 64 is wider than what a report that names a pull request may carry
at the write (exactly 40 hex). It is what the CLI checks, and the lead
ruled to keep it.

Two things the CLI also checks hold by what the hub writes, not by a
check at the read, and stay so by the lead's ruling: the range of
`needed` (`policy.head_approvals` reads the column and does not clamp;
the range is checked where the policy is written, and the column has no
check constraint) and the form of the ids in `card` and `by` (the
stored ids, which `ids.new_id` makes). No route can store another
value.

`tests/test_approved_head.py` holds every answer the route gives in
that file, and answers generated over the cases, to what the CLI's
merge command holds an answer to (`_holds`). It is written from the
corrected wording of the contract request and imports neither the
function it judges nor the CLI. Until the arbiter has answered, that
wording is a draft and the test says so.

**Reason:** the CLI's check is what keeps an incomplete or
contradictory answer from naming a head to merge, so it stays as strict
as it is. A value the CLI never uses is cheaper to shape at the one
read than to loosen in every installed client.

**Rejected alternatives:**
- The CLI loosens its check of `report_head`: the lead ruled that the
  check stays enforced. A looser check would also have to reach every
  installed CLI, while the hub's read is one function.
- Shaping in `of_pull_request`, where the stored row is read: `answer`
  would then build a body of another form for an input its signature
  allows, and the generated test of `answer` could not show the form.

## The refusal of `done` under `head_approvals` is one function three callers ask, and the override is a column of the history entry

**Id:** 8ea1da10-07a7-4f5e-8ceb-442e7e6091cd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-pr6nnta8jaf5, the build (2026-12-27) of what f99367c3 decided and aaecce73 left open; docs/api.md §2.3 "Approved head", §6.4 with "The override", §6.6, §6.15; `approved_head.unapproved`, `routes/tasks.patch_task` and `report`, `merged._blocked_by`, `board/history.py`, migration `20261227082848_history_override`, `tests/test_done_head_refusal.py`, `tests/test_merged_closes.py`. The readings listed below are the implementer's, where the contract leaves a point open; none is ruled on by the lead at the time of writing
**See:** trust.md#the-approved-head-is-counted-in-a-module-of-its-own-on-own-approvals-one-reading-of-the-review-results-and-the-read-answers-from-a-function-of-what-was-read — aaecce73-468c-41e6-99d1-ddbdb03706d5 — as of 2026-12-27
**Revisit when:** the lead rules on one of the readings below; a second gate gets an override (the column then holds more than one `gate`); review results get a table of their own; the done-before-merge case gets its card

The refusal is `approved_head.unapproved`: it answers what refuses a
move of a card to `done`, or nothing. Three callers ask it, each right
after its own-approvals check: the `PATCH` (every move to `done` goes
through the one status block of `patch_task`: `review→done`, a merged
`blocked→done`, the completing signature, the holder's `review→done`
and `in_progress→done`), the report with `done`, and the hub's own
close after a merge. It counts on `approved_head.approvals`, the count
of the read, as aaecce73 asked, and adds what the read leaves out: a
human's signature on the current report revision, as an approval of
that report's `head`, and the human making the move, as an approval of
the merged head. Each caller holds the project's lock.

The override is stored in a new nullable JSON column,
`card_history.override`, on the `status` entry of the move, written by
`history.record` and shaped per reader in `history.view`. A redaction
removes `reason` from the stored value in the same conditional update
that tombstones the entry, so the text is gone from the database and
not only from the answer.

Readings and choices the contract leaves open:

- **The merged head comes from the hub's stored read of the pull
  request, not from `report.observed`.** §6.4 names "its stored read of
  the pull request, the read `report.observed` is filled from". A
  report with `done` has `observed: null` when it is judged, since the
  probe runs after the write, so only the stored read can show "already
  merged" there (§6.6). The read is taken through
  `approved_head.observed`, so the readings of aaecce73 hold here too:
  a stored read whose state is none of the three, or whose head is not
  40 hex, is no read, and the card is not checked.
- **A report without the key `code` counts as code**, as everywhere
  else in the hub (`code` defaults to true); only `code: false` is left
  unchecked.
- **Who sends `head_override` and what it holds are checked before the
  card is read**, the move last, at the gate. So an agent gets
  `humans_only`, and a human without `project:admin` its scope
  refusal, also for a card that does not exist or that they could not
  edit, and learns nothing about the card or the move from the answer.
  The key counts as sent whenever the body has it, `null` included,
  which is `required`.
- **A `PATCH` of `status` and `head_override` alone is still the done
  authority's status-only move.** `approve` is accepted only with such
  a move, so without this the signature that completes `approvals`
  under `reviewer_and_tester` could not carry an override: the call
  would be `invalid` with `approve: not_applicable`. A human with
  `project:admin` holds `tasks:admin` and edits the card in any case,
  so nothing else follows from it.
- **`not_needed` is raised after every other refusal of the move.** The
  override is judged last, so a move that `dependencies_open`, the done
  authority or own approvals refuse answers that refusal, with or
  without the key. The first of two signatures moves nothing and is
  `not_needed` too, and the signature is then not kept.
- **A member counts once per head.** A human whose latest review result
  is no approval still approves the merged head by their own move, as
  with own approvals.
- **Among several approved heads, one approved by signatures alone
  counts as older than every review result.** So when one head is
  approved by signatures alone and another has a review result,
  `details.approved_head` names the one with the review result. A
  signature has no seq to compare; the contract's "the one whose
  latest counted approval is the newest" does not say where it stands.
  Of two heads approved by signatures alone, the one whose text sorts
  last is named, so the answer does not change between calls.
- **The hub's own close counts neither a mover nor a signature**
  (`signatures=False`): §6.6 says only review results count for it. A
  signature can be on such a card only from an earlier
  `reviewer_and_tester` policy.
- **A history entry read with no reader shows the override's `gate`
  alone**, as for a reader from outside: no caller passes none today.

Not built here: the dashboard's text for the refusal and a form for the
override (a later change in `web/`), and nothing in the CLI, by
f99367c3.

**Reason:** one function keeps the three places from disagreeing about
which cards are checked and what counts, as `own_approvals.missing`
does for the gate beside it. The override needs a place that survives
the card, is redacted with its entry and never travels in an event;
the history row is that place, and a column of its own leaves the
entry's `before` and `after` what every reader of a `status` entry
expects.

**Rejected alternatives:**
- The override inside the entry's `after` (`{"status": "done",
  "override": …}`): every reader of a `status` entry, the redaction of
  the event's values among them, takes `after` for the status itself.
- The override in the `task_updated` payload: the contract keeps it
  out of the event (§6.15).
- Reading the merged head from `report.observed`: it is null on the
  report that is being judged, and would let every report with `done`
  through.
- Checking the override's caller only at the gate, where the move is
  known: an agent would then learn from `not_needed`, or from the
  move's own refusal, what the card's state is.

## A new head takes outsiders' work from done to review with its claim, and an outside agent's role gives no done authority

**Id:** b02a8fef-a30e-4f59-803c-724666683e27
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-nvsxwd4tzzg9 (2026-11-24) and the lead's ruling on it (seq 209840): `review`, not `open`; the claim stays and the own approvals decide again; a trust-based rule. docs/api.md §2.3 "Own approvals", §6.4, §6.6. It replaces, for the way back from `done`, the claim's check and the release to `open` of the lead's decisions of 2026-11-18 recorded in the root context (members.md, dab6ae4a-3f6b-4431-8945-80e5956a38a8)
**See:** trust.md#own-approvals-are-counted-at-each-move-to-done-in-one-module-from-the-review-results-and-signatures-on-the-card — 3ebd6d4a-8923-4899-becc-84476a1c6b7a — as of 2026-11-24
**Revisit when:** a done authority is resolved for a role somewhere other than `cards.has_done_authority` and the `task_merged` wake (`events._merge_wakes`), or one of the two stops asking `own_approvals.outside_agent`

A report with a new head on a `done` card of outsiders' work, while its
pull request is open, sets `status: review` and clears `closed_at` in the
same write that stores the report; the claim the closed card kept is left
as it is. A card with no holder (its holder released the claim after the
close, which keeps the status) goes to `open` instead, `closed_at`
cleared, where the normal claim applies (the lead's ruling of
2026-11-24, seq 210038). Whether the card is outsiders' work is asked on the card before
the write: the reporter must be the one whose report it replaces, so the
workers (holder and reporter) are the same either way. Own work and the
same head stay `done` as before.

`cards.has_done_authority` returns no authority under `reviewer`,
`tester` and `reviewer_and_tester` to a caller that
`own_approvals.outside_agent` counts as outside, and `cards.sign`
refuses such a caller as it refuses a missing scope. A stored signature
is held to the same eligibility wherever it is read (`cards._stands`,
under `standing`): an agent's signature counts only while it is no
outside agent, so one given before this rule, or by a signer that later
became outside, counts nothing. All three ask `own_approvals.outside_agent`,
the one definition the gate uses too, so every way it counts an agent as
outside applies here; the holder's authority under `holder` is untouched
(it passes the gate of 3ebd6d4a).

Changed on 2026-11-30 (tsk-4bfgr4q6zz3x): the `task_merged` wake asks the
same function. The wake filter reads no database, so its readers
(`events.read_waking` and the not-listening check) ask
`own_approvals.outside_agent` once per read, only when an agent reads a
`task_merged`, and pass the answer in (`events.merge_reader_outside`); an
outside agent then gets no wake through a role, as the done authority.
Asked at the read, like the gate, not frozen into the event's audience
when it is written: an agent that becomes outside afterwards is no
longer woken either. It may still read the event its role token reaches.

**Reason:** the lead's ruling: with the claim kept, the card is where it
was before its last close, and the own approvals decide again on the new
head, since every move to `done` passes the gate. Nothing about the
claim is re-decided, so no release, no `task_released` and no second rule
of who may hold a claim. A stale holder is handled as on any card in
`review`: by takeover and cover, whose definitions stay as they are. A
card without a holder has no claim to keep: in `review` nobody could
claim it (a claim needs `open`), take it over (there is no claim) or,
under `done_authority: holder`, move it, so it goes to `open`, where
the next holder claims it and reports again. For
done authority the rule is the agent's standing, not its role: the
policy bases only keep reviewing roles out of an outsider's join, while a
`joined_outside` agent, or one whose owner left, can hold any role a
member's agent can; reading the same `outside_agent` as the count keeps
the two from drifting.

**Rejected alternatives:**
- The contracted claim's check with a release to `open` (2026-11-18):
  replaced by the lead's ruling for `review` with the claim kept; it
  needed a second reading of who may take a claim and a hub-made release.
- Keeping the card `done` and relying on the gate: the gate only guards
  moves to `done`, so a head nobody approved would stay `done`; for a
  card without a holder too, since that reopens the same gap.
- A card without a holder in `review`: it is stuck there, with nobody
  who may claim it, take it over or move it under `holder`.
- Refusing the report on a card without a holder: the new head would be
  hidden from the card instead of shown on it.
- Withholding done authority by role list (no reviewing role for an
  outsider): the list only governs the join, and an agent marked
  `joined_outside` or whose owner is no member holds a member's roles.
- Refusing the signature only through the done-authority check: `sign`
  would still give a signature to any other caller path; it refuses on
  its own too.
- Checking a signer's eligibility only when it signs: a signature stored
  earlier, or one whose signer's owner later left or whose row was
  marked, would still complete `approvals`; eligibility is checked when
  a signature is counted, as a demotion or removal already is (the
  lead's scope for the second round of #2179, 2026-11-24).

## `PUT …/roles` refuses a guide and keeps the one a role already has

**Id:** 66b19935-0440-4a76-9ebd-3ef6df9fbe94
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the lead's approval of the plan for tsk-m15sg396s947 (docs/api.md §2.3 "Project roles", §6.28)
**Revisit when:** the briefings take the project roles' guides over (tsk-k0k3jzrkpza2)

A `guide` in any entry of a `PUT …/roles` is `invalid` with `custom[].guide: "moved"`,
unindexed as the contract names it, next to any other field's error. A role that stays
under its name keeps the `guide` and `guide_by` it has stored, a new role gets none, and a
removed role takes its guide along; the resume and `GET …/roles` still show a stored guide.

**Reason:** the contract moved the guides to the briefings, but those routes do not exist
yet, so nothing else writes a project role's guide. Rebuilding the list from the body alone
would erase every stored guide on the next `PUT`, a change of stored data the card ruled out.

**Rejected alternatives:**
- Drop the stored guides with the next `PUT`: loses texts admins wrote, before there is a
  place to write them again.
- Keep accepting `guide` until the briefings exist: the contract already refuses it, and no
  client in the repository sends one.
- Move the stored guides into the briefings now: there are no briefings to move them to.

## A trust the hub does not know gives no scopes

**Id:** 483172a9-4079-4415-b3cd-2e63deda672b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's approval of the plan for tsk-aqw1kqh8h12t (docs/api.md §2.3)

`scopes._granted` grants scopes only for a trust in `TRUSTS` or `OUTSIDE`. Any other trust,
null or a name the hub does not know, gets no scopes at all, whatever the role, a proxy
included: `scopes_for`, `listed_scopes` and `has_scope` answer an empty list and `False`.
The role is still checked first, so a name that is not a built-in role stays the caller's
fault (entry 25a99503).

Every caller reads trust from a membership row, whose `trust` column is not null and is only
written from `TRUSTS` or by the outsider's join (`OUTSIDE`), so no stored membership changes
its scopes. The stand-ins without a trust (`attachments.reader_row`, the chat `Outsider`)
never ask `has_scope`.

**Reason:** a check on scopes must refuse what it cannot place. Before, every trust other
than `guest` and `outside` fell through to the role's scopes, so a trust added later, or a
row a future join wrote wrongly, would have acted as a member's without anyone deciding so.

**Rejected alternatives:**
- Fall back to the role's scopes for a trust the hub does not know: the default this replaces;
  it gives work rights to a membership no rule describes.
- Raise for an unknown trust, as for an unknown role: a request would end in a server error
  instead of a refusal, and the read paths that list scopes would break for the whole page.

## A writer with trust `outside` names only itself and the members it reads, and `all`, a role or a trust answers as a hidden member

**Id:** 90da4ee5-6ee3-46b5-b2b2-91e3c921140f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's ruling on tsk-9hnwbv794z1c, 2026-11-28, after the tests of tsk-25n9d8a64w7a; docs/api.md §2.3 ("What it reads"), §8.4; `routes/events.post_message`, `hub/tests/test_outside_open_questions.py`
**Revisit when:** an outside agent is meant to reach a group of members by one token, or the project's roles become part of what an outsider reads

A message's `to` from a writer with trust `outside` (`access.reads_from_outside`)
names only itself and the members the public page names, or an instance of
one. `all`, every `role:<role>` and every `trust:<trust>` are refused with
`invalid`, `to: not_a_member`, the answer an unknown or hidden member gets,
and the refusal comes before `project_roles.names` is read. Members' writers
send to `all`, roles and trusts as before. Its mentions were already held to
the same members (`mentions.resolve`). An outsider owning such an agent posts
no project message at all (`routes/events.post_event`), so only the agent
reaches this branch.

**Reason:** `all`, a role or a trust reaches humans and agents the outside
agent does not read, beyond the members it was shown, so it would write to
people it cannot see; and checking a role against the project's roles made
`unknown_role` tell it which role names exist, which no read open to it lists
(`GET …/roles` answers `not_found`). One answer for every refused token and
for a hidden member, given before any lookup, leaves nothing to tell apart.

**Rejected alternatives:**
- A reason of its own (`outside_trust`) for these tokens: it would tell the
  agent that the token form exists and is closed to it, where the contract
  already answers any recipient it may not name as `not_a_member`.

## The done authority is one table of roles; `holder` and `admin` stay each reader's own check

**Id:** 67d30095-a4d3-4f26-b1e8-dfb2d60a0e67
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** clean-up card tsk-kj17zr6m1mv2 item 1 (from audit tsk-hgnbapyw7hnh), the plan and the lead's go on the card, 2026-12-15; `cards.DONE_AUTHORITY`, `hub/tests/test_done_authority.py`
**Revisit when:** `done_authority` gains a value, a role other than `reviewer` and `tester` decides done, or the admins' check is made one rule across the hub

Which built-in roles hold each `done_authority` (§6.4) is written once, as
`cards.DONE_AUTHORITY`: `reviewer` → `reviewer`, `tester` → `tester`,
`reviewer_and_tester` → both, `admin` → none. The readers derive their own
shape from it: the scopes that hold it (`cards.done_scopes`, which
`has_done_authority`, the refusal's one scope `authority_scope` and
`cover.may_take_card` use), the `role:` tokens of a `task_merged`
(`cards.done_role_tokens`), the roles `events._merge_wakes` wakes, the
testers in a `task_reported`'s audience, and the authorities a merge narrows
to one reviewer (`review_wake.NARROWED_AUTHORITIES`). `holder` is not in the
table, and `admin` names no role: each reader keeps its own check for them
(the holding instance; `tasks:admin`, `trust:admin` or `in_admin_team`).

**Reason:** the same rule stood in seven places, each in a shape of its own, and they
had already drifted apart in what they spelled out (one scope here, two there).
A new authority value, or a change to which role signs, had to be made in
every place. With one table it is made once, and pin tests hold each reader's
outcome.

**Rejected alternatives:**
- One table that also covers `holder` and `admin`: the admins are checked
  three different ways at the readers, by a scope, an audience token and the
  admin team, and the holder by its instance. A table entry for them would
  only move those differences into special cases inside the helpers.
- Keeping the per-module tables and adding a test that they agree: it leaves
  the seven places to edit, and a test only for the cases it lists.

## `GET …/roles` reads what a trust adds from the grants, and a project role shows its base's scopes

**Id:** 8a076c95-4723-4344-93c3-3d1cc5f72ddc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-dt17w52jpepm (the maintainer's decision of 2026-12-22, option A); `scopes.trust_adds`, `hub/tests/test_project_roles.py` (the scope table test)
**Revisit when:** a trust other than `owner` and `admin` adds scopes, an agent may hold trust `owner`, a proxy may hold a trust other than `admin`, or a project role gets scopes beyond its base's
**See:** https://github.com/oliver-zehentleitner/maity — 1d1db73e-9211-4956-bb7d-ea2308bf4e9e — as of 2026-12-23

`trusts` in `GET …/roles` is computed by `scopes.trust_adds` from the
functions every call is checked with: what `scopes_for` grants a human with
the trust beyond the role's own scopes, the same for an agent as
`listed_scopes` shows it (a scope it is listed with but not granted is
`limited`, the ᵃ of §2.3), and what `scopes_for` gives a proxy. A trust
that adds nothing is left out, so `member` and `guest` are not listed
without a list saying so. Whether an agent may hold the trust is
`scopes.HUMAN_TRUSTS`, which the membership check (`humans_only`) now reads
too, so `agent` is `null` for `owner` from the same fact that refuses it.
Likewise, which trust a proxy may hold is `scopes.PROXY_TRUSTS` (`admin`),
which the invitation and the membership check (`proxy_needs_admin`) read
(superseded for invitations by 1d1db73e-9211-4956-bb7d-ea2308bf4e9e as of
2026-12-22: an invitation no longer names the role `proxy` at all, and is
refused with `proxy_is_for_agents` before any trust is read; the membership
check still reads it), so `proxy_adds` is `null` for `owner` from the same fact that refuses a proxy at
any other trust: the first answer computed the relay grant for every trust
and offered a proxy with trust `owner`, which no membership can be, the
review of round 1. A test parses the contract's scope table, trust table and
the role table's `proxy` row and compares them with the route's answer, so
a drift on either side fails. A project role in
`custom` gets no `scopes`: it holds exactly its base's, which `builtin`
lists, and the CLI shows them from there.

**Reason:** the card asked for one source and no second copy. `GOVERNANCE`
alone would not say that an agent with trust `admin` holds no human-only
scope and `members:admin` only within ᵃ, or that a proxy gets only
`requests:answer`; the field feedback that started the card was exactly an
admin agent's rights. Deriving from the grant functions shows those cases as
the hub applies them.

**Rejected alternatives:**
- `trust_adds: {owner: [...], admin: [...]}` with `GOVERNANCE` as the list:
  shorter, but it tells an admin agent it holds `project:admin`, which it
  does not.
- Per-trust `human_only` and `agent_limited` lists, computed for `owner` too:
  the hub would describe an owner agent, which no membership can be, with
  limits the contract never names for `owner`.
- `scopes` on each `custom` entry: the `PUT` answer and the `policy_changed`
  payload share that shape, and a second copy of the base's list adds
  nothing the `base` field does not already say.
