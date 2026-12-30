# Another owner's agent

## A change of another owner's agent waits for that owner, and a reports_to inside that owner waits with it

**Id:** e201515c-83ac-4d96-863e-b30c6c03da96
**Type:** decision
**Status:** active
**Evidence:** inferred
**Verification:** corroborated — the implementation matches this entry (`foreign_agent.py`, `jcs.py`, the member PATCH)
**Source:** docs/api.md §6.2 "Another owner's agent" and "Across owners", the maintainer's decisions of 2026-10-30 and 2026-11-04 recorded there; the implementation; the lead's decision of 2026-11-17 that the contract states the asker's withdrawal on the project route (card tsk-hbehkvr07s9s)
**Revisit when:** a field outside the consent's list becomes one an owner must agree to, or the go's refusal codes are named differently
**See:** manager.md#a-cross-owner-reports_to-is-a-pair-of-personal-consent-requests-that-set-the-edge-at-the-last-go — 5d9be0ad-ef77-487e-b95a-1cf9ea2674d4 — as of 2026-10-30

`foreign_agent.is_foreign` decides: the target is an agent and the caller's membership is neither its owner
nor an agent of that owner, and the caller is not a manager acting inside its reach (the `line:lead` path,
which stays direct). Then `trust`, `role`, `areas`, `capabilities`, `briefing`, `paused`,
`availability_policy` and `dormant` are not applied on the call, and neither is a `reports_to` that stays
inside the agent's owner (`null`, that human, or another agent of that human). One `consent` request goes to
the owner (`to: human:<id>`, kind `foreign_agent_change`), `asked_by` the caller, holding the validated
values, the pause and a SHA-256 of each value's canonical form. The answer is `202`. `settle` applies the
stored values at `go` as one `member_updated`, the owner as approver and the caller as actor. A `no` or a
withdrawal changes nothing. A further `PATCH` by such a caller withdraws the open request (`superseded`) and
files a new one; removing the member withdraws it (`member_removed`). An admin agent's change that needs a
project owner's go (§2.3 ᵃ) is proposed as before, and the owner's request is filed when that go is applied.

A `reports_to` that crosses owners stays the two-owner pair and is not also a field of this request: the
subordinate's owner is already one of the two who consent, so no second request is filed on top of the pair.
When the same `PATCH` files both, the `202` lists the pair's ids as `cross_owner_reports_to` (the boss's
side, then the other when two are filed). That list is on that answer only. A replay of the same `PATCH`
returns the same ids, through the loader of that answer (`member_patch`). A later read of the request, and
a replay of the owner's answer, do not carry it; the pair is read by those ids.

The number and string tokens of that change are read from the raw body before a model does, and only when
the change waits for the owner. A fraction or an exponent (`1.5`, `1e20`, `1e5`, `-2e1`), an integer
outside the range the canonical form allows, and `1` or `0` where the field is a boolean (`dormant`), are
`invalid` with `not_an_integer` on the field itself. A lone surrogate, `dormant` included, is
`lone_surrogate`. A change the caller applies at once keeps the model's own error.

At `go` the change is checked again as it stands now. The asker is still an active member, not isolated,
and still allowed to make this change, else `409 asker_not_allowed`. A project role the project no longer
has is `409 role_unknown`, and its base is read again. A stored `reports_to` is one of the call's own
rules against the members as they are now: a missing member, a guest, a cycle or the depth is the same
`409 asker_not_allowed`, and the request stays open for a `no` or a withdrawal. The cross-owner pair's own
go keeps its `400` (`cycle` and the rest); that paragraph names them, and this request is not that pair.

**Reason:** an agent's settings are its owner's to agree to, whoever has `members:admin`; the personal
request is where an owner who is no member already answers, and the project's routes stay closed to them.
Folding a `reports_to` that stays inside the owner into the same request means the owner agrees to the
whole change, not to the other fields while the edge moves on its own. The pair's ids belong to the call
that filed both, so they ride on that answer and not on every later outcome of the request. The canonical
form stores an integer, and `1.0` is not `1`; the model's int and bool readers would hide the token, so
the check runs first, and only for a change that stores one. The go paragraph names two refusals, and the
call's other rules already become `asker_not_allowed`; a `reports_to` that no longer holds is one of
those rules. The half of this that the contract states outright is the behaviour of the request, the
pair and the tokens. That a missing member or a cycle on this go is `asker_not_allowed`, rather than a
code the paragraph does not name, is the reading of "the call's own rules".

