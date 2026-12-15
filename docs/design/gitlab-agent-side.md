# GitLab on the agent side: a design proposal

**Status: proposal, not adopted.** Card tsk-3557n384pvqd ("design first").
Nothing here is built, and nothing here is a decision yet. Three questions
are open for the owner (marked **Open for the owner**, Q1 to Q3). The other
recommendations go to the lead. Once they are adopted, the adopted parts move
into `docs/runners.md`, `docs/agents.md`, `cli/README.md` and Keep the Why
entries in `cli/context/runner.md`, in the implementation pull requests. This
file is then deleted. No `context/` entry is written for a proposal.

Read at `main` 61163c42 (2026-12-14). Line numbers are from that commit. The
card's own line numbers were read at b44247c, and most of them have moved by
a line or two.

## 1. Where things stand

**Hub (built, §17.4.1).** A GitLab project is read on hosts the operator
lists (`MAITY_FORGE_HOSTS`, kind `gitlab`; gitlab.com by default), through
`https://{host}/api/v4`, with no path prefix and no CA of the operator's
(`hub/src/maity_hub/gitlab.py`). The hub reads with a **project access token
that is read-only on purpose**: `read_api` only, refused as `too_broad`
otherwise, never readable by an agent (§17.4.1, "The grant"). That token is
the wrong tool for the agent side, which has to write: push, open and merge
merge requests. The hub stores a project's path with 2 to 22 segments
(`gitlab.PATH_SEGMENTS`, `forge.py` around l.199–206). github.com and
bitbucket.org keep exactly two (`forge.TWO_SEGMENTS`).

**Agent side (GitHub only).** Under a runner placement:

| Piece | Where | GitHub-only because |
|---|---|---|
| `maity gh pr create/view/list/edit`, lead `merge/edit/ready`, `run list/view` | `cli/src/maity/ghpr.py` | starts `gh` with `--repo=<host/owner/name>`; the merge-queue read is GitHub GraphQL (`direct_merge_only`, l.1080); the edit is `gh api … PATCH repos/<owner>/<name>/pulls/<n>` (`_edit_command`, l.580) |
| What may be pinned | `ghpr.REPOSITORY`, l.43 | exactly `host/owner/name`; `repository.split("/")` into three at l.602, 644, 656, 1089 |
| `maity git push` | `cli/src/maity/gitpush.py` | the only credential is `gh auth git-credential` (docstring l.8, `helper` l.169); `plain_repository` l.112 uses `ghpr.REPOSITORY`; `url_of` l.163 splits into three |
| The runner's records | `adapters.py`: `pull_requests_record` l.1062, `push_record` l.1090, `lead_record` l.1106 | each holds `repository` and the runner's `PATH`, where gh is looked up |
| Deny list and prompt | `adapters.py` l.121–132 (`GH_DENIED`, `PULL_REQUEST_PROMPT`), agy's prefixes l.1524 | `gh` denied, only `maity gh` named |
| Doctor | `runner/commands.py`: `_check_repositories` l.289 (the `api.github.com` warning at l.323), `_check_grant_programs` l.437 (gh on PATH, `~/.config/gh/hosts.yml` at l.479–491) | gh only |
| The clone gate | `runner/config.py` `repository_url_ok` l.685–701 | exactly 2 path segments |
| Config entries | `cli/src/maity/repourl.py` `problem` l.306 (the count at l.323–325) | exactly `owner/name`, `host/owner/*` |
| Forge facts for `maity report` | `cli/src/maity/gitfacts.py` (`_pull_request` l.189, `_parent_repository` l.251, `pull_request_state` l.287, `gh_hosts` l.282) | gh only; a GitLab remote already falls back to the hub's probe (`_forge_unknown` l.314; `cli/context/report.md`, "Without a working gh…") |

Already GitLab-aware on the agent side: `forgeurl.gitlab_merge_request`
(2–22 segments, for `maity report --pr`), the log scrubber's `glpat-`
pattern (`runner/watch.py` l.413), and the clone check's `.git/glab-cli`
placeholder (`clonecheck.py` l.121–131).

