# GitLab on the agent side: a design proposal

**Status: proposal, not adopted, except Q1 and Q3; Q2 is decided in
another form than this file describes.** Card tsk-3557n384pvqd
("design first"). Of gap 1 the lead's merge is built (card
tsk-4tsssng2mzkt: `maity glab mr merge`, with a token `maity` reads from a
file the repository's grant names on the runner; `docs/runners.md`,
"GitLab repositories", and Q3 below say what is built and what is not),
the other merge request commands are not; gaps 3 and 4 are
(cards 1, 2 and 2b); gap 2, the push, is built in the form Q2 was decided
in, for sandboxed Claude Code placements on a local target
(`docs/runners.md`, "GitLab repositories"). Three questions went to the owner
(section 4, Q1 to Q3). **Q3 is decided: option (A)**: the owner
referred Q3 to the operator of the GitLab test bed, who chose (A) on
2026-12-15 (card tsk-v450cfjm0d2q). **Q1 is decided: option (A)**, by
the owner on 2026-12-22: maity talks to GitLab's API itself. **Q2 is
decided** by the owner on 2026-12-22, not as one of the options of
section 4: the push credential is an SSH key or deploy key per
repository grant, reached through the runner's ssh-agent, for every
runner and harness; an HTTPS token and `maity git fetch` are later
cards. Card tsk-qdcg3ecg11kw builds it, and its pull requests say what
replaces gap 2 and cards 3 and 4 here; those parts of this file are
left as they were written. The other recommendations go to the lead. Once
they are adopted, the adopted parts move into `docs/runners.md`, `docs/agents.md`, `cli/README.md` and Keep the Why
entries in `cli/context/runner.md`, in the implementation pull requests. This
file is then deleted. No `context/` entry is written for a proposal.

Read at `main` 61163c42 (2026-12-14), and checked again at `main` c94e01b5
(2026-12-15) for review round 1: no file under `cli/` changed between the
two, and none of the hub files cited here did either, so the line numbers
hold for both. The card's own line numbers were read at b44247c, and most of
them have moved by a line or two.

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
| The runner's records | `cli/runner/src/maity_runner/adapters.py`: `pull_requests_record` l.1062, `push_record` l.1090 (Claude Code only, l.1097), `lead_record` l.1106 | `pull_requests` and `push` are two lines, `repository` and the runner's `PATH`, where gh is looked up; the CLI refuses any other line count (`ghpr.granted` l.297, `gitpush.granted` l.104). `gh_lead` is the single line `lead` (l.1111), compared as exact bytes (`ghpr.LEAD_RECORD` l.95, checked at l.423) |
| Deny list and prompt | `adapters.py` l.121–132 (`GH_DENIED`, `PULL_REQUEST_PROMPT`), agy's prefixes l.1524 | `gh` denied, only `maity gh` named |
| Doctor | `runner/commands.py`: `_check_repositories` l.289 (the `api.github.com` warning at l.323), `_check_grant_programs` l.437 (gh on PATH, `~/.config/gh/hosts.yml` at l.479–491) | gh only |
| The clone gate | `runner/config.py` `repository_url_ok` l.685–701 | exactly 2 path segments |
| Config entries | `cli/src/maity/repourl.py` `problem` l.306 (the count at l.323–325) | exactly `owner/name`, `host/owner/*` |
| Forge facts for `maity report` | `cli/src/maity/gitfacts.py` (`_pull_request` l.189, `_parent_repository` l.251, `pull_request_state` l.287, `gh_hosts` l.282) | gh only; a GitLab remote already falls back to the hub's probe (`_forge_unknown` l.314; `cli/context/report.md`, "Without a working gh…") |

Already GitLab-aware on the agent side: `forgeurl.gitlab_merge_request`
(2–22 segments), which `maity report` uses to recognise a merge request
the card links (`_pr_key`, `cli/src/maity/commands/report.py` l.118–133)
and `maity link add` to file one as a `pr` link (`notes.link_kind`,
`cli/src/maity/commands/notes.py` l.82). `maity report` has no option that
names a merge request: the hub's probe is asked only about requests the
card already links (`_probed_pr`, report.py l.172–183, "never one the agent
names"). So on GitLab, as on GitHub, the agent links the new merge request
to the card (`maity link add <MR URL>`) before it reports. Also aware: the
log scrubber's `glpat-`
pattern (`runner/watch.py` l.413), and the clone check's `.git/glab-cli`
placeholder (`clonecheck.py` l.121–131).

**Related design, not in scope here (tsk-5zsfvk6f4kge).** The owner chose
variant **B** on 2026-12-14: a forge token per agent, stored on the hub and
fetched by the runner when a placement starts. The draft on that card
(note nte-smpah4rd98yy) puts the token in a `forge` record in the agent's
private directory, which the draft says every sandbox already hides (this
proposal narrows that claim in gap 2: Claude Code's sandbox hides it, and
opencode has none). maity's own credential
helper hands it to git, and gh gets it as `GH_TOKEN`. A `forge_fallback`
setting chooses between `machine_login` and `refuse`. For GitLab the draft
takes a personal, project or group token with `write_repository`, and
optionally `api` for merge requests. Going by the card's notes, the owner
has not yet approved that draft's contract text. This proposal is built so
that B fills the same record later (section 3, gap 2). Since 2026-12-25 the
hub's side of B is contracted in `docs/api.md` §11.8 (tsk-jba3579ve828,
not built yet): credentials owned by a human and assigned to that human's
agents, for GitHub and GitLab together, coming after this work and beside
its paths, not in their place; the runner fetches such a credential for an
active placement and pushes and merges with it as a broker.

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
2026-12-15).** The test bed is a self-managed GitLab EE 19.6.3, on the free
feature set. Two facts were observed there first, and the sections below
build on them (the merge settings it showed later are in Q3, "Test-bed
notes"):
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
- Lead commands need `lead = true` in the grant, plus the base role
  `manager` in the project at each call. `GET /me` does not give that role:
  maity reads `/me` for the current membership (refused when isolated, or
  when `/me` lists no membership in the placement's project), then the
  project's member view for `role_base` (`_hub_role`,
  `cli/src/maity/commands/report.py` l.319–364, the view read at l.358),
  and `ghpr.check_role` (ghpr.py l.849) takes only a base of `manager`.
  `maity glab` uses the same two reads.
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

**Recommendation: (a) now; (b) only as a later cross-check, which needs a
hub change first.** A token must never go somewhere because a member or a
project admin typed a kind. The operator's list on the runner is the same
trust model the hub uses for its own reads (`context/integrations.md`,
"only hosts on the operator's list are ever read"). A probe is a network
call at every start, and it proves nothing about intent. The runner then
writes the kind into the records (below), and maity reads it from there,
never from the environment.

The hub does not send a forge kind today, so (b) cannot be checked yet.
The runner's hello answer gives each project `slug`, `full_name`, `name`
and `repository` (`hub/src/maity_hub/routes/runner.py` l.288–297), the
placement gives `workspace` as `clone`, `branch` and `repository`
(`hub/src/maity_hub/placements.py` l.681–686), and `maity-runner check`
calls only the hub's `GET /health` (`_check_hub`,
`cli/runner/src/maity_runner/commands.py` l.1467–1470). So card 2 checks
on the runner alone: each repository entry's host against `[forges]`,
with a warning where the host's name reads as GitLab (the hub's
`forge.kind_of` by name, `hub/src/maity_hub/forge.py` l.230) and
`[forges]` does not list it. The real cross-check is a follow-up card
(card 2b, section 6): the hub adds the kind from its operator's list
(`forge.listed_kind`, `forge.py` l.252, on `MAITY_FORGE_HOSTS`) to the
placement's `workspace` and to the hello answer's projects, and
`maity-runner serve` warns in its log when that kind differs from
`[forges]`: on each hello answer and at each placement start. `check`
does not do it, because it would need the hello: `POST /runner/hello`
changes state, ending the runner's live session and overwriting its
stored capabilities (`hub/src/maity_hub/routes/runner.py` l.320–380), and
no read-only runner endpoint lists the projects' kinds (`GET /runner`
answers the runner's requests, l.407). `check` makes no state-changing
call: it reads only `GET /health`, as today. The hub's word stays a
warning there too: it never decides where a token goes.

