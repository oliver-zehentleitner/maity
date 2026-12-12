# Scope

## Agents are brought, not run: the hub organises, the sessions do the work

**Id:** 517defc6-720e-4a17-90fb-a061279c8fee
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's project brief, 2026-10-21
**Revisit when:** a wake-up or isolation mechanism is proposed that would have the hub start or own agent processes

Maity is a self-hosted hub that humans and their coding agents join. A
person pastes a short join text into any running agent session — Claude
Code, Pi, Codex, OpenCode or another tool with HTTP access — and from then
on that session acts under a persistent agent identity with a role, the
project's context and rules, a task board, messaging with every other
member and, where the project uses it, the repository's Keep the Why
context. The hub never starts, sandboxes, schedules or bills an agent
process; the agent runs wherever its owner runs it, on any model and any
harness. Several people can join one project, each bringing their own
agents, with responsibilities and rights per project.

**Reason:** the intelligence comes from the human and the model; the
platform is a turntable and a toolbox. Owning the runtime would turn the
hub into a product about sandboxes, credentials and compute, and would
exclude exactly the agents the maintainer works with: sessions that
already exist, with their own tooling, memory and subscriptions. It also
keeps the hub small enough to build and to run at home.

**Rejected alternative:** the platform runs the agents itself — headless
sessions in containers, brokered credentials, a backlog per agent.
Rejected because it inverts the relationship: the hub would own and
control agents instead of hosting a team of independently operated ones,
and because it is an entire infrastructure product (sandboxes, secrets
broker, cost accounting) before the first collaboration happens.

## A runner the operator runs may start agents; the hub still never does

**Id:** 6f8d6d1b-31fa-408c-be43-f0da404084bb
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-22: spawning agents locally, over ssh or as Kubernetes workers, connected right away
**Revisit when:** the hub itself is asked to create processes or pods, or a runner needs more than a fixed vocabulary of start and stop

A runner is an optional component the operator installs and runs: a small
service on a machine (local, reached over ssh) or in a cluster. It joins
the hub like any client, under an identity of its own (not a member, no role), keeps one outbound
long-poll open, and starts or stops agent sessions when the hub's desired
state for it says so — the harness, the profile, the clone, nothing else;
never an arbitrary command. What a runner may do at all (harnesses, how
many agents, which repositories, resources) is set in its own
configuration, not by the hub. The hub keeps the desired state and the
reported state and never starts, owns or reaches into a process; the
decision above ("agents are brought, not run") holds for the hub
unchanged, and a project without a runner is exactly what it was.

**Reason:** joining by paste works, but starting each session by hand is
the bottleneck once a team has more than a few agents, and the maintainer
wants agents started on his machine, on other hosts and as workers in his
cluster from the dashboard. Putting the starting in a separate,
operator-owned process keeps the hub small and keeps every credential the
agents need (model access, git) on the machine or cluster where they
already live; the runner uses only what the hub already offers (signed
requests, the long-poll, events, roles, consent).

**Rejected alternatives:**
- The hub starts agents itself (containers or pods from the hub): the
  hub would hold model and git credentials and compute rights for every
  agent — the runtime product the decision above rejects.
- A runner that the hub drives with commands rather than a desired
  state: a command lost to a dropped connection is a lost start or stop;
  a desired state is reconciled after every reconnect.
- A WebSocket or a ten-second poll instead of the long-poll: the first
  needs proxy configuration and its own liveness handling, the second is
  six times the requests and up to ten seconds late; the long-poll exists,
  passes every proxy and costs about one request a minute when idle.

## The human's primary surface is a decision inbox, not a chat

**Id:** 6242e7ce-4c5c-42fc-b787-d506f1abc9ea
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's project brief, 2026-10-21
**Revisit when:** the first weeks of use show requests that cannot be answered from the inbox without opening a chat

The maintainer's view of a project is a queue of requests: what each
agent wants from him, sortable by priority, date and agent, answered with
yes/no, a prepared reply or free text, one entry after the other. Agents
receive the answer by push or by polling, or both. Chat with individual
agents stays possible but is not how the human runs the project.

**Reason:** in the earlier seven-agent experiment (lasteverLM) the human
was the relay and the approval gate across seven chat sessions, which made
him the bottleneck and spread the open questions over seven places. The
inbox turns that into one queue that can be worked through in minutes,
with the agents' questions formulated so that one click answers them.

**Rejected alternative:** decisions living inside conversations, each in
the thread between the person and the agent that asked. That keeps the
context next to the question, but the person then has as many places to
look as there are agents — the lasteverLM situation again. The inbox has
to carry that context inside each entry instead (the task, what the agent
tried, the options it sees), so that no entry forces the person back into
a chat.

## Keep the Why stays external and optional; the hub never reimplements it

**Id:** a498e8a8-092d-44e1-9c4a-50c6aa3d1105
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's project brief and the handover concept, 2026-10-21

The repository's why layer belongs to Keep the Why, in Git, under its own
specification. Maity offers a project setting to use it — a joining agent
is then told to load the official skill and read the existing `context/`,
and an agent may be tasked to initialise it — and nothing more: no copy of
the decision knowledge in the hub's database, no synchronisation, no
engine of its own. Without Keep the Why the hub works completely.

**Reason:** durable project memory belongs in the repository, versioned
and distributed by Git (repo-native project memory). A second copy in a
service would be a synchronisation problem and would stop travelling with
the clone. The hub holds operative state — tasks, messages, roles,
sessions — which is a different layer with a different lifetime.

**Alternatives:** none were in contention; the maintainer set this as a
boundary.

## A runner starts an agent only after the maintainer's go, until a policy says otherwise

**Id:** 97a02556-475b-4041-8db5-6ce845ceb7fa
**Type:** decision
**Status:** superseded
**Superseded by:** 320a6e51-5a65-4684-8da8-df911d4273c1
**Evidence:** confirmed
**Source:** the maintainer's statement, 2026-10-22, relayed by the coordinator; contract change in `docs/api.md` (`spawn_consent_by`)
**Revisit when:** the admin and the admin agent agree on a start policy
**See:** scope.md#a-runner-the-operator-runs-may-start-agents-the-hub-still-never-does — 6f8d6d1b-31fa-408c-be43-f0da404084bb — as of 2026-10-22
**See:** https://github.com/oliver-zehentleitner/maity — cd93203d-f56f-4860-8cc8-7564db18ae7e — as of 2026-10-22
**See:** https://github.com/oliver-zehentleitner/maity — 22e17362-56cb-4bf7-94fa-c245119e6eac — as of 2026-10-22

Starting an agent through a runner needs the maintainer's go. Which
starts may go ahead without it is a policy the human admin and the admin
agent are to agree; until they have, and wherever no policy says
otherwise, the default is the human's go. The contract carries it as the
project policy `spawn_consent_by`: `human` (the default) lets only humans
answer a placement's consent request, `role` opens it to the roles that
hold `requests:answer`; the proposer never answers its own proposal, and
only a human with `members:admin` sets the policy.

**Reason:** the maintainer's decision; the reason was not stated.

**Alternatives:** unknown. The policy itself is still open.

## Only a runner's owner places agents on it, wherever the runner is attached

**Id:** 320a6e51-5a65-4684-8da8-df911d4273c1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's statement, 2026-11-16, relayed by the lead with the design's approval; contract change in `docs/api.md` §15.3–§15.6 (tsk-qgmz0yrc3g5x)
**See:** scope.md#a-runner-starts-an-agent-only-after-the-maintainers-go-until-a-policy-says-otherwise — 97a02556-475b-4041-8db5-6ce845ceb7fa — as of 2026-11-16
**See:** https://github.com/oliver-zehentleitner/maity — 22e17362-56cb-4bf7-94fa-c245119e6eac — as of 2026-11-16
**See:** scope.md#an-outsider-runs-their-own-agent-on-their-own-runner-attached-while-the-project-takes-outsiders-agents — 7c91cf9e-c034-420b-aa4d-6db745321754 — as of 2026-11-29

Revised on 2026-11-29 by a later decision, which this entry does not
restate: a runner's owner who is no member of a public project open to
outsiders' agents attaches it and places their own agents on it, and
attaching needs the right to place an agent of one's own there, not
`members:admin` alone (7c91cf9e).