**Related design, not in scope here (tsk-5zsfvk6f4kge).** The owner chose
variant **B** on 2026-12-14: a forge token per agent, stored on the hub and
fetched by the runner when a placement starts. The draft on that card
(note nte-smpah4rd98yy) puts the token in a `forge` record in the agent's
private directory, which every sandbox already hides. maity's own credential
helper hands it to git, and gh gets it as `GH_TOKEN`. A `forge_fallback`
setting chooses between `machine_login` and `refuse`. For GitLab the draft
takes a personal, project or group token with `write_repository`, and
optionally `api` for merge requests. Going by the card's notes, the owner
has not yet approved that draft's contract text. This proposal is built so
that B fills the same record later (section 3, gap 2).

**A GitLab fact that shapes everything below.** The runner's sandbox lets a
session reach the repository's host (`supervisor.py` l.2918–2925:
`allowedDomains` = the hub and `repourl.host(repository)`). On GitHub the API
is a separate host (`api.github.com`), which the sandbox does not reach, and
`check` warns if a grant adds it. **On GitLab the API is on the same host
as git** (`https://{host}/api/v4`), so the network allowlist cannot keep
repository code away from the API. On GitLab the boundary has to be the
credential: a token that can do more than fetch must never be readable
inside the sandbox. Today's GitHub setup has a known gap: the machine login
is readable in the sandbox because plain `git push` needs it
(`cli/context/runner.md`, 9f43804d, "Known gap"). Copying that setup to
GitLab would hand any token with the `api` scope to repository code.

**What the test bed confirmed (the test-bed instance, reported
2026-12-15).** The test bed is a self-managed GitLab EE 19.6.3. Two facts
were observed there, and the sections below build on them:
- **Project access tokens are available and allowed.** Listing a
  project's access tokens (`GET /projects/{id}/access_tokens`) answers 200
  for a maintainer. So a project access token is a concrete credential for
  Q2 (gap 2, Q2).
- **Approval rules answer 403.** The instance runs GitLab's free feature
  set, so **required merge request approvals cannot be enforced in GitLab
  there.** The review gate has to be the hub's own: the review results on
  the reported head, and for outsiders' work `policy.own_approvals`
  (docs/api.md §2.3 "Own approvals", §6.1;
  `hub/src/maity_hub/own_approvals.py`, `gate`). The design must not rely
  on GitLab-enforced approvals (Q3, P4).

These are one instance's facts. gitlab.com, or an instance with a Premium
or Ultimate licence, may differ: there approval rules may exist, and an
instance or group setting may restrict project access tokens. Each
implementation card still confirms what it uses on the test bed.

## 2. Principles carried over unchanged

These are decided for `maity gh` (`cli/context/runner.md` 9f43804d,
fada2113, d5121d92, 7c37d156), and the proposal keeps them for GitLab:

- Placement-only. maity runs outside the sandbox (Claude Code), and the
  repository is the runner's record, never the command line, the
  environment or the clone's config.
- Strict option parsing, with no abbreviations and no free-form argument
  passed through. Bodies are read through descriptors only (`inclone`).
  The attribution check on create and on the agent's own edit; the lead's
  footer filter on merge and edit.
- Lead commands need `lead = true` in the grant, plus `manager` from
  `GET /me` at each call.
- A merge only by direct squash of the exact head the lead read. Nothing
  that hands the method or the moment to the forge.
- No grant for Codex (its `maity` runs inside its sandbox), and none of
  these checks is a boundary on agy or opencode.

## 3. The five gaps

### Gap 4 first: paths with subgroups (it blocks everything else)

A GitLab project `group/sub/name` cannot be granted, cloned, recorded or
pushed today. Every other gap depends on this one, and it needs no owner
decision.

**Options.**
- **(a) Mirror the hub's rule everywhere:** github.com and bitbucket.org
  take exactly `owner/name`. Every other host takes 2 to 22 segments, each
  a hub `valid_segment` (letters, digits, `.`, `_`, `-`; never `.`, `..` or
  a bare `-`; no `.git` or `.atom` ending).
- **(b) n segments only for hosts the runner knows as GitLab:** this needs
  the forge kind on the runner first (see gap 3), and a project on an
  unlisted host would not be cloned at all.
- **(c) Any number of segments:** looser than the hub, for no gain.

