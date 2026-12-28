# Forge write credentials

## A forge write credential is the owner's own object, assigned to their agents, not a credential per project and role

**Id:** f15d5d35-a53a-4a65-9208-8ee2f77b6478
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer req-2msd2jne15gc (answers 1 and 2), 2026-12-25; card tsk-jba3579ve828, plan notes and the approved delta; the resolution order from that delta as the lead approved it (seq 328743); contract `docs/api.md` §11.8 (contracted, not built yet)
**See:** https://github.com/oliver-zehentleitner/maity — 30ed643e-e17c-4086-86a3-5fba0003d714 — as of 2026-12-25
**Revisit when:** a credential is to belong to a project or an organisation rather than a human; an agent profile's owner can change (today it never does, §6.3)

A write credential (a token that can push and open or merge pull
requests) belongs to one human and to no project. The human keeps any
number of them, each with a name and a free memo, and assigns them to
their own agents: for one project, or for every project the agent works
in. An owner may also set a default per project and membership role for
their own agents. The hub resolves an agent's credential in a project
in a fixed order: the agent's assignment for that project, its
assignment for every project, the owner's default for the project and
the agent's role there, else none. A credential's optional repository
list narrows where it may match.

**Reason:** the owner wants to keep several credentials and simply
assign them to an agent, with a memo per credential (answer 1), and
agents may have to work in several projects (answer 2). An agent
profile has exactly one human owner that never changes, and so does a
runner, so "the credential's owner is the agent's owner is the runner's
owner" is a check the hub can make on rows it has.

**Rejected alternative:** one credential per project and role (`agent`
and `lead`, one role account each), set by the namespace owner, with a
per-agent override later: the first plan's recommendation. It ties a
token to one project, so an agent working in several projects would need
it stored again per project, and it gives the project, not the agent's
owner, the say over whose account the agent pushes as.

## Only the agent's owner grants and revokes a write credential; the project's admins keep their membership levers

**Id:** 56ad6235-e8fe-4cb5-9de7-5a373925550b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer req-2msd2jne15gc (answer 6: "der agent owner (runner haben einen owner somit gehören alle seine agents dem selben owner)"), 2026-12-25; contract `docs/api.md` §11.8, "Who grants and revokes"
**See:** forge-credentials.md#a-forge-write-credential-is-the-owners-own-object-assigned-to-their-agents-not-a-credential-per-project-and-role — f15d5d35-a53a-4a65-9208-8ee2f77b6478 — as of 2026-12-25
**Revisit when:** a project needs to stop an agent's forge access without isolating or removing the agent

Creating, changing and deleting credentials, assignments and defaults
are the agent's owner's, as a human acting directly. Which of these
writes need the step-up is the next entry. Project admins neither grant
nor revoke a credential: they isolate or remove the agent's membership, which stops the hand-out, and the
forge's branch protection stays the repository owner's. Admins see who
an agent pushes as (name, login, host, status, source), never the memo;
other members see the login only.

**Reason:** the owner's answer: a runner has one owner, so all of its
agents belong to that owner, and the owner decides for them.

**Rejected alternative:** granting by the project's namespace owner
with step-up and revoking by any project admin (the first plan). It
would let a project decide which human's account an agent acts as,
while the credential and the agent are another human's.

## Every write that can change which credential an agent acts with needs the step-up, removals included

**Id:** 4b9f2a02-5460-4cb9-a71b-8589677e2673
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** first review round of the contract pull request #2850 (security finding on the step-up exemption for removals), and the lead's instruction for that round, 2026-12-25; contract `docs/api.md` §2.8.4, §11.8 ("Endpoints", "Resolution", "Who grants and revokes")
**See:** forge-credentials.md#only-the-agents-owner-grants-and-revokes-a-write-credential-the-projects-admins-keep-their-membership-levers — 56ad6235-e8fe-4cb5-9de7-5a373925550b — as of 2026-12-25
**Revisit when:** the resolution stops being a first match (a later step may then replace a rejected or expired entry), or the step-up turns out to slow down revoking a leaked token