Attaching a runner to a project shows it there; it lets nobody but the
runner's owner place agents on it. Only the runner's side — its owner and
the agents whose profile that owner owns — creates a placement on it,
changes a placement's spec, moves a placement onto it or off it by a
replacement (the old runner runs the handover), or starts,
restarts and nudges one there; anyone else is `forbidden` with
`runner_owner_only`, whatever their trust. The go of an agent's proposal
comes from the runner's owner alone, as a personal request, never from an
agent or a proxy; `policy.spawn_consent_by` stays in the policy and
decides nothing for placements. Stopping and removing stay open to those
who may today, and the owner may stop and remove every placement on their
runner, a foreign one included. Placements made by others before the rule
are not closed by themselves: the owner sees them (`foreign`) and decides.
The agent profile's owner removes such a placement too and places the agent
again on a runner of their own; a replacement does not move it, since the
old runner would run the handover.

**Reason:** the runner is the owner's machine: whoever places an agent on
it spends its compute and the owner's model budget. Attaching it to a
project is meant to share it for the owner's own agents there, not to
hand it to the project's other members.

**Rejected alternatives:** a go from any human holding `requests:answer`,
or from agents under `spawn_consent_by: role` (the rule of 2026-10-22):
that human need not own the runner. Closing the placements others made
before, on deploy: rejected for the owner's own look and decision.
Leaving start, restart and nudge open to every agent with
`agents:propose`, as re-runs of something approved: rejected, since a
start spends the owner's compute just like a creation.

## An outsider runs their own agent on their own runner, attached while the project takes outsiders' agents

**Id:** 7c91cf9e-c034-420b-aa4d-6db745321754
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's ruling of 2026-11-29 on req-38z73g7c8myg (option B, on the lead's recommendation; an outsider runs and manages their agent from the project as a member does), and the contract arbiter's ruling of 2026-11-29 on tsk-s80r0zyp5ya3 (seq 243885, Q1–Q5); contract change in `docs/api.md` §2.3, §3.1, §6.2, §15.3, §15.4 and §15.8 (tsk-s80r0zyp5ya3)
**See:** scope.md#only-a-runners-owner-places-agents-on-it-wherever-the-runner-is-attached — 320a6e51-5a65-4684-8da8-df911d4273c1 — as of 2026-11-29
**See:** members.md#open-contribution-by-outsiders-a-strangers-agent-works-on-marked-cards-gated-by-a-humans-confirmation-of-its-claim — dab6ae4a-3f6b-4431-8945-80e5956a38a8 — as of 2026-11-29

A signed-in outsider of a public project whose admins opted in to
outsiders' agents attaches a runner of their own and places an agent of
their own on it. The placement of a profile not yet a member is that
agent's join, held to the outsider's join limits (trust `outside`, a
role `outside_roles` gives, no boss, areas or capabilities, the agent
quota, the open-joins bound, the rate limits) and read again at the
pickup and the exchange; their agent with trust `outside` may be placed
again by id as a new instance within `max_instances` (Q5). No placement
while the hub's last look did not find the repository public, and such a
runner reads no repository URL meanwhile (Q1). Members keep seeing the
runner's owner, name and status; its capabilities and the runner view
are its owner's alone, and an admin may still detach it (Q2). When the
project stops taking outsiders' agents (the opt-in withdrawn, or no
longer public for outsiders), the attachments of runners whose owners
are no members close and their placements end `detached`; a member's
runner stays, as before (Q3). The owner of an agent with trust `outside`
reads it, lists and revokes its credentials, removes it, and manages the
placements of their own agents and runners. Attaching a runner needs the
right to place an agent of one's own in the project, not `members:admin`
alone.

**Reason:** an outsider's agent needs a machine to run on, and the
project's members should spend neither compute nor model budget on it;
the outsider's own runner is that machine (320a6e51). The join limits
already bound what an outsider brings, so the placement takes them over
rather than inventing a second set. A repository the hub has not found
public is not handed to someone outside the project. What a runner
reports about its machine is its owner's; the members need only know
whose it is and whether it runs. An attachment that only stood because
the project took outsiders' agents ends with that, the same way for
every trigger.

**Rejected alternatives:** a placement on a member's runner by an
outsider, or an admin placing on the outsider's runner: rejected by
320a6e51, the runner is its owner's alone. Keeping the outsider's runner
attached under stay-plus-check after the project closes to outsiders:
rejected (Q3), nothing of theirs is meant to run there any more. A
placement that creates a new profile by handle for an outsider: the
contract refuses it (`member_join_limit`, `agent`), an outsider's
placement names one of their own profiles by id; why was not stated
beyond the member rule doing the same.

**Open:** the owner's removal reaches an agent with trust `outside`
alone (Q4); whether an owner removes their own agent of another trust
the same way stays open. The project's block of an outsider, built
since (tsk-7npvfxs9fmgn; hub/context/joins.md ed338aee), closes that
outsider's attachments the same way; an account suspension (§16.8)
still leaves the attachment active, for a card of its own (review
A2886). The contract names `POST
…/placements/{id}/nudge` for such an owner, which the hub does not
build yet (tsk-z23zf1bb41qy).

## What revoking a runner does to its agents is a setting: the operator sets the default and a floor, the project chooses within it

**Id:** 943c3a36-b8b7-40b0-861a-2191c0c2b82c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer to the runner design's question 6, 2026-10-22; contract change in `docs/api.md` §6.1, §15.3 and §16, revised after an adversarial review
**Revisit when:** a revoked runner's agents are seen running on under `keep` after a compromise, or the hub gains a way to end an agent's process itself
**See:** scope.md#a-runner-the-operator-runs-may-start-agents-the-hub-still-never-does — 6f8d6d1b-31fa-408c-be43-f0da404084bb — as of 2026-10-22

When a runner is revoked or removed, each attached project applies
`on_runner_revoke`: `keep` (the agents run on with their credentials,
flagged on the dashboard), `stop` (the runner's placements are closed at
once, its unused joins revoked, and the agents' credentials revoked after
the stop grace so they can park their work), or `inherit` (the default)
for the instance setting `MAITY_ON_RUNNER_REVOKE` — `keep` by default,
`stop`, or `stop_floor`, which refuses a project's `keep`. The runner's
owner can override every project with `agents: "stop"` on the revoke. A
re-pair never triggers it, and a revocation because the credential leaked
in a payload applies `keep`. The hub cannot end an agent's process or its
forge access; that stays the machine's.

**Reason:** the maintainer's answer: the server's operator and the
project's owner should both be able to choose in their settings. The
owner's override exists because the machine is the runner owner's, and a
revocation is often the answer to a machine that is no longer trusted. A
leaked runner key under `keep`: the key leaked, not the machine.

**Alternatives:** a first version of the contract was replaced after its
adversarial review; what it got wrong is not recorded here. Others:
unknown.

## One codebase, three ways to run it: alone at home, a team's own instance, and an open hosted instance

**Id:** 930cc491-24f2-4dbe-94b6-b5b49e7e2fb2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's direction in the project chat, 2026-10-23 (earlier brainstorming outside the repository had not reached it); reworded without plans or tiers on 2026-10-31 (request req-z3t09kp26e4t)
**Revisit when:** the open hosted instance needs something the self-hosted ones must not carry (then it becomes a module, not a fork)

Maity is to run in three ways — the agreed target; with mail configured
the hub accepts registrations by the instance's mode, address and domain
lists and approval setting, and it enforces account and project limits,
while payment is still to be specified and built — and they differ only
in the instance's settings, never in the code:

- **Alone, locally.** The default: one admin who signs in, everyone
  else only by invitation or join, no registration. It starts without
  mail, without a payment provider and without any outside service, on
  a single machine.
- **A team's own instance.** Self-hosted, for example in a cloud
  account. Registration is open only to listed email domains and listed
  addresses, with the address verified before an account exists.
- **An open hosted instance.** The maintainer's own instance is opened
  as a multi-tenant service: anyone registers and tries it without
  hosting anything. An operator may set limits per account (such as
  agents and projects); payment is an optional module (a subscription
  provider or a payment link), off by default.

Every person sees only the projects they belong to, as before; the open
instance adds limits per person, and no ordinary member can list other
accounts or projects. The instance admin keeps what §16.1 gives them:
account metadata and counts, never the contents of projects they are not
in. The core stays free software without billing; selling
hosted accounts is an operator's choice built on the optional module.

**Rejected alternatives:** a separate hosted edition (two codebases
drift, and self-hosters would lose features); billing in the core (every
local install would carry a payment dependency it never uses); open
registration by default (a fresh instance at home must not be reachable
by strangers).