**Rejected alternatives:**
- A request in the project that the owner answers by the project route: a new access path into the project
  for an owner outside it, which the cross-owner edge decided against for the same reason.
- Sending a `reports_to` that stays inside the owner its own way, at once or as a second request: the
  owner would agree to part of the change and find the edge already set.
- One loader for every outcome of a request, so a replay of the answer carried `cross_owner_reports_to`.
  The list is not part of the request; it is part of the answer that filed the pair.
- Checking number tokens on every member `PATCH`. A change applied at once is not stored as a canonical
  value, and its error would move for no stored form.
- Applying a stored `reports_to` that no longer names a member, or that would cycle. And answering that
  go with the pair's `400`: this paragraph does not name those codes.
- Not checking at `go`, as the cross-owner edge does for the asker's rights (there the asker's rights do
  not decide what the owners agreed; here the asker's change is what is applied). Withdrawing the request
  in the same call: the answer is the owner's and cannot be undone from inside it. Counting an open
  request as a use of a project role: removing a role is then refused by a request the owner may never
  answer; the `go` refuses instead.

A target that became a reviewer, a tester or the contract arbiter while the request waited would need the
project owner's go for an admin agent's change (§2.3 ᵃ); here the agent owner's `go` is the only consent
asked, decided so: it is the owner of that very agent who agrees to exactly the values shown.

**Not covered, and decided so:**
- The withdrawal of the request by anyone but the asker on the project route (the owner withdraws and
  answers under `/requests/{id}`); the contract now states this rule (§6.2 "Another owner's agent", §7
  "Withdrawing"), decided by the lead on 2026-11-17.
- A caller with `members:admin` never takes the manager's path, so a manager who also holds
  `members:admin` asks the agent's owner even for a member of its reach; only a `line:lead` caller
  without `members:admin` changes another owner's agent in its reach at once. Rejected: checking the
  reach for an admin caller too; the admin and the line paths stay apart as in §2.3.

## A change of another owner's agent is one personal consent request that applies the whole change at go