Creating, replacing a token, changing a credential's repositories,
deleting a credential and any change of an agent's assignments or of the
defaults need the step-up of §2.8.4; only a credential's name and memo
change without it.

**Reason:** the resolution takes the first entry that counts, whatever
its credential's status, so an assignment for one project whose
credential is rejected blocks a usable general one. Removing or
narrowing such an entry, or deleting its credential, hands the agent
write access it did not have. Whether a removal does so cannot be told
when it is made: an assignment waits for a membership that may come
later.

**Rejected alternatives:**
- No step-up for what removes or narrows (the first contract text): it
  assumed a removal only takes access away, which the first match
  disproves.
- The step-up only for a removal that is a gain now: needs the
  resolution of every project the agent may later join, so it cannot be
  decided at the write.
- A removal that keeps the denial (a removed blocking entry still
  blocks): a hidden state the owner cannot see or clear.

## A deleted credential leaves no row, and a delete of an id that is not the caller's answers 204

**Id:** f1c50b8e-a58d-4821-b7c8-036a2f8ba5a9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the store's build, tsk-jba3579ve828 P1a part 1 (hub/src/maity_hub/forge_credentials.py `remove`, routes/forge_credentials.py `delete_credential`), 2026-12-25; contract `docs/api.md` §11.8
**Revisit when:** something has to name a deleted credential later (an audit that shows its name after the deletion, a restore)

The contract gives the delete `204`, and `204` again for a credential
already deleted (§11.8, "Endpoints"), and speaks of "live" credentials;
it does not say what stays of a deleted one.
`DELETE /me/forge/credentials/{id}` deletes the row with its sealed
token; nothing of it stays. So "already deleted" cannot be told from
"never the caller's": every id that is not one of the caller's
credentials answers `204` too, after the step-up, and deletes nothing.
A credential is "live" while its row exists. The record of the deletion
keeps the credential's id and name for the owner.

**Reason:** a row kept after the deletion would keep a token or a
tombstone column every read must skip, and the store would hold
something of a credential its owner deleted. Answering `204` for any id
not the caller's tells nobody whether another human's id exists, as
`not_found` on the reads does.

**Rejected alternatives:**
- A tombstone (`deleted_at`, the token cleared): tells an already
  deleted credential apart from an unknown id, but keeps the name and
  login of a credential the owner wanted gone, and every read, count
  and uniqueness check must leave it out.
- `404` for an id that was never the caller's: needs the tombstone to
  tell it from one already deleted, and against another human's id it
  answers the same as for an unknown one anyway.

## The hub accepts whatever token type the forge accepts; it reports the type and warns, the owner decides

**Id:** 313f9856-e4f2-41d4-8f5b-62d18d2e3a62
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer req-2msd2jne15gc (answer 2: "das soll der admin entscheiden"), 2026-12-25; contract `docs/api.md` §11.8, `token_type` and `warnings`
**Revisit when:** a token type turns out to let an agent reach more than its owner can see on the credential; GitHub reports a fine-grained token's permissions