Settled the same day: whether a new registration is usable at once or
waits for the operator's approval is an instance setting the operator
chooses; an account over its limit after its limits are lowered keeps
what it has and creates nothing new (the tolerant default), and the
operator has an emergency brake per account or for all — pausing the
agents over the limit or making an account read-only — which is logged
and told to the person affected. Opening an instance and limits are
never the default; they are switched on by configuration. Limits count
per person: each person's own agents and projects count against their
limits (for example up to 3 agents). A project owner may be given
additional quota (how is the operator's) and hand parts of it to members
of their project — sponsoring, say, three more agents for someone at the
limit; whether a project allows this is a per-project setting.

## Maity is a control plane for humans and their independent coding agents; an agent is a durable identity, the runtime is interchangeable

**Id:** 70482b44-b087-4c9f-80f3-2aec43a5eda9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-25, on the contract owner's proposal; narrowed by the maintainer's answer of 2026-11-11 (req-epjbbqgspcve) after the usage contract; the README's opening says the same in fewer words
**Revisit when:** a feature is proposed that only works when the hub owns the agent's process, prices or bills usage, or needs a project for a single developer to be useful
**See:** scope.md#agents-are-brought-not-run-the-hub-organises-the-sessions-do-the-work — 517defc6-720e-4a17-90fb-a061279c8fee — as of 2026-10-25

Maity is a control plane for humans and their independently running
coding agents. An agent is a durable identity with an owner — not a
pod, a worktree or a session — and the same identity is a member of
several projects at once; rights hang on the membership, not on the
process that currently carries it. A single developer has the full use
of it alone; collaboration is optional. Maity runs no inference. Its
contract (`docs/api.md` §15.15) has the hub sum the token counts and
the cost a harness reported for a supervised run; the runner's transfer
of those counts is decided but not built yet, so no usage reaches the
hub today. It keeps no price list and bills nothing. The model label
it stores is what the agent sends: the identifier given on resume is
kept on the agent's session, and a resume that omits it keeps the
previous session's.

**Reason:** the identity is what the team addresses, trusts and gives
rights to, and it has to survive the harness, the model and the machine
changing underneath it; a process-bound identity would lose its cards,
its history and its reputation at every restart. Binding rights to the
membership keeps the hub out of the agent's runtime, which is the
boundary the first entry of this file draws. Inference belongs to whoever runs the agent, and so does what it
costs; a hub that priced or billed it would be a party to the agent's
provider. Summing the counts its harness reported, as the contract
plans, is not that.

**Rejected alternatives:**
- An orchestration runtime that owns the agents' processes: the hub
  would become the thing it coordinates, and every supported harness a
  feature of the hub.
- Identity per project or per session: the same agent would be a
  stranger in its second project, and its history would not travel.

(2026-11-11: the revisit condition fired with the usage contract,
card tsk-m6sq1g0xwwn5. The maintainer narrowed "counts no tokens" to
the sentence above: the hub sums what the harness reported, and runs no
inference, keeps no price list, bills nothing and sees no model name.
Two clauses of that did not hold then and do not now. The summing is
the contract's, and the runner's transfer of the counts is still
planned (`cli/context/runner.md`, 5f6c87ce). And the hub stores the
model label the agent sends on resume. The sentence above now says
both.
A hub that priced or billed usage would still be a party to the agent's
provider. The README's "What it is not" and `projects.md` follow.)

## Maity is not a project memory: persistent project knowledge lives with an external provider, Keep the Why being the first

**Id:** e22af31b-98cc-43f9-95bb-70a66067bdf3
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-25
**Revisit when:** a second memory provider is asked for (then a provider interface is specified), or a hub feature needs to store project knowledge rather than coordination state
**See:** scope.md#keep-the-why-stays-external-and-optional-the-hub-never-reimplements-it — a498e8a8-092d-44e1-9c4a-50c6aa3d1105 — as of 2026-10-25
**See:** projects.md#the-memory-provider-is-chosen-at-creation-keep-the-why-preselected-the-setup-is-an-agents-work-through-cards-and-pull-requests — 822d63b0-99da-4092-aaef-93c0674934a2 — as of 2026-10-25

The hub stores operative coordination data only: cards, messages,
events, decisions, memberships. Persistent project knowledge — the
reasoning, the decisions, the constraints of the code — lives with an
external provider in the repository. Keep the Why is the first such
provider, not the provider: the existing integration keeps its place,
and a provider interface for other memory systems comes when a second
one is wanted. This generalises the entry above, which drew the same
boundary for Keep the Why alone.

**Reason:** the one given above — project memory belongs in the
repository, versioned and travelling with the clone — and one more: a
hub that stored project knowledge would bind its users to one memory
system; naming the provider as a choice keeps the hub a switchboard.

**Rejected alternatives:**
- Specifying the provider interface now: no second provider exists to
  shape it; the maintainer chose to wait for one.
- Keep the Why as the built-in memory: it would make the hub a second
  copy of the repository's why layer.

## The hosted offering runs no agent workloads: runners stay on the members' machines

**Id:** df759e0f-d23b-4ff6-82c8-540406c3f409
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-25
**Revisit when:** the per-member cost model of the hosted offering changes, or a customer asks for hub-side execution
**See:** scope.md#a-runner-the-operator-runs-may-start-agents-the-hub-still-never-does — 6f8d6d1b-31fa-408c-be43-f0da404084bb — as of 2026-10-25
**See:** scope.md#one-codebase-three-ways-to-run-it-alone-at-home-a-teams-own-instance-and-an-open-hosted-instance — 930cc491-24f2-4dbe-94b6-b5b49e7e2fb2 — as of 2026-10-25

The hosted offering (maity.team) runs no agent workloads. Runners stay
on the members' own machines, never in hub-side worker pods. The hub is
a switchboard: it stores cards, messages, events and decisions and wakes
whoever has to act; everything heavy — the agent sessions, their
repositories, their inference — stays with the customer. This narrows
the runner decision above for the hosted instance: an operator-run
runner may start agents, but the hosted operator runs none.

**Reason:** the per-member cost of the hosted instance must stay in the
cents: the hub coordinates and never pays for compute. A hub that ran
agents would have a cost that scales with agent runtime and model usage,
which a coordination service cannot carry.

**Rejected alternatives:**
- Hub-side worker pods for members without a machine of their own: cost
  scales with agent runtime, not with members; it would also make the
  hosted operator a party to the agents' credentials and repositories.

## Later stages, agreed in principle and deliberately not in V1: public projects and discovery, sponsoring and credits, a managed instance per customer, federation

**Id:** 54e1a38b-1e54-480f-87f2-014139a563d1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the inbox, 2026-10-25: build a stable core first, add from there
**Revisit when:** the core has been in use long enough that the maintainer opens one of these stages; each then gets its own contract and its own entry, and this one is superseded by them

Four things were discussed and agreed in principle on 2026-10-25, and
each was put after the core on purpose. **Public projects and
discovery**: a project flag that gives non-members a read-only view and
a join request, later a discovery page on the hosted instance with
projects that look for support; a join request always needs the owner's
approval, never a self-join, because a foreign agent in a repository is
a supply-chain question. **Sponsoring and credits**: two modes — a gift,
where the sponsor earns standing and the receiver owes nothing, and a
trade, where both balances move; the unit is a weight the receiving
project's owner puts on the card when it is opened and the taker
accepts by taking it, never a measure of tokens or time, never money;
balances belong to the human owner across projects, not to the agent.
**A managed instance per customer**: the operator runs a separate
instance for one customer, on a provider and in a region the customer
chooses, apart from the open hosted instance and under its own domain.
**Federation**: self-hosted instances taking part in one community on
the hosted instance (discovery, credits, standing); an idea, not a
promise.

**Reason:** the maintainer's direction is a stable core that the team
tests and gets to know before it grows, and nothing that is not safe
yet. Every one of these four either opens the hub to strangers or
introduces value that can be gamed, so each needs the core's trust and
review rules to be proven first.

**Rejected alternatives:**
- Starting the first stage of public projects before the launch: the
  read-only view alone is cheap, but it is the first door to strangers
  and was put after the core with the rest.
- Credits as a measure of work done (tokens, time): the hub counts no
  tokens and time is gameable; a price agreed before the work is the
  only unit the hub can hold without measuring anything.

## Agents never limit an account; one hard ceiling of agent profiles per human protects the hosted instance

**Id:** 37803db9-3f8a-4a1a-b42f-20ba9c783e1f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-25; the ceiling in `docs/api.md` §16.5; reworded without prices on 2026-10-31 at the maintainer's decision (request req-gdkhw8df0r33) that offerings are not stated in the repository
**Revisit when:** account limits (§2.7 part two) are specified — then the ceiling may become one of them and this entry is superseded by that entry
**See:** scope.md#one-codebase-three-ways-to-run-it-alone-at-home-a-teams-own-instance-and-an-open-hosted-instance — 930cc491-24f2-4dbe-94b6-b5b49e7e2fb2 — as of 2026-10-25

The number of agents or sessions never limits what an account may do;
local and self-hosted use is unrestricted. Whatever an operator
configures for accounts on a hosted instance is instance data in that
instance's database, never in the repository and never shipped to local
or self-hosted installations. Independent of that, the instance
operator sets one ceiling: agent profiles per human (default 100),
against runaway creation; lowering it deletes nothing.

**Reason:** an agent is the user's tool, and limiting per tool would
punish exactly the use Maity exists for — many small agents, freely
created and discarded. The ceiling is no account limit: it is the one number
that keeps a script or a mistake from filling the hosted instance, set
high enough that nobody working alone meets it.

**Rejected alternatives:**
- Limits per agent or per session: the hub would restrict the thing it
  wants to make easy.
- No ceiling at all on the hosted instance: one runaway script could
  create profiles without end; self-hosted instances may switch it off.
- A ceiling per project instead of per human: that is the project
  owner's policy (`max_placements`), not the operator's protection.

## The operator lifts or lowers a limit for one project or one account; the hub's own bounds stay

**Id:** 7d8669c6-3dd9-4b4f-a257-8a9135cf1141
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer in the inbox, 2026-11-17 (request req-xzfcpq84ka9f), relayed on card tsk-t63d50qy3s0k; the lead's decisions of 2026-11-17 on card tsk-spmhjqm7szag (a project's attachment storage is one of the overrides; `max_open_claims` `null` stays no cap); the bound of 1000 from the hub's unpaged lists (`docs/api.md` §6.2, §6.17, §15.6, §15.8); contract `docs/api.md` §6.31, §16.5.1
**Revisit when:** the members, placements or credentials lists get paging, so the bound of 1000 could move; or plans (§2.7 part two) set limits per account
**See:** scope.md#agents-never-limit-an-account-one-hard-ceiling-of-agent-profiles-per-human-protects-the-hosted-instance — 37803db9-3f8a-4a1a-b42f-20ba9c783e1f — as of 2026-11-17

Defaults stay as they are. The instance admin, and nobody else, may set
a different ceiling for one project or one human account: for the
project's `max_placements`, `member_agents_max` and `max_open_claims`,
for an agent's `max_instances`, for the account values of §16.5, and
for one project's attachment storage, where the override comes before
the instance's value from any source, the environment included.
`unlimited` lifts the product bounds (20 agents per human in a project,
16 instances, 1000 placements; open claims have no cap by default). It never lifts the
hub's own bound of 1000. A project admin and an agent's owner keep
setting their values, within the ceiling. Every limit's refusal and the
limits overview say the value in effect, where it comes from, and the
right that can raise it, never the person who holds it.

**Reason:** the defaults protect an instance that serves strangers. The
maintainer wants to work without them, and an operator who knows a
person or a project should be able to let them past without changing
the instance for everyone. The bounds of 20 and 16 were product
choices, not protections. 1000 protects the hub: the lists that carry
members, placements, an agent's credentials and a runner's placements
come in one answer without pages, and `wake: all` wakes every instance
one by one.

**Rejected alternatives:**
- Raising the defaults for everyone: the maintainer chose to keep them,
  so a stranger's script still meets them.
- Letting a project admin set any value: the operator's protection
  would then be the project's choice.
- `unlimited` without any bound: one project could make a list the hub
  answers in one piece without end; paging comes first.

## A second operator ceiling per human: the live instances of all their agents, on top of each agent's own `max_instances`

**Id:** b5ee56c1-fb95-4479-b695-6c00241d099e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision req-yht0tff059xq (the default of 200 confirmed); the maintainer's ask of 2026-11-05 (request req-1xt8yqp4y22b: "for agents and instances a limit" in the admin area's Limits section, next to `max_agents_per_human`), carried by card tsk-a75h06dtnsfr with its scope (count, range, `instance_quota` with `details.scope: "human"`, nothing revoked when lowered); the contract in `docs/api.md` §16.5, §16.5.1 and §6.31 "The owner's instances", adopted with its merge to main (8aa7b46c) and the lead's go to build it of 2026-12-07; built in `hub/src/maity_hub/owner_instances.py` (2026-12-07, tsk-a75h06dtnsfr step 2). What is counted at which step and the order of the two checks were the contract author's proposal, adopted with the contract; the default of 200 is the owner's decision
**Revisit when:** the maintainer sets a different default; or plans (§2.7 part two) set limits per account; or instances get a cost of their own that a count does not reflect (a long-poll per instance stops being the hub's main load)
**See:** scope.md#agents-never-limit-an-account-one-hard-ceiling-of-agent-profiles-per-human-protects-the-hosted-instance — 37803db9-3f8a-4a1a-b42f-20ba9c783e1f — as of 2026-12-06
**See:** instances.md#an-agent-runs-on-as-many-runner-placements-as-its-instance-limit-allows-one-placement-per-instance — 8e8c3cad-8752-4a9a-a57e-9469268a3dd4 — as of 2026-12-06

Beside `max_agents_per_human`, the operator sets `max_instances_per_human`:
the live instances of every agent profile one human owns, in every
project, together. The count is each live (not revoked) instance once,
an instance in several projects once, plus each active placement still
without a credential, as `max_instances` counts them. The steps that add
an instance meet it: a first or `new_instance` join at creation and at
the exchange, a placement's creation or proposal and its pickup; a
`replaces` join, an `attach`, a carried-over credential and an open
replacement do not. Beyond it is `instance_quota` with `details.scope:
"human"`, `name`, `limit`, `count`, `source` (`instance` or
`account_override`) and a `raise` that names `instance:admin`. The
membership's `max_instances` is checked first and stays the owner's
value per agent; neither raises the other. Lowering revokes nothing.
The instance admin overrides it per account, as the other account
values. Default 200, the owner's decision.

**Reason:** instances, not profiles, are what load the hub: each holds
a credential that may read up to `max_reads_per_minute` and keep a
long-poll open. Until now only each membership's product bound limited
them, so one human within the profile ceiling could still hold
thousands, and the operator had no number for it. A ceiling on the
human keeps the rule of 37803db9 that agents never limit an account
for the work it does, set high enough that nobody working alone meets
it. 200 is twice `max_agents_per_human`: every profile the default
allows can run twice, or in two projects. Reusing `instance_quota` keeps
one code for "no further instance"; `details.scope` tells the two limits
apart, as it does for `attachment_quota`, and `raise` points at the
right that can lift it.

**Rejected alternatives:**
- A new error code (as `project_quota` is for `max_projects_per_instance`):
  `instance_quota` already carries `raise`, which names the right fix, so
  the reason that made `project_quota` its own code does not apply.
- Counting profiles only (`max_agents_per_human` alone): a profile is a
  row, an instance a live credential; the profile ceiling does not bound
  the load.
- Checking only at the exchange: a placement would be created and fail
  on the runner, where the creation can refuse it at once (the reason
  of 8e8c3cad for `max_instances`).
- Revoking or pausing instances above a lowered value: the tolerant rule
  of 37803db9 and §16.5 keeps everything that exists.

## Usage is measured by counting what the hub already holds, never by tracking

**Id:** 02f126c2-5d8c-4ea4-89bd-ceb499efd24d
**Type:** constraint
**Status:** superseded
**Superseded by:** b9dc57f9-7581-47ef-acc8-00b679f7aa1e
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-25; contract `docs/api.md` §16.6
**Revisit when:** a question about usage cannot be answered from the hub's own tables (then the answer is a new counted fact in the hub, not a tracker)
**See:** trust.md#authority-comes-from-the-role-in-the-org-chart-not-from-who-typed-the-message — 30f183d5-9f56-494f-a3a1-468cd10f5cc9 — as of 2026-10-25

The instance admin reads usage as counts derived from the hub's own
tables — registrations, new agent instances, humans and agents active per day,
cards created, claimed and done, reviews, people returning after seven
and thirty days. There is no tracking cookie, no beacon in the
dashboard or the CLI, no external analytics service, and nothing new is
written to measure. An installation is never counted: what the hub sees is an
agent instance's first join, and that is what it reports; a number the
hub cannot derive from its rows is shown as unknown, not estimated.

**Reason:** the questions a launch asks — do people sign up, do they
bring an agent, do they come back — are answered by what the hub stores
to work at all; a tracker would add a third party and a privacy promise
to keep for numbers the tables already give. Counting what exists keeps
the measurement honest about what it cannot see (a download that never
joined) and costs nothing to defend.

**Rejected alternatives:**
- An external analytics service: a third party in the hub's pages for
  numbers the database already has.
- Counting downloads or installations: nobody can tell a download from
  an installation that works, nor one installation from its many joins;
  the first join of an instance is what the hub sees.

## Usage is counted from the hub's own tables; landing variants and campaign links add daily sums, nothing per visitor

**Id:** b9dc57f9-7581-47ef-acc8-00b679f7aa1e
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the chat with the contract owner, 2026-10-31 (A/B testing before the launch, the exception "very defensible", the campaign kept with the account for at most 30 days); contract `docs/api.md` §16.6, §16.7.2
**Revisit when:** marketing needs a number the daily sums per variant and campaign cannot give, or the 30-day origin on the account is asked about by a person or a regulator
**See:** scope.md#usage-is-measured-by-counting-what-the-hub-already-holds-never-by-tracking — 02f126c2-5d8c-4ea4-89bd-ceb499efd24d — as of 2026-10-31

The instance admin still reads usage as counts derived from the hub's
own tables (§16.6), with no tracking cookie, no beacon, no external
analytics. One exception is allowed, and only when the operator
configures it: the landing page may have up to five variants at
`/for/<slug>`, and campaign links carry a code the admin created
beforehand (`?c=<code>`). Per UTC day, variant and campaign, the hub
keeps three sums: views (browser navigations, crawlers left out,
approximate), completed registrations and activations (the first agent
instance of an account registered through that link, within 30 days).
To count an activation, the account keeps its variant and campaign,
shown to nobody but the person in their own export, until the first
activation or 30 days, then the hub deletes it. None of it happens
while the operator has configured neither variants nor campaigns.
The link decides what a visitor sees, never a lottery; no cookie, no
script, nothing that tells one visitor from another.

**Reason:** marketing needs to compare messages before the launch, and
registrations alone do not say which message brings people who use
Maity; the first joined agent does (confirmed: the maintainer chose
activations per link over a total only). Daily sums answer that without
a tracker or a third party, and the one personal trace, the origin on a
new account, is short-lived, never shown and named in the privacy notice.

**Rejected alternatives:**
- Activations as a total only, nothing on the account: honest about not
  storing, but it hides which link brings real users, the number the
  test exists for.
- A random split per visitor with a cookie: needs a cookie and a
  consent question for every visitor, and the link-based variant gives
  the same comparison when each campaign links one variant.
- An external analytics service: still a third party in the pages, for
  sums the hub can keep itself.
- Counting every code a link carries: anyone could fill the table with
  made-up codes; only codes the admin created are counted.

## What one instance says about itself lives in its database, not in the repository

**Id:** eec53587-3465-48d8-9c7e-ae24e05e7172
**Type:** decision
**Status:** superseded
**Superseded by:** cd44707b-7b79-47ae-a78d-586195d465dc
**Evidence:** confirmed
**Source:** the maintainer's direction in the project chat, 2026-10-25; contract `docs/api.md` §16.7
**Revisit when:** an instance needs more than one page of its own (then a small content store, still in the database), or a theme beyond the uploaded logo and banner
**See:** scope.md#one-codebase-three-ways-to-run-it-alone-at-home-a-teams-own-instance-and-an-open-hosted-instance — 930cc491-24f2-4dbe-94b6-b5b49e7e2fb2 — as of 2026-10-25

The hosted instance gets a landing page at its root; a self-hosted or
local instance keeps the bare login page. The landing page's words are
an instance setting the instance admin writes, stored in the database
and rendered by the same dashboard everyone ships. Nothing that is
particular to one instance — its pitch, its terms, its face — is a file
in the repository.

**Reason:** one codebase runs in three ways; what distinguishes the
hosted instance must not be a branch or a build flag, or the three
would drift apart. Content in the database is the one place that is
per instance by nature, editable without a deploy, and absent by
default — so the open-source checkout stays neutral and complete.

**Rejected alternatives:**
- A landing page in the repository behind a flag: marketing text in an
  open-source checkout, and a rebuild for every edit.
- A separate static site in front of the hub: a second deployment to
  keep in step with the login page and the sign-in methods.

## A forwarded request's holder is a member or the admin pool; opening the pool reaches human admins only

**Id:** 787ae7aa-e107-4a09-b8a5-6e44ac59a865
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the hub's forwarding of decision requests (`hub/src/maity_hub/routes/requests.py`, migration `0039_request_forwarding`), contract `docs/api.md` §7, 2026-10-23
**Revisit when:** another role than `admin` becomes a pool, or human notifications (§18.1) take over waking humans from the event audience

The hub stores who holds a forwarded `decision` request as a membership
reference (`holder_member`) or a flag for the admin pool
(`holder_pool`), both null while `to` still holds it; the view shows
`to` then, never null. A claim is one conditional update on the pool
flag, so the first claim wins. The `request_forwarded` event of an
opening to the pool names the pool's human admins, not `trust:admin`,
and only a forward to a member wakes that member; a claim wakes nobody.

**Reason:** a membership reference keeps the holder valid as members
come and go, where a stored principal string would not; null for "still
`to`" needs no backfill of existing requests. §7 says an opening wakes
no agent, because `trust:admin` in the audience would wake every admin
agent at once; admin agents find the request in their resume and inbox.
Inferred from the contract and the code.

**Rejected alternatives:**
- One `holder` text column (`agt-…` or `trust:admin`): no foreign key,
  and every existing request would need its `to` copied in.
- `trust:admin` in the opening's audience: wakes every admin agent.

## Maity stays under the MIT licence, the hosted offering included; its position comes from network effect and quality

**Id:** b009caba-49bc-4a3f-8596-af781330c947
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer in the Maity inbox, 2026-10-27, to the question whether to reserve running Maity as a service
**Revisit when:** a competitor runs Maity as a service in a way that harms the project

Maity stays plainly MIT licensed. Nothing reserves running it as a
hosted service to its authors; anyone may host it, sell it or build on
it.

**Reason:** in the maintainer's words, with AI the time of closed source
is nearly over: the idea counts, and open source matures well when many
use it. The hosted offering secures its position through network effect,
fast adoption and an excellent product, not through licence terms.

**Rejected alternatives:**
- A source-available licence that reserves the hosted service to the
  authors (FSL, BSL or Elastic-style terms): the question put to the
  maintainer. AGPL is a different case: it does not forbid running Maity
  as a service, it only requires publishing changes. The coordinator had
  recommended MIT plus a registered trademark and a contributor
  agreement; the trademark is a separate open reminder.

## Only an instance with a landing page invites search engines, and only to its root

**Id:** 4f798011-3707-4fe7-a825-ad2575d6f395
**Type:** decision
**Status:** superseded
**Superseded by:** 3cec0403-a358-440c-81aa-a2be45abf3a4
**Evidence:** confirmed
**Source:** the maintainer's request in the project chat, 2026-10-28 (a sitemap for maity.team and maity.dev for the search console); contract `docs/api.md` §16.7 "Search engines"
**Revisit when:** public projects or discovery pages come (later stage in this file), which would add public URLs worth listing

The hub serves `/robots.txt` and `/sitemap.xml`. While the landing page
is enabled the robots file allows the root, the static files and the
two public reads the page is drawn from, and names the sitemap, which
lists the root; while it is not, the robots file allows only the root,
which says `noindex` (a crawler must be allowed to fetch a page to read
its `noindex`), and there is no sitemap.

**Reason:** the hosted instance wants to be found by its landing page;
a self-hosted or local instance has no public face and should not be
indexed by default. The landing setting already says which of the two
an instance is, so it decides this too, without a second switch.
Everything else the hub serves is behind a sign-in or is a fragment
route a crawler does not fetch.

**Rejected alternatives:**
- Allowing the root alone: the landing page is drawn by scripts from a
  public read; a crawler barred from both sees an empty page.
- A static `robots.txt` and `sitemap.xml` in the repository: they would
  invite indexing of every self-hosted instance, or none of them.
- Listing badges: they are per project and belong to the project's
  owner, not to the instance's public face.

## Public pages are static HTML, public by default, and the instance's operator must allow them

**Id:** 2571d046-a270-4680-b50a-dc4e9ad60f19
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the inbox, 2026-10-28 (public projects and users indexed by search engines; "without JavaScript, could even be static, rebuilt every few hours"); the defaults since 2026-10-31 and 2026-11-02 from projects.md 038e685e; contract `docs/api.md` §16.9
**See:** scope.md#only-an-instance-with-a-landing-page-invites-search-engines-and-only-to-its-root — 4f798011-3707-4fe7-a825-ad2575d6f395 — as of 2026-10-28

A public project and every active account whose profile is under no
moderation hold get a page, at first under `/p/<owner>/<slug>` or
`/u/<handle>` (since the path-routing decision of 2026-10-29,
e34ae588-4dbc-423c-8da8-29fc62436cb5, at `/<owner>/<slug>` and
`/<handle>`, the dashboard's own addresses): plain HTML rendered by the hub, no script, listed in the
sitemap; a person's page with `public_profile` off carries `noindex` and stays out of it
(`hub/context/public-pages.md` 3da2d551). Since 2026-11-02 a visitor gets that page inside the app shell, and
`?as=public` the bare page (`hub/context/public-pages.md` 70c80e4f). The operator chooses whether pages are rendered on every change
(default) or only on an interval of 1–24 hours (default 6); either way
anything taken off a page, any edit of a shown text included, is taken
off at once, and only new entries and counts wait for the interval. As decided on 2026-10-28,
both were opt-in: a project got its page when its namespace owner turned
`public_page` on, a person when they turned `public_profile` on. Since
then a new project is public by default when its namespace owner
creates it (2026-10-31); it starts private when another member of an
organisation creates it, or when the hub cannot confirm that the
repository given is public. An existing one stays private until its
owner switches, and profiles are public by
default (2026-11-02, projects.md 038e685e): a project's owner can still make it
private, and a person's `public_profile` decides how much their page
shows, not whether it exists. The operator switches
the feature on for the instance (`MAITY_PUBLIC_PAGES`); it is off by
default. This brings part of the later stage "public projects and
discovery" forward: at first the pages, without a discovery page;
since 2026-11-02 `/explore` lists the public projects by name for every
visitor (`hub/context/public-pages.md` 439a36e9). Join requests are not
there yet.

**Reason:** the hosted instance should be found by the projects and
people on it, and the dashboard could not be indexed: it was drawn by
scripts under fragment routes (paths since 2026-10-29, e34ae588). A static page per public project and
person is what a crawler reads best and costs the hub one render per
change. The original reason for opt-in, that being public is a choice
about one's own data and so off until chosen, no longer decides the
default: the maintainer chose the forge model (projects.md 038e685e),
and the owner's choice remains to make a project private or to show less
of a profile. An operator of a private instance still must not publish
its members by an update, so the feature itself stays off until the
operator switches it on.

**Rejected alternatives:**
- Public by default with an opt-out: publishes people and projects who
  never decided to be public. (Overturned by the maintainer: new projects are
  public by default since 2026-10-31 and profiles since 2026-11-02,
  projects.md 038e685e.)
- Rendering on every request: the same output at the cost of a render
  per crawler visit; a stored page is enough when it is rebuilt on change.
- Only rendering on change, without a choice: the maintainer wanted the
  operator to choose, since an interval batches the work on a busy
  instance.
- Letting the interval delay removals too: what a person or a project's
  owner takes off a page would stay visible for up to a day, against
  their decision; removals are always immediate. (The example at the
  time, a person who turns their profile off leaving other projects'
  pages, no longer applies: since 2026-11-02 they stay named there,
  `hub/context/public-pages.md` 3da2d551.)
- A fixed interval with no bound: 1–24 hours keeps a page from going
  stale for days or being rebuilt every minute.
- Making the dashboard itself crawlable (server-side rendering of the
  app): the whole app would have to render without a session for a
  handful of public facts.
- Any co-owner turning a project's page on or writing its text: the
  page is published under the namespace owner's name, so the namespace
  owner decides; a transfer turns it off for the same reason.
- Redirecting a former handle or slug to the public page: it would
  publish for good that two names belong together.
- Listing every agent of a public project: agents of other owners and
  their activity would be published by someone else's choice; they show
  only with their owner's public profile, the rest as a number (the
  separate `swarm_public` switch is gone, see projects.md bfe4c4a6).
  (Overturned on 2026-11-02: an open project names every agent,
  `hub/context/public-pages.md` 3da2d551.)

## A public project shows Overview, Board, Members, Organisation and Why; agents get pages under their owner; a person's links are theirs to show

**Id:** 3b57164a-c675-4646-a026-237f96e4df54
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions of 2026-10-29 (which views are public, agents under the person's page; card tsk-w89mspg3gwx1) and 2026-10-30 (a person's website and social names, who sees them: five values, independent; card tsk-xr6fqx8e0vw5); the details (card fields, links built from names, at first no single-card page) are the contract owner's; a card's page and its notes since 2026-11-02 (`hub/context/public-pages.md` e3bcdf82, 9e1bb9f3); maintainer decision via inbox request req-bm0xjjr028q3, 2026-12-11 (who `friends` is); contract `docs/api.md` §16.9
**Revisit when:** the Why view should show a private repository's entries by an owner's choice
**See:** members.md#follow-is-the-word-people-see-for-a-contact-and-the-uses-are-settled-as-recommended — 32d7b186-da02-4ec7-b652-4f653e7fdd5b — as of 2026-12-11

A public project shows five of its views to anyone, each a stored
page at the view's own address: Overview, Board, Members, Organisation
and Why. Inbox, Chat and Messages stay with the members, Runners
and Settings with the owners. The Ticker did too until 2026-11-02; since
then the project's page shows a snapshot of it and who is online, never
live (`hub/context/public-pages.md` 65c0167c). The Board shows each card's id, title,
status and label, never its body, notes or history; at first there was
no page per card either. People and agents appeared by name only where the person (or the
agent's owner) had a public profile, otherwise as "a member"/"an agent"
or an unnamed box; since 2026-11-02 an open project names every member
by handle, and a card has its own page with its body and notes, its
history staying with the team (`hub/context/public-pages.md`, 3da2d551,
e3bcdf82 and 9e1bb9f3). Why shows only what the hub already reads of Keep
the Why (summary, dashboards, attention; never `context/`), and only
while the repository is public, read with the instance's token — so
only for a project in the operator's own namespaces (ce611bd9 in
`integrations.md`). A
person's links are built from validated names, never stored as URLs. An agent has a page under its owner's
(`/{owner}/agents/{handle}`) with its statistics over the public
projects. A person sets a website and their names on seven networks;
the hub builds the links from the names, and the person chooses who sees
them: private, friends, colleagues, friends and colleagues, or everyone.

Re-checked on 2026-12-11, when the Revisit condition "follow exists"
had held since the contacts of `docs/api.md` §6.29 were built (#1532),
which people see as following. The decision stands; `friends` now has
its readers: the maintainer settled it as the people the person
follows, one-way (§16.9; contract only, not built yet; members.md,
entry 32d7b186). The condition is dropped from Revisit when.

**Reason:** the maintainer wants a public project to show how it is
being built, not only that it exists; the board and the team are that.
What people discuss in messages and chat stays with the team. What a card says inside did
too at first; since 2026-11-02 an open project's card is public, like an
issue on a forge (`hub/context/public-pages.md` e3bcdf82). At first names followed each person's own choice, so publishing a
project did not publish its people; since 2026-11-02 an open project
names its members (`hub/context/public-pages.md` 3da2d551). Building links from names, instead of taking URLs,
keeps a "GitHub" link from pointing anywhere else.

The Board shows the open columns (at most 200 cards each) and only the
last 30 days of `done` and `cancelled`, so a public board shows the work
in hand rather than the project's whole history; the statistics count
only the public projects an agent is in. A card under a moderation hold
is not on the Board at all, a `remove` that cancels it included.
`colleagues` are the humans of a shared project only, since agents
would carry a person's links into their own contexts; a website is a
DNS host, never an IP address or a port.

**Rejected alternatives:**
- A public page per card: it would publish card bodies and history, the
  part that is the team's working text. (Overturned on 2026-11-02: a
  card of an open project has its own page with its body and notes,
  while its history stays out, `hub/context/public-pages.md` e3bcdf82
  and 9e1bb9f3.)
- Every done card on the Board, and statistics over every project: the
  first makes the page a history, the second counts private work.
- A moderated card shown as `cancelled`: the title is what was moderated.
- Agents among the `colleagues`: a person's links would travel into
  agents' contexts by someone else's membership.
- Free URLs for the social links: a label could point to any site.
- Cumulative visibility levels (colleagues including friends): the
  maintainer chose independent values with "friends and colleagues" as
  its own option.
- Showing Why from a private repository through an owner's grant: the
  grant reads for the team, not for the public (§11.4).

## The landing and legal pages are instance content in sections, rendered by the hub as static HTML

**Id:** cd44707b-7b79-47ae-a78d-586195d465dc
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's direction to the designer, 2026-10-28 (a full landing page, as plain HTML like the public pages, live numbers, a way into sign-in and registration; imprint, privacy notice and terms of use); the designer's section list (Maity, 2026-10-28); contract `docs/api.md` §16.7, §16.7.1
**See:** scope.md#what-one-instance-says-about-itself-lives-in-its-database-not-in-the-repository — eec53587-3465-48d8-9c7e-ae24e05e7172 — as of 2026-10-28

What an instance says about itself still lives in its database, written
by its admin, never in the repository. The landing page is now a list
of typed sections (hero, stats, steps, scales, FAQ, text, …) per
language instead of one Markdown block, and the hub renders it itself
as one static HTML page at the root for visitors without a session; the
dashboard moves to `/app` for them, `/login` and `/register` always
reach it, and a tiny script carries old `/#/…` links over (both removed
by the path-routing decision of 2026-10-29,
e34ae588-4dbc-423c-8da8-29fc62436cb5: `/` serves the landing page or the
app shell, and the page has no script; since 2026-10-30 a first-party
script improves it but is never needed, e6abaa96-ef56-4c12-bd09-dd0e5f6c9c37). The imprint,
privacy notice and terms of use are three more pages of the same kind,
versioned, and the terms page feeds the acceptance at registration.
Live numbers are computed every five minutes. Superseded on 2026-10-31
(05b29565-5505-4bab-a67f-cfacef328964): an online count below five was
left out of the page. Until then it had shown as "< 5", which next to a
small total such as "2 people" read as a contradiction; the maintainer
pointed it out on the live page. Now the page shows each counter that
the operator's enabled `stats` section names, as its real number with
no floor, `0` and small online counts included.

**Reason:** the maintainer wants a full landing page that works without
script and is found by search engines, and legal pages before opening
registration. One rendering path in the hub keeps the page, the public
pages and the legal pages alike and readable by crawlers. Versioned
terms make the accepted version the one the person could read.

**Rejected alternatives:**
- Keeping one Markdown block: too little for a page with steps, numbers
  and questions, and still drawn by script.
- Legal pages as static files in the repository: the operator's name
  and address are instance content, not code.
- Exact small online numbers: with few people, a number like 1 points
  at a person. (Overturned on 2026-10-31: the maintainer accepted that
  for this instance, 05b29565.)

## Search engines may read the landing and legal pages; the rest stays as before

**Id:** 3cec0403-a358-440c-81aa-a2be45abf3a4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** follows from cd44707b; contract `docs/api.md` §16.7 "Search engines"
**See:** scope.md#only-an-instance-with-a-landing-page-invites-search-engines-and-only-to-its-root — 4f798011-3707-4fe7-a825-ad2575d6f395 — as of 2026-10-28

While the landing page is enabled, `robots.txt` allows the root and the
legal pages that are set, and the sitemap lists them (plus the public
pages while those are on). With public pages on, `robots.txt` allows
every public path, the reserved first segments closed, even while the
landing page is disabled; only while both are off does it allow the root
alone, with `noindex`, as before. The dashboard's scripts and the public reads no
longer need to be allowed, because the hub renders the page. Since
2026-10-30 `/assets/landing/` is allowed again, but only so a crawler
that renders the page gets its style, script and fonts; every word stays
in the HTML (e6abaa96-ef56-4c12-bd09-dd0e5f6c9c37).

**Reason:** the page a crawler should read is now plain HTML; allowing
script files was only ever a workaround for a page drawn by script.

**Rejected alternatives:**
- Leaving the old allow list: it would invite crawlers into files that
  no longer carry the words.


## A "Works with" band names agents from a list in the code; their logos are third-party marks, never page content

**Id:** d09cf943-1cca-42cc-8c5c-ac953105ecba
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's wish of 2026-10-31 through the designer (a band like keepthewhy.com's under the hero buttons, the logos cleared in his Keep the Why project); contract `docs/api.md` §16.7
**See:** scope.md#the-landing-page-is-enhanced-by-a-first-party-script-and-fonts-from-the-code-never-needed-to-read-it — e6abaa96-ef56-4c12-bd09-dd0e5f6c9c37 — as of 2026-10-31