**Id:** 0530e4cd-b339-4d49-8a0a-25f175f05dd1
**Type:** decision
**Status:** superseded
**Superseded by:** e201515c-83ac-4d96-863e-b30c6c03da96
**Evidence:** inferred
**Verification:** contradicted — the sentence that sends `reports_to` its own way. A `reports_to` that stays inside the agent's owner waits on the same request, recorded by the successor.
**Source:** docs/api.md §6.2 "Another owner's agent" (#771) and the maintainer's decision of 2026-10-30 it records; the card tsk-8c6vdjpw82b1 part 2 from the coordinator; the implementation of `foreign_agent.py`
**Revisit when:** a field outside `foreign_agent.FIELDS` becomes one an owner must agree to, or the agent's owner may name a delegate who answers for them
**See:** manager.md#a-cross-owner-reports_to-is-a-pair-of-personal-consent-requests-that-set-the-edge-at-the-last-go — 5d9be0ad-ef77-487e-b95a-1cf9ea2674d4 — as of 2026-10-30

`foreign_agent.is_foreign` decides: the target is an agent and the caller's membership is neither its owner
nor an agent of that owner (`cross_owner.owner_of` on both), and the caller is not a manager acting inside its
reach (the `line:lead` path, which stays direct). Then `trust`, `role`, `areas`, `capabilities`, `briefing`,
`availability_policy` and `paused` of the `PATCH` are not applied: `foreign_agent.file` files one `consent`
request as a personal request to the owner (`to: human:<id>`, a proposal of kind `foreign_agent_change` that holds
the validated values and the pause), `asked_by` the caller, a summary with the current and the proposed value of
each field, and the answer is `202` with it. `settle` applies it at `go` through `apply_patch` as one
`member_updated`, the owner as approver and the caller as actor; a `no` or a withdrawal changes nothing. Other
fields of the same `PATCH` (`reports_to`) go their own way: at once, or the pair of #772. A further `PATCH` of the
member by such a caller withdraws the open request (`superseded`) and files a new one; removing the member
withdraws it (`member_removed`). An admin agent's change that needs a project owner's go (§2.3 ᵃ) is proposed as
before, and the owner's request is filed when that go is applied.

**Reason:** the contract makes an agent's settings its owner's to agree to, whoever has `members:admin` in the
project; reusing the personal request of #772 means an owner who is no member answers in the same place and the
project's routes stay closed to them. Storing the validated values in the proposal keeps `go` a plain apply
and puts the rules where they already run, on the call.

**Rejected alternatives:**
- A request in the project that the owner answers by the project route: a new access path into the project for
  an owner outside it, which #772 decided against for the same reason.
- Re-validating everything at `go` as the cross-owner edge does for cycle and depth: none of these fields can
  conflict with the project's state the way an edge can; a removed member is the only change that matters and
  withdraws the request.

At `go` the change is checked again as it stands now, not only the right to ask (`_still_allowed`): the
asker is still an active member, not isolated, and still holds `members:admin` (a human) or is still an admin
agent, by the role's base; the call's own rules hold against today's state (only an owner grants trust `owner`
or `admin` or the role `proxy`; an admin agent stays within §2.3 ᵃ, by `admin_agents.check_change`, the one
function its call runs too, so the two lists cannot drift, and a lift of one instance's pause asks the
instance's own credential again, `check_instance_pause`); and the role is read again from the
project (`project_roles.base_of`), so a project role that was rebased while the request waited gives the agent
its base as it is now. A `go` that fails the asker's checks is refused with `409 asker_not_allowed`, one for a
role the project no longer has with `409 role_unknown`; either way the request stays open for a `no` or a
withdrawal, as every other refusal at a `go`. Rejected: not checking, as `cross_owner.settle` does for the
edge (there the asker's rights do not decide what the owners agreed to; here the asker's change is what is
applied). Rejected: withdrawing the request in the same call: the answer is the owner's and cannot be undone
from inside it. Rejected: counting an open request as a use of a project role: removing a role is then
refused by a request the owner may never answer; the `go` refuses instead.

A target that became a reviewer, a tester or the contract arbiter while the request waited would need the
project owner's go for an admin agent's change (§2.3 ᵃ); here the agent owner's `go` is the only consent asked,
decided so: it is the owner of that very agent who agrees to exactly the values shown.

**Not covered, and decided so:**
- The withdrawal of the request by anyone but the asker on the project route (the owner withdraws and
  answers under `/requests/{id}`); the contract now states this rule (§6.2 "Another owner's agent", §7
  "Withdrawing"), decided by the lead on 2026-11-17.
- A caller with `members:admin` never takes the manager's path (`line_lead` is false for it), so a manager
  who also holds `members:admin` asks the agent's owner even for a member of its reach; only a `line:lead`
  caller without `members:admin` changes another owner's agent in its reach at once. Rejected: checking the
  reach for an admin caller too; the admin and the line paths stay apart as in §2.3.

## An agent's owner is read in one place, and each caller keeps the answer it had for a human row or an unknown id

**Id:** 2caafd17-c1b8-401c-b45d-bcd51559cbd8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-k99tjt34dzhd (audit round 6, duplication), its findings notes, and the lead's go of 2026-12-07 on them; card tsk-9tj3p6ca30m6 (its plan and re-scope note) and the lead's decision of 2026-12-13 on it
**Revisit when:** a card sets out to give the readers one answer for an unknown agent id or a human row, with its own reasoning

`agent_owners` holds the one reader of `agent_profile.owner_id`, in four forms, six since
tsk-9tj3p6ca30m6 (below). They are the
same for an agent (its profile owner, deleted profile included, membership not asked, so an
outsider's agent answers its outside owner) and differ only where the callers had differed:
- `owner_of(conn, agent_id)` gives None for None or an unknown id.
- `owners_of` is the same for many ids in one read.
- `require_owner` raises `NoResultFound` for an unknown id or None.
- `human_behind(conn, row)` is a human row's own human, and an agent's `owner_of`. This is the
  contract's "for a human boss, that human" (docs/api.md §6.2, "Across owners"), where "humans have no
  owner".

Three public `owner_of` functions and several inline reads gave a human row three answers
(raise, itself, None) and an unknown id two (raise, None). Every caller now calls the form that
gives the answer it gave before, the unreachable ones included: the raising sites
(`agent_owners.is_outside` and the outside-boss checks, `group_chats`, `preferences`) call
`require_owner`; `claim_requests` and `memory` call `owner_of`, which keeps None for a human
row; the old `cross_owner.owner_of` callers call `human_behind`.

**Reason:** the lead's ruling: a deduplication changes no answer, not even one no caller reaches
today. A later card that wants one answer decides that with its own reasoning.

**Rejected alternatives:**
- One reader with None everywhere. The raising sites would decide instead of failing; for
  `is_outside`, None reads as "outside", which isolates the agent.
- `human_behind` for `claim_requests` and `memory` too. A human row would answer itself instead
  of None; that is unreachable today, but it is a different answer.
- Keeping `cross_owner.owner_of` as an alias of `human_behind`. The lead preferred moving its
  call sites.

**The revisit of 2026-12-13 (tsk-9tj3p6ca30m6).** That card set out to do exactly what "Revisit
when" names: one None contract, `require_owner` deleted, each strict caller raising itself. The
lead decided against it on 2026-12-13: the contract above stands, a strict caller uses
`require_owner` or raises the same `NoResultFound` itself, never an `assert` (it raises another
exception and `python -O` strips it). Two forms were added, for the private copies that card
moves (the same-owner rules of the chat gate, moderation, takeovers, jour fixe, placements and
project limits; the remaining inline reads follow in its second pull request):
- `owner_behind(conn, principal_id)` decides by the id's **prefix**: an `agt-` id's `owner_of`,
  any other id itself, unchecked, an `org-` id included, None for None. That is the rule of the
  removed `moderation.owner_account`, which reads a report's author, and an `org-` author must
  stay itself there to become "no account" at the human read after it.
- `owner_of_membership(conn, membership_id)` is `human_behind` by a membership id, decided by the
  **row**, in one read; a membership id that names nothing raises `NoResultFound`, as
  `takeovers._owner`'s `.one()` did, so `is_cross_owner` never compares a missing member as None.

Rejected: one "the human itself" form for both. Folding the prefix rule into the row rule changes
the moderation's answer for an id that is neither a human's nor an agent's. Rejected: a new leaf
module for the six forms with re-export names in `agent_owners`. The lead kept the home and
ruled out shims. A module whose module-level import of `agent_owners` would cycle imports it
inside the function, with a one-line comment naming the cycle: `placements` (`deps` →
`runner_revoke` → `placements` → `agent_owners` → `public_projects` → … → `deps`), and since the
card's second pull request `access`, `views`, `availability`, `avatars`, `commitment`,
`instances` and `maintenance` (each reached from `agent_owners`' own imports: `isolation` →
`takeovers` → `access`, `group_chats` → … → `views`, which imports `availability`, `avatars`
and `commitment`, `commitment` → `instances`, and `worker_runs` → `maintenance`). Each moved
module is imported first in a fresh interpreter by `test_agent_owner_readers.py`. Since
`views` was split (tsk-mdjps8xhj7qv) the module reached is `member_views` (`isolation` →
`member_views`), and the reader `views` had is in `event_views`, which `agent_owners` does not
reach and which imports it at module level.

**The card is complete (its second pull request).** Every read of an agent's owner by its id,
single or batch, goes through these forms, each site keeping its answer: a strict one
(`scalar_one`) on `require_owner`, any other on `owner_of` or `owners_of`, with the caller's
own `[x]`, `.get(x)` and None checks unchanged. A batch that could pass 500 ids is read in
chunks of 500, one statement per chunk, under the engines' bind-parameter limits. These stay
inline, by the lead's decision or because a form would change their answer or their statements:
- the owner as one column of a wider read, or a join from a membership or a bridge:
  `member_views._owners_of`, `event_views._standing_of`'s membership read, `takeovers._same_owner`'s parties,
  `bridges` (the served member's owner), `placements.profile_owner_of` (one inner join, strict
  for a human's membership);
- a read with its own filter or lock: `avatars.is_public` and `chat_access` (`deleted_at IS
  NULL`, the latter `FOR UPDATE`), `limits` (a count over live profiles);
- `placements.profile_owner`, the placement rule with its `created_by` fall-back, whose inner
  read is `require_owner`.