A stored token is checked with read calls only (GitHub `GET /user`,
GitLab's token and user reads) and kept when the forge accepts it. The
hub records what it found (`github_fine_grained`, `github_classic`,
`gitlab_personal`, `gitlab_project`, `gitlab_group`, `unknown`) and the
scopes and expiry the forge reports, and warns on a classic GitHub
token (`all_repositories`), but refuses none for its type. This differs
from the read token of §11.4, where a classic token is refused because
its `repo` scope can write: a write credential is meant to write.

**Reason:** the owner leaves the choice of token to the admin who sets
it up.

**Rejected alternative:** prescribing a fine-grained token of a role
account, restricted to the repository (the first plan's recommendation
for question 2), and GitHub App tokens later. The owner did not want
the hub to choose.

## The daily check asks the forge only about active credentials; a rejected or expired one is never sent again

**Id:** 2fde477d-c6a7-48c2-9490-ded0e5c51620
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the assignments' build, tsk-jba3579ve828 P1a part 2 (hub/src/maity_hub/forge_recheck.py), 2026-12-25; contract `docs/api.md` §11.8, "The check"
**Revisit when:** a forge can turn a refused token valid again (a suspended account restored), or owners ask the hub to notice that by itself
**See:** forge-credentials.md#every-write-that-can-change-which-credential-an-agent-acts-with-needs-the-step-up-removals-included — 4b9f2a02-5460-4cb9-a71b-8589677e2673 — as of 2026-12-25

The contract says every "live" credential is checked again once a day
and that a `rejected` one stays so until its token is replaced. The
check picks only credentials stored `active`, oldest check first; an
expiry already passed is set to `expired` without a forge call. Its
answer lands only if the credential still holds the token it asked
about (the token's generation is unchanged), so a token the owner
replaced meanwhile is not marked by the old one's answer.

**Reason:** a token the forge has refused or that has run out cannot
come back without its owner replacing it, which checks it anew; sending
it again only shows a dead secret to the forge every day. Since the
first match decides, a status that changed by itself would also change
an agent's identity without its owner.

**Rejected alternative:** checking every credential whatever its
status, and setting a refused one back to `active` when the forge
accepts it: an agent's write access would return with no write of its
owner and no step-up.

## A credential or profile deleted takes its assignments and defaults without a record per entry

**Id:** 0d6085ea-f16c-4bf5-93fd-f099ac5098a5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the assignments' build, tsk-jba3579ve828 P1a part 2 (hub/src/maity_hub/forge_identity.py `forget_credential`, `forget_agent`, `forget_human`), 2026-12-25; contract `docs/api.md` §11.8, "Events and records"
**Revisit when:** an owner needs the notification list to say which agents lost a credential with its deletion

The contract names `assigned` and `unassigned` records for the changes
of a set and `credential_deleted` for a deletion, but not what a
deletion writes for the assignments it takes. The owner's `PUT`s write
one record per entry that came or went; a credential's deletion writes
only `credential_deleted`, a profile's deletion and the account's none
for the entries they take. `forge_identity_changed` still goes to each
project where an agent's identity changed.

**Reason:** the deletion is one act of the owner and already one
security item; one more per assignment would bury it under items that
say the same, and after an account's deletion nobody reads them.

**Rejected alternative:** an `unassigned` record per entry taken: as
many security notifications as the credential had uses, for a single
step-up.

## "Merge only the approved head" is the existing `policy.head_approvals`, not a new setting

**Id:** 94a63a78-717b-4efa-a298-452c6c3af4d5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer req-2msd2jne15gc (answer 5: "ja. bei uns fix, aber ein projekt admin soll das entscheiden/wählen können"), 2026-12-25; contract `docs/api.md` §6.1, §11.7, §11.8 ("The merge authorization")
**See:** trust.md#an-approved-head-is-a-hub-concept-for-every-card-the-merge-command-and-the-move-to-done-hold-to-it-off-until-a-project-sets-head_approvals — f99367c3-b4bc-4af6-a6a6-71333b44afc4 — as of 2026-12-25
**Revisit when:** a project wants a merge rule that `head_approvals` cannot express

A merge through the runner is authorized by the hub per pull request
and head: with `policy.head_approvals` at `0` the lead names the head,
above `0` only the approved head of §11.7 is merged, and the runner
merges with the forge's own head guard. The setting is the one a human
with `project:admin` already sets per project, `0` by default; for this
project it is to be raised once the release that serves it is deployed.

**Reason:** the owner wants the rule chosen per project by its admin,
and the field, its read and the client's merge check already exist
(tsk-mnkb8rrg6a6a). The broker only moves the check from the client to
the hub.

**Rejected alternative:** a new project setting for "merge only the
approved commit". Two settings would say the same thing and could
disagree.