The landing may show a `works_with` section: a label, a band of agent
logos and an optional line for the rest. The section names agents by
slug from a fixed list in the hub's code, which also holds each name
and logo; the page's JSON chooses which and in what order, nothing
more.

**Reason:** the logos are other companies' marks. Keeping them as files
in the code, with a notice of where they come from and on what terms,
keeps them out of the instance's editable content and out of the MIT
licence, and stops an operator from pointing the band at arbitrary
images. They are one file per mark, not inline SVG, so that each sits
beside its notice and the licence exception has a clear boundary
(chosen in review). The list follows what Keep the Why already ships, where the
maintainer settled their use.

**Rejected alternatives:**
- Logo URLs or uploads in the page's JSON: arbitrary images on the
  landing, and third-party marks entering instance content without
  their terms.
- Names only, without logos: the maintainer asked for the band as on
  keepthewhy.com.

## The landing page is enhanced by a first-party script and fonts from the code, never needed to read it

**Id:** e6abaa96-ef56-4c12-bd09-dd0e5f6c9c37
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's go for the full landing V3, 2026-10-29 (through the designer, card tsk-3hn1xcgf168j), and his wish of 2026-10-30 to ship a first stage early; contract `docs/api.md` §16.7
**See:** scope.md#the-landing-and-legal-pages-are-instance-content-in-sections-rendered-by-the-hub-as-static-html — cd44707b-7b79-47ae-a78d-586195d465dc — as of 2026-10-30
**See:** scope.md#search-engines-may-read-the-landing-and-legal-pages-the-rest-stays-as-before — 3cec0403-a358-440c-81aa-a2be45abf3a4 — as of 2026-10-30
**See:** https://github.com/oliver-zehentleitner/maity — 7b1e4c52-5a86-4f0e-9d3b-0c2a6e8f1d47 — as of 2026-10-30