**The records.** `pull_requests`, `gh_lead` and `push` stay the grant
(their names are on-disk names, not user-facing, so renaming them only
costs a migration). Every maity in use today refuses a `pull_requests` or
`push` record that is not exactly two lines, the first a repository
(`ghpr.granted` l.297: `len(lines) != 2 or not REPOSITORY.fullmatch(…)`;
`gitpush.granted` l.104: the same with `plain_repository`), and a
`gh_lead` record that is not exactly the bytes `lead` and a line end
(`ghpr.LEAD_RECORD` l.95, l.423). So the kind is carried like this:

- **GitHub: the records stay byte for byte as today.** `pull_requests`
  and `push` are `<repository>\n<PATH>\n`, two lines, and there is no
  kind line for GitHub at all. A two-line record is GitHub's.
- **GitLab: `pull_requests` and `push` get a first line `gitlab`**, so they
  read `gitlab\n<repository>\n<PATH>\n`, three lines (the `PATH` line may
  be empty under Q1 (A); it stays, so the form does not depend on Q1). An
  older maity refuses that record twice over: three lines, and a first
  line that is no repository (`ghpr.REPOSITORY` needs `host/owner/name`,
  and `gitlab` has no `/`). It says "the runner's record … is not one it
  writes", and starts neither gh nor git. A GitLab project fails closed
  on an older maity, never as a gh call against a GitLab host.
- **`gh_lead` stays the one line `lead` on every forge.** It carries no
  kind: every lead command reads `pull_requests` first (`ghpr.granted`,
  l.918, before `lead_granted`, l.923), and that record already says the
  forge. A GitLab placement's `gh_lead` is therefore harmless on an older
  maity, which refuses at `pull_requests` before it reads `gh_lead`.