**Recommendation: (a).** One grammar in `repourl` serves the runner and the
CLI (the decision b1571548, "one normalisation", stays in force). The same
rule as the hub means the hub never hands the runner a repository the
runner cannot read, and no host is widened that the hub keeps at two. The
entry b1571548 already names this as its **Revisit when** ("a repository
whose path is not `owner/name`"). The implementation pull request flips it
to `needs-review` and records the new rule.

What changes, one place each:
- `repourl.problem`: 2–22 segments, or exactly 2 on `TWO_SEGMENTS`. Every
  segment is checked as today, and a bare `-` is refused (it begins GitLab's
  page part, `/-/`).
- The wildcard keeps one meaning: `*` is the whole last segment.
  `host/g/sub/*` allows the projects directly in `g/sub`, and nothing
  deeper. There is no recursive `**`. A narrower glob is safer, and a wider
  one can come later if operators ask for it.
- `config.repository_url_ok`: the same count instead of `== 2`.
  `repository_allowed` already takes the owner with `rpartition("/")`, so a
  wildcard entry matches the whole group path.
- `ghpr.REPOSITORY` becomes `host/<path>`, with the path checked by
  `repourl`. Every `split("/")` into three becomes `host, _, path =
  repository.partition("/")`. The GitHub calls keep requiring two segments
  (GitHub's `--repo` and GraphQL take `owner/name`), so `maity gh` refuses
  a longer path in so many words.
- `gitpush.plain_repository` and `url_of`: n segments, still with no port.
- `gitfacts.gh_repository` / `_REPO_PATH` stay at two: they are gh's.
- A config entry in the scp form with a numeric first segment
  (`host:2222/g/s/n`) stays a port, as today's rule reads it. GitLab allows
  numeric group names, so `docs/runners.md` tells operators to write
  `https://` entries for GitLab. The hub stores `https://` anyway.

### Gap 3: the forge kind, the deny list, the prompt and the doctor

**Where the runner learns that a host is GitLab.** maity has no read list
of its own.
- **(a) The runner's own configuration:** gitlab.com is GitLab built in,
  and other hosts are listed by the operator (for example
  `[forges] "gitlab.example.org" = "gitlab"`), mirroring the hub's
  `MAITY_FORGE_HOSTS`.
- **(b) The hub's word in the placement**, the kind the project declares
  for links.
- **(c) Probing the host** (`GET /api/v4/version`).

**Recommendation: (a), with (b) only as a cross-check.** A token must
never go somewhere because a member or a project admin typed a kind. The
operator's list on the runner is the same trust model the hub uses for
its own reads (`context/integrations.md`, "only hosts on the operator's
list are ever read"). A probe is a network call at every start, and it
proves nothing about intent. The runner then writes the kind into the
records (below), and maity reads it from there, never from the
environment. When the hub's declared kind differs from the runner's list,
`maity-runner check` warns. Nothing is sent either way.

**The records.** `pull_requests`, `gh_lead` and `push` stay the grant
(their names are on-disk names, not user-facing, so renaming them only
costs a migration). The proposal adds a kind line, so a record reads
`<kind>\n<repository>\n<PATH>`, with an empty `PATH` line for GitLab under
Q1 (A). The credential is a separate record (gap 2). `maity gh` refuses a
record of kind `gitlab`, and `maity glab` refuses one of kind `github`, each
saying which command fits. A record with the old two-line form reads as
`github`, so a runner and maity of different versions keep working.

**Deny list.** `GLAB_DENIED = ("glab", "glab *")` beside `GH_DENIED`, in
Claude Code's rules (`claude_settings` l.877), opencode's (l.1428) and
agy's prefixes (`AGY_DENIED_COMMANDS` l.1524). The reasons are the same as
for gh: glab carries a login that reaches every project the account may,
and `--repo`, URLs and `glab api` defeat any glob. The deny applies
whatever the kind, as `gh` is denied on a GitLab project too. What is
denied is the bare `glab` binary, GitLab's own CLI. `maity glab` is
maity's own command and stays allowed, just as bare `gh` is denied while
`maity gh` is allowed. The command shares its name with GitLab's CLI
only by the lead's choice (gap 1); the two are not related.

**Prompt.** A `GITLAB_PROMPT` beside `PULL_REQUEST_PROMPT`, chosen by the
record's kind. It names `maity glab mr create/edit/view/list` and, because
plain `git push` carries no credential there (gap 2),
`maity git push`.

**Doctor (`maity-runner check`).** For a grant on a GitLab host:
- The host is on the runner's forge list (else: "repositories.X is on
  host H, which this runner does not list as GitLab; `maity glab` and
  `maity git push` refuse there").
- With `pull_requests = true`: a credential for the host or the agent
  exists (gap 2) and is the runner user's own, mode 0600, read through
  no link. This is a file check, with no network, as the gh check is
  today.
- A warning when the agents' home holds a GitLab login the sandbox could
  read: `~/.config/glab-cli/config.yml`, a `~/.git-credentials` line for
  the host, or a `credential.helper` in `~/.gitconfig` for it. On GitLab
  such a file is an API credential inside the sandbox (section 1).
- The `api.github.com` warning gets no GitLab twin: there is no separate
  API host to warn about. The warning above takes its place.
- Optional (open point P2): `check --online` reads
  `GET /api/v4/personal_access_tokens/self` and reports the scopes, the
  expiry, `active`, and refuses `sudo` or `admin_mode`, as the hub's token
  check does (`gitlab.read_token`). A project access token is expected to
  answer there too (it is a token of the project's bot user), which the
  card confirms on the test bed. It is off by default, because `check`
  runs no live test today.

**Not on the agent side:** glab installed by the runner. glab is not in
§15.16's installers. Under Q1 (A) nothing needs it.

### Gap 2: the push credential

`maity git push` on a GitLab remote needs a credential that is not
`gh auth git-credential`. Where it comes from is **Q2** (below). The
mechanics are the same for every answer:

- The runner puts the token into a **`forge` record in the agent's private
  directory** (`ctx.agent_dir / "git"`, beside `push`), written as the
  agents' user with mode 0600. This is the same place and name as
  tsk-5zsfvk6f4kge's draft, so B later only changes who fills it. Every
  sandbox already denies reading that directory. Codex keeps its records
  in the clone, and its `maity` runs inside the sandbox, so Codex gets no
  `forge` record and no GitLab push, as it gets no `push` record today.
- `maity git push` reads the record through the checked descriptors
  (`clonecheck.runner_record`, as `push` is read) and gives git the token
  through **maity's own credential helper**. The helper list is emptied,
  then one helper is set that answers only for `https://{host}` and only
  `username=oauth2` (GitLab's form for a token over https) and
  `password=<token>`. The token reaches git on the helper's stdout, never
  on a command line or in the environment. Everything else in
  `gitpush.py` stays: https only, no redirect, no hook, the default branch
  refused, `--force-with-lease` with a full sha only.
- `default_branch` (`ls-remote --symref`) uses the same helper, since a
  private GitLab project needs it for the read too.
- **Plain `git push` inside the sandbox gets no GitLab credential.** This
  is the main difference from GitHub today, and it is deliberate
  (section 1). Agents push with `maity git push`. The prompt says so, and
  the doctor warns about a login in the agents' home.
- **Fetching a private project inside the sandbox** (`git fetch`,
  `git pull`) needs a read credential there. This is open point P1:
  - (i) a **read-only deploy token** or a token with only
    `read_repository`, given to the sandboxed git (readable there, but
    it only reads);
  - (ii) a `maity git fetch` wrapper outside the sandbox, as push has;
  - (iii) public projects only for now.
  The recommendation is (i) where the operator sets one and (iii)
  otherwise, with (ii) as a later card if the test bed shows the need.
  tsk-5zsfvk6f4kge's draft states the same limit for GitHub.

### Gap 1: `maity glab mr` (parity with `maity gh pr`)

**Command shapes.** The same as `ghpr.ALLOWED`, in GitLab's words. Merge
requests are named by **iid**, the project-scoped number in
`/-/merge_requests/<iid>`.

- Every placed agent with `pull_requests = true`:
  - `maity glab mr create --title <t> (--body <text> | --body-file <file>) [--target <branch>] [--source <branch>] [--draft]`
  - `maity glab mr view [<iid> | <branch>] [--json <fields>] [--comments]`
  - `maity glab mr list [--limit <n ≤ 1000>] [--json]`. This prints the
    same four-field line as `gh pr list` (`<iid> <head sha> <is-fork>
    <source branch>`), with the same all-or-nothing rule and the same
    branch check (`ghpr.head_branch`).
  - `maity glab mr edit <iid> --body-file <file>`: own merge request only.
    Source and target are both in the pinned project (`source_project_id ==
    target_project_id ==` the pinned project), and the source branch is the
    clone's current branch, the rule of 7c37d156.
- A placed lead (`lead = true`, `manager` at each call):
  - `maity glab mr merge <iid> --match-head-commit <sha> --subject <text> (--body … | --body-file …)`
    (see Q3)
  - `maity glab mr edit [<iid> | <branch>] [--title <t>] (--body … | --body-file …)`
  - `maity glab mr ready [<iid> | <branch>]`
  - `maity glab ci list --commit <sha>`: the pipelines of the commit, and
    their jobs by name
  - `maity glab ci view <pipeline id> [--job <job id>] [--log-failed]`: the
    last 400 lines of a failed job's trace

The flag names stay the same as `maity gh`'s where the meaning is the same
(`--match-head-commit`, `--body-file`, `--draft`), so a lead's habits carry
over. GitLab's own words are used where GitLab's object differs
(`--target` and `--source` for `--base` and `--head`; `ci` for
pipelines). The names are a P3. The command itself is `maity glab`,
as the lead asked in the review of this proposal. It is maity's own
command, not GitLab's `glab` CLI, which stays denied (gap 3).

**The REST mapping**, if Q1 is (A). Everything goes to
`https://{host}/api/v4/projects/{url-encoded path}/…`:

| Command | Call |
|---|---|
| create | `POST …/merge_requests` (`source_branch`, `target_branch`, `title`, `description`; a draft by GitLab's `Draft:` title prefix) |
| view | `GET …/merge_requests/{iid}` (+ `…/notes` with `--comments`); fixed text fields as `VIEW_FIELDS` |
| list | `GET …/merge_requests?state=opened&per_page=100`, paged, `limit+1` |
| edit | `PUT …/merge_requests/{iid}` with `description` (and `title` for the lead) |
| ready | `PUT …/merge_requests/{iid}` with the title's `Draft:` prefix removed. Whether 19.6 takes a `draft` field instead is checked on the test bed first. |
| merge | see Q3 |
| ci list / view | `GET …/pipelines?sha=`, `GET …/pipelines/{id}/jobs`, `GET …/jobs/{id}/trace` |

The API names in this table, and in Q3 (`sha`, `squash`,
`detailed_merge_status`, `merge_trains_enabled`, the `Draft:` prefix), come
from GitLab's documentation as the author knows it, and were not run here.
Each card confirms them on the test bed (self-managed GitLab EE 19.6.3,
on the free feature set, section 1) before it relies on them. Of these,
only the existence of project access tokens and the 403 on approval rules
are confirmed so far.

**The transport.** The same rules as the hub's `gitlab.py`:
- `https` only, and the certificate verified against the system store.
  `SSL_CERT_FILE` and `SSL_CERT_DIR` from the session are honoured, as for
  gh today (`ghpr.ENV_PASSED`).
- No redirect followed.
- The token sent only to `https://{host}/api/v4` of the record's host.
- Answers capped, and every string from GitLab cleaned before printing
  (`textsafe`).
- 401 or 403 said as "the forge refused the credential", without GitLab's
  text.
- No path prefix and no own CA, the hub's known limits. The test bed has
  neither.

A moved project (GitLab answers under the old path) is refused when
`path_with_namespace` differs from the record, as the hub does.

**Runner record.** The card's "runner record like the one `maity gh`
writes": the same three records with the kind line (gap 3), plus `forge`
(gap 2). The runner writes nothing new into the clone.

**Fork MRs.** A placed agent pushes to the project itself, so `create`
never targets another project (no `target_project_id`). An outside agent
works from a fork without a runner and is not served by `maity glab`, as it
is not by `maity gh`.

### Gap 5: `gitfacts` and the tools

`maity report` already falls back to the hub's probe for a GitLab remote
(`gitfacts._forge_unknown` → `cli/context/report.md`). The probe gives
`head_sha`, `head_ref`, `head_repo` and `state` (§17.4.1's mapping table),
which is what the report compares. **Recommendation: no card now.** Write a
card only if the test bed shows a report that the probe cannot settle.
Placed agents would then use the `forge` record, and unplaced ones have no
GitLab credential of maity's anyway.

**Out of this card, named so they are not forgotten.** `tools/overlap.sh`
(l.322) and `tools/coverage.sh` (l.111) fetch `refs/pull/<n>/head` and read
GitHub's REST API. A GitLab project would need `refs/merge-requests/<iid>/head`
and pipelines. They are the Maity project's own tools, not product code,
so they only matter once Maity itself or a project that uses them lives
on GitLab.

## 4. Questions for the contract: open for the owner

### Q1. glab or the REST API directly

- **(A) REST directly from maity.** maity talks to `https://{host}/api/v4`
  itself, with the token from the `forge` record.
  - For: no tool to install, update or check per runner (and ssh host).
  - For: nothing like gh's version drift. `projectCards` broke
    `gh pr view` on a distribution's gh 2.46, and `gh pr edit` failed the
    same way, so both moved to fixed fields or REST (`cli/context/runner.md`,
    9f43804d and fada2113). maity already uses REST through `gh api` for
    exactly that reason.
  - For: one transport rule we own, and it matches the hub's `gitlab.py`.
    The token goes only where the record says.
  - For: no glab login on the machine for repository code to find.
  - Against: more code in maity, about the size of `ghpr.py`'s gh-facing
    half. maity grows its first forge HTTP client (today it has only the
    hub's).
- **(B) glab, as gh is used.** maity starts glab with `--repo`, a fixed
  environment (`GITLAB_TOKEN` from the record, an empty `GLAB_CONFIG_DIR`),
  in an empty directory.
  - For: quick parity, and glab handles paging and auth.
  - Against: one more tool on every runner and ssh host. glab is not in
    §15.16's installers, and distributions ship it unevenly. Its JSON
    output and flags change between versions (the gh lesson again). It
    keeps per-repository state in `.git/glab-cli`, which the clone check
    accepts only empty. It reads its own environment (`GITLAB_HOST`,
    `GLAB_CONFIG_DIR`, `NO_PROMPT`) and a config file maity would have to
    neutralise, as `ghpr.ENV_PASSED` does for gh.
- **(C) REST for writes, glab not at all, but `gh`-style "tool optional"
  doctor hints.** This is (A) with a later door left open. It is no real
  third choice.

**Recommendation: (A).** The deciding reason is the version drift maity
already had to engineer around with gh. The second is that the credential
is maity's own record anyway under Q2. An `api` token handed to glab
through its environment buys nothing over maity sending it itself.

### Q2. Where the credential comes from, and the separate Linux users

- **(A) Wait for tsk-5zsfvk6f4kge variant B** (a token per agent on the
  hub, fetched at placement start). Nothing GitLab-specific is built on
  the runner until B lands.
  - For: one model from the start, and per-agent identity.
  - Against: B is a contract, two hub parts, web and two runner parts, so
    GitLab on the agent side waits for all of it.
- **(B) A runner-side token file per GitLab host or per repository grant**
  (for example `[repositories."gitlab.example.org/g/s/n"] forge_token_file
  = "/etc/maity-runner/gl-token"`, the runner user's own, 0600). The runner
  reads it at start and writes it into the agent's `forge` record. This is
  the GitLab form of the "machine login" that B's `forge_fallback =
  machine_login` refers to. When B delivers a per-agent token, that token
  replaces the file's in the same record.
  - The natural token for this file is a **project access token** of the
    granted project, with the scopes below. The test bed allows them
    (section 1). It is bound to the one project, so a leaked file reaches
    no other project of the account, unlike a personal token. A group
    access token fits a grant with `*`, if the instance allows those (not
    checked).
  - For: unblocks GitLab now, and fits B exactly (same record, same
    reader).
  - For: the token never enters the sandbox. The file is read by the
    runner user and written into the agent's private directory, so in
    `agent_user` and ssh layouts it is handed across with `AsUser.write`,
    as the other records are.
  - Against: one identity per host or grant until B arrives. The operator
    manages one more secret file.
- **(C) glab's own login for the agents' user** (`glab auth login`), the
  exact twin of today's gh setup.
  - For: no new config.
  - Against: the login file sits in the agents' home, readable in the
    sandbox. On GitLab that is the API on the same host (section 1).
  - Against: it needs glab (Q1 B), and with the separate Linux users of
    tsk-5zsfvk6f4kge each user needs its own login, which is the
    per-machine identity B exists to replace.

**How it relates to separate Linux users (tsk-5zsfvk6f4kge).** With (B) or
(A), the identity follows the record in the agent's private directory, not
the Linux user. A second Linux user or a second runner is then no longer
needed for a second identity. Separate users only add OS-level separation
between placements, which `agent_user` already gives between runner and
agents. With (C), identity stays per Linux user.

**Recommendation: (B) now, designed as B's fallback, and B replaces the
source when it lands.** The scopes (B's open question 5) are the same
either way:
- `write_repository` for push;
- `api` for merge requests, since GitLab has no narrower merge-request
  scope;
- no `sudo` or `admin_mode`;
- best a project access token of the one project, role Developer (Maintainer
  or "allowed to merge" on the target branch for a lead).

On the test bed this is now a concrete choice, not only the preferred one:
project access tokens are allowed there (section 1). Two points for the
operator guide (card 7), from GitLab's documentation as the author knows
it and not yet run on the test bed: creating a project access token needs
the Maintainer role on the project, and such a token has an expiry date, so
the operator renews it and replaces the file. `check --online` (P2) is
where an expiry close ahead would show. The hub's own read token for the
same project stays a separate token (`read_api` only, section 1): the
hub's and the runner's tokens are never one.

### Q3. The lead's merge

- **(A) `PUT …/merge_requests/{iid}/merge` with `sha=<head>`** (GitLab
  answers 409 when the source branch's head is not that sha), `squash=true`,
  `squash_commit_message=<subject + body, footer lines dropped>`, and no
  `merge_when_pipeline_succeeds` / `auto_merge`. It is refused before the
  call unless all of these hold:
  - a fresh `GET …/merge_requests/{iid}` gives `sha == <head>`,
    `state == opened` and not draft;
  - `detailed_merge_status == "mergeable"`;
  - the project has no **merge trains** (`GET /projects/{id}`:
    `merge_trains_enabled` false). A train is GitLab's merge queue, and
    takes the moment and the method away as GitHub's queue does (fada2113).
  GitLab's approvals are not among these conditions. On the test bed
  required approvals cannot be enforced (free feature set, section 1), so
  a GitLab approval state would prove nothing there. The review gate
  before the merge is the hub's: the lead merges only when the card's
  review results approve exactly the head it passes as `sha`, and for
  outsiders' work when the hub counts `policy.own_approvals` own approvals
  on that head (`own_approvals.counted`; the hub refuses the card's move to
  `done` without them anyway, `own_approvals.gate`, and a merge under
  `merged_closes: auto` then leaves it open with `blocked_by:
  ["own_approvals"]`). maity does not read GitLab's
  `…/merge_requests/{iid}/approvals` for this. Like the merge-tree check
  below, this is a step of the lead's process, as on GitHub, where
  `maity gh pr merge` reads no hub state either. Reading the hub inside
  `maity glab mr merge` would need the card's id in the merge command, and
  would be a change for both forges, so a card of its own.
  The local `git merge-tree` check stays where it is on GitHub: a step of
  the lead's process before every merge (CONTRIBUTING, "the merge check
  before every merge stays the gate"), not inside `maity gh`. Moving it
  into maity would be a change for both forges, and a card of its own.
  - For: the same guarantees as `maity gh pr merge`, with one atomic
    server-side guard (`sha`) in place of a separate read.
  - Against: `squash` depends on the project's squash setting (`never`
    makes GitLab refuse or ignore it; checked on the test bed). maity then
    refuses rather than merge without squash.
- **(B) As (A), plus a `git merge-tree` check inside `maity glab mr merge`**
  against the fetched target branch.
  - For: one more gate in code.
  - Against: maity's git would have to fetch the target branch at merge
    time, and GitHub's path has no such step, so the two forges would
    differ for no reason the review asked for.
- **(C) Merge when the pipeline succeeds** (`auto_merge`).
  - Against: the head can move between the call and the merge, and the
    method is GitLab's. This is rejected for the same reasons as the merge
    queue.

**Recommendation: (A).**

## 5. Smaller open points (for the lead)

- **P1.** Fetching private projects inside the sandbox (gap 2): a
  read-only token now, or a `maity git fetch` card.
- **P2.** `maity-runner check --online` for the token's scopes and expiry
  (gap 3), or file checks only.
- **P3.** Command names (`ci` vs `pipeline`, `--target`/`--source` vs
  `--base`/`--head`).
- **P4.** GitLab approval rules are optional, where available. The test
  bed answers 403 for approval rules and runs the free feature set
  (section 1), so required approvals cannot be enforced in GitLab there,
  and the design does not rely on them: the hub's review results and
  `policy.own_approvals` carry the gate (Q3). On an instance where a
  project does require approvals (Premium or Ultimate, gitlab.com with
  such a licence), `merge` answers 401/405/422 until they are given. maity
  then reports "GitLab refused the merge: not approved / not mergeable"
  from `detailed_merge_status` and does not try to approve. maity neither
  reads nor writes approval rules, and nothing in it treats a 403 there as
  an error.

## 6. Implementation cards (proposed split and order)

Cards 1 and 2 need no owner decision and can start now. Cards 3 to 7
assume Q1 = A and Q2 = B, and change shape if the owner decides otherwise.
Each card carries a `Boundary:` paragraph (CONTRIBUTING, "Before the first
review"), updates `docs/runners.md`, `cli/README.md`, `docs/agents.md`
where it touches them, and records its decision in `cli/context/runner.md`.

1. **runner, cli: repository paths with GitLab subgroups (2–22 segments,
   two on github.com/bitbucket.org).**
   - Scope: `repourl.problem`, `config.repository_url_ok`, `ghpr.REPOSITORY`
     and the three-way splits (GitHub calls refuse more than two
     segments), `gitpush.plain_repository` and `url_of`, `docs/runners.md`
     on the `https://` form, and the b1571548 entry.
   - Test bed: clone and record a `g/sub/name` project.
2. **runner, cli: the forge kind on the runner.**
   - Scope: `[forges]` in the runner config (gitlab.com built in), a kind
     line in `pull_requests`, `gh_lead` and `push` (the old form reads as
     github), `maity gh` refusing `gitlab`, `GLAB_DENIED` in Claude Code,
     opencode and agy rules, and a `check` warning when the hub's declared
     kind differs.
   - Depends on 1.
3. **runner: a GitLab credential per host or grant, into the agent's
   `forge` record** (Q2 B).
   - Scope: config key, file checks (owner, 0600, no link), the record
     written as the agents' user, Codex left out, doctor checks
     (credential present; a login readable in the agents' home warned).
   - Coordinate the record's format with tsk-5zsfvk6f4kge's runner card,
     so that B fills the same record.
   - Depends on 2.
4. **cli: `maity git push` to a GitLab remote with maity's own credential
   helper.**
   - Scope: the helper (host-bound, `oauth2` + token over stdout), push and
     `ls-remote` through it, and the GitLab prompt line for
     `maity git push`.
   - Test bed: push to a subgroup project with the new credential.
   - Depends on 3.
5. **cli: `maity glab mr create/view/list/edit` (own) over GitLab's REST
   API.**
   - Scope: the transport rules of section 3, the four-field list
     compatible with `tools/overlap.sh --prs-file`, the GitLab prompt
     (`GITLAB_PROMPT`).
   - Test bed: MR create, view and list.
   - Depends on 3.
6. **cli: `maity glab` lead commands: merge with the exact head (Q3 A),
   edit, ready, `ci list` / `ci view`.**
   - Scope: the merge-train, draft and `detailed_merge_status` refusals,
     the footer filter, and the role gate. No read of GitLab's approvals
     (Q3, P4).
   - Test bed: merge with an exact head, and a refused merge after a push.
   - Depends on 5.
7. **docs: the runner lab and the operator guide for a GitLab project.**
   - Scope: `docs/runners-lab.md` rows, step 7 of `docs/runners.md` for
     GitLab (the token file with a project access token, its scopes, role
     and expiry, no glab needed; on the free feature set, the review gate
     is the hub's, not GitLab's approvals), and the test bed's
     Ran / Not run per card.
   - Can ride with 6.

Later, only if needed: `gitfacts` on GitLab (gap 5); `maity git fetch`
(P1); GitLab support in `tools/overlap.sh` and `tools/coverage.sh`; B's
per-agent token filling the `forge` record (tsk-5zsfvk6f4kge's own cards).