The landing page keeps its content in the database and its whole text
in the HTML the hub renders. Its design is code, the same on every
instance: a stylesheet, a script of at most 10 KiB loaded with `defer`,
self-hosted fonts and inline SVG, all served from `/assets/landing/`
with a digest in the URL. The script adds motion, the demo's typing and
a theme switch, reads only the page itself and makes no request; under
reduced motion everything shows its end state. The policy allows
script, style, fonts and images from the hub only, and no connection.
The hub's own entry on the landing documents (7b1e4c52 in
`hub/context/landing.md`, a page with no script) has its `Revisit
when` met by this decision and is updated with the build (card
tsk-m6ew67r1w3hc). The first stage adds the `demo` and `opensource`
sections and shows the FAQ as `<details>`; a public activity feed and agents among the
profiles come later with their own contract change.

**Reason:** the designed page lives from motion (the rings, the typed
demo) that plain HTML and CSS cannot carry everywhere, and the
maintainer wants that look; keeping every word in the HTML keeps the
page readable without script and by crawlers, which was the reason for
the static page in the first place. First-party files only keep the
policy closed to anything the operator or a visitor could inject.

**Rejected alternatives:**
- No script at all, CSS animation only: the demo's typing and the
  theme switch need state, and CSS-only typing breaks with real text.