- A new maity reads: two lines, GitHub (today's checks unchanged); three
  lines with the first exactly `gitlab`, GitLab; anything else, including
  a first line `github`, "not one it writes". A later forge kind would
  take the same three-line form with its own first line. `maity gh` and
  `maity git push`'s gh path refuse a GitLab record, and `maity glab`
  refuses a GitHub one, each saying which command fits.

The credential is a separate record (gap 2).

**Every legacy form, byte for byte** (as `adapters.py` writes them through
the agents' user's text write, so the line end is `\n`, and `\r\n` on
Windows, where `ghpr.LEAD_RECORD` is `lead\r\n`; maity reads with
`splitlines`, which takes either). A missing file reads as an empty one.

| Record | Form | Written by |
|---|---|---|
| `pull_requests` | empty (0 bytes) | no `pull_requests` in the grant, Codex, or no repository |
| `pull_requests` | `<host>/<owner>/<name>\n<PATH entries joined by os.pathsep>\n` | today's runner (`_with_path`, l.1078–1087) |
| `pull_requests` | `<host>/<owner>/<name>\n<absolute path of gh>\n` | an older runner that recorded gh itself; still taken (`ghpr.find_gh` l.301–309) |
| `push` | empty (0 bytes) | every harness but Claude Code, or a repository that is not plain |
| `push` | `<host>/<owner>/<name>\n<PATH entries joined by os.pathsep>\n` | today's runner, Claude Code only (l.1090–1103) |
| `gh_lead` | empty (0 bytes) | no `lead`, or no `pull_requests` record |
| `gh_lead` | `lead\n` | `lead_record` (l.1111) |

The proposal adds exactly one form per record, for GitLab only:
`gitlab\n<host>/<path>\n<PATH or empty>\n` for `pull_requests` and
`push`. `gh_lead` gets none. Every form in the table stays valid and
keeps its meaning in the new maity.

**Compatibility order, both ways:**
- *Older runner, newer maity:* the older runner writes only the two-line
  form, which the newer maity reads as GitHub, as today. If such a runner
  places an agent on a GitLab project with a two-segment path (it takes no
  longer one, gap 4), the record is two lines, so `maity gh` behaves as
  today (gh fails against that host) and `maity glab` refuses: "the runner
  records this repository as GitHub's; update the runner and list the host
  in `[forges]`".
- *Newer runner, older maity:* GitHub records are unchanged, so nothing
  changes there. GitLab records are refused by the older maity, as above.
  No GitLab call happens until maity is updated.
- *Rollout and upgrade order for card 2:*
  1. Card 2 ships the runner and maity in one release. On GitHub nothing
     is ordered: the runner's output there is the table above, unchanged.
  2. On every target, maity is updated first or together with the runner.
     On the ssh backend that is each host's own `maity` (each host is a
     target that runs its own, `cli/context/runner.md` "On the ssh
     backend each host is a target that runs its own `maity`").
  3. Only then does the operator list a GitLab host in `[forges]`
     (gitlab.com is built in, so a gitlab.com grant takes the new form at
     the first start under the new runner). A host whose `maity` is still
     older refuses those placements' `maity gh` / `maity git push` calls
     ("not one it writes"); nothing reaches GitLab.
  4. Records are written at each placement start, so a running placement
     keeps its old record until its next start. No migration step runs.
  5. Downgrade: an older runner writes only the two-line forms again
     (GitLab then reads as GitHub, as before card 2); an older maity
     refuses GitLab records. Neither direction sends a GitLab token
     anywhere, because the `forge` record (card 3) has no reader before
     card 4.

**Deny list.** `GLAB_DENIED = ("glab", "glab *")` beside `GH_DENIED`, in
Claude Code's rules (`claude_settings` l.877), opencode's (l.1428) and
agy's prefixes (`AGY_DENIED_COMMANDS` l.1524). A grant's `allow` rule that
starts glab is refused and left out, as gh's already is
(`cli/runner/src/maity_runner/config.py` l.615, by `_program_name`, so
`/usr/bin/glab` too), and `check` says so. glab's configuration directory,
`.config/glab-cli`, goes into `HOME_SECRETS`
(`cli/runner/src/maity_runner/private.py` l.16), so a sandbox cannot read
a glab login an operator left in the agents' home. gh's stays out of that
list only because plain `git push` needs it (the comment at l.13–15); no
GitLab push in the sandbox needs glab's. The reasons are the same as
for gh: glab carries a login that reaches every project the account may,
and `--repo`, URLs and `glab api` defeat any glob. The deny applies
whatever the kind, as `gh` is denied on a GitLab project too. What is
denied is the bare `glab` binary, GitLab's own CLI. `maity glab` is
maity's own command and stays allowed, just as bare `gh` is denied while
`maity gh` is allowed. The command shares its name with GitLab's CLI
only by the lead's choice (gap 1); the two are not related.

**Prompt.** A `GITLAB_PROMPT` beside `PULL_REQUEST_PROMPT`, chosen by the
record's kind. For a Claude Code placement with its sandbox on, it names
`maity glab mr create/edit/view/list` and, because plain `git push`
carries no credential there (gap 2), `maity git push`. Every other
placement on a GitLab project starts without the GitLab parts (gap 2,
"Which harnesses"), and its prompt names neither command; it says that
merge requests on this project go through the lead, that the agent
pushes its branch itself with `git push origin <branch>`, that `maity`
sets up no GitLab login, and that the agent tells its lead when the
push is refused for lack of one. That is the prompt every GitLab
placement with `pull_requests = true` gets on `main` since 2026-12-22
(`adapters.GITLAB_PROMPT`; `cli/context/runner.md`, 74e08d8a): `git push`
stays allowed on a GitLab repository until `maity git push` takes its
record.

**Doctor (`maity-runner check`).** For a grant on a GitLab host:
- The host is on the runner's forge list (else: "repositories.X is on
  host H, which this runner does not list as GitLab; `maity glab` and
  `maity git push` refuse there"). Runner-local only: the hub's kind is
  compared by `serve` in card 2b, never by `check`, which makes no
  state-changing call.
- These checks apply to **every** GitLab grant, push-only ones too: the
  `push` record does not look at `pull_requests` (`adapters.push_record`
  l.1090–1103), so a grant without it still pushes with the credential.
- A GitLab grant on a runner that does not qualify (gap 2, "What
  isolation this relies on": a configured harness that is not Claude
  Code with `require_sandbox = true`) is said as a warning, naming the
  harnesses that keep it from qualifying; the start of such a placement
  says it again in the log.
- A `forge_token_file` where agents run as the file's owner is an
  **error**: the local backend in the `single` layout, or an
  `agent_user` whose UID equals the runner's or the token file's owner's
  (gap 2, "The credential's owner"). `serve` refuses those starts itself;
  `check` only says so in advance.
- A credential for the host or the agent exists (gap 2) and is the
  runner user's own, mode 0600, read through no link. This is a file
  check, with no network, as the gh check is today.
- A warning when the agents' home holds a GitLab login the sandbox could
  read: `~/.config/glab-cli/config.yml`, a `~/.git-credentials` line for
  the host, or a `credential.helper` in `~/.gitconfig` for it. On GitLab
  such a file is an API credential inside the sandbox (section 1).
- The `api.github.com` warning gets no GitLab twin: there is no separate
  API host to warn about. The warning above takes its place.
- Optional (open point P2): `check --online` reads
  `GET /api/v4/personal_access_tokens/self` and reports the scopes, the
  expiry and `active`. It judges the scopes by an allowlist, as the hub's
  token check does: the hub's lives in `forge_project_tokens.judge`
  (`hub/src/maity_hub/forge_project_tokens.py` l.121–138), which takes a
  project access token of the project with `read_api` and nothing else
  (`too_broad` otherwise); `gitlab.read_token` (`gitlab.py` l.619) only
  reads the token. The runner's check takes `write_repository` and `api`
  and refuses any other scope, so `sudo`, `admin_mode` and any scope
  GitLab adds later are refused without being named. A project access token is expected to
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
  tsk-5zsfvk6f4kge's draft, so B later only changes who fills it.
  What hides that directory, and from whom, is set out under "What
  isolation this relies on" below; it is not every sandbox. Codex keeps its records
  in the clone, and its `maity` runs inside the sandbox, so Codex gets no
  `forge` record and no GitLab push, as it gets no `push` record today.
- The record is written at every start, and **empty when the placement
  gets no credential** (no token configured, the file refused by the
  checks, or a harness below that gets none). An empty record also clears
  one a former start left, as `push_record` and `lead_record` clear
  theirs today.
- **Which harnesses (review round 1, point 3).** On `main`, `push` is
  written for Claude Code only (`adapters.push_record` l.1097: `if
  ctx.harness.id != "claude-code": return ""`), and `maity git push`
  refuses without it (`gitpush.granted` l.99–103). The reason is in the
  docstring (l.1092–1094) and in `private.MAITY_OUTSIDE_HARNESSES`
  (`private.py` l.27, `("claude-code",)`): Claude Code is the one harness
  whose `maity` runs outside a sandbox the runner switches on. Codex's
  `maity` runs inside its sandbox (`cli/context/runner.md`, 79837674, "Codex
  starts without the grant parts it cannot enforce"); opencode has no sandbox, so its rules are no
  boundary and it must be treated as able to run any command as the
  agents' user (`cli/context/runner.md`, a94f2e01, "OpenCode (Grok) is
  offered; its command rules are not a security boundary"); agy's
  `command(maity)` is a residual risk the owner accepted, with its
  confinement still to come (28ac82c8, tsk-zjv2xyhyggnm).
  **Proposal: GitLab write access is not supported on opencode and
  antigravity for now, and `push_record` is not widened.** Only a Claude
  Code placement with its sandbox on (`ctx.sandbox`), on a runner that
  meets the isolation condition below, gets the GitLab records, the
  `forge` record and the GitLab prompt. Every other placement on a GitLab
  project (opencode, antigravity, Codex, Claude Code without its sandbox,
  or any placement on a runner that fails the condition) starts without
  them, with the reason said in the start's log as `codex_left_out`
  (l.1040) says Codex's. The reason is section 1: on GitLab the token in
  the `forge` record is an API credential, and without a sandbox the
  session, and any repository code it runs, can read that record and the
  runner's other records. Widening `push_record` would put a
  `write_repository` + `api` token where the session reads it. Those
  placements can still work on a branch; the lead pushes and opens the
  merge request. How (and whether) they get GitLab write access later is
  the owner's choice in Q2, part two.
- **What isolation this relies on (review round 1, point 5).** The
  round-1 text said "every sandbox"; that was wrong. The facts on `main`:
  - *Hidden from sandboxed commands of a Claude Code session.* The whole
    agents' files directory (`target.agent_files`, of which
    `agent_dir / "git"` is one placement's part) is passed as `extra` to
    `private_paths` (`supervisor.py` l.3459–3465) and so lands in
    `ctx.private`, which `claude_settings` writes into the sandbox's
    `filesystem.denyRead` and `denyWrite` (`adapters.py` l.956–965). The
    sandbox refuses to run without itself (`failIfUnavailable: True`,
    `allowUnsandboxedCommands: False`, l.936–937). A test, a build or a
    hook run by an allowed command therefore cannot read the `forge`
    record.
  - *Not an OS boundary for Claude Code's own file tools.* Read, Edit and
    Write are allowed only on the clone, the scratch, the delivered skill
    and the venvs (l.854–862) under the `dontAsk` allowlist; that is a
    permission rule inside the harness, not the sandbox.
  - *Readable by every unconfined process that runs as the agents' OS
    user.* The record is the agents' user's own (mode 0600), and `maity`
    must read it, so no file mode can keep it from that user's other
    processes: the Claude Code process itself, the runner's hook, and
    above all any other placement under the same user that runs
    unconfined. In `agent_user` the agents share one OS user, which
    separates the runner from the agents but not the agents from each
    other (`cli/context/runner.md`, b2cbf1a7); in `single` the agents'
    user is the operator's. An opencode agent can run any command as that
    user and read its files (`docs/runners.md` l.545); agy may run its
    commands unsandboxed without verified confinement, and its hooks and
    MCP servers run outside its sandbox anyway (`docs/runners.md` l.512,
    l.516). Such a process on the same target reads every placement's
    `forge` record, the sandboxed Claude Code placement's included.
  - *So the condition is per runner, not per placement, and an
    allowlist judged on the configuration (review round 3, point 2):* a
    runner qualifies **only if every harness it configures
    (`cfg.harnesses`, `config.py` l.217, runner-wide) is `claude-code`
    with `require_sandbox = true`**, whether that harness is available
    right now or not. Any other configured harness, whichever it is
    (opencode, antigravity, Codex, or one added later), disqualifies the
    runner, and so does Claude Code without `require_sandbox = true`.
    Availability is not asked, because it changes while `serve` runs: the
    keeper installs a configured harness or takes a login given later
    (`keeper.py` l.259–277, and the probe's update at l.190–196), and an
    ssh host unreachable at the start connects in a later tick
    (`supervisor.py` l.1287–1294, `target.connect(self.cfg.harnesses)`).
    Judged on the configuration, none of those changes qualification; it
    changes only with the configuration, which `serve` reads at its
    start. Only a qualifying runner's GitLab placements get the GitLab
    parts. (agy is always reported `sandbox: off`, `docs/runners.md`
    l.516; Codex stays outside the list until a card shows its sandbox
    hides the agents' files directory.) A second runner, with its own
    agents' user, carries the other harnesses. This is option (A) of Q2,
    part two; the owner may choose otherwise.
  - *The credential's owner (review round 3, point 1).* Under part one's
    (B) the runner reads `forge_token_file`, which its own user owns.
    In the local `single` layout, the default, the agents run as that
    same user (`config.py` l.122, l.132–134), so every agent's unconfined
    process could read the source file itself, and emptying `forge`
    records would remove no copy that matters. Inside Claude Code's
    sandbox the file would also stay readable unless it is among the
    private paths: `_private` passes only the runner's state directory,
    its configuration file and the agents' files directory
    (`supervisor.py` l.3462–3465). So qualification also needs a
    **separate credential-owning OS user**: every target where agents
    run is either the local backend in the `agent_user` layout (agents
    as their own user, the runner's files out of their reach,
    b2cbf1a7) or an ssh host (the agents on another machine, where the
    runner's file is not). The layout name alone is not trusted: the
    agents' UID (`pwd.getpwnam(agent_user).pw_uid`) must differ both from
    the runner's own UID (`os.getuid()`) and from the token file's owner
    (`st_uid` of the file, read through no link), each compared as
    numbers. As defence in depth, every configured `forge_token_file` is
    added to the private paths on the local branch of `_private`
    (`supervisor.py` l.3462–3465), where the file is on the same machine;
    the ssh branch (l.3458–3461) builds the host's paths, where the
    runner's file does not exist. Plainly: in the `single` layout no
    unconfined harness is ever safe while a token file exists, and the
    proposal does not offer GitLab write access there.
  - *The refusal, fail-closed (review round 4).* `serve` itself
    **refuses to start any local placement** (GitLab or not) while
    `forge_token_file` is configured and the local backend fails the
    owner condition above: the `single` layout, or an `agent_user` whose
    UID equals the runner's or the token file's owner's. This is a
    refusal at each placement start, said in the log and in the
    placement's status, not a warning in `check` (which reports the same
    as an error in advance). It covers a direct start on `single` and a
    switch to `single` alike, because it is judged on the configuration
    `serve` loaded, with no memory of earlier ones.
  - *Changing the layout or `agent_user` is not supported automatically
    once GitLab credentials were issued.* The runner keeps no record of
    earlier targets or users, on purpose: a sweep across old users is
    more machinery than this needs. What `serve` can see is only the
    current configuration's agents' files directory (`agent_files`:
    `~<agent_user>/.maity-runner` in `agent_user`, the state directory in
    `single`, `config.py` l.553–557). There it lists
    `agents/*/git/forge` at its start, after `hold_lock`; when a record
    is not empty and the runner does not qualify, it refuses every local
    placement. Records under a **previous** `agent_user`'s home cannot be
    seen and are not detected. Those stay readable to that old user's
    processes, which is why the operator procedure is the rule, and the
    refusal message names it:
    "GitLab credentials may have been issued under an earlier layout or
    agent_user: revoke the project access token in GitLab, replace
    forge_token_file with a new token, delete every
    `agents/*/git/forge` under the old agents' files directory, then
    restart the runner." The operator follows the same procedure
    *before* changing the layout or `agent_user`, which docs/runners.md
    (card 7) says in so many words.
  - *When a runner stops qualifying through its harnesses while
    credentials exist (review round 2, point 3).* Issuance covers only the
    placement being started. If the operator later configures another
    harness (a layout or `agent_user` change is the refusal above, not
    this), while placements already hold a `forge` record
    (active, or stopped with the record kept), that harness's sessions
    would run as the same OS user and could read those older records.
    Since qualification is judged on the configuration, it can change
    only when `serve` starts with a new one. So at `serve` start, after
    the configuration is loaded and after `one_service` (`serve.py`, taken
    before `open_service`: a second `serve` refused there never reaches
    this step, nor probes a harness or reaches a host, so it cannot
    stop the live placements), and before any placement starts, a runner
    that no longer qualifies withdraws on every target:
    1. every placement whose `forge` record is not empty, active or
       stopped, is found by listing the agents' files directory
       (`agents/<placement>/git/forge`), not from the runner's memory;
    2. the active ones are stopped, and every such record is emptied
       (0 bytes, as the agents' user) and checked empty, before any
       placement starts;
    3. those placements start again without the GitLab parts, with the
       reason in the log, as any placement on a runner that does not
       qualify.
    An ssh host unreachable at that moment is withdrawn when it first
    connects in a tick (`supervisor.py` l.1287–1294), before any
    placement starts there. If listing, stopping or emptying fails, the
    runner starts nothing on that target, says why in its log, and
    `check` reports it as an error.
    Under part one's (B) the token itself lives in the runner's own file,
    which no agent read; emptying the records removes every copy the
    agents' user could reach, since no unconfined harness has run yet.
    Under tsk-5zsfvk6f4kge's per-agent tokens the runner would also ask
    the hub to revoke them; that is that card's to specify. The
    alternative the operator chooses instead is a separate OS user: the
    other harness goes on a second runner with its own agents' user, and
    nothing on this runner changes.
- `maity git push` reads the record through the checked descriptors
  (`clonecheck.runner_record`, as `push` is read) and gives git the token
  through **maity's own credential helper**. The helper list is emptied,
  then one helper is set that answers only for `https://{host}` and only
  `username=oauth2` (GitLab's form for a token over https) and
  `password=<token>`. The token reaches git on the helper's stdout, never
  on a command line or in the environment. git's credential protocol is
  one `key=value` per line, so the helper refuses a token that holds CR,
  LF or NUL (and the runner refuses such a file when it writes the
  record): a line end in the token would add a field of its own. Everything else in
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
the existence of project access tokens and the 403 on approval rules were
confirmed first. The merge call of Q3 (A) (`sha`, `squash`,
`detailed_merge_status`) has since merged the test bed's first two merge
requests, and the test bed's merge settings are recorded in Q3,
"Test-bed notes". The rest is still to be confirmed.

**The transport.** The same rules as the hub's `gitlab.py`:
- `https` only, and the certificate verified against the system's trust
  store only, as the hub's reads are (`gitlab.py` l.6–7, through
  `outbound.read`). maity takes no `SSL_CERT_FILE` or `SSL_CERT_DIR` from
  the session: a planted trust root would let a man in the middle read
  the token. This is the rule `clonecheck.ENV_PROXY`'s comment states for
  maity's git (`cli/src/maity/clonecheck.py` l.66–70: "a planted trust
  root (SSL_CERT_FILE, GIT_SSL_CAINFO) would [read a credential], so none
  is kept"), not the one `ghpr.ENV_PASSED` (l.59–62) applies to gh. Python's
  `ssl.create_default_context()` reads those two variables through
  OpenSSL's default paths, so the GitLab client builds its context with
  them removed, and a test plants one and expects a refusal. If a
  self-managed instance needs a CA of its own, it comes from the
  operator's runner configuration only (a later key under `[forges]`,
  checked like the token file and handed to maity in a runner record),
  never from the session's environment or the clone. The proxy
  variables stay as `clonecheck.ENV_PROXY` keeps them: a planted proxy
  reads nothing while the certificate is verified.
- No redirect followed.
- The token sent only to `https://{host}/api/v4` of the record's host.
- Answers capped, and every string from GitLab cleaned before printing
  (`textsafe`).
- 401 or 403 said as "the forge refused the credential", without GitLab's
  text.
- Every id taken from the command line is checked as a positive decimal
  integer before any call, and goes into the path only then: a merge
  request's iid as `ghpr.NUMBER` (l.97, up to 10 digits) checks a pull
  request's number; a pipeline or job id as `ghpr.RUN_ID` (l.100, up to
  19 digits) checks a CI run's or job's. A branch never goes into the path: `view <branch>`
  becomes `GET …/merge_requests?source_branch=<branch>&state=opened`,
  with the branch as a URL-encoded query parameter (a branch may hold
  `/`, `#`, `?` or `%`). The project path is URL-encoded as a whole, as
  the table above says.
- No path prefix and no own CA, the hub's known limits. The test bed has
  neither.

A moved project (GitLab answers under the old path) is refused when
`path_with_namespace` differs from the record, as the hub does.

**Runner record.** The card's "runner record like the one `maity gh`
writes": the same three records, `pull_requests` and `push` with the
`gitlab` first line and `gh_lead` unchanged (gap 3), plus `forge`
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

## 4. Questions for the contract: Q1 and Q3 decided, Q2 decided on card tsk-qdcg3ecg11kw

### Q1. glab or the REST API directly (decided: (A))

**Decided: option (A)**, by the owner on 2026-12-22: maity talks to
GitLab's API itself. (B) and (C) are not taken.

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

**Decided by the owner on 2026-12-22, in another form than the options
below:** an SSH key or deploy key per repository grant, through the
runner's ssh-agent, for every runner and harness; an HTTPS token and
`maity git fetch` are later cards. Card tsk-qdcg3ecg11kw builds it. The
options, the recommendations and cards 3 and 4 (section 6) below are
the proposal as it stood before that decision and are not brought in
line here.

Q2 has two parts. Part one (the options (A), (B) and (C) right below) is
where the token comes from; part two (further below) is how it is kept
from the agents' side, with options of its own. "Q2 B" elsewhere in
this file means part one's (B).

**Q2, part one: the source.**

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
    (section 1). It is scoped to its project, unlike a personal token,
    but not strictly to that one project: per GitLab's documentation, as
    cited in review, a project access token counts as an internal user,
    and "if an internal user creates a project access token, that token
    can access all projects that have visibility level set to Internal"
    (https://docs.gitlab.com/user/project/settings/project_access_tokens/#create-a-project-access-token;
    read 2026-12-15). On an instance with Internal projects a leaked file
    can therefore reach those too, at least to read them; the test bed
    card checks what such a token can do there. A group
    access token fits a grant with `*`, if the instance allows those (not
    checked).
  - For: unblocks GitLab now, and fits B exactly (same record, same
    reader).
  - For: the token never enters Claude Code's sandbox. The file is read
    by the runner user and written into the agent's private directory, so
    in `agent_user` and ssh layouts it is handed across with
    `AsUser.write`, as the other records are. It is still readable to
    unconfined processes of the agents' user (gap 2), which part two
    below decides about.
  - Against: one identity per host or grant until B arrives. The operator
    manages one more secret file.
  - Against, and the reason the GitLab parts stay off harnesses without a
    sandbox (gap 2, "Which harnesses"): the token is **shared** by every
    placement on that host or grant, in each agent's own `forge` record.
    Where a session can read its record (opencode; Claude Code without
    its sandbox; agy while its `maity` is not confined), one agent, or
    repository code it runs, holds the token every other agent on the
    grant uses, and can act on the project as any of them, with `api`, in
    the project's whole reach. Under B's per-agent tokens the same read
    would expose only that agent's own token.
- **(C) glab's own login for the agents' user** (`glab auth login`), the
  exact twin of today's gh setup.
  - For: no new config.
  - Against: the login file sits in the agents' home, readable in the
    sandbox. On GitLab that is the API on the same host (section 1).
  - Against: it needs glab (Q1 B), and with the separate Linux users of
    tsk-5zsfvk6f4kge each user needs its own login, which is the
    per-machine identity B exists to replace.

**Q2, part two: keeping the token from the agents' side (review round 1,
point 5).** Whatever part one's (A), (B) or (C) gives as the source, the
token has to be out of reach
of every unconfined process running as the agents' OS user, or the
harness gets no GitLab write access. Open for the owner:

- **(A) Enforced isolation, per runner.** The `forge` record as in gap 2,
  written only where every harness that runs as that agents' user keeps
  its commands in a sandbox that hides the agents' files directory, and
  the token's source file belongs to a user no agent runs as.
  - Qualifies today, as an allowlist on the configuration: a runner on
    which every configured harness (`cfg.harnesses`, available or not)
    is `claude-code` with `require_sandbox = true`, and whose agents run
    as a separate OS user (`agent_user` layout with an agents' UID other
    than the runner's and the token file owner's, or ssh hosts).
    Anything else disqualifies it: opencode (no sandbox), antigravity
    (sandbox never verified), Codex (unchecked), Claude Code without
    `require_sandbox = true`, a harness added later, or the `single`
    layout, where `serve` refuses local placements outright while a
    token file is configured. When a runner stops qualifying through
    its harnesses, the credentials already on it are withdrawn first;
    a layout or `agent_user` change needs the operator procedure (gap 2,
    "Changing the layout").
  - For: small, built on what exists (the denyRead of `ctx.private`), and
    fits tsk-5zsfvk6f4kge's record unchanged.
  - Against: the operator needs a second runner (another agents' user)
    for opencode or agy next to GitLab work. The token is still readable
    by the Claude Code process and its file tools are held only by
    permission rules. A misconfigured runner is caught only by the check
    card 3 adds.
- **(B) A broker that never leaves the token readable.** The runner keeps
  the token under its own user and does the GitLab work itself: `maity`
  asks the supervisor over a per-placement socket to push this branch or
  make this one REST call, and the supervisor runs it with the token.
  - Handing the token out "for a short use" is not enough: given to git's
    credential helper, it sits in a process of the agents' user, which
    that user's other processes can read. GitLab has no short-lived,
    narrowed token the runner could mint without a token that may create
    tokens (`api` and Maintainer), which is wider still. So the broker
    must make the network calls itself.
  - For: works for every harness, opencode and agy included. A process of
    the agents' user can at most *use* the broker as that placement,
    inside its fixed shapes (pinned repository, no default branch, no
    force but the lease), and cannot carry the token away.
  - Against: a new privileged surface in the runner (request parsing,
    the push from the runner's user out of the agent's clone, the ssh
    backend's hosts), and only with `agent_user` (in `single` there is no
    second user to hold it). Several cards, and a contract change.
- **(C) Not supported.** A harness that meets neither (A) nor (B) gets no
  GitLab write access: no `forge` record, no GitLab push, no
  `maity glab` writes. The lead pushes and opens merge requests for it.

**Recommendation (the owner decides): (A) for Claude Code on runners that
qualify, (C) for opencode, antigravity, the `single` layout and the rest for now, and (B) only
as a later card if GitLab write access for opencode or agy is wanted
before their own confinement (tsk-nynpvag9zvhh, tsk-zjv2xyhyggnm) lands.**
The cards below assume this.

**How it relates to separate Linux users (tsk-5zsfvk6f4kge).** With part
one's (B) or (A), the identity follows the record in the agent's private directory, not
the Linux user. A second Linux user or a second runner is then no longer
needed for a second identity. Separate users only add OS-level separation
between placements, which `agent_user` already gives between runner and
agents. With part one's (C), identity stays per Linux user.

**Recommendation for part one: part one's (B) now, designed as
tsk-5zsfvk6f4kge variant B's fallback, and variant B replaces the source
when it lands.** The scopes (B's open question 5) are the same
either way:
- `write_repository` for push;
- `api` for merge requests, since GitLab has no narrower merge-request
  scope;
- no `sudo` or `admin_mode`;
- best a project access token of the one project, role Developer (Maintainer
  or "allowed to merge" on the target branch for a lead).

On the test bed this is now a concrete choice, not only the preferred one:
project access tokens are allowed there (section 1). Three points for the
operator guide (card 7), from GitLab's documentation (the page cited
above) and not yet run on the test bed: creating a project access token
needs the Maintainer or Owner role on the project; such a token expires
(at most 365 days ahead by default), so the operator renews it and
replaces the file; and on an instance with Internal projects it may reach
those too. `check --online` (P2) is
where an expiry close ahead would show. The hub's own read token for the
same project stays a separate token (`read_api` only, section 1): the
hub's and the runner's tokens are never one.

### Q3. The lead's merge (decided: (A))

**Decided: option (A).** The lead's merge is `PUT
…/merge_requests/{iid}/merge` with `sha=<reviewed head>` and
`squash=true`, after a fresh `GET …/merge_requests/{iid}` has shown
`sha == <head>`, `state == opened` and `detailed_merge_status ==
mergeable`. Source (card tsk-v450cfjm0d2q): the owner referred Q3 to
the operator of the GitLab test bed (self-managed EE 19.6.3, free
feature set), who chose (A) on 2026-12-15 after merging its first two
merge requests that way. (B) and
(C) are rejected, for the reasons given under each below.

**Built** (card tsk-4tsssng2mzkt): `maity glab mr merge` as (A) describes
it, with the checks before the call and the head always sent as the
call's `sha`; which head is merged follows `policy.head_approvals` as for
`maity gh pr merge`. The token is not the one Q2's options describe: the
owner decided on 2026-12-25 that `maity` reads it itself, from a file the
agent's admin names per repository in the runner's grant
(`forge_token_file`), with no limit by the hub or the command on the
token's kind; the runner writes the `forge_token` record that names the
file, keeps the file out of every sandbox's reach, and warns in `check`
instead of refusing (`docs/runners.md`, "GitLab repositories";
`cli/context/runner.md`, entry e4a1b9ac-2859-4d3e-9f35-36380e151069).
**Not built:** the check after the merge that (A) names below (that the
target's new head has the old target head as its one parent). The gate is
the refusal before the call; why the check was left out is recorded in
`cli/context/runner.md`, entry 2451810b-cb45-47ba-a039-689eefe09eb0. No
name or status of GitLab's in the command has been run against a GitLab
yet.

- **(A), chosen: `PUT …/merge_requests/{iid}/merge` with `sha=<head>`** (GitLab
  answers 409 when the source branch's head is not that sha), `squash=true`,
  `squash_commit_message=<subject + body, footer lines dropped>`, and no
  `merge_when_pipeline_succeeds` / `auto_merge`. It is refused before the
  call unless all of these hold:
  - a fresh `GET …/merge_requests/{iid}` gives `sha == <head>`,
    `state == opened` and not draft;
  - `detailed_merge_status == "mergeable"`;
  - the project has no **merge trains** (`GET /projects/{id}`:
    `merge_trains_enabled` false, or missing). A train is GitLab's merge
    queue, and takes the moment and the method away as GitHub's queue
    does (fada2113). A missing `merge_trains_enabled` (absent or null)
    reads as "no train" (test-bed note 2 below).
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
  - Against: the result depends on two project settings, so maity reads
    both (`GET /projects/{id}`) and refuses **before** the merge call
    unless each is on an allowlist; an unknown value refuses too.
    - `merge_method` must be `ff` (fast-forward). GitLab's values are
      `merge`, `rebase_merge` and `ff` (GitLab's Projects API,
      https://docs.gitlab.com/api/projects/). With `merge` "a separate
      merge commit is always created, regardless of whether or not
      commits are squashed", and `rebase_merge` (semi-linear) also
      creates "a merge commit … for every merge"; only fast-forward keeps
      a linear history, squashing first into a single commit (GitLab's
      merge methods page,
      https://docs.gitlab.com/user/project/merge_requests/methods/). Both
      pages read 2026-12-15. A check after the merge would come too late:
      the target would already have moved.
    - `squash_option` must permit `squash=true`: `always`, `default_on`
      or `default_off`. GitLab's values are `never`, `always`,
      `default_on` and `default_off` (the Projects API page above, on
      create and update). `never` and anything else refuses.
    The test bed reads `merge_method = ff` (test-bed note 1 below); its
    `squash_option` is not recorded here, and card 6 confirms it there.
    After a 2xx maity still checks that the
    target's new head has the old target head as its one parent, and
    says so if not, but the gate is the refusal before the call.
  - **Test-bed note 1: fast-forward, and a moved target.** On the test
    bed `merge_method` is `ff`: squash always, the pipeline must succeed,
    and discussions must be resolved. Once the target branch (main) has
    moved, `detailed_merge_status` reads `need_rebase`, and the merge is
    refused. The coder then brings the branch up to date (merges or
    rebases main, and pushes), and the new head is reviewed again before
    the lead merges it. The lead never calls `PUT
    …/merge_requests/{iid}/rebase`: a server-side rebase produces a head
    nobody reviewed. `ci_must_pass`, `need_rebase` and
    `discussions_not_resolved` are separate refusals, each with its own
    message.
  - **Test-bed note 2: no train fields on the free tier.** On that tier
    `merge_trains_enabled` and `merge_pipelines_enabled` are absent
    (null) in the project API, not `false`. The train precondition
    therefore treats a missing field as "no train"; otherwise (A) would be
    refused on every free-tier instance. Only the train fields are read
    that way: `merge_method` and `squash_option` still refuse when
    missing, as above.
- **(B), rejected: as (A), plus a `git merge-tree` check inside `maity glab mr merge`**
  against the fetched target branch.
  - For: one more gate in code.
  - Against: maity's git would have to fetch the target branch at merge
    time, and GitHub's path has no such step, so the two forges would
    differ for no reason the review asked for.
- **(C), rejected: merge when the pipeline succeeds** (`auto_merge`).
  - Against: the head can move between the call and the merge, and the
    method is GitLab's. This is rejected for the same reasons as the merge
    queue.

**Recommendation: (A).** Decided as recommended (above).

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

Cards 1 and 2 need no owner decision and can start now; so can 2b's hub
half (its runner half waits for card 2). Cards 3 to 7 assume Q1 = A and Q2 part one's (B) with part two's
recommendation ((A) where a runner qualifies, else (C)), and they change
shape if the owner decides otherwise. Card 6 also builds on Q3 = A,
which the operator of the GitLab test bed chose on 2026-12-15, the owner
having referred Q3 to that operator.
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
   - Scope: `[forges]` in the runner config (gitlab.com built in); the
     records as gap 3 has them: GitHub's unchanged, two lines, and
     `gh_lead` the single line `lead` on every forge; GitLab's
     `pull_requests` and `push` with the first line `gitlab`, three lines;
     `maity gh` and `maity git push` refusing `gitlab`, and anything else
     but those two forms; `GLAB_DENIED` in Claude Code, opencode and agy
     rules; a glab `allow` rule refused (config.py l.615); `.config/glab-cli`
     in `HOME_SECRETS`; runner-local `check` warnings only (a host that
     reads as GitLab by name but is not in `[forges]`; a glab login in the
     agents' home). No hub call.
   - Tests: an older maity's checks (`len(lines) != 2`, `LEAD_RECORD`)
     run against the new runner's GitHub records unchanged, and refuse its
     GitLab ones.
   - Depends on 1.
2b. **hub, runner: the hub's forge kind in the placement, and the
   cross-check.**
   - Scope: the hub adds the kind from its operator's list
     (`forge.listed_kind` on `MAITY_FORGE_HOSTS`) to the placement's
     `workspace` (`placements.py` l.681–686) and to the hello answer's
     projects (`routes/runner.py` l.288–297), with docs/api.md. The
     runner's `serve` warns in its log on each hello answer and at each
     placement start when it differs from `[forges]`; `check` does not
     call the hello (it changes state, l.320–380) and stays read-only.
     Only a warning: the runner's list decides.
   - The hub half needs nothing else and can start now; only the runner
     half depends on 2.
3. **runner: a GitLab credential per host or grant, into the agent's
   `forge` record** (Q2 B). *Replaced for the SSH path by card
   tsk-qdcg3ecg11kw: `push_key` per repository grant, an ssh-agent per
   placement, no credential in any record (`cli/context/runner.md`,
   26db5b7b). What follows is the proposal as written.*
   - Scope: config key, file checks (owner, 0600, no link, no CR, LF or
     NUL in the token), the record written as the agents' user and
     **emptied when there is no credential** (which also clears a former
     start's); the GitLab records, `forge` and the GitLab prompt only for
     Claude Code with its sandbox on, every other harness left out with
     the reason (gap 2, "Which harnesses"); doctor checks (credential
     present; a login readable in the agents' home warned; a GitLab grant
     with `pull_requests` on a runner configuring a harness that gets no
     GitLab parts warned; all of these for push-only grants too). The
     per-runner isolation condition of Q2 part two (A), as an allowlist
     on the configuration: the GitLab parts only where every configured
     harness (`cfg.harnesses`, available or not) is `claude-code` with
     `require_sandbox = true` and the agents run as a separate OS user
     (`agent_user` or ssh); `check` names each harness that keeps the
     runner from qualifying, and reports `forge_token_file` on `single`
     (or with an agents' UID equal to the runner's or the file owner's)
     as an error. `serve` refuses every local placement in that case,
     and when a non-empty `forge` record sits in the current agents'
     files directory of a runner that does not qualify, with the
     operator procedure in the message (gap 2, "The refusal" and
     "Changing the layout"). Every configured `forge_token_file` added to
     the private paths on `_private`'s local branch only. The withdrawal
     at `serve` start, after `hold_lock`, when the runner stops
     qualifying through its harnesses (gap 2): stop the
     credential-bearing placements, empty every `forge` record, then
     start anything; an ssh host unreachable then is withdrawn at its
     first connect.
   - Tests:
     - one active and one stopped placement, each with a `forge` record;
       `[harness.opencode]` (and, separately, a Codex harness) is
       configured and `serve` restarts: both records are empty and the
       active placement is stopped before any placement starts; a
       failed emptying starts nothing on the target; the same change on
       a second runner (its own agents' user) leaves both records as
       they were;
     - a direct start on `single` with `forge_token_file` configured is
       refused for every local placement (and `check` reports the error);
     - a switch from `agent_user` to `single` with old records present
       is refused, with the operator procedure in the message;
     - an `agent_user` whose UID equals the runner's, and one whose UID
       owns the token file, are both refused;
     - the transition without a restart: an ssh host unreachable at the
       start connects in a later tick; and, at unit level, the keeper
       installing a configured harness and taking a login for one. Those
       two are unit tests on the qualification function with a
       constructed configuration and keeper state, because the keeper
       manages tools only on the local backend outside `agent_user`
       (`install`/`update` are refused on ssh and on `agent_user`,
       `config.py` l.648–657, `keeper.managed` l.46–47), so a qualifying
       runner never runs the keeper end to end. Qualification does not
       change in any of them (it was judged on the configuration), and a
       runner that qualified issues credentials as before, one that did
       not issues none;
     - a second `serve` refused by `one_service` stops no placement and
       empties no record.
   - Coordinate the record's format with tsk-5zsfvk6f4kge's runner card,
     so that B fills the same record.
   - Depends on 2.
4. **cli: `maity git push` to a GitLab remote with maity's own credential
   helper.** *Replaced for the SSH path by card tsk-qdcg3ecg11kw: the push
   goes over ssh with what the `push_ssh` record names
   (`cli/context/runner.md`, 5ce144b1). What follows is the proposal as
   written.*
   - Scope: the helper (host-bound, `oauth2` + token over stdout, a token
     with CR, LF or NUL refused), push and `ls-remote` through it, and the
     GitLab prompt line for `maity git push` (Claude Code with its sandbox
     on only; `push_record` stays Claude Code only).
   - Test bed: push to a subgroup project with the new credential.
   - Depends on 3.
5. **cli: `maity glab mr create/view/list/edit` (own) over GitLab's REST
   API.**
   - Scope: the transport rules of section 3 (system trust store only,
     ids as positive integers, branches as encoded query parameters), the
     four-field list
     compatible with `tools/overlap.sh --prs-file`, the GitLab prompt
     (`GITLAB_PROMPT`).
   - Test bed: MR create, view and list, and the full reporting sequence
     with a test: push, `maity glab mr create`, `maity link add <MR URL>`,
     `maity report`, which the hub's probe must settle on the reported
     head (report.py l.172–183 asks only about linked requests).
   - Depends on 3.
6. **cli: `maity glab` lead commands: merge with the exact head (Q3 A),
   edit, ready, `ci list` / `ci view`.**
   - Scope: the merge-train, draft and `detailed_merge_status` refusals,
     the merge-method and squash checks before the merge call
     (`merge_method` = `ff`; `squash_option` in `always`, `default_on`,
     `default_off`; anything else refused), the
     footer filter, and the role gate as `maity gh`'s: the current
     membership from `/me`, then the project member view's `role_base`
     must be `manager` (report.py l.319–364, `ghpr.check_role`); `/me`
     alone does not say it. No read of GitLab's approvals (Q3, P4).
   - Scope, from the test-bed notes in Q3:
     - `need_rebase`, `ci_must_pass` and `discussions_not_resolved` are
       each refused before the merge call, with a message of its own;
       the `need_rebase` message says that the coder brings the branch
       up to date (merges or rebases main, pushes) and the new head is
       reviewed again.
     - maity never calls `PUT …/merge_requests/{iid}/rebase`, on any
       path.
     - The train check reads a missing (absent or null)
       `merge_trains_enabled` as "no train", as on the free tier, where
       `merge_pipelines_enabled` is missing too; `merge_method` and
       `squash_option` still refuse when missing.
   - Test bed: merge with an exact head, a refused merge after a push, and
     refused merges that each leave the target branch at its original
     head: a moved head, `squash_option = never`, and with squash enabled
     each incompatible method, `merge_method = merge` and
     `merge_method = rebase_merge`.
   - Tests, from the test-bed notes in Q3:
     - main moved after the review: `detailed_merge_status` is
       `need_rebase`, the merge is refused with its own message, the
       target branch stays at its head, and no rebase call is made; after
       the coder merges or rebases main and pushes, the old head is
       refused as a moved head, and the new head merges only once it is
       reviewed again and passed as `sha`;
     - `ci_must_pass` and `discussions_not_resolved` are each refused,
       each with its own message, distinct from `need_rebase`'s;
     - no code path sends `PUT …/merge_requests/{iid}/rebase`;
     - a project answer without `merge_trains_enabled` and
       `merge_pipelines_enabled` (as the free tier gives it) passes the
       train check, the same answer with them `null` passes too, and
       `merge_trains_enabled = true` refuses;
     - a project answer without `merge_method` or without
       `squash_option` still refuses.
   - Depends on 5. Q3 = A is decided (2026-12-15).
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
