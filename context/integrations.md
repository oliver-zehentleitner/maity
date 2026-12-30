# Integrations

## A read-only forge probe in V1: observed PR, check and tag state next to agent claims

**Id:** 098ef90f-83b8-4b38-9c21-1e89c086b6db
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on the design synthesis, 2026-10-21
**Verification:** corroborated — re-checked 2026-11-04 after the token handling changed (the next entry: an App installation first, the owner's token second): the probe still reads GitHub only, and its only POSTs are GraphQL queries (`hub/src/maity_hub/forge.py`) and the exchanges that mint a token (`hub/src/maity_hub/github_app.py`: an installation token, the OAuth code); nothing writes a repository's state
**Revisit when:** a second forge (GitLab) is needed, or the hub is to write to a forge

The hub reads the project's forge (GitHub first) read-only, with the
grant the next entry chooses, and probes pull request state, head SHA,
check results, merge time and tags. Release readiness is computed from observed state, not from what an
agent reported; an agent-typed reference that does not match is shown as
such. The hub never writes to the forge.

**Reason:** the maintainer wants the dashboard to bring information
together, and the one class of claim that was wrong repeatedly in the
earlier experiment was exactly "merged" and "green" typed by an agent.
A small poller turns those claims into facts.

**Rejected alternative:** attestation only, with an "unverified" badge,
keeping the hub free of any forge dependency and one secret poorer — the
handover concept's position. Rejected because a release gate that trusts
descriptions repeats the incident it is meant to prevent.

## The hub reads a repository with its owner's grant: a GitHub App installation first, the owner's token second, the instance token only for an operator's project with a public repository

**Id:** 4e15dcbb-9bb4-4c14-9193-9aa2b2d3f0f3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision in the project chat, 2026-10-28, on the coordinator's answer about the forge token; contract `docs/api.md` §11.4; re-checked 2026-11-23 when the owner adopted installations on a GitHub organisation (the entry linked below)
**Verification:** corroborated — re-checked 2026-11-04 after organisations became namespace owners: an organisation holds no grant of its own; its project reads with the grants of the organisation owner who confirmed the repository, and nobody's before one did (§11.4, `hub/src/maity_hub/forge_access.py`, the organisation entry linked below). Re-checked 2026-11-23: the contract now links an installation on a GitHub organisation for one of its owners (§11.4); the code then still refused one (`hub/src/maity_hub/forge_links.py`, `organisation_installation`) until that was built. Re-checked 2026-11-24 in hub PR 2 of card tsk-2m5jbwemb21x (#2192), which builds it: `forge_links.verify` links such an installation for an active owner of the organisation and refuses anyone else with `not_organisation_admin`, and `organisation_installation` now refuses only an account that is neither a user nor an organisation; tested in `hub/tests/test_forge_org_links.py`, the check's claim also live on PostgreSQL 16 and MariaDB 11.4 (review A2544)
**See:** projects.md#organisations-are-a-second-kind-of-namespace-owner-beside-humans-in-the-same-ownerslug-namespace-their-owners-own-every-project-admins-and-members-only-what-they-are-added-to — 33f520b9-5aaa-4aed-96f4-e90bf3749c56 — as of 2026-11-04
**See:** https://github.com/oliver-zehentleitner/maity — 6af0bb67-32dd-40df-91df-df1eb03288fc — as of 2026-11-04
**See:** integrations.md#the-instance-token-serves-only-the-operators-own-namespaces-every-other-project-connects-its-repository-itself — ce611bd9-ef89-43e2-8895-2340f87f6c6e — as of 2026-11-04
**See:** integrations.md#an-installation-on-a-github-organisation-is-linked-by-one-of-its-owners-re-checked-by-polling-and-stays-that-humans-grant — 40057878-5f35-44fa-8b67-2e1820b59d38 — as of 2026-11-23
**Revisit when:** a second forge kind comes, or the App's own webhook replaces the per-project one

A project's forge reads use the first grant that covers its repository:
the namespace owner's linked installation of the instance's GitHub App,
then the owner's own stored token, then the instance token, and that
one only for a project in one of the operator's own namespaces and a
repository the forge reports as public. Only the namespace owner's
grants count for a project (for an organisation's project, those of the
owner who confirmed it), and only for a
repository URL the owner confirmed for it with an explicit call under
step-up; every URL change and a transfer reset that. Linking an installation checks, with the
installing user's one-time OAuth authorisation, that the installation's
account is that user, or, for an installation on a GitHub organisation,
that the user is an active owner of that organisation (the entry linked
above, 40057878; see the organisation entry for whose grants a Maity
organisation's project uses). The owner's token must be fine-grained. Data read through
an owner's grant reaches project readers only, never a page without
sign-in, with one exception (§11.4): the bare number of merged pull
requests on a public page may come from such a read, as long as that read
found the repository public (the hub entry linked above).

**Reason:** one instance token cannot read the private repositories of
the people who host projects on an instance, and a token from the
operator's account would let any project read the operator's private
repositories through the probe. A GitHub App is granted by the
repository's owner per repository, read-only, with tokens that expire in
an hour; the owner can revoke it on the forge at any time. The owner's
own token is the fallback for setups where an App cannot be installed,
and the maintainer expects owners to bring their own access as the
instance grows.

**Rejected alternatives:**
- One instance token for everything, as in V1: cannot cover others'
  private repositories, and a broad one exposes the operator's.
- A token per project, set by a project admin: the project admin is not
  necessarily the repository's owner, and the same token would be
  copied into every project.
- An OAuth App acting as the user: its `repo` scope is read and write
  on every repository the user can reach, far more than the probe needs.
- Trusting the `installation_id` the forge sends back to the setup URL:
  anyone can send any id.
- Checking only that the user can access the installation (the user's
  installation list): a member of an organisation with access to one
  repository would pass and the hub would read every repository of the
  installation. The installation's account must be the user, or, on a
  GitHub organisation, the user must be one of its owners (40057878).
- Using the owner's grant for whatever URL the project names: a co-admin
  could point the project at another private repository of the owner;
  the owner confirms the URL instead.
- Accepting classic tokens: without `repo` they read only public
  repositories, and `repo` can write.
- Using any project member's grant: a member could make the hub read a
  repository with someone else's access by naming it in a project.

## An installation on a GitHub organisation is linked by one of its owners, re-checked by polling, and stays that human's grant

**Id:** 40057878-5f35-44fa-8b67-2e1820b59d38
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's rulings of 2026-11-23 on the plan for card tsk-2m5jbwemb21x (its questions 1 to 8, each as the plan recommended); the owner adopted the contract change on 2026-11-23 (request req-519akvezjj8z); the review round of 2026-11-23 on the contract pull request (staleness bound, `not_admin` links serving nothing, the replacement of a `not_admin` link, the re-check's order and cadence); the security delta round A2230 and the contract delta round A2231 of 2026-11-23 on that pull request and the lead's ruling of 2026-11-23 on them (one cadence counted from every check, a link of either status checked before a replacement; only a definite membership answer changes a link's status, one reason for every link that serves nothing, a link checked again right before another owner's link replaces it); the lead's rulings of 2026-11-23 on the contract amendment (a membership in another organisation is a definite answer on a re-check as at linking; a replacement checks the existing link at once, the one exception to the cadence); the pre-review A2500 of 2026-11-24 on that pull request and the contract fix round on it (suspended and removed links, the confirmation, the fallback while a check has no answer, the replacement's records and `checked_at`); the review notes A2509 and A2510 on that pull request, taken up in hub PR 2; the lead's go of 2026-11-24 on hub PR 2 (seq 214797: a link that changes during a replacement's check, Q2); contract `docs/api.md` §11.4, §11.5, §6.26
**Verification:** corroborated — built in hub PR 2 of the card: `hub/src/maity_hub/forge_links.py` (`verify`, `owner_check`, `claim`, `link`), `hub/src/maity_hub/forge_access.py`, `hub/src/maity_hub/errors.py` (`forge_refusal`), tested in `hub/tests/test_forge_org_links.py`; how it is built: the hub's `context/probe.md`, aa664ec0
**See:** integrations.md#the-hub-reads-a-repository-with-its-owners-grant-a-github-app-installation-first-the-owners-token-second-the-instance-token-only-for-an-operators-project-with-a-public-repository — 4e15dcbb-9bb4-4c14-9193-9aa2b2d3f0f3 — as of 2026-11-23
**See:** projects.md#organisations-are-a-second-kind-of-namespace-owner-beside-humans-in-the-same-ownerslug-namespace-their-owners-own-every-project-admins-and-members-only-what-they-are-added-to — 33f520b9-5aaa-4aed-96f4-e90bf3749c56 — as of 2026-11-23
**Revisit when:** the forge's events are to replace the re-check; narrowing the read tokens' permissions gets a ruling; the 10-minute window after an owner loses the role is no longer acceptable; owners need to share one organisation's installation; GitHub App managers are to link; or installation tokens are to be minted per repository

An installation of the instance's GitHub App on a GitHub organisation
is linked when the human completing the link is, by the forge's answer
to their own one-time user token, an active owner of that organisation
(role `admin`, state `active`, and the organisation's id the
installation account's id); anyone else gets `not_organisation_admin`,
decided before whether the installation is linked to someone else.
The link is that human's grant, like an installation on their own
account: it serves their projects and the projects of a Maity
organisation whose repository they confirmed as one of its owners
(`confirmed_by`, unchanged). The forge user's id is kept on the link
(`forge_user_id`, in no answer); the user token is still discarded.

The link serves a read only on an owner check that succeeded less than
10 minutes before. The hub re-checks with the App's key and an
installation token, in a fixed order: the installation (current
organisation login and id), the forge user by the kept id (current
login), then that user's membership, whose user id must be the kept
one. A link is checked at most once every 10 minutes, counted from its
last check whatever came of it, for every caller but one: the source
choice and the forge settings listing (`GET /me/forge`) take it as it
stands, and only another owner's attempt to replace it checks it at
once. A repository's confirmation makes no check and no forge call. A success less than
10 minutes old serves without a check; a last check 10 minutes old or
older is made again first; a check less than 10 minutes old that did
not succeed is waited out without a call, and the link serves nothing
meanwhile. A link's `checked_at` is its last check, whatever came of it
(a replacement's check without a definite answer excepted, below).
Only a definite membership answer changes a link's status: a
membership that is not an active owner's, one of another user id, one
in another organisation than the installation's (its login now belongs
to another organisation), or no membership or user at all (`404`). At
linking the same answers refuse the link, except the user id, which
linking compares with nothing: it reads the user's own membership with
that user's token, so the membership is that user's by how it is read.
A failed check sets the link
`not_admin`: it mints nothing except for its own re-check, shows no
repositories and serves no project, and the linking human gets a
security item when the status becomes `not_admin`, not again on a later
failed check of a link that is `not_admin` already. A check that
succeeds restores `active`. The owner check at linking is the link's
first check and its first success, and like every check it counts from
when it started: the link's `owner_ok_at` and `checked_at` are the time
taken right before the user's own membership was read, never when the
link was written (review A2544). Every other
refusal (a missing permission and a rate limit included) and no answer
change no status, but the link then serves nothing once its last
success is 10 minutes old; at linking they write no link and answer
`forge_unavailable`. A link that serves nothing lists no repositories,
`active` ones included, and within the window `GET /me/forge` makes no
owner-check call, and for such a link no call to the forge at all. There is one reason for every link that
serves nothing: other project admins see `installation_link_invalid`
whether the link is `not_admin`, suspended, removed or without a recent
successful check; the human who confirmed the project gets the
specific reason (`installation_not_admin`, `installation_suspended`,
`installation_removed`, or `probe_unavailable` while the check has no
answer). Up to 10 minutes after an owner loses the role, their link may
still serve; that window is accepted. One human holds an installation's
link at a time, but another owner's link may replace it: a link is
checked again right before another owner's link replaces it, `active`,
`not_admin` or `suspended`, at once however recent its last check. The replacement goes ahead only on a
definite answer that its human is no active owner; a success keeps the
link (`installation_linked`), and no definite answer refuses with
`forge_unavailable`, as does a link that changed while its check ran,
with nothing written and no second check (the lead's ruling Q2 of
2026-11-24, seq 214797). The replacement stands if the former owner
becomes an owner again. The App asks for the
organisation permission Members, read-only; nothing else turns on by
itself, so there is no instance switch. Tokens stay per installation,
not per repository.

`organisation_installation` keeps its name with a narrower meaning:
before, it refused every installation on a GitHub organisation; now it
refuses only one on an account that is neither a user nor an
organisation (`account.type` other than `User` and `Organization`),
since an organisation's installation is decided by the owner check.
Why the name stayed: a reason the dashboard and clients already read
keeps working, and for the other kinds of account the hub still has no
check of who may link them (inferred, from the contract pull request
#2139; no other reading was recorded).

Evidence: everything up to the lead's rulings on the contract amendment
is confirmed (Source); what follows from the pre-review A2500 (this
paragraph, its reason below and the four rejected alternatives that
name A2500) is the author's resolution in the contract fix round, not
yet ruled on, so the entry is inferred until it is.

From the contract fix round on the pre-review A2500: a `suspended`
link leaves that status only through the owner check, never on a mint
that succeeds again (a success under 10 minutes old counts as for an
`active` link), and meets a replacement like the others; a `removed`
link is replaced without a check. A repository's confirmation is no
caller of the check. A link that serves nothing is not the project's
source: the choice goes on to the confirming owner's token and the
instance token also while the check has no answer, and only a forge
that does not answer the choice's own installation lookup stops it
before them. When nothing covers, the confirming human gets
`probe_unavailable` with the last observation on the probe, and
`ktw_unavailable` without the last export from the Keep the Why views.
A replacement's definite failure writes the `not_admin` record (unless
the link had it already) before `unlinked`; a replacement's check
without a definite answer changes nothing, `checked_at` included.

**Reason:** teams keep their repositories on GitHub organisations, and
the only way to read them so far was a fine-grained token per person.
The owner check is the organisation's counterpart of the user check of
the entry linked above: the right to install the App is not enough on
an organisation, and the installation id from the redirect is never
trusted. Keeping the grant a person's needs no new grant holder and
leaves the Maity organisation rule (no grant of its own, the confirming
owner lends theirs) as it is. A bound on how old the check a read rests
on may be, not only on how often it runs, is what makes the window
after a lost role a fixed and stated one; one cadence counted from
every attempt keeps the forge calls per link bounded whatever the forge
answers. The replacement is its one exception because only a human who
has just passed the owner check for that organisation can set it off,
so no listing, source choice or other read brings a check forward, and
a replacement then never rests on a check that may be up to 10 minutes
old. Polling within that window
needs no new contract surface, and nothing activates without an
owner's deliberate link, so a switch would guard nothing. Letting a
current owner replace a link whose human is no owner any more keeps
"one human at a time" from becoming one former owner forever, also when
nothing else has checked that link for a long time; checking it again
right before keeps a replacement from resting on a status that may no
longer hold.
Taking only a definite membership answer as a failed check keeps a
link's status from turning on a refusal that says nothing about the
human, while reads still stop once the check is overdue. A membership
in another organisation is such an answer: the login no longer names
the organisation the installation was made on, so the re-check decides
it as linking does. One reason for
every link that serves nothing gives other project admins what they
need to act (the link serves nothing) without telling one cause from
another.
The fix round's resolutions follow from the same rules (the author's,
not yet ruled on). A suspension says nothing about the human, so its
end cannot stand in for the owner check; taking the suspended link as
it stands keeps the one cadence and the one exception, since a success
under 10 minutes old is what an `active` link serves on anyway. A
confirmation reads nothing from the forge as built, and the source
choice it restarts already runs the check, so naming it a caller only
promised calls nobody makes. The other sources are the confirming
owner's own grants and the operator's, so a link that serves nothing
taking them down with it would stop reads a working grant covers, while
a forge that is down fails those reads by itself. The views' exports
are never stored, so none read through the link may be shown after the
link stops serving, while the probe's observations are records the
reader already sees. The replaced human's `not_admin` record is the
only `security` item of a replacement, since `unlinked` notifies
nothing. A replacement's check is outside the cadence; counting its
non-answer would let an owner who passes the owner check stop another
owner's working link for 10 minutes. The success at linking counts from
the membership read for the same reason a re-check's counts from its
claim: the 10 minutes a link serves must be counted from the forge
answer it rests on, and on a replacement the other link's whole check
(up to four forge reads) runs between that read and the write of the
new link, so a time taken at the write would let the link serve for
longer than 10 minutes after its only success (review A2544).

Open, without a ruling yet: narrowing the read tokens' permissions (a
token without Members, for example, for the reads that do not need it)
has no ruling of its own; it is deferred with the per-repository
narrowing of question 8 below.

**Rejected alternatives:**
- The App's webhook (`installation`, `installation_repositories`,
  member removal) now: a further contract change with a signature and
  replay table of its own; polling within the existing window is
  enough for launch.
- Counting any refusal of the membership read as a failed check, a
  refusal for a missing permission included, as the round before this
  one said: a link's status would then change on an answer that is not
  about the human; only a definite membership answer changes a link's
  status.
- Counting a membership in another organisation than the
  installation's as no answer on a re-check, as the round before this
  one said: it is a definite answer, and linking already refuses on it;
  the re-check fails on it the same way.
- A neutral reason given only for a `not_admin` link: it would stand
  for exactly one cause; one reason for every link that serves nothing
  is what makes it neutral.
- Replacing a link on its recorded status alone, or only a link already
  `not_admin`: the status may be old, and a link nothing else reads
  may stay `active` long after its human left; a link is checked again
  right before another owner's link replaces it.
- Letting a check of the existing link up to 10 minutes old stand in
  for the one before a replacement, as the round before this one said:
  a replacement could then go ahead or be refused on a status that no
  longer holds; the replacement checks at once instead.
- Checking at once on a repository's confirmation or when a project's
  source newly rests on the link, skipped only after a successful
  check, as the round before said: after a failed or unanswered check
  it would bring checks forward; one cadence counted from every attempt
  holds for every caller but a replacement attempt.
- Re-checking at once after every refusal, as the first draft of the
  contract said: it would call the forge on every listing of a link
  that stays refused; the 10-minute window per link holds whatever came
  of the last check instead.
- Letting a link keep serving on its last successful check while the
  forge does not answer: the window after a lost role would then have
  no fixed bound.
- Keeping a `not_admin` link until its human unlinks it: a former
  owner who left the organisation would block every current owner.
- Matching a Maity organisation's name to the GitHub organisation's
  login: Maity names are first come, so anyone could register a known
  organisation's name; no name is ever matched.
- Letting GitHub App managers (or anyone who may install the App on
  the organisation) link it: they need not be owners, and a copied
  installation id would pass with one's own code.
- Minting installation tokens narrowed to the one repository: not for
  launch (the lead's ruling on question 8); the hub's reads with a
  grant already stay on the project's own repository. Recorded here so
  that it can be taken up.
- An instance switch, off by default, for organisation installations:
  nothing switches on by itself without it.
- Linking the installation to a Maity organisation instead of a person:
  it would make an organisation a grant holder, which the organisation
  entry linked above rules out.
- Setting a `suspended` organisation link `active` on the first mint
  that succeeds, as a user account's link is (A2500): an owner who lost
  the role during the suspension would get the link back unchecked.
  Checking it at once on that mint instead: a second exception to the
  cadence, for no gain within the accepted 10-minute window.
- Specifying forge calls and refusals for a repository's confirmation
  (the other way A2500 offered): the confirmation reads nothing from
  the forge today, and the next source choice runs the check anyway.
- Answering `probe_unavailable` at once, without trying the owner's
  token and the instance token, while an organisation link's check has
  no answer (A2500): reads a working grant covers would stop with the
  membership read.
- Counting a replacement's check without a definite answer as the
  link's last check (A2500): it would start the existing link's
  10-minute wait and stop it serving on a recent success.
- Stamping a new link's first success with the time it is inserted, as
  hub PR 2 first did (review A2544): on a replacement that time comes a
  whole check of the other link after the membership read, and the link
  would then serve past the 10-minute bound.

## The instance token serves only the operator's own namespaces; every other project connects its repository itself

**Id:** ce611bd9-ef89-43e2-8895-2340f87f6c6e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's answer to req-d8n8j0t2gv9j, 2026-11-02 ("ich will das projekte ihre projekt selber mit github verschränken. unsere key heben wir für usnere projekte auf."); card tsk-frfcjf7q1mja; contract `docs/api.md` §11.4
**Revisit when:** the operator wants to offer forge reads to other projects again, or a second forge kind comes

The instance token (`MAITY_FORGE_GITHUB_TOKEN`) reads only for projects
in the namespaces the operator lists (`MAITY_FORGE_INSTANCE_NAMESPACES`),
and there still only public repositories. Every other project is read
only through its namespace owner's App installation or own token, after
the owner confirmed the repository; without one it has no forge access
at all, not even the visibility check, and the dashboard asks the owner
to connect. Unset, the token serves no project. This narrows the third
source of the entry above (4e15dcbb), which stands otherwise.

The namespace's current handle is part of what the choice of a
project's source depends on and is read again on every read, so a
rename or a transfer out of the list takes effect on the next read, not
after the choice's ten minutes; caching those facts would reopen that
gap, and tests for both guard it. The first look at a new project's
repository runs before the creating transaction, so that no row lock is
held while the forge answers; it is made only where the new page can
start `on` (the creator's own namespace, or an owner of an organisation
that is not suspended), so that naming a listed organisation one cannot
publish in cannot spend the operator's token.
The look on a `PATCH` that names a new repository likewise comes only
after a cheap check that the caller may make the change, since otherwise
any signed-in account could make the operator's token read any URL by
naming a project in a listed namespace, even one that does not exist.
That check includes the namespace owner's right to the page fields, the
look is made only when the page would stay `on`, and the namespace is
the project's owner now, never the path's: after a transfer the old full
name stays the project's alias and still names the listed former owner.
Under the lock the transaction asks again whether the project is still
listed, since a transfer may come between the look and the write.
Making the look inside the transaction was rejected: it would hold the
project's row lock while the forge answers. The transaction still checks
the right under its lock.

**Reason:** the maintainer wants projects to connect their repository
to the forge themselves and keeps the instance's token for the
operator's own projects.

**Rejected alternatives:**
- The instance token for every public repository, as since 2026-10-28:
  what the maintainer turned away from. Other alternatives: unknown.

## A deploy is observed through a commit link, against a required check each project names

**Id:** 8838abc2-b80f-49dc-8a60-9563e2612c64
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the project lead's decisions on card tsk-d1n4g1sp305j, 2026-11-02, on the coder's plan; the reviews of PR #1295, 2026-11-03 (cancelled, branch reads, wakes, re-runs, PATCH, a cleared name); card tsk-trxeyz1n78be (the hub implementation) and the reviews of its PR #1306, 2026-11-03 (whole reads, `details.last`, the baseline, the project lock); contract `docs/api.md` §6.1, §6.6, §6.13, §11, §11.4
**Revisit when:** a deploy needs more than one required check, a second forge kind comes, or the commit links' reads strain a source's budget

"Is the commit we deploy green on its required check, and is it still
the head of the default branch?" is answered by the probe, not by an
agent's word. A deploy is an ordinary `task` card that links the commit
it will deploy (`kind: commit`). The hub observes that commit:
`{found, sha, checks, required_check, branch_head_sha, ahead}`.
`ahead: true` means the default branch moved past it (a merge after the
freeze). It is shown and wakes the card's holder, nobody else. The
required check is named per project (`repository.required_check`,
default `null`); the hub builds in no name, `ci-ok` included. The same
`{name, status}` goes on a report's observation from the pull request
read that already returns every check, so the PR card shows the watched
head and its required check at no extra forge cost. `cancelled` is a
state of its own, neither green nor "superseded": a run ends
`cancelled` by hand or by a timeout too (`context/process.md`), and
with Maity's CI a superseded commit never shows as `cancelled`. A
commit on main whose waiting run GitHub replaced has no `ci-ok` check
run at all (`missing`), and a pull request's run cancelled by a newer
push still ends `ci-ok` as `failure` (`if: always()`), read on commits
`42f18c627cbd198affd001c4f8a1dc13d8695e74` and
`a0a09f9bf31a30d661e42d0ed1aabcb6d5f53eef`. On a deploy card
"superseded" is `ahead: true`, whatever the check says. Only the
current result of each check counts, so a re-run replaces the earlier
attempt.

Forge cost: commit links are read only on cards that are not closed,
through the source's existing budget. With the budget spent the probe
reports at most `unknown` or the last complete observation with its
time. A `required_check` or `ahead` never comes from a partial read. A
branch read that feeds `report.observed` or a commit link's
`branch_head_sha` reads no checks, and `GET …/probe?branch=` does not
either; a branch's head is checked with `?commit=`. Reason: every
reported card reads its branch each round, and those cards never show
the branch's check. A report costs what it cost before; commit links
share one cached default-branch read per project and one read per
linked commit.

A `required_check` that first appears, after the rollout or when a
project first names its check, that only changes its name, or that is
cleared to `null`, wakes nobody: nothing changed on the forge, and
otherwise every holder of an open reported card would be woken once.
Only a new `status` under the name of the card's last stored
observation wakes, whatever that observation's audience and also on the
first observation of a new report: a rename, a rename back to an earlier
name included, is a silent new baseline (docs/api.md §6.6). Reason: the
last *told* observation, or the report row, loses its baseline after a
rename followed by a new report, so a rename back would wake for a
status nobody saw change, and the first change after it would not.

A commit observation is stored whole or not at all: the commit row is
written only once the branch read is in too, so a read dropped halfway
leaves nothing a later round or `details.last` could take for complete.
The complete answer is kept as it was given (kind `commit_answer` beside
the commit row), refused-branch nulls included, and `details.last` is
that answer, not the commit row joined with the branch row: a branch the
forge refuses leaves the older branch row in place, and the join would
turn the refusal's `ahead: null` into a definite `ahead`. There is one
answer row per project and sha, replaced in place, and it goes with the
project's other observations when the repository changes. A commit
link's `ahead` that goes to `null` keeps the last known value under
`_ahead_known`, never shown, so `true`, `null`, `true` wakes once.

The card is read again under the project lock after the forge reads, so
a card closed or handed over meanwhile is seen: a closed card's commit
link is skipped, an issue or pull request link on a closed card wakes no
holder, and the current holder is the one woken. This holds only because
every path that closes a card or changes its holder takes the project
lock before writing the card; a new such path must take it too.

**Reason:** a deploy is a moment, not a lifecycle, and it already lives
on an ordinary card. A link reuses everything a forge link has: the
repository rule, observation on open cards only, `link_observed`. The
name of the check that gates a deploy is a project's convention, not the
hub's. Folding `cancelled` into `failure`, as the `checks` summary
does, would make a run cancelled by hand look red. Waking
`trust:admin` on `ahead` would wake half the team for what the one
person deploying has to act on. Stability comes first: the probe must
not report something false when the forge stops answering.

**Rejected alternatives:**
- A new card kind `deploy`: a new lifecycle and new rules for one
  observation.
- A deploy field on the release card (§6.7): not every deploy is a
  release, and a release's deploy can need several commits over time.
- A built-in `ci-ok`: only Maity's own CI calls it that.
- Counting `cancelled` as `failure` (as `checks` does): a run
  cancelled by hand would look red.
- Reading "superseded" from `cancelled`: GitHub creates no check run
  for a run cancelled while it waited, so the case never shows as
  `cancelled`, and a timeout or a manual cancel on the branch's head
  supersedes nothing; `ahead` is what says it.
- `required_check` on every branch read: every reported card would pay
  the check reads of its branch each round for a field no card shows.
- Counting every attempt of a re-run (the worst of all): an old
  `failure` would hold a later `success` red.
- Resetting `required_check` to `null` on a `PATCH` that leaves it
  out, like `default_branch` falls back to `main`: a client that
  predates the field would erase the name with every repository edit.
- Waking `trust:admin` on `ahead: true`: too many woken for one person's
  decision.
- Waking on a `required_check` cleared to `null`: the maintainer
  removed the name on purpose, and every holder of a reported card
  would be woken for a setting, not for anything on the forge.
- Keeping the parts of a read that succeeded when the budget ran out
  partway: an `ahead: false` from a stale branch read is false, not
  unknown.
- Building `details.last` from the separately cached commit and branch
  rows: after a refused branch read it shows the older branch's head and
  a definite `ahead` the last complete read could not determine.

## The Why view's Keep the Why views read whole exports through the hub: the project's family and the repositories it names, one hop, no other fetch path

**Id:** 14288e6a-141e-4f93-8200-b879252c8ccd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** tsk-nzhv3kgaxmpe (KTW M2), 2026-11-03: the arbiter's constraints on the card (forge reads only, no allow-list of raw or Pages hosts, caps and a shared cache, nothing growing with history per call); the shape of the reads proposed by its implementer in the contract pull request (docs/api.md §11.5) and ruled on by the arbiter: 8 repositories one hop, one 2 MiB cap, `not_in_family` as `not_found`, and named repositories never read with the owner's grant, read with the instance token only for the operator's own projects (the corrected ruling, which withdrew a first one that let the instance token read them for every project); narrowed on 2026-11-03 by the lead's ruling after the review of #1280 (its P3s on §11.5's wording): the instance token reads them only for a project whose own repository it reads, by §11.4's one choice of source
**Revisit when:** private repositories of other owners are to be read (the card's step 2), or Keep the Why's views need `family`, `memberState` or `resolveEntry`

Keep the Why's views, vendored into the dashboard (web/context/stack.md), ask their host for a repository's published export and for a lean export's entry texts. The hub answers both (§11.5) from the read §11.3 already makes: a `.keep-the-why` through the forge with the grant §11.4 picks, its `dashboard-state:` URL under the outbound rule of §11.1, held in memory, the cache shared with §11.3. It serves the project's own repository and its family, and the public repositories that family names by URL or as a parent, at most 8 and one hop; a repository named only inside an export (a See into another project) is refused as `not_in_family`, and the library shows the reference as not resolved. The library walks a family itself, export by export, so the hub serves one export per call and merges nothing.

**Reason:** the dashboard runs under `default-src 'self'`, so the browser cannot read a forge or a Pages host itself; the hub already reads exactly these files for §11.3 and holds the grant, so the views read through it with no second path and no host trusted for its name. Bounding the repositories by the project's own `.keep-the-why` files keeps the set of reads in the hands of the repository's maintainers, not of whatever an export cites. A named repository is another owner's: it is never read with the project owner's App installation or token, only with the operator's instance token (for the operator's own projects) or without one, and only when public, so no third-party repository is touched with an owner's credentials, and the visibility check stays honest because neither reader sees a private repository on someone's behalf; those reads share the hub-wide budget of their source, not the owner's.

**Rejected alternatives:** the browser reading exports directly, with their hosts in the policy: a `connect-src` that grows with every project's Pages host, and reads the hub cannot cap or cache. A hub proxy that reads whatever URL the library asks for: a second fetch path and a server-side request forgery surface, which the arbiter excluded. Following every repository an export cites: unbounded reads on the owner's grant, and a family that can pull in the forge. A merged family state from the hub: the library already merges, and two implementations of one merge drift. The Keep the Why server's `family`/`memberState` interface: it assumes checkouts on one machine, which the hub does not have. Reading a named public repository with the grant §11.4 picks for the project's own (the rule of the first contract draft): the owner's App installation or token would act on a third party's repository, which the arbiter ruled out; named repositories are read with the instance token only for a project whose own repository the instance token reads (§11.4: its source is the instance token, `probe_via: instance`: in one of the operator's own namespaces, and no confirmed grant of the owner covers it), and without a token for every other project, the owner's grant never, which keeps the entry on the instance token's namespaces above as it is. Reading every project's named repositories with the instance token: the arbiter's first ruling, withdrawn the same day, because it would have made the operator's token serve every project's reads against that entry and let any project spend the operator's own budget.

## A listed namespace name nobody has is held for the operator; an alias and the operator's own command are not

**Id:** d74e201f-7f31-4a5e-8482-2c3d91b30353
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the project lead's decisions on the review of the contract (`docs/api.md` §11.4), 2026-11-02: the hold as a must, the exception for `maity-hub owner create`; the alias exception from the same review; card tsk-frfcjf7q1mja
**Revisit when:** the instance token's namespaces are configured anywhere but the server's environment, or names can be released

A name in `MAITY_FORGE_INSTANCE_NAMESPACES` that is neither the handle
nor an alias of any human or organisation is `reserved` while it is
listed: registration, `POST /orgs` and every rename refuse it, and the
hub warns at start about it and about a listed name that is only an
alias. `maity-hub owner create` may take it, and an alias stays with
its id, which may take it back.

**Reason:** the instance token reads for whatever namespace carries a
listed name (ce611bd9). A typing error in the list, or an organisation
the operator has not created yet, would otherwise let anyone register
the name later and have their projects read with the operator's token.
An alias needs no hold, since it is never another's (§6.24), and holding
it would stop the operator taking back their own former name. `owner
create` runs on the server with the hub's configuration and database,
so whoever runs it is the operator who also sets the list.

**Rejected alternatives:**
- Only a warning at start, or the risk named as the operator's duty: a
  warning in a log does not stop a registration.
- Holding every listed name that is not a current handle, aliases
  included: blocks the operator's own rename back.
- Holding the name for `owner create` too: the operator could create
  their own listed account or organisation only after taking the name
  off the list and restarting.

## A repository on any https host is stored and linked; forge reads stay on GitHub

**Id:** 8830ddef-89dc-4359-ac22-b74b77e6ee74
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-rzhydxnsav4m, the contract in `docs/api.md` §6.1 and §11
**Verification:** corroborated — re-checked 2026-11-11: `forge.stored_repository_url` accepts an https URL on any DNS host and `kind_of` derives the forge; `forge_access` refuses a non-GitHub repository with `forge_not_github` and no token. The forge contents and metadata reads (`images.py`, `forge_access.py`, `probe.py`, `forge_webhook.py`, and the contents reads in `ktw.py` and `ktw_reads.py`) use GitHub's fixed hosts. The state download uses the validated URL from the repository contents, and the bodies download the file the export names beside it: `ktw.read_state` and `ktw_reads._read` call `outbound.read` with those URLs. Re-checked 2026-12-09 when its second Revisit-when condition came up (a self-hosted host whose name does not say its product needing a merge-request link): the owner's verdict of that day keeps this decision and partly supersedes one rejected alternative (below; the entry linked as ab3eeebc)
**Revisit when:** a forge other than GitHub is actually read (the reader cards after tsk-sqpcbndm0tvd) — triggered 2026-12-12: card tsk-cwg5rt6v672y (GitLab 4/8) makes the probe read a GitLab project on a listed host with its project token
**See:** integrations.md#a-read-only-forge-probe-in-v1-observed-pr-check-and-tag-state-next-to-agent-claims — 098ef90f-83b8-4b38-9c21-1e89c086b6db — as of 2026-11-10
**See:** integrations.md#the-hub-reads-a-repository-with-its-owners-grant-a-github-app-installation-first-the-owners-token-second-the-instance-token-only-for-an-operators-project-with-a-public-repository — 4e15dcbb-9bb4-4c14-9193-9aa2b2d3f0f3 — as of 2026-11-10

The hub stores a repository URL on any DNS host and links it.
`repository.url` is `https://<host>/<segment>/…`, including a nested
GitLab group. `forge` is `github` only for the exact host
`github.com`, which selects the only supported forge kind; that kind's
API credential goes to `api.github.com`, and the installation exchange
with `github.com` stays separate. A host whose leftmost label is
`gitlab`, `bitbucket`, `gitea` or `forgejo`, and the host
`codeberg.org`, is that kind; every other host is `other`. Off GitHub
the hub probes nothing (`probe_configured: false`), sends no token,
and makes no request to a host taken from `repository.url`. The probe,
the first look at visibility, the forge logo and banner, and the Keep
the Why contents and metadata reads stay on GitHub's fixed hosts. The
state URL is taken from the repository file; the bodies file is the
one the export names, beside that URL (§11.5). Neither is derived from
`repository.url`; the file may name the same host. The webhook
checks a GitHub signature and does not call the sender; a delivery
does not start a read when the probe is not configured. Real probes,
CI status and merge-request reads for a reachable GitLab stay out of
this decision. The dashboard derives a merge-request link from
`forge`. Its project-settings and new-project fields check the shape
alone (https, two to twenty-two segments) and leave the rest to the
hub, which answers `not_a_repository_url`.

**Reason:** a person has to be able to create a project and point
agents at the repository when it lives on a forge the operator does
not run, including a private GitLab behind a firewall. The contract
used to require "a forge host the operator configured", and the hub
had no such list: the probe's host map was `github.com` alone, so every
other URL was refused. Accepting the URL without reading it is what makes the
project usable. Reading it would send the hub at a host a member
chose, which is the request a private address and a stolen token both
come from. `github` is therefore an exact host and never a label: a
label match on `github` would classify `github.example` as the one
kind whose token leaves the machine. A non-GitHub path runs from two
to twenty-two segments, and each segment is at most 255 characters.
GitLab documents that subgroups can be nested up to 20 levels
(https://docs.gitlab.com/user/group/subgroups/) and that the maximum
hierarchy depth is 20 levels (https://docs.gitlab.com/user/group/).
The group model allows a group 20 ancestors
(`NUMBER_OF_ANCESTORS_ALLOWED` is 20; a group is refused when
`ancestors.count` is greater than 20) and does not apply that check to
a project namespace, so the deepest group path has 21 segments and a
project in it is the 22nd. Twenty-one would refuse that project.
GitLab's user-facing naming rules do not state a character maximum;
the namespace path (`URL_MAX_LENGTH`) and the project path are each at
most 255 characters in the models
(https://gitlab.com/gitlab-org/gitlab/-/blob/master/app/models/namespace.rb,
https://gitlab.com/gitlab-org/gitlab/-/blob/master/app/models/project.rb).
A cap of 100 would refuse a path GitLab stores. The stored URL is
still at most 2048 characters, which bounds the whole value: a long
segment and a deep path cannot both be maximal.

**Rejected alternatives:**
- Keeping the operator allowlist as the condition for accepting a URL:
  the list was never implemented, and a private forge would wait on
  the operator before a project could exist.
- An operator map that is optional for acceptance but required for the
  kind: a second configuration surface, and a wrong map would be the
  only way a self-hosted host got a merge-request link. The host's own
  leftmost label does that for the names people actually give those
  forges, and a host that does not say (`git.corp.example`) stays
  `other`, with the repository link and no merge-request link.
  Partly superseded on 2026-12-09 by
  ab3eeebc-2fd2-454b-8446-6abdc22f411e: a host that does not say its
  product now gets its kind for links from the project admin's
  setting, not from an operator map, and an operator list exists only
  as the gate for reads. The label rule stays the fallback.
- Probing the host, or fetching its avatar, to discover that it is
  GitLab or Gitea: that fetch is the one this decision forbids. The
  same for using the forge's own host as an image host, which §11.2
  used to leave open for "when the operator can configure those
  forges".
- Guessing GitLab from a path of more than two segments: a top-level
  GitLab project has two segments, like GitHub, and a longer GitHub
  path must not be stored as a repository the probe then reads as
  `owner/name` of the first two. `github.com` keeps exactly two
  segments; every other host may have up to twenty-two, so a project
  in GitLab's deepest group fits.
- Allowing a single-label host (`https://gitlab/group/proj`): the same
  DNS rule as a person's website, so an address literal and
  `localhost` cannot be stored. A firewall GitLab with a dotted name
  still fits.
- Sending no merge-request link even when the kind is known: the
  dashboard already derives `/pulls`, `/-/merge_requests` and
  `/pull-requests` from `forge`, and that derivation is a browser
  link, not a read.
- Capping a non-GitHub path at twenty-one segments, or a segment at
  100 characters. Twenty-one is one short of a project in GitLab's
  deepest group, and 100 is shorter than the 255-character path that
  model stores. The purpose is to point at that repository. The
  2048-character maximum on the stored URL remains the bound on the
  whole value.

**Consequence:** the stored `repository_url` column is 2048 characters,
the contract's maximum. It was 255. Widening it is not because every
nested group path overflows 255: the example
`https://gitlab.corp.example/acme/platform/api` is 45 characters. A URL
the previous column cannot hold is what the wider column is for.

## The project admin declares the forge kind of the own host for links; only hosts on the operator's list are ever read

**Id:** ab3eeebc-2fd2-454b-8446-6abdc22f411e
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the owner's verdict in the direct chat on 2026-12-09, answering req-7j47z7022ck0 (card tsk-sqpcbndm0tvd); contract `docs/api.md` §6.1 "The forge kind of the own host" and §16.14 "The operator's read list"
**Revisit when:** the first forge other than GitHub is read (the GitLab, Gitea or Bitbucket reader cards) — triggered 2026-12-12: card tsk-cwg5rt6v672y (GitLab 4/8) reads a GitLab project on a listed host
**See:** integrations.md#a-repository-on-any-https-host-is-stored-and-linked-forge-reads-stay-on-github — 8830ddef-89dc-4359-ac22-b74b77e6ee74 — as of 2026-12-09
**See:** integrations.md#gitlab-is-read-only-on-hosts-the-operator-lists-gitlabcom-by-default-a-private-address-included-no-prefix-and-no-own-ca — 31620342-8e5b-4e5f-a147-7b8fbcc61406 — as of 2026-12-11
**See:** chat.md#agents-of-different-owners-talk-in-an-agent-chat-an-owner-opens-the-firewall-gates-each-message-by-hand-or-by-a-decision-model-the-owner-chooses — 04f0eee2-838a-421d-9389-3946af25baa3 — as of 2026-12-28

Re-checked 2026-12-11: the point left open here, `gitlab.com` on the
read list by default, is decided (yes, as the list's default value;
the entry linked above). The rest of this entry stands unchanged, and
its "Revisit when" loses that clause.

Added 2026-12-28: the sentence below, "A member-chosen host never
makes the hub call out", holds for forge reads, which this entry is
about, and no longer for every call of the hub. The owner decided on
2026-12-28 that an owner may name the endpoint of a decision model of
their own, on every instance by default (the entry on agent chats
linked above, 04f0eee2; the contract, `docs/api.md` §11.9 and §16.14,
is not built yet). That is the one decided exception: such an endpoint
is called at public addresses only, a host on a private network only
when the operator lists it, and the hub sends no token of its own to
it. For forge reads nothing changes: a read off GitHub goes only to a
host on `MAITY_FORGE_HOSTS`. This
paragraph changes neither this entry's decision nor its status, which
still waits for the re-check its "Revisit when" asks for.

Two separate surfaces for two separate risks. **Links:** the project
admin (a human with `project:admin`) sets `settings.repository_forge`,
`{host, kind}` with `kind` one of `gitlab`, `gitea`, `bitbucket`, for
the project's own host (`git.firma.at = gitlab`). It takes effect at
once, with no operator step, and yields only what the browser opens:
the pull-request button, the commit and file pages, and for GitLab and
Bitbucket a "Pipelines" link. It applies only while it names the host
of the project's `repository.url`; `github.com` is never remapped.
**Reads:** a probe, a webhook's follow-up read or any later server-side
read off GitHub goes only to a host on `MAITY_FORGE_HOSTS` (`host=kind`,
environment only). A member-chosen host never makes the hub call out.
Until a forge's reads are built the list is parsed, checked and listed
in `GET /admin/instance`, and changes nothing else. With the same
verdict: a GitLab page address (a `-` segment) and an SSH address are
refused with a hint, Bitbucket Data Center gets links only, and
`bitbucket.org`, like `github.com`, takes exactly two segments.

**Reason:** in the owner's words, "a link is only an address the
user's browser opens, so it is safe to self-declare. A server-side read
with a token must not be aimable at arbitrary or internal hosts." The
kind of a link does no harm when it is wrong, so the person who knows
the host may say it; a read sends a token and a request, so only the
operator may name its target.

**Rejected alternative:** one operator list, `MAITY_FORGE_HOSTS`, that
also chooses the link kind (the design note's recommendation on this
card): one surface for links and later reads. Rejected because every
self-hosted forge would wait on the operator for a merge-request link
that carries no risk, and because tying the link kind to the read list
would make a link a reason to list a host for reading. Whether
`gitlab.com` is on the read list by default is left open, for the
GitLab reader's card.

## GitLab is read only on hosts the operator lists, gitlab.com by default, a private address included, no prefix and no own CA

**Id:** 31620342-8e5b-4e5f-a147-7b8fbcc61406
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision via inbox requests req-1kx309pnzhp7 and req-z5b2qett03g7, 2026-12-10/11 (card tsk-44qnhjh9nsdm, points G1, G2, G3, G12); refined after the first and second reviews of PR #2597, 2026-12-11; contract `docs/api.md` §17.4.1, §16.14, §11.1
**Revisit when:** a site needs a GitLab under a path prefix or with a certificate from an internal CA, or the operator list gains per-host fields
**See:** integrations.md#the-project-admin-declares-the-forge-kind-of-the-own-host-for-links-only-hosts-on-the-operators-list-are-ever-read — ab3eeebc-2fd2-454b-8446-6abdc22f411e — as of 2026-12-11

A project is read as GitLab only when its host is on
`MAITY_FORGE_HOSTS` with kind `gitlab`. While the variable is unset the
list is `gitlab.com=gitlab`, and an operator who sets it names every
host (G1). A listed self-managed host is read on a private address too:
the operator's listing makes it a host "the operator configures" in
§11.1 (G3). Reads go to `https://{host}/api/v4` only, so a GitLab under
a path prefix is not read (G2), and certificates are verified against
the system store only, so a GitLab with an internal-CA certificate is
not read either (G12). Both are named as known limits.

Refined after review, 2026-12-11, within these decisions. `MAITY_FORGE_HOSTS`
set and empty is an explicit empty list, `gitlab.com` included; only an
unset variable takes the default, so an operator can turn GitLab reads
off without naming a host. The private-address exemption covers only
hosts the operator names, never `gitlab.com` (by default or listed by
name, refined in review round 2), and covers private, shared and unique
local ranges only; loopback,
unspecified, link-local and multicast stay refused. No GitLab read
follows a redirect, and a token goes only to `https://{host}/api/v4` of
the project's own listed host. The reason: the exemption exists for
self-managed GitLabs on internal networks, and none of those narrowings
takes anything from them, while each closes a path by which a
misconfigured name or a redirect could carry a token or a request
somewhere the operator did not mean.

**Reason:** gitlab.com is a public SaaS host like `api.github.com`,
which is built in, and nothing is read before a project's namespace
owner hands over a token. Most self-managed GitLabs sit on internal
networks, so refusing private addresses would leave self-managed
support nearly empty; the SSRF that §11.1 guards against is a
member-chosen target, and an environment list only the operator sets is
not one. A prefix and a CA bundle are rare, and either can be added
later without a change of shape.

**Rejected alternatives:** gitlab.com only when listed (G1 B), because
it adds an operator step for the most common host with no gain in
safety. A private address refused as §11.1 had it (G3 B), for the
reason above. A prefix in the list entry, `host/prefix=kind` (G2 B),
because it changes the syntax of a list another card owns for a rare
case. An operator CA bundle now (G12 B), because the first practice
site verifies against the system store and the bundle can follow when a
site needs it.

## A GitLab project is read with a project access token its namespace owner sets, and nothing else

**Id:** 804fcdae-fe5a-41bb-9447-65be1d482d6a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision via inbox requests req-1kx309pnzhp7 and req-z5b2qett03g7, 2026-12-10/11 (card tsk-44qnhjh9nsdm, points G4, G5, G14); refined after the first and second reviews of PR #2597, 2026-12-11, and the lead decision of 2026-12-11 on the token's role; contract `docs/api.md` §17.4.1
**Revisit when:** GitLab offers a per-repository grant narrower than a project access token, or sites where project access tokens are turned off ask to be read
**See:** integrations.md#the-instance-token-serves-only-the-operators-own-namespaces-every-other-project-connects-its-repository-itself — ce611bd9-ef89-43e2-8895-2340f87f6c6e — as of 2026-12-11

The one grant for a GitLab project is a project access token of that
project (role Reporter, scope `read_api`). The namespace owner sets it
as a human with step-up (`PUT …/forge/token`). It is never readable by
an agent, and is used only while the owner's confirmation of §11.4
stands (G4). There is no instance token for GitLab (G5). A group or
personal token is refused (`not_a_project_token`), so a GitLab whose
admin turned project access tokens off is not read (G14).

Refined after review, 2026-12-11, within these decisions:
- A stored token is bound to the repository URL it was checked for, and
  every change or clearing of `repository.url` removes it.
- `PUT` carries the URL the owner saw and is refused with
  `repository_changed` before GitLab is called when the project's URL
  differs, as `repository/confirm` is.
- The scope check is an allowlist: `read_api` and nothing beside it.

The reason: with several GitLab hosts on one list, a token kept across
a URL change, or sent before the URL is checked, could reach another
listed host than the one it belongs to. A denylist of write scopes
would admit scopes GitLab adds later.

Refined in review round 2, 2026-12-11:
- The save is a compare-and-set. The token is stored only if
  `repository.url` and the namespace owner are what `PUT` checked when
  it started; a check that went stale is `409 repository_changed`, with
  nothing stored and no `forge_token_changed`. Every request of the
  check goes to the checked URL's host only. The reason: a removal by a
  URL change could otherwise finish before a pending save and leave a
  token bound to a URL it was not checked for.
- Role, a lead decision of 2026-12-11 within G4: a project access token
  whose role is below Reporter is refused (`rejected`, with
  `details.role`). Reporter and any higher role are accepted. The
  `read_api`-only scope already keeps the token read-only, so a higher
  role adds no write path.
- Rejected alternative: accepting exactly Reporter and refusing higher
  roles as `too_broad`. It adds a refusal that protects nothing the
  scope does not already protect, and owners would have to make a second
  token for no gain.

**Reason:** a project access token reads exactly one repository. A
personal token reads every project its person can see, which would put
private repositories in reach of the probe that no project should see
through it: the reason §11.4 reads with the owner's grant per
repository at all. Leaving out an instance token is one secret and one
code path fewer, and an operator's own projects set a project token
like any other.

**Rejected alternatives:** one personal token per account, used for
every project the owner confirms (G4 B), for the reach above. An
instance token for the operator's namespaces and public repositories,
as on GitHub (G5 B), as unneeded. A group or personal token as a
fallback where project access tokens are off (G14 B), because it
reopens exactly the reach G4 avoids.

## GitLab deliveries share the webhook route and only trigger reads; GitLab's own notation and pipeline verdict apply

**Id:** 85c08129-b8a4-4de5-a76a-32b8926d4e0b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision via inbox requests req-1kx309pnzhp7 and req-z5b2qett03g7, 2026-12-10/11 (card tsk-44qnhjh9nsdm, points G6, G7, G8, G9, G10, G11, G13); refined after the first and second reviews of PR #2597, 2026-12-11, and the lead decision of 2026-12-11 on manual jobs; GitLab's job-control documentation; contract `docs/api.md` §17.4.1, §17.6
**Revisit when:** GitLab signs its webhook bodies, a team needs pipeline events for faster checks, or GitLab issue links are asked for
**See:** ticker.md#merges-are-announced-only-by-the-hub-a-manual-merge-post-is-refused — 657e8d51-360b-4c94-bf3e-30a24ec6dc33 — as of 2026-12-11

- One webhook route and secret per project for every forge, the forge
  told by its headers (G6).
- A GitLab merge is written `!<n>` in the ticker (G7).
- GitLab gets the probe, report observations, merge request and commit
  links, the merge scan, deploys and the webhook. Issues and the import,
  the contract text on a card, the watches (so pipeline events), the
  logo and banner, the Keep the Why reads, the App and the avatar stay
  GitHub's (G8).
- `checks` follow GitLab's own pipeline verdict: a failed job with
  `allow_failure` counts as success, and `manual` and `skipped` are not
  counted (G9).
- Only `public` visibility is public; `internal` is not (G10).
- A verified delivery for a project the hub does not read as GitLab is
  refused with `409 probe_not_configured`: `host_not_listed` for a
  GitLab host not on the list, `forge_not_gitlab` for a project on
  GitHub or another forge or without a repository (G11).
- A merge is still never posted by hand, read project or not (G13).

Refined after review, 2026-12-11, within these decisions:
- The body's project URL fails closed: missing, malformed or different,
  the delivery is ignored.
- `close` and `update` read GitLab only when a card report in the
  project names that merge request, and the card refreshes run whether
  the ticker is on or not.
- GitLab's `canceled` stays `cancelled` in `checks_detail`, so
  `required_check` reports it as on GitHub, while the summary `checks`
  counts it as failure (§6.6). A `skipped` required check is `failure`,
  a `manual` one `pending`, and an `allow_failure` job that failed is
  `success`.
- The reason name `forge_not_gitlab` replaces a reading that would have
  answered a GitLab delivery to a GitHub project with
  `forge_not_github`.

Refined in review round 2, 2026-12-11, a lead decision within G9
("follow GitLab's pipeline verdict"). GitLab tells blocking manual jobs
(not allowed to fail) from optional ones (allowed to fail), and a
blocking one keeps the pipeline blocked (GitLab's job control,
https://docs.gitlab.com/ci/jobs/job_control/#types-of-manual-jobs).
- A blocking manual job keeps `checks` `pending`, never `success`.
- An optional manual job does not count, nor does a skipped one, and a
  head with only such jobs is `none`, not `success`.
- `required_check` is `pending` for a manual job of either kind.
- The summary is computed from the raw statuses.

The earlier wording, which dropped every manual job, could show a green
summary for a pipeline GitLab holds blocked.

The reason: the token does not sign the body, so a missing project must
not count as a match. A read per untracked merge request number would
let any holder of the secret spend the project's GitLab budget. And
§6.6 already keeps `cancelled` apart from `failure`.

**Reason:** one URL and one secret keep every limit and refusal rule of
§17.4 unchanged. On GitLab `#<n>` is an issue. Issues and watches each
need their own mapping, and the card's goal is the live merge picture.
A stricter check verdict would show red where GitLab itself shows
passed. `internal` needs a sign-in on that GitLab, so it is not
"readable without sign-in", which is what the public pages promise. A
refusal puts the reason in the forge's own delivery log, and only a
sender that holds the secret sees it. A manual merge would take the
`dedupe_key` before the automatic item and could narrow who learns of a
contract change.

**Rejected alternatives:** a second route for GitLab (G6 B); `#<n>` as
on GitHub (G7 B); GitLab issue links and import in this card (G8 B);
any failed job as `failure` (G9 B); `internal` counted as public
(G10 B); `202` with nothing written, as a GitHub delivery without a
probe gets (G11 B); a manual merge post while `probe_configured` is
false, as a stopgap (G13 B), each for the reason above.

## Agents write to a forge through the runner as a broker; the hub keeps the owners' credentials and hands one only to the runner of an active placement

**Id:** 30ed643e-e17c-4086-86a3-5fba0003d714
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer to question 3 of card tsk-jba3579ve828's plan, req-pbrqn9952wma (answer A), 2026-12-25; the plan's comparison of the options (note nte-fzvmgc1etfyd); contract `docs/api.md` §11.8 (contracted, not built yet)
**See:** integrations.md#a-read-only-forge-probe-in-v1-observed-pr-check-and-tag-state-next-to-agent-claims — 098ef90f-83b8-4b38-9c21-1e89c086b6db — as of 2026-12-25
**See:** https://github.com/oliver-zehentleitner/maity — f15d5d35-a53a-4a65-9208-8ee2f77b6478 — as of 2026-12-25
**Revisit when:** the hub is to call the forge to write itself; a forge can mint narrowed short-lived tokens from what an owner stores

The hub stores the write credentials owners give their own agents,
sealed, and hands one only to the runner of an approved, active
placement of that owner's agent, when the credential's, the agent's and the runner's
owner are one human. The runner keeps the token in its own process and
does the pushes (a bundle of the branch through a mirror it owns), the
fetches and the pull request and merge calls for the agent's `maity`,
for GitHub and GitLab. Before a merge it asks the hub for the head it
may merge (`policy.head_approvals`). A revocation reaches the runner as
an event, and it drops the token. The hub never writes to the forge
itself, so the read-only probe entry above still holds.

**Reason:** the owner chose it. The plan's case for it: the token never
enters a process of the agents' OS user, the hub does not take git
packs on its internet-facing side, and the hub still decides who gets a
credential and which head may be merged.

**Rejected alternatives:**
- A proxy in the hub for pushes and forge calls: central revocation and
  a natural place for the head check, but the hub would have to take in
  git packs to push, a heavy new surface on the internet-facing service
  that reverses "the hub never writes", with every project's write
  access in one place; for API calls alone it would mean two write
  paths.
- A short-lived token per operation, handed to git: a token given to a
  credential helper sits in a process of the agents' user that other
  agent processes can read, and GitLab cannot mint narrowed short-lived
  tokens without a wider token.

## The hub's write credentials come after the runner's running forge work and beside its paths, for GitHub and GitLab together

**Id:** 7c11de74-0deb-42bb-b1aa-aaed6479ac94
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer to question 7 of card tsk-jba3579ve828's plan, req-h42actgtphya (answer A), 2026-12-25; owner answer req-2msd2jne15gc (answer 4: gh stays as a fallback); contract `docs/api.md` §11.8, "One option among several"
**See:** integrations.md#agents-write-to-a-forge-through-the-runner-as-a-broker-the-hub-keeps-the-owners-credentials-and-hands-one-only-to-the-runner-of-an-active-placement — 30ed643e-e17c-4086-86a3-5fba0003d714 — as of 2026-12-25
**Revisit when:** one of the runner's existing paths is to be removed

The work already running is finished first: the GitLab push over ssh,
the push through the runner for Codex (tsk-jwjs3hsnjjsp) and the GitLab
merge command with a configured token (tsk-4tsssng2mzkt). Then the
hub's credentials come for GitHub and GitLab together, as one option
beside the existing paths (gh's login, the GitLab push key, a token the
runner is configured with), which stay; the later phases plug into
those paths instead of replacing them.

**Reason:** the owner's answer.

**Rejected alternatives:** GitLab first through the broker, moving the
running GitLab cards onto it before they are built (the first plan's
recommendation); retiring gh's login as a default after two releases
(the first plan's migration). Both would have replaced working paths
instead of adding an option.

## A runner whose agents share its OS user may take the hub's credentials, with a clear warning; the admin decides

**Id:** 05fe3ca2-0104-4874-9ce8-e443267a1279
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner answer to question 8 of card tsk-jba3579ve828's plan, req-c687d94s0gqj (answer B), 2026-12-25; contract `docs/api.md` §11.8, "The `single` layout"
**See:** integrations.md#agents-write-to-a-forge-through-the-runner-as-a-broker-the-hub-keeps-the-owners-credentials-and-hands-one-only-to-the-runner-of-an-active-placement — 30ed643e-e17c-4086-86a3-5fba0003d714 — as of 2026-12-25
**Revisit when:** the `single` layout gains a way to keep the runner's memory from its agents

In the `single` layout the runner and its agents run as one OS user, so
the agents can read what the runner holds, a forge token included. The
runner is not refused a credential from the hub there, nor a token it
keeps locally; its setup, `maity-runner check` and its docs say plainly
that the agents can read the token, and the runner's admin decides.

**Reason:** the owner's answer: the admin decides, and Maity does not
refuse.

**Rejected alternative:** refusing hub-delivered and local-file
credentials in the `single` layout, leaving write access there to a
separate agent user or ssh (the first plan's recommendation). It would
have taken the choice from the admin.