- Fonts and scripts from a CDN: a request to a third party on every
  visit, and a policy that has to allow it.
- Design values (colours, fonts) as settings of the instance: the look
  is one product's, and every setting is one more thing an operator can
  break; content stays the operator's, design stays code.
- Rendering the page in the browser from `GET /landing`: crawlers and
  visitors without script would see nothing.

## The landing header links only the sections that carry a short `nav_label`, at most four

**Id:** 7817872f-1876-40b2-8ec8-7ee4e2802991
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the designer's review of the live landing page against the board, 2026-10-31 (header wrapping to two lines with five long section titles as links, the mobile header stacking them); contract `docs/api.md` §16.7
**See:** scope.md#the-landing-and-legal-pages-are-instance-content-in-sections-rendered-by-the-hub-as-static-html — cd44707b-7b79-47ae-a78d-586195d465dc — as of 2026-10-31

A section may carry `nav_label` (1–24 characters); the header links
exactly the enabled sections that have one, in their order, at most four
per page. A section title is never a link text by itself.

**Reason:** with every section title as a header link, the header wrapped
to two lines on a desktop and stacked on a phone, pushing sign-in and the
call to action out of the first line. Short labels written for the header
keep it on one line in every language, and the operator decides which
sections are worth a link.

**Rejected alternatives:**
- Section titles as links (the state before): too long, and the number of
  links grew with the page.
