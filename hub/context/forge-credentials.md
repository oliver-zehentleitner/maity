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

Creating a credential, replacing its token, widening its repositories
and adding an assignment or a default are the agent's owner's, as a
human acting directly with the step-up; renaming, the memo, narrowing
and every removal need no step-up, since they only take access away.
Project admins neither grant nor revoke a credential: they isolate or
remove the agent's membership, which stops the hand-out, and the
forge's branch protection stays the repository owner's. Admins see who
an agent pushes as (name, login, host, status, source), never the memo;
other members see the login only.

**Reason:** the owner's answer: a runner has one owner, so all of its
agents belong to that owner, and the owner decides for them.

**Rejected alternative:** granting by the project's namespace owner
with step-up and revoking by any project admin (the first plan). It
would let a project decide which human's account an agent acts as,
while the credential and the agent are another human's.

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
