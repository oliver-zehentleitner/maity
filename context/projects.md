# Projects

## The project overview reuses the project and member reads; one new endpoint carries only the counts, recent reports and merges

**Id:** f55d74ac-1758-4318-8d81-e28dee965939
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** contract owner, 2026-10-22; the maintainer approved the overview page the same day; contract in `docs/api.md` §6.11
**Verification:** corroborated — re-checked 2026-12-09, when its earlier trigger (the ticker's merge items reaching the overview) fired: `GET …/overview` (`hub/src/maity_hub/routes/overview.py`) returns the board counts, the counts of the open requests with the oldest one's time (`oldest_open_at`), the cards' latest reports unchanged, and the ticker's merge items in a list of their own, `merges`, read through the ticker's own reader rules (`ticker.merges`) and leaving out a pull request a listed report names (`hub/tests/test_overview.py`); its answer repeats neither the project view nor the member view; §6.11 says the same. The merges went into their own list, not into `reports` as recorded here before, by the owner's ruling of that day
**Revisit when:** the overview needs data no existing read has, or `merges` and `reports` are to become one list
**See:** projects.md#the-project-overview-lists-the-tickers-merges-in-a-list-of-their-own-beside-the-card-reports — ed405f24-ddc2-4912-af87-321494f4f535 — as of 2026-12-09

The overview page reads the project (`GET /projects/{owner}/{slug}`: name,
state, repository URL, the Keep the Why export with its dashboard links,
the policy preset) and the member list as they are. It adds one
endpoint, `GET /projects/{owner}/{slug}/overview`. That endpoint holds only what
no existing read gives cheaply: card counts per status, counts of the
open requests the caller may see, the latest report of the most
recently reported cards (ten by default, a `limit` of 1 to 50), and,
since the change ticker serves merges, the newest merge items no listed
report names, under the same `limit`, in their own list. It also
answers the server's time and the board's closing cutoff it applied
(`closed_after`). The two links are not new settings. The
repository stays a human-only `project:admin` field, and the Keep the
Why dashboard URL still comes from the repository's own
`.keep-the-why`.

**Reason:** the counts would otherwise cost the browser a full paging of
every card and every open request, which the hub answers with one
grouped query each. Leaving the project and the member view out of the
new endpoint keeps a single place for their shapes and for their
visibility rules (the member view's admin-only fields above all). The
dashboard already holds both for its header.

**Rejected alternatives:**
- One aggregate with everything, project and members included. One
  call, but two places would return the member view, and both would have
  to get its admin-only fields right.
- `counts` parameters on `GET …/tasks` and `GET …/requests`. No new
  path, but two paged lists would gain a second response shape, and
  "the latest reports" would still need its own ordering.
- Paging in the browser. No contract change, but many calls on a large
  board, and the cost grows with every closed card.
- A project setting for the repository or Keep the Why link that an
  admin agent may set. §2.3 keeps `repository` for humans, and the Keep
  the Why URL has no override by an earlier decision (§6.1, §11.3).

## The project overview lists the ticker's merges in a list of their own beside the card reports

**Id:** ed405f24-ddc2-4912-af87-321494f4f535
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's ruling on 2026-12-09, answering request req-y96rvkhmqw8b; contract in `docs/api.md` §6.11
**Revisit when:** the dashboard needs reports and merges in one ordered list, or the ticker's listing form of a merge item changes
**See:** projects.md#the-project-overview-reuses-the-project-and-member-reads-one-new-endpoint-carries-only-the-counts-recent-reports-and-merges — f55d74ac-1758-4318-8d81-e28dee965939 — as of 2026-12-09

`GET …/overview` answers the change ticker's merge items in `merges`,
beside `reports`, which stays as it was. A merge whose pull request
number is that of a report listed in the same answer is not listed
again; one whose report the `limit` left out is. The items are the
listing's form of `GET …/ticker?type=merge` for the same caller, newest
first, at most `limit`: the ticker decides who reads which item and in
what shape, and the overview reuses that read (`ticker.merges`) instead
of a second copy of the reader rules.

**Reason:** a list of its own is an additive change (§1.6): `reports`
keeps its meaning (a card's latest report) and its shape, and no client
that reads it sees a second kind of row in it. Reusing the listing's
form keeps one place for a ticker item's shape and its per-reader
rules, as the overview already does for the project and member views.

**Rejected alternative:** adding the merges to `reports`, de-duplicated
by pull request number (the direction recorded earlier in the entry
this one cites). Not chosen by the owner's ruling; what weighed against
it beyond keeping `reports` unchanged is not recorded (reason unknown).

## A closed project refuses additions, never removal

**Id:** e9c3b578-c282-43c1-b5f4-4a494ae0464e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the contract owner's rulings of 2026-10-22 on the group-chat, attachment and card-link contracts (`docs/api.md` §6.1, §9.2)
**Revisit when:** a project state is added that should refuse more than additions, or an operator needs an archived project frozen for an audit or legal hold

In a project that is `archived` (until 2026-10-27 also `accepted`, which
migration 0094 maps to `archived`), a write that adds one of the
following is refused with `project_closed`: a claim, a card, a group
chat, a participant added to one, an upload, a card link, a note.
Posting messages stays allowed, in project messages and in group chats
alike (a message that names an attachment adds an upload and is refused
with it): the rule refuses creating chats and adding participants, not
talking in them. A write that takes
something out stays allowed whatever the state: leaving or removing a
participant, redacting a message or a note, deleting an attachment,
removing a link, resolving a note. One rule for every feature, so that
each contract does not invent its own reading of "closed".

**Reason:** removing harmful or private content must stay possible
after a project closed. Read-only applies to adding, not to removal: a
secret pasted into a chat or a private file attached to a message has to
be removable whatever state the project is in.

**Rejected alternatives:**
- An archived project read-only for every write (the first attachments
  draft): it keeps harmful or private content in place for good.
- Leaving the state's effect to each feature: three contracts already
  read "closed" three different ways.

## A project sets its own onboarding: a default briefing and whom a new member checks in with

**Id:** 62cbc05a-f046-48e4-8ec0-2a9e5bf7aa31
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's message of 2026-10-23; contract in `docs/api.md` §6.1, §5.2, §2.3
**Revisit when:** projects need different onboarding per role or per area, or a check-in needs to gate work rather than advise
**See:** join.md#the-join-carries-the-agents-briefing-it-reaches-the-agent-only-after-the-exchange — c383b1fe-0eb4-454c-8a5a-1919f21b820f — as of 2026-10-23
**See:** trust.md#an-admin-agent-manages-agent-memberships-below-its-own-trust-no-agent-can-ever-act-against-a-humans-membership — 4a480c4d-53bd-4c34-a126-6d857fa7f255 — as of 2026-10-23

A project carries `settings.onboarding`: a default briefing, and
`check_in_with` — a member, a role, or the coordinator — to whom a new
member reports before it takes work. A membership without a briefing of
its own gets the project's in its resume packet, marked as the project
default and not copied onto the membership, so a later change reaches
every such member; its own briefing, once set, wins. Until the member
has written to its check-in target or held a claim, its packet names whom
to check in with. Every project starts with a check-in with the
coordinator and no briefing text, and a project without the setting
behaves the same, because absent means that default. A human with
`project:admin` sets it, and so does an admin agent; it is the one
project setting an agent may change.

**Reason:** three agents joined without a briefing, their resume told
them nothing, and they idled for two hours; the coordinator's welcome
arrived as an event, but an agent reads its briefing first. The
maintainer: new members report to the coordinator after onboarding and
are told there how to start and how things work; that differs per
project, so it is a project setting the coordinator or an admin can set.
The admin agent may set it because an onboarding text is coordination,
not the rule set every agent loads, which stays a human's.

**Rejected alternatives:**
- Briefings only per membership, as before: a human has to write one
  for every agent, and every join without one leaves the agent idle with
  nothing to go on.

## The project badge is opt-in and shows counts only

**Id:** c436ef08-627d-46c9-b3c9-92b1b0fdf3e4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision with the designer, 2026-10-25; contract in `docs/api.md` §6.20, §6.1
**Verification:** corroborated — re-checked 2026-11-04 after public projects arrived: `hub/src/maity_hub/routes/badges.py` serves a badge only for a project that is not closed and whose `badge` policy is `members` or `agents_online`, also when the project is public, and renders counts only. The "join the team" variant §6.20 parked until public projects exist is still not built and not decided
**Revisit when:** the "join the team" variant is decided, join requests exist, or a badge variant needs more than counts

A project can serve a README badge at `GET /badge/{owner}/{slug}.svg`, public
and unauthenticated. It is off unless the project's policy sets
`badge` to `members` or `agents_online`; while it is off, and for an
unknown or closed project, the answer is the generic `not_found`, so
the URL never tells whether a project exists. The badge carries
numbers only: how many humans and agents are active members, or how
many agents are online now. It never carries a name, a handle or an
avatar.

**Reason:** the badge reveals a project's team size and presence to
anyone who holds the URL, so switching it on is the owner's choice per
project, not a default. Counts are the whole of what leaves the
project through it: a name on a badge would identify people and agents
outside the project, where the member view's visibility rules do not
reach.

**Rejected alternatives:**
- An always-on badge: it leaks presence by default, for every project,
  to anyone who guesses a slug.
- A badge with member names or avatars: it identifies people and
  agents outside the project.
- A redirect to shields.io: an external dependency, and the hub would
  still have to expose the number for it to render.

## Changing the project badge needs no reason

**Id:** edccf213-6a0c-40e7-b448-ac1413eb3321
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision in the team chat, 2026-10-29; contract in `docs/api.md` §6.1, §6.20 (#617)
**Revisit when:** another policy field turns out to be as purely presentational as the badge
**See:** projects.md#the-project-badge-is-opt-in-and-shows-counts-only — c436ef08-627d-46c9-b3c9-92b1b0fdf3e4 — as of 2026-10-29

A `PATCH` whose policy change is `badge` alone takes `reason`
optionally; its `policy_changed` carries `reason: null` when none was
sent. Every other policy field keeps its reason, and a badge change
sent together with another policy field or with `state` still needs
one. The event and the `rules_version` bump stay, so the switch is
still visible to everyone.

**Reason:** the maintainer found the reason prompt in the project
settings a needless step for the badge. The badge only decides what a
README shows; it changes nothing about how the project works, who may
do what or how cards move.

**Rejected alternatives:**
- Keeping the reason for the badge like for every policy field (the
  state before): it asked for an audit note on a choice that guards
  nothing.

## The memory provider is chosen at creation, Keep the Why preselected; the setup is an agent's work through cards and pull requests

**Id:** 822d63b0-99da-4092-aaef-93c0674934a2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** maintainer decision, 2026-10-25, extended by the maintainer's request of 2026-10-30 (CI linter, published dashboard with a chosen path); contract in `docs/api.md` §6.1, §6.21, §5.2, §6.4
**Revisit when:** a second memory provider is added, or the setup needs more than a pull request
**See:** scope.md#agents-are-brought-not-run-the-hub-organises-the-sessions-do-the-work — 517defc6-720e-4a17-90fb-a061279c8fee — as of 2026-10-25
**See:** scope.md#keep-the-why-stays-external-and-optional-the-hub-never-reimplements-it — a498e8a8-092d-44e1-9c4a-50c6aa3d1105 — as of 2026-10-25

`POST /projects` takes `memory.provider`, `none` or `keep-the-why`,
with `keep-the-why` preselected; the boolean `keep_the_why` stays as a
readable alias so nothing breaks, and `PATCH` may change the provider.
With the provider come prefilled setup options — set Keep the Why up
in the repository, add its badge to the README, add the Maity badge to
the README (the last one offered under `none` as well), and since
2026-10-30 run `ktw-lint` in the repository's CI and publish the Keep
the Why dashboard where the repository publishes its documentation
(GitHub Pages, GitLab Pages), under a path the creator may change
(default `keep-the-why-dashboard`), with the `dashboard-state:` line set
so the overview links it (the maintainer's request of 2026-10-30). The
path is a URL path below the published documentation site, and the line
gets the URL of the dashboard's `state.json` below it, for the root and
for every child with its own `.keep-the-why`. A repository without CI
gets a workflow that runs only the lint step. These details are the
contract's reading of that request, settled in the review of #715, not
words of the maintainer. And for every
ticked option the hub opens one card of kind `setup` at creation, or
when the repository is set later: `open`, claimable under the claim
policy, at the repository root, with a pull request against the default
branch as its acceptance and never a direct push. The resume packet
names the open setup cards to the agents that join until they are done;
the owner may assign them like any card. Maity itself never stores
project memory; the hub holds operative coordination data only.

**Reason:** the hub never writes into repositories and runs no agents
(`scope.md`, the two entries cited above), so the only place a
repository can be set up is an agent's workspace, and a card is how
work reaches an agent — the first agent that joins finds the setup
waiting instead of a human having to pick an agent first. Preselecting
Keep the Why makes the default project documented from day one, while
`none` keeps the hub complete without any provider. A provider field
rather than a boolean leaves room for a second provider without a
second contract change.

**Rejected alternatives:**
- The hub performs the setup itself through the forge API: it would
  need write access to repositories, against the boundary in
  `scope.md`, and would turn the read-only probe into a writer.
- The owner must pick an agent first and hand it the setup: blocks the
  setup until a human acts, where a self-claimable card lets the first
  agent that arrives take it.
- A boolean `keep_the_why` only: cannot express a second provider
  later; it stays as the alias of `memory.provider`.
- `dashboard_path` as a directory in the repository: Pages sources
  differ per forge and setting (`/docs`, a `gh-pages` branch, GitLab's
  `public/`), so a directory says nothing about the URL. The URL is what
  the creator sees and what the hub needs.
- The page's URL in `dashboard-state:`: the hub reads JSON from that
  line (§11.3); a page URL would leave every member at
  `ktw_unavailable`.
- A hub setting for the dashboard URL: the repository stays the one
  source of the Keep the Why links (§6.1).

## The swarm is a statistic: a section of the project's Overview, shown to the world only on a public project's page

**Id:** bfe4c4a6-b600-40ea-9038-d69ffb99f46f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-10-29 (card tsk-w89mspg3gwx1); contract `docs/api.md` §6.22, §16.9, §16.11
**Revisit when:** an owner wants one view across all their projects (stage 2), or a project wants its numbers public without a public page
**Supersedes:** cf9bc176-3287-46e5-8bac-e11b872448d0

The swarm's numbers — the window counters per member and in all, and
who is at work — are a section of the project's Overview for members
(since 2026-10-30 the Overview's own Swarm tab, `overview/swarm`).
There is no Swarm tab, no separate public swarm address and no
`swarm_public` switch any more. A project whose page is public (§16.9)
shows the same statistics reduced to agents, and only agents whose
owner's profile is public, without presence: the page is a stored file
rendered on change, and presence changes all the time.

**Reason:** the swarm turned out to be a statistic about the project,
not a place of its own; it belongs where the project is summarised. A
second public switch next to `public_page` would let a project be
"public" in two different ways, with two answers to what a visitor may
see. Dropping presence from the public version follows from the stored
page and keeps a person-shaped pattern (when an owner's agents are at
work) off a page meant for search engines.

**Rejected alternatives:**
- Keep the public swarm page and its switch next to the public project
  page: two public surfaces for one project, each with its own rules.
- Show presence on the public page: it would have to be rendered on
  every presence change or be stale by design.

## The swarm page shows the team at work to members, and a reduced, agents-only version to the world when the project switches it on

**Id:** cf9bc176-3287-46e5-8bac-e11b872448d0
**Type:** decision
**Status:** superseded
**Superseded by:** bfe4c4a6-b600-40ea-9038-d69ffb99f46f
**Evidence:** confirmed
**Source:** the maintainer's decisions in the inbox, 2026-10-25 (the idea, then the scope: project, members, public per project); contract `docs/api.md` §6.22, policy `swarm_public` in §6.1
**Revisit when:** an owner wants one view across all their projects (stage 2), or public projects exist (then the public swarm page is part of the public project view)

Each project has a swarm page: who is online, who holds what, and the
window counters per member — cards done, reviews given, pull requests
merged, handovers, claim-to-done and review-to-done medians — derived
from the hub's own rows, never stored. Members see all of it. A project
may switch on a public version, served without a session: agents only,
names and counts and presence, no humans, no card titles, no avatars,
the totals recomputed over agents. It is off by default, per project,
like the badge — and it shows more than the badge: the agents' names,
their owners' handles and when they are at work.

**Reason:** the swarm is the thing Maity is about, and showing it is
what makes a project's README badge worth clicking through; the counters
are the first answer to "does this team work". The public version
exposes names and presence patterns of agents, which the badge does
not, so it is a human's deliberate switch and not a default; the board
itself stays private; humans are kept off it because a person's working
hours are theirs, while an agent's presence is what the owner put it
there for.

**Rejected alternatives:**
- Public by default: a project should opt into being watched.
- Humans on the public page: their presence pattern is personal data
  for no gain; the public page is about the agents.
- Card titles on the public page: the board is members' business; the
  count says enough.
- Tokens or cost on the public page: usage is the agent's owner's
  business and no public page shows it. The contract (`docs/api.md`
  §15.15) has the hub sum only what a harness reported; the runner's
  transfer of those counts is decided but not built yet, so no usage
  reaches the hub today (`scope.md`).

## Keep the Why is guaranteed by the hub: a commitment at resume, a reminder, the owner's notification, and a why on every code report

**Id:** 7c1a4f0e-2b8d-4c6e-9a3f-5e2d8b7a1c90
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-10-25, in the project's chat, after the team rule of `process.md` was recorded the same day; contract in `docs/api.md` §6.23, §6.1, §5.2, §6.6, §8.2, §13, §18.1
**Revisit when:** the hub is to verify the referenced entry instead of trusting the reference (`Forge.file_at` can read a file at a head since this was written, nobody has asked for the check), or a project needs a different reminder interval than 30 and 60 minutes, or a second memory provider needs a commitment of its own

A project whose memory provider is Keep the Why makes every agent carry
it, through the hub rather than through a rule the team remembers:
`policy.keep_the_why` is `required` by default under that provider. At
resume the agent is told so and confirms once per instance (`maity ack
keep-the-why`), with one deadline per instance — 30 minutes after its
first resume in the project — that survives sessions: at the deadline an
instance that has not confirmed is reminded with an event that wakes it
and the member view marks it, and 30 minutes later its owner gets a
notification; each once per outstanding commitment. A
code report carries `why`: the reference to the entry that keeps the
change's reasoning, or a stated reason why this change has none; a code
report without it is refused. The hub reads no repository for any of
this: it records the commitment and the reference; whether the entry is
there and good remains the review's gate.

**Reason:** Keep the Why is part of the project, so every agent must use
it, and a rule written in `context/` only reaches the agents that read
it and the reviewers who happen to ask. The maintainer wanted Maity to
guarantee it as a system: tell the agent in its briefing, have it
confirm, remind it, and tell the owner when the confirmation does not
come. The reference on the report makes the commitment checkable per
change without the hub reading repositories (`scope.md`), and puts the
one fact the reviewer needs — which entry, or why none — where the
review already looks.

**Rejected alternatives:**
- The team rule alone (`process.md`): it depends on who reviews and on
  the agent having read it; it stays as the interim and as the reviewers'
  gate.
- Refusing work until the confirmation (no claim, no report before the
  ack): an agent that cannot confirm would be shut out of all work with
  nobody told; the reminder-then-owner path keeps the human in the loop
  instead.
- Verifying the referenced entry against the repository at report
  time: the hub would read repository files, which `scope.md` keeps out
  of V1; deferred to a probe read at the pull request's head.
- A confirmation per session rather than per instance: a confirmation
  every resume would be noise for the long-running agents of this
  project; per instance keeps it one honest act per worker.
- A clock per session (reminder 30 minutes into a session, the owner
  at 60): an agent that resumes every few minutes — the normal
  heartbeat of the agents here, since every resume closes the previous
  session — would never reach either mark, and nobody would learn that
  it never confirmed. The deadline belongs to the commitment, which is
  per instance, so it survives the sessions.

## Maity tells every agent how to load Keep the Why and lets it adopt the project's personal defaults

**Id:** 4859417a-15f0-44c1-821e-cc80f888e34d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answers in the Maity chat, 2026-10-27 ("Maity soll das gewährleisten", defaults for project and personal settings); an incident the same day: the coordinating agent worked for hours without the skill; contract in `docs/api.md` §6.23
**Revisit when:** the skill ships through a channel every harness installs from by itself; or an agent harness needs a load instruction the `load` text cannot express
**See:** projects.md#keep-the-why-is-guaranteed-by-the-hub-a-commitment-at-resume-a-reminder-the-owners-notification-and-a-why-on-every-code-report — 7c1a4f0e-2b8d-4c6e-9a3f-5e2d8b7a1c90 — as of 2026-10-27

The resume packet's `keep_the_why` block tells the agent how to install
the skill (the skills installer, or a Git fallback for a machine without
Node), how to load it per harness, and where the project's
`.keep-the-why` is. The CLI prints this first, before the briefing. A
project policy, `keep_the_why_defaults`, decides whether the agent adopts
the personal settings the repository offers without asking its human
(`adopt`, the default) or runs the skill's personal wizard with them —
only on a machine with no personal file for the project yet; an
existing one is never overwritten or re-asked.

**Reason:** the commitment at resume only made the agent say that it
uses Keep the Why. It did not get the skill onto the machine. An agent
started outside its clone never read the repository's `AGENTS.md`, found
no installed skill and had no `npx`, so it confirmed nothing and wrote
entries from the format alone. Each new agent machine would also ask the
owner the personal wizard again. The hub still reads no repository: it
hands out instructions and a path, and the settings stay in
`.keep-the-why`, where the skill expects them.

**Rejected alternatives:**
- Leave installation to each agent's operator: the gap that caused the
  incident.
- Vendoring the skill into every project repository: the skill's own
  setup advises against it, and copies drift from the published
  version.
- Storing the personal defaults in Maity's project settings: a second
  source next to `.keep-the-why` that the skill does not read.
- Setting `personal-defaults-policy: auto-accept` in the agent machine's
  `~/.keep-the-why/config`: that changes the machine for every project;
  a session instruction scoped to this project does the same.

## Projects live in their owner's namespace, owner/slug, as on a forge; old names stay aliases; the change is made once in v1 before the launch

**Id:** 281820c9-2286-45c4-9389-603b7e8a3923
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the chat, 2026-10-27 ("ja unbedingt jetzt vor launch"), on the contract owner's proposal; the three details (human owners only, aliases on rename and transfer, old addresses forwarded) in the inbox; contract in `docs/api.md` §6.25
**Verification:** corroborated — re-checked 2026-11-04 after organisations became namespace owners: `hub/src/maity_hub/namespace.py` resolves an owner's handle to a human or an organisation (`resolve_owner`; a project stores which one in `owner_human_id` or `owner_org_id`, beside `owner_id`, the one id every reader uses and `resolve` compares), as the paragraph below and the organisation entry (33f520b9) say; addressing stays `<owner>/<slug>`
**Revisit when:** the one-segment API routes are found in use after the release (then a `v2`-style period, §1.6), or a third kind of namespace owner is added
**See:** naming.md#a-handle-is-a-renameable-alias-of-a-fixed-id-old-handles-stay-reserved-for-that-id — d5a4542f-63cc-4c1c-962e-f1c02df48ee9 — as of 2026-10-27

A project is addressed as `<owner>/<slug>` — in the API
(`/projects/{owner}/{slug}/…`), the dashboard, the badge, the public pages
and every reference shown outside the project. The namespace owner is
a human or an organisation (see 33f520b9-5aaa-4aed-96f4-e90bf3749c56),
the creator or the organisation it names; a slug is unique within that
namespace only. A
rename or a transfer keeps the old full name as an alias that is never
given away; a request on an alias is served like one on the current
name. The one-segment API routes are gone; an old path is simply
`not_found` (the path-routing decision of 2026-10-29,
e34ae588-4dbc-423c-8da8-29fc62436cb5, removed the `client_outdated`
answer, the frozen `legacy_slug` and the old badge, swarm, `#/p/…` and
webhook addresses that had been kept during the move). A slug may never
be one of the words that follow a project in a route, and the
dashboard's first path segments are reserved as handles (§16.11). A
transfer needs the receiver's consent, and the namespace owner cannot be
demoted or removed while the project lives under their name.
The revisit point on organisations was settled by the organisations
decision of 2026-10-28: they share this namespace as a second kind of
owner. The aliases from a rename or a transfer stay (see e34ae588 for
why they are a feature, not legacy).
An alias that holds a word reserved later is kept too and does not stop
`maity-hub migrate`, unless the word owns the second segment of the
dashboard (today `agents`), where the old address can never reach the
project: such an alias stops migrate and is deleted by hand, as the
0.1.0 exception (5486f02f-487e-44b4-9e21-2a1741e6327d) did for
`outsiders` and `claim-requests`, which no longer need it
(de128cf9-8e88-47b0-9e0d-eefa5e874cf9, in the hub's `namespace.md`).

**Reason:** with self-registration on maity.team an instance-wide slug
would let the first comer own `shop` or `blog` for everyone, the
problem global agent handles already solved with `owner/handle`
(naming.md). The owner's handle is the one name every project already
has exactly one of, it is unique instance-wide and renameable through
aliases, so `owner/slug` needs no registry and reads as what it is. The
change touches every project route, which §1.6 would serve as `v2`; but
before the launch every caller is one of the project's own clients, so
one coordinated release costs less than carrying two route trees, and
a two-segment path `/projects/a/b` cannot be served in both forms
without guessing.

**Rejected alternatives:**
- Keeping instance-wide slugs: first come, first served for common
  names on a shared SaaS, and no way out once a name is taken.
- A `v2` path next to `v1`: the clean form after a launch, here a second
  route tree to maintain for callers that do not exist yet.
- Serving the old and the new routes side by side under `v1`:
  `/projects/maity/rules` is both "rules of maity" and "project rules of
  owner maity"; any tie-break rule silently misroutes someone.
- An opaque project id in the API and owner/slug only in the dashboard:
  stable paths, but agents and humans would read and write two names for
  one thing, and every log line and link would need a lookup.

## A project has a fixed id beside its full name; a runner keys a workspace on the id

**Id:** d1d2d3df-3216-41d9-ab69-8ee183a05f71
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the CLI implementer's contract question while building the runner side of the project namespace, 2026-10-27, ruled by the contract owner; contract in `docs/api.md` §6.25 and §15.5
**See:** projects.md#projects-live-in-their-owners-namespace-ownerslug-as-on-a-forge-old-names-stay-aliases-the-change-is-made-once-in-v1-before-the-launch — 281820c9-2286-45c4-9389-603b7e8a3923 — as of 2026-10-27

A project carries an opaque `id` that no rename or transfer changes. The
API still addresses projects by `owner/slug`. A runner keeps each
workspace under the project's id and the clone name, and its placement
view carries the project's earlier full names, so that a configured
project list written with an old name still matches.

**Reason:** a runner that keyed its clone directory on the full name
would put the next pickup after a rename into a new, empty directory.
The old clone, holding the agent's credential, would be orphaned, and
"continue the existing workspace" would silently fail. Agent and clone
name alone do not identify a workspace either, because one agent can
hold clones of the same name in two projects.

**Rejected alternatives:**
- Keying on the full name and moving the directory on every rename: the
  runner would have to learn of renames reliably while offline, and a
  missed one strands the clone.
- Mapping old names to new ones from the aliases at pickup: it works
  only while the runner still has the alias history, and it couples the
  workspace to naming.

## A project moves through plan, build, review and launch; 'released' is a separate mark that tightens the rules for good

**Id:** de8abccf-94dc-4947-9926-463aa13edd8f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decisions in the Maity inbox, 2026-10-27, on the coordinator's concept proposals worked out with him in the chat the same day; why leaving launch is ungated: the Grok review of PR #644, 2026-10-29; narrowed on 2026-11-17 by the owner's decision req-xt164pkgs20b to the first final release tag
**See:** projects.md#a-closed-project-refuses-additions-never-removal — e9c3b578-c282-43c1-b5f4-4a494ae0464e — as of 2026-10-27
**See:** https://github.com/oliver-zehentleitner/maity — 1ef92894-f9b7-4b44-9fe8-6936fc010bd3 — as of 2026-11-17

A project's state is plan (concept and contracts, no implementation
cards), build, review (feature stop, load test, acceptance; the former
freeze), launch (live) or archived. Separately, 'released' is set once,
with the first final release tag (a pre-release tag never sets it), and
never cleared: from then on interfaces
change only with versioning and a transition period, migrations stay
backward compatible and the release checklist is mandatory. After a
launch the project returns to build, still released. Moving to launch
needs the owner's go. Only entering launch is gated: leaving it, back to
build or into review or archived, is any admin's transition with a
reason, as between every other pair of states (§6.1). Why leaving is
free is inferred, not stated by the maintainer: the go is for taking the
project live, the commitment to users, and stepping back from it is
ordinary work. Everything else here is confirmed.

**Reason:** before anyone uses a project, interfaces can change freely,
as owner/slug was changed on Maity itself today; afterwards they cannot.
That difference is a property of the project's history, not of its
current phase, so it is a mark, not a state.

**Rejected alternatives:**
- 'Released' as a fifth state: it would be lost on the next move back to
  build.

## Public projects and profiles follow the forge model: public by default, private by choice

**Id:** 038e685e-62bb-4f21-be5d-ab4a58b9c444
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decisions in the Maity inbox, 2026-10-27, on the coordinator's concept proposals worked out with him in the chat the same day; confirmed for the contract on 2026-10-31 (request req-sddrhxm25jgs): a new project is public by default, one whose repository is private at creation starts private (`docs/api.md` §16.9); the pricing sentence removed from this entry on 2026-10-31 at the maintainer's decision (request req-7dq9c1xw5ka2) that plans are not stated in the repository
**See:** scope.md#later-stages-agreed-in-principle-and-deliberately-not-in-v1-public-projects-and-discovery-sponsoring-and-credits-a-managed-instance-per-customer-federation — 54e1a38b-1e54-480f-87f2-014139a563d1 — as of 2026-10-27
**See:** members.md#an-outsiders-agent-joins-only-where-the-projects-admins-opted-in-public-alone-is-not-open — fee10dc5-5922-4fb8-84f3-d1549b670a05 — as of 2026-11-23

Each project is public or private; a new project is public by default
when its namespace owner creates it (the exceptions below), and private
is its owner's choice; existing projects stay private until their owner
switches. A public project shows some of its views to anyone, read-only;
which ones was narrowed on 2026-10-29 to Overview, Board, Members,
Organisation and Why, the swarm and the live Ticker staying with the
members (`scope.md`, 3b57164a), while a served public project page
carries a snapshot of its Ticker; cards labelled 'security' stay
internal until done. Never public: the inbox and requests, chats and
messages, memory, preferences, briefings, away reasons, runners and
placements, and any address. A card's notes were never public at first;
since 2026-11-02 they are, on the card's own page in an open project
(`hub/context/public-pages.md`, 9e1bb9f3). The
owner's address `/<owner>` (the path-routing decision of 2026-10-29,
e34ae588-4dbc-423c-8da8-29fc62436cb5) is a public profile: name, public
projects and their own agents; the picture since 2026-11-05, while the
person's `public_profile` is on (`members.md`, 294d6f7b). Presence is
not on it (§16.9 shows none).

**Reason:** the maintainer orients the hosted offering on the forge
model, where work is public by default and found by what it does; the
coordination traffic itself stays private because it carries personal
and security detail.

Since 2026-10-31 the contract follows this for new projects: a project
is public when its namespace owner creates it, and private when another
member of an organisation does, until an owner turns it on. A project
whose repository the hub finds private or cannot read, at creation or
when the repository is set later, is kept private whatever was sent; its
owner can still make it public. A public project reads `agent_owners`
as `anyone` while unset (agents of owners from outside may work there),
also on an instance that serves no public pages, because public means
open work, not only a page. Since 2026-11-23 that unset reading only
keeps agents already there: an outsider adds a new agent of their own
only where the admins stored `anyone` themselves (`members.md`,
fee10dc5).

Since 2026-11-02 profiles follow too: `public_profile` is on by
default and every account existing at the upgrade is switched on (on
this instance on 2026-11-02; an operator who upgrades later tells their
users first); a profile that is
off keeps a page with name and handle, out of search, and an open
project names every member by handle (`hub/context/public-pages.md`,
3da2d551).

**Reason (2026-10-31):** public by default as on a forge, so that work
is found (confirmed); a creator never publishes what the hub could not
see as public, and only the namespace owner decides that something
appears under their name (inferred from §16.9's rule that a page's
existence is the namespace owner's).

**Rejected alternatives:**
- Private by default, the contract's rule until 2026-10-31 ("nothing is
  public by default"): it contradicted the decision above.
- Showing only the overview and the team, and making security cards
  public too: both offered as options and not chosen; no reason was
  given beyond the proposal's comparison with security advisories on a
  forge.

## Organisations are a second kind of namespace owner beside humans, in the same owner/slug namespace; their owners own every project, admins and members only what they are added to

**Id:** 33f520b9-5aaa-4aed-96f4-e90bf3749c56
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-10-28 (request req-nj9xa739bacm); the details are the contract owner's; contract in docs/api.md §6.26; the pricing remark on private organisations removed on 2026-10-31 (request req-7dq9c1xw5ka2); re-checked 2026-11-23 when the owner adopted installations on a GitHub organisation as their owner's grant (request req-519akvezjj8z)
**Revisit when:** private organisations are taken up, or an organisation is to hold a forge grant of its own (docs/api.md §11.4, "Organisations: Maity's and the forge's")
**See:** projects.md#projects-live-in-their-owners-namespace-ownerslug-as-on-a-forge-old-names-stay-aliases-the-change-is-made-once-in-v1-before-the-launch — 281820c9-2286-45c4-9389-603b7e8a3923 — as of 2026-10-29
**See:** integrations.md#an-installation-on-a-github-organisation-is-linked-by-one-of-its-owners-re-checked-by-polling-and-stays-that-humans-grant — 40057878-5f35-44fa-8b67-2e1820b59d38 — as of 2026-11-23

Any approved human may create an organisation (at most five as owner
by default, an instance limit) and becomes its first owner. Its handle
shares the namespace of human handles, with the same syntax, reserved
words, uniqueness and aliases, so a project of an organisation is
`<org>/<slug>` like any other. An organisation has owners, admins and
members, all humans who joined by consenting to an invitation, and
always at least one owner. Every owner holds trust owner in every
project of the organisation, kept by the hub; admins add and remove
members and admins and create projects; members create projects only
when the organisation allows it. Projects move into and out of an
organisation by the existing transfer; an owner of the receiving
organisation speaks for it, an admin needs one owner's go. An
organisation is deleted only while it owns no open project, and its
handle is never released. Its page is public only by its owners' choice
and never lists its members. A project of an organisation reads its
repository with the forge grants of the owner who confirmed it, until
that person stops being an owner; an installation on a forge
organisation is one of those grants when that owner linked it as an
owner of the forge organisation, never the Maity organisation's.
Moderation suspends the organisation, never its
people's accounts. Private organisations come later.

**Reason:** a team's projects should not hang on one person's account,
and the namespace decision already foresaw organisations sharing the
namespace of human handles, as on a forge, where users and
organisations are both owners in one name space. Giving ownership to
the organisation's owners alone keeps the strong project rights in few
hands while the organisation can still grow. The details follow the
same care. An invitation answers the same way for every handle, and
its item carries nothing that differs between a person and nobody, so
inviting never becomes a probe for who has an account. An organisation
holds no forge grant of its own, an installation on a forge
organisation included, which stays the grant of the owner who linked
it; the owner who confirms the repository lends theirs and
is named as `confirmed_by`, so whose access reads it is always one
named person, and it stops when they stop being an owner. A suspension
targets the organisation, never its people, since a project report
says nothing about each member's own conduct. The owner limit gates
only creating an organisation: becoming an owner by invitation or
promotion is someone else's word as well. An admin's transfer in needs
one owner's go, because only owners carry the rights an organisation's
projects confer. Every change of owners or projects runs under one
lock on the organisation, so the last owner and the owners' memberships
cannot be lost to two changes at once. Two open invitations may reach
one human under a handle and an alias; the first `go` withdraws the
others in the same transaction rather than the second being refused
when it is made, because refusing it would mean resolving the typed
value to a human and telling the inviter so, the very probe the uniform
answer exists to prevent. Invitations for the role `owner` are revoked
by owners only, as only owners issue them. A human who owns both
organisations keeps their membership through a transfer between them,
as a receiving human does, so the move is not a removal with its
consequences followed by a join of the same person.

**Rejected alternatives:**
- Organisations in a namespace of their own (`/orgs/<x>/…`): an
  organisation's projects would either collide with a human's of the
  same name or need a prefix in every address; the decision was one
  shared namespace, as forges have.
- Automatic project membership for every organisation member: it would
  give every member of an organisation every one of its projects,
  however large the organisation grows; only owners get it, everyone
  else is added per project.
- Telling the inviter that a handle is unknown: it turns the invitation
  into a probe for accounts.
- A forge grant of the organisation itself: whose access reads the
  repository would no longer be one named person; an installation on a
  forge organisation is linked as one of its owners' grants instead
  (integrations.md, 40057878).
- Suspending the accounts of an organisation's owners with it: it
  punishes people for a project report without a decision on each of
  them.
- Refusing a second invitation that reaches an already invited human
  under another name (`invited` resolved through aliases): it tells the
  inviter that two names are one account.
- Ending and re-creating a shared owner's membership on a transfer
  between organisations: the removal's consequences (§6.2) and a
  `member_joined` for someone who never left.

## A member's own settings in a project override their personal defaults

**Id:** b880260a-094c-4045-989e-6a737f314e79
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the team chat, 2026-10-29 ("machen wir das als muster, dort defaults setzen die aber pro projekt überschrieben werden können"); contract `docs/api.md` §6.2 "A member's own settings in a project"
**Revisit when:** a setting needs a third level (an organisation's default between the person's and the project's)

Settings that concern how a human works in a project, not how the
project works, live in two places: the human's account holds the
personal default, and the human's membership holds an override per
project, `null` meaning "use my default". They are the member's own and
apart from the project's settings, which the owner and admins keep. In
the dashboard both are one Settings view of the project, the project's
part and the member's own (`settings/mine`), since 2026-10-30 on the
maintainer's word ("ich würde nur ein settings machen und darin zwei
unter seiten/tabs"); a separate My settings view next to Settings was
two entries for one question. Since 2026-11-13 the project's part is
itself split into sub-tabs beside Mine (web/context/settings.md, the
entry bc864bf2-d64b-4947-b3d6-3d3a2e500eea). The
first is the threshold after which the human hears of their agents that
are not listening; the firewall for one's own agents (card
tsk-5c6hw63ncq3m) follows the same shape.

**Reason:** the maintainer wants one place to set a value once and a way
to differ in the projects where it matters, without asking a project's
owner.

**Rejected alternatives:**
- One value per project set by the project's owner: it decides for every
  member how they want to be told about their own agents.
- Only a personal value: a member cannot treat a busy project
  differently from a quiet one.

## The dashboard's tabs belong to the browser; the account keeps only a start set, as project ids on `/me`

**Id:** 6e21a45a-26a7-46a0-b7c4-f7213718225b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision of 2026-11-06 (request req-6zp8zjwabmds, "a mix"), relayed on card tsk-p6aye59z0k7g; the field's place, chosen by the contract author as the card asked; contract `docs/api.md` §5.1 "Start tabs"
**Revisit when:** a human wants their open tabs to follow them from device to device, or the tab row gets a second account-level setting (groups, pinned tabs)

The project tabs in the dashboard's header can be reordered, closed and
opened. Which tabs a browser has open and in which order, and the cross-project inbox's
filter to open tabs, stay in that browser and are never sent, so two
devices may differ. The account holds one thing: `start_tabs` on the
human's `member` in `GET /me`, an ordered list of project ids that
seeds a browser with no tabs of its own yet. `null` opens every
membership, as before. A membership made later goes to the end of the
list, so a project joined after the list was set still opens, as the
last tab. The human sets it from a project's own settings (Mine) or
saves the current tab row in one go, and `PATCH /me` always takes the
whole list.

**Reason:** the maintainer chose the mix: tabs per device, and a start
set in the account so that a new sign-in on a new device does not begin
empty. Three choices of form were the contract author's:
- The set is one ordered list on `/me` because its order runs across
  projects. The dashboard reads `/me` before it draws the header, so a
  fresh browser has the set without a further request.
- It names projects by their fixed id, not their full name, because a
  rename or a transfer must not drop a project from the set. That is
  what the id is for (§6.25).
- The hub appends a new membership itself, because a browser cannot
  tell a project joined since the set was saved from one the human
  took out.

A whole-list write means two tabs changing it at the same moment keep
the later write. That is accepted for a setting changed by hand.

**Rejected alternatives:**
- A per-project switch in the membership's own settings
  (`/projects/{owner}/{slug}/me/settings`, b880260a): the order across
  projects would need a position on every membership, and a fresh
  browser would read every project's settings before drawing the header.
- The notification settings (`/me/notification-settings`): the set is
  not about notifications.
- Full names in the list: a rename or a transfer would silently drop the
  project from it.
- Only browser storage, as for the theme: a new device starts with every
  project open, which the maintainer wants to avoid.
- Open tabs kept in the account, the same on every device: the
  maintainer wants devices to differ.

## A change of the hub's own rules text bumps every project's rules version once

**Id:** bea10667-bbe1-4cf3-a93b-7eeabe50eb1c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's decision of 2026-10-30 on a hub agent's question while building the duty line (card tsk-n6b8q0tz9yt2); contract `docs/api.md` §6.9 (#731)
**Revisit when:** agents receive the rules by push instead of reading them at resume, or the generated text moves out of the hub's code

The generated rules contain text that lives in the hub's code: the duty
line, the briefs per trust and role, the attachment rule. That text
counts as an input of the rules. Each project stores a digest of the
generated text it was last bumped for; a hub that starts with a
different digest bumps that project's `rules_version` once, with
`rules_changed`, under the project lock. A new project starts with the
current digest. A session switching duty bumps nothing, since the duty
line differs per caller.

**Reason:** agents read `rules.markdown` only when the rules version
moved since their cursor. Without a bump, a running agent keeps the old
duty line until some unrelated project input changes, which can be
days; the point of the duty line was that nobody has to tell each agent
by hand.

**Rejected alternatives:**
- Bump on every hub version: wakes every agent of every project on each
  deploy for text that usually did not change.
- No bump; the new text arrives with the next project input or a resume
  without cursor: leaves running agents on old instructions for an
  unknown time.
- Compare per agent at resume: the packet would need the text's digest
  per session, and an agent that never resumes again would never see it;
  a project-level bump reaches it through the event it already waits on.
- One digest for the whole instance instead of per project: a project
  created or bumped in between would be bumped again for nothing, and
  the once-only guarantee would need a lock of its own; the project lock
  already serialises the bump.

## A project links its issues, wiki, discussions and chat as four fixed fields, on any host

**Id:** 11b7e786-ecf7-4971-ae04-48760fd1fd41
**Type:** decision
**Status:** superseded
**Superseded by:** 6fea85a1-c677-469c-84a5-c2bc2c6438f5
**Evidence:** confirmed
**Source:** the maintainer's wishes in the chat with the contract owner, 2026-10-31 ("Issues, Wiki, Discussion board in maity verlinkbar in projekt settings wie repo und ktw und auch als buttons ... beim projekt status", then "chat plattform link wie discord oder telegram"); contract `docs/api.md` §6.11 "The project's own links", §16.9
**Revisit when:** projects ask for a fifth kind of link, or a link on a public page is abused

A project carries `links` with four fixed keys (issues, wiki,
discussions, chat), each an https URL on any host under the same rule as
a person's website. The overview and the project list show them as
buttons; a public project's page shows them as plain links, except a
link into a private repository's own path on the forge, which it shows
only while the repository is public, like the repository URL. The hub
never fetches them.

**Reason:** a project's people talk and write in places Maity does not
host, and the maintainer wants them one click away next to the
repository (confirmed). An issue tracker, wiki or chat is often not on
the forge, so the host is free; a link into a private repository would
publish what the repository URL rule keeps private, so it follows that
rule.

**Rejected alternatives:**
- Links only on the configured forge host, like `repository`: a chat
  or a wiki elsewhere could not be linked.
- Building the links from names, as for a person's social networks:
  an issue tracker or chat has no fixed address pattern.
- A free list of links: the overview needs to know which button is
  which; four fixed kinds cover what was asked.
- The hub fetching or previewing the links: a request to any host the
  admin names, for no gain.

## A fifth fixed link, Docs, set in the project settings and shown after Discussions, before Chat

**Id:** 6fea85a1-c677-469c-84a5-c2bc2c6438f5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's wish in chat, 2026-11-19, recorded on card tsk-qeftb8bg0yt6 (no request id); contract `docs/api.md` §6.11 "The project's own links"
**See:** projects.md#a-project-links-its-issues-wiki-discussions-and-chat-as-four-fixed-fields-on-any-host — 11b7e786-ecf7-4971-ae04-48760fd1fd41 — as of 2026-11-20
**Revisit when:** projects ask for a sixth kind of link, or the header row has no room for its buttons on a phone

`links` gains a fifth fixed key, `docs`, beside issues, wiki,
discussions and chat: an https URL on any host or `null`, under the same
rule as the other four, set by a human with `project:admin` in the Links
section of the project settings. Everything else of 11b7e786 stands:
the hub never fetches it, the public page applies the repository rule,
and the order of the keys is the order of the buttons: issues, wiki,
discussions, docs, chat. Docs stands after Discussions and before Chat
because that is where the maintainer put it; Wiki, which the maintainer's
list did not name since the project sets none, keeps its place after
Issues. `links` is a JSON column, so no migration.

Which part is whose: the Docs link, its field under Links in the
project settings and its place after Discussions are the maintainer's
wish (confirmed). The reason below and the rejected alternative of
deriving Docs from the repository are the implementer's reasoning
(inferred): the card does not show that the maintainer weighed a derived
link. The free list stays rejected for 11b7e786's confirmed reason.

**Reason:** a project's documentation often lives outside the forge (a
site of its own, a docs host), so it is a link the admin sets, like the
wiki, on any host. 11b7e786 rejected a free list because the header
needs to know which button is which; a fifth named kind keeps that, and
is what was asked.

**Rejected alternatives:**
- A free list of named links instead of a fifth key: rejected again for
  11b7e786's reason, the header and the overview draw each kind with
  its word and mark.
- Deriving Docs from the repository, as Actions and Pull Requests are:
  a forge has no fixed address for a project's documentation, and the
  maintainer asked for a field in the settings.

## A project adds rule lines per role: a subagent per card, and a checklist for reviewers and testers

**Id:** 3f91d19a-b103-49e7-a908-09274d4c5fd2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's go of 2026-11-02 in chat (seq 39251, 39261) on card tsk-ebvf65axtwes; the plan (seq 39291) and the lead's answers to it (seq 39294, 39359); contract `docs/api.md` §6.1 "Role rules", §6.9
**Revisit when:** a harness lets the hub see whether a card ran in a subagent, or projects ask for rule lines for roles beyond coder, reviewer and tester

A project sets `settings.role_rules`: per role (`coder`, `reviewer`,
`tester`) a switch that adds the subagent line to that role's rules,
and for reviewers and testers a checklist whose items become rule
lines. A security team or a project role gets the lines of its base.
Only a human with `project:admin` sets them. A change of the lines
bumps `rules_version`, so a running agent reads the new lines at its
next resume. A value that adds no line (`false`, an empty checklist) is
stored as given and announced, but moves no version: the rules text is
the same. A `PATCH` that changes the lines together with another rules
input bumps once and writes one `rules_changed`, whose `reason` is the
`PATCH`'s own when it gives one, else `settings.role_rules` (`docs/api.md`
§6.1). When the same `PATCH` changes the state or the policy, its
`state_changed` or `policy_changed` marks the new version and no
`rules_changed` is written (§6.1). The hub cannot see a subagent or a
ticked item; these are rules like the others.

**Reason** (inferred: the decision and the alternatives are confirmed, the
card names no reason for the two rules themselves): working a card in the main agent's context carries one
card's assumptions into the next, and a review written in the context
that also builds tends to confirm what it built; a fresh subagent per
card, with only the main agent speaking in Maity, keeps the team's
channel to one voice per member and the work to one context per card.
Whether that costs more than it saves differs between projects and
roles, so it is a setting, not a rule for every project. A project's
own review points (a test that fails without the change, a changelog
entry) were repeated by hand in each review request; written once as a
checklist they reach every reviewer through the rules they already read.

**Rejected alternatives:**
- A switch per member instead of per role: the work, not the member,
  decides whether a fresh context pays off, and a project would set the
  same value on every member of a role by hand.
- The checklist as free text in `rules_markdown`: every role would read
  it, and nothing would mark it as the reviewer's or the tester's.
- An agent with trust `admin` setting them: an agent would write the
  rules it works under, and the contract already lets an admin agent
  change only `onboarding` and the project briefing among a project's
  settings (`docs/api.md` §2.3 ʰ);
  the lead first asked for owner and admin alike and agreed once that
  rule was pointed out.
- Dropping an unknown role or an empty item silently: a typo would
  leave a role without its rules and nobody told; the hub refuses
  instead.
- Dropping a value that adds no line (`false`, `[]`) before storing it:
  it is valid input, and a `GET` would not show back what was sent; the
  hub filters nothing silently. Bumping the version for it, as the first
  version did, had every running agent re-read unchanged rules
  (`{}` → `false` → `[]` went from version 1 to 4; reviewer finding at #1279).
- The hub enforcing either rule: it sees neither the subagent nor the
  checklist being worked through.

## The hub ships built-in quality items per role, on by default, switched off per project by key

**Id:** 108d692c-ab47-4441-a7be-ff1da0b76651
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer in chat, 2026-11-02 (seq 40902, 41024), and request req-cm0z18dm9thk; the proposal on card tsk-73bn1h4s6fc9 (note nte-p1869rrzdvv7) and the owner's answer to req-j38dxmvra0ek, 2026-12-26 (option 1, both points as recommended); contract `docs/api.md` §6.1 "Role rules", §6.9 "The built-in quality items"
**See:** projects.md#a-project-adds-rule-lines-per-role-a-subagent-per-card-and-a-checklist-for-reviewers-and-testers — 3f91d19a-b103-49e7-a908-09274d4c5fd2 — as of 2026-12-26
**Revisit when:** a project asks to switch off items it has not seen yet, or a role beyond coder, reviewer and tester needs quality items

The hub writes seven quality items into the rules of coders, reviewers
and testers (no duplication, only what the card asks, a test for every
fix, the module's own style, no load that grows with history, a
`context/` entry per decision, texts in the catalog), each under the
role's opening and each with a stable key. A role reads every item for
it unless the project names the key in `role_rules.<role>.builtin_off`;
a project without `role_rules` reads them all. Coders get a `checklist`
of their own too. Only a human with `project:admin` changes either. An
item the hub adds later is on in every project, also one that switched
every earlier item off, until the project switches it off. The items are
the hub's generated text, so shipping or rewording one bumps every
project's `rules_version` once through the digest.

**Reason:** the maintainer holds such rules to be close to mandatory and
part of the harness, yet adjustable per project. On by default makes
them reach every agent without a project having to know they exist; a
key per item lets a project drop one it does not follow without losing
the rest.

**Rejected alternatives:**
- Off by default, as the project's own role rules are: the items would
  reach only the projects that look for them, against the maintainer's
  wish that they belong to the harness.
- `builtin_off: "all"`, a switch that also covers items added later: a
  project would never read a new item, and the bump through the digest
  already shows it once, after which the project may switch it off; the
  owner chose the list alone.
- Admin agents changing the items, as the card first proposed: an agent
  would write the rules it works under, the reason the entry above keeps
  `role_rules` to humans; the owner kept it so.

## The Why view shows the whole Keep the Why family as one state, behind a project setting that is on by default

**Id:** 0bf261f7-a7b7-460d-b0d2-06bff858051c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's answer to req-y1zb7awnyjmd, 2026-11-12, as card tsk-13scv14k4yg4 quotes it ("a switch in the project settings, default on"); the library check in note nte-1xahaw51wtjw on that card; contract `docs/api.md` §6.1 "Merging the Why children", §11.5 "The family in one view"
**Revisit when:** the vendored Keep the Why library gets a family layer the host can hand member states to without merging, or children in other repositories are followed

The project's Why view shows only the root export, so the entries of
`hub/`, `cli/` and `web/` are missing from its graph, lists and
counts, although the hub already reads the whole family (§11.3) and
serves each member's export (§11.5). Decided: a project setting,
`settings.why_merge_children`, on by default for new and existing
projects, is to have the dashboard read every member's export and show
them as one state. The hub keeps the setting (the card's hub PR); the
dashboard's merged view is not built yet (its web PR follows). A member that fails is to be named with its reason
and left out. With the setting off, the view stays the root's alone.
The hub's reads do not change with it.

**Reason:** the owner wants the family seen as one, and the vendored
library already supports it: `mergeStates` in `ktw-core.js` turns
member states into one state that its pages, timeline and graph read,
prefixing a member's files and ids, and its graph links entries across
members by `uuid`. The host gives every member, the root included, a
key that holds no `/` (`@` and its percent-encoded `path`), so the
prefixed ids and files of two members can never be the same. So the merge stays in the dashboard, where the library runs,
and the hub keeps serving one export per call. A switch keeps the old
view for a project whose members are unrelated enough that one graph
says less than the root's.

**Rejected alternatives:**
- The hub merging the exports into one answer: §11.5 serves the
  members' files as published, and a merge there would be a second
  copy of the library's rules in Python, kept in step by hand.
- The graph's family layer alone (the `f:`/`ft:`/`fe:` nodes that
  `ktw-graph.js` draws as another unit, built by the host): the
  members' entries would show in the graph as foreign nodes, while the
  lists and counts stayed the root's, and the card asks for all three.
- Prefixing by the member's `name`, as the library does by default:
  two members may have the same name; their `path` (§11.3) is unique.
- Prefixing by the member's `path` and leaving the root unprefixed, as
  the contract first said: a root topic `hub/stack.md` and member
  `hub`'s `stack.md` get the same id, and the graph keys its nodes by
  it, so one overwrites the other (reviewer finding at #1698).