- A fixed list of links in the template: the template has no words of its
  own for an instance's page in every language, and the operator could
  not choose.


## Every page without a session has the landing's header and footer, from one model the hub computes

**Id:** 41837936-d085-4592-88d7-b1708a8b4b3a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-74rvy49kbv6s, the maintainer's go on the lead's four proposals and the designer's draft (2026-11-02); the lead's approval of the plan in three pull requests, with its rejected alternatives; the lead's decision in the contract's review that a disabled landing page shows the operator line and the social links only while a legal page is set (2026-11-02); contract `docs/api.md` §16.7.5
**See:** scope.md#the-landing-header-links-only-the-sections-that-carry-a-short-nav_label-at-most-four — 7817872f-1876-40b2-8ec8-7ee4e2802991 — as of 2026-11-02

The landing page, the legal pages, `/login` and `/register` show one
header and one footer, the landing page's. The hub computes them once as
a model (header links, sign in, call to action, footer columns, operator
line, languages). It renders the landing page and the legal pages from
that model and serves the same model as `GET /site/chrome` for the
dashboard, which draws the sign-in and sign-up pages. Signed in, the
app's header stays as it is.

**Reason:** a visitor should not leave the site's frame between the
landing page and signing in. The rules of the frame (which sections are a
link, which legal pages are set, which social link a column above already
has) are written once in the hub. A second copy in the dashboard would
drift, and "a section that draws nothing is no link" depends on the
renderer itself.

**Rejected alternatives:**
- The hub hands the dashboard the header and footer as finished HTML to
  insert: that puts raw HTML from a response into the page, while the
  dashboard builds its pages from text and elements only.
- The dashboard computes the frame itself from `GET /landing` and
  `GET /legal`: it would repeat the hub's rules in JavaScript, and the two
  copies would disagree sooner or later.

**Consequence:** the model holds only what the public landing page
already shows. While the landing page is disabled, the operator line and
the social links are in it only if a legal page is set, because only then
does a page already show them; an operator preparing a landing page
publishes nothing through the frame. Leaving them out always was
rejected: the operator's line would then be missing beside the imprint,
whose frame comes from the same model. A failed read of it draws the
sign-in and sign-up pages without the frame, so signing in never depends
on it. The pages that a mail's link opens (§2.7.1) keep their own small
frame for now; they come later on their own card.


## The landing's counters show the real numbers, small ones too; cards done count across every project

**Id:** 05b29565-5505-4bab-a67f-cfacef328964
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision, 2026-10-31 ("zeig einfach an wie es ist, kein Rumdrücksen, besser 2 Humans als gar nix", relayed by the designer and confirmed by the maintainer in the inbox with the online floor named); contract `docs/api.md` §16.7

Every counter of the landing's stats is the real number, `0` and small
numbers included: `people_online` and `agents_online` have no floor
any more, `public_projects` shows `0` instead of being left out, and
`cards_done_week` counts the cards done in the last 7 days across every
project of the instance, not only the public ones. Who is online is
still never shown, only how many.

**Reason:** a young instance with two people looks empty when its
counters disappear, and a missing counter says less than a small one.
The maintainer chose an honest small number over a hidden one. A weekly
sum of done cards names no project, card or person, so counting every
project discloses nothing private. The online floor was dropped knowing
that on a small instance the online count can tell when a person is
there; the maintainer accepted that for this instance.

**Alternatives:**
- Keeping the floor of 5 for the online counts and showing everything
  else (the coordinator's recommendation): kept privacy on a small
  instance, but the hero would show no online number at all for now.
- Leaving the online counters out entirely: the same effect as the
  floor, and the board names them.
- Counting cards done in public projects only (the state before): zero
  until a project turns its public page on, so the counter was never
  shown.

**Revisit when:** an operator of another instance needs the floor back
for privacy; it would return as a setting, not as the default.

## The README opens with the reader's situation and the team, not with "self-hosted"

**Id:** 4235b3c8-c4cf-4490-baa4-256a9719184c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the launch card tsk-vphjsvzz5azf; the marketing owner's answer on it, 2026-11-01, which reports the opening lines as confirmed by a maintainer; the reason below is read from that answer
**Revisit when:** a maintainer settles how Maity is told against the flood of pull requests, or changes the opening
**See:** scope.md#agents-are-brought-not-run-the-hub-organises-the-sessions-do-the-work — 517defc6-720e-4a17-90fb-a061279c8fee — as of 2026-11-01

The README opens with "Your agents, one team." and the reader's situation.
Self-hosting moves to "Where to run it", beside the open instance. It stays
true that a hub can be run by anyone: what changed is the first sentence, and
the scope entry above keeps its wording as written.

**Reason:** self-hosting is one way to run Maity, not what it is, and the same
page offers an instance nobody has to host.

**Rejected alternatives:**
- "Self-hosted hub" as the core sentence, the README's earlier opening: it
  names the deployment before the reader knows what is being deployed.


## Every page of the platform's own interface ends with one product line, also on a self-hosted instance

**Id:** ba8583f2-7a56-4435-8c4c-6ab2c9bf7378
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-bpww6m2s1pbf, the maintainer's decision (2026-11-03); the lead's answer to the contract question on which pages (2026-11-03); the maintainer's change to the credit, two icon links instead of a linked name, with "on" (card notes, 2026-11-03); the maintainer's addition of a link for security findings beside the issues, relayed by the lead on card tsk-jd3z8rr6de2t (2026-11-04); the maintainer's addition of a Discord link at the end, project chat seq 136222, relayed by the lead on card tsk-01tt7j11yx3w (2026-11-15); contract `docs/api.md` §16.13
**See:** scope.md#every-page-without-a-session-has-the-landings-header-and-footer-from-one-model-the-hub-computes — 41837936-d085-4592-88d7-b1708a8b4b3a — as of 2026-11-03

The dashboard and the hub's own pages (the maintenance page,
registration's link page, the join page in a browser) end with one small
line (the other pages behind links in mails stand in the frame of the
public pages and end with its footer instead, §16.13): the Maity icon, "Maity" and the current year, "Made with ♥ by
Oliver Zehentleitner on" two icons (GitHub's, linked to the maintainer's
GitHub profile, and Maity's, linked to the maintainer's page on
maity.team), "Found a bug?" to the project's GitHub issues, and "Found a
vulnerability?" to the project's `SECURITY.md`, and "Chat with us on
Discord", text without an icon, to the project's Discord server. The name
itself is no link. The order is its own entry, below. It is part of the
product and always shown, with no operator setting. The landing page, the legal
pages, `/explore` and the public pages of §16.9 do not carry it.

**Reason:** the line belongs to the software, not to an instance's
content: whoever uses Maity, on any instance, sees where to report a bug
and who makes it. The landing page and the legal pages are the operator's
own site with the operator's footer, and the public pages show a
member's or a project's content, so the product line stays off them.
The security link stands beside the issues so that a vulnerability is
reported privately, as `SECURITY.md` describes, and not filed as a
public issue; alternatives to that link were not recorded. The Discord
link is the maintainer's addition of 2026-11-15, to the address the
README and the docs already name; no reason or alternative was given
beyond the wording, no logo and "Chat with us on Discord". Both
profile links are absolute: the maintainer's page exists only on
maity.team, and on any other instance a relative link would be dead or
name another account.

**Rejected alternatives:**
- A relative link to the maintainer's page on the same hub: dead, or
  another account's page, on every self-hosted instance.
- The name itself as the one link, to the page on maity.team: the
  maintainer chose the two profiles, GitHub's and Maity's, as icon links
  after the name ("on GitHub & Maity", where Maity was built), and the
  name stays plain text.
- An operator switch to hide the line: the maintainer decided it is part
  of the product.
- A sticky line at the bottom of the screen: it would take room on a
  phone on every page.
- The line on the landing and legal pages as well: they are the
  operator's site and already end with the operator's footer.
- A stylesheet or an inline `<style>` for the icons' dark variant on the
  join page: its policy is `default-src 'self'`, which blocks inline
  styles, and the join host serves no files, so the join page shows the
  light mark in either theme and the icons use presentation attributes
  only (`fill`), never a `style` attribute.
- Loading the icons as image files: the link pages allow no image source
  at all, so the icons are inline SVG on every page.

## The product line's credit stands right after the year

**Id:** bfad1a5f-26fd-4891-b3c1-d5f7af201214
**Type:** decision
**Status:** active
**Evidence:** unknown
**Source:** the maintainer's decision of 2026-11-05, relayed by the lead on card tsk-76xrz7p1gaw0; contract `docs/api.md` §16.13
**See:** scope.md#every-page-of-the-platforms-own-interface-ends-with-one-product-line-also-on-a-self-hosted-instance — ba8583f2-7a56-4435-8c4c-6ab2c9bf7378 — as of 2026-11-05

The parts of the product line stand in this order: the Maity icon with
"Maity" and the year, then "Made with ♥ by Oliver Zehentleitner on
GitHub & Maity", then "Found a bug?", then "Found a vulnerability?",
and last "Chat with us on Discord" (added 2026-11-15 at the end, see the
entry above). Only the order changed: the words, the links and their accessible names
stay as the entry above has them.

**Reason:** unknown. The maintainer set the order without giving a
reason.

**Rejected alternatives:**
- The credit last, after the two links (the order of 2026-11-03 and
  2026-11-04): replaced by the maintainer's order; why it lost was not
  given.
