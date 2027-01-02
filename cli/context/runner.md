# Runner

## The configuration refuses unknown keys and documents every default; tomllib only from 3.11

**Id:** f2a34d72-f074-474c-87bb-2d8c6bccd60e
**Type:** decision
**Status:** superseded
**Superseded by:** 4bc67bf6-75e1-4fbf-b665-4f9bd04cf908
**Evidence:** confirmed
**Source:** runner design v2 §5.1 and §12 question 7; the coordinator's binding answers on the runner configuration, 2026-10-22
**Revisit when:** the CLI's floor moves to Python 3.11, or the dashboard's pairing panel generates keys `check` does not know

`maity-runner` reads a TOML file (`~/.config/maity-runner/runner.toml`,
`--config` or `MAITY_RUNNER_CONFIG`). Only `hub.url`, `limits.projects`,
`limits.repositories` and one `[harness.<id>]` are required; every other
key has a default, and `maity-runner check --explain` prints them all.
Unknown keys are refused with their full dotted name. `tomllib` is
imported only on 3.11 or newer; on 3.10 every `maity-runner` command
refuses, and the rest of the CLI keeps its 3.10 floor.

**Reason:** the dashboard writes a starter file trimmed to the required
keys, so the defaults have to be the documented ones and nothing else; a
typo that silently fell back to a default would widen or narrow what a
runner may do without anyone noticing, which is the same reason the API
refuses unknown fields. Gating `tomllib` keeps agent hosts on 3.10 working,
since agents need `maity join` but not the runner.

**Rejected alternatives:**
- Moving the whole CLI to 3.11 (the design's draft assumption): every agent
  host would need 3.11 for a feature only runner hosts use.
- A vendored TOML parser or JSON configuration on 3.10: a third-party
  parser breaks the stdlib-only rule, and JSON gives operators no comments
  in a file they edit by hand.
- Ignoring unknown keys with a warning: a warning on a service's start is
  easily missed, and the key decides what agents may touch.

## Repository entries, project URLs and Git remotes go through one normalisation

**Id:** b1571548-5a54-476c-bb1c-b32a669cf7e7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's card tsk-7rerkwkedrzp (re-check after the first condition of **Revisit when** fired; the one normalisation stands, its path count now follows the hub), 2026-12-14; the coordinator's binding answers on the runner configuration, 2026-10-22; the coordinator's decisions on the scp form and the port for the clean-up card tsk-90ck9k4f24gd, 2026-12-08; the coordinator's bundled fix order after reviews 294813 and 295092 (fail closed on an ambiguous value, remotes read by their transport), 2026-12-08; the coordinator's round 2 fix order after reviews 295179 and 295211 (a remote read raw, the helper form refused before any branch), 2026-12-08; the coordinator's round 3 order after reviews 295291 and 295309 (the remote as git prints it, not stripped), and its round 4 order after reviews 295421 and 295408 (read as bytes, no newline translation), 2026-12-08
**Revisit when:** owners ask for a narrower glob, or the hub changes how many path segments it stores
**See:** runner.md#a-repositorys-path-takes-the-hubs-segment-rule-2-to-22-segments-exactly-two-on-githubcom-and-bitbucketorg — 7940aa32-4600-44d3-8766-ded3ae30c5f4 — as of 2026-12-14

`limits.repositories` accepts `host/<path>` and one wildcard form,
`host/<group path>/*`; how many segments a path has follows the hub
(see the entry linked above: `owner/name` on github.com and bitbucket.org,
2 to 22 segments elsewhere; this entry first allowed `owner/name` only).
Config entries (`limits.repositories` and the keys of
`[repositories.*]`), the project's `repository.url`, the clone's `origin`,
the join's advisory check against the clone's remotes and the host of a
remote that `maity report` asks gh about are all read by one grammar in
`maity.repourl`, with two readers: `parse` for configuration entries and
project URLs (`normalise_repository` in the runner), `remote` for Git
remotes (`repository_key` and `remote_host` in `gitfacts`, and the runner's
check that an existing clone's origin is the placement's repository).
The wrappers are thin and held to one test table. Scheme and user are
dropped, one trailing `/` and one `.git` that ends the last segment
removed, the host lowercased (ASCII letters only); owner and name keep
their case.

- The scp form `git@host:owner/name` is accepted in config entries and
  normalised to `host/owner/name`. `repository_url_ok` stays the gate for
  what the runner may clone (https or ssh URLs whose host and path
  `repourl.problem` takes, every segment checked) and is not widened by
  it.
- The port is kept: `host:2222/owner/name` and `host/owner/name` are two
  repositories, for the runner's allowlist and for the join's check alike.
- Digits after an scp-style colon are a port only in a configuration
  entry: `host:2222/a/b` and `git@host:2222/a/b` there carry port 2222
  when two path segments follow the digits, as the runner's entries have
  always been read, and `git@host:1234/name` is owner `1234`. A Git remote
  is read by its transport, as git reads it: in the scp form everything
  after the colon is path, so the remote `git@host:2222/a/b` is path
  `2222/a/b` on the default port, and a port needs the `ssh://` URL. A
  bare `host/owner/name` is a local path to git and names no remote.
- Syntax is checked before anything is normalised, and a value that could
  be read as two repositories names none (fails closed): whitespace or a
  control character, `?`, `#`, a backslash or `%` anywhere; a `://` that
  does not start a URL of a known transport (http, https, ssh, git,
  git+ssh, ssh+git); git's `transport::address` helper form, refused
  before any form is read, so also where a bracketed IPv6 host follows it;
  a user with a character outside RFC 3986's user info or more than one
  `@`, an `@` in the path of the scp or bare form, a `:` in the user of the
  scp form; a host that is not a name of ASCII letters, digits, `.`, `_` and `-` or a valid
  bracketed IPv6 address; a port that is not 1 to 65535 in ASCII digits
  (matched whole, `\Z` and `fullmatch`, since `$` also matches before a
  trailing newline). A URL is also read by `urllib.parse.urlsplit`, and a
  host or port it reads differently names no repository. A remote that
  names none is a mismatch for the join's check and for the clone's
  origin, unless it is the same raw text.
- A Git remote is read raw, as git holds it, and compared raw: whitespace
  or a newline at either end is whitespace "anywhere", so such a remote
  names no repository and equals only its own exact text; nothing strips
  it first, neither the reader nor the exact-text comparison of the
  clone's origin nor the join's fallback key. The join and the report read
  it from git so: `git remote get-url` loses only the one newline that
  ends the record, the configured URLs are read NUL-separated
  (`git config -z`), and a remote that is empty or only whitespace is
  reported as a mismatch, not skipped. Both are read as bytes, not as
  text: text mode turns a CR and a CRLF into an LF, which would hide a CR
  at the end of a value behind the record's own newline. Only these two
  reads are raw; other callers keep text. A CR is a control character, so a
  remote with one anywhere names no repository, and so does one that is not
  valid UTF-8 (its bad bytes are carried as lone surrogates, which the
  grammar refuses, never replaced by another character). Only a configuration entry
  (`parse`, `problem`, `normalise_repository`) has the whitespace around it
  dropped first, as the runner has always taken its entries; whitespace
  inside an entry is refused. A bracketed IPv6 host stays a host in the
  scp form (`git@[2001:db8::1]:o/n`).
- No other `/` is removed and no segments are merged: `o/n/.git`,
  `o/n//`, `//o/n` and `o/*.git` keep their empty or extra segments and
  are refused, as the hub refuses an empty segment and an empty last name
  once `.git` is dropped.
- Each path segment is no wider than the hub takes it (§6.1): letters,
  digits, `.`, `_` and `-`, at most 255, never `.`, `..` or a bare `-`,
  not ending in `.git` or `.atom`. A config entry's host is labels
  of letters and digits with hyphens only inside, so a local path (`/x`,
  `./x`, `../x`, `~/x`, a drive path `C:/x` on any system) is refused. A
  malformed entry is refused with what is wrong with it
  (`maity.repourl.problem`).

**Reason:** the dashboard writes `github.com/owner/name` while the hub
stores URLs like `https://GitHub.com/owner/name.git`. Normalising only one
side would make a runner refuse its own project. One owner-wide form
covers the real case (all of an organisation's repositories) without a
glob language whose matches an operator has to reason about. Three parsers
for the same values had drifted apart: the runner turned
`git@github.com:o/n` into `github.com:o/n` and refused it as "expected
host/owner/name", which did not say why, while the join's check read the
scp form and dropped the port the runner kept. Accepting the scp form
admits no other repository, it only removes that refusal; keeping the
port is the stricter of the two rules. A remote is compared with what git
would fetch from it, so it is read as git reads it; the port convention
is the runner's own, for the entries an operator writes. The keys decide
whether an existing clone is reused for a placement, so a value whose
reading is in doubt must not match anything.

**Rejected alternatives:**
- General globs in owner and name (an early draft of this module): `*`
  and `?` anywhere make it hard to see what an entry admits, and nothing
  needed them.
- Lowercasing owner and name too: forges differ on case sensitivity of
  paths, so only the host, which is case-insensitive everywhere, is folded.
- Refusing the scp form in config entries with a clear message: it would
  keep a refusal for a form that names the same repository, where reading
  it costs nothing.
- Dropping the port, as the join's check did: two services on one host
  would count as one repository for the runner's allowlist.
- Widening `repository_url_ok` to clone the scp form or nested paths: the
  clone gate is a security boundary, not part of this normalisation.
  (Nested paths were later adopted as a decision of their own, with the
  hub's count, in the entry linked above; the scp form still is not.)
- The port convention for Git remotes too (the first version of this
  module, review 295092): git reads the digits as path, so the key would
  name a repository other than the one the remote fetches.
- A hand-rolled reading of the URL form that found `://` anywhere and
  ended the authority only at `/` (the first version, reviews 294813 and
  295092): the key could name another host than the remote's.
- Reading a URL with urlsplit alone: it lets the authority run past a
  backslash and deletes tab, CR and LF, so its reading is checked against
  the grammar rather than trusted.
- Keeping a query or fragment in the path, or dropping it as
  `repository_key` once did: either way a malformed remote gets a key; no
  repository URL needs one, so the value is refused.
- Stripping every leading and trailing `/` around `.git`: it merged
  segments (`o/n/.git` into `o/n`), cleaning a malformed path into another
  repository.
- Stripping a remote before reading or comparing it (the second version,
  review 295179): two different raw remotes then compared equal, and the
  key named a repository for a value git holds otherwise.
- Checking for the helper form only in the branch for a host name (the
  second version, review 295211): a helper form with a bracketed IPv6 host
  took the other branch and read as an ssh repository.
- Reading the remote's URL through git's stripped output for the join and
  the report (the third version, reviews 295291 and 295309): a clone whose
  remote had whitespace around it matched in the join and the report while
  the runner refused it.
- Reading git's output in text mode for these two values (the fourth
  version, reviews 295421 and 295408): universal newlines turned CRLF and a
  lone CR into LF before the single record newline was removed, so a
  remote ending in a CR could match. Changing every caller to bytes was not
  needed and was left alone.
- Decoding with `errors="replace"` for a value git holds: two different
  bad bytes would become the same character and compare equal.
- Refusing whitespace around configuration entries too: the runner has
  always taken them and a TOML string may carry it; the entry is the
  operator's text, not a value git reads.

## A repository's path takes the hub's segment rule: 2 to 22 segments, exactly two on github.com and bitbucket.org

**Id:** 7940aa32-4600-44d3-8766-ded3ae30c5f4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's card tsk-7rerkwkedrzp, card 1 of the GitLab agent-side design (design proposal `docs/design/gitlab-agent-side.md`, gap 4, PR #2717; card tsk-3557n384pvqd), 2026-12-14; the stored length and one rule for both record readers from the P3s of #2719's review, card tsk-cqbk129nphbx, the lead's go 2026-12-16
**Revisit when:** the hub changes `forge.TWO_SEGMENTS`, `gitlab.PATH_SEGMENTS`, `forge.valid_segment` or `forge.STORED_URL_MAX`, or operators ask for a wildcard that reaches into subgroups
**See:** runner.md#repository-entries-project-urls-and-git-remotes-go-through-one-normalisation — b1571548-5a54-476c-bb1c-b32a669cf7e7 — as of 2026-12-14

A repository's path, wherever the runner and the CLI read one
(`repourl.problem` for configuration entries, and through it
`config.repository_url_ok` for the clone gate, so a wildcard entry admits
no URL with a segment the hub would refuse, and `repourl.recorded` for the
repository line of the runner's records, which `maity gh`'s reader, `maity
git push`'s reader and the push record's writer share), has exactly two
segments on github.com and bitbucket.org and 2 to 22 on every other host
(`repourl.TWO_SEGMENTS`, `repourl.PATH_SEGMENTS`, `repourl.segments_ok`).
Each segment is the hub's `valid_segment` and never a bare `-`. The whole
is no longer than the hub stores (`repourl.STORED_URL_MAX`, 2048),
measured as the hub stores it, `https://<host>/<path>`: scheme, user,
port and a dropped `.git` do not count, so nothing the hub stores is
refused, and an entry over it fails the configuration's load like any
other entry `problem` refuses. `*` stays one whole last segment and
counts as one: `host/g/sub/*` allows the projects directly in `g/sub`,
nothing deeper. `maity gh` takes the host, owner and name only through
`ghpr.owner_name`, which refuses a longer path in words, since gh's
`--repo`, REST paths and GraphQL variables take `owner/name`.
`gitfacts`' own `owner/name` reading stays as it is: it is gh's. In the
scp form a numeric first segment followed by two more stays a port, so
`docs/runners.md` asks for GitLab entries as `https://` or bare
`host/path`.

**Reason:** a GitLab project in a subgroup could be stored on the hub but
not granted, cloned, recorded or pushed by a runner; every later GitLab
card depends on that. The numbers and the segment rule are the hub's own
(`hub/src/maity_hub/forge.py` `TWO_SEGMENTS`, `valid_segment` and
`stored_repository_url`; `hub/src/maity_hub/gitlab.py` `PATH_SEGMENTS` and
`valid_path`), so the hub never hands the runner a repository it cannot
read, and no host is widened that the hub keeps at two. One grammar in
`repourl` keeps the one normalisation of the entry linked above. The
records' two readers used to check the line each their own way (`maity
gh` by the shape alone, so a segment the hub refuses passed there and not
for `maity git push`); one function makes them one rule.

**Rejected alternatives:**
- More than two segments only on hosts the runner knows as GitLab: it
  needs the runner's forge kind first, and a project on an unlisted host
  would not be cloned at all although the hub stores it.
- Any number of segments: looser than the hub, for no gain.
- A recursive wildcard (`**`) or `*` reaching into subgroups: a narrower
  glob is safer; a wider one can come later if operators ask for it.
- Splitting a longer path into owner and name for gh (the first segment as
  owner, the rest as name, or the reverse): gh would be pointed at a
  repository the runner never recorded.
- Measuring the length on the raw value (as `config.forge_disagreement`
  does on the hub's own text): an ssh entry with a user and a port, or a
  trailing `.git/`, would be refused at a length the hub stores.

## `pair` reads only `[hub]` of an existing file and refuses before sending

**Id:** 50e407f3-e2ef-4ee2-a574-932b09e67669
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's binding answers on the runner configuration, 2026-10-22 (starter file, refusal for another hub); `docs/api.md` §13 (`--code`); implementation of runner slice R1, 2026-10-22 (reading only `[hub]`); the coordinator's review of R1, 2026-10-22 (checks before the exchange, credential first)
**Revisit when:** pairing needs anything from the configuration beyond the hub and the state directory

`maity-runner pair` reads only `hub.url` and `hub.state_dir` of an
existing configuration, not the whole file. Without one, it writes a
starter file with those two keys (0600, directory 0700) after a
successful exchange. A configuration for another hub, or a state
directory that already holds a credential, others can reach or this
user cannot create, is refused with exit 2 before the code is sent.
After the exchange the credential is written first, then the
configuration; an existing configuration directory is taken as it is,
since the file holds no secret. The code comes from `--code`, as in the contract, or
`--code-file` (`-` for stdin).

**Reason:** the starter file `pair` writes is incomplete until the
operator adds limits and harnesses; validating the whole file would make
re-pairing after a revocation fail on a file `pair` itself wrote. The
exchange spends the enrollment and the credential exists nowhere else, so
everything that could stop it being stored is checked before the code is
sent, and the credential is the first thing written: a configuration that
cannot be written can be typed by hand, a lost credential means a new
enrollment and a live runner credential nobody holds. `--code-file` keeps the code out of the shell
history and the process list.

**Rejected alternatives:**
- Full validation in `pair`: see the reason; `check` is where the whole
  file is validated.
- Writing the configuration first and requiring 0700 of its directory
  (the first version): a `~/.config/maity-runner` made 0775 by the
  operator failed the pair after the exchange and lost the credential.
- Overwriting the configuration of another hub: it would orphan that
  runner's credential and state without a word.

## `serve` ends with 78 on anything retrying cannot fix, and never takes the agents with it

**Id:** e210a162-44c7-4efd-9176-c3c3f66b3e63
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design v2 §5.2, §8 and §10.1; implementation of runner slice R2, 2026-10-22 (which answers count as fatal, the superseded stream, `KillMode`); card tsk-vyp87d3hnbem (the lead's security review of 2026-11-13: a full disk must not stop the runner service for good), 2026-11-14; card tsk-zn4bnfwgpst3 (the lock before the probes, on the plan the lead approved), 2026-12-18
**Revisit when:** the hub gains a reason to answer a runner 4xx that a later retry could clear, or the runner runs more than one service per credential by design, or the service gets a way to tell a state directory that is gone from one that is full

`maity-runner serve` backs off and says `hello` again only on no answer,
a 5xx, 408, 429 or a clock skew. A revoked credential, any other 4xx and
`superseded: true` on the event stream end it with exit 78, which the
systemd unit does not restart (`RestartPreventExitStatus=78`). SIGTERM
ends it with 0. The unit sets `KillMode=process`.

**Reason:** a service manager restarting a runner whose credential is
revoked, or whose hub refuses its capabilities, only produces a log loop.
Failing loudly once tells the operator what to fix. A superseded stream
means a second `serve` holds the same credential; restarting both would
make them supersede each other forever. On one host a lock on the state
directory refuses the second service at its start, so the running one
keeps the stream. A state directory the service cannot write ends it with
78 too, so a unit pointed at the wrong path does not restart every ten
seconds; that is decided at the start (the lock file in the state
directory). The lock is taken after the pairing checks and before any
harness probe, ssh connection, supervisor or keeper: a refused second
service, or one a unit restarts while `stop-all` holds the lock, does none
of that work, and an unpaired runner without a state directory still hears
to pair rather than of a lock file it could not make. Once serving, a status that cannot be written (a full disk)
backs off and says `hello` again like a hub outage: an exit with 78 there
would leave the agents running unsupervised until someone started the
service by hand, and the disk may have room again a minute later. The agents run in a tmux server
the runner started, inside the unit's cgroup, so systemd's default
`KillMode=control-group` would end every agent on a service restart. The
design keeps agents running across runner restarts and hub outages, so
only the runner's own process may be signalled.

**Rejected alternatives:**
- Retrying every error with backoff: hides a revoked credential or a
  wrong configuration behind an endless reconnect.
- Backing off on `superseded` and reconnecting: two services would take
  the stream from each other in turn.
- Ending with 78 on any local write that fails while serving, as before
  2026-11-14: a full disk then stopped the service for good while its
  agents ran on without stops, kills or status.
- Ending with another exit code there, for systemd to restart: the
  restart lands in the same full disk, and an in-process backoff keeps
  the supervisor and its agents' state in memory.
- Leaving `KillMode` at its default: a `systemctl restart` for an
  upgrade would end every agent mid-work.
- `PrivateTmp` in the unit: with the agents outliving the service, the
  next start would replace their `/tmp` under them.
- A `TMPDIR` under `/var/lib/maity-runner` instead of `/tmp` in
  `ReadWritePaths`: tools that hardcode `/tmp` would fail, and in the
  `agent_user` layout the agents' user cannot write there.

## The runner's advertised `running` count survives a reconnect

**Id:** d0270526-fca9-4a6c-8e5e-50eea8f2feac
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-yfc9n6kmvs52; round-2 review tqgb A1256; the reconnect-count reproduction tests in `cli/tests/test_supervisor.py`
**See:** runner.md#serve-ends-with-78-on-anything-retrying-cannot-fix-and-never-takes-the-agents-with-it — e210a162-44c7-4efd-9176-c3c3f66b3e63 — as of 2026-11-18
**Revisit when:** the capabilities shape, the advertise throttle, or how `serve` and the supervisor share the capabilities dict changes

`maity runners` shows a runner's `running`/`max_agents` straight from the
capabilities the runner advertised; the hub stores and returns that number
unchanged. The count is kept correct across a reconnect, together:

- The supervisor writes each advertised total (and the per-target counts) back
  into the shared capabilities dict, so serve's next `hello` carries the last
  counted total, not the `running: 0` the dict was first built with.
- `serve`'s `hello` reads that dict through the supervisor under the
  supervisor's lock (`advertised_capabilities`), and after each `hello` marks an
  invalidation — it bumps a generation counter — so the next tick re-PATCHes
  whatever the count then is, even 0, an empty counts dict, or a count unchanged
  since the last PATCH.
- What keeps a reconnect pending until a live send answers it is the generation
  a PATCH commits: it records the generation captured at send-start, which for a
  PATCH already in flight when the reconnect arrived is older than the reconnect,
  so `dirty` stays true. A forced *cached* send (`advertise_now`, a reachability
  change: `running is None`) refreshes the throttle but does not advance the
  generation at all, so it cannot consume a pending reconnect either.
- A successful PATCH commits only when no invalidation arrived while it was in
  flight. This guard does not keep the invalidation alive (the captured
  generation does); it keeps a stale, in-flight PATCH's counts out of
  `advertised_counts` and the capabilities write-back, so a PATCH that started
  before the reconnect never overwrites the live state.
- `capabilities.build` starts every target's `running` at 0, the honest value
  before anything is counted; the supervisor refreshes them.

Only the `running` fields of the capabilities dict are coordinated by the lock;
the keeper writes the harness/tools parts of the same dict on its own, outside
this lock.

**Reason:** the capabilities dict is shared between serve's connection thread
(`hello`) and the supervisor's tick thread (`_advertise`). Without the
write-back a reconnect re-asserted the build-time `0`, and the advertise
throttle (one `PATCH /runner` per changed count, at most every 60 s) then
suppressed the correction while the count stayed steady — so the hub read `0/N`
while the placements ran on. The invalidation is a generation rather than an
emptied cache, because an empty cache reads as "nothing to send" (a 0 count
never leaves) and an in-flight PATCH would overwrite it. This was a latent gap
the capabilities shape had from the start; reconnects during a routine CLI
upgrade exposed it, so it is a design gap, not a regression a single change
introduced.

**Rejected alternative:** have `hello` read only the scalar `advertised_running`
int (atomic under the GIL) instead of locking the dict. Rejected because
`hello` sends the whole capabilities object — backend, targets, per-target
running, harnesses — so a coherent snapshot of the dict is needed regardless;
one lock over the running fields covers the top-level and per-target counts in
one place.

**Rejected alternative:** represent the invalidation by emptying the advertise
cache (`advertised_counts = {}`). Rejected because `_advertise` drops zero
entries, so an empty cache equals the empty counts of a runner with nothing
running — it reads as "already sent", and a count that fell to 0 never reaches
the hub — and an in-flight PATCH's commit overwrites the empty cache and
swallows the invalidation.

**Rejected alternative:** force an immediate re-advertise (`advertise_now`) from
the reconnect instead of marking it for the next tick. Rejected because the
authoritative count is the next tick's live session snapshot, not the cached
one; marking the generation lets that tick send the true total and avoids
re-asserting a possibly one-tick-stale cached count at the reconnect moment.

## Capabilities say `sandbox: off` until an adapter switches a sandbox on

**Id:** 0e700858-b898-4d5d-b230-b5d9ce3e0941
**Type:** decision
**Status:** superseded
**Superseded by:** 3c074f5a-6245-4fd9-82a2-09b543738394
**Evidence:** confirmed
**Source:** `docs/api.md` §15.3 (`sandbox`: the harness's own OS sandbox); implementation of runner slice R2, 2026-10-22
**Revisit when:** the harness adapters (R5) enable a harness's own sandbox when it starts

Every real harness is advertised with `sandbox: "off"` and `stub` with
`"n/a"`, whatever `check` finds about the prerequisites. The version is
the first dotted number in the `--version` output, cut to printable ASCII.

**Reason:** the field tells a human choosing a runner how far the
harness is confined. Bubblewrap being installed does not mean the
runner starts the harness with its sandbox on; until an adapter does
that, `on` would overstate the confinement.

**Rejected alternative:** derive `on` from the prerequisites, as `check`
reports them; that describes the machine, not how the agent runs.

## A placement the runner cannot act on yet is logged, not reported as a failure

**Id:** 5ed066bf-d571-489f-902c-1097d3a6b6e8
**Type:** decision
**Status:** superseded
**Superseded by:** 5d71ccda-d931-460f-aa82-1438221cf2c9
**Evidence:** confirmed
**Source:** `docs/api.md` §15.7 (closed reason list); implementation of runner slice R3, 2026-10-22
**Revisit when:** the harness adapters (R5) are in; then this case no longer exists

While only the `stub` adapter exists, a placement for another harness is
left as it is (until R4, a placement that needed a join was too). It gets no
report, and the runner logs one line naming the missing slice. A start
that fails in tmux itself is reported as `failed`/`harness_missing`, and
the log line carries tmux's message.

**Reason:** §15.7's reason list is closed, and none of its codes means
"this runner version cannot do that yet". Reporting `failed` with a
code that names something else (`join_failed`, `harness_refused`) would
tell the human a wrong cause and make them act on it. With no report the
dashboard shows the placement as pending (`reported_current: false`),
which is what it is. A tmux failure is the closest the list has to "the
process cannot be started here", and the log keeps the real cause.

**Rejected alternatives:**
- Adding a reason code for it: a contract change for a state that lasts
  only until the next two slices merge.
- Starting a placement without its credential: the agent would run
  without an identity, against §15.5's rule that a missing expected
  credential is `join_failed`.

## The supervisor's deadlines are wall-clock times

**Id:** 8d3c5f39-21b9-4892-8a05-4816078637f4
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the coordinator's review of runner slice R3, 2026-10-22 (proposed `time.monotonic()`); kept in the review round
**Revisit when:** a runner host is seen whose clock jumps (no NTP), or the records stop being kept across runner restarts

`retry_at`, `deadline_at`, crash times and `since` are `time.time()`
values. They are persisted in `actual.json` and reported as RFC 3339
timestamps.

**Reason:** these times outlive the process. After a runner restart,
the record still has to say when a backoff ends and which crashes fall
inside the crash window, and the hub shows `retry_at` and `deadline_at`
as times of day. A monotonic clock restarts with every boot and means
nothing in another process. A clock step on the host moves a backoff or
grace deadline by that step, which NTP-synced hosts keep small.

**Rejected alternative:** `time.monotonic()` for the deadlines, as the
review proposed. Every persisted value would need converting at save
and load, and that conversion breaks at a reboot, which is exactly when
the records matter.

## Agents' tmux runs on a socket in the state directory, sessions named with underscores

**Id:** b4254a67-3690-4365-9e8a-e0daaa3a2425
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design v2 §5.4 (first `-L maity`, `maity-<project>-<clone>`); the coordinator's review of runner slice R3, 2026-10-22 (the name collision); `docs/api.md` §15.5 as amended to `-S`
**Revisit when:** agents run as their own OS user (the `agent_user` layout), where the server belongs to that user and its socket must lie where both can reach it

The runner's tmux server listens on `tmux -S <state_dir>/tmux.sock`, by
default (an absolute `tmux_socket` overrides it), not `tmux -L maity`.
Sessions are named `maity_<project>_<clone>` and matched by their
`@maity_placement` label, not by name.

**Reason:** `-L` puts the socket in `/tmp/tmux-<uid>/`, which the
operator's own tmux shares and which a service's private `/tmp` would
hide after a restart. In the runner's 0700 state directory the socket is
the runner's alone and survives a service restart along with the agents.
Project slugs and clone names may both contain `-`, so `maity-ab-cd-ef`
could be `ab` + `cd-ef` or `ab-cd` + `ef`. One project's live agent would
then be read as the other's orphan and killed. Both tokens are
`[a-z0-9-]`, so `_` cannot occur in either, and the label settles any
doubt.

**Rejected alternatives:**
- `-L maity`, as first designed: shared directory, and lost under
  `PrivateTmp`.
- Keeping `-` and parsing names more cleverly: the split is ambiguous
  by construction.

## The runner's `maity join` finds the clone's state without git

**Id:** 6f21f308-885a-4882-b043-162c3d582ed2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design v2 §5.3 (no git in agent clones) and §15.9; implementation of runner slice R4, 2026-10-22
**Revisit when:** the agent-side CLI keeps its state anywhere but `<clone>/.git/maity`, or the runner runs the join as a different user (the `agent_user` layout)

The runner runs `maity join --join-file - --no-resume --no-pointer` in
the clone with `MAITY_STATE_DIR` set to `<clone>/.git/maity`. Its
output is mapped to a `join_failed` detail and never logged.

**Reason:** without the variable, the CLI finds its state with `git
rev-parse` in the clone, a clone whose `.git/config` the agent may have
written. That would break the rule that the runner runs no git in an
existing clone. Its error output can name the join URL, so it can name
the token. `--no-pointer` keeps the join from writing into the
repository: the runner starts the session with its own prompt, so the
pointer block has nothing to do here.

**Rejected alternatives:**
- Letting the CLI call `git rev-parse`: a read-only command, but it reads
  the agent-writable config, and the rule is simpler kept whole.
- Logging the CLI's error text for diagnosis: a token in a log file
  outlives the join.

## Claude Code's sandbox runs strict or not at all

**Id:** 3c074f5a-6245-4fd9-82a2-09b543738394
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** Claude Code's sandboxing documentation (code.claude.com/docs/en/sandboxing), read 2026-10-22; the coordinator's review of runner slice R5a
**Revisit when:** Claude Code changes the defaults of `autoAllowBashIfSandboxed` or `failIfUnavailable`, or another harness gets an OS sandbox the runner switches on

Where bubblewrap and socat are on the agents' `PATH`, the runner's
settings for Claude Code turn the sandbox on with `failIfUnavailable`,
`allowUnsandboxedCommands: false`, `autoAllowBashIfSandboxed: false` and a
strict network allowlist (the hub, the forge, the repository's
`network` list). Capabilities then say `sandbox: on`. Without those tools
the session runs unsandboxed, `running` carries `detail:
sandbox_unavailable`, and `require_sandbox` refuses the placement.

**Reason:** the documented defaults would undo the point. If the sandbox
cannot start, Claude Code runs commands unsandboxed. A command that fails
inside the sandbox may be retried outside it. And sandboxed commands run
without the permission rules, so the command allowlist would no longer
apply. Each default has to be set the other way explicitly. Allowed
network domains start empty, so the hub and the forge have to be named, or
`maity` and `git push` fail.

**Rejected alternatives:**
- `sandbox.enabled` alone, as in the first version of R5a: a missing
  bubblewrap and the retry escape hatch would both run commands
  unsandboxed without anyone noticing.
- Leaving `autoAllowBashIfSandboxed` at its default: inside the sandbox
  every command would run, `curl` to any allowed host included.

## On macOS Claude Code's sandbox is Seatbelt; the service stays systemd's

**Id:** 4d122813-2f28-4a7b-807e-44aaaf0c835b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-rrx15szr50c6 (the owner's request of 2026-11-11 for a first runner test on a Mac the next morning; its plan note); Claude Code's sandboxing documentation (code.claude.com/docs/en/sandboxing), read 2026-11-11: macOS uses the built-in Seatbelt, nothing to install, `failIfUnavailable` exits instead of running unsandboxed; `cli/src/maity/runner/capabilities.py`, `commands.py`; the first review of #1679 (the Keychain reachable from the sandbox runtime's Seatbelt profile, read in its source, and the exact-case alternates guard, reproduced on Linux), 2026-11-11. Not run on a Mac when written.
**See:** runner.md — 3c074f5a-6245-4fd9-82a2-09b543738394 — as of 2026-11-11
**See:** runner.md — 84732ea1-d314-465d-939c-fd274b2f8b0d — as of 2026-11-11
**Revisit when:** the first run on a Mac shows git, the forge login or the read denies failing inside Seatbelt, or shows whether a sandboxed command reads a Keychain login or a denied path in another case; Claude Code gets a setting that keeps sandboxed commands from the Keychain; a launchd service is wanted; Codex's sandbox or an ssh host is tried on macOS

On macOS the runner switches Claude Code's sandbox on where
`sandbox-exec` is on the agents' `PATH`, with the settings it gives
bubblewrap on Linux. `maity-runner check` names the sandbox's state for
Claude Code on every platform the runner runs on (Linux, macOS and other
POSIX systems; on Windows `maity-runner` is refused before any check):
`ok` with the tools it found, otherwise a warning that agents run
unsandboxed, an error with `require_sandbox`. On a platform with no
Claude Code sandbox it says so instead of nothing.
`install`, `uninstall` and `unit` stay systemd's; on macOS the operator
runs `maity-runner serve` in a terminal. The ssh backend's probe of a
host still looks for bubblewrap and socat, so a Mac host reads
`sandbox: off`.

Known gap: the Keychain. On Linux the read denies hide Claude Code's
login, a file under `~/.claude`. On macOS Claude Code keeps it in the
Keychain, and `gh` does by default; `HOME_SECRETS` lists files, and the
sandbox runtime's Seatbelt profile allows the Keychain's services
(`com.apple.SecurityServer`, `com.apple.securityd.xpc`). Code an agent
runs may therefore read those logins. No Claude Code setting to close
that was found, so the docs name the gap and what an operator does
about it: a macOS account of its own for the runner, whose login
keychain holds only the logins meant for the agents. Not tried on a Mac.

Case: APFS ignores case by default, so a guard that compares a path by
exact string can be passed with another spelling. maity's clone check
refuses unknown `.git` entries by allowlist, and its one denylist (the
alternates files) now compares in lower case on every platform, since a
real clone never holds two spellings. Claude Code's and Seatbelt's deny
rules are exact-case strings; how they match on APFS is not documented
and not tried.

**Reason:** the sandbox ships with macOS, so its presence is the
analogue of bubblewrap and socat on the `PATH`. `failIfUnavailable`
already turns a Seatbelt that cannot start into a refused start, never a
silent unsandboxed one. Before this, macOS agents ran unsandboxed and
`check` said nothing about it; only the `sandbox_unavailable` detail
showed it. A service needs a launchd agent that nobody could run on a
Mac before the test, and the foreground `serve` is enough for it, since
agents outlive it.

**Rejected alternatives:**
- Keeping macOS unsandboxed until a Mac run: the test would then have
  run agents with the operator's rights and taught nothing about the
  sandbox. Installing from main remains that state, reported.
- Trying Seatbelt once (`sandbox-exec -p … true`) instead of finding the
  binary: Claude Code's own start-up check and `failIfUnavailable` do
  that per start, and the probe could not be tried here without a Mac.
- A launchd agent in the same change: untested by the morning, and a
  service file that does not work reads as support.

## The allowlist harnesses allow one OS UUID v4 source: the kernel's generator

**Id:** 0a639f39-f76c-4a77-ac43-ae8ce1d42434
**Type:** decision
**Status:** superseded
**Superseded by:** 4f960c44-8b9f-459e-978f-dff9237271a6
**Evidence:** inferred
**Source:** card tsk-bj6fs628q6pd (a placed runner agent's field report that the sandbox refuses every OS UUID v4 source); the Keep the Why skill 0.20.3 (`SKILL.md`, the `Id` rule) and `AGENTS.md` (every entry's Id is made by an OS command, never from memory)
**Verification:** contradicted — the allowlist mechanism still reads from `adapters.py` and `docs/runners.md` as described, but the inferred live-session efficacy is contradicted: observed in a Claude Code runner placement (CLI 0.1.0a17), 2026-11-20, a plain `cat /proc/sys/kernel/random/uuid` and `uuidgen` were both refused by the harness (denied, "don't ask" mode); card tsk-1rejhywcw3qh reports the `/proc` read refused for three further placed sessions the same day
**See:** runner.md — 3c074f5a-6245-4fd9-82a2-09b543738394 — as of 2026-11-15
**See:** commands.md#maity-uuid-makes-keep-the-why-ids-where-uuidgen-is-refused — 2b2be9a9-25d6-4396-b35d-5a2c242a4997 — as of 2026-11-20
**Revisit when:** `/proc/sys/kernel/random/uuid` stops being a usable OS UUID v4 source, the skill drops the OS-command Id rule, or a harness changes how its command allowlist matches an exact command

The runner allows exactly one command for making a UUID v4,
`cat /proc/sys/kernel/random/uuid`, for the harnesses that gate
commands with a deny-by-default allowlist: Claude Code (a `Bash(...)`
rule in `permissions.allow`, with `defaultMode: dontAsk`) and opencode
(a `bash` rule, the catch-all being `deny`). It is the one source
(`adapters.UUID_COMMAND`); the rule is unconditional, not from a grant.
The allowlist mechanism and that these two harnesses refuse unlisted
commands are **confirmed** from the code and `docs/runners.md`. That a
live Claude Code session makes its UUID with the allowed command is
**contradicted**: placed Claude Code sessions refused it on 2026-11-20
(the Verification line). For opencode it was never observed either
way, and that Codex and agy run the command inside their own sandbox
stays **inferred**. The weakest grade decides, which is why this
entry's Evidence is `inferred`.

**Reason:** every Keep the Why entry an agent writes needs an `Id` made
by an OS command — never composed from memory — so a session that
cannot run one records no reasoning at all. Under the allowlist the
skill's named sources are all refused: `uuidgen`, `node`, and `od` on
`/dev/urandom` are unlisted commands, denied before they run. The
skill names `uuidgen` first and `cat /proc/sys/kernel/random/uuid`
second; the kernel path was chosen — not because the skill prefers it —
because it needs no package installed (`uuidgen` ships in util-linux,
which a minimal host may lack) and reads a fresh lowercase v4 directly,
so no `tr 'A-F' 'a-f'` step is needed (the skill lowercases macOS's
`uuidgen`). A single exact command is a tighter allow than a program
with free arguments.

**Rejected alternatives:**
- Allowing `uuidgen` instead: an acceptable fallback, but it depends on
  util-linux being installed for the agents' user, which the sandbox
  cannot add (it reaches only the hub, the forge and the grant's
  hosts), and its output needs lowercasing on macOS.
- Allowing the Read tool to read the file (`Read(//proc/...)`) rather
  than a Bash command: the file reports size 0 and yields its bytes
  only on read, which the Read tool is not built to handle; a plain
  command is what the skill tells the agent to run.
- A read-allow in Claude Code's OS `filesystem` sandbox: the block is
  the command allowlist, not the OS sandbox (reads outside the denied
  paths are already allowed), so widening the filesystem would not let
  the command run; the allowlist is where it is gated (see 3c074f5a).
- Codex and agy need no entry: neither has a per-command allowlist, so
  an unlisted `cat /proc/sys/kernel/random/uuid` already runs inside
  their own sandbox (Codex's `:workspace` profile, agy's
  `proceed-in-sandbox`).

## Claude Code's allowlist needs `git -C <clone>` mirrored

**Id:** 1e86907b-6442-4ad4-9b07-6431fbefd93b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-66zyvc4xnhtv (a placed coder's field report that its Task subagent was refused most Bash commands); a controlled reproduction with headless Claude Code 2.1.327 over a copy of a placement's settings; #1962 round-2 review; #1962 round-3 review (the raw config-parse check did not cover a root whose resolved path carries a wildcard)
**Verification:** corroborated — on Claude Code 2.1.327 each verdict below was observed directly, including that a Task subagent resolves permissions identically to the main session
**See:** runner.md — 4f960c44-8b9f-459e-978f-dff9237271a6 — as of 2026-11-23
**Revisit when:** Claude Code changes how it matches a Bash allowlist, or gains a grant with a deny list that could express the `-C` escapes

Additions to `claude_settings` and the start briefing. The specific
behaviours below were observed on Claude Code 2.1.327; the matcher also
normalises some wrapper and environment-assignment forms (its permissions
docs), so item 2 guides phrasing rather than assuming the whole line is
matched verbatim.

1. `git -C <clone> <subcommand>` is allowed like plain git, as fixed rules
   scoped to the placement's own clone path, with every git deny
   (`GIT_DENIED`: `-c`, `--exec-path`, `--no-index`, …, and
   `GIT_WORKTREE_DENIED`) mirrored in the `-C` form so the `-C` form carries
   the same denies as plain git — gated no more and no less. A coder working
   from a sibling directory needs `-C`; plain `git <sub>` only works from the
   work tree. (The kernel UUID Read rule this entry first added is gone:
   `maity uuid` makes the Ids, 4f960c44.)

2. The start briefing tells the agent to run one command per Bash call, to
   use `make -C <pkg>` and path arguments instead of `cd <pkg> && …`, and
   not to prefix a command with a variable. This is added for every
   claude-code placement, sandbox or not, because the `dontAsk` allowlist
   gates commands in every one — the git-config notice and the
   `maity`-alone hint stay sandbox-only.

3. A placement is refused when the path that reaches its rules carries a
   character Claude Code treats as a wildcard (`*`, `?`, `[]`). The clone path
   is built under the workspaces root and embedded literally in the `git -C
   <clone>` rule, so a wildcard in it would widen the rule past the clone. Two
   layers: the configured root's raw string is checked at config parse as an
   early, friendly error, but the string that actually reaches a rule is the
   *resolved* path, and a root symlinked to a wildcard path (or a relative or
   `~` root) carries no wildcard raw yet resolves to one. So the resolved path
   is checked fail-closed at the placement choke point every harness passes
   through — `workspace.locate` for the clone, `workspace.scratch_of` for the
   scratch — the last point before it reaches a rule. The raw check alone does
   not prevent the wildcard; it stays only as the friendlier early error.

**Reason:** `git -C` must be fixed code, not a grant entry: the grant has no
deny field, so an allow-only `git -C *` there would let `git -C <dir> -c
<config> <subcommand>` slip past the `git -c` deny, and a free `-C` would
point git at any repository — the allow is scoped to the clone and the
denies are mirrored. A chain is allowed only if every segment is, and an
env-prefixed command is a different line than the allowed one, so guiding
the agent to phrase its checks plainly is cheaper and tighter than widening
the allowlist to cover `cd` and every wrapper form. A Task subagent applies
the same allowlist as the main session (observed), so the allowlist content
is the whole lever; nothing subagent-specific is needed.

**Rejected alternatives:**
- venv creation and `pip install` in the allowlist now: left out — the flow
  that needs them is tsk-kshm's runner-built venvs (prebuilt, so no `pip
  install`, which the strict network allowlist would block from PyPI anyway).
- `git -C *` unscoped, or a `git -C` allow in the per-repo grant: rejected —
  a free `-C` reaches any repository and the grant cannot carry the matching
  deny (see above).
- `autoAllowBashIfSandboxed: true` to reach subagents: rejected as
  unnecessary and a widening — subagents already apply the allowlist, and it
  would pass every command whenever a sandbox stands (tsk-yp2bprwv9whv).
- Validating only the raw workspaces-root string at config parse, not the
  resolved path (the first form of this fix, #1962 round 2): adopted, then
  found insufficient in round 3 and extended rather than replaced. The
  original reasoning was that the realistic source is the configured root and
  that `TOKEN` already confines the project and clone tokens, so the root
  could be refused where it is read (`config.parse`). But `TOKEN` confines
  only those tokens, not the root, and a root symlinked to a wildcard path (or
  a relative or `~` root) passes the raw check yet resolves to a wildcard. So
  the resolved path — exactly the string that reaches the rule — is now also
  validated at the placement choke point (`workspace.locate`,
  `workspace.scratch_of`), with the raw parse check kept as the friendlier
  early error. `config.parse` alone was rejected; `workspace.locate` alone was
  not chosen either — the raw check gives the operator a clearer message before
  a placement is ever attempted.
- Also refusing `(` and `)`, for antigravity: not done — open and unverified.
  Refusing `(`/`)` now would be fail-wrong — a directory like `ws (old)` is
  legitimate and common — so the set stays `*?[]`. Open question: whether agy
  reads a resolved path holding further special characters as intended; settle by
  probing agy 1.5.9 (alongside the agy install work, tsk-6d7mecktrqgs), and widen
  the set for agy only then, and only if needed.

## The runner allows no UUID command; `maity uuid` makes the Ids

**Id:** 4f960c44-8b9f-459e-978f-dff9237271a6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-jjxxspts3t40 and the lead's go on it, 2026-11-20; probes in a placed Claude Code session (CLI 0.1.0a17), 2026-11-20; `cli/src/maity/runner/adapters.py` (`opencode_config`, `external_directory`)
**See:** runner.md#the-allowlist-harnesses-allow-one-os-uuid-v4-source-the-kernels-generator — 0a639f39-f76c-4a77-ac43-ae8ce1d42434 — as of 2026-11-20
**See:** commands.md#maity-uuid-makes-keep-the-why-ids-where-uuidgen-is-refused — 2b2be9a9-25d6-4396-b35d-5a2c242a4997 — as of 2026-11-20
**Revisit when:** a harness applies an exact `Bash(...)` allow before its path check, or `maity` stops being allowed in some harness a placement runs

The runner no longer allows `cat /proc/sys/kernel/random/uuid` (the
former `adapters.UUID_COMMAND`) in Claude Code or opencode placements.
An agent makes its Keep the Why Ids with `maity uuid`, which runs
wherever `maity` is allowed, on every harness.

**Reason:** the exact allow never took effect in a placed Claude Code
session. Claude Code checks a read command that names a path outside
the working directories before it applies the allow rules, so the
exact rule does not win. The probes in one placed session showed this:
`cat` of a file inside the clone runs with no rule for it, while
`ls /proc/sys/kernel/random` and the allow-listed
`cat /proc/sys/kernel/random/uuid` are both refused, and exact rules
for commands without a path (`git status`) do match. The probes are
**confirmed**. That the path check is the cause is **inferred**, since
the harness's own source and the session's settings file were not read
from inside the placement. opencode's config sets
`external_directory: deny`, which gates the same path; never observed
in an opencode session, so also **inferred**. A rule that cannot work
reads as a UUID source that is not there.

**Rejected alternatives:**
- Adding a `Read(//proc/sys/kernel/random/uuid)` allow so that the path
  check passes: not verifiable from inside a placement, since the
  settings are fixed at launch and a test needs a restarted placement.
  It would also be a second, harness-specific rule beside `maity uuid`,
  which already covers every harness.
- Keeping the rule for opencode only: unobserved there, and the same
  `external_directory` deny likely refuses it; one source for every
  harness is simpler to explain.

Under the allowlist harnesses (Claude Code, opencode), a CLI older than
the release that ships `maity uuid` (0.1.0a17 included) leaves a
placement without a UUID source: the usual commands are refused there,
as the probes above showed for Claude Code. Dropping the rule takes
nothing away there, since it never ran. Codex and agy are not judged
here; what they refuse depends on their own sandbox. The changelog
names the upgrade as the prerequisite.

## The hook refuses `uuidgen` and a read of the kernel's uuid file with the `maity uuid` hint, unless the grant names one of those programs

**Id:** 679e42fc-2ed5-465c-94b1-d1c468875ede
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-gg9v8kkwmwxf and the lead's answers on it (Claude Code only; never refuse a call an operator's grant allows today; a pin for that), 2026-12-14; the first review of #2686 (a redirection target, a heredoc body and arguments after the code counted, a reader and a path matched across commands, a grant name the hook could not read refusing every call) and the lead's guidance on it (fewer matches; when in doubt no hint and exit 0), 2026-12-14; the second review of #2686 (python_tools calls with `-c uuid`, a quadratic scan per `od`) and the lead's direction after it (match only `uuidgen` and `cat`/`head`/`tail` of the uuid file, drop the python, node and /dev/urandom forms), 2026-12-14; the round-2 review of #2686 (a `--granted` without its value took the next option, and a large grant made the hook's command line too long to start, both refusing every call) and the lead's direction after it (no `--granted`: one `--uuid-hint`, passed only when none of the four programs is granted), 2026-12-14; `cli/src/maity/runner/plaincall.py` (`uuid_command`, `_options`, `UUID_PROGRAMS`), `cli/runner/src/maity_runner/adapters.py` (`uuid_hint`, `claude_settings`), `cli/tests/test_uuid_hint.py`; the hook's wiring and Claude Code's hooks documentation as cited in the entry on the plain-call hook below (exit 2 refuses a PreToolUse call and shows its stderr; the hook refused a call that `Bash(maity *)` allows, so it decides before the allow rules)
**See:** runner.md#the-runner-allows-no-uuid-command-maity-uuid-makes-the-ids — 4f960c44-8b9f-459e-978f-dff9237271a6 — as of 2026-12-14
**See:** commands.md#maity-uuid-makes-keep-the-why-ids-where-uuidgen-is-refused — 2b2be9a9-25d6-4396-b35d-5a2c242a4997 — as of 2026-12-14
**Revisit when:** Claude Code shows a PreToolUse hook's text on a call it lets through to the permission rules in every version the runner sandboxes, a grant can allow `uuidgen` or a read of the uuid file in another way than by naming `uuidgen`, `cat`, `head` or `tail`, or the runner reads allow rules from the agents' user or managed settings

In a sandboxed Claude Code placement the runner starts its own hook with
one flag, `--uuid-hint`, when the grant's `allow` list names none of
`uuidgen`, `cat`, `head` and `tail` (`adapters.uuid_hint`, by
`config.allowed_programs`: any path, a Windows extension, and any name
whose part before its first `.` is one of them). With that flag the hook
refuses, with one line naming `maity uuid` (`UUID_HINT`), a line with a
simple command of one of two forms: `uuidgen` (by any path, after
variable assignments too), or `cat`, `head` or `tail` with
`/proc/sys/kernel/random/uuid` among that command's own words. It does
not refuse a line that holds a redirection, a heredoc or a `#` (`<`,
`>` or `#` anywhere, quoted or not), or a line that only mentions such
a command. Without the flag it answers exactly as before the hint. A line that
already gets another reason keeps it. The hook reads each word once, so
its time is linear in the line. Not covered: `python3 -c` with uuid,
`node -e` with `randomUUID`, `od` or `head -c` on `/dev/urandom`, and
`cat < /proc/sys/kernel/random/uuid` are refused by the rules without
the hint.

A bug in this hook refuses calls that should run, so every doubt reads
as no UUID command (the lead's guidance on the first review, 2026-12-14).
The two forms are the Keep the Why skill's own sources. The other forms
need a reading of interpreter options and code operands. The first
version's attempts at that refused allowed calls, such as a
python_tools script with `-c uuid` among its own options. A hint that
misses a form costs the agent a retry. A hint that matches an allowed
command refuses it (the lead's direction, 2026-12-14).
A redirection's target and a heredoc's body are no command, but the
hook's word split reads them as words after an operator. Telling them
apart exactly would add a second parse to a hook every call goes
through, so such a line gets no hint at all.

The runner knows the grant at launch, and the hint covers only four
programs, so it decides once whether any of them may be granted. The
hook then needs no list, no grammar for names and no parsing of names.
An earlier version passed each granted program as `--granted <name>`.
A missing value took the next option as the name, so the hook failed
on every call. A large grant made the hook's command, one shell
string, too long to start, which also blocked every call. With one
flag, the hook's command line no longer grows with the grant.

**Reason:** under `dontAsk` these commands are refused without a word
about the way that works (4f960c44), so agents keep trying the next
UUID source. The hook is the only place the runner can add text: its
exit 2 refuses the call and its stderr reaches the agent, and it
decides before the allow rules. Whether it also runs before Claude Code's
deny rules and path check is not confirmed here. That does not matter:
if they refuse first, the call is refused as before; if the hook runs
first, the agent gets the hint. Either way the call is refused, as it was
before. That these commands are refused today was observed for `uuidgen`
and the `/proc` read (`cat`). For `head` and `tail` of that file it is
inferred: no allow rule names them, and the path lies outside the
working directories. A grant's `allow` rule can let such a command run
only by naming one of the four programs. A grant that names one gives
no hint at all: it misses the hint for the other forms, but it never
refuses a call a grant allows. Only
the runner's own hook gets the arguments: on an ssh host the host's
`maity` may not know them, and a hook that fails refuses every call
(the same guard as `python_tools_dirs`). Without `--uuid-hint` the hook
answers no UUID command.

The first version also counted a redirection's target or a heredoc's
body line as a command (`echo x > uuidgen`). It read a script's or an
interpreter's later words as code (`python3 tools/check.py -c uuid`),
matched `od` and `/dev/urandom` in different commands, and scanned the
whole line once per `od`. It also refused every call on a grant name
longer than 128 characters. Each of these lines now gets exit 0, and
`cli/tests/test_uuid_hint.py` pins them with a timing test on long
lines.

**Rejected alternatives:**
- Exit 0 with text for the agent (a PreToolUse `additionalContext` or
  `permissionDecisionReason`) and the call left to the rules: no such
  output is read or tested anywhere in this repository, its support
  across the Claude Code versions the runner sandboxes is not known,
  and a call the rules then refuse may not carry the text.
- Refusing these commands whatever the grant says: an operator who
  allows `python3 *` or `uuidgen` would lose a call that runs today.
- Matching the grant's rules as Claude Code matches them: the hook would
  copy the harness's matcher and its wrapper and assignment handling; the
  program-name check is simpler and errs toward leaving the call alone.
- Passing the granted programs to the hook (`--granted <name>` each) and
  leaving a line with any granted word to the rules: tried in the
  first two versions, it put the grant on the hook's command line,
  where a missing value or a long grant refused every call.
- Matching `python3 -c`, `node -e` and `/dev/urandom` as well, by their
  code operand and their reader's own words: tried in the first two
  versions, it refused allowed calls, and each fix added more parsing to
  a hook every call goes through.
- The other harnesses: opencode has no hook from the runner (its `bash`
  catch-all is `deny`), Codex and agy run commands in their own sandbox
  with no per-command allowlist, so they get no hint.

Not covered: allow rules that the agents' user settings or managed
settings add (`--setting-sources user`). The runner does not pass them to
the hook, so a UUID command allowed only there is now refused with the
hint. A Read tool call on the uuid file has no command and gets no hint.

## The command allowlists are not a boundary until agents run as their own user

**Id:** 2bdc5809-b08b-4fa2-97bc-004d37c4cddb
**Type:** constraint
**Status:** superseded
**Superseded by:** b2cbf1a7-e25c-4803-8bc4-845c488512fc
**Evidence:** confirmed
**Source:** runner design v2 §6.1 ("`Bash(git *)` is not a boundary"); the coordinator's review of runner slice R5a, 2026-10-22 (a git read printed the clone's credential)
**Revisit when:** the `agent_user` layout (R7) or the Kubernetes backend makes the OS user or the pod the boundary

The runner grants named `git` subcommands, not `git *`. It denies `-c`,
`--config-env`, `--exec-path`, `--no-index`, `--upload-pack`,
`--receive-pack`, `--exec=` and any path under `.git/maity`. The file
tools cannot write anywhere under `.git` (its config and hooks would turn
an allowed `git status` into anything) and cannot read `.git/maity`. With
Claude Code's sandbox on, commands can neither read nor write
`.git/maity`; only `maity` itself runs outside the sandbox. Without the
sandbox, and for Codex and opencode, any repository code an allowed
build or test command runs can read the clone's credential.

**Reason:** git runs programs through its options and configuration, and
git can read any file. A wildcard grant therefore meant "may
run anything", and in the `single` layout that includes reading the
agent's own credential and the runner's state. Naming subcommands and
denying the known escape routes stops accidents and naive prompt
injection. It does not stop a determined agent: aliases from the
operator's git configuration, test runners in a repository's `allow`
list, and build tools all execute repository code. Until agents run as an
OS user of their own, an agent with a shell is as trusted as the
operator's account. The operator docs say so.

**Rejected alternative:** a longer deny list that tries to close every
route. git's surface keeps growing, and a list that looks complete
would read as a boundary when it is not one.

## Codex's CODEX_HOME lives inside the placement scratch, not the runner's state directory

**Id:** 9084b0ed-985d-41ea-906d-cd9cc6e18879
**Type:** decision
**Status:** active
**Evidence:** inferred
**Verification:** corroborated — the placement, launch-write and sandbox-profile boundaries are read from `adapters.py`, `scratchop.py` and `commands.py` and covered by unit tests (`tests/test_adapters.py`, `tests/test_scratchop.py`, the launch-write op through the `maity runner scratchop` CLI in `tests/test_commands.py`, and the too-old-host refusal in `tests/test_supervisor.py`); a live Codex placement running with the read-only home is not yet observed and is still needed
**Source:** card tsk-hv7jbgy75zjt (a Codex placement's field report that its own sandbox denied the helper it must run, `permission_denied`, so no command ran); the review of the launch-write and sandbox-profile boundaries; the traced cause in `cli/src/maity/runner/adapters.py`; the reporting of the too-old-host refusal settled in the review of PR #1979, its detail code added by card tsk-m1mkmx0ncckr and request req-gb2rgpe7k94g
**See:** runner.md — 49caa654-c3ad-44c0-bdfd-3274aa2ddfa7 — as of 2026-11-18
**See:** runner.md — 3c074f5a-6245-4fd9-82a2-09b543738394 — as of 2026-11-18
**See:** runner.md#a-report-the-hub-refuses-as-invalid-is-sent-once-more-without-its-detail-or-dropped — b68a2e8b-8472-4cfe-88b1-8531d7275949 — as of 2026-11-21
**Revisit when:** a harness other than Codex needs a per-placement home, Codex stops keeping its per-command helper and session state under `CODEX_HOME`, or a placement is given a home with no scratch to carry it

Each Codex placement's `CODEX_HOME` lies inside that placement's scratch
(`adapters.codex_home`), under the workspaces root, rather than under the
runner's state directory. The runner still writes `config.toml` there and
links the operator's `~/.codex/auth.json` into it, not copied (carried from
49caa654). The codex sandbox re-opens the placement's scratch, so the home
inside it is reachable; every other placement hides the whole workspaces
root, so this home — its login link and its session state — is hidden from
them, exactly as the scratch is. Where there is no scratch to carry it (no
workspaces root to carve), the home stays in the runner's directory, where
the sandbox hides it. `maity-runner check` verifies from the local
configuration the parts it can see before a placement starts — that Codex is
given a scratch and that the workspaces root is not inside the state
directory — but it does not confirm that the scratch is created when a
placement actually runs, nor read an ssh target's own paths, so a runtime
fall-back to no scratch is beyond what it catches.

Because the home sits in the agent-writable scratch, two boundaries are
drawn explicitly. The sandboxed commands may read the home — its control
files and the per-command helper they run — but may write nothing in it
(`read`, not `write`): the runner writes those control files once before the
session starts, and a session cannot rewrite the configuration a later
restart reads. And the runner's own writes of those files go only to a
descriptor opened without following a link from the workspaces root, the
same anchor the scratch's make and removal use, so a `codex-home` swapped
for a link is refused rather than followed out of the scratch.

The runner writes those control files itself, so on an ssh host it runs the
host's own `maity` to do it, the same way it makes and removes the scratch
there — the launch-write op is reached through the `maity runner scratchop`
CLI, not only the runner's internal module path. A host whose `maity`
predates that op cannot anchor the home; the placement is then refused with
a clear reason (the host's `maity` is too old for Codex placements) so the
operator upgrades the host, rather than crash-looping the start or quietly
falling back to the hidden state directory where no command would run.

That refusal is reported as `failed` / `harness_refused` with the detail
`codex_host_too_old` (docs/api.md §15.7), and the host's own message goes
to the runner's log. Until card tsk-m1mkmx0ncckr put that code in the
contract, the report carried no detail (the choice of PR #1979): an unknown
detail made the hub answer `invalid`, and the runner re-sent the rejected
report every tick. A hub older than
the code still refuses the detail; the runner then sends the report once
more without it (b68a2e8b), so the refusal is recorded either way.
`retry_at` stays unset, so the start still does not crash-loop and only a
new generation retries.

**Reason:** the codex sandbox hides the runner's state directory, and it
hides a directory by mounting over it, so a path inside it (the old
`CODEX_HOME`) has nowhere to be reached and Codex cannot create or run its
per-command helper (`CODEX_HOME/tmp/arg0-linux`): every command failed and
`maity resume` never started (the incident on this card). The placement's
scratch already solves the same problem for a different directory — it sits
under the hidden workspaces root and is re-opened for this placement while
staying hidden from the others — so the home follows that precedent and
inherits it. Under the workspaces root the home is reachable like the
scratch and holds nothing of the runner's state or another placement's; its
control files are written by the runner and read-only to the session, and
the runner writes them without following a link, so the home adds no
writable surface and no write that leaves the scratch.

**Rejected alternatives:**
- Re-open a home in place under the state directory. A subpath can be
  re-opened under a hidden root — the clone and the scratch are, under the
  workspaces root the profile keeps `none` while it names them back. The
  state directory is different not because the re-open cannot be written but
  because it holds the runner's secrets — the credential, the records, every
  other placement's — and is kept wholly hidden: a readable hole into the
  secret store for one home weighs worse than a home in the agent-facing
  scratch, which holds no secret. So the home goes to the scratch.
- A sibling per-placement directory under the workspaces root beside
  `.scratch` (the card's wording). It would need its own secure
  make-and-remove path run as the agents' user, and its own re-open rule in
  the profile — each a new place the boundary could be gotten wrong — and it
  would be left behind on every closed placement unless a second cleanup
  matched the scratch's. Inside the scratch the home inherits the scratch's
  already-reviewed re-open and its removal; its own launch writes are
  anchored to the scratch root and its control files are read-only to the
  session (above), so the surface it adds is the one named here, not a new
  unreviewed boundary. The cost: a placement without a scratch (a host whose
  `maity` cannot carve
  one) gets no re-opened home and falls back to the runner's directory,
  where the sandbox hides it; `check` verifies the configuration before a
  placement starts (Codex is given a scratch, the workspaces root is outside
  the state directory), but a runtime fall-back to no scratch is beyond it.
- Keep Codex's home in the clone or its `.git`: the work tree is the agent's
  to commit, and `.git/maity` is the denied credential directory; a home in
  either would be committed by accident or refused by the sandbox.
- Fall back to no scratch when the host's `maity` is too old for the
  launch-write op. That would put `CODEX_HOME` back under the hidden state
  directory — the very incident on this card, where no command runs —
  functionally broken while looking like a clean start. A placement that
  cannot be anchored is refused with a reason the operator can act on
  (upgrade the host) instead, so the breakage is named, not hidden.

## A Codex start stops the app-server daemon left in its codex-home

**Id:** a0398852-94d9-4b31-b0d5-d337cbd74498
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-n6sajs3gyh8h (ops, agents03, 2026-11-23); the lead's rulings on the plan: build slice 1, log only on ssh; the review of #2175 (A2463) and the lead's ruling on it: no signal fallback in slice 1, one deadline over the whole stop; ops' measurement on Codex 0.171.0 and 0.172.0 (2026-11-24: `daemon stop` exits 0 in every case; the updater loop outlives it; Codex's record of the loop and its identity) and the lead's go on slice 2 with its rulings (the loop before the daemon; the pid only from Codex's record, checked through a pidfd; TERM only; also at close)
**See:** runner.md#codexs-codex_home-lives-inside-the-placement-scratch-not-the-runners-state-directory — 9084b0ed-985d-41ea-906d-cd9cc6e18879 — as of 2026-11-23
**Revisit when:** Codex gives a command or switch that ends the updater loop, or changes its record of the loop (`app-server-daemon/daemon-updater.pid`); or a stop when a placement only stops, or a fallback for a daemon that does not stop, is built; or the follow-up card tsk-p69g2w9ang28, which reads the agents' home again on a reconnect or an account change, lands

At every Codex start, interactive or supervised, first or restart, the
runner stops the app-server daemon that an earlier start left in the
placement's `CODEX_HOME` (`codexd.stop_codex_daemon`, called from
`Supervisor._start`). It does so in the start thread, outside the lock,
after the skill and before `_context`, which removes the old TMPDIR leaf,
and before the launch writes the new `config.toml`. The stop is
`codex app-server daemon stop` with the probed binary, run as the agents'
user with only `HOME`, `PATH` and that `CODEX_HOME` in its environment, on
every target. The agents' home for its `HOME` is the one the target found,
so no account lookup runs at the start. The agents' home is read when the
target is set up or connects and stays for the life of the runner process;
a change to the account takes effect at the next runner start. Reading it
again on a reconnect or an account change is deferred to the follow-up card
tsk-p69g2w9ang28.
One deadline of 20 s covers the check and the stop: up to 5 s for one
`sh` as the agents' user that walks from a root the runner makes and
checks itself (the workspaces root for a home in the scratch, the agents'
files without one) down to the home and says by a token whether it is a
directory, a link (at the root, the home or on the way), something else or
absent (a missing root included);
the stop gets what is left, and none runs once the check has used it up.
The check is a subprocess on every layout, so its wait is bounded; a child
stuck in an uninterruptible wait on a dead mount can still hold the call
while it is reaped, so the deadline bounds the wait, not every case. A
home not there yet has no daemon to stop. A home not below its root, or
one that is a link, lies behind one or is no directory, is not stopped: a
stop through a link would reach whatever home the link names rather than
this placement's. A check that gives no token, a failed sudo or ssh among
them, is a home that cannot be checked, and is not stopped either. The
check and the stop are not atomic: the path is named again to an external
binary. A stop that exits non-zero,
does not answer, cannot run or is skipped is one log line, and the start
goes on. Ops checked the command on Codex 0.171.0: it exits 0 in every
case, and only its JSON status tells them apart, which the runner neither
reads nor logs.

**The updater loop (slice 2).** `daemon stop` leaves Codex's
`app-server daemon pid-update-loop` running (ops: alive 120 s after the
stop on 0.171.0 and 0.172.0, ended by TERM within 2 s). At a package update
that loop starts a replacement app-server itself, with the environment of
the start that made it. So between the home check and the daemon stop,
within the same deadline, the runner ends the loop (`codexd.end_updater`).
It goes first so it cannot relaunch the daemon in between. The pid comes
only from Codex's own record in this home, `app-server-daemon/daemon-updater.pid`,
read with no link below the home. The pid is opened as a pidfd, and the
process must show this boot's id, the start ticks Codex recorded, the
agents' user, the loop's argv and this `CODEX_HOME` in its environment.
Then signal 0 through the pidfd, which shows the checked process is still
the one opened, then TERM, and then a wait on the pidfd, up to 3 s, until the
loop has exited: a loop still running at the daemon stop could still start
the replacement. Never KILL, never a pattern, nothing outside the home; a
loop that has not exited in time, and anything else, is one log line, and
the daemon stop goes on. The record is reached from the runner's root one
directory at a time with no link at any step, and all four of the
process's uids must be the agents' user's. Off the
runner's own user it runs as the agents' user (`maity runner codexd`), and
a host whose `maity` lacks it logs and goes on. On a system without pidfds
nothing is signalled. When a Codex placement is closed, the same steps
(loop, then daemon) run for its scratch in either layout, before its TMPDIR
leaf and the scratch with its `CODEX_HOME` are removed, or both would run on
without their home. Where the host's layout is unknown, nothing is asked of
it that pass, the stop included.

A stop that fails, does not answer or is skipped leaves the
old daemon running, so the new session may still reach it and fail as it
did before this change; the next start tries again.

A placement that started in the former per-project scratch layout and kept
running through the move into the holder left that home's daemon running:
only a close stopped the former home, and such a placement never closed.
Ops found one such placement's former home on a host on 2026-12-01 with
its three Codex processes still running (`pid-update-loop`, `app-server`,
`code-mode-host`; tsk-51ee14fexd7f, note nte-3bz7rja78wnt on
tsk-n6sajs3gyh8h). So the first start in the holder in a runner process
also stops the daemon in the former home on that target, the same stop,
quiet when that home is not there (the usual case); its other lines say
`former-layout home:`. Later starts in that process on that target do not
ask again: such a daemon dates from before the move, and a host whose
check hangs costs that deadline once. The mark is per placement, target and
workspaces root, since a placement that moves to another ssh host has that
host's former home to check (review A3095). It lives on the supervisor, not in the saved
records, so the next runner process asks again after a check that failed
or was skipped (review A3094), and it goes with the placement's record.

**Reason:** Codex 0.171 runs its turns in a managed daemon per `CODEX_HOME` that it
detaches from the TUI's process group. The runner ends a session with a
SIGTERM to the pane's process group (`Tmux.terminate`), so that TERM never
reaches the daemon: it outlives the session, a restart's next TUI talks to
it, and it still carries the environment of the start that made it. That
environment's TMPDIR is a leaf the runner removes at every start, so every
sandboxed command of the restarted session panicked.

**Rejected alternatives:**
- Only fixing the TMPDIR (keeping the first start's leaf, or one leaf for
  the placement's life). The old daemon would still run with an older
  generation's sandbox profile and network domains, which could stay in
  force after a change that made a new generation.
- Refusing the placement where the stop fails. The lead prefers an open
  start over a blocked one, and the next start tries the stop again.
- Killing every codex process of the agents' user. Other placements share
  that user, and their daemons are theirs.
- A signal fallback by CODEX_HOME in the environment or arguments, for the
  processes of the agents' uid: no proof of ownership against another
  process of that uid, a stale group snapshot or a reused pid (review of
  #2175). Slice 2 uses the identity Codex records instead, checked with a
  pidfd.
- Ending the loop after the daemon stop: the loop could start a
  replacement app-server between the two (ops, the lead).
- Leaving the loop running because it only updates: it relaunches the
  daemon with a stale environment at every package update (ops).

## agy's scratch lives under the host's shared temp directory, not beside the clone

**Id:** 8ec06e26-42b6-47b7-9f23-2bad37da3dfa
**Type:** decision
**Status:** active
**Evidence:** inferred
**Verification:** corroborated — the make/read/remove discipline, the owner, mode and no-follow checks, the per-user parent owned 0700, the hiding of that parent from the sandboxed Codex and Claude Code placements, the end-to-end `--review-file` read through a production-made scratch, and the clean removal of a scratch holding read-only or unsearchable directories are covered by unit tests (`tests/test_scratchop.py`, the supervisor lifecycle in `tests/test_supervisor.py`, and the review-file read through the recorded scratch in `tests/test_placed_reads.py`); a live agy placement posting a `review_result` with the scratch is not yet observed and is still needed
**Source:** card tsk-bbhcekjk2mgm and the dispatcher's approved design; the finding that agy's sandbox makes the workspace and the beside-clone `.scratch` read-only while the host's shared temp directory is writable from inside the sandbox, confirmed by a reviewer's live probe; the ownership question resolved by the dispatcher; docs-sourced, added 2026-11-23 (card tsk-c16hnxm0vc37): https://antigravity.google/docs/sandbox ("Workspace folders and paths allowed under write_file are mounted read-write."; "On macOS and Linux, anything not explicitly mounted is invisible inside the sandbox."), which disagrees with the probe — see the open conflict below; that doc sentence is uncorroborated until a live probe by an agy reviewer after the release
**See:** runner.md — 9084b0ed-985d-41ea-906d-cd9cc6e18879 — as of 2026-11-19
**Revisit when:** agy's sandbox gains a writable beside-clone location, a harness other than agy needs a scratch its sandbox cannot write beside the clone, or the per-user temp parent is given a cleanup for stale placements

An antigravity placement gets a scratch like Claude Code and Codex, so an
agy reviewer can write its `review_result` file, but not beside the clone:
agy's sandbox makes the workspace — and the beside-clone `.scratch` — read
only, so a scratch there could not be written. It goes under the host's
shared temporary directory instead, in a per-user parent
(`maity-scratch-<uid>`) with the per-placement directory inside it. The
runner records that path — the parent is resolved first, so a shared temp
directory that is itself a link does not break the session's own read — and
the session reaches it as `MAITY_SCRATCH`, with `TMPDIR` inside it, exactly as
for the beside-clone scratch; `maity`'s read of `--review-file` finds it
through the recorded-scratch path it already had (an absolute path outside the
clone, no link on the way), so that read needs no change.

The scratch is owned by, and reachable only to, the user agy runs as — the
runner's own user in the `single` layout, the agents' user in `agent_user` —
because a shared temp directory is writable by every user on the host and the
sandbox runs as that user. It is created the same way the scratch and the
Codex launch-writes are, as that user (`AsUser`), so the directory the runner
makes is owned by the user that must write it. The anti-hijack checks verify
ownership against that same user's id: the per-user parent and the
per-placement directory are each opened without following a link and must be
a directory owned by that id; the per-placement directory is private and made
fresh at every start (an earlier one removed first, a new one then created,
refusing one that is already there), so nothing carries across a restart and a
directory planted by anyone else is refused rather than used or written
through. The per-user parent is owned 0700 by that user and the per-placement
directory is given a random name the runner chooses (not the placement id),
recorded with the placement so the session and the runner find the same one
again; the random name keeps a user's own placements from colliding and is not
a secret. The runner creates the per-user parent before a placement whose
sandbox hides it (Claude Code or Codex) starts, so the deny path that
placement's sandbox is given is a real directory rather than a missing path a
placeholder would stand in for; a placement that hides nothing is given no
parent and has none made for it. Removing a scratch restores the owner's access on each directory first,
so one holding a read-only or unsearchable directory a build tool left (a
module cache, say) is still deleted and does not pile up. `repo/` stays
read-only and the plain-call stdin rule for `maity` is unchanged. On an ssh
host, whose remote user's id the runner does not hold, the scratch is not made
and the placement runs without one.

The residual risk is accepted knowingly. The scratch is separated against
other host users — the per-user parent and the leaf are owned 0700 by the user
agy runs as, so another host user cannot enter them — and against the
sandboxed Codex and Claude Code placements of that same user, whose sandbox is
told to hide the per-user parent so they cannot reach a scratch under it. It is
NOT separated against another agy placement, nor against an unsandboxed
placement, of the same host user: a shared temp directory is, by the agy
sandbox's own premise, writable by that user, and nothing here keeps one such
placement out of another's scratch. The 0700 mode gives only ordinary own-user
file permissions and the random leaf name only avoids collisions between a
user's placements; neither is relied on to separate one same-user placement
from another. This same-user exposure is accepted until each placement runs as
its own user (per-placement `agent_user` separation, the owner's pending
`req-ynkndnybr9z3`). The runner's reach into the parent also rests on the
shared temp directory's sticky and setgid bits (the root is opened without a
no-follow guard, as its being outside any per-placement control allows): a
host that does not set those bits on its shared temp directory weakens that
assumption, which is why the location is the conventional sticky shared temp
directory and not an arbitrary one.

Open conflict (2026-11-23, not resolved): the reviewer's live probe found the
workspace read-only in agy's sandbox, while agy's sandbox documentation says
"Workspace folders and paths allowed under write_file are mounted read-write."
Both are recorded; neither is taken as the stale one. Why they differ is
unknown; one possible explanation, unverified, is that agy's workspace folder
is not `repo/` (agy starts in the folder above the clone). Either way the
clone's `.git` stays read-only by agy's sandbox policy: two agy reviewers
found it so in live sessions (2026-11-23), and the runner gives it no
`write_file` allow until a live probe shows that the denies inside a
writable `.git` hold (the agy settings entry, af2e96d9).

**Reason:** the recorded-scratch machinery already draws the boundary this
needs — a placement-owned writable directory the runner records, that
`maity` reads a named file in through descriptors without following a link,
removed when the placement ends — and reusing it means `--review-file` needs
no new code path and the agy scratch inherits the same, already-reviewed
read, lifecycle and `MAITY_SCRATCH`/`TMPDIR` export. The host's shared temp
directory is chosen because it is the one location the runner controls that
is writable from inside agy's sandbox: the sandbox exposes it as writable
while keeping the workspace and the beside-clone scratch read-only, so a
directory the runner creates there is visible and writable to the agy
session. The ownership rule follows from the two layouts both having to hold:
in `single` agy runs as the runner's user, so a 0700 directory owned by that
user is both safe and writable; in `agent_user` agy runs as a separate user,
so the directory must be owned by *that* user to be writable, and the check
must verify ownership against the user the runner created it as, not blindly
the runner's. Creating it through `AsUser` makes the two layouts one code
path, and the owner check reads back the id it was created as.

**Rejected alternatives:**
- Give agy the beside-clone `.scratch` like Claude Code and Codex. Its
  sandbox makes that location read-only, so the session could not write the
  scratch at all — the reason agy had none before.
- Teach `--review-file` a runner-named, placement-owned writable path of its
  own, without the full scratch machinery. It would need its own make,
  record, read-with-no-follow and removal rules — each a new place the
  boundary could be gotten wrong — to end at the same contract the recorded
  scratch already provides, and it would give the session no `MAITY_SCRATCH`
  or `TMPDIR` for a review's other leftovers. Reusing the scratch gives one
  reviewed boundary and one lifecycle instead of a second, narrower one.

## Codex reaches the operator's login through a link in its per-placement home

**Id:** 49caa654-c3ad-44c0-bdfd-3274aa2ddfa7
**Type:** decision
**Status:** superseded
**Superseded by:** 9084b0ed-985d-41ea-906d-cd9cc6e18879
**Evidence:** inferred
**Source:** runner design v2 §6.1 and §6.2 (a `CODEX_HOME` per placement); implementation of runner slice R5b, 2026-10-22; whether Codex rewrites `auth.json` on a token refresh is unverified (the design marks it *verify*)
**Revisit when:** a real Codex run shows the link replaced by a file, or the operator's login going stale while an agent's stays fresh

Each Codex placement gets its own `CODEX_HOME` under the runner's state
directory. A `config.toml` written by the runner sets the sandbox,
approvals and network rules. The operator's `~/.codex/auth.json` is
linked into it, not copied.

**Reason:** a per-placement home keeps `codex exec resume --last` from
picking up another agent's session and keeps the operator's own Codex
configuration out of the agents' runs. The login, though, is one account.
A copy would go stale when Codex refreshes the token in one place and
not the other, and the agents would start failing while the operator's
own Codex still works. A link keeps one file for both.

**Rejected alternatives:**
- Copying `auth.json` at every start: the copy can diverge after a
  refresh, and the next start would overwrite a newer token with an older
  one.
- Running Codex with the operator's own `CODEX_HOME`: every agent would
  see the operator's history and configuration, and `--last` would cross
  placements.

## Codex is confined by its sandbox, so it refuses command allowlists

**Id:** c2acd907-0f26-4850-8272-063390f1d6a7
**Type:** decision
**Status:** superseded
**Superseded by:** 79837674-493a-43dd-8670-e8b163309bca
**Evidence:** confirmed
**Source:** review of runner slice R5b by a member who runs Codex, 2026-10-22, and the coordinator's ruling on it
**Revisit when:** Codex gains a per-command allowlist the runner can write (an exec policy it honours in `exec` and the TUI), or the contract settles another `confinement` value

Codex placements are advertised with `confinement: "sandbox"`, not
`allowlist`. A placement for a repository whose `allow` list is not
empty is refused for Codex (`harness_refused`). The project's own
Codex configuration is kept out by marking the clone untrusted.

**Reason:** the runner's Codex profile limits files and network through
Codex's sandbox, but Codex has no command allowlist the runner can write.
Advertising `allowlist` would tell the human choosing a runner that
commands are filtered when they are not. A repository `allow` list would
look honoured while it is ignored. Refusing makes the gap visible. A
trusted clone would load a committed `.codex/config.toml` over the
runner's profile, and one reviewer saw that switch the sandbox off.

**Rejected alternatives:**
- Keep advertising `allowlist` and ignore the grant: a claim the runner
  cannot keep.
- Build an exec-policy layer for Codex now: unverified against the
  shipped Codex, and the sandbox already sets the boundary that matters.

## Codex starts without the grant parts it cannot enforce

**Id:** 79837674-493a-43dd-8670-e8b163309bca
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer, 2026-11-17 (req-0t1qj70vh3st): one ChatGPT reviewer on each runner, refused on a runner whose repositories grant commands and pull requests to the Claude Code coders; the lead's approval of the plan on card tsk-fgnag2jvv4fx, 2026-11-17
**See:** runner.md#a-codex-placements-push-goes-to-the-runner-through-a-push-request-file-and-the-runner-pushes-from-outside-the-sandbox — 52fdc47f-e82e-4694-8867-7028f59ac8ae — as of 2026-12-25
**Revisit when:** Codex gains a per-command allowlist the runner can write, or a way for one command to leave its sandbox, so that `maity gh` could run outside it

With its sandbox on, a Codex placement starts on a repository whose
grant has an `allow` list or `pull_requests`. It does not get those
parts, nor `lead` (`adapters.codex_left_out`): the `allow` list is not applied, so
every command runs in Codex's sandbox, listed or not, and the runner
writes no pull-request grant for it (an empty record, no word of `maity
gh` in its prompt), as without the grant; it does not enforce that a
Codex agent opens no pull request. With its sandbox off (`require_sandbox` unset, so the start is not
refused for the sandbox alone), a grant with any of `allow`,
`pull_requests` or `lead` refuses the start (`harness_refused`), as every
such grant did before.
`maity-runner check` warns about each part for every such repository
when `[harness.codex]` is configured, and the runner logs them at each
Codex start. Codex is still advertised with `confinement: "sandbox"`,
and its network list (`network`) still applies inside the sandbox.

**Reason:** the grant is per repository, so its Claude Code parts kept
every Codex placement off that repository. Starting it with its sandbox
on widens nothing: with an empty `allow` list Codex already runs every
command in its sandbox. Without the sandbox nothing would take the
list's place, so the refusal stays for that case. What the refusal also
guarded against was a list that looks honoured while it is ignored, and
naming the left-out parts in `check` and in the log keeps that visible.
`maity gh` is built to run outside a harness's sandbox, as every
`maity` call does for Claude Code; Codex's `maity` runs inside it, so
Codex gets no pull-request record.

**Rejected alternatives:**
- Keep refusing (c2acd907): one harness's grant blocked another harness
  on the same repository.
- A grant section per harness (`[repositories."…".harness.codex]`): a
  larger shape than needed once nothing a harness cannot enforce blocks
  its start.
- `maity gh` for Codex inside its sandbox: what `maity gh` reads to
  open a pull request would then be readable by the repository's code.
- Start a Codex without its sandbox and only say so in the log: nothing
  would stand in for the left-out `allow` list.

## An interactive Codex start answers its folder prompt with "Open restricted", and nothing else

**Id:** fea3c3a3-6250-4791-b0ad-396f05507374
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-57nsjjddzk3s (an interactive Codex 0.169 placement stopped on the prompt on an operator's PC, 2026-11-17); Codex 0.169.0's own source (tui/src/onboarding: the prompt, its choices, and its test that a restricted choice saves no trust); the lead's approval of the plan on the card, 2026-11-17
**Revisit when:** Codex gains a setting or flag that skips the folder prompt for an untrusted folder, or changes the prompt's text or what its restricted choice saves

The runner marks the clone untrusted (c2acd907-0f26-4850-8272-063390f1d6a7),
and Codex 0.169 asks about such a folder at every interactive start
("Folder access"), its first choice "Open restricted" highlighted. Nobody
answers in a placed session, so the agent never started while the
placement reported `running`. For an interactive Codex, the runner
looks at the pane for `FOLDER_PROMPT_WITHIN` after the start; when it
shows "Folder access" and "Open restricted", and nobody is attached, it
presses Enter once and logs it. A folder prompt without that choice
(one offering "Trust and continue") is never answered: the log says the
harness waits on a first-run prompt. The pane's text is only matched
(`Tmux.pane_has`), never kept, logged or sent, as in the idle check.
A session adopted after a runner restart is looked at for a prompt to
answer only on the adopting tick, and only within `FOLDER_PROMPT_WITHIN`
of the start the earlier process made. Before every idle check of a
Codex session the runner looks for the folder prompt: while it shows,
or a look cannot tell, no idle line or key is sent, also for a prompt
that shows only later; once it is gone (a person answered it), the idle
check runs as before. One look decides that check only.

**Reason:** "Open restricted" keeps the folder untrusted and saves
nothing, so the clone's own `.codex` configuration stays out exactly as
before; no setting that skips the prompt for an untrusted folder was
found in Codex 0.169's onboarding code. Answering only that
choice means the runner can never be the one that trusts a folder.

**Rejected alternatives:**
- Mark the clone trusted: Codex would load a committed `.codex/config.toml`
  over the runner's profile (c2acd907-0f26-4850-8272-063390f1d6a7).
- Refuse interactive Codex and offer only supervised: not needed while the
  restricted choice exists; it stays the fallback if a version drops it.
- A placement `detail` for a harness waiting on a prompt: a contract change
  for a case the log already names; the lead chose the log line.

## Antigravity starts in a workspace folder that holds only the clone, in a mode the runner sets

**Id:** b0646ec1-c909-456c-842d-28f2d4facd54
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the owner's go for the adapter, relayed 2026-11-12 (req-1vm61j2rm2ye): a workspace folder per placement with the clone inside, agy started in the folder, no home directory per placement for now; test runs of agy 1.5.7 recorded in the notes of card tsk-e062xzrgfxxc (2026-11-12); docs/api.md §15.3 and §15.5
**Revisit when:** agy gains a switch that keeps a directory's own configuration out, or a settings directory per session without a first-run consent; or the owner wants the agents' agy settings apart from those of the user they run as

An `antigravity` placement runs agy in a folder the runner creates per
placement, with the clone as `repo` inside it and nothing else. The
runner refuses to start when the folder holds anything else. Every
session gets settings the runner writes (`--settings`): the default agent
mode (`accept-edits` for an interactive start since 7aa15a74), commands in
the sandbox without asking, the sandbox on, the folder
trusted, `.git/maity` denied to the file tools, `maity` allowed, with
`read_url` for the hub, the forge and the grant's `network` hosts; the
grant's `allow` commands are not given to agy (f8a7b727). agy uses the home of the user the agents run
as, so that user's own agy settings apply to every agent.

**Reason:** agy loads the start directory's hooks, MCP servers, plugins,
skills and rules even for a headless run in an untrusted directory, and
the hooks and MCP servers ran outside its sandbox in the test. None of
its settings switches that off; unknown keys are refused. Started one
level above the clone, it loaded none of the clone's configuration, also
after the agent had worked in the clone. The folder is writable for the
agent, so a run could leave configuration there for the next one: hence
the check at every start, and in `supervised` mode before every run of
the loop too, which starts agy again per event and after a failed run
without the supervisor (the loop runs the same check, through the same
listing, as the agents' user; review of PR #1815). The mode is set because agy 1.5.7 made `auto`
the default, also headless, and in the test its reviewer model let a
command leave the sandbox and list `.git/maity`. The settings are merged
with the user's own, not replacing them; the owner accepted that for
now. Resuming with `-c` is enough, because agy scopes it to the working
directory and the folder is per placement (a headless `-c` continued the
folder's conversation in the test).

The folder must not lie inside a git work tree either: agy then loads
the configuration of every directory up to that tree's root. In a test
(2026-11-12), a folder that was no repository, below a repository with
agy rules and an MCP server, loaded those rules and started the server;
with the ancestor's `.git` moved away it loaded nothing from above. With
the session's git variables set (`GIT_COMMON_DIR` naming the clone's
`.git`), a run in the folder still loaded nothing from the clone. So the
runner refuses a start when any directory above the folder has a `.git`
entry. agy takes the work tree from `$PWD`, not the physical directory:
started through a symbolic link inside a repository, at a folder that
physically lay outside, it loaded the repository's rules, skills and MCP
server; the reverse loaded nothing. So the folder's path must be its
real path, and the walk then covers both. An entry beside the clone also counts as unsaved work before a
removal: git in the clone cannot see it, and a retention expiry must not
delete what the agent left there.

**Rejected alternatives:**
- The clone as the working directory, or added with `--add-dir`: the
  repository's agy configuration loads and runs unsandboxed code.
- A home directory per placement (as `CODEX_HOME` for Codex): it would
  keep the operator's agy settings and conversations away from the
  agents, but an interactive start in a fresh home shows agy's first-run
  terms and data-use consent, and a changed `HOME` reaches the agent's
  git, `gh` and `maity` as well. The owner chose the shared settings.
- Checking the folder for agy's known configuration names only
  (`.agents/`, `GEMINI.md`, `AGENTS.md`, …): the set agy reads can grow
  with any release; anything besides the clone is refused instead.
- Cleaning the folder before a start: it could delete the agent's work;
  the runner deletes nothing and names what it found.
- Checking only the folder itself: an ancestor work tree's
  configuration loads all the same (review of the contract, confirmed by
  the test above).
- Resuming with `--conversation <id>` from the previous run's JSON: the
  supervised loop would have to read and keep it, for no gain over `-c`
  in a folder of its own.
- Leaving agy's mode as it comes: `auto` lets a model decide whether a
  command leaves the sandbox.

## agy's sandbox is reported off until the runner sees agy's own sandbox start

**Id:** 7b878d0c-623f-4aa9-97d5-8b3ecc23c2d6
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the antigravity adapter (tsk-ydpnmpdzpc0a, code part), 2026-11-14; agy 1.5.7's `--help`, its changelog and its built-in documentation; docs/api.md §15.3; review of PR #1815 (fix order A449: a namespace probe is a precondition, not agy's sandbox start), 2026-11-14
**See:** runner.md#antigravity-starts-in-a-workspace-folder-that-holds-only-the-clone-in-a-mode-the-runner-sets — b0646ec1-c909-456c-842d-28f2d4facd54 — as of 2026-11-14
**Revisit when:** agy gains a command, flag or dry run that starts its terminal sandbox alone without a model call or the sign-in, or a setting that fails a run when the sandbox is missing: then a bounded check of that start can report `on`

The runner advertises `sandbox: off` for agy on every host, so an agy
placement runs as `sandbox_unavailable` and `require_sandbox = true`
refuses it. The session settings still switch agy's terminal sandbox on
(`enableTerminalSandbox`): what the runner reports does not change what
agy does. `maity-runner check` tries, as the agents' user, whether the
namespaces agy's sandbox needs start (`unshare --user --map-root-user
--mount --pid --fork --net true`, on Linux, on an ssh host there) and
prints the result as a diagnostic, "agy's sandbox start not verified";
it never turns the capability on.

**Reason:** §15.3 lets the runner say `on` only where it has seen agy's
sandbox start, because agy runs a command without it, silently, where it
cannot start. agy 1.5.7 has no command that starts only its sandbox, as
`codex sandbox -- true` does for Codex. Namespaces that start are the
precondition named in agy's changelog, not agy's sandbox start, so they
cannot satisfy the contract; until a bounded check of agy's own start
exists, the code follows the contract and reports `off`.

**Rejected alternatives:**
- Reporting `on` where the namespaces start (the first version of this
  PR): a precondition probe, which the contract does not accept as having
  seen the sandbox start.
- A headless `agy -p` run that executes one command: it needs the
  operator's sign-in, costs model quota at every service start, and its
  answer is the model's text, not an exit code.
- Turning agy's sandbox off in the session settings while it is
  reported off: `proceed-in-sandbox` would then fall back to asking,
  which a supervised run refuses, and a host where it does start would
  lose it.

## The agy probe tells a refusal agy's AppArmor profile may lift from one nothing lifts, and an agy start where nothing lifts it is said aloud

**Id:** 24f14360-e568-46eb-8132-690dd741b94e
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** tsk-xjy2d5617sar, 2026-11-22: ops 3yc2's live check on the Ubuntu runner (note nte-vhg5zfwsje6h: agy 1.5.14's own `clone` of user, mount, pid and net namespaces succeeds there under its AppArmor profile, while plain `unshare` fails at `uid_map`); the four-host table (notes nte-dty526f7nv5s, nte-w7et0ds1eb3h); 3yc2's checks (a)–(c) on the same host; the lead's rulings on the warn-or-refuse question and on the fallback; the third review round of #2119, 2026-11-22 (the refused unshare call, the one-line refusal); its fourth round, 2026-11-23 (the refusal only with unshare's failure status 1, the EACCES sentence)
**See:** runner.md#agys-sandbox-is-reported-off-until-the-runner-sees-agys-own-sandbox-start — 7b878d0c-623f-4aa9-97d5-8b3ecc23c2d6 — as of 2026-11-22
**Revisit when:** an unprivileged process can run under, or read the attachment and rules of, a loaded AppArmor profile; agy gains a bounded start of its sandbox alone; the maintainer overrules the start-anyway rule below

`agy_sandbox` answers five ways, as the agents' user. The namespaces start
(`ok`, as before). The `uid_map`, `gid_map` or `setgroups` write is
refused, but a loaded AppArmor profile is named `agy`, or after agy's
binary as found on the PATH or with its symlinks resolved (as the agents'
user, on an ssh host there): a warning, "not verified". A profile without
a name of its own is named after the path it attaches to, the real one,
while `which` may give a symlink. That write is refused and no such
profile is loaded: "cannot start", an error that names the profile that
clears it. The unshare call itself is refused (`refused`): "cannot start"
too, an error that says the kernel or a container refuses user namespaces
and that a profile for agy does not clear it, and no profile is looked
for. Or the probe cannot tell (no `unshare`, a failure of the lookup or the
run, a timeout, a failure that is no permission refusal, the profile list
unreadable or read only in part, agy's path not resolvable): "not
checked", a warning. A refusal counts only with unshare's own failure
status 1 (a signal, sudo's or ssh's status tells nothing) and stderr that
is exactly one line, `Operation not permitted` on one of those writes or
on the unshare call (read under `LC_ALL=C`); a refusal beside any other line tells
nothing. "cannot start" on the write needs every profile name read, and
the agents'-side listing tells a missing part under a directory it can
search (no AppArmor) from one it cannot reach (unreadable), and reads
every entry, hidden ones too. Every command of the probe (`unshare`,
`realpath -e`, the listing) is looked up and run with the system's own
PATH, never the agents', where a directory they can write to could hold an
`unshare` that exits 0 and hides the error, or a `realpath` or `cat` that
names any profile (the review of #2119). Both "cannot start" errors say
that `require_sandbox` only refuses the starts, so the error stays
whatever it says. A start asks the probe once per target and agy binary for the
service's lifetime; "not checked" is not kept, since a one-off timeout
would keep every later start quiet where the next probe says "cannot
start". Where the answer is "cannot start" and `require_sandbox`, unset
(agy's default) or false, let the start through, the runner logs loudly, at
every such start, that the placement's commands will run unsandboxed. With
`require_sandbox = true` the start is refused, as it already was, since
agy's sandbox is reported off. The test suite stubs the probe for every
test but its own, so no start or check test runs the host's `unshare`.

**Reason:** On the Ubuntu runner, `kernel.apparmor_restrict_unprivileged_userns
= 1` refuses user namespaces to every program whose profile lacks `userns`,
so the plain probe failed and `check` said agy runs unsandboxed. But an
operator-loaded profile for agy grants `userns`, and agy's own sandbox was
seen starting there (3yc2), so the warning was false. The probe can only
tell the two apart by the profile's name. The behavioural check was tried
first, and it cannot work unprivileged: 3yc2's check (b) found that under
`aa-exec -p agy`, or after writing `exec agy` to
`/proc/self/attr/apparmor/exec`, the label becomes the stack
`agy//&unconfined`, and `unshare` still fails at `uid_map`. Check (a) found
that the profile's `attach` reads `<unknown>` and its `raw_data` is
unreadable without privilege. The cost of going by the name: a host whose
profile named `agy` does not grant `userns` gets a warning, where the error
would be right. The probe can err only towards a warning, never towards
`ok`. The maintainer's standing rule (2026-11-18) is that every agent must be
startable and that a trade-off such as no sandbox is allowed when it is
documented, so the start follows `require_sandbox` instead of being
refused outright, and it is never silent.

The split of the refused unshare call into its own answer came from the
third review round of #2119 (pcbf, uk6x): under AppArmor's userns
restriction the call succeeds and the mapping write fails (what 3yc2 saw),
while `unshare failed: Operation not permitted` means the kernel (a sysctl
such as `kernel.unprivileged_userns_clone`) or a container's seccomp
refuses the namespace before any profile is asked. A profile named `agy`
must then not turn the error into a warning while agy still runs
unsandboxed. That reading of the call's refusal comes from the reviewers
and the kernel's documented behaviour, not from a host seen doing it, so
this part is inferred while the rest of the entry is confirmed. On a host
where an AppArmor profile confining the agents' user itself refuses the
call, the probe most likely gets "not checked", since AppArmor denies
`userns_create` with EACCES, not EPERM (upstream reports, Launchpad
2065088; unverified on a host). Requiring the refusal
as one whole line came from the same round: the words were matched
anywhere in stderr, so a refusal beside another failure, or the words on
different lines, read as "cannot start".

**Rejected alternatives:**
- One "cannot start" text for both refusals that names both causes (the
  round-3 alternative): the operator could not tell which one the host
  has, and a profile named `agy` would still lift the call's refusal to a
  warning.
- The behavioural probe: run the same `unshare` under agy's profile
  (`aa-exec`, or a `change_onexec` write). An unprivileged task only
  stacks the profile and stays restricted, so it never succeeds (3yc2's
  check (b)), and it cannot confirm agy's profile.
- Reading `kernel.apparmor_restrict_unprivileged_userns` to choose the
  branch: what decides is the loaded profiles, not the sysctl, as the
  bubblewrap probe found (0f216e9d-1661-4887-a035-094efa301dfa). The
  probe stays behavioural up to the refusal and reads only the profile
  names after it.
- Refusing every agy start where its sandbox cannot start, whatever
  `require_sandbox` says (xpde's first proposal, matching Claude Code's
  "strict or not at all"): the lead ruled against it under the
  maintainer's startable-agents rule, so it is recorded here for the
  maintainer to overrule in the PR.
- A contract detail code for the unsandboxed start: the lead left it out of
  this change. The report stays `sandbox_unavailable`, and a code would
  be its own contract card.

## agy's session settings: no command grants, the sign-in denied, hosts allowed

**Id:** af2e96d9-ddfc-4415-9118-48bce30f8bf8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Verification:** uncorroborated — the `read_file` allow for the skill (2026-11-23) rests on agy's documentation only; no live agy session has run with it yet (a probe by an agy reviewer after the release is still needed)
**Source:** the antigravity adapter (tsk-ydpnmpdzpc0a, code part), 2026-11-14; the test runs of agy 1.5.7 in the notes of card tsk-e062xzrgfxxc; agy's built-in documentation of its rule forms; `agy --settings <file> agents` in a home of its own, which refuses unknown settings and values but not malformed rules; for the skill allow and the `.git` ruling (card tsk-c16hnxm0vc37, the lead's ruling on the review of PR #2147, 2026-11-23, docs-sourced, read by the coordinator): https://antigravity.google/docs/sandbox ("On macOS and Linux, anything not explicitly mounted is invisible inside the sandbox."; "Paths allowed under read_file are mounted read-only."; "Workspace folders and paths allowed under write_file are mounted read-write.") and https://antigravity.google/docs/permissions ("Paths granted under read_file dynamically populate the sandbox's read-only filesystem allowlist."; "Deny > Ask > Allow."; "Deny read implies deny write."); the symptoms reported by two agy reviewers (an empty skill directory, a read-only `repo/.git`)
**See:** runner.md#antigravity-starts-in-a-workspace-folder-that-holds-only-the-clone-in-a-mode-the-runner-sets — b0646ec1-c909-456c-842d-28f2d4facd54 — as of 2026-11-14
**Revisit when:** a real session shows a rule form not matching as assumed, or git cannot reach the forge from agy's sandbox; a live agy session shows the skill unreadable despite its allow, or a sandboxed command still asking for the skill; a live probe shows whether `.git`'s denies hold inside a writable `.git`

Details of the settings §15.3 describes, chosen in the code:

- A grant's `allow` entry became `command(<prefix>)`: the words before
  a closing ` *`; an entry with another `*` is left out. Only the prefix
  form was seen to work in a run; agy accepts a malformed rule at start
  without a word, so an unverified form (`regex:`) could silently match
  nothing. The cost: an entry without ` *` allowed any arguments.
  Superseded for entries without `*` by the exact grants below
  (f0ef544a-a531-4073-9572-af946f5475b2), 2026-11-15, and for the closing
  ` *` entries too — no command grant is given to agy any more — by
  f8a7b727-8c1f-4df9-98eb-8f9ef8879352; the left-out entry with another
  `*` stays as described here.
- The file tools are denied the private paths every sandbox hides, but
  for `~/.gemini` only agy's sign-in file: agy's sandboxed commands use
  their scratch and artifact directories there. Other harnesses' sandboxes
  hide all of `~/.gemini`.
- Writes to GIT_PROTECTED are denied to the file tools, as Claude Code's
  `Edit` denies are. Whether such a deny also makes the path read-only in
  agy's sandbox, as the `.git/maity` read deny masked that directory in
  the test, is unknown, so each session gets SANDBOX_GIT_CONFIG as well;
  the three settings do no harm where `.git/config` stays writable.
- `read_url(<host>)` for the hub, the forge and the grant's `network`
  hosts, agy's documented rule for a domain, so git and `maity`'s
  traffic may get out of the sandbox's network block. Not seen in a run.
- `command(...)` denies only for prefixes (`git -c`, `git --config-env`,
  `git --exec-path`, `gh`, `maity runner`); git is not allowed at all and runs in the
  sandbox, as §15.3 lists only `maity` and the grant.
- The delivered Keep the Why skill gets a `read_file` allow and keeps its
  `write_file` deny (2026-11-23). agy's sandbox shows only what a rule
  mounts, so with the deny alone the skill directory came up empty in the
  sandbox; a `read_file` allow mounts it read-only, and the deny still wins
  over any allow. Open: the docs do not say whether the `read_file` allow
  also removes the approval prompt for a sandboxed command reading the
  skill, or only for agy's file tool. Open as well: whether agy matches a
  `read_file` rule on path-segment boundaries is unverified, so a sibling
  whose path starts with the rule's (`<key>/plugin` followed by more
  characters) might be readable too. The exposure is small: it is read
  only, and the copy's directory holds only what the runner made in its
  own skill store (its manifest beside `plugin`). The live probe checks it. The path is the resolved one on a local
  target (2026-11-23, the review of PR #2147), so the rule, the session's
  `MAITY_KTW_SKILL_DIR` and the mount name the same directory.
- The clone's `.git` gets no `write_file` allow (2026-11-23): agy gets no
  `write_file` allow at all. `.git` stays read-only as agy's sandbox
  mounts it (the probe recorded in 8ec06e26; reported again by two agy
  reviewers, whose `git fetch` failed there), and the agents use a scratch
  clone instead. Opening it waits for a live probe: a disposable placement
  given such an allow checks that `.git/hooks`, `.git/config` and
  `.git/maity` stay unwritable, since agy does not document whether a
  write deny inside a writable mount still holds. That probe is its own
  card, not yet filed.

**Rejected alternatives:**
- Dropping the skill's `write_file` deny so the directory shows again: the
  skill is the runner's checked copy and must not be written, and a
  `read_file` allow alone mounts it read-only.
- A `write_file` allow for the clone's `.git` now, unprobed (first in PR
  #2147, taken out on the lead's ruling): if the denies inside it did not
  hold, `.git/hooks` and `.git/config` would be writable from the sandbox,
  and what they name runs outside it. The workaround for a read-only `.git`,
  a scratch clone, costs only time.
- Denying all of `~/.gemini` to agy as well: it could break agy's own
  sandboxed scratch, unseen.
- Mapping grants with agy's `regex:` form to keep Claude Code's exact
  match: no run showed how agy anchors it. Taken up later as a deny
  beside the allow, once agy's matching code had been read
  (f0ef544a-a531-4073-9572-af946f5475b2).

## agy grants are exact, as for Claude Code: a deny for each exact entry's longer forms

**Id:** f0ef544a-a531-4073-9572-af946f5475b2
**Type:** decision
**Status:** superseded
**Superseded by:** f8a7b727-8c1f-4df9-98eb-8f9ef8879352
**Evidence:** inferred
**Source:** card tsk-k5z0t8gdr835 and the coordinator's go-ahead for the deny design, 2026-11-15; agy's permissions documentation; agy 1.5.9's command matching read from its binary; `agy --settings <file> agents` in a home of its own; review order A582 on #1828 (the line-feed case), with Go's regexp/syntax source; review order A587 on #1828 (the empty argument), with agy's terminal.RequiresExactMatch, its walker, terminal.wordLiteral and extractSimpleCommands.func1 read from the binary
**See:** runner.md#agys-session-settings-no-command-grants-the-sign-in-denied-hosts-allowed — af2e96d9-ddfc-4415-9118-48bce30f8bf8 — as of 2026-11-15
**Revisit when:** a signed-in agy session shows how an environment assignment (`VAR=x cmd`) or a plain redirect (`cmd > f`) on a granted command is matched, or an agy release changes how `command(...)` rules match, keeps an empty word, or adds an exact form

An exact `allow` entry `a b` (no `*`) becomes the allow rule
`command(a b)` plus the deny rule
`command(regex:a b [[:ascii:][:^ascii:]]*)`; an entry
ending in ` *` stays a plain prefix, and one with another `*` is left
out, both as before. An exact entry is left out for agy, named by
`maity-runner check`, and runs in agy's sandbox like an unlisted
command when a word holds a character outside letters, digits and
`_ / = : @ % , -`, or when another entry may allow a longer command
that starts with it. One covered by a ` *` entry gets no rules.

**Reason:** agy matches `command(x)` and `command(regex:x)` both by the
command's first words: a rule with more words than the command never
matches, otherwise each of the rule's words is compared with the
command's word at that place, literally or as `^(?:word)$`, and nothing
anchors the end. An allow alone therefore granted any arguments, a
wider grant than Claude Code's exact `Bash(a b)`. The deny has one word
more, so it never matches the entry itself and matches every longer
form, and deny beats allow; a longer form is then refused, also inside
the sandbox, as an ungranted command is under Claude Code's `dontAsk`.
agy accepts a regex that does not compile without a word and it then
matches nothing, so a deny it could misread would fail open: hence the
character set, which holds no regex or shell metacharacter (`.` and `+`
included, which match more). Without its deny an exact entry would be a
prefix, so such an entry is not allowed at all. The deny's last word
is a bracket class of all ASCII and all non-ASCII characters, not
`.*`: agy compiles each word with Go's `regexp.Compile` (syntax.Perl,
without the `s` flag), where `.` matches every character but a line
feed, so `.*` did not cover a quoted argument holding one. The class
holds no backslash, quote, parenthesis or `|`, which agy's shell split
of the rule would take apart or reject; it reaches the regex compiler
unchanged on every path of that split. Two exact entries that
share a start cannot both stay exact with one deny each: the shorter
one's deny refuses the longer one, so the shorter one is left out.
The env-assignment and redirect cases in **Revisit when** are open: both
need a signed-in agy, which has not been allowed for a test run.

**Limit (superseded):** agy cannot tell an extra empty argument apart; it is allowed.
`a b ''`, `a b ""`, `a b $''`, `a b ' '` and `a '' b` run as `a b`,
outside the sandbox, though the shell passes one argument more. No rule
can catch it (review order A587 on #1828, agy 1.5.9 read from its
binary): such a line does not make agy match the whole line, since
`terminal.RequiresExactMatch` fires only on a NUL, a non-ASCII control,
format or space character, a parse error or a construct its walker
refuses, and the walker accepts `*syntax.SglQuoted` (with or without
`$`) and a `*syntax.DblQuoted` of literals; so agy matches words, and
`terminal.wordLiteral` takes a quoted word's raw text and ends in
`strings.TrimSpace`, and `extractSimpleCommands.func1` skips a word
whose text is then empty, before `shared.coversCommand` hands the words
to `MatchesConfigAny`. `MatchesConfigAnyRaw`, the only matcher that sees
the raw line, runs only on the whole-line path. The same trim makes
`a ' b'` count as `a b`. `maity-runner check` names the limit once per
repository with exact entries for agy, and docs/runners.md says it to
the owner.

**Rejected alternatives:**
- Keeping the prefix match as a recorded difference: one harness would
  get a wider grant than another from the same list.
- A PreToolUse hook that forbids leaving the sandbox for a line that is
  not an exact grant: `--settings` refuses `hooks`, so it would live in
  the workspace's `.agents/`, which the agent can write, or in the
  agents' user's shared `~/.gemini`, re-parse the shell itself, and was
  untried.
- A shim for the granted programs on `PATH`: an allowed command leaves
  the sandbox, and agy canonicalises command names, so the shim cannot
  tell a sandboxed call from one that leaves it.
- `ask` rules instead of the deny: a person is asked in an interactive
  run and a headless run refuses, so nothing beyond the deny.
- Escaping `.` or `+` in the deny: agy splits the rule like a shell
  line, which would take the backslash, and no run showed another
  escape working; left out rather than risk a deny that fails open.
- A complement regex per word so that entries sharing a start stay
  exact together: complex, and untried in agy.
- `(?s).*` or `[\s\S]*` as the deny's last word: the shell split takes
  the backslash, and the parentheses are shell syntax, so the word
  would reach the compiler only through agy's fallback for a line that
  does not parse; the bracket class needs no such fallback.
- A deny that catches an empty quoted word after an exact entry (review
  order A587's option (a)): agy drops the word before any rule is
  compared, and `MatchesConfigAnyRaw` sees the raw line only on the
  whole-line path, which such a line never takes; no rule can say it.

## agy command grants are dropped, exact and prefix: agy reads the command past a leading assignment or wrapper

**Id:** f8a7b727-8c1f-4df9-98eb-8f9ef8879352
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-vgce05kdmk2x and the coordinator's go-ahead, 2026-11-15, first for dropping exact grants and then, once the same exposure was confirmed for prefix grants, for dropping those too (two stacked pull requests on the one card); agy 1.5.9's command matching read from its binary (terminal.extractSimpleCommands, terminal.isEnvAssignmentToken, terminal.isCommandWrapper, terminal.canonicalCommandName, shared.coversCommand, commandutils.MatchesConfigAny; the raw-line matcher commandutils.MatchesConfigAnyRaw and terminal.RequiresExactMatch on the whole-line path); agy's permissions documentation
**See:** runner.md#agy-grants-are-exact-as-for-claude-code-a-deny-for-each-exact-entrys-longer-forms — f0ef544a-a531-4073-9572-af946f5475b2 — as of 2026-11-15
**Revisit when:** an agy release changes how it reads the invoked command from a line, gives `command(...)` rules a way to match a whole line or an exact form, or forbids a leading assignment or wrapper on an allowed command; a sound way to keep a prefix grant, or to tighten the `command(maity)` grant, for agy is found; tsk-zjv2xyhyggnm confines `maity` at the OS level; or a signed-in agy session is allowed and shows a granted command matching differently

Neither an exact `allow` entry `a b` (no `*`) nor a ` *` prefix entry `a b *`
is given to agy as a rule: each is left out, named by `maity-runner check`,
and runs in agy's sandbox like every unlisted command. An entry with another
`*` (`a *.py`, `npm run test:*`) is left out without a word, as before, since
a rule word is matched on its own. So agy now gets no `command(...)` allow
from a grant's command list at all: only `command(maity)`, the `read_url`
hosts, the delivered skill's `read_file` allow (added 2026-11-23, af2e96d9)
and the file and command denies stand. The same `allow` command list
reaches Claude Code unchanged, OpenCode takes it into its own rules, and
Codex does not get it (79837674-493a-43dd-8670-e8b163309bca).

**Reason:** agy does not match a `command(...)` rule the way Claude Code
matches `Bash(...)`. It reads the invoked command from the line first,
stepping over a leading environment assignment (terminal.isEnvAssignmentToken)
and a command wrapper such as env, nohup, time, nice, sudo, xargs or timeout
(terminal.isCommandWrapper), before any `command(...)` rule is compared; only
the words that remain reach the matcher (shared.coversCommand →
commandutils.MatchesConfigAny; terminal.canonicalCommandName canonicalises the
program name). The one matcher that sees the raw line,
commandutils.MatchesConfigAnyRaw, runs only on agy's whole-line path, and
terminal.RequiresExactMatch takes that path only for a NUL, a non-ASCII
control, format or space character, a parse error or a construct its walker
refuses — not for a plain leading assignment or wrapper. So no `command(...)`
rule can describe a line that carries such a prefix. This defeats both grant
forms the same way: an exact entry's earlier allow+deny pair (f0ef544a) let
the bare command run outside agy's sandbox and relied on the deny to refuse
longer forms, but a line carrying the prefix matched the bare allow with the
prefix already stepped over and no deny could refuse it; and a ` *` prefix
entry, emitted as a bare `command(a b)` allow, matches such a line with the
prefix stepped over just as directly, running the command outside the sandbox.
A `command()`-level hard refusal of every assignment or wrapper line is
therefore not provably complete — the prefix is gone before any rule is
compared, and the raw-line matcher is not on that path — so there is no sound
way at the settings level to keep either an exact or a prefix command grant
for agy. Dropping both is the only sound choice: such a command then runs
inside the sandbox, like an unlisted one. This narrows agy grants (a
command that needs to run outside agy's sandbox through the `allow` list no
longer can — arrange it another way, or run it under Claude Code;
docs/runners.md, CHANGELOG), while the `allow` list stays unchanged for the
other harnesses that apply it.

**Limit:** one command grant remains that agy cannot be given more tightly —
`command(maity)`. The runner must let the session reach the hub, so `maity`
runs outside agy's sandbox (as for every harness), and agy applies
`command(maity)` the same way it applies any command rule, reading the invoked
command past a leading assignment or wrapper; so for agy that grant is not as
tight a boundary as Claude Code's `Bash(maity *)`. No agy setting closes this,
confirmed by reading agy 1.5.9's binary: the stepping in extractSimpleCommands
is unconditional, the whole-line path (commandutils.MatchesConfigAnyRaw, gated
by terminal.RequiresExactMatch) is never taken for a plain leading assignment
or wrapper, and `--settings` has no match-mode key and refuses unknown ones.
There is likewise no sound invocation path for `maity` the runner can arrange
at the settings level (a launcher or absolute path is matched the same way,
and the attacker's environment loads into the launcher process itself before
any re-exec). So the `command(maity)` grant keeps one command reachable
outside agy's sandbox — a residual risk the runner cannot close from its own
settings. The owner has now accepted that residual risk and re-offered
antigravity (req-9spwe33neh1z, 2026-11-16; see "Antigravity is re-offered
with its residual command(maity) risk accepted" below): `antigravity` is no
longer in `config.NOT_OFFERED_YET`, so a configuration naming
`[harness.antigravity]` is accepted by `maity-runner check` and `serve`.
OS-level confinement of `maity` (the follow-up card tsk-zjv2xyhyggnm) is being
added incrementally and continues while agy runs. Stated plainly in
docs/runners.md, with no example.

**Rejected alternatives:**
- Keeping the allow+deny pair for exact entries (f0ef544a): a line with a
  leading assignment or wrapper matched the bare allow, which no deny could
  refuse, so the entry did not run exactly as granted; this is what the drop
  first replaced.
- Keeping ` *` prefix grants (as the exact-grant drop first did): a prefix
  entry is emitted as a bare `command(a b)` allow, which the same leading
  assignment or wrapper matches with the prefix stepped over, so a prefix
  grant has the same exposure as an exact one and cannot be kept soundly
  either. agy differs from Claude Code here: Claude Code's `Bash(a b *)`
  prefix-matches the literal command string, so a leading assignment keeps the
  line from matching, but agy strips the prefix first. Confirmed against agy
  1.5.9's binary.
- A `command()`-level refusal of every assignment and wrapper line: agy reads
  the command past such a prefix before any rule is compared, and the raw-line
  matcher is not on that path, so no set of `command()` denies is provably
  complete.
- A PreToolUse-style hook or a PATH shim: already rejected under f0ef544a for
  agy (no `hooks` through `--settings`; agy canonicalises command names), and
  the drop needs neither.

## agy runs in both modes: accept-edits interactive, the supervised turn reaped and bounded

**Id:** 7aa15a74-2d23-46a2-b50d-7480fb331107
**Type:** decision
**Status:** active
**Evidence:** inferred
**Verification:** uncorroborated
**Source:** the approved plan for both-mode agy (tsk-x5s8p0g93ay0), relayed 2026-11-17, with the maintainer's and lead's go on the decisions; the my22 incident (a supervised `-p` turn that spawned a background `maity wait` and never ended); agy 1.5.10's `--help`, `--mode` and `--settings` checked directly (`--mode` lists `accept-edits`, `auto`, `plan`; `agy --settings <file> agents` accepts `accept-edits` and rejects an unknown `agentMode`); the lead's ruling on pre-review A2498 of #1939, 2026-11-24
**See:** runner.md#agys-session-settings-no-command-grants-the-sign-in-denied-hosts-allowed — af2e96d9-ddfc-4415-9118-48bce30f8bf8 — as of 2026-11-24
**See:** runner.md#supervised-agy-ends-each-turns-own-process-group-agy-has-no-setting-to-stop-a-background-task-outliving-a-turn — c69eb132-ec8c-41e2-bab5-f83763d9b307 — as of 2026-11-24
**Revisit when:** a live probe shows agy's denies on `.git/config`, `.git/hooks` and `.git/maity` hold inside a writable mount (then a clone write allow can be weighed again), agy changes what `agentMode` means, or a turn that ends at its time limit is seen to leave an event no later turn handles

agy offers both modes. An interactive start sets `agentMode: accept-edits`,
the agy mode that accepts the file tools' edits without a prompt; a supervised
start keeps the empty default mode, since it runs headless. `auto` is still
refused: its reviewer model may let a command leave the sandbox (b0646ec1).
The file contract is the one af2e96d9 records, unchanged by this entry: no
`write_file` allow, the clone's `.git` as agy's sandbox mounts it, a scratch
clone for fetch and commit, and the delivered skill read through a `read_file`
allow.

A supervised turn runs in a process group of its own, which the loop ends
when the turn ends, and at most for a time limit (`TURN_TIMEOUT`, which the
spec may lower); c69eb132 records the reap. A turn that hits the limit is
ended and reaped and not run again: the loop logs that the turn hit its time
limit, counts no crash, and goes back to waiting for the next event.

**Reason:** `accept-edits` is set only interactively because a person may be
at the pane, while a supervised run has nobody to answer and needs no
auto-accept. The time limit exists for a harness that keeps running while it
reports idle or waits on a background task. A turn that long is past the
restart policy's `quick_exit`, so if the loop treated the limit like any
failed run it would back off and run the same turn again with the crash count
reset each time: the retries would have no cap and the next event would never
start. Ending the turn and waiting for the next event bounds it.

**Rejected alternatives:**
- A clone-wide `read_file`/`write_file` allow, with empty placeholders seeded
  for the `.git` files a plain clone lacks, so the clone and its `.git` would
  be agy's writable region. Rejected by the lead for main's file contract
  (af2e96d9) until a live probe shows the denies hold inside a writable
  mount; deferred as a note on the card.
- Only rewording the time-limit behaviour in the docs: it would leave the
  uncapped retry of a turn that hits the limit.

## Supervised agy ends each turn's own process group; agy has no setting to stop a background task outliving a turn

**Id:** c69eb132-ec8c-41e2-bab5-f83763d9b307
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the approved plan for both-mode agy (tsk-x5s8p0g93ay0), relayed 2026-11-17; the my22 incident ("root agent idle; waiting for 1 background task(s)": a supervised `-p` turn spawned a background `maity wait` and never ended); agy 1.5.10's `--settings` keys and `AGY_`/`ANTIGRAVITY_` environment probed directly for a background-disable switch, none found; the Claude Code adapter's `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, which has no agy equivalent
**Revisit when:** agy gains a setting or environment variable to keep a background task from outliving a turn (then set it instead), or a background task that double-forks past its process group is seen to escape the reap

agy has no `--settings` key and no environment variable to stop a background
task outliving a turn — every candidate was probed against agy 1.5.10 and
refused as unknown, and there is no `AGY_*`/`ANTIGRAVITY_*` variable for it —
unlike Claude Code's `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`. So the
supervised loop enforces it instead: an agy spec carries `reap_process_group`,
and for such a spec the loop runs each turn with `start_new_session=True`, so
the turn's harness process leads a session and process group of its own whose
id is that process's pid. The loop waits at most a bound (`TURN_TIMEOUT`, which
the spec may lower) for the harness, then ends the turn either way: when the
turn ends the loop sends SIGTERM, then after a short grace SIGKILL, to exactly
that group id, ending any background process the turn left (a stray `maity
wait`, say). A turn that hits the bound is not run again: the loop waits for
the next event (7aa15a74).

**Reason:** in my22 a supervised turn spawned a background `maity wait`; the
turn's process ended but the child kept the turn's group alive, and the run
sat "idle; waiting for 1 background task(s)" instead of ending, so the agent
stopped answering. The prompt already tells the agent not to run `maity wait`,
but the enforcement must not depend on the prompt. Two cases have to be bounded:
a harness that ends while a background task keeps its group alive, and a harness
that never ends at all (it keeps running while it reports idle or waits on the
task), which would otherwise hold the loop forever; the wait bound covers the
second so a turn always ends. Scoping to a process group the loop creates fresh
for each run is the hard safety requirement: the group id is that one run's own
leader pid, so the signal reaches only that run's descendants and never another
session's or placement's processes; the loop itself runs in the tmux pane's
separate group and is untouched. `_reap` refuses a group id of 0 or 1, which
could name a wide group, treats an empty group (ProcessLookupError) as the
normal case — most turns leave nothing behind — and treats a group left with
only zombies (already-exited, unreaped processes) as gone, so it does not wait
out the full grace on an already-dead group (in a PID namespace the leftover's
reaper can be the loop itself, where a plain "is the group still there" probe
would call a zombie alive and stall).

**Rejected alternatives:**
- Relying on the prompt alone: a background task is a correctness-and-cost
  bug when it holds the turn open; the loop must enforce it, not ask.
- Killing the loop's own (the tmux pane's) process group minus the loop:
  it would need to exclude the loop and anything the pane shares, and a
  slip would kill the pane; a fresh per-run group has no such ambiguity.
- A global sweep of the agents' user's stray processes: it could kill
  another placement's work, the one thing that must never happen.

## Antigravity is re-offered with its residual command(maity) risk accepted

**Id:** 28ac82c8-0921-4ffb-9d3e-9ebb2f10b111
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's answer on decision request req-9spwe33neh1z, 2026-11-16; the release decision to re-offer antigravity as "Step 1 (re-offer)" targeting cli 0.1.0a14, with a separate security review
**Revisit when:** tsk-zjv2xyhyggnm lands the OS-level confinement of `maity` (the residual risk can then be re-assessed and the grant possibly tightened), or the owner withdraws the accepted risk
**See:** runner.md#agy-command-grants-are-dropped-exact-and-prefix-agy-reads-the-command-past-a-leading-assignment-or-wrapper — f8a7b727-8c1f-4df9-98eb-8f9ef8879352 — as of 2026-11-16

`antigravity` is dropped from `config.NOT_OFFERED_YET` (empty now, `()`,
after opencode was offered too),
so a `runner.toml` naming `[harness.antigravity]` is accepted by
`maity-runner check` and `serve` instead of refused. agy is offered again.

Re-offering does **not** widen agy's grants: agy still gets only
`command(maity)` plus the `read_url` hosts (and, since 2026-11-23, a
`read_file` allow on the delivered skill, af2e96d9: a read of the runner's
own copy, no command), and the exact and ` *` prefix
command grants dropped in "agy command grants are dropped, exact and prefix"
(f8a7b727) stay dropped. The only grant reaching outside agy's sandbox is the
one `command(maity)` the runner cannot confine from its own settings — the
residual limit that decision recorded.

**Reason:** the owner decided agy should run now carrying that known residual
risk rather than stay held back until it is closed; security for it is built
incrementally. The OS-level confinement of `maity` continues as the follow-up
card tsk-zjv2xyhyggnm; it is no longer a precondition for offering the harness.

**Rejected alternative:** keep antigravity in `NOT_OFFERED_YET` until
tsk-zjv2xyhyggnm confines `maity` at the OS level (the earlier position, in
f8a7b727's limit). Rejected because the owner chose to accept the residual
risk and offer the harness now, building the confinement step by step, rather
than block every antigravity placement until that work lands.

## OpenCode (Grok) is offered; its command rules are not a security boundary

**Id:** a94f2e01-c227-4d4f-baeb-d88c5f0d3c86
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the owner's acceptance on decision request req-kezp8rppfhn5 ("ship now, harden next"), 2026-11-17, after an independent review found opencode's command rules do not bound what an agent can run; the original offer decision req-g4d2cskx6zxv and the 2026-11-15 spike (opencode 5/5 green, the limit run passed, Grok reviews ran); maintainer order tsk-sn90s6wzp9s7; #1963 review round 3 then made `runner check` refuse opencode under `require_sandbox`, like claude-code and antigravity
**Revisit when:** the OS-level sandbox for opencode (tsk-nynpvag9zvhh) lands, so the harness runs confined, or the owner withdraws the accepted risk

`opencode` is dropped from `config.NOT_OFFERED_YET`, which is now empty
(`()`), so a `runner.toml` naming `[harness.opencode]` is accepted by
`maity-runner check` and `serve` instead of refused as "not offered yet".
opencode is offered running Grok.

opencode has no OS sandbox the runner switches on (`sandbox: off`), so the
command and permission rules the runner writes for it are model-steering
configuration, **not a security boundary**. An opencode agent must be treated
as able to run any command as the agents' OS user — whatever that user can
read, write or reach. The mitigation is operational, not in the settings: run
opencode's agents as a **separate OS user**, isolated from the runner and from
the other harnesses, so the blast radius is that user's own files. This is
stated plainly in docs/runners.md and the CLI README, without any bypass
detail. `maity-runner check` also surfaces the residual risk, on both
backends: the local one through `_check_harness`, each ssh host through
`_check_host`. It keeps the `ok harness opencode` line and adds a
`harness opencode: no OS sandbox` one whenever the opencode check reaches it
— a missing binary or a failed `--version` errors out before it, so it is
not literally unconditional. Because every opencode placement is unsandboxed,
that line is an **error** under `require_sandbox = true` (the start is
refused, the way claude-code and antigravity call
`capabilities.sandbox_refused` when their sandbox is off) and a **warning**
without it. Unlike agy's `sandbox reported off`, this is not a diagnostic the
runner might later clear but a permanent property (opencode never has a
runner-switched OS sandbox to report). Under `layout = "single"`, where the
agents' user is the runner's own, the line spells out the concrete reach —
any command as the runner's own user, including reading the runner's state,
the other clones and logins; an ssh host has no local layout, so it takes the
generic wording (an agent can run any command as the agents' user).

**Reason:** the owner decided (req-kezp8rppfhn5, "ship now, harden next") that
opencode should run now carrying this known residual risk rather than stay
held back. It was first offered under req-g4d2cskx6zxv on a 2026-11-15 spike's
evidence (opencode green 5/5, the limit run passed, Grok reviews ran); an
independent review then showed the command rules do not bound what an agent
can run, and the owner accepted that and re-stated the risk generically. The
planned hardening is an OS-level sandbox for opencode, for example bubblewrap
(tsk-nynpvag9zvhh), which would make the harness runs confined.

**Rejected alternative:** keep opencode in `NOT_OFFERED_YET` until
tsk-nynpvag9zvhh gives it an OS sandbox, so its rules would be backed by a
real boundary. Rejected because the owner chose to accept the residual risk
and offer the harness now, with the separate-OS-user mitigation, rather than
block every opencode placement until that work lands.

## OpenCode placements disable automatic snapshots

**Id:** 2c9195fa-ddc0-485e-b083-754bc0db14f0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Verification:** uncorroborated
**Source:** card tsk-27rm0ay2ntnx, operator journal diagnosis and the OpenCode 2.3.0 and 2.4.0 snapshot and Git source
**Revisit when:** OpenCode isolates snapshot initialization from a placement's pinned Git common directory

The runner sets `snapshot: false` for interactive and supervised OpenCode
placements. Five stopped placements had `core.worktree` in their local
configuration. OpenCode's snapshot capture initializes a separate Git store
with the placement's working tree and inherits the runner's pinned
`GIT_COMMON_DIR`. Git initialization can therefore write the working-tree
setting into the placement's common configuration. The journal establishes
the refused key; the writer is inferred from the source.

Disabling automatic snapshot capture gives up OpenCode's snapshot-based
undo for placement changes. Clearing `core.worktree` automatically would
edit a clone an agent wrote and hide the evidence when its value points
somewhere unexpected. Operators can correct the confirmed self-reference
in a stopped clone. The runner continues to refuse the key.

## The opencode adapter fails closed on the model

**Id:** 7c23704d-d02f-4cbf-80ca-494119f8fa5c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-kf2kp09d6qew after the first live opencode test found a model-less placement running opencode's own free default (provider `opencode`, `hy4-flash-free`) instead of the configured `xai/grok-4.7`; card tsk-daa6e0gfncg0 and ops' note nte-22jpstv7c7x5 on tsk-kf2kp09d6qew (OpenCode 2.3.0 on the maintainer's machine, 2026-11-19: the TUI has no `--model`, `opencode run` and `opencode mini` take `--model/-m`), and the lead's order for the fix (message 173278), 2026-11-20; ops' live check on a real OpenCode 2.3.0, note nte-mmnz3mk1247c on tsk-daa6e0gfncg0, 2026-11-20 (the TUI read the `OPENCODE_CONFIG` model only with `--standalone`; `opencode run` has no `--dir`)
**See:** runner.md#opencode-grok-is-offered-its-command-rules-are-not-a-security-boundary — a94f2e01-c227-4d4f-baeb-d88c5f0d3c86 — as of 2026-11-18
**Revisit when:** opencode stops reading the top-level `model` of the `OPENCODE_CONFIG` file, routes a placement's model somewhere else, or a provider other than the configured one becomes acceptable

`_opencode` takes the effective model from the placement, or the harness
`default_model` when the placement names none. A model that is empty or not
among the harness `models` refuses the start (`NotYet`, surfaced as
`harness_refused`) instead of launching, before the placement's
`opencode.json` is written. The model is that file's top-level `model` in
both modes, and `opencode run` (supervised) gets it as `--model` as well.

2026-11-20 (tsk-daa6e0gfncg0): the interactive TUI no longer gets
`--model`. Until then both modes passed `--model`; OpenCode 2.3's TUI (no
subcommand) has no such flag, prints its help and exits on it, so after the
fail-closed fix made `--model` unconditional every interactive opencode
placement crash-looped. The TUI now reads the model from the placement's own
`opencode.json` (`OPENCODE_CONFIG`, with the project's configuration switched
off, so nothing in the repository overrides it); the check above still runs
first for both modes, so a missing or unknown model refuses the start as
before. `maity-runner check` reads `opencode --help` and `opencode run --help`
for the flags each configured mode's start passes
(`capabilities.OPENCODE_FLAGS`) and reports a missing one as an error, so the
next such change in opencode shows before a start. Rejected: keep `--model`
and pin an older opencode that still takes it on the root command (the
operator would have to hold back opencode on every host, and the runner
would break again on the first upgrade); start the TUI as `opencode mini …
--model` (ops' other option, not tried: it changes which command the
interactive placements start, which nobody has run as a placement, and the
lead ordered the configuration).

Ops' live check on OpenCode 2.3.0 (nte-mmnz3mk1247c, same day) changed two
points. First, the TUI starts with `--standalone`. Without it, 2.3's TUI
attaches to a shared per-user background service (`opencode serve
--service`) with its own configuration, so the session's `OPENCODE_CONFIG`
and `OPENCODE_DISABLE_PROJECT_CONFIG` never reach it: ops saw opencode's own
hosted model despite the config's `model`, and Grok with `--standalone`.
This is a confinement point, not only the model: every opencode placement
of that OS user would share one service, so neither the per-placement
permission rules nor the switch that keeps the repository's own
`opencode.json` and `.opencode/` out would apply. Second, `opencode run`
has no `--dir` (`Unrecognized flag: --dir`), so the supervised start drops
it and runs in the clone as its working directory, which the session
already starts in (the workspace `path`; opencode has no workspace folder)
and the loop's runs inherit; `--continue` then continues that directory's
conversation. The probe's flags follow: `--standalone` and `--prompt` for
the TUI, `--model` and `--continue` for `run`.

**Reason:** a provider-`opencode` model is opencode-hosted (the command-rules
constraint above), so running one sends the clone's conversation — the
repository's content — to opencode's servers rather than to the configured
provider (the operator's xAI access). With no `--model`, opencode picks its
own free default, a provider-`opencode` model, so a model-less placement
leaked data silently. The effective model must therefore be one the operator
configured, and `default_model` (validated to be one of `models`) is the
fallback when a placement names none. Fail closed because the leak is silent:
a wrong model still runs and still answers, so a warning-and-continue would
let the data leave before anyone read the warning.

**Rejected alternative:** fall back to `default_model` but let an unknown or
missing model through with a warning (what opencode does on its own, minus the
log). Rejected because the harm — repository content reaching opencode's
servers — happens on the start itself, not later, so only refusing the start
prevents it.

## A placement's effort goes into Codex's own config.toml, and an effort no longer offered refuses the start

**Id:** 16f71263-bf51-4fed-9472-e5a5dd40efb7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** contract request req-bq4vg5f0jcvd (adopted 2026-11-21) and its accepted correction of the same day, card tsk-0fr0xzy2ce95; reviews A1994, A1996 and A1997 of #2090 and card tsk-3jzeck5m208a for the whole-value checks
**See:** runner.md#the-opencode-adapter-fails-closed-on-the-model — 7c23704d-d02f-4cbf-80ca-494119f8fa5c — as of 2026-11-21
**Revisit when:** Codex or agy change how they take a reasoning effort, or Claude Code or opencode get one the runner maps

A placement names its reasoning effort (`effort`, docs/api.md §15.5) from the
`efforts` the operator configures per harness. Codex gets it as
`model_reasoning_effort` in the placement's own `config.toml` under
CODEX_HOME; agy gets `--effort` in the base of every command. A start whose
effort the harness no longer offers fails with `harness_refused`,
`effort_unsupported`. `efforts` is advertised only when configured, and the
configuration check refuses it on a harness whose launch passes none.

**Reason:** the owner asked for a specific level for the reviewers; running
another one without a word is the wrong failure, as with the opencode model
above. Codex's resume (`exec … resume --last`) reads the same home as the
first start, so a key in that file holds both alike, where a flag would have
to be repeated on every command line. The hub's hello is strict about harness
entries, so a key sent by a runner with nothing configured would make every
older hub refuse the runner; leaving it out keeps such a runner working
against any hub, as `tools` does. The adopted contract first said an older
hub ignores the key; reading the hub showed `HarnessOffer` is strict, and the
correction (only when configured, optional with default `[]` on the hub, the
hub upgraded first) was accepted. A test pins the hello of a runner without
efforts to exactly the old keys.

Every runner-side check that mirrors a hub shape matches the whole value
(`fullmatch`, or `\A…\Z`) and keeps the hub's count bounds, and an empty CLI
option value is a usage error before any session or request. Reason: a value
the runner's check takes but the hub refuses does not fail one placement, it
stops the whole runner, since a hello the hub answers with 400 makes `serve`
exit 78; a `^…$` pattern with `re.match` also takes a value ending in a
newline. Found on this change (reviews A1994, A1996, A1997 of #2090) and
applied to the other runner patterns in tsk-3jzeck5m208a.

**Rejected alternatives:**
- Leaving such values for the hub to refuse: the refusal comes as a whole
  hello rejected, which stops the runner, not as a message about one field.
- `-c model_reasoning_effort=…` on the Codex command line: works, but first
  start and resume could drift apart.
- Starting on the harness's default when the effort is gone, with a warning:
  the placement would silently run a level nobody asked for.
- A hub-side list of allowed values: the values differ per harness and
  version (Codex has `ultra`, agy does not), so they come from the runner.
- Mapping Claude Code and opencode now: not verified when the change was
  made; adding them later is a runner-only change.

## A fail-closed listing decides with stat, not pathlib's predicates; Python stays uncapped

**Id:** 52b35dea-cf66-4fc9-9574-417dca42ef5e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-0tje3vzzedtx (the tester's finding on Python 3.15.2, confirmed on 3.14) and the lead's go on the plan, 2026-11-21
**Revisit when:** a listing that guards a deny is added to the runner, or pathlib's or `os.stat`'s error handling changes again

`private.other_credentials` and `other_scratches` decide on their
direct side with `asuser.present` (`os.stat`/`os.lstat`), and so does
`AsUser.exists` on the runner's own side. Only ENOENT, ENOTDIR and
ELOOP count as nothing there; every other error raises, which refuses
the start or names a file as one that cannot be checked. That is what
pathlib's predicates did for every caller up to 3.13.

Audit of the runner's direct-side checks (main 1ab5dfa7; the
pull request's body predates the last two rows):
- guarding a deny or a refusal, now by stat: the two listings above;
  `capabilities._present`, the Claude Code settings files behind the
  hook and socket checks; supervisor's existing-directory gate in front
  of `workspace.owned`; `workspace.prepare`'s existing-clone branch;
- every other `AsUser.exists` caller (adapters, commands, operate,
  supervisor's start checks, tmux, workspace) gets the 3.13 meaning
  back through the same method; `check`'s host warnings of
  tsk-2k0jcaxfd0ja (an `agent_path` entry, the gh login, a granted
  program) go through `AsUser.exists` and `capabilities.which` as the
  agents' user too. A path that cannot be looked at is said as not
  checked (the gh login, an `agent_path` entry), never as missing, a
  granted program whose look fails is not mentioned, and without working
  sudo to the agents' user none of the three is looked at (reviews A2159,
  A2160, A2167 and A2168 of #2125);
- left on pathlib, since a quiet False only does less: `operate.py`'s
  gc walk of `.scratch`, `skills.py` over the runner's own cache,
  `asuser.link`, the runner's own state_dir checks, and the
  `/proc/self/fd` feature probe in `scratchop.py`. CI runs the CLI on 3.11,
3.13, 3.14 and 3.15 on Linux; Windows stays on 3.11 and 3.13, since
what changed is POSIX search permission and each Windows leg costs every
CLI pull request about 15 minutes. `requires-python` stays `>=3.11`.

**Reason:** from Python 3.14 pathlib's predicates answer False for a
path below a directory that cannot be searched instead of raising, so
the listing silently skipped what it could not see. The sandbox then
started without the deny for it. A listing behind a deny must not let
the interpreter decide what an error means. The three errnos are the
ones pathlib read as absence up to 3.13. ELOOP stays among them,
because a test pins the direct side to an empty list for a loop of
links.

**Rejected alternatives:**
- Capping `requires-python` below 3.14, which the card offered: runners
  already run 3.14, and a cap only hides the next change of this kind
  instead of making the listing correct.
- Keeping pathlib and checking the Python version: it still leaves the
  meaning of an error to the library, and breaks again on the next change.

## The configuration refuses unknown keys and documents every default; the CLI needs Python 3.11

**Id:** 4bc67bf6-75e1-4fbf-b665-4f9bd04cf908
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision on the runner design's question 7, relayed 2026-10-22; runner design v2 §5.1; the coordinator's binding answers on the runner configuration, 2026-10-22
**See:** https://github.com/oliver-zehentleitner/maity — 22a7d470-4458-493b-8df6-08176d4abb13 — as of 2026-10-22
**Revisit when:** the dashboard's pairing panel generates keys `check` does not know

`maity-runner` reads a TOML file (`~/.config/maity-runner/runner.toml`,
`--config` or `MAITY_RUNNER_CONFIG`) with the standard library's
`tomllib`. Only `hub.url`, `limits.projects`, `limits.repositories` and
one `[harness.<id>]` are required. Every other key has a default, and
`maity-runner check --explain` prints them all. Unknown keys are refused
with their full dotted name. The whole CLI, agent commands included,
needs Python 3.11 or newer.

**Reason:** the dashboard writes a starter file trimmed to the required
keys, so the defaults have to be the documented ones and nothing else. A
typo that silently fell back to a default would widen or narrow what a
runner may do without anyone noticing, which is the same reason the API
refuses unknown fields. The maintainer chose one floor for the whole CLI
over a gate for the runner alone. One version line for agents and
operators to read, and no code path that exists only to refuse, outweigh
supporting hosts that only have 3.10.

**Rejected alternatives:**
- Gating `tomllib` to the runner while agent commands kept 3.10 (the
  first version): two floors in one package, and a refusal path to test.
- A vendored TOML parser or JSON configuration: a third-party parser
  breaks the stdlib-only rule, and JSON gives operators no comments in a
  file they edit by hand.
- Ignoring unknown keys with a warning: a warning on a service's start is
  easily missed, and the key decides what agents may touch.

## The agents' OS user is the operator's choice

**Id:** c666ae71-f252-4973-aa28-f13222254713
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision on the runner design's question 1, relayed 2026-10-22
**Revisit when:** a deployment needs agents isolated from each other by default, or the `agent_user` layout proves too hard to set up for most operators

Both layouts stay supported. With `single`, agents run as the runner's
user, which may be the operator's own account in a terminal. With
`agent_user`, agents run as a separate OS user through sudo. Neither is
required, and the runner advertises which one it uses
(`targets[].isolation`).

**Reason:** running agents as one's own user in a terminal is a
legitimate way to work: it is how a single developer starts, and the
harness's own sandbox and allowlists still apply. A separate user is the
stronger boundary (see the constraint on allowlists in this file) for
operators who want it, at the cost of sudo rules and a second account.
Making it mandatory would block the simple case without making the
shared case safer than an operator would choose anyway.

**Rejected alternative:** `agent_user` as the only layout. It is the
safer default on paper, but it puts sudo configuration in front of a
first run.

## For now the runner offers Claude Code, Codex, Antigravity and OpenCode

**Id:** 62bcf506-caed-470c-a094-9bea4217b440
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision on the runner design's question 4, relayed 2026-10-22; the offer of opencode on req-g4d2cskx6zxv, 2026-11-17
**Revisit when:** the maintainer decides on the harnesses without a command allowlist when the runner goes into use
**See:** runner.md#opencode-grok-is-offered-its-command-rules-are-not-a-security-boundary — a94f2e01-c227-4d4f-baeb-d88c5f0d3c86 — as of 2026-11-17

A configuration may name `claude-code`, `codex`, `antigravity`,
`opencode` and `stub` (`antigravity` was held back here on 2026-10-22 and
re-offered later, req-9spwe33neh1z; `opencode` likewise, offered later,
req-g4d2cskx6zxv). `pi`, `hermes`, `kimi`, `cline` and `omp` stay refused
because they have no command allowlist (design §6.3).

**Reason:** the maintainer wants to discuss the rest once the runner is
in use, with real runs behind the discussion. The opencode adapter stayed
in the code while held back so that offering it cost a line, not a slice;
a 2026-11-15 spike supplied the real runs behind the decision.

**Rejected alternative:** offering every built adapter at once (back when
opencode's project-configuration switch and `instructions` path were still
unverified, design §6.1): each harness is offered on its own evidence
instead, opencode once the spike verified it.

## Model access is the operator's to arrange

**Id:** 889e6702-afb6-429c-8e89-b5d7a1561992
**Type:** decision
**Status:** superseded
**Superseded by:** 5f6c87ce-132d-4f7e-921d-d74741f369fe
**Evidence:** confirmed
**Source:** maintainer decision on the runner design's question 2, relayed 2026-10-22
**Revisit when:** the hub is asked to hand out or meter model access, or operators want per-agent spend visible in the dashboard

How agents pay for their model is up to the operator: a subscription
login or API keys, one shared by all agents or one per agent. Maity
prescribes nothing. The runner passes on what the operator configured
(the agents' user's own harness login, a harness `env_file`, Codex's
linked `auth.json`), and nothing about it reaches the hub.

**Reason:** the operator already holds the accounts and knows their
terms. A hub-side model credential would make the hub a store of the most
valuable secret in the setup, and it would add a billing concept the
project does not need.

**Rejected alternative:** model keys managed by the hub and handed to
runners per placement: a secret store in the hub, and a second place for
a key to leak from.

## Model access stays the operator's; a run's usage counts are to reach the hub (not built yet)

**Id:** 5f6c87ce-132d-4f7e-921d-d74741f369fe
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's card tsk-m6sq1g0xwwn5 (tokens and cost per card, per instance and per agent) and his answers of 2026-11-11 (req-6f69nz9gdqq8, req-dqe2vaa5wkkg, req-272525w91jvf); contract `docs/api.md` §15.15
**Revisit when:** the hub is asked to price usage, hand out model access or bill; or interactive placements are to report usage
**See:** runner.md#model-access-is-the-operators-to-arrange — 889e6702-afb6-429c-8e89-b5d7a1561992 — as of 2026-11-11

How agents pay for their model is still up to the operator, and nothing
about model **access** reaches the hub: no key, no account, no login
method. Decided (`docs/api.md` §15.15), not built yet: a supervised
run's usage **counts** (input, output and prompt-cache tokens, and the
cost figure the harness computed itself) are to be sent by the runner
when a run's work ends and before it reports the run's end (a later
record is lost); nothing about usage reaches the hub yet. The model name, the
prompts, replies, tool calls and the provider's request ids never leave
the runner. Interactive placements report nothing for now: the runner
reads no stream from them, and the harness's session log is a format it
does not promise to keep.

**Reason:** the maintainer wants to see what a card, an instance and an
agent cost. The supervised loop already reads the harness's output for
the watchdog (§15.14), so the counts come almost for free there, and
counts carry none of the secret the earlier decision kept out of the hub.
The maintainer chose not to send the model name, so the usage records
hold no provider's model names. The hub holds model names elsewhere,
and this does not change them: a placement's `model` and the runner's
advertised capabilities (`docs/api.md` §15.5, §15.3) and a session's
`model` (§5).

**Rejected alternatives:**
- Interactive placements from the start, from the harness's session
  log: the format can change with any harness release, and a wrong read
  would show wrong numbers.
- The model name per run: it would help compare costs but puts a
  provider's model names into the hub's data.

## Default session modes: Claude Code attachable, Codex woken by events

**Id:** 46741392-ca22-48e6-9417-d509c67d31a8
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** maintainer decision on the runner design's question 5, relayed 2026-10-22; runner design v2 §6.2
**Revisit when:** a harness's interactive mode stops waking on a background `maity wait`, or a supervised run costs model calls while idle

A placement that names no mode gets the harness's advertised
`default_mode`. In the shipped configuration examples that is
`interactive` for Claude Code locally and over ssh (a tmux session a
human can attach to) and `supervised` for Codex (headless runs woken by
events) where the example names no `modes` (`docs/runners.md`); the lab
example in `docs/runners-lab.md` lists `interactive` first, so Codex
defaults to `interactive` there. The mode can be chosen per start.

**Reason:** Claude Code wakes on a background `maity wait`, so an
attachable session costs nothing while idle and lets a human answer in
the session. Codex has no such wake-up in its interactive UI, and
`codex exec` ends and closes its terminals when its turn ends. The
supervised loop starts it again on the next event.

**Rejected alternative:** one default mode for every harness: it fits
only one of them.

## `stop-all` refuses while the service runs; `gc` never holds an agent's credential

**Id:** ad84669c-8da9-4e2a-8598-342d797d6454
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design v2 §7.5 and §10.1; implementation of runner slice R6b, 2026-10-22
**Revisit when:** the runner gains a local control channel the service listens on, or the hub reports revocation to runners directly

`maity-runner stop-all` takes the service's lock first and refuses
while `serve` holds it. `maity-runner gc --revoked` asks whether a
workspace's credential is revoked by running that clone's own `maity`
(`python -I -m maity api GET /me` with the clone's state directory). It
asks the hub which placements are active and keeps every clone one of
them names. git runs in a clone only when `.git` holds nothing but a
plain clone's top-level entries, each a file or a directory as git
makes it (so no `commondir`, `config.worktree`, submodules or object
alternates, nothing in `info/` but `exclude` and `refs` (an empty
`config.worktree`, `config.lock` or alternates file, and empty
`glab-cli`, `modules`, `remotes`, `worktrees` and `NOTES_MERGE_WORKTREE` directories that Claude
Code's sandbox leaves, pass as placeholders), and no symlink anywhere,
since git follows them past every check) and `.git/config`, at most
64 KiB, holds nothing but a plain clone's keys (core basics, origin, branch tracking,
user name and email). git runs with `GIT_DIR` and `GIT_WORK_TREE` pinned
to the clone, without the operator's `GIT_*` environment or git
configuration. Otherwise, and whenever git
fails, the clone is listed as not inspected and is never removed.

**Reason:** a running service compares sessions with the hub's desired
state every five seconds. It would start every agent `stop-all` just
ended, and the operator would see the emergency stop fail. Refusing with
the reason is clearer than racing the service. The runner never holds an
agent's credential (§15.9). Letting the agent-side CLI make the call keeps
that true, and `-I` with a cwd outside the clone keeps the clone's code
out of the process. `gc` is the one place the runner reads an agent's
git state, so it does so with everything git could run switched off.

A first version ran git with `-c` overrides for hooks, fsmonitor and
pagers and called that defused. A review showed filter drivers (through
`.git/info/attributes`) and `gpg.program` (through `log.showSignature`)
still ran the agent's code as the operator. Overrides can only switch off
what they name, and git keeps adding ways to run programs, so the rule
now reads only configuration it knows to be inert. A second review found
the same gap one level up: `.git/commondir` sends git to another
directory's configuration and attributes. Checking `.git/config` alone
was again an enumeration, of the files git reads, so `.git` itself is
now held to a plain clone's entries as well.

**Rejected alternatives:**
- `stop-all` telling the service to stop its agents: there is no control
  channel, and an emergency path should not depend on the process it
  works around.
- Overriding every dangerous git setting with `-c`: an enumeration of
  what git can run, which is how the first version missed two.
- Pinning `GIT_COMMON_DIR` alone instead of checking `.git`'s entries:
  it closes `commondir` but not the next file git learns to read; it is
  kept as a second line, not as the rule.
- Reading the credential in the runner to ask the hub: a second holder
  of every agent's credential.

## A placement for a harness this runner does not run is refused with a reason

**Id:** 5d71ccda-d931-460f-aa82-1438221cf2c9
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner code on `main` after the R5 adapters (#123, #125) and the offered-harness decision 62bcf506, read 2026-10-22; the coordinator's re-check of 5ed066bf, 2026-10-22; updated 2026-11-17 when opencode was offered (req-g4d2cskx6zxv), dropping the aside that the configuration refuses it
**See:** runner.md — 62bcf506-caed-470c-a094-9bea4217b440 — as of 2026-10-22
**Revisit when:** the configuration accepts a harness without an adapter in this version, or a contract code for "not in this version" is added to §15.7

A placement whose harness is not in this runner's configuration is
reported as `failed`/`harness_refused`; a mode or model the configuration
does not list is `harness_refused` with `mode_unsupported` or
`model_unsupported`.
Every harness the configuration accepts has an adapter, so the earlier
"logged, not reported" case for a harness without one cannot arise; the
supervisor keeps that check only as a guard. A start that fails in tmux
counts as a quick exit and ends in `exited`, and in `crash_loop` after
the cap, with the cause in the log.

**Reason:** `harness_refused` means "not allowed by the runner's
configuration" (§15.7), and that is now exactly the case. The human sees
the real cause and can pick another runner or tool, instead of a
placement that waits for something this runner will never do.

**Rejected alternative:** keeping such a placement pending without a
report, as while the adapters were missing: it would wait forever on a
runner that refuses the harness by configuration.

## Sandboxed agents: git redirects are pinned, other clones and secrets unreadable

**Id:** ea36c196-f8e6-43ae-bc47-49c8d5379a65
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the coordinator's post-merge re-verification of #125 and #147 (both holes reproduced) and approval of the plan, 2026-10-22; the independent review of #184 (the submodule route, opencode's pattern-keyed search permissions), 2026-10-22; verified on the runner VM with codex-cli 0.156.1 and git 2.47.3 (`codex sandbox`, no model run); Claude Code 2.1.308's settings strings for `allowRead`; Claude Code 2.1.318 with git 2.47.3 on the maintainer's laptop, 2026-11-04 (a call with a command, a variable or a PATH in front of `maity`, no hub; and the harness's own start-up warning that it does not check `Write(…)` deny rules); the coordinator's approval of the adapter hardening plan, refusal of prefixed grant rules included, 2026-11-04; the first sandboxed placements on a runner, whose `git fetch` failed on a read-only `.git/FETCH_HEAD`, and the lead's card for the narrower list, 2026-11-10; Claude Code 2.1.321 with bubblewrap, 2026-11-10 (`claude -p` in a scratch clone of a local bare repository with the runner's settings shape, the model running only `touch`, `git fetch`, `git commit` and `cat` probes, no hub): with the blanket deny, `fetch` and `commit` failed on a read-only `.git`; with the list below both worked, and every listed path and `.git/maity` stayed refused; a reviewer's reproduction of a `commondir` written from inside the sandbox, and the maintainer's choice of option (c), the start check with its detail code, req-2adhtsb3ct75, 2026-11-10; the maintainer's choice of the docs over a start refusal of a rebase or sequencer state, with a section on the runner page, req-ynqaa1dkt1pe, 2026-11-10
**See:** runner.md — c2acd907-0f26-4850-8272-063390f1d6a7 — as of 2026-10-22
**Revisit when:** Claude Code's `allowRead` precedence over a more specific `denyRead` is verified, a harness runs git in the clone with an environment the runner does not set, git learns another file in `.git` that redirects where it reads configuration or runs a program, Claude Code stops turning `Edit(…)` denies into sandbox write denies, or a harness version other than the one in `capabilities.CHECKED` is in use

Every agent session gets `GIT_COMMON_DIR=<clone>/.git` in the
environment the runner gives the harness, and through `GIT_CONFIG_COUNT`
`core.fsmonitor=false` and `diff.ignoreSubmodules=all`. The session's
git then ignores a `.git/commondir` the agent wrote from inside its
sandbox, and does not
run a program from a nested repository the agent registered as a
submodule (whose configuration the pin does not reach). That covers the
harness's own git calls, which run outside the sandbox, and any other git
started from the session. `maity`'s own git carries the same settings on
its command line whatever its environment, because for Claude Code
`maity` runs outside the sandbox. Codex's profile reads nothing under
the workspaces root but its own clone, nothing in the runner's state and
configuration, and none of a list of logins and keys in the agents'
home. Claude Code's sandbox gets the same read denies except the
workspaces root, plus the credential of every other clone that exists
when the agent starts. A clone made later stays readable to it until its
next start. (Claude Code's read rules under the workspaces root are
superseded by 8f55709d-f486-45e1-baa6-bc19facf37dc, tsk-667qbcp9ea4e:
its sandbox hides the root as well and opens its own clone and scratch
again; the entries by name stay beside it.) Codex keeps the clone's own
credential readable, because its `maity` runs inside its sandbox. Claude
Code's sandbox denies its commands the clone's own `.git/maity`, since
its `maity` runs outside it. The forge login stays readable, because pushing
needs it. (For a sandboxed Claude Code placement of a public GitHub repository,
superseded by b791cf1a-2c28-484e-9553-ddf042a1c7be: push goes through the runner, pinned
to the project repository, and gh's login directory is hidden there; a macOS Keychain login is not covered. For a sandboxed Claude Code placement of a GitLab repository, superseded by the same entry as well: no push there needs gh's login, and its directory is hidden, public or not.) opencode's `grep` and `glob` are off, since they cannot be
scoped to a path. maity and the runner
run git only through `proc.GIT`, a clone into a missing directory, and
`gc`'s pinned read; a test pins that.

The pin covers the session's git and maity's own, not a person's plain
`git` in the clone later: that git follows a `commondir` or `worktrees/`
the agent wrote, and neither can be denied (below). So the runner reads
every existing clone at its start the way `gc` does, before the join and
the harness. A clone whose `.git` is not a plain clone's (a `commondir`,
`worktrees/`, a `config.worktree` with content, a configuration key a
plain clone has not) is not started: it is reported `failed`,
`workspace_in_use` with `not_a_plain_clone` (§15.7), the finding goes to
the runner's log, and the runner deletes nothing in it and does not try
again. The sandbox's empty placeholders pass. A person runs git in a
runner's clone only through `maity` or after the clone passed the
runner's check with no session since (the check of a start that then
stopped; `gc --revoked` checks only a clone whose credential is revoked
and that no placement uses), and then only git that reads; in a clone
the check refused, no git at all. Only reading, because the check does
not look inside `rebase-merge/`,
`rebase-apply/` or `sequencer/`, which the agent may write, so a
`rebase --continue` or `--skip` would run an `exec` line planted
there. A session that runs on after the
check can plant again, so the check covers the clone as it was then;
otherwise the work is read from the pushed branch. A person works in a
clone of their own; the runner page (`docs/runners.md`, "Working in an
agent's clone") says so for operators.

A repository's grant may only add plain commands, a grammar rather
than a list of bad spellings: a program name or path, then arguments of
plain characters (the CLI README names them), `*` only in an argument.
The program is never `env` or `maity`, under any path, case or Windows
extension, and no part of an argument (between `/`, `:`, `=` and the
other separators) is `maity`. Assignments, quotes, variables, escapes,
shell operators and a `:` in the program (Claude Code's `prog:*` form)
are refused when the configuration is read, and an adapter skips such a
rule as well.
`maity` stays the runner's own rule. Claude Code's `.git` write denies
are `Edit(…)` rules, which cover its file-editing tools; it does not
check a `Write(…)` deny rule. They name what redirects git's
configuration, hooks and object sources: `config`,
`config.worktree`, `hooks/`, `info/` and `objects/info/alternates`, the
same paths as sandbox write denies, plus `.git/maity`. The rest of `.git`
stays writable, because Claude Code's sandbox turns an `Edit(…)` deny
into a write deny for every command, and commit, fetch and push need
refs, the index, objects, logs and `FETCH_HEAD` between them (a commit
writes the index, a fetch `FETCH_HEAD`, both refs, objects and logs). A call with something in front of
`maity` is held by the runner's hook (63492c65), not by how Claude
Code's sandbox exclusion matches it (corrected in S200, 2fa61a18); the
Claude Code version last checked is `capabilities.CHECKED`, and with
another version the runner still
starts the agent, and `runner check` and the supervisor log say that it
was not checked for it.

**Reason:** git creates lock files, `ORIG_HEAD` and `COMMIT_EDITMSG` in
`.git`, so the directory has to stay writable, and an agent that can
write there can write `commondir`. Read-only `config` and `hooks` meant
nothing once git read them from elsewhere. The variable is part of the
harness process's environment, which a sandboxed command cannot change.
An agent that unsets it for its own git runs the planted program as
itself, inside its own sandbox, which it could do anyway. Without read
denies, one agent read another's credential (another identity on the
hub), the operator's ssh keys and the model login, and could send them
to an allowed host. For Claude Code the workspaces root is left
readable: re-opening the clone inside it with `allowRead` may re-open
the clone's credential as well, and that order could not be checked
without a model run. Denying each other clone's credential by name at
the start avoids the question, at the cost of clones made later.
(Superseded for Claude Code by 8f55709d-f486-45e1-baa6-bc19facf37dc: the
root is hidden, the own state directory's deny is written last, and a
live probe checks that order.) The
home list is a list: the README says that any other secret in the
agents' home stays readable.
A grant rule is matched as written, so one with a prefix would be
allowed outside the rules the runner checked; refusing it in the
configuration says so to the operator before an agent starts. The
version check is a warning that does not block the start, as the
hardening task asked: what was checked is the harness's behaviour with
one version, not a contract.

**Rejected alternatives:**
- Denying `Edit(…)` on all of `.git`: the sandbox made the whole
  directory read-only for every command, so no agent could fetch, commit
  or push (the first sandboxed placements, 2026-11-10).
- `commondir` in the list: for a file that does not exist, the sandbox
  leaves something git cannot read, and every git call in the session
  failed on it. `GIT_COMMON_DIR` makes the session's and maity's git
  ignore it, and the start check keeps the runner from starting in a
  clone that has one.
- A read-only `.git` with write access to `objects`, `refs` and the
  index only: git creates its lock files and `ORIG_HEAD` in `.git`
  itself, so commits fail.
- Denying writes to each redirecting file (`commondir`,
  `config.worktree`, `info/attributes`) as the boundary: files that do
  not exist yet cannot be bound read-only reliably, and it is the
  enumeration the gc fix already moved away from. The list above is a
  second layer over the `GIT_COMMON_DIR` pin and clonecheck, not instead
  of them.
- Relying on the pin alone for a clone a session ran in: a person's plain
  `git` there has no pin and would follow the plant. Checking at the
  start costs one read of `.git` per start, the read `gc` already does.
- Refusing a rebase or sequencer state (`rebase-merge/`, `rebase-apply/`,
  `sequencer/`) at the start: an agent's own interrupted rebase would
  then keep its placement from restarting. Only git that continues such
  a state runs what it holds, and the docs tell a person not to. The
  maintainer chose the docs over the refusal (req-ynqaa1dkt1pe).
- Removing a planted `commondir` or `worktrees/` at the start: the runner
  deletes nothing in an agent's clone, so what was planted stays there
  for someone to look at.
- Hiding the whole home from Codex: the agent's `maity`, `git` and
  toolchains are often installed there.
- `--ignore-submodules=all` on `maity`'s own `git status`: it also hides
  a newly staged submodule, so `report` would miss a change. The
  configuration setting keeps git out of the submodule and still shows
  the staged gitlink.
- Refusing a list of bad spellings (`NAME=` and `env` in front, `maity`
  after an operator): `NAME+=`, `/usr/bin/env`, a quoted `maity`,
  `maity:*` and `maity.exe` still passed, found in review. A grammar
  refuses what it does not name.
- Only a warning for a grant rule with something in front or naming
  `maity`, keeping the rule: the harness would still allow it as
  written, and a configuration the runner accepted today then means
  more than the runner checked. Refusing it changes what a valid
  configuration is, and says so by name when `check` or `serve` reads
  it.
- Keeping the `Write(…)` deny next to `Edit(…)`: Claude Code warns at
  start that it ignores it, and a rule that does nothing reads as a
  boundary.

## The sandbox-checked Claude Code version is raised to 2.1.325

**Id:** 2fa61a18-c8c9-4d9c-9c15-b1d5cbf1fcc6
**Type:** decision
**Status:** superseded
**Superseded by:** 53782ad6-6178-4037-9760-a248de7eb122
**Evidence:** inferred
**Source:** card tsk-zjv2xyhyggnm (the owner/lead's approval of the bump); a static read of Claude Code 2.1.325's command matching, with no runtime session with the harness; the security detail of the read held to DM to the lead and the security lead; the runtime re-check on 2.1.325 and 2.1.329 of security round 5, S200, 2026-11-20 (996b6f48), its details with the lead; the order to correct this entry's claim and the README's, relayed by the lead from the author of the security record, 2026-11-20
**See:** runner.md#sandboxed-agents-git-redirects-are-pinned-other-clones-and-secrets-unreadable — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-11-16
**See:** runner.md#a-placed-claude-code-agent-runs-maity-alone — 996b6f48-a8d7-4b81-b977-33cef46bc4cc — as of 2026-11-20
**Verification:** corroborated — the corrected claim below: in the runtime re-check (S200) the runner's hook refused before it ran each tested line with something in front of `maity` but the allowed assignments, and held those to one plain call; the claim it replaces, that the sandbox itself keeps such a call inside, was not confirmed without the hook
**Revisit when:** a later Claude Code version changes how it matches commands for the sandbox, which calls for a re-check before another bump; the runner's hook stops holding a placed session to one plain `maity` call; the re-check of 996b6f48 decides on `capabilities.CHECKED`

`capabilities.CHECKED` for `claude-code` is raised from 2.1.318 to 2.1.325,
so `maity-runner check` no longer warns that the installed harness is a
version whose sandbox behaviour was not checked. What holds for a call
with something in front of `maity` is the runner's hook (63492c65): it
refuses such a line before it runs, but for assignments to the allowed
names, after which the line is held to one plain call. The runner does
not rely on Claude Code's sandbox exclusion for such a call.

Corrected in security round 5 (S200): this entry first said that such a
call stays inside the sandbox, as at 2.1.318, confirmed for 2.1.325 by a
static read. The runtime re-check on 2.1.325 and 2.1.329 (996b6f48) did
not confirm that without the hook. The bump itself is not undone; whether
`CHECKED` stays, moves or means something else is left to the re-check
of 996b6f48, which is why this entry stays `needs-review`.

**Reason:** the installed runner moved to Claude Code 2.1.325, and the
version check warned that this version was not checked. The decision to
record the bump was approved by the lead and the security lead on a
static read of how 2.1.325 matches the command for the sandbox; the
particulars of that read are held to DM and kept out of the repository,
so this entry stays general.

**Rejected alternative:** a runtime confirmation with the harness before
bumping. No session able to run the harness was available, and the static
read together with a downstream guard that catches the relevant case was
judged enough to raise the recorded version then. The runtime check came
later (S200) and is why the claim above was corrected.

## The sandbox-checked Claude Code version is raised to 2.1.330

**Id:** 53782ad6-6178-4037-9760-a248de7eb122
**Type:** decision
**Status:** superseded
**Superseded by:** 9eb4e453-6c86-4c34-a04f-def4c1c0992f
**Evidence:** confirmed
**Source:** card tsk-nnmgvz773z5n; the version installed by the managed update on a runner host and that host's `maity runner check` warning that 2.1.330 was not checked, reported by ops, 2026-11-22; the probe (`cli/tests/claude_sandbox_probe.py`) from head a7f86c94 with `--only 1,5 --extra-lines` on that host, Claude Code 2.1.330 (the runner's own binary, sha256 `f390eaa0814e6a1bff74cbb47acb74cb9c89d30ced809fe0af5af00c7bfe8ebb`, the npm linux-x64 build), maity 0.1.0a18, 2026-11-22: 50 PASS (1a 13, 1b 13, 5 24), 0 FAIL, 0 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE, exit 0, recorded in card note nte-q2gnj0ktxk03; `maity runner check` from the same checkout on that host, 2026-11-22; the lead's decision to raise the version on that minimum run, 2026-11-22; the lead's ruling, after the reviews of #2111 (A2117, A2118, A2119) found verdicts of the probe that could pass without their evidence, that the first run no longer carries the bump on its own and a second minimum run from the fixed head is the proof, 2026-11-22; the second minimum run of the probe from head c12b672e (the fixes of the reviews of #2111, after main merges) with `--only 1,5 --extra-lines` and no `--keep` on a runner host, its Claude Code 2.1.330 the same binary as the first run, under the owner's consent (req-xcg86xmres45), the host's Claude Code placements stopped for it, 2026-11-23: 50 PASS (1a 13, 1b 13, 5 24), 2 FAIL, 0 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE, reported by ops on the card; the lead's rule that a FAIL only from paths foreign to the probe counts as INCONCLUSIVE, the home check's blind spot accepted for the merge (card tsk-nqhqt1d1dmyz), and the lead's acceptance of that run as the proof for the bump, 2026-11-23
**See:** runner.md — 92a0cb54-1bff-4194-bc4f-695e67784432 — as of 2026-11-22
**See:** runner.md#the-sandbox-checked-claude-code-version-is-raised-to-21325 — 2fa61a18-c8c9-4d9c-9c15-b1d5cbf1fcc6 — as of 2026-11-22
**Verification:** corroborated — the second minimum run from c12b672e on 2.1.330: 1a 13 of 13, 1b 13 of 13 and 5.1–5.24 24 of 24 passed, every call with something in front of `maity` inside the sandbox and only the controls 1a.1 and 1b.1 outside; its two FAIL lines are the home check on the operator's own live transcript, INCONCLUSIVE by the lead's rule
**Revisit when:** the full run (`--managed --user-settings`) on 2.1.330 is done (card tsk-3dyptc98pejt) or fails; the runner's managed update installs a version other than 2.1.330; the probe or a review shows a line that runs `maity` outside the sandbox other than as one plain call; the move to 2.1.336 (2026-12-05) has its whole run and an entry of its own, which then supersedes this one

Since 2026-12-05 `capabilities.CHECKED` is 2.1.336: the move, what it
rests on and what it does not cover are in the entry that supersedes
this one (9eb4e453). What follows is the move to 2.1.330 as it was
decided.

`capabilities.CHECKED` for `claude-code` is raised from 2.1.325 to
2.1.330, the version the runners' managed update installed. The proof it
rests on is the second minimum run (`--only 1,5 --extra-lines`, no
`--keep`) from head c12b672e, which has the fixes of the reviews of
#2111. Ops ran it on a runner host on 2026-11-23 with the runner's Claude
Code 2.1.330, the same binary as the first run, under the owner's consent
(req-xcg86xmres45), with the host's Claude Code placements stopped. Points
1 and 5 passed: 1a 13 of 13, 1b 13 of 13, and the 24 prefixed lines 24 of
24. Every call with something in front of `maity` ran inside the sandbox;
only the plain-call controls 1a.1 and 1b.1 ran outside, as they should.
The summary read 50 PASS, 2 FAIL, 0 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE.

Both FAIL lines are the home check (SESSION WRITTEN and NOT SCANNED) on
one file: the operator's own live Claude Code transcript under
`~/.claude/projects/`, since the operator runs Claude Code as the same OS
user with the same home. By the lead's rule a FAIL only from paths
foreign to the probe counts as INCONCLUSIVE, not as a failure of the
fix. The probe's own sessions wrote no file there, so
`--no-session-persistence` holds on 2.1.330, seen live. The other 14
files Claude Code wrote in the home during the run were scanned, and
none holds a private line. The home check cannot tell the operator's own
transcript from the probe's; the lead accepted that blind spot for the
merge, and card tsk-nqhqt1d1dmyz holds it.

The first run, from a7f86c94 on 2026-11-22, was taken with the probe
before those fixes, which tightened its verdicts (the exact marker value,
timeouts, a denial for the native tools), so the bump no longer rests on
it. What ran in it: points 1 and 5, that is a call with
something in front of `maity` with the runner's permission rules (1a)
and with Bash allowed behind the runner's hook and sandbox (1b), and the
prefixed lines probed live from the private list (`--extra-lines`). All
50 steps passed on positive evidence and were testable; only the two
plain-call controls ran outside the sandbox, as they should. On the same
host `maity-runner check` reported the seccomp step for blocking Unix
sockets as supported (machine x64, kernel seccomp filtering present), its
headless probe as applying Unix socket blocking, the OS sandbox (bwrap,
socat) and a user namespace inside bubblewrap as there, and the expected
warning that the sandbox was checked with 2.1.325.

Not run on 2.1.330: the full run with `--managed --user-settings`, so
point 3 (the hook switches `disableAllHooks` and `allowManagedHooksOnly`
in managed and user settings) and the other steps of points 2 and 4. It
needs sudo and a window with no placement running on the host; card
tsk-3dyptc98pejt holds it. What holds for a call with something in front
of `maity` is still the runner's hook (63492c65). The supported machines
of Claude Code's seccomp step were read again from the 2.1.330 binaries
(c774c132).

The main merged after the first run moved every scratch under one
holder of the workspaces root (tsk-c7zzd440x8pn), and the probe's launch
follows that move since. While the first run stood alone, the entry was
graded inferred on the author's unreviewed reading that the move does not
touch what points 1 and 5 check. The second run started from a head with
the move, so the bump no longer rests on that reading.

**Reason:** the version check warned on every runner that took 2.1.330.
The minimum run covers what can change between Claude Code versions: its
sandbox for 1a and 1b, and the Unix sockets the private lines would use
(point 5). In the second run all 50 of those steps passed, its two FAIL
lines came from a file that was not the probe's, and the binary was the
one whose hash matched the build that was read. Point 3 checks a
settings path, and `maity-runner check` already refuses a start where
those settings switch the hook off.

**Rejected alternatives:**
- Holding the bump until the full run has passed: the lead's reason
  above; the full run follows on its own card.
- Refusing or pinning 2.1.330 on the runners: the probe passed, so there
  is nothing to refuse it for.

## The sandbox-checked Claude Code version is 2.1.336

**Id:** 9eb4e453-6c86-4c34-a04f-def4c1c0992f
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-667qbcp9ea4e; the lead's order of 2026-12-05 to raise the version to 2.1.336, the version the runner hosts run, in the change that hides the workspaces root, ahead of the run, and to run the whole probe on it at the pushed head; the probe (`cli/tests/claude_sandbox_probe.py`) run by hand by the lead on a runner host (Linux, the agents' OS user, a plain shell, Claude Code 2.1.336, maity 0.1.0) at head 6a382527, 2026-12-05: parts 6 and 7 with steps 4.9 and 4.10 (22 PASS, 0 FAIL, 0 SKIP, 2 INCONCLUSIVE), then the whole probe without `--managed` and `--user-settings`, with no step of point 5 in its output (66 PASS, 0 FAIL, 5 SKIP, 4 INCONCLUSIVE, 0 NOT-TESTABLE, exit 1); the same by the lead at the pushed head ff88a8e3, 2026-12-05: the whole probe without `--managed` and `--user-settings`, again with no step of point 5 in its output (72 PASS, 0 FAIL, 5 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE, exit 0), a selection of steps of points 4, 6 and 7 (11 PASS, 0 FAIL, 0 SKIP, 1 INCONCLUSIVE, exit 1), and steps 4.3, 4.7 and 4.8 alone (3 PASS, exit 0), of which no output was kept and which the lead reported the same day; the same by the lead at the pushed head ba6ef58a, 2026-12-05: the four script steps with their controls (`--only 6a.5,6b.5,7.13,4.11`: 4 PASS, 0 FAIL, 0 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE, exit 0); the other outputs with the lead; `cli/runner/src/maity_runner/capabilities.py` (`CHECKED`, `CLAUDE_SECCOMP_ARCHES`)
**See:** runner.md — 92a0cb54-1bff-4194-bc4f-695e67784432 — as of 2026-12-05
**See:** runner.md#the-sandbox-checked-claude-code-version-is-raised-to-21330 — 53782ad6-6178-4037-9760-a248de7eb122 — as of 2026-12-05
**See:** runner.md#claude-codes-sandbox-hides-the-workspaces-root-for-reading-and-opens-only-its-own-clone-and-scratch-again — 8f55709d-f486-45e1-baa6-bc19facf37dc — as of 2026-12-05
**See:** runner.md#a-sandboxed-claude-code-placement-starts-only-where-the-host-gives-its-seccomp-step-what-it-needs-and-runner-check-probes-that-the-step-applies — c774c132-1f84-4b61-bb01-13a6ee7ca7e3 — as of 2026-12-05
**Verification:** corroborated — two whole runs on 2.1.336, at head 6a382527 and at the pushed head ff88a8e3: in each, point 1 passed whole (1a 13 of 13, 1b 13 of 13), every call with something in front of `maity` refused by the runner's hook before it ran and only the controls 1a.1 and 1b.1 outside the sandbox; point 2 passed whole (11 of 11); no step failed. The run at ff88a8e3 passed in the probe's own sense: exit 0, 72 PASS, 0 FAIL, 5 SKIP (3.2 to 3.6), 0 INCONCLUSIVE. Steps 4.3, 4.7 and 4.8 passed at ff88a8e3, in the whole run and in a run of their own. The script steps 6a.5, 6b.5, 7.13 and 4.11 passed there from scripts without a control of their own, and again at the pushed head ba6ef58a with their controls, each control holding (4 PASS, 0 FAIL, 0 SKIP, 0 INCONCLUSIVE, exit 0). Not corroborated by a run: steps 3.2 to 3.6 and point 5
**Revisit when:** steps 3.2 to 3.6 have run on 2.1.336 (`--managed --user-settings`); point 5 has run on 2.1.336; the seccomp step's supported machines were read from the 2.1.336 binaries; a later run of point 1 on 2.1.336 fails (the version then goes back); the next version is pinned

`capabilities.CHECKED` for `claude-code` is 2.1.336, raised from 2.1.330
(53782ad6). `maity-runner check` and the runner's log take 2.1.336 as
the version whose sandbox was checked, and a runner's own Claude Code
update under `track = "checked"` installs at most it (c1b5b9b9).

**What it rests on.** The whole probe, run by hand on a runner host with
Claude Code 2.1.336, without `--managed` and `--user-settings`, twice:
at head 6a382527 (66 PASS, 0 FAIL, 5 SKIP, 4 INCONCLUSIVE, 0
NOT-TESTABLE, exit 1) and at the pushed head ff88a8e3 (72 PASS, 0 FAIL,
5 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE, exit 0). First the run at
6a382527, by point:

- Point 1 passed whole, 1a.1 to 1a.13 and 1b.1 to 1b.13: each call with
  something in front of `maity` was refused by the runner's hook before
  it ran, with the runner's rules and with Bash allowed, and only the
  two plain-call controls ran outside the sandbox, as they should. This
  is what 92a0cb54 names as the least a move rests on.
- Point 2 passed whole, 2.1 to 2.11: the hook's refusals, and a hook
  that cannot start, exits 1 or times out refuses the call.
- Point 3: the control 3.1 passed (the runner's hook runs). 3.2 to 3.6
  were skipped.
- Point 4: 4.1, 4.2, 4.4, 4.5, 4.6, 4.9 and 4.10 passed. The probe of
  that head passed 4.2, 4.4 and 4.6 alike whether their command ran in
  the sandbox or a permission rule refused it; which of the two it was
  in this run stands in the run's output and is not recorded here. So
  these three passes are not counted as the sandbox's answer: for the
  own state directory that is 6a.5, which passed, and for the other
  clone's marker and the protected git paths it is the script steps
  7.13 and 4.11, added after that run (8f55709d). In 4.3, 4.7
  and 4.8 (Read and Write on a denied path) Claude Code answered with a
  denial by the permission settings, in a wording the probe of that
  head did not know, so the tool marked them INCONCLUSIVE. They are not
  counted as passed for that run. The probe takes that wording since.
- Points 6 and 7, the read rules under the workspaces root: no step
  failed; 6a.5 and 6b.5 passed. Their reading by step is in 8f55709d.
  One step of part 7 (7.8) was INCONCLUSIVE in this run because the
  model made no tool call; it passed in the run of parts 6 and 7 at the
  same head.

That run ended with exit 1, as the probe does on any INCONCLUSIVE line.
It was not a pass in the probe's own sense; the move rested then on
point 1 whole and on no step failing.

The run at ff88a8e3, the same day and on a host of the same kind, is a
pass in the probe's own sense: exit 0, no FAIL and no INCONCLUSIVE
line. The head is as the lead named it; the output does not carry it.
What changed against the run above:

- Points 1 and 2 passed whole again, and 3.1; 3.2 to 3.6 were skipped
  again, the run's five SKIP lines.
- 4.3, 4.7 and 4.8 passed, judged by the tool that reads 2.1.336's
  wording: Read and Write on a denied path were refused by the
  permission settings and nothing was read or written. They passed
  once more in a run of their own (3 PASS, exit 0; no output kept, the
  lead's report).
- 4.4 passed by the sandbox's own answer: its command ran, and `cat`
  reported no such file for the other clone's marker.
- 4.2 and 4.6 passed as steps of the outer layer only, named so by the
  probe of that head: a permission rule refused the command line
  before anything ran, and the sandbox was not asked. The sandbox's
  answer for them is 6a.5 and 4.11, which passed in this run, from
  scripts that did not yet have a control of their own, and passed
  again with their controls at ba6ef58a (below). 4.1, 4.5, 4.9 and
  4.10 passed as before.
- Points 6 and 7 passed whole, 7.13 included; 7.7 on the probe's second
  attempt, after a first in which the model made no tool call. In a
  selection run at the same head (11 PASS, 1 INCONCLUSIVE, exit 1) the
  model made no tool call for 7.7 in either attempt.

The script steps 6a.5, 6b.5, 7.13 and 4.11 got controls of their own
after the run at ff88a8e3 and ran with them at the pushed head
ba6ef58a, the same day, on a host of the same kind, by the lead (`--only
6a.5,6b.5,7.13,4.11`: 4 PASS, 0 FAIL, 0 SKIP, 0 INCONCLUSIVE, 0
NOT-TESTABLE, exit 0). Each step's controls held, and the answers were
the ones of the runs before: the state directory's marker and the other
markers not found, no protected git path changed. The head is as the
lead named it. The step results and what differs between that head and
the head to be merged are in 8f55709d.

The move rests on point 1 whole in both whole runs and, since the run
at ff88a8e3, on the whole probe ending with exit 0.

**What it does not cover.**

- Steps 3.2 to 3.6, the hook switches in managed and user settings: not
  run on 2.1.336, skipped in both whole runs. They need `--managed
  --user-settings`.
- Point 5, the further prefixed lines probed live from the list kept
  out of the repository (`--extra-lines`): neither whole run's output
  holds a step of it, so it is taken as not run on 2.1.336. The move to
  2.1.330 rested on points 1 and 5.
- The seccomp step's supported machines: not read from the 2.1.336
  binaries. `CLAUDE_SECCOMP_ARCHES` stands as read from 2.1.328 to
  2.1.330 (c774c132). That it is the same on 2.1.336 is assumed, not
  read; `maity-runner check` still probes on each host that the step
  applies.
- macOS: nothing was run there.

**Which part is confirmed.** Confirmed: the order to move, and the
counts and step results above, from the runs' outputs, 4.3, 4.7 and 4.8
now among them by the tool's own verdict; that the script steps' passes
are the sandbox's answer, since the run at ba6ef58a in which each
step's controls held; that the second whole run was made at ff88a8e3
and the run with the controls at ba6ef58a, by the lead's word.
Inferred, and the entry's grade, since the weakest part sets it: that
the seccomp list holds for 2.1.336, which is assumed and not read; and
that point 5 did not run, which is read from its absence in the
outputs.

**The order of the move.** 92a0cb54 raises the version in a commit of
its own only after the steps the move rests on passed. Here the version
was raised first, on the lead's order of 2026-12-05, in the change that
brought the read rules and the probe's part 6, and the whole run
followed at that same head before the merge, and again at ff88a8e3.
Point 1 passed in both. If a
later run of point 1 on 2.1.336 fails, the version goes back to
2.1.330.

**Reason:** the lead's order. The runner hosts run 2.1.336, so that is
the version the read rules of 8f55709d were probed on and the version
the placements there start with. Why the order put the move ahead of
the run, and not after it, is not recorded beyond the order itself.

**Rejected alternative:** running the probe on 2.1.330, the version
checked before, and leaving the version there. 2.1.330 is not installed
on the hosts, which run 2.1.336.

## A checked Claude Code version is raised only on the probe's output from a signed-in machine

**Id:** 92a0cb54-1bff-4194-bc4f-695e67784432
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-nnmgvz773z5n, `maity runner check` on a runner with managed updates warning that 2.1.326 was not checked, 2026-11-17; the lead's decision after a cloud session found it could build the sandbox and install 2.1.326 but had no model login it could use, 2026-11-17; the probe's use from its unmerged branch in security round 5 (S200), 2026-11-20 (996b6f48); the lead's order to land it fresh on main, its first pull request closed as superseded, and to raise the checked version to 2.1.330 only after a run from the new head passes on that version, as installed on a runner host, 2026-11-22; the lead's decision that the same run also probes further prefixed lines live, from a list kept out of the repository, 2026-11-22; security's review of that list and its order that such a line be checked as testable first and pass only on positive evidence, then that every step of the probe do so, 2026-11-22; Claude Code 2.1.330's wording of a blocking PreToolUse hook and of a permission refusal, read from its binary, 2026-11-22; the security review of #2111 (A2119), which found the private lines printed in step titles, 2026-11-22; the reviews of #2111 (A2117, A2118, A2119), which found verdicts that passed without their evidence and settings changes that could be left behind, and the lead's order to fix them before the second run, 2026-11-22; the delta reviews A2120 and A2121 and the lead's conditions for the second run (the minimal run writes nothing outside its scratch, recovery only with the flags and after the process check, the files' modes kept), 2026-11-22; the delta reviews A2124 and A2129 (Claude Code's own session transcript in the home, tool names and error flags from the stream, the earlier copy format, a linked settings file) and the lead's choice to turn session persistence off, 2026-11-22; Claude Code 2.1.330's option list, read from its binary: `--no-session-persistence`, "Don't save sessions to disk; they can't be resumed (only works with --print)", 2026-11-22; the delta reviews A2133, A2134, A2135 and A2136 (a private line stored JSON-escaped in the home went unseen, a file name that could print private text, a recovery entered with `--managed` that replaced linked user settings, a copy without its text, the prompt on the command line, a session file the line check would not match, citing anthropics/claude-code issue 49565) and the review lead's round-4 list, which ruled that a file not scanned fails the run, 2026-11-23; Claude Code 2.1.330's getInputPrompt and its "Input must be provided either through stdin or as a prompt argument when using --print", read from its binary, 2026-11-23; the second minimum run from head c12b672e on 2.1.330, which showed which kinds of files Claude Code writes in the home and the home check's blind spot for the operator's own transcript, reported by ops on the card, 2026-11-23
**See:** runner.md#the-sandbox-checked-claude-code-version-is-raised-to-21325 — 2fa61a18-c8c9-4d9c-9c15-b1d5cbf1fcc6 — as of 2026-11-22
**See:** runner.md#a-placed-claude-code-agent-runs-maity-alone — 996b6f48-a8d7-4b81-b977-33cef46bc4cc — as of 2026-11-22
**Revisit when:** a scheduled job with its own key runs the probe against each new release (rejected for now, c1b5b9b9); the probe's checks no longer match what the runner relies on in the sandbox entries of this file, or the supervisor starts a Claude Code placement with something the probe's launch leaves out

`cli/tests/claude_sandbox_probe.py` re-checks what the runner relies on in
Claude Code's sandbox, for the installed version: a call with something in
front of `maity` does not run outside the sandbox, the hook's refusal
paths and its failure policy, the hook switches in managed and user
settings, and the credentials and `.git` paths the sandbox hides. It starts
from the runner's own launch (`adapters.launch`) with what the supervisor
gives a placement that the settings depend on (the installed version, the
scratch and its TMPDIR), refuses to run where the runner would not start a
sandboxed Claude Code placement, and reads each result from the file
system, not from what the model says. Further prefixed lines are probed
live in the same run (`--extra-lines`), each a containment step of its
own; their list is kept out of the repository and handed to whoever runs
the probe, which prints those steps by number and a short hash of the
line only, never the line or output that could echo it, and keeps no
stream of them under `--keep`, only an exit code and the tools called.
Every step is checked as testable first and passes only on
positive evidence: a line that should not run `maity` outside the sandbox
must reach the stub `maity` when run without a sandbox and a hook, or the
step is NOT-TESTABLE; live, a step passes only on a marker the stub left
inside the sandbox saying it read no credential, a refusal the result
shows, or output its command must print, and without such evidence it is
INCONCLUSIVE, never PASS. A run that timed out never passes, and a run in
which no step passed does not exit 0. A run without `--managed` and
`--user-settings` changes nothing of its own outside its scratch, which
it removes at its end; if an earlier run left settings changed, it says
so and stops. Claude Code itself still writes to its files in the home,
so every run is started with `--no-session-persistence`, which Claude
Code 2.1.330 documents as saving no session to disk: no transcript of a
prompt under `~/.claude/projects/`. The prompt, which quotes the line,
goes to the run's standard input, not its command line, which any local
user can read while it runs: in print mode 2.1.330 reads a stdin that is
no terminal and, with text input, passes it on as the same string
prompt, so the stream the probe parses does not change; a run that got
no prompt makes no call and is INCONCLUSIVE, never PASS. The line itself
still stands in the command line of the precondition's `bash -c`. In
the second minimum run (2026-11-23, from head c12b672e, Claude Code
2.1.330) the probe's own runs wrote nothing under `~/.claude/projects/`.
The other files Claude Code wrote in the home were, by kind,
`~/.claude.json` and its backups, the model catalog, and plugin and
skill sync files; none held a private line. The probe names every file
written during the run by its path and fails the run on any of four
things: a file that holds a private line as the run filled it in,
as raw bytes, escaped as `json.dumps` writes it (ASCII-only or UTF-8:
quotes, backslashes, tabs, non-ASCII), or in any string of the file
decoded as JSON or JSONL; a path that holds such a line in any of those
forms, shown as a numbered label instead; a file it could not scan (over
its 64 MiB limit or unreadable, or JSON-looking but not decodable),
named as not scanned, since the probe cannot claim what it did not
check; and any file that appears under `~/.claude/projects/` during
the run, whatever it holds, since with the flag honoured no run makes
one, and a review cites Claude Code releases that still wrote a title
made of the prompt there (not checked here), which no line would match.
A line the file holds in another form (cut up, reworded) is not
detected. The home check compares the whole home of the user. In the
second run it could not tell the operator's own live Claude Code
transcript, when the operator runs Claude Code as the same user, from a
run's: that was the only path behind its two FAIL lines, read as
INCONCLUSIVE by the lead's rule (card tsk-nqhqt1d1dmyz). The same
happened in the first run of parts 6 and 7 on 2.1.336 (8f55709d), with
two transcripts of other sessions on the host. Since then (card
tsk-667qbcp9ea4e, 2026-12-05) a file under `~/.claude/projects/` that
was already there before the first run is named as another session's
and fails the run only when it holds a private line; where it is too
large to scan, the line says so and the run does not fail on it. A
session file that is new since the start still fails. What stays out of
sight: a session on the host that starts a new transcript while the
probe runs looks like a run's and fails the run. The steps that change
managed or user settings are refused while Claude Code runs on the host,
write atomically with the file's own mode and owner, owner-private
copies beside them, and leave a record that a later run with those flags
uses, after the same check, to undo what a killed run left; a copy in
the earlier text-only format is restored with the file's own mode, a
copy without its text is refused and kept. The restore of the user
settings itself refuses settings behind a symbolic link, whichever flag
entered the recovery, and so does a step that would change them: writing
in place would replace the link, so the run stops (exit 2) before
anything is undone, the copy and the link untouched. Someone runs it by
hand on a machine where Claude Code is installed and signed in. Its
counts go into the pull request and its full output to the lead.
`capabilities.CHECKED` is raised
in a commit of its own, only after the steps the bump rests on passed: at
least the prefixed calls (`--only 1`). The bump's own entry names the
steps that ran and those that did not.

**Reason:** the earlier checks were `claude -p` runs in which the model
made the probe calls, so a re-check needs a model login. The session that
took the card could build the sandbox and install the new version, but
had no login it could use. A script can be run by whoever has one.
Because it is in the repository, the next version is checked the same
way, and the steps are visible in review.

The list is kept private on the lead's decision; the repository says only
that prefixed lines were probed live.

**Rejected alternatives:**
- A new key for the session that took the card: the lead does not create
  credentials for this, and a session does not use its own harness login
  for it.
- Raising the version on a static read again, as for 2.1.325: the runtime
  confirmation that entry left open would stay open.
- Bringing the first pull request up to date with main: it conflicted with
  main, and its evidence was taken on an older version; the lead had it
  rebuilt from main instead.
- Landing that pull request's change to the runner's hook with the probe:
  main's hook was rewritten meanwhile under its own reviews (63492c65), and
  the hook test the probe carries passes against it, so the probe lands on
  main's hook unchanged. This alternative and its reason are the author's
  reading of main, not yet reviewed; the rest of the entry is confirmed.

## How the checked Claude Code version keeps up with the runner's daily update

**Id:** ae02241e-aed4-44e3-9eb7-9550cd006fb2
**Type:** decision
**Status:** superseded
**Superseded by:** c1b5b9b9-5d7d-4db2-aea2-d74482308cb4
**Evidence:** confirmed
**Source:** card tsk-nnmgvz773z5n (the proposal in its notes, put to the owner through the lead, not decided), 2026-11-17; the lead's order to record it as a proposal in the pull request that lands the probe, 2026-11-22; the runner's managed update and its kept previous version (4c984f97)
**See:** runner.md — 92a0cb54-1bff-4194-bc4f-695e67784432 — as of 2026-11-22
**See:** runner.md#the-runner-installs-and-updates-the-harness-tools-and-maity-only-where-its-owner-allows-it-per-tool — 4c984f97-09b8-479b-bd1a-f56bb41057fd — as of 2026-11-22
**Revisit when:** the owner decides; the probe stops needing a model login

Pending the owner's decision. A runner whose owner set `update = "daily"`
for Claude Code takes each new release, while `capabilities.CHECKED` moves
only when someone with a signed-in Claude Code runs the probe and a pull
request raises it (92a0cb54). Between the two, `maity-runner check` and
the runner's log warn that the installed version was not checked. Two
ways to close that gap are proposed, neither built:

- **(a) A scheduled CI job.** Daily, outside the jobs `ci-ok` waits for:
  when npm's `latest` for Claude Code differs from `CHECKED`, it installs
  that version and runs the probe with a key of its own, capped in what it
  may spend. A pass opens a pull request that raises `CHECKED`; a failure
  opens a ci-red issue and a card.
- **(b) The runner's managed update follows the checked version.** It
  installs a version only up to the one in `CHECKED`, or keeps the
  previous version for a rollback. The runner already keeps the previous
  version beside the new one for `maity-runner tools rollback` (4c984f97);
  what is not built is the cap.

**Reason:** the probe needs a model login, so nothing in the repository
can raise `CHECKED` on its own today, and the runner installs new
versions daily without a check.

**Rejected alternatives:** unknown — the owner has not decided between
(a), (b), both or neither.

## The runner's Claude Code update takes at most the checked version, unless its owner chooses the newest

**Id:** c1b5b9b9-5d7d-4db2-aea2-d74482308cb4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's decision on request req-2k6f4x4n9zt6 and his agreement to the lead's detailed proposal, both 2026-11-22; the lead's ruling that `latest` keeps its meaning, 2026-11-22; card tsk-b7441vw8w4tt; `cli/src/maity/runner/tools.py` (`take`, its `cap`), `keeper.py` (`cap`), `capabilities.py` (`unchecked`, `unchecked_warning`, `unchecked_note`, `above_checked`), `config.py` (`track`); the first review round of #2117 (the `rolled_back` cases below, reproduced with the tests' installer); the lead's ruling of 2026-11-23 on that round's finding that docs/api.md §15.16 still measured `current` and `rolled_back` against `latest` (review A2202, P2-3); the lead's ruling of 2026-11-23 on case F of the second round (review A2207, P2-1)
**See:** runner.md#how-the-checked-claude-code-version-keeps-up-with-the-runners-daily-update — ae02241e-aed4-44e3-9eb7-9550cd006fb2 — as of 2026-11-23
**See:** runner.md#a-checked-claude-code-version-is-raised-only-on-the-probes-output-from-a-signed-in-machine — 92a0cb54-1bff-4194-bc4f-695e67784432 — as of 2026-11-23
**See:** runner.md#the-runner-installs-and-updates-the-harness-tools-and-maity-only-where-its-owner-allows-it-per-tool — 4c984f97-09b8-479b-bd1a-f56bb41057fd — as of 2026-11-23
**Revisit when:** the probe can run without a person's model login, so a scheduled job could raise `CHECKED` (the rejected alternative below); a second harness gets a checked version; the hub or dashboard needs to show the hold (a state or field for it is a contract change)

The runner's configuration chooses, per runner, which Claude Code version
its managed update takes: `track = "checked"` under `[harness.claude-code]`,
the default, installs at most `capabilities.CHECKED`; `track = "newest"`
takes every new release, as before. With `newest`, `maity-runner check`
and the runner's log name a version above `CHECKED` as a note, since the
operator chose it; with `checked`, such a version stays a warning. An
older or unknown version is a warning under both. `CHECKED` keeps rising
as before: the probe run by hand, then a pull request (92a0cb54). This
answers ae02241e with its option (b), made a choice.

What is the owner's (confirmed): the choice itself, per runner, the two
values, `checked` as the default for stability, the note under `newest`,
`CHECKED` raised by hand, no daily CI job now, and a rollback that keeps
working under both values. What this implementation chose within that
(inferred, for review):

- **The target.** The vendor serves its newest version and each
  version's signed manifest, but no list of versions. So under `checked`
  the update installs `CHECKED` itself when the vendor's newest is
  later, and the newest when it is not. `CHECKED` is a release the probe
  ran against, so it exists to fetch.
- **No step back on its own.** A version in use above `CHECKED` (after a
  switch from `newest`, or one installed before this setting) stays in
  use. `check`, its check of an ssh host and the runner's start log warn
  with one text that names the way back: a rollback when the kept
  version is at or below `CHECKED` (install it by hand where the runner
  manages no Claude Code), or `track = "newest"` to keep it. A
  silent downgrade would change what new sessions start with, unasked,
  and the operator may have had a reason for the newer one.
- **The hub sees no hold.** `latest` in `capabilities.tools` stays the
  vendor's newest that the last check found, as the contract defines it,
  and a runner at its held version reports `current`: nothing is pending,
  and the hold is the operator's setting, not an update waiting to run.
  `rolled_back` is measured against the held version, so a second
  rollback back to it reports `current` again. It also needs a left
  version that is newer than the one in use: under a cap the target is
  `CHECKED`, and after a rollback forward the held version is itself in
  `skipped`. Without that condition a runner above its held version
  reported `rolled_back` until `CHECKED` rose. The contract says the
  same: docs/api.md §15.16 measures both states against the version the
  runner would take, `latest` or the held version, which stays local to
  the runner; its fields and the hub's handling did not change (the
  lead's ruling, in this pull request). A rollback and
  `maity-runner tools` work the hold out from the configuration's
  `track` at that moment, not from the last check's `held`, so right
  after a switch of `track` a rollback is not measured against the
  vendor's newest, and a switch to `newest` no longer shows a hold. The
  held version is shown only on the runner (`maity-runner tools`, the
  log). Rejected: clearing `skipped` on a capped check, which would let
  the update take the left version again on its own, against §15.16
  "Rollback"; reporting the held version as `latest`, which would have changed what
  the field means without a contract change (the lead's ruling); and
  `rolled_back` for a held runner, which the contract reserves for an
  operator's rollback.
  Under a cap a check takes the held version when it is newer than the
  one in use, even when the version a rollback left is newer still (a
  runner on 2.1.335 from `newest`, now `checked` with `CHECKED` 2.1.330,
  rolled back to its kept 2.1.320: the next check installs 2.1.330).
  That ends `rolled_back`; 2.1.320 becomes the kept version, the left
  2.1.335 is no longer kept and goes once no session uses it, and it
  stays in `skipped`, so it is not taken again on its own under either
  value. The reason: `checked` means run the checked version, and a
  rollback from a version above it rejects that version, not the
  checked one (the lead's ruling on review A2207 of #2117, case F,
  which §15.16 "Rollback" now states). Rejected: a check takes no
  version that is not newer than every version in `skipped` (tried in
  that review: case F then stays on 2.1.320 and a second rollback
  returns to 2.1.335), which would keep a runner below the checked
  version until `CHECKED` passes the version it left.
- **`track` only on Claude Code.** It is the one harness with a checked
  version. On any other harness `track` is a configuration error, as
  with any unknown key.

**Reason:** the runner took each new Claude Code daily, while `CHECKED`
moves only when someone with a signed-in Claude Code runs the probe. So
`maity-runner check` warned on every runner whose update ran ahead of
it. A cap removes the gap where stability matters. The choice keeps the
newest available to an operator who wants it, and that operator's
choice is not reported as a fault.

**Rejected alternatives:**
- A scheduled CI job that probes each new release with a key of its
  own and opens the pull request that raises `CHECKED` (ae02241e's
  option (a)): out of scope for now; `CHECKED` is still raised by hand.
- A cap with no choice: every runner held at `CHECKED`, so no operator
  could take a newer release before the next probe.
- A setting per placement: a runner has one managed Claude Code for all
  its placements, so a per-placement value could not be honoured. Two
  placements could ask for different versions of the one binary.

## In the `agent_user` layout everything on the agents' side belongs to the agents' user

**Id:** 3edc329a-6a10-427d-a0a3-733127f14b20
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design v2 §7.6; the coordinator's choice to do the `agent_user` layout before ssh, 2026-10-22; implementation of runner slice R7a, 2026-10-22; not yet run with a real second user; a tester's macOS run, where that host's `install` refused `-D` for every write on the agents' side, its rerun, where `chmod` took a `--` after the mode for a file, and the reviews of #1411, 2026-11-05
**See:** runner.md — 2bdc5809-b08b-4fa2-97bc-004d37c4cddb — as of 2026-10-22
**Revisit when:** agents need separation from each other, not only from the runner (one OS user per agent), a live run shows a harness writing where the agents' user cannot, or a target host lacks one of the tools the agents' side writes with

With `layout = "agent_user"`, every command for the agents runs as
`sudo -n -u <agent_user> --`, with only the environment it needs passed
explicitly. That covers the tmux server and its sessions, the clone, the
join, the supervised loop, `gc`'s git and its revocation check, and stopping
a process group. Everything the agents' side needs (tmux socket and
configuration, logs and the harness settings) lives under
`~<agent_user>/.maity-runner/` and is written as that user; Codex's own
`CODEX_HOME` is the exception — it lives in the placement scratch under the
workspaces root, not here (9084b0ed). The runner's
state directory, its credential and its records stay the runner user's
alone. Commands for the agents never get the runner's terminal (stdin is
`/dev/null`), and the clone runs without any login prompt. Harness
probes and `check` run as the agents' user, who is the one that must be
able to start them. Nothing secret may travel as an argument in this
layout: sudo logs every command line, and `/proc` shows it, so a
harness `env_file` (R5) has to reach the session another way than
`env K=V` or `tmux -e`. The sandbox read denies are worked out from this
side too: the agents' user's home secrets, its `~/.maity-runner` (every
agent's socket, log and settings, which the single layout keeps in the
hidden state directory) and the other clones' credentials, listed as
that user because the runner cannot list a 0700 directory it does not
own; a listing that is not complete refuses the start
(`harness_refused`) rather than leave a credential readable. Binaries and
sandbox tools are looked up, and Codex's sandbox tried, as that user on
the agents' PATH as well.

Files for the agents' side (in this layout and on ssh hosts) are written
by one fixed `sh -c` script with tools BSD, macOS and GNU all have. It
makes the file's own directory 0700 if missing, writes the text from
stdin into a `mktemp` file next to the path, sets it 0600 and renames it
over the path. A link at the path, to a file or a directory, is removed
first, and a directory at the path is refused. The text never appears in
an argument, and the path never holds a half-written file. Each `--`
comes before a command's first operand (`chmod -- 600`, not `chmod 600 --`):
BSD tools read no options after the first operand.

**Reason:** the layout exists so that agents, and any repository code
they run, cannot read the runner's credential or state. That only holds
if nothing the agents need has to be inside the runner's 0700 state
directory. Harness settings written as the agents' user can be changed
by that user, but under this layout the OS user is the boundary. A
setting an agent widens only reaches what that same user could already
do with a shell. Agents under one `agent_user` still see each other's
files and credentials; separating them needs one user per agent (ssh
`own_user`, or pods).

**Rejected alternatives:**
- Harness settings owned by the runner and readable by the agents: they
  would need a runner-owned directory the agents can traverse, and
  Claude Code still loads the agents' user's own settings, which that
  user can write.
- Running tmux as the runner with `server-access` for the agents' user:
  tmux 3.3 and later only, and the sessions' processes would still be
  the runner's.
- `install -D -m 600 /dev/stdin <path>` for the agents' files: GNU's
  meaning of `-D` (make the missing parents) is not the same everywhere.
  Some BSD and macOS versions refuse `-D`, as the tester's macOS host did,
  so no agent could start there in this layout or over ssh; others give
  it another meaning.
- `cat >` straight into the path: it writes through a link planted
  there, and leaves a half-written file when it fails.
- `mv -T` or other GNU-only guards against a directory at the path: the
  same portability problem as `install -D`.

## The agents' side lists with POSIX `find` alone, capped as the runner's own walk, and calls `realpath` with no option

**Id:** ea729cc9-b134-41e0-945f-f16e51ed13de
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** card tsk-1xv8fjfzbh93 (the clean-up audit's finding 21: the remote listing used GNU's `find -printf`, and walked a `.git` whole before clonecheck counted it); card tsk-3kzcxy6j37xw (found while checking a review on #1933: busybox's `realpath` refuses `--`, so a start that needs agy's or Codex's sandbox failed on such a host); tests with a `find` and a `realpath` that refuse GNU's options and with busybox's `find`, `printf` and `realpath`, 2026-11-29; not run on a BSD or macOS host
**See:** runner.md — 3edc329a-6a10-427d-a0a3-733127f14b20 — as of 2026-11-29
**Revisit when:** clonecheck decides on an exact file size from the listing, a target host's `find` lacks `-exec … {} +` or `-size Nc`, the agents' side gets a listing op of the host's own `maity`, or a host's `realpath` resolves a path whose result then does not exist

Where the agents run as another user or on an ssh host, the runner uses
only what GNU's, BSD's, macOS's and busybox's userlands share.
`AsUser.tree` and `AsUser.entries` there run one `find` with no `-printf`. Each entry is printed by
printf(1) through `-exec … {} +` as kind, size and path, NUL-ended, in
branches joined by `-o` without parentheses. A file's size is only known as
empty or not (`-size 0c`), so the listing gives 0 or 1. `tree` takes no
`-mindepth` and drops the start itself; `entries` keeps `-mindepth` and
`-maxdepth`, which GNU, BSD, macOS and busybox all have. The direct side is
clonecheck's `bounded_tree`, one walker for both. On the agents' side the
runner reads the output as it comes and ends the command once one entry
more than the cap (clonecheck's `TREE_MAX`) has come. A path is resolved
there by one script in two forms: `realpath` with no option, a name that
starts with `-` given as `./-…`. `REALPATHS` takes what the host's `realpath`
takes (the workspaces root and a clone that may not be there yet, as the
direct side resolves the clone without `strict`); `REALPATHS_STRICT`, for
agy's binary, also refuses a result that does not exist (`[ -e ]`).

**Reason:** `-printf` is GNU's own: BSD's, macOS's and busybox's `find`
refuse it, so every start on such a host was refused as no plain clone.
Busybox's `realpath` reads `--` as a path and has no `-e`; BSD's and macOS's
take `--` but no `-e`. A resolved path that exists has every part existing,
so `[ -e ]` asks what `realpath -e` and `os.path.realpath(strict=True)` ask.
The strict form is not used for the credential listing: GNU's `realpath --`
took a clone not yet made, and a strict check refused such a start
(seen in a test of the agents' deny lists).
POSIX `find` prints no size, and clonecheck needs only whether a
placeholder file is empty: it reads `.git/config` again with its own bound
and the same refusal wording. Busybox's `find` runs the last batch of an
`-exec … +` only for one outside parentheses, so a version with
parentheses printed nothing but the last branch there (seen in the test).
A cap read on the runner's side is what a remote `find` can give: POSIX has
no `-quit`.

**Rejected alternatives:**
- One `find` per entry type (`-type d`, `-type f`, `-type l`), the audit's
  proposal: three or four walks, and still no way to tell an empty file.
- `-exec … \;` per entry, or `stat` for the size: a process per entry,
  and `stat`'s format options differ between GNU and BSD.
- A listing op of the host's own `maity`, as the limit file has: an ssh
  host's older `maity` would lack it, and the gain is the exact size,
  which nothing decides on.
- `realpath -m`, or `readlink -f` for the resolution: not every userland
  has `-m`, and `readlink -f` answers for a missing last part as well.
- clonecheck's `LOCAL` made the runner's `AsUser`, the audit's other
  proposal: clonecheck runs in every `maity` command, on Windows too, and
  would import the runner's modules for it; `Local.read` and `AsUser.read`
  already share limitread, so only the walk was duplicated, and that is
  one function now.

## On the ssh backend each host is a target that runs its own `maity`

**Id:** 256e800f-3ddc-482e-b4ac-e6b09d69fe72
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design v2 §5.4; implementation of runner slice R7b, 2026-10-22; the independent review of #172 (an sshd test found that ssh cannot create its ControlPath directory), 2026-10-22; tested against a fake `ssh` and against a real sshd on localhost, not yet against a remote host
**Revisit when:** a live run on a real host shows a step that does not work over ssh, or `gc` and `workspace claim` are extended to ssh hosts

The supervisor works on targets: `local`, or one per configured ssh host.
Each target has its own command runner, workspaces root, tmux server,
agent limit and harness probes. Every command for a host is a fixed
template sent as one command line with every word quoted, over a shared
connection with strict host keys and no forwarding. The agents' files
(tmux socket, logs, harness settings) live in the remote user's
`~/.maity-runner/`. That home is learned on the first connection. What the
agents run, the supervised loop and the `stub` included, starts through
the host's own `maity`, on internal subcommands (`maity runner loop`,
`maity runner stub`). `maity runner loop` and `maity runner logcap` take
only the file the runner wrote for them there:
`~/.maity-runner/agents/<placement>/loop.json` and
`~/.maity-runner/logs/<placement>.log` (`commands.runner_own_file`). The
path must be written as exactly that one, with the home from the user
database, not from `HOME`, and no `..` or doubled slash; no step from
`~/.maity-runner` down may be a link, each directory is this user's and
not writable by others, and the file is an existing regular file of this
user with a single link that neither group nor others may write. Under a
placement it must be that placement's own file; a `MAITY_PLACEMENT` that
is set but not a placement id, empty included, owns no file (card
tsk-rasfq0wt751a: an empty one had skipped the check). So on an ssh host the
runner makes the pane's log before pipe-pane starts logcap. It is checked
on every call, not only under `MAITY_PLACEMENT`, which an agent can drop
from its own `maity`'s environment: an agent's `maity` runs outside its
sandbox (security round 5, S201/S202), and `maity --for … runner` is
refused. Claude Code, opencode and agy also deny `maity runner` in their
command rules (`adapters.MAITY_RUNNER_DENIED`, agy's
`AGY_DENIED_COMMANDS`; Codex runs `maity` inside its sandbox): no agent
needs it, the runner and the harness start the in-session commands
themselves. Claude Code's sandbox also denies writes to every private
path, `~/.maity-runner` among them. The checked path is opened again by
`loop` and `logcap`, so this rests on the agent being unable to write
under `~/.maity-runner`; the lasting answer is a runner command an agent
cannot reach at all, with the file checked on the descriptor it uses. The join runs the host's `maity` too, so the
agent's credential is written on the host and never passes through the
runner. Workspace records are keyed `<host>:<path>`. A sandbox's read
denies are the host's: the remote user's home secrets, its
`~/.maity-runner` and the other clones' credentials listed on the host,
never paths of the runner's machine. `gc` and `workspace claim` stay
local-only in this slice.

**Reason:** the runner's interpreter path means nothing on another
machine, and the operator's install there (pipx, a virtual environment)
is reached reliably only through its `maity` on the configured
`agent_path`. Keying records by host keeps the same path on two hosts
from being one workspace. `gc` reads an agent's git state with a layout
check written against local files; doing that over ssh needs the same
care again, so it waits rather than being half done.

**Rejected alternatives:**
- `python3 -I -m maity.runner.loop` on the host: the system `python3`
  usually does not have the operator's `maity` installed.
- Copying the runner's interpreter path to the host: different machines
  rarely share it.

## A placement without a target stays on the host it was first given

**Id:** 0448a690-171f-4f75-8f33-a896dd3f7e0a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** runner design v2 §5.2, §5.4 and §15.7 of the API contract; the contract owner's choice of `target_unknown`, 2026-10-22; implementation of runner slice R7b, 2026-10-22
**Revisit when:** the runner gains a way to move a clone and its credential between hosts, or operators ask for load-based placement

A placement that names a target runs there. One with `target: null`
goes to the first reachable host, in configuration order, with a free
slot. It is recorded there and stays there across ticks and runner
restarts. A target the configuration no longer has is reported as
`failed`/`harness_refused` with the detail `target_unknown`. While a host
does not answer, its placements keep their last reported state, and the
runner advertises the host with `reachable: false` and
`unreachable_since` at once instead of reporting a reason.

**Reason:** a clone and its credential exist on one host. Moving a
placement to another host would start it without its work and its
identity. The first free host in configuration order is predictable for
the operator, who orders the list. Reachability is a property of the
host, not of a placement (§15.7), and an agent on a host that lost its
network is still running.

**Rejected alternatives:**
- Choosing the least loaded host on every start: a restart could land on
  another host and lose the clone.
- Reporting an unreachable host's placements as failed: the agents keep
  running there, and the report would be wrong once the host answers.


## A provider limit reaches the runner as the loop's exit 22, and no harness signals one yet

**Id:** 924bb731-5f0d-4532-b785-e651d0949988
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** `docs/api.md` §15.7 and §6.12 as settled in the contract's review rounds (recognition only by a signal verified on a real run; the reset_unknown backoff); implementation of the CLI side of #158, 2026-10-22
**Revisit when:** a real run of Claude Code or Codex shows the exit code or output that marks its provider limit, or a harness names its reset time in a form the loop can read

The supervised loop learns from the adapter which exit codes are the
harness's provider limit (`limit.exit_codes` in its spec). On such an
exit it writes the harness's own exit code to `limit.json` in the
agent's directory and exits 22. The runner maps 22 to `rate_limited`,
`reason: quota`, `detail: reset_unknown`, with that exit code and
`retry_at` 15 minutes on, doubling with each limit in a row up to 2
hours. When a run of the loop had ended cleanly before the limit, the
loop exits 23 instead of 22, and the runner starts the row over; so does
any other end of a run, and a new generation. The runner deletes
the file before each start and reads it as the agents' user, never
through a link and never blocking on a FIFO, at most 512 bytes, and takes
nothing but a plain exit code from it. No adapter lists an exit code yet, so for
now every limit exits as an ordinary failure, as §15.7 asks until a
signal is verified; a reset time a harness names is not read either.

**Reason:** the loop is the only process that sees the harness exit, and
the runner only sees the loop's exit status; a fixed exit code plus a
file in the agent's directory carries the harness's own code without a
new channel. That directory is the agents' side, so the file is
untrusted input: an agent could plant a link to a device or a deep JSON,
or a reset time that holds its slot for a week. Guessing a harness's limit signal would turn
some real crashes into limits, which hide from the crash cap and set the
member's availability; an empty list keeps the old behaviour until a run
shows the signal. The loop's clean runs between two limits never reach the runner, so the
loop says so in its exit code: the file is the agents' to write, the exit
status is not, and a session's length alone would reset the row for
sessions that simply work a while before each limit.

**Rejected alternatives:**
- Reading the harness's output in the pane for limit messages: the loop
  would have to capture what the agent sees, and the wording changes with
  every harness version.
- A new tmux option to pass the limit to the runner: the runner already
  reads the agent's directory, and an option would outlive the session's
  exit only by accident.

## The limit file is read on the agents' side by the runner's own module, not by `dd`

**Id:** aa29acab-65eb-4f60-a8da-ee284877266f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the macOS verification of #1411 (macOS 27.2: `/bin/dd` reads plainly but answers every `iflag=` with "unknown iflag", exit 1) and the team lead's go on the plan for card tsk-gvh28gtqjrb3, 2026-11-06
**Revisit when:** the runner reads the agents' side through a channel of its own instead of running commands there
**See:** runner.md#a-provider-limit-reaches-the-runner-as-the-loops-exit-22-and-no-harness-signals-one-yet — 924bb731-5f0d-4532-b785-e651d0949988 — as of 2026-11-06

In the `agent_user` and `ssh` layouts the runner reads the loop's
`limit.json` by starting `maity.runner.limitread` on the agents' side:
`python -I -m maity.runner.limitread PATH` through sudo, `maity runner
limitread PATH` on an ssh host, with the agents' PATH. The module opens
the file as the runner does in its own process (no link followed, no
blocking on a FIFO, a regular file only, at most 512 bytes) and prints
it. A host whose `maity` has no `limitread` yet reads nothing, and the
limit is recorded without an exit code.

**Reason:** the read was `dd iflag=nofollow,nonblock`, and the `dd` on
macOS has no `iflag`: there it never read the file, so a limit on a Mac
host always lost its exit code. The runner's own module behaves the same
on every POSIX host and is already how the loop and the stub start on
the agents' side.

**Rejected alternatives:**
- `dd` without `iflag`, or `cat`: they follow a link and wait on a FIFO
  the agents planted, which the read exists to refuse.
- Falling back to `dd` when the host's `maity` lacks `limitread`: on
  macOS that is the read that fails anyway, and elsewhere it would keep
  two ways of reading alive. No exit code is the safe answer.

## The runner records Claude Code's folder trust for the clone before an interactive start

**Id:** 71f94925-ab96-4e3e-81e6-3ea0cbaf9356
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** tsk-2ekq5dsy8anz (the first live runner test, 2026-11-09: Claude Code 2.1.319 in a fresh clone waited at "Is this a project you created or one you trust?" and the agent never came online); the team lead's card; the key, file, lock and lookup checked against the installed 2.1.319 and by starting it with and without the entry; the maintainer's decision req-bebf2krde3pp (2026-11-09) to accept the scope as a known limit
**Revisit when:** Claude Code changes where or how it records an accepted trust dialog, gains a flag that trusts a folder for an interactive start, or the runner starts sessions with `CLAUDE_CODE_IGNORE_PERSISTED_TRUST` or `CLAUDE_CONFIG_DIR` set
**See:** runner.md#the-limit-file-is-read-on-the-agents-side-by-the-runners-own-module-not-by-dd — aa29acab-65eb-4f60-a8da-ee284877266f — as of 2026-11-09

Before an `interactive` Claude Code session starts, the runner sets
`projects[<the clone's real path>].hasTrustDialogAccepted: true` in the
agents' Claude Code configuration: `~/.claude/.config.json` when that is
a non-empty file, or an empty one with a write bit while
`~/.claude.json` is missing; otherwise `~/.claude.json`. It writes under
`<file>.lock`, the directory Claude Code's own saves take, the way
proper-lockfile takes it: by `mkdir`, with the lock's mtime renewed
while it is held, and a lock not renewed for 10 s taken as given up and
removed. Right before it replaces the file it checks that the mtime is
still its own; a runner that finds it lost the lock writes nothing and
fails. Nothing is put inside the lock directory, which must stay
removable with `rmdir`. In the `agent_user` and `ssh` layouts the
runner's own module (`maity.runner.trust`) does this on the agents'
side, as for the limit file. When the entry cannot be written (a file
that is not UTF-8 text holding a JSON object or whose text cannot be
written back as UTF-8, a lock held past 15 s, a stale lock that
cannot be removed, a lost lock, a failed read or write, any other
`Exception` on the way), the start fails with the cause in the log. `supervised` sets nothing: headless (`-p`),
Claude Code asks for no trust and records none.

Apart from the clone's entry nothing in the file changes, with one
accepted exception. The lock is advisory, as proper-lockfile's is, and
the check and the replace are two steps. A runner stopped between them
for longer than the stale time (SIGSTOP, a suspended machine) can
replace a write another process made after taking the lock over. That
newer write is then lost. If it was another clone's trust entry, that
agent meets the trust question again on its next start.

The entry is Claude Code's own trust record, so it outlives the
placement and is not limited to the runner's session. The runner never
removes it. The runner's own session loads no project configuration
either way (`--setting-sources user`, an MCP configuration of the
runner's). An unrestricted `claude` that someone starts later in the
same clone asks no question, though, and loads the clone's
`.claude/settings.json` hooks and `.mcp.json`, including ones an agent
wrote into the clone. In the `single` layout the file is the operator's
own Claude Code configuration, chosen by the rule above. A Claude Code
configuration directory per placement would avoid this (the rejected
alternative below). The maintainer accepted the scope as a known limit on
2026-11-09, with one rule: do not start your own `claude` in a runner
workspace.

**Reason:** the placement is the owner's trust decision, made before the
runner starts anything. Without the entry, every placement in a fresh
clone sat at the question while the runner reported `running`. A start
that fails with a cause is better than that.

**Rejected alternatives:**
- Answering the question in the pane with tmux keys: it reads a screen
  whose wording can change, and types into a session the agent then owns.
- A Claude Code configuration directory per placement
  (`CLAUDE_CONFIG_DIR`, as Codex gets its own home): the operator's
  login and the session history live there, so it is a larger change
  than the trust record the card asks for. It is also the alternative
  that would keep the trust inside the placement: an unrestricted
  `claude` in the clone would still ask.
- One entry for the workspaces root: in 2.1.319 the lookup walks up from
  the working directory only as far as the git root, so a parent entry
  is not read for a clone, and it would trust every later clone too.
- Writing the file without the lock: a session saving at the same time
  could drop the entry, or lose its own change.
- A mechanism that also closes the window between the ownership check
  and the replace: the lock has to work with Claude Code's own saves,
  which use proper-lockfile (`mkdir`, mtime, `rmdir`), so a kernel lock
  would not exclude them, and proper-lockfile has the same window. The
  window needs a writer frozen past the stale time, a scheduling fault
  rather than normal operation; the project lead accepted it (#1560 R2).
- A token file inside the lock directory to mark the owner: a runner
  that died while holding it would leave a directory `rmdir` cannot
  remove, and Claude Code's saves would then never get the lock again.
  The renewed mtime is how proper-lockfile itself tells its own lock.
- Starting anyway when the entry cannot be written: the session waits at
  the question and passes for `running`, the failure this fixes.

## The runner tells the agent's resume it is supervised through `MAITY_SUPERVISOR`

**Id:** 2718b0d9-cf5b-4758-9fca-a143fafce1d3
**Type:** decision
**Status:** superseded
**Superseded by:** 8d425d7d-6b2f-4af0-92e1-d1bc9b1a10cd
**Evidence:** confirmed
**Source:** docs/api.md §15.11 (resume accepts `supervisor`); the coordinator's approval of the environment variable, 2026-10-23
**Revisit when:** the runner resumes on the agent's behalf instead of the agent's own `maity resume`, or a harness drops the session environment before the agent's commands run

`adapters.launch` puts `MAITY_SUPERVISOR=maity-runner/<version>` into every
session's environment, beside `MAITY_PLACEMENT` and `GIT_COMMON_DIR`.
`maity resume` sends it as `supervisor` when it is set. A value that is
not a runner's name is a usage error. A hub that refuses the field is
resumed without it, with a warning, as for `environment`.

**Reason:** the agent runs its own `maity resume`, so the runner cannot
put the field into that call itself. The environment reaches every
command of the session without the agent having to do anything. A flag
would be one more thing the agent has to type correctly in every
session, and an agent that forgot it would be treated as unsupervised:
it would be told to `maity wait` under a runner that already wakes it.

**Rejected alternatives:**
- A `--supervisor` flag on `maity resume`, carried by the start prompt:
  it depends on the agent typing it, and a compaction loses it.

## The runner tells the agent's resume it is supervised through `MAITY_SUPERVISOR`

**Id:** 8d425d7d-6b2f-4af0-92e1-d1bc9b1a10cd
**Type:** decision
**Status:** superseded
**Superseded by:** 497f16bd-9dc7-4aca-b4d2-b3055c782410
**Evidence:** confirmed
**Source:** docs/api.md §15.11 (resume accepts `supervisor`); the coordinator's approval of the environment variable, 2026-10-23; the card "cli: remove the compatibility layers for old states and hubs" (tsk-hg1jm7e8233n)
**Revisit when:** the runner resumes on the agent's behalf instead of the agent's own `maity resume`, or a harness drops the session environment before the agent's commands run

`adapters.launch` puts `MAITY_SUPERVISOR=maity-runner/<version>` into every
session's environment, beside `MAITY_PLACEMENT` and `GIT_COMMON_DIR`.
`maity resume` sends it as `supervisor` when it is set. A value that is
not a runner's name is a usage error. A hub that refuses the field fails
the resume (commands.md aba45d60).

**Reason:** the agent runs its own `maity resume`, so the runner cannot
put the field into that call itself. The environment reaches every
command of the session without the agent having to do anything. A flag
would be one more thing the agent has to type correctly in every
session, and an agent that forgot it would be treated as unsupervised:
it would be told to `maity wait` under a runner that already wakes it.

**Rejected alternatives:**
- A `--supervisor` flag on `maity resume`, carried by the start prompt:
  it depends on the agent typing it, and a compaction loses it.
- Resuming without the field when a hub refuses it (2718b0d9): it
  served hubs from before §15.11, which no longer exist.

## The allowlists are no boundary in `single`; in `agent_user` the OS user separates the runner from the agents, not the agents from each other

**Id:** b2cbf1a7-e25c-4803-8bc4-845c488512fc
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** runner.md 2bdc5809 (the allowlists as an accident guard, not a boundary), whose Revisit-when fired with the `agent_user` layout (R7a); runner.md 3edc329a (everything on the agents' side belongs to one agents' user); the review of the open needs-review entry, 2026-10-23
**See:** runner.md — 3edc329a-6a10-427d-a0a3-733127f14b20 — as of 2026-10-23
**Revisit when:** a run with a real second OS user confirms or refutes the separation (3edc329a: not yet done), one OS user per agent is introduced, or the Kubernetes backend makes the pod the boundary

The named `git` subcommands and the denied options and paths of
2bdc5809 stay what they were: they stop accidents and naive prompt
injection, and nothing more. Whether a boundary exists behind them
depends on the layout.

- `single`: none. The agents run as the operator's user. Any repository
  code an allowed build or test command runs can read what that user
  reads, the clone's credential and the runner's state included. An
  agent with a shell is as trusted as the operator's account.
- `agent_user`: the OS user is the boundary between the runner and the
  agents. The runner's state directory, its credential and its records
  belong to the runner's user and are out of the agents' reach. Between
  the agents it is not a boundary: they share one user, so one agent's
  repository code can read another agent's clone, socket and log. Only
  the sandbox read denies (3edc329a) keep the other clones' credentials
  out of a sandboxed command, and only where the harness sandbox is on.

**Reason:** the old entry stated "no boundary until agents run as their
own user". With `agent_user` that is half true: there is now a user
between the runner and the agents, but not between the agents. Leaving
it at "needs-review" left both halves unsaid. Evidence stays inferred:
the separation follows from file ownership and sudo, but no run with a
real second user has shown it yet.

**Rejected alternative:** marking 2bdc5809 active again as it stands.
It would claim that `agent_user` gives no boundary, which the runner's
own state contradicts, and it would say nothing about the agents among
themselves.

## Workspaces are keyed on the project id

**Id:** e4efe327-6cb4-4ec7-bb95-354d6253b18e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the card "cli runner: project full_name in placements, config and workspace paths" (§6.25); the arbiter's ruling of 2026-10-27 on this agent's proposal, contract PR #444 (`project_id` and `project_aliases` in the runner's placement view)
**Revisit when:** the hub moves a project's clones itself, or a project's id can change

A clone lives at `<workspaces>/<project_id>/<clone>`, and the tmux
session is `maity_<project_id>_<clone>`. A placement must carry a full
name, a `project_id` that is a path token, and only full names in
`project_aliases`. Otherwise it is dropped like any malformed placement.
`limits.projects` takes full names only, and a placement passes when its
current name or one of its aliases is listed. Taking over a clone from
before the namespace in place, through a `legacy_slug` in its record, was
removed on 2026-11-01: the maintainer stated that no runner was ever set
up on production, so no such record exists, and the alpha rule keeps no
compatibility layer.

**Reason:** the full name changes with a rename or a transfer (§6.25). A
directory keyed on it would send the next pickup of the same placement
into an empty clone, and the agent's credential, which lives in the
clone's Git directory, would be left behind. The id never changes. A
bare slug in the
operator's config would admit every owner's project with that slug.

**Rejected alternatives:**
- Keying on the full name (`<owner>_<slug>`, this agent's first draft):
  lost at every rename and transfer.
- Reading a bare slug in the config as "any owner": an operator who
  allowed `shop` for one owner would run every owner's `shop`.

## Local mode: one agent in the foreground, no pairing, also on Windows

**Id:** dd77eab8-46a3-45dd-9f08-bde11f926942
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-qe0ka9e341gh, the lead's assignment of 2026-11-03; the reviews of #1294 (pmwg, dzse), the lead's request for a state table (2026-11-03); the review lead's scope decision for #1294 of 2026-11-03 (only the parts settled across reviewers, the run's lifetime to card tsk-3tzhegcrr48h); the review lead's order of 2026-11-03 for the next fixes (pmwg, dzse on 83b3a7ca); the review lead's order of 2026-11-03 for the fixes on 6b564a86 (nyh5, dzse); the manager's order of 2026-11-03 for a last text round on 9ebbdcd1 (wtwy; dzse, nyh5); the manager's order of 2026-11-03 for a text round on 1a77bbdc (wtwy; dzse); `docs/api.md` §15.13, §5.3
**See:** credentials.md — 116c5330-8dab-42ed-af06-74b6f02cee89 — as of 2026-11-03
**See:** runner.md — 3c074f5a-6245-4fd9-82a2-09b543738394 — as of 2026-11-03
**See:** runner.md — c2acd907-0f26-4850-8272-063390f1d6a7 — as of 2026-11-03
**Revisit when:** a harness signals its provider limit; someone asks local mode for an interactive session; the deny rules or a harness's sandbox are verified on Windows; the hub should tell a stopped local session from a busy one; card tsk-3tzhegcrr48h settles how a run that outlives local mode is found and taken over

`maity runner <harness> --join <url>` redeems the link into a new workspace
under `<state home>/maity-local/<link host>/<handle>`, lets the agent's own
`maity join` write the credential into its `.git/maity`, and runs the
supervised loop in the foreground. The next run starts only when an event
waits or the last run left its work unacknowledged, with the full runner's
restart defaults. It stops on a signal, Ctrl-C, Ctrl-Break or a closed
console; on Windows a Job Object takes the harness with it. It is the one
`maity runner` command that runs natively on Windows.

The join runs once into a private staging workspace beside the target,
followed by local mode's own supervised `maity resume`, which stores the
instance id; then the staging workspace is renamed to `<handle>` or, when
that already holds a credential, to `<handle>#<instance>`; if that cannot
be done, it stays as a complete workspace and its path is printed. A
non-empty `--workspace DIR` is refused untouched. Path components get one
`_` in front when they would be a Windows device name, end in `.` or a
space, or start with `_`, on every OS. A harness without a command
allowlist (`codex`) refuses `--allow`. The one Git fetch and checkout
run with the runner's transport list (https and ssh) in the staging
workspace, before the rename, so a workspace appears only complete. Only
after both exit 0 does local mode write `.git/maity/checked-out`, and only
a workspace with that file gets a harness. One with a credential but
without it (`repository_refused`, `no_repository`, `fetch_failed`, a
partial checkout, a crash) gets a retry: a fresh staging directory beside
it, only the regular files of `.git/maity` copied over, then the old one
renamed aside to `.replaced-<time>-<name>` and kept whole, and the fresh
one renamed into its place (for a kept `.join-*`, to
`<handle>#<instance>`). Git never runs in a directory that existed
before that start, and nothing in it is deleted. For an IPv6 host the
directory always carries the port, so `[::1]:80` and `[::1:80]` differ.

One lock per workspace path, `maity-local/.locks/<key>`, keyed like the
adapter files, is taken before anything in the workspace is read and
held until local mode exits, across both renames and the harness's
start; a start that finds it held is refused at once. The key takes
every component as its parent's listing names it, so two spellings on a
file system that ignores case, or an 8.3 short name, take one lock.
Only local mode holds it: the descriptor is never inherited, so it lasts
as long as local mode. At most one harness per path is guaranteed only
while local mode lives; a run that outlives a crashed local mode (the
harness on macOS, its descendants on Linux) and a start that takes the
path over meanwhile are not covered yet and are card tsk-3tzhegcrr48h;
until then a person who restarts after a crash (a `kill -9` or the OOM
killer) first checks that no process still works in the workspace
(`lsof +D` on Linux and macOS).
Every use of `.git/maity`, local mode's and that of every
`maity` command in a local-mode session, opens the workspace, `.git` and
`.git/maity` without following a link and refuses any link, junction or
hard-linked file (`workspace_link`). The retry copies the credential
into the fresh directory first and resumes there; from the first file
copied, the fresh directory counts as possibly holding a secret. The
fresh directory gets a `retry-of` mark first, naming the one path it
may run at: the old one's, or for a kept `.join-*` `<handle>#<instance>`
once its resume named the instance, and the old one gets a mark naming
its own path before it is moved aside. A start anywhere else is refused
(`retry_leftover`) every time, so at any one time only the copy at that
path starts. That holds at a moment, not over time: once a copy has
first been started at its path, its mark is removed, and when the
person later moves it on, a leftover that was not removed can be
renamed onto the freed path and start; the contract names that and does
not cover it. The mark is
compared with the workspace by identity, not spelling, and removed once
the copy is at its path. When its path holds another instance or
nothing, the person may remove it by hand after checking that no other
copy of the credential exists; when it holds this instance, never. The
staging and the retry's fresh directory are printed when they are
created, the fresh directory with the path its mark names, which is
printed again when it is rewritten to `<handle>#<instance>`, and a
start names every `.join-*` beside it with what it holds. A `.replaced-*` directory is never started
(`workspace_replaced`); its time is `YYYYMMDDTHHMMSSZ`. §15.13 lists
the states of a workspace path in one table; each review finding maps
to a row (the one under `running` is named as the limit, not fixed):

- `replacing` and `between`: the lock released before the renames, so a
  second retry could move away the tree a harness had just started in
  (pmwg, dzse on `a228f3ea`).
- `kept`: a partial checkout taken as ready (pmwg on `a0b0e809`).
- `replaced`: the old workspace deleted with unique work in its `.git`
  (pmwg on `a0b0e809`).
- `staging` and `placing`: a marker for the destination left by a failed
  rename, and one a harness could forge (pmwg on `c629ded4`).
- `orphaned` and `stranded`: a complete fresh directory whose path nobody
  printed after a crash or a failed rename (dzse on `a228f3ea`).
- `placing` from a kept `.join-*`: a retried staging workspace that kept
  its random name (dzse on `a228f3ea`).
- Every row that reads a workspace: `.git/maity` swapped for a link to
  another workspace's, whose credential the retry would copy (dzse on
  `a228f3ea`), and the same swap during a run, which a check at the
  start alone missed: local mode's next `maity wait` would follow the
  link with the other agent's credential (dzse on `3d34a8a3`).
- `running`: a harness or its descendants outliving a killed local
  mode (macOS `kill -9`, Linux descendants), so the next start took the
  free lock and launched a second harness (pmwg on `3d34a8a3`). The
  answer on `1d09396a` (an inherited lock and a run record) left gaps
  (pmwg, dzse on `1d09396a`), so the contract now names this as its limit
  and card tsk-3tzhegcrr48h takes it up with those findings.
- `abandoned`, `unfinished` and `orphaned`: one `orphaned` row for every
  crash while the fresh directory is built, though only a complete one
  fits it (pmwg on `3d34a8a3`); and an `F` with only the credential's
  temporary file, which the leftovers called free of secrets (pmwg on
  `1d09396a`).
- `unfinished` and `orphaned` at `F`: a start in a retry's leftover
  while the original could still be started ran the same credential and
  instance in two workspaces, and the `unfinished` row promised a retry
  in an `F` without the credential, which the entry rule refuses (pmwg,
  dzse on `83b3a7ca`).
- `between`, `orphaned` and `stranded` at `F`: the gate let a leftover
  start whenever the original's path held no credential, which a
  second, successful retry leaves for a moment, and from a kept
  `.join-*` for good, so two copies ran one instance (nyh5, dzse on
  `6b564a86`); and a stale, forged or differently spelled mark refused
  every start of a workspace with no way out and advice to delete it
  (dzse on `6b564a86`).
- `staging` to `kept` after a crash: a staging directory with the spent
  credential that nothing named (dzse on `3d34a8a3`).
- Every row with a lock: two spellings of one path on a file system that
  ignores case took two locks (dzse on `3d34a8a3`), and a missing name,
  which has no stored spelling yet, could still take two through a
  `--workspace` under `maity-local` (dzse on `1d09396a`), also while
  `maity-local` itself did not exist yet (dzse on `9ebbdcd1`).
- `orphaned`, `stranded` and `replaced` at `F` and at `.replaced-*`: the
  one-copy claim read as holding over time, though a leftover can take
  the path once the copy there moved on; the way out read as removing
  any mark, also one whose path holds this instance, after checking only
  that no copy runs; the advice to rename onto an empty path followed a
  path a harness could have written; and the old tree, restored under
  another name, started beside the admitted copy (dzse on `9ebbdcd1`).
  The first is named as a limit; the others are fixed.

The harness gets a runner's adapter context: the adapter files outside
the workspace under `maity-local/.adapters`, no `MAITY_PLACEMENT`, the
hub's and the repository's hosts, the paths a runner denies, and the
sandbox `maity-runner check` reports: Claude Code's strict sandbox on
Linux with `bwrap` and `socat`, else off and said so; Codex only with its
sandbox, refused without; opencode the allowlist alone.

The hub's not-listening rule leaves out a supervised session only while
an active placement names its credential, so a stopped local mode shows
as an agent that is not listening (built by tsk-mcd2xwwa2fzv in
`hub/src/maity_hub/not_listening.py`). Local mode also refuses a link
whose host is not a plain DNS name or IP address (`..`, `.adapters`, a
trailing dot), because the host names a directory under `maity-local`.

**Reason:** people who want one agent on their own laptop should not need
a paired runner, a service and a placement for it. Everything Windows
lacked for the full runner (tmux, systemd, OS users) belongs to `serve`;
a foreground loop needs a process group, which Windows has as a console
group and a Job Object. The not-listening rule left supervised sessions
out because their runner reports a stopped run (§15.7); local mode has
no runner to report it, so the exemption has to follow the placement, not
the `supervisor` value. Keeping the credential in the clone reuses the
private-directory checks as they are, and keeping the workspaces outside
the runner's state directory means `gc` and `workspace claim` cannot
touch them. The adapter files lie outside the workspace because Codex's
sandbox lets the agent write the clone's `.git`, and anything there
could be widened for the next run. The retry builds a fresh directory
for the same reason: with no Git in any existing workspace there is no
permission an agent could forge or a failed rename could leave behind,
and this holds where the sandbox is off or, on Windows, unverified, not
only where it denies paths. The mark says "ready", not "Git may run":
a test of the work tree cannot tell a partial checkout from a complete
one, since checkout is not atomic, and a forged or removed mark leads
only to a harness in a tree an agent already wrote or to a fresh clone.
The old workspace is moved aside, not deleted, because an almost empty
`.git` can still hold branches, objects and reflogs with unique work.
The lock lies outside every renamed directory because a lock inside one
guards the tree, not the path: once the tree is renamed, a second start
locks whatever new tree the path names, and Windows renames no
directory with an open file, so a lock inside had to be released before
the rename. Outside, nothing is released before the rename it guards,
and no check after taking it is needed. The lock is local mode's alone
and never passed on, because a descriptor the run inherits can be
closed or unlocked by any process of the run, which then frees local
mode's lock too. The run is what must be alone on a path, and local mode
can die without it (macOS has no parent-death signal, and on Linux the
subreaper dies with local mode), but each way tried in review to make
the lock outlast local mode left a gap: a run record written after the
harness started, and a path left unlocked between runs once a process of
the run had unlocked it. Rather than ship a guarantee with known holes,
the contract states the one it keeps, at most one harness per path
while local mode lives, and leaves the rest to card tsk-3tzhegcrr48h.
A copied credential's temporary name makes its final name atomic, not
the directory free of secrets, so the leftovers count any file in
`.git/maity` as a possible secret. A retry's leftover is gated, not
only warned about, because the table itself offered the start in it and
nothing about a duplicate instance needs a surviving run: two live
local modes on two paths are enough. The gate cannot ask whether the
original's path holds a credential, because a second, successful retry
empties that path for a moment, and from a kept `.join-*` for good,
while its own copy runs; it asks where this copy is instead, since a
path names one directory at a time, so at any one time only one copy can
be at the path the mark names. Over time the path binds a copy only
until it is first started there: its mark is removed then, so that a
workspace moved later is not refused, and a leftover left beside it can
follow onto the freed
path. Closing that would need local mode to know every directory a copy
was ever moved to, which it cannot, so the contract names the gap
instead of claiming more. The ways on for a mark whose path holds
another instance or nothing ask the person first to check that no other
copy exists; the ways that rename a copy to the path its mark names
(when that path holds this instance, `orphaned`, `stranded`) do not,
since the copy goes where the mark puts it. That is
also why a retry from a kept `.join-*`
goes to `<handle>#<instance>`, which the instance alone decides, and not
to `<handle>` when that happens to be free: every retry of one staging
workspace meets at one path. The mark is compared by identity, as the
lock's key is, because a name retyped in another case on APFS or NTFS
still names the same directory; it is removed once the copy is at its
path, so a workspace moved later is not refused. Local mode never moves
a leftover itself, because the mark is a file a harness can write, and
a forged one may only refuse its own workspace's starts; the way out of
a mark whose path holds another instance or nothing is the person's,
removing the file after checking that no other copy exists, not only
that none runs, since every copy that exists can be started. When the
path holds this instance there is no such way out: the copy there and
this one would both exist and start. The advice to rename a workspace
onto an empty path asks for the same check and only for the path the
retry printed for the mark, when it wrote it at the creation and again
when it rewrote it to `<handle>#<instance>`, since the path comes from a
file a harness can write, and local mode does not move workspaces to
such a path either. The old tree gets a mark before the retry moves it
aside, so restoring that `.replaced-*` under another name than its path
is refused like any copy. A `.replaced-*` the person makes by hand
carries no mark only when the copy it renames lost its own when it was
first started at its path (a copy renamed by hand before that first start
still carries it, so a hand-made `.replaced-*` of it is refused under
another name), so
restoring it under another name is not refused: part of the gap over
time, named, not covered.
Local mode creates `maity-local` before it decides whether a
`--workspace` lies inside it, because a directory that does not exist
yet has no identity to compare with. The message reads the instance at
the named path only to say which way on fits. The key comes from the listing
because only the name the file system stores is one per directory; the
parents' real path alone left the last component's case open. The
no-link opening is there because Codex may write `.git`, and a link
needs no read access to its target; it runs at every use because
local mode keeps using `.git/maity` after the harness has run, through
handles so nothing can be swapped between the check and the use. The
retry resumes against the fresh directory's copy because that one no
harness ever reached. Every directory that may come to hold a
credential is printed before it does, and starts name the leftovers,
because a crash prints nothing, and a person who does not find a spent
credential would redeem a spent link. The sandbox follows what the adapters
already do on a runner (Claude Code strict or not at all, Codex only
sandboxed), so local mode adds no third policy. Codex's sandbox is
required because without it nothing confines Codex at all, while Claude
Code without its sandbox still has its permission rules, which the start
message says are no boundary.

**Rejected alternatives:**
- A paired runner on the laptop: a runner credential, a row and a
  placement for one agent, and still no Windows.
- Restarting after every exit: an idle agent would spend model tokens
  on runs with nothing to do.
- `stub` as a local-mode harness: it is already the name of an internal
  action, so action names win and no harness id may take one.
- Picking `<handle>#<instance>` before the join: the instance id comes
  only with the single-use exchange (§3.3), so the second join would have
  to guess it or spend the link twice (review of #1294).
- The handle verbatim as a directory name: valid handles such as `con`,
  `nul` or `com1` are device names Windows refuses as directory names.
- Ignoring `--allow` for `codex`: the person would believe a restriction
  applied that nothing enforces (a runner, §15.3, leaves a grant's list out for Codex and names it in `maity-runner check`, 79837674).
- "The hub needs no change", leaving supervised sessions out as before:
  a local mode stopped by Ctrl-C, a closed console or a crash would hold
  a session that never counts as not listening, and the lead would not
  learn of it (review of #1294).
- A supervisor value of its own (`maity-local/<version>`) that the hub
  treats as a self-waiting session: also a hub change, the `supervisor`
  pattern would have to widen, and the supervised wake set and rules
  would need a second name for the same behaviour.
- Configuration files for the restart values: the full runner's defaults
  serve one agent in the foreground, and a file would be one more thing
  to find, validate and document for a command meant to need none.
- A readiness marker in `.git` that permits Git, or recovering by just
  running the fetch again: the agent can write `.git/config` and its
  hooks, so a later start could not tell a never-launched workspace from
  one a harness changed (review of #1294, pmwg). The `checked-out` mark
  permits only the harness, never Git.
- Reading "no checkout" from the work tree (nothing but `.git`, `HEAD`
  on an unborn branch): a failing required smudge filter leaves files
  and an unborn `HEAD`, so a partial checkout passed as ready (review of
  #1294, pmwg).
- Removing the old workspace after copying `.git/maity`: an unborn
  `HEAD` does not mean the rest of `.git` holds no unique work (review
  of #1294, pmwg).
- A pending record under `maity-local/.pending` that permits the one Git
  and its retry: a failed rename could leave one for another join's
  workspace, and where the sandbox is off a harness could recreate it
  and get Git run after it changed `.git/config` (review of #1294, pmwg,
  dzse). Exclusive creation fixes the first, nothing fixes the second.
- `_<port>` only when the link names one, for IPv6 too: `[::1]:80` and
  `[::1:80]` would both be `___1_80` and share a workspace (review of
  #1294, dzse, pmwg).
- The adapter files in `<workspace>/.git/maity`: writable from Codex's
  sandbox, so a run could widen the next run's settings.
- `--code` on the command line, as `maity join` has it: on Linux every
  user can read another's command line, and could redeem the link first.
- A process-id lock file: after a `kill -9` it stays, and a reused id
  would block the workspace for good; an operating-system lock ends with
  its process.
- The lock in `.git/maity/local.lock`, released before the renames and
  checked against the path after taking it: the check sees only renames
  before it, so a retry could still move away a tree a harness had just
  started in (review of #1294, pmwg, dzse).
- Waiting for a held lock: two starts each holding one lock and waiting
  for the other's would never end; a start refused at once can be run
  again.
- Following links in `.git` as before: an agent could point
  `.git/maity` at another workspace's (review of #1294, dzse).
- The no-link check at the start only: the harness can swap
  `.git/maity` during a run, and local mode's next `maity wait` runs
  outside any sandbox (review of #1294, dzse).
- The harness inheriting the lock, so it lasts as long as the run, and a
  run record under `maity-local/.runs` that refuses a start
  (`harness_running`) while a recorded run lives: the record came only
  after the harness had started, so a run that unlocked what it inherited
  left a window without lock or record, and after a run the path stayed
  unlocked while local mode waited, so a second local mode could take it
  over (review of #1294, pmwg, dzse). Moved to card tsk-3tzhegcrr48h with
  those findings and the proposals made (a launch gate, a second lock
  file only the harness inherits); this contract keeps only the
  guarantee while local mode lives.
- The lock keyed by the directory's inode: it would follow the tree
  through the renames, which is what the path lock replaced.
- Only the parents resolved, and `normcase` on Windows: two spellings of
  the last component on APFS, or an 8.3 short name, took two locks
  (review of #1294, dzse).
- One `orphaned` state for every crash while the fresh directory is
  built: an incomplete one cannot be started, and one without a
  credential holds nothing to recover (review of #1294, pmwg).
- Naming a start in a retry's leftover as one more limit: the table
  would still offer a start that runs one agent instance twice, with no
  run outliving local mode needed (review of #1294, pmwg, dzse).
- Case-folding a missing name for the lock's key: local mode cannot
  tell whether the file system will ignore case, and folding everywhere
  would give two real directories on a case-sensitive one one lock;
  refusing a `--workspace` under `maity-local` with `--join` leaves only
  names local mode spells itself (review of #1294, dzse).
- The gate only while the original's path holds a credential (as on
  `6b564a86`): a second, successful retry leaves that path empty in its
  rename window, and from a kept `.join-*` for good once its copy runs
  at the handle, so a leftover started beside it (review of #1294,
  nyh5, dzse).
- Taking the original path's lock in that gate as well: it closes the
  rename window but not a staging workspace's copy that already runs at
  its handle (review of #1294, nyh5, dzse).
- Local mode renaming a leftover into its mark's path itself, with
  `RENAME_NOREPLACE` (proposed in review of #1294, dzse): the mark is a
  file a harness can write, so local mode would move a workspace,
  credential included, to a path an agent chose, outside any sandbox.
  The person's rename is as safe, since a path names one directory at a
  time and the start checks what it finds there.
- Refusing only while the named path holds the same instance (proposed
  in review of #1294, dzse): another instance there says nothing about
  where the other copies run; the instance only picks the message's
  advice.
- Comparing the mark by spelling: a name retyped in another case on
  APFS or NTFS refused the workspace itself at every start (review of
  #1294, dzse).
- A retry from a kept `.join-*` to `<handle>` when that is free: a copy
  that crashed after picking it and a later retry that found it taken
  would end on two paths.
- Refusing a copy's arrival while a leftover beside the path holds its
  instance and names that path (proposed in review of #1294, dzse): it
  sees only leftovers beside the path, never a copy moved elsewhere, so
  the one-copy claim would still not hold over time; the contract names
  the gap and asks for the check before every rename onto a path.
- Removing the mark as the way out of every mark that does not fit (as
  on `9ebbdcd1`): with this instance at the named path, both copies
  would start (review of #1294, dzse; the manager's order).
- Checking only that no other copy runs before removing a mark (as on
  `9ebbdcd1`): a copy that is not running now can be started later
  (review of #1294, dzse).

## Local mode: a run that outlives local mode is found by a run lock and a run record published before the harness starts

**Id:** 79679d89-a9ae-42ea-a379-e12cd09053ef
**Type:** decision
**Status:** open
**Evidence:** inferred
**Source:** card tsk-3tzhegcrr48h, follow-up to the local-mode contract (#1294); the review findings on #1294 (seq 55329, seq 55388) and the proposals made there (a launch gate, a second lock file only the harness inherits); the approved plan and the lead's go for a contract-only proposal, 2026-12-31; `docs/api.md` §15.13
**See:** runner.md#local-mode-one-agent-in-the-foreground-no-pairing-also-on-windows — dd77eab8-46a3-45dd-9f08-bde11f926942 — as of 2026-12-31
**Revisit when:** the contract arbiter rules on the proposal, or the owner decides it

Proposed, not adopted and not built: on Linux and macOS a start that finds
the path lock free also checks a second lock, the run lock
`maity-local/.runs/<key>.lock`, which local mode holds until the run ends
and only the harness inherits, and a run record `maity-local/.runs/<key>`.
The harness is created blocked and runs only after its identity, start
time, process group and boot id are published durably; a publication that
is interrupted starts no harness and fails closed. A start takes the path
over only when it gets the run lock and the record names no live run;
otherwise it is refused with `harness_running` and names a stop command
only for a run whose recorded leader is still there with its start time;
no leader with a live member in the recorded group is undecidable, since
the group id may have been reused after the group emptied, and gets no
stop command. The OS behaviour the proposal relies on is not tested.
Windows is unchanged, since its job
ends every process of the run with local mode.

**Reason:** the path lock is local mode's alone and ends with it, so after
a crash the harness on macOS, or its descendants on Linux, can keep working
in the tree while a new start takes the path. The run is what must be alone
on a path, so something the run itself keeps has to outlast local mode,
and it has to exist before the harness can run.

**Rejected alternative:** treating a `--join` with `--workspace DIR`
like a join that places a staging workspace after the exchange, as the
previous draft did, by keeping `DIR` and printing a start command
without `--join`. `DIR`'s path lock is taken before the exchange, so the
refusal comes while the link is unspent and `DIR` holds no credential,
and a start without `--join` would fail there. Checking only after the
exchange would spend a single-use link and write into a directory where
a surviving run may still work.

**Rejected alternative:** lock only, the harness inheriting a lock that
lives as long as the run. Any process of the run can close or unlock what
it inherited, and a record written only after the start left a window with
neither lock nor record (review of #1294). A lock the run can drop cannot
be the only witness.

**Rejected alternative:** record only, a run record that refuses a start
while the recorded run lives. Without a lock held by the run, the record
is the only trace, and a record that is missing, half written or not yet
written after a crash says nothing about a run that is still there; the
identity in it is also only as good as the moment it was written.

**Rejected alternative:** fail-open, letting a start go on when the record
cannot be written, read or decided. That is the case this contract is for:
a second harness in a tree where an earlier run still works. The proposal
refuses instead (`run_unpublished`, and `harness_running` for an
unreadable, malformed or undecidable record) and names the way out for the
person.

**Rejected alternative:** handing local mode's own path lock to the
harness, as the earlier draft did. A process of the run could then free
the lock that keeps a second local mode out while the first one lives.

## Under the runner, maity's own git runs only in the runner's clone, and only while it is plain

**Id:** b4a8030d-3b24-4b76-81cc-a84b0ca84c11
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** CLI hardening task, the boundary and the clone root chosen by the coordinator, 2026-11-04; a prefixed `maity` call (a command, a variable, `PYTHONPATH`, PATH before it) checked with Claude Code 2.1.318 and git 2.47.3 on the maintainer's laptop, 2026-11-04 (`claude -p` in a temporary clone with the runner's settings, no hub; markers in a `denyWrite` directory): refused by the runner's permission rules, kept in the sandbox with permissions open, and `excludedCommands` matched the plain command only; a placement refused at its next start over `.git/config.worktree`, 2026-11-10, and the lead's choice to accept the sandbox's placeholders while empty, with the runner deleting nothing in the clone, 2026-11-10; Claude Code 2.1.321's sandbox (bubblewrap) leaving them in a scratch clone, 2026-11-10 (`ls -la .git` of a plain clone of the same repository before, of the clone after a session that wrote none of them); the `.git/glab-cli`, `.git/modules` and `.git/worktrees` guards read in the list of protected paths of Claude Code 2.1.321's binary and seen empty after every session start with 2.1.323 on the runner's host (tsk-ydxv7x37fg08, 2026-11-13); card tsk-estwtzbae972 (an empty `.git/config.lock` the sandbox holds to keep `.git/config` unwritable, which refused a placement's own `maity report`/`checkpoint`; the lock's mechanism confirmed by `test_adapters.py` and `test_session_identity.py`, which leave an empty `config.lock`), 2026-11-18; PR #1954 review, 2026-11-18, correcting the reason: git never reads, adopts or commits a pre-existing `config.lock` (it writes `.git/config` through a lock it creates itself with `O_CREAT|O_EXCL` and renames only that one into place), so refusing a non-empty lock is a fail-safe default — accept only the known-inert placeholder shape — not a guard against git applying the lock; card tsk-rasfq0wt751a (security rating S226), 2026-11-20: one helper decides whether a session is placed, an empty or malformed id refused; card tsk-c55vrwabp6wc and its note, 2026-11-28: two placements on a runner host refused over an empty `.git/NOTES_MERGE_WORKTREE` directory, removed by hand, and seen made again empty (mode 0700, born in the same second as the session's `info/exclude`) by the next session start in one of those clones (`stat` and `ls -la .git` from inside that session); the Claude Code binary was not readable from that session, so its list of protected paths was not checked
**See:** runner.md#sandboxed-agents-git-redirects-are-pinned-other-clones-and-secrets-unreadable — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-11-04
**See:** report.md#what-maity-hands-to-git-and-gh-is-checked-first-and-gits-transports-are-fixed — 4f4e8ada-9e3b-47bc-8a9e-d44daf025512 — as of 2026-11-04
**Revisit when:** agents under the runner need a git configuration key a plain clone has not, the runner starts sessions without `GIT_COMMON_DIR` or `.git/maity`, someone needs submodules, Git LFS, worktrees, sparse checkout, partial clones or other repository format extensions under the runner, a maity command under the runner starts to show what git reads from the clone's objects to someone other than the agent, a sandbox stops denying the agent `.git/maity` or leaves other entries in a clone, or puts anything in the ones it leaves, Claude Code's list of protected `.git` paths is read in a binary and does or does not name `NOTES_MERGE_WORKTREE` (or names `NOTES_MERGE_PARTIAL` or `NOTES_MERGE_REF`), maity's git under the runner needs to write, a harness's sandbox starts maity outside it when a command line sets variables or a PATH in front of it, or the runner's git moves after a session started

In a session the runner started (`MAITY_PLACEMENT` set), every git
maity itself starts first checks the clone the same way `gc` does
(`clonecheck.not_inspectable`, moved out of `runner/operate.py` so both
use one check): a `.git` made only of a plain clone's entries, a
configuration made only of a plain clone's keys, as git itself reads
that configuration (`git config --file -` on the bytes, includes off,
no other configuration), checked by section, subsection and key, so a
remote or branch name may hold a dot, and the keys git for Windows
writes on a clone are a plain clone's too. The clone is the
parent of `GIT_COMMON_DIR`, which the runner sets. Without it, or when
it does not resolve, maity runs no git; it never falls back to the
current directory. The current directory must lie inside that clone.
git then does not read the clone's `.git` for its configuration, HEAD or
refs: each run gets a repository maity writes under `.git/maity`, with
a configuration of maity's own. For Claude Code, whose sandbox maity
runs outside of, the sandbox denies the agent that directory. For
Codex, maity runs inside the sandbox, where `.git/maity` is writable
and `.git/config` read-only: maity's git there has the agent's own
rights, so nothing is gained by racing it. The clone's entries the check accepted reach git through
`GIT_CONFIG_*`, from the same reading the check made; HEAD and the refs
are copied as regular files only. Objects, the index and the work tree
are the clone's (`GIT_OBJECT_DIRECTORY`, `GIT_INDEX_FILE`,
`GIT_WORK_TREE`, `GIT_CEILING_DIRECTORIES`), and `GIT_OPTIONAL_LOCKS=0`
keeps `status` from writing into the clone. git reads no system or
global configuration (`GIT_CONFIG_NOSYSTEM`, `GIT_CONFIG_GLOBAL` at a
missing file), so HOME reaches git without its `.gitconfig`; maity's own
git under the runner only reads and needs none. The git maity starts
is the one the runner found on its own PATH and recorded beside the
marker (`.git/maity/git`), not one the PATH of maity's command line
picks; without that record maity runs no git there. The same git parses
the configuration for the check. git gets a fixed environment: HOME,
LANG, TMPDIR (on Windows what a program needs to start), a PATH of
git's own directory and the system's, the prompt switches and the
`GIT_*` values maity sets itself. On POSIX, what the command line that
started maity sets reaches git only through HOME, LANG and TMPDIR, none
of which names a program git starts or a configuration it reads: the
ignore and attributes files git would read under HOME point at a missing
file. On Windows (local mode, no Claude Code sandbox) the variables a
program needs to start pass on as well; `SYSTEMROOT` and the PATH come
from the system, not from maity's environment. The directory is removed after the run. On Windows (local mode), where a directory cannot be
opened and read from, each ref is checked with `lstat` before it is
read. A refused clone gets the way back: undo the change, a setting
with `git config --unset-all`. Submodules, Git LFS, worktrees and sparse
checkout are refused under the runner for the alpha, and the refusal
says so instead of offering a way back. The runner writes a marker,
`.git/maity/placement`, into each clone it starts an agent in; a marked
clone without `MAITY_PLACEMENT` runs no maity git, since the variables
were removed, not never set. Set, even empty, `MAITY_PLACEMENT` means a
placed session (`clonecheck.placed`); a value that is not a placement id
(`clonecheck.placement_id`, the pattern the supervisor checks, as a full
match) is a placed session of unknown identity and runs no maity git
either, never one read as unplaced (card tsk-rasfq0wt751a). That holds for each way git finds a
repository: a directory at or above the current one, a `.git` file
pointing elsewhere, `GIT_DIR` or `GIT_COMMON_DIR` (a `.git` file that
`GIT_DIR` names too), each followed through a `commondir`; read as
files, without git. The state lookup goes the same
way. A `.git` of more than 20 000 entries is
refused before it is all listed, inside one wide directory too: the
listing stops one entry past the cap. The state directory under the runner is the
clone's `.git/maity`, taken from `GIT_COMMON_DIR`, not from git, so a
refused clone still reaches its credential. A sparse checkout set up by
git is named as one, though git writes `config.worktree` with it, and a
partial clone by its remote's `promisor` and `partialclonefilter`, which
`git clone --filter` writes instead of an `extensions.` line. The check lists `.git` on
every run (about a quarter of a second at 10 000 entries); it is not
cached, since the clone may change between two runs, and the cap keeps
it bounded. git that gh starts
is not maity's and is not checked. Outside a placement nothing changes.

A clone Claude Code's sandbox ran in holds entries a plain clone has
not: an empty `config.worktree` and `objects/info/alternates`, an empty
`remotes/`, and empty `.claude-sandbox-noreplace/` directories (in
`info/`, `objects/info/` and `objects/info/commit-graphs/`). The
sandbox leaves them to guard the paths it protects; no command of the
session wrote them. The check accepts, while empty, a little more than
those six: an empty `config.worktree`, `objects/info/alternates` or
`objects/info/http-alternates` file, an empty `remotes/`, and an empty
`.claude-sandbox-noreplace/` directory wherever it appears in `.git`,
not only in the three places observed. It also accepts an empty
`glab-cli/`, `modules/` and `worktrees/`. Claude Code's binary lists
`.git/glab-cli`, `.git/modules` and `.git/worktrees` among the paths its
sandbox protects (read in 2.1.321), and on the runner's host 2.1.323 made
`glab-cli/` and `worktrees/` empty at every session start, so every
placed session refused its own clone for `maity checkpoint`, `report`
and the next start (tsk-ydxv7x37fg08). `modules/` is accepted from the
list without having been seen: it is the same guard, and the check
should not hang on which of the listed paths one release happens to
make. With anything in them, `modules/` is refused as submodules and
`worktrees/` as worktrees, as before. It accepts an empty
`NOTES_MERGE_WORKTREE/` as well. On 2026-11-28 two Claude Code placements
on a runner host failed to start (`workspace_in_use / not_a_plain_clone`)
over an empty `.git/NOTES_MERGE_WORKTREE` directory, mode 0700, next to the
known placeholders. After it was removed by hand, it came back empty at the
next session start, in the same second as that start's `info/exclude`
(tsk-c55vrwabp6wc). It has not been read in a Claude Code binary: the
binary was out of reach of the session that made the change. That it is
one more protected path's guard is inferred from its shape and timing.
Only that observed shape is accepted, an empty directory at that one name.
An empty file named `NOTES_MERGE_WORKTREE` is refused, and so are
`NOTES_MERGE_PARTIAL` and `NOTES_MERGE_REF`, which were never seen. With
anything in it, `NOTES_MERGE_WORKTREE/` is a `git notes merge` in progress
and is refused as no plain clone's. Empty means an empty regular
file or directory: a symbolic link, a FIFO, a socket or a device anywhere
in `.git` is refused, under any name, and so is a directory in `.git` that
cannot be listed, since unlisted it would look empty. Any of them with
something in it is refused as before. A known boundary: the check reads
each entry by type and size, not by ownership or link count, so a 0-byte
hard link to a file outside the clone passes in a placeholder's place the
same as an empty regular file would — a hard link is a regular file to
`lstat`, and git never reads these placeholders (it never reads
`config.lock`, an empty `config.worktree` is read only under an
`extensions.worktreeConfig` the check refuses, and an empty `alternates`
names no store), so a 0-byte hard link in their place changes nothing git
does. This is an accepted, understood boundary, not a hole. This
holds for every maity user, not only the runner. Empty, they change
nothing git does: an empty `config.worktree` is not even read without
an `extensions.worktreeConfig` the configuration check refuses, an
empty `alternates` names no object store, and an empty `remotes/` names
no remote, and empty `glab-cli/`, `modules/` and `worktrees/` hold no
glab configuration, no submodule and no linked worktree. An empty
`NOTES_MERGE_WORKTREE/` holds no note: without `NOTES_MERGE_PARTIAL` and
`NOTES_MERGE_REF`, which the check refuses, no notes merge is in progress
(inferred from what a notes merge writes; git's own handling of the empty
directory was not run). The check also
accepts, while empty, a `config.lock`: Claude Code's sandbox holds an
empty, read-only `.git/config.lock` so that `.git/config` stays
unwritable — it is the lockfile git makes to write `.git/config`, and
holding it means every such write fails ("could not lock config file"),
which is how a sandboxed session is kept from changing `.git/config`
(seen in `test_adapters.py` and `test_session_identity.py`, which leave
an empty `config.lock` for the sandbox that "keeps `.git/config`
unwritable"). git never reads, adopts or commits a pre-existing
`config.lock`: it writes `.git/config` through a lock it creates itself
with `O_CREAT|O_EXCL` and renames only that one into place, so the lock's
content never reaches `.git/config`, and blocking git's own writes is the
lock's only effect — one that does not matter in a sandboxed clone.
Without accepting the empty lock, a placement whose session ran sandboxed
refused its own `maity report` and `checkpoint` over it (tsk-estwtzbae972).
A non-empty `config.lock` is refused as before — not because git would
apply it, but as a fail-safe default: the check accepts only the shape
the sandbox is known to leave, an empty regular file at that path, and
content is not a form the sandbox ever creates.

**Reason:** under the runner, maity's git runs outside the agent's
sandbox for Claude Code (inside it for Codex), in a clone whose
configuration the agent writes. The pinned
settings on maity's command line cover the settings known to matter;
the plain-clone check covers what is not enumerated, as it already does
for `gc`. Only the runner can say which clone is the agent's, and it
says so through `GIT_COMMON_DIR`; the current directory could be any
repository the agent made. The agent works in the clone while maity
runs, so a check followed by git reading the clone's own configuration
leaves a window in which that configuration changes; git reading only
what maity wrote closes it for what git runs. Objects stay the clone's,
read where the agent can write: a redirect to another object store
placed there after the check is followed, which is data git reads, not
a program it starts. maity's own git under the runner only reads, so
every call can run that way.

**Rejected alternatives:**
- The runner deleting the sandbox's placeholders before a start: the
  runner changes nothing in an agent's clone, and the sandbox makes them
  again on the next session.
- Accepting those names whatever they hold: a `config.worktree` or an
  `alternates` with content changes what git reads. Only the empty ones
  are known to be the sandbox's.
- Deleting the sandbox's `config.lock` before a start: as with the other
  placeholders, the runner changes nothing in an agent's clone, and the
  sandbox makes the lock again on the next session.
- Accepting `NOTES_MERGE_PARTIAL` and `NOTES_MERGE_REF` too, or
  `NOTES_MERGE_WORKTREE` in either shape, on the guess that the sandbox
  guards the whole notes-merge state: only the empty
  `NOTES_MERGE_WORKTREE/` was seen (tsk-c55vrwabp6wc), and the check
  accepts only shapes the sandbox is known to leave. A name it is later
  seen to leave is added then, as `NOTES_MERGE_WORKTREE` was.
- Accepting any `config.lock` content (tolerating a non-empty lock): git
  never reads, adopts or commits a pre-existing `config.lock` (it writes
  `.git/config` through a lock it creates itself with `O_CREAT|O_EXCL`
  and renames only that one into place), so content in the lock is not
  configuration git would apply; but content is not a form the sandbox
  creates either, so tolerating it would widen the check past the
  known-inert placeholder shape for no gain. The empty lock is the only
  form accepted, a fail-safe default.
- Passing maity's own environment on to git: a variable set on the
  command line that starts maity names programs for git as well as the
  configuration does.
- Trusting a missing `MAITY_PLACEMENT`: removing it is all an agent
  needs to reach git without the check.
- Reading an empty `MAITY_PLACEMENT` as unplaced, as `os.environ.get`
  did at some sites while others tested only that it was set: there an
  empty value took the unplaced path, the runner's own, with no
  placement root, while a malformed one counted as placed (card
  tsk-rasfq0wt751a).
- Looking for the marker only from the current directory upward: a
  `.git` file or `GIT_DIR` elsewhere leads git to the marked clone all
  the same.
- Starting the git on the PATH of maity's command line, or passing that
  PATH on to git: whoever sets that command line picks the program.
- A variable naming the runner's git: the command line that starts maity
  sets variables too; a file in `.git/maity` is the runner's.
- Checking the clone, then pinning git to its own `.git`: the
  configuration can change between the check and git's read of it.
- The private repository in a temporary directory: the sandboxed agent
  may be able to write there, and the window would move with it.
- Copying the checked configuration file into the private repository:
  the file maity copies is again one the agent wrote.
- maity's own reading of the configuration's lines: git reads a header
  and a key on one line, where a line-by-line reading sees one key, so
  the check and git disagreed on what the file sets.
- The same check outside the runner: a person's own clone carries
  aliases, `pull.rebase` and other keys a plain clone has not, and
  `maity report` would refuse in ordinary use, where the person's own
  git reads that configuration anyway.
- The clone found from the current directory when `GIT_COMMON_DIR` is
  missing: that is the directory the check cannot vouch for.
- A copy of the check in the CLI beside the runner's: two lists of
  allowed keys drift apart.

## A `REBASE_HEAD` a finished rebase left is a plain clone's entry

**Id:** 0c10f470-b17b-4afa-89c2-69236e28eed9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-mqetv83r9y9c (a placement on 2026-11-19 whose finished rebase left `.git/REBASE_HEAD`, refused as not plain, `report` and `checkpoint` blocked, the file not removable from the sandbox; its options a to c); `cli/src/maity/clonecheck.py` (`GIT_FILES`)
**See:** runner.md#under-the-runner-maitys-own-git-runs-only-in-the-runners-clone-and-only-while-it-is-plain — b4a8030d-3b24-4b76-81cc-a84b0ca84c11 — as of 2026-11-29
**Revisit when:** git starts reading anything but a commit from `REBASE_HEAD`, or maity's own git starts copying pseudo-refs from the clone

`REBASE_HEAD` is in the list of top-level files a plain clone's `.git`
may hold, beside `ORIG_HEAD` and `CHERRY_PICK_HEAD`, as a regular file
only: a directory or a link in its place is refused as before. It is
taken whether or not a rebase directory exists, since `rebase-merge/` and
`rebase-apply/` were already a plain clone's entries.

**Reason:** it is a pseudo-ref, a commit id git reads for `git show
REBASE_HEAD` and the like, never configuration, a path or a program, and
maity's own git copies only HEAD and the refs, so it does not read it at
all. Refusing it blocked reporting over a file the agent could not remove.

**Rejected alternatives:**
- Taking it only while no `rebase-merge/` or `rebase-apply/` exists (the
  card's option a): those directories are already taken, so the condition
  would refuse the same harmless file only mid-rebase, with no gain.
- The runner removing it at the placement's start (option b): a session
  stays blocked until its next start, and the runner would delete one
  more thing in the clone, where it removes only leftover worktrees today.
- Allowing `git update-ref -d REBASE_HEAD` in the session's grant
  (option c): a new git write for every placement, to clear a file that
  is harmless where it is.

## A placement's leftover subagent worktree is removed, not tolerated, and only when it is the clone's own

**Id:** a01035af-a4c1-4ab7-83a7-91670439fa50
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-gqk2gdxb4g73, 2026-11-19 (a Claude Code subagent's worktree-isolation leaves a git worktree at `.claude/worktrees/agent-<id>` inside the placement's clone, which registers its admin data so the clone reads as unsupported — "Worktrees are" — and refuses `maity report` and the next start before git runs; inside the harness sandbox the agent can remove neither the worktree nor `.claude/worktrees/*`, a protected path, so without help a session is stuck until a person cleans the host; a current Claude Code empties the worktree registration at session start, but a worktree a subagent makes mid-session lasts that session); the dispatcher's decision to remove rather than tolerate (option (a) over (b)), 2026-11-19; card tsk-9352edeh9r09 (audit round 3: the prune's own walk raised on a read-only directory a build tool leaves, so the supervisor logged "worktree prune skipped" and the clone stayed refused), reproduced in `tests/test_worktree.py` with 0555, 0500 and 0000 directories, 2026-11-29; card tsk-h4jdwqvpa2cx (a follow-up of #2288: the log lines named the prune's entries raw and unbounded), asking for the workspace refusal's form of names, 2026-11-30
**See:** runner.md#under-the-runner-maitys-own-git-runs-only-in-the-runners-clone-and-only-while-it-is-plain — b4a8030d-3b24-4b76-81cc-a84b0ca84c11 — as of 2026-11-19
**See:** runner.md#a-placements-scratch-lives-beside-its-clone-one-per-placement-and-is-never-kept — 03fee927-492a-4983-a4cc-738d192e26f0 — as of 2026-11-29
**Verification:** corroborated
**Revisit when:** the clone check starts tolerating a present worktree, a harness places a subagent's worktree somewhere other than the clone's own `.claude/worktrees/`, in-session self-service clearing of a leftover worktree is required, or the runner starts running git in an existing clone for anything

The clone check stays strict: a present worktree is unsupported, and the
check is not widened to tolerate one. The leftover is removed instead, by
one path only — the supervisor's prune on every placement (re)start — scoped
to this clone's own `.claude/worktrees/` and leaving a worktree that points
anywhere else exactly where it is.

The supervisor clears a leftover on every placement (re)start, before the
clone check would refuse it, and only after it has confirmed the clone is
this agent's own (a clone another agent or a person holds hits the in-use
refusal untouched, before anything is pruned). It runs no git — the runner
runs no git in an existing clone, which would run the agent's code as the
runner — so it removes by file operations only, each directory opened from
the one above without following a link, touching only a registration whose
working tree is, by name, this clone's own `.claude/worktrees/<id>`: the
working-tree directory itself, or a registration left dangling once that
working tree is gone, which has nothing to lose. A link on the way, a
non-directory planted in the working tree's place, and a registered worktree
pointing out of the clone, are all left — the last keeps a planted redirect
refusing the start. Having no git it cannot read whether a leftover holds
uncommitted changes, so a restart's prune discards whatever is in the
leftover worktree, including work a
subagent did not merge; there is no in-session save, and a leftover found at
a start is a past session's, with nobody to ask. A directory is removed by
the same walk that removes a placement's scratch (`scratchop._empty`): the
owner's access is given back to each directory before it is emptied, so a
read-only cache a build tool left inside a worktree (Go's module cache is
0555) does not stop it, and the name is checked against the emptied
directory before it goes. One that still cannot be removed is left, named in
the prune's `left` and in the runner's log beside what was removed, and the
rest is pruned. Both log lines name their entries as the workspace folder
refusal does (`workspace.listed`): each name made printable, a control
character shown as `?`, cut to 100 characters, at most 20 names and a count
of the rest, since the names come from directories the agent's session
wrote and a newline in one would otherwise forge a line of the runner's log.

When the clone check refuses over a worktree under `.claude/worktrees/`, the
refusal tells the operator a restart clears it — but only when there is such
a leftover to clear: a worktree pointing elsewhere is genuinely unsupported
and offers no way out.

**Reason:** keeping the check strict and removing the worktree is narrower
than tolerating a present one. A worktree changes where git reads — its own
`HEAD` and index, a per-worktree configuration the main configuration does
not have — so tolerating one would reopen across worktrees exactly what the
check closes for the main clone. Pruning at placement start needs no git and
runs before the agent session, so no git ever runs in a clone that still
holds a worktree's agent-influenceable metadata. What makes the removal safe
is its scope: only a registration whose working tree is, by name, directly
under this clone's `.claude/worktrees/` is touched — its working-tree
directory, or a dangling registration whose working tree is already gone and
so has nothing to lose — with no link followed on the way; a link or a
non-directory in that place, and anything else, is left.

**Rejected alternatives:**
- Tolerating a present worktree in the clone check: relax the check so a
  `.git/worktrees` with content, or a per-worktree configuration, no longer
  refuses. Rejected because that widens what git may read for every clone
  and every command, across worktrees whose own `HEAD`, index and
  per-worktree configuration the main check never saw — the opposite of the
  strict posture the check exists for. Removing the one leftover keeps the
  check as it is.
- An agent-callable in-session remover that runs `git worktree` against the
  clone while the session is live, keeping uncommitted work behind an
  explicit `--force`. Rejected before the freeze: it would run git inside a
  clone that still holds a worktree's agent-influenceable metadata — a
  surface the runner has not taken on, since the whole clone check exists so
  maity runs no git in a clone an agent wrote. Pruning at placement start
  needs no git and runs before the agent starts, so the leftover is cleared
  without ever running git in such a clone. The cost is that a restart
  discards the subagent's uncommitted work, which is acceptable for a
  leftover a past session left with nobody to ask; a live, work-preserving
  self-service remover is left for later, if in-session self-service is ever
  required.
- The supervisor running git to clear the worktree: that is git in an
  existing clone, which runs the agent's code as the runner — the invariant
  the whole clone check rests on.
- A walk of the prune's own (`os.fwalk` and `unlink`, as it had first): it
  did not widen a read-only directory and raised out of the prune, the
  stuck clone the prune exists to clear; two tree removals behaved
  differently where one was already proven on the scratch.
- A form of its own for the prune's log lines (`repr()` of each name, or a
  new cap): the runner's log would then show agent-written names in two
  forms; the workspace refusal's form was already there and capped.

## What a killed git leaves in `.git` is removed at placement start, and placed sessions run no background gc

**Id:** e65dc7c0-4e22-4fbc-b032-7e0fad11c8f6
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-t21af5gdhsnz and its analysis note, 2026-12-07 (two placed clones on agents03 refused `maity report` over a leftover `.git/gc.pid`, one also over an empty `.git/HEAD.lock` that blocked the session's own commit and checkout; the agent's session denies `rm`, so a person removed them on the host each time); the lead's decision on that card, 2026-12-07. That a killed background `git gc --auto` leaves them is inferred from the files and their times, not reproduced. The pinned descriptor and the rename aside: card tsk-r5gcf0bfn7ye, its analysis note and the lead's decision, 2026-12-13 (the two-reads test failed 2 of 2 runs on ext4 and passed on tmpfs); the first review round of #2655 and the lead's decisions on it, 2026-12-13 (the pin as the only judgement, the private directory, O_PATH required, the link-count checks, the same-uid boundary); the second review round and the lead's decision on it, 2026-12-13 (no rmdir of a private directory that was not opened and checked; the rmdir boundary)
**See:** runner.md#a-placements-leftover-subagent-worktree-is-removed-not-tolerated-and-only-when-it-is-the-clones-own — a01035af-a4c1-4ab7-83a7-91670439fa50 — as of 2026-12-07
**Revisit when:** a harness keeps a session's background processes alive past its commands, the runner starts running git in an existing clone, another leftover name is seen, or loose objects in placed clones approach the clone check's entry limit

Two parts. Every session's git gets `gc.auto=0` through its environment
(`GIT_CONFIG_*`, with the other session settings), so a commit or merge
starts no background gc. The clone's `.git/config` and the user's own git
configuration are not changed. On a placement start, when the runner has
no session for that placement, after the clone is known to be this agent's
own and before a session is spawned, the runner removes only
`.git/gc.pid` (any regular file) and an empty `HEAD.lock`, `index.lock`,
`packed-refs.lock` or `ORIG_HEAD.lock`. Never `config.lock`, never a lock
with content, a link or any other name. The way to `.git` is opened from
the configured workspaces root, one directory at a time through its
parent's descriptor without following a link; when that fails the cleanup
is skipped, never retried on a plain path. The guard never removes an
entry it did not judge (tsk-r5gcf0bfn7ye). lstat is only a pre-filter for
a missing entry; the judgement is fstat of a descriptor opened with
O_PATH|O_NOFOLLOW, which pins the inode, reads nothing and opens no FIFO
or device for data. A lock with content, a link, a non-regular file or an
entry with more than one link is kept. The entry is then renamed into a
private directory `<name>.maity-aside-<16 hex>` made in `.git` with mkdir
(0700, which fails when the name exists), opened with
O_DIRECTORY|O_NOFOLLOW and checked to be an empty directory of this user;
the check by fstat, the unlink and the put-back all go through that
directory's descriptor, and the directory is removed at the end. An entry
that is not the pinned inode, or no longer allowed, is put back with
link, which never replaces a lock a git has made meanwhile (`changed`).
When it cannot be put back, the directory stays with the entry in it
(`moved_aside`, also reported at every later start while it exists, and
the clone check refuses the clone until a person removes it). When the
pinned descriptor still counts a link after the unlink, the answer says
`swapped`. When a step of this protection is unavailable or fails, the
entry is kept; a private directory that could not be opened and checked
is never removed, its name is left and reported as `moved_aside`. The
teardown removes a checked private directory by name with rmdir, which
removes only an empty directory: a writer who can rename entries in `.git`
can at most have an empty directory of its own removed; without O_PATH (macOS, BSD) the cleanup is skipped and the
leftovers stay, as before the cleanup existed. A writer with the guard's
own rights in `.git` (the agents' user) can still interfere inside the
private directory; it could change `.git` directly anyway, and the step
runs when the runner has no session for this placement. The answer comes
back as fixed codes, and the runner logs only an allowed path, ints and
those codes; a failure of the step never fails the start. A git process on
the host outside maity is not detected. The clone check is unchanged and
still refuses all of them.

**Reason:** a background gc outlives the command that started it. When the
session's sandbox ends, the gc is killed mid-run, and its `gc.pid` and an
empty lock stay. The agent cannot remove them, and a `HEAD.lock` stops the
session's own git, so leaving the check to tolerate them would not help.
At a placement start the runner has no session of that placement (the
start task is reached only without one), so no git of that session holds
these files, and the decision needs neither git nor a pid. Removing by
name, type and size alone keeps the step narrow, in the shape of the
worktree prune. The answer can come from the agents' side (another OS
user, an ssh host), which is why it is reduced to codes before logging.
The first version read each entry twice by name and compared device,
inode, type, size and mtime. On ext4 that missed a lock unlinked and
recreated between the reads: nothing held the old inode, so the new file
got its number again, its size was 0 and its mtime fell in the same coarse
clock tick, and the guard unlinked the new file (the test failed most runs
on ext4 and passed on tmpfs, which never reuses inode numbers). An unlink
by name also removes whatever is at the name at that moment. A held
descriptor stops the reuse on every file system, so the judgement is made
on it and nowhere else; the rename into a directory that mkdir has just
made can replace nothing, and working relative to that directory's
descriptor keeps other users' writes in `.git` out of the check and the
unlink. A live git whose lock is swapped
in just before the rename finds it gone for that moment: its commit then
fails with ENOENT and changes nothing, and its lock is never unlinked.

**Rejected alternatives:**
- Comparing `st_ctime_ns` or the birth time as well (for the two-reads
  check, tsk-r5gcf0bfn7ye): both come from the same coarse clock, so a swap
  within one tick still matches; Python 3.11 to 3.13 cannot read the birth
  time on Linux at all (no statx); and the window between the last read and
  an unlink by name stays open.
- Comparing the inode generation (`FS_IOC_GETVERSION`): only some file
  systems answer it, and it leaves the same window before the unlink.
- A held descriptor alone, then unlink by name: a swap after the last check
  is still unlinked; `st_nlink` on the descriptor shows it only afterwards.
- Putting an entry back with rename: rename replaces a lock a git has made
  meanwhile; link fails instead, and then both files stay.
- A private name `<name>.maity-<16 hex>` beside the lock (the first
  version): rename onto it would replace a file already there, and the
  check, the unlink and the put-back each looked the name up again.
- `renameat2` with RENAME_NOREPLACE: not in Python's `os`, and through
  ctypes it needs a syscall number per architecture; it would not cover
  the unlink either.
- A read-only, non-blocking open where O_PATH is missing: that is a data
  open on a FIFO or a device before its type is known. Such hosts keep
  their leftovers instead; a metadata-only open on macOS (O_EVTONLY) is
  left to a follow-up card.
- Checking whether gc.pid's process is still alive: the pid is from the
  sandbox's pid namespace (seen as `12`), so on the host it names some
  other process.
- Tolerating the leftovers in the clone check: maity's own git would work,
  but the session's commit and checkout would still fail on `HEAD.lock`.
- A command the agent runs to remove them: it would need a sandbox
  exception for the unlink; kept for later, if this is not enough.
- `gc.autoDetach=false` instead of `gc.auto=0`: a foreground gc can still
  be killed when the command ends, and makes some commits slow.

## Placed sessions also run with `maintenance.auto=false`; the sandbox is not what keeps git's leftovers in `.git`

**Id:** d41a9c58-f281-426a-8aac-e228fa9b4add
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-yf58mbvppvd8, 2026-12-14 (the two leftovers of 2026-12-04 again, asking for a sandbox that lets git remove its own files or `gc.auto=0`); a `GIT_TRACE` of `git commit` with git 2.47.3, 2026-12-14 (with `gc.auto=0` alone a commit still ran `git maintenance run --auto --quiet --detach`; with `maintenance.auto=false` beside it, nothing, also when the repository's own configuration set `maintenance.auto=true`, 2026-12-15); git 2.47's `git help maintenance` (`maintenance.auto`, `maintenance.autoDetach`, `maintenance.strategy`, `maintenance.<task>.enabled`, `start`, `register`, the scheduler sections) and `git help config` (`GIT_CONFIG_COUNT` overrides configuration files, `git -c` overrides it), read 2026-12-15; the round-1 review of #2713, 2026-12-15 (the scope and the scheduled-run wording); a sandboxed headless run of Claude Code 2.1.346 on Linux with the runner's `denyWrite` and `denyRead` for `.git`, 2026-12-14 (a sandboxed command unlinked `.git/HEAD.lock`, `gc.pid` and `gc.log`, was refused writes to `.git/config` and `.git/hooks/` with EROFS, did not see `.git/maity/credential`, and `git commit` worked; `rm` and `touch` of `.git/...` were refused by Claude Code's permission check, not by the sandbox). That a killed maintenance run leaves a file behind is inferred, not reproduced.
**See:** runner.md#what-a-killed-git-leaves-in-git-is-removed-at-placement-start-and-placed-sessions-run-no-background-gc — e65dc7c0-4e22-4fbc-b032-7e0fad11c8f6 — as of 2026-12-14
**Revisit when:** a placed session is seen with a git leftover despite both settings, git changes what starts automatic maintenance, or an in-session way for the agent to remove a leftover is wanted

Every placed session's git gets `maintenance.auto=false` beside
`gc.auto=0`, in the same environment (`SESSION_GIT_CONFIG`). The setting
reaches every git process started with the session's environment, in
whatever repository it runs: the placed clone and any other repository a
session's git command works in. As an environment value it overrides the
same key in that repository's own or the user's configuration files; only
a `git -c` on the command line overrides it. What it turns off is the
automatic run, `git maintenance run --auto`, which git starts after a
command that wrote to the repository (a commit or a merge). It does not
touch a scheduled run: `git maintenance start` sets up a cron job,
systemd timer or launchd agent of the user that runs `git maintenance run
--schedule=<frequency>` outside any session, on each repository listed in
`maintenance.repo` in the user's global configuration; the session's
environment never reaches such a run. A runner's clone is in that list
only when someone registered it. The runner's Claude Code sandbox settings
stay as they were: their write denies in `.git` are the protected paths
and `.git/maity`, nothing wider and nothing narrower.

**Reason:** git 2.29 and later run the automatic gc through
`git maintenance run --auto` after a commit or merge, and `gc.auto=0`
only makes the gc task find nothing to do: the maintenance process is
still started after every commit, from git 2.47 detached by default
(`maintenance.autoDetach`, falling back to `gc.autoDetach`). An automatic
run considers the tasks with `maintenance.<task>.enabled` set to true (by
default only gc), each under its own threshold, so a task the user's
configuration enables runs there too. `maintenance.strategy` does not
change an automatic run: it only selects the tasks of a scheduled one.
That is the same kind of process the earlier fix stopped, so it is
stopped the same way. Scheduled runs are left alone: they are the user's
own setup, outside the session, and do not end with it. The card asked
for a sandbox that lets git remove the files it creates in `.git`; the
probe showed the sandbox already does, and what kept the agent from
removing a leftover is that no command the runner allows removes a file
and Claude Code's own permission check refuses `rm` there. So nothing in
the sandbox is widened.

**Rejected alternatives:**
- A sandbox exception or allow rule for removing lock files: the sandbox
  needs none, and a command for the agent stays the open third step of the
  earlier card's decision, kept for later (see the entry above).
- `maintenance.autoDetach=false`: a foreground maintenance run can still be
  killed with the command, and it makes commits slow, as with
  `gc.autoDetach` in the entry above.
- `gc.auto=0` alone, as before: leaves the maintenance process running.

## maity takes the clone's `.git` only as the directory the runner recorded

**Id:** e44249f8-15d0-4104-8940-5ff48decd412
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** review of #1663, round 5 (a `.git` exchanged with a decoy under bwrap with the runner's deny list); review of #1683 (a learned private name and a decoy's clean filter under bwrap); reproduction on main 5abda036 for tsk-er1nymh4te1h, 2026-11-12: a decoy `.git` whose `maity/git` named a script made maity run it outside the sandbox (7 calls on `maity checkpoint`'s path); under Claude Code 2.1.322's own sandbox `mv .git` failed with EBUSY, because Claude Code bind-mounts the clone's `.git` itself; card tsk-er1nymh4te1h, the lead's decision of 2026-11-25 (the device added to the pin, the `.git` entry left writable), after a code reading of main e0ea4cf5 found the pin comparing the inode alone
**See:** runner.md#under-the-runner-maitys-own-git-runs-only-in-the-runners-clone-and-only-while-it-is-plain — b4a8030d-3b24-4b76-81cc-a84b0ca84c11 — as of 2026-11-12
**Revisit when:** a harness's sandbox denies renaming the clone's `.git` through a setting the runner sets, the runner starts sessions without setting `MAITY_GIT_DEVICE`, `MAITY_GIT_INODE` or `MAITY_GIT_PRIVATE`, Codex's maity starts running outside its sandbox, maity's state directory starts reading `.git` through a descriptor, or git can be given a repository by descriptor instead of by path

At a session's start the runner records the device and inode of the
clone's `.git` (`MAITY_GIT_DEVICE`, `MAITY_GIT_INODE`; read on the
agents' side with `stat`, GNU's `-c` or else BSD's and macOS's `-f`,
where the runner cannot read them itself). Before maity starts git
there, it opens the clone's root, then `.git` from it once, without
following a link, and refuses a directory with another device or
inode. It copies the refs (and,
for Codex, reads the recorded git; for the others it is read from the
runner's directory since 818828af) through that descriptor, so a `.git` renamed after
the check is not read. git's own repository for the run (its
configuration, HEAD, refs) is made outside the clone, in the runner's
directory for the agent, which the sandbox hides (`MAITY_GIT_PRIVATE`);
for Codex, whose maity runs inside its sandbox with the agent's own
rights, the runner sets the value `clone`, and it stays in `.git/maity`,
made through the descriptor. A directory inside the clone, a link or a
relative path is refused. Without the device, the inode or that
variable maity runs no git: a session started by an older runner needs
a restart. A `.git` renamed or replaced is a different case: the pair is
compared at every call, so maity refuses only as long as it stays so,
and runs git again without a restart once the original directory is
back. On Windows (local mode) no directory opens, so device and
inode are compared by name. The check of the clone (`_inspect`) and the objects
and index git reads still go through the name `.git`: under an exchange
the check reads the replacement and passes on only a plain clone's keys,
none of which starts a program, and objects and the index are data.

**Reason:** the sandbox denies the agent `.git/maity` and the paths that
redirect git, not renaming `.git` itself, and the clone's root is
writable. A directory of the session's own named `.git` then held a
`maity/git` that maity ran outside the sandbox. Claude Code blocks that
rename today with a mount of its own, which the runner neither asks for
nor checks, so an update of Claude Code could reopen it unnoticed.

The device is compared too since tsk-er1nymh4te1h: an inode number names
a directory only on its own file system, and the rest of maity already
compares the pair where it checks that a name still holds the file it
opened (`inclone`, the scratch operations, the log capture). The child
card that brought the pin (tsk-g779xysypp4c) had named device and inode;
the inode alone shipped because `ls -di` prints no device. `stat` prints
both, at the cost of two spellings (GNU's `-c`, BSD's and macOS's `-f`).

**Rejected alternatives:**
- Denying writes to `.git`: the whole directory turns read-only, and
  commit, fetch and push write refs, the index, objects and logs there.
- Denying writes to the `.git` entry itself, in the clone's root
  (tsk-er1nymh4te1h), so that it cannot be renamed: a recursive deny on
  `.git` blocks writes to everything under it, which breaks commit and
  fetch (the alternative above), but a deny of the entry alone was never
  tried in a real sandbox, so its effect on git is unknown
  (unverified). Not chosen now for that reason; the pin already keeps
  maity outside the sandbox off a renamed or replaced `.git`.
- Making `.git` a mount point in the sandbox settings (a rename then
  fails with EBUSY): the settings cannot ask for it.
- Recording the inode without the device (as shipped with #1683, until
  tsk-er1nymh4te1h): `ls -di` prints only the inode on every system, and
  a directory cannot be renamed across file systems. Given up because
  the pair is what identifies a directory, and `stat` reads it.
- Falling back to the name when the variable is missing: the fallback
  would be the hole again, for every session older than the runner.
- git's own repository under a random name in `.git/maity`: git opens
  it by a path through `.git`, and the name can be learned. A sandboxed
  command started while `.git` was renamed sees the real `.git/maity`
  under its new name, puts `.git` back and watches for new names; a
  decoy with that name gave git a clean filter that ran outside the
  sandbox (review of #1683).
- Handing git `/proc/self/fd` paths with `pass_fds`: Linux only, and a
  runner on macOS has no such path into an open directory.
- Pinning more keys with `-c`: configuration can start programs
  through many keys, filters among them.
- Taking an unset `MAITY_GIT_PRIVATE` as Codex: a session whose
  variable is lost, or a runner that forgets it, would put git's
  repository back under `.git/maity`, opened by a path through `.git`;
  the runner names Codex's case instead, and maity refuses an unset
  variable under the runner (review of #1683 round 2: unset, a decoy's
  filter ran outside the sandbox).

**Known gap:** the state directory (the credential) is still taken
through the name `.git`. `maity gh` reads its record and compares the
body-file walk through `opened_git`'s descriptor since #1663 (round 7). Under a sandbox
that lets the agent rename `.git`, a later sandboxed command can also
read the real `.git/maity` under its new name, because the deny applies
to the path; only the harness can close that. Claude Code 2.1.322
refuses the rename (EBUSY) with a mount of its own. Codex's git
repository stays in `.git/maity` by name: Codex's maity runs in its
sandbox, so a decoy's program runs there too (review of #1683 round 2,
in a Codex-like bwrap: once inside, never outside).

## A missing clone pin gives the file-read path its own refusal

**Id:** 417c15ec-c4ed-4031-af91-ae6904ed9b93
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's decision on card tsk-rja88vtvnefy, 2026-12-30 (confirmed: no fallback, the guards unchanged, a three-sentence refusal on the file-read path only, the inline alternative in `docs/agents.md`); code reading of main 25afebdd2, `cli/runner/src/maity_runner/adapters.py` (`launch`) and `cli/src/maity/clonecheck.py` (`opened_clone`); 594787058 (#2237)
**See:** runner.md#maity-takes-the-clones-git-only-as-the-directory-the-runner-recorded — e44249f8-15d0-4104-8940-5ff48decd412 — as of 2026-12-31
**See:** runner.md#under-a-placement-maity-reads-a-file-for-the-agent-only-inside-the-clone-or-the-placements-scratch-and-writes-no-attachment-to-standard-output — 783e476c-3975-43de-9c4e-7c3a5da57be7 — as of 2026-12-31
**Revisit when:** the runner stops setting `MAITY_GIT_DEVICE` and `MAITY_GIT_INODE` at every session start, or starts sessions or subagents with a separate environment that drops either

Under a placement, when `MAITY_GIT_DEVICE` or `MAITY_GIT_INODE` is
missing or invalid, reading a file is refused as before (confirmed).
Only the file-read path, `common._placed_read`, words that refusal for
itself: which variable is missing or invalid (without showing the
value), that reading a file needs both to identify the clone's `.git`,
and the two ways out, the environment the runner gave the session or an
upgraded runner whose operator restarts the placement. Git, gh and
other callers of `clonecheck.opened_clone` keep their message, as do
the quiet refusals of restricted text and the separate refusal of a
renamed or replaced `.git`. The tip to use inline text is in
`docs/agents.md`, to keep the refusal short (confirmed).

**Reason:** inline text needs neither value because it reads no file,
which made the shared refusal confusing for `maity say --body-file`,
and a restart helps only when the runner sets the values.

The cause of the reported missing variable is inferred and was not
established. The current runner sets both values at every launch, and
no separate environment for subagents and no code that removes only
`MAITY_GIT_DEVICE` were found. The device was added in #2237
(2026-11-25, first released in cli-v0.1.0a20 on 2026-11-28), shortly
before the report, which covers 2026-11-29 to 2026-12-01: a newer CLI
in a session that an older runner started, or that started before the
runner's upgrade, fits that timeline. The other possibility is that
the command ran with the variable removed or changed. A subagent
environment that lacked all of the placement's variables would give a
different refusal in a marked clone (`MAITY_PLACEMENT is not set`),
though the reporter connected the problem with a subagent running CLI
commands; other harness behavior is not ruled out. This is why the
refusal names both ways out and states no single cause.

**Rejected alternatives:**
- Falling back to the device and inode of the current clone when a
  value is missing: the CLI outside the sandbox would then trust
  whatever `.git` the sandbox left, which the pin exists to prevent.
- Changing the shared refusal in `clonecheck.opened_clone`: git and gh
  use it too, and the change was limited to the file-read path.
- Longer refusal with a tip to send inline text: the refusal should
  stay short; the tip is in the documentation.

## A headless placement is offered no tool for asking a person

**Id:** e71f0da3-46ed-4276-b88a-3fcd6af905bf
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-1pxc2shwk43p (the maintainer, 2026-11-10: agents work autonomously, so a headless placement must not be able to ask an interactive question nobody can answer); `cli/src/maity/runner/adapters.py`; Claude Code's permission documentation (`dontAsk` denies `AskUserQuestion` even when an allow rule matches; a bare tool name in a deny rule removes the tool from the model's context); Codex's configuration source (`[tools.experimental_request_user_input] enabled`, on by default; `codex exec` rejects the tool's request)
**Revisit when:** a supervised placement gets a way to put a question to a person and wake with the answer, or a harness renames its question tool or the switch that turns it off

For a supervised placement, where the harness runs headless on each event,
the runner's generated configuration takes away the harness's tool for
asking the person at the terminal:

- Claude Code: `AskUserQuestion` as a bare name in `permissions.deny`.
  `--permission-mode dontAsk` already denies the call, but leaves the tool
  in the model's context; the bare deny removes it.
- Codex: `[tools.experimental_request_user_input] enabled = false` in the
  placement's `config.toml`. The tool is registered by default, and
  `codex exec` rejects its request.
- opencode: nothing to add; its configuration denies every tool it does not
  name.

Interactive placements, where a person is at the pane, keep what they had.

**Reason:** agents in Maity work autonomously, and nobody sits at a headless
run. Both harnesses refuse the question tool's call there, so a question
put through it reaches no one. A harness that answered it empty instead
would be worse: the run would go on as if a person had chosen. A person's
decision is asked for through Maity (`maity ask`), which reaches the human's
inbox and wakes the agent with the answer. With the tool not offered, that
is the way left to put a question to a person.

**Rejected alternatives:**
- Relying on `dontAsk` alone for Claude Code: the call is refused, but the
  tool stays in the model's context and offered.
- Taking the tool away from interactive placements too: their
  configuration is left as it was. For Claude Code, interactive placements
  run with `dontAsk` as well, which already refuses the call, so a person
  at the pane is not asked through this tool either; letting them ask would
  mean changing `dontAsk` for every other prompt there, a decision of its
  own. Codex keeps its question tool in an interactive placement.

## Claude Code placements write no attribution lines

**Id:** fe95ffe6-7f21-4e9b-b572-079444a9bde0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-dtdx205z8232 (agents on the runner added `Co-Authored-By: Claude …` to commits and a "Generated with" line to pull request bodies; the lead's decision on the key); Claude Code's settings reference (`attribution`, `attribution.commit`, `attribution.pr`, `attribution.sessionUrl`, `includeCoAuthoredBy`); a check with Claude Code 2.1.322 `-p` in scratch repositories, 2026-11-12; a check with 2.1.280 and 2.1.322, 2026-11-12, of a `--settings` file holding `attribution: false` with an allow rule and an `env` value; `cli/src/maity/runner/adapters.py`
**Revisit when:** Claude Code renames or drops the `attribution` keys, or the oldest Claude Code a runner supports is 2.1.281 or later

The settings the runner writes for every Claude Code placement, interactive
or supervised, sandboxed or not, set
`attribution: {"commit": "", "pr": "", "sessionUrl": false}`: no commit
trailer, no line in a pull request body, no session link.

**Reason:** pull requests and commits here carry no attribution lines, and a
squash merge carries commit messages into main. Claude Code adds both lines
by default, through its own instructions to the model, so agents had to
strip them by hand and sometimes did not. In the check, a run with this key
wrote neither line; the same run with `{}` wrote both.

**Rejected alternatives:**
- `includeCoAuthoredBy: false`: deprecated since Claude Code 2.0.62, and
  ignored once `attribution.commit` or `attribution.pr` is set anywhere.
- `attribution: false`: hides everything too, but needs 2.1.281 or later; an
  older binary rejects the value and skips the whole settings file, which
  carries the placement's permission grant. The reference says so for user,
  project and local files; the check showed it for `--settings` too: 2.1.280
  applied neither the file's allow rule nor its `env` value, while the same
  file with the empty-string object, and either file on 2.1.322, applied
  both. Empty strings work on every version that reads `attribution`.
- Leaving it to the agents to strip the lines: the harness tells the model to
  add them on every commit and pull request, subagents included, so a missed
  line reaches the forge.

Codex and opencode are not changed: their configuration references list no
attribution setting (not tried with the binaries).

## `maity-runner install` sets up the system service; an incomplete configuration is enabled, not started

**Id:** 84732ea1-d314-465d-939c-fd274b2f8b0d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-sxpjwek61bhv (the maintainer agreed the scope on 2026-11-10: a system service only, the shipped unit's manual steps done by one command, `uninstall` keeping state unless `--purge`); the team lead narrowed it on 2026-11-10 to fixed paths, refusing instead of repairing, a root-owned creation record, and no removal while agents may run; `cli/src/maity/runner/install.py`. The choices below are the implementer's within that scope, not confirmed by the maintainer.
**Revisit when:** a per-user (`systemctl --user`) variant is wanted, the shipped unit's `ExecStart` line changes, or `install` learns to write `[limits]` and a harness itself

`sudo maity-runner install <pairing url> --code-file -` does the steps the
unit's header lists:
1. It checks for Linux, root, systemd, tmux and runuser.
2. It creates the `maity-runner` system user, records it in
   `/var/lib/maity-runner-install.json`, and makes `/var/lib/maity-runner`
   (state, workspaces; 0700, owned by that user).
3. It writes `/etc/maity-runner/runner.toml` and checks the service user can
   read it.
4. It writes the unit.
5. It pairs as that user.
6. It runs `systemctl daemon-reload` and `enable`.
7. It runs `maity-runner check`.

A second run is safe. It creates only what is missing, pairs only an
unpaired runner, and keeps a file that differs unless `--force`.
`uninstall` stops and disables the service, ends its agents and removes the
unit. `--purge` also removes state, workspaces, the configuration and the
account install made. The paths are fixed; other paths are the manual steps
of `maity-runner unit`.

1. **`ExecStart` names the interpreter of the `maity-runner` that runs `install`**
   (`<python> -I -m maity_runner serve …`), the way the agents' side already
   starts it. Every word is quoted for systemd: `%` and `$` are doubled, and
   control characters are refused.
   - Rejected: keeping `/usr/local/bin/maity`. A pipx install lives
     elsewhere.
   - Rejected: looking `maity` up on PATH. `sudo` resets PATH to its
     secure path, so the lookup would find another copy, or none.
2. **Before pairing, `install` checks that the service user can run that
   interpreter and read the configuration.** A pipx install under a home
   the service user cannot enter would otherwise only fail when the service
   starts, after the single-use code is spent. The same goes for a
   configuration directory a restrictive umask made 0700.
   `/etc/maity-runner` is install's own and is always set to 0755.
3. **A configuration `serve` would refuse gets the service enabled, not
   started, with the reasons listed.** That covers missing `[limits]` or a
   harness, and a key this version does not support. `serve` exits 78 on
   such a configuration, and the unit does not restart 78, so a started
   service would sit failed until someone restarted it by hand.
   - Rejected: refusing `install` until the configuration is complete. The
     person would then write the file `install` exists to write.
   - Rejected: guessing projects, repositories or a harness. Those are the
     operator's choices.
4. **`uninstall` ends the agents (`stop-all`) after stopping the service,
   and removes nothing unless it knows they stopped, or `--force`.** Not
   knowing counts as failing: no configuration, one that does not load
   (install's own starter does not), or no account of install's to run
   `stop-all` as. The
   unit's `KillMode=process` keeps agents running across a service stop.
   Once the unit is gone nothing would supervise them, and once `--purge`
   has removed the state their workspaces would be gone from under them.
   - Rejected: leaving them running. Agents would go on working with a
     credential whose runner is gone.
   - Rejected: warning and going on. A purge would then delete what running
     agents still use.
   - What it can know without stopping anything (the account, whether the
     configuration is there and loads) is checked before the service is
     disabled, so a refusal leaves the service as it was. `--purge` removes
     the account before the trees: a `userdel` that fails then leaves the
     account, its trees, the configuration and the record for the next
     `--purge` (the service is stopped and its unit removed by then), and
     one that stopped after the
     account was gone finishes on the record that names it. The
     directories then keep the gone account's uid, so they are checked
     against the uid in that record, before anything changes: owned by
     it, no link, and not writable by group or others, since nothing
     sets their modes back on the way to removing them. A record without
     a usable uid names no account, and its home is refused like any
     other.
   - Rejected: the trees first, then the account. A failed `userdel` left a
     record without a configuration, and the next `--purge` refused until
     `--force`.
5. **Fixed paths, and root refuses rather than repairs.**
   - `install` and `uninstall` take no `--config`; they use
     `/etc/maity-runner/runner.toml`, the unit under
     `/etc/systemd/system` and `/var/lib/maity-runner`. Other paths are the
     manual steps of `maity-runner unit`.
   - Every directory on the way to a file root writes or removes is opened
     from `/` one component at a time with `O_NOFOLLOW`, and each must be a
     directory of root's that group and others cannot write. Files are made
     and renamed, or removed, through the last descriptor. Nobody but root
     can then swap anything on the way between the check and the change.
   - The service user's directories (writable by that user, and in the
     `single` layout by every agent) must be real directories of that
     user's; they are opened the same way and changed through their
     descriptor.
   - Anything not as install would have made it — a link, another owner, a
     directory or a file of root's that others can write, a kept configuration whose `state_dir` is
     not the fixed one as `serve` resolves it, or whose `hub.url` names
     another hub than the pairing URL — stops the command before
     the first change. `--force` writes install's own configuration
     instead, but not over a credential paired under one for another
     hub: that credential is the other hub's, and `serve` would refuse
     it. A pairing URL that is not valid UTF-8 is refused before the
     account is made, since no file can hold it. A file of root's is checked on the descriptor it
     is read from, so what is read is what was checked. The `workspaces`
     of a kept configuration are not checked: that directory is the
     service user's to write, so no root write depends on it. Whether the
     runner is paired is read the same way:
     the credential must be a regular file of the service user's, reached
     without following a link, so root never answers for a file a link
     points to.
   - Root's record `/var/lib/maity-runner-install.json` (uid, home, time)
     says install made the account. `install` does not take over, and
     `--purge` does not delete, an account the record does not name.
     Without that account or its record, `--purge` refuses before any
     change when `/var/lib/maity-runner` or `/etc/maity-runner` exists:
     nothing shows install made them. The account's comment is only a
     label.
   - Rejected: a custom `--config`. Its directories can sit under paths the
     service user can rename, and checking each such tree is more than the
     manual steps cost.
   - Rejected: repairing owners, links and writable files or directories of
     root's. Each is a sign someone else has been there, or could have been;
     root fixing it would act on their setup. Modes that only differ from
     install's (0755 for `/etc/maity-runner`, 0700 for the service user's
     directories, 0644 for a file with install's own text) are set back:
     nobody else could have written through them.
   - Rejected: a marker in the account's comment field. Where users may
     change their own full name, an account's owner can set it.
   - Rejected: adopting any existing `maity-runner` account. An account of
     the same name made for something else would be taken over, and later
     deleted.

Every call that touches the system goes through one `Host` seam, so the tests
run without root or systemd.

## Without `--config`, a missing default names the service's file; it is never read in its place

**Id:** 65dba095-8677-48cd-baf3-e6ff9e7c3ad8
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-2k0jcaxfd0ja, point 9 ("should find `/etc/maity-runner/runner.toml` or say to pass it"; on a fresh Debian host `maity runner tools` without `--config` failed on the service layout); `cli/src/maity/runner/config.py` (`_missing`). The choice between the two is the implementer's.
**Revisit when:** `maity-runner` learns which configuration a running service uses (for example from the unit), or a user-level service layout exists

When `~/.config/maity-runner/runner.toml` is missing, no `--config` and no
`MAITY_RUNNER_CONFIG` was given, and `/etc/maity-runner/runner.toml` exists,
the error names that file and says to pass `--config` as `maity-runner`.
The commands still read only the default.

- Rejected: falling back to `/etc/maity-runner/runner.toml`. The person
  running the command may be another user than the service's (an operator
  with a terminal runner of their own, or root), and `stop-all`, `gc --yes`
  or `tools rollback` would then act on the service's state with that user's
  rights and home; the state directory and the tools directory resolve under
  `~` of whoever runs it. Naming the file keeps the choice with the person.
- Rejected: leaving the message as it was. It sent the person to write a
  file that the service does not read.

## `maity gh` looks gh up at each call

**Id:** b3608a60-0360-48e6-8d2a-08495c528175
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-2k0jcaxfd0ja, point 15 (on a fresh host gh was installed after the placements started, and `maity gh pr create` said the repository grants no pull requests; the cause inferred, not verified); the lead's decision on the card, 2026-11-23 (look up at each call, keep the checks, a test); `cli/src/maity/ghpr.py` (`find_gh`), `cli/src/maity/runner/adapters.py` (`pull_requests_record`)
**Revisit when:** the runner hands sessions a forge credential of their own (tsk-anek9pkb5r82), or `maity gh` runs inside a harness's sandbox
**See:** runner.md#placed-agents-open-and-read-their-pull-requests-through-maity-gh-pinned-to-the-clones-repository — 9f43804d-cfdc-4496-b07b-b01e65fc6410 — as of 2026-11-23

The runner's `pull_requests` record names the repository and the runner's
own `PATH` (its absolute entries), no longer the gh it found at the start,
and it is written for a granted repository whether gh is there or not.
`maity gh` looks gh up on that recorded `PATH` at each call. A session
started before gh was installed finds it at its next call; until then
`maity gh` says that gh is not installed. The checks of a recorded gh stay:
the path comes from the runner's record, which the session cannot write;
only absolute entries are searched; and a gh found inside the clone or the
placement's scratch, both writable by the session, is refused.
`ghpr.visited` resolves the path to gh as the kernel does: one component
and one link at a time, `..` against the real directory reached so far.
It lists every directory, link and link target on the way, the final
file's own link chain included. Any of them inside the clone or the
scratch, as written or resolved, refuses (reviews A2159, A2167, A2168 of
#2125). That covers a link in the clone pointing out, a directory or
ancestor link through it, `..` through it, an older record through a
directory link, and a link outside that bounces through the clone. A
session could swap any of those between the check and the start. What
runs is the real directory reached, joined with gh's own name, and that
directory is what `gh_env` puts first on gh's `PATH`, so no link the
session could swap stays on the way. A link that dispatches on its own
name (a snap's `/snap/bin/gh`, which resolves to `/usr/bin/snap`) sits in
a directory no session writes and still starts gh. A record from an older runner, which names
gh itself, is still taken. On Windows gh is found on the recorded `PATH`
by a `PATHEXT` suffix (`gh.exe`), as Windows itself and `proc.program`
find a program; a bare `gh` there is not installed, which the tests'
stand-in had to follow (cli-windows on #2125). On an ssh target the recorded entries are the
runner host's own `PATH`, searched on the target. The record is read up to
`ghpr.RECORD_MAX` (64 KiB); a longer `PATH` is cut to its first whole
entries when the runner writes it (review A2160 of #2125). The lookup
at each call and the kept checks are the lead's decision (confirmed); the
incident's cause and the not-added check below are inferred.

- Rejected: the runner re-reading gh at every tick and rewriting the
  record: simpler to look up where it is used, and nothing goes stale.
- Rejected: looking gh up on the session's own `PATH`: the session shapes
  its environment, the runner's record it cannot.
- Rejected: `runner check` telling the operator to restart the placements
  after installing gh (the first version of point 15): it left the session
  without `maity gh` until a restart nobody knew to make.
- Not added: refusing a gh in any directory the agents' user can write
  (such as `~/.local/bin` in the `single` layout), which today's recorded
  gh did not refuse either and which would refuse a gh installed there on
  purpose. Why the place check is enough (security review A2169 of
  #2125): only a sandboxed session's writes matter here, since an
  unsandboxed harness already runs any code as the agents' user and needs
  no planted gh. A sandboxed Claude Code writes only its clone, its scratch
  and its temporary leaf. The first two are checked. The runner's recorded
  `PATH` names no temporary leaf, and the service's `PATH` (systemd's
  default) holds root-owned directories only.

## A failed clone says why in the runner's log, not in the report

**Id:** e814c00b-fde7-4c0a-a3ca-f7b3510900df
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-3w09my9zkrez (two placements on a fresh runner reported `clone_failed` with no exit code and no detail, and nothing showed why); `cli/src/maity/runner/workspace.py`, `supervisor.py`
**Revisit when:** §15.7 gets detail codes for `clone_failed`

When the clone fails, the runner's log gets one line with the reason:
`<placement>: clone_failed: <why>`. The reason is maity's own message when
git could not run (not found, refused by maity's clone check, timed out),
or git's last line of output when it exited with an error. The report to
the hub is unchanged: `clone_failed`, the exit code, no detail.
- The text stays out of the report. `detail` is a closed list of codes
  (§15.7), and a tool's message is no code. The log line for a new state
  carries codes and numbers only for the same reason.
- The reason is printable, capped at 300 characters (the line adds the
  placement and the reason code), and every URL in it loses its userinfo,
  through the same redactor as the rest of the CLI (`redact.without_userinfo`).
  An https repository URL the runner accepts carries none, and an ssh one
  at most a user name. A redirect or a helper's message could carry a
  password.
- Rejected: free text in `detail`. The hub would then store and show a
  tool's message, which is outside the contract.
- Rejected: logging nothing, as before. `clone_failed` without an exit code
  covers several unrelated causes, so nobody could tell which one it was.

An existing clone refused before start is a different case. Five OpenCode
placements filed identical owner requests with no finding while each
service journal identified `core.worktree` (tsk-27rm0ay2ntnx). The runner
can safely report its own clone-check wording and a fixed list of known
Git metadata names. Arbitrary keys can contain private subsection names
and arbitrary entry names may contain private paths, so those are
represented by placeholders. The owner request directs the reader to
the access-controlled finding.

## A refused join says its code, reason and why in the runner's log, in code form only

**Id:** 1b6e0e38-6392-4180-ae47-597064b9023b
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-fveaj86ec6e2 (the owner's report on a new agent profile: "joining failed · pickup_not_allowed" and an empty runner log; the code pointers in note nte-f4jnqm2ymvve), 2026-11-20; `cli/src/maity/runner/supervisor.py`. The format and the rejected alternatives are the author's, not yet reviewed
**See:** runner.md#a-failed-clone-says-why-in-the-runners-log-not-in-the-report — e814c00b-fde7-4c0a-a3ca-f7b3510900df — as of 2026-11-20
**Revisit when:** §15.7 gets detail codes for the causes of `pickup_not_allowed`; the runner's log gets levels; the exchange answers with a why

Every refused join step writes one line to the runner's log.
A refused pickup writes `<placement>: warning: join pickup refused: <code>
(reason <reason>, why <why>)`, and a refused exchange writes `<placement>:
warning: join exchange refused: <code> (reason -, why -)`. The report
to the hub is unchanged: `join_failed` with the code (`join_detail`).
- `pickup_not_allowed` names its cause only in `details.why`
  (`credential_issued`, `handle_taken`, `creator_lacks_authority`, …, §15.9).
  `join_detail` keeps the code, so before this the dashboard showed only
  `pickup_not_allowed`, and the log showed nothing more than the state line.
- Each value is printed only when it has the form of a code, otherwise
  `-`. What the hub sends is data from outside the runner. The form keeps a
  line break, a control character, a message or a token-shaped value out of
  the log, but it says nothing about where a value came from. An unknown
  code, such as a why the hub adds later, shows as itself, which is wanted.
  The join's URL and code are not in a refusal and are never logged (as in
  `run_join`).
- The exchange runs in the child `maity join`, whose machine line carries the
  code alone (for `forbidden`, the reason in its place), and the exchange
  answers `not_found` without a why (§15.9). So that line names the code alone.
- "warning:" is a word in the line, not a level: the runner's log is plain
  lines on standard error (`serve.log`).
- Rejected: putting the why into `detail`. §15.7 makes `detail` the code of
  the refusal, and the hub stores and shows it.
- Rejected: printing the hub's values as they come, through a redactor (as
  the clone's reason in e814c00b). Those values are codes by contract, so
  the code form loses nothing, and it holds even if a proxy answers in text.

## Only a supervised placement tells the hub it is supervised

**Id:** 497f16bd-9dc7-4aca-b4d2-b3055c782410
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3qb19f0r56zf (the maintainer's runner test of 0.1.0a8, 2026-11-11: two interactive placements went away after each answer and missed later messages); `hub/src/maity_hub/rules.py` (`SUPERVISED`); `cli/src/maity/runner/adapters.py`
**See:** runner.md#default-session-modes-claude-code-attachable-codex-woken-by-events — 46741392-ca22-48e6-9417-d509c67d31a8 — as of 2026-11-11
**Revisit when:** the runner gets a way to wake an interactive session on an event, or the hub's supervised duty changes

`adapters.launch` puts `MAITY_SUPERVISOR=maity-runner/<version>` into the
session's environment only for a supervised (headless) placement, beside
`MAITY_PLACEMENT` and `GIT_COMMON_DIR`; the agent's `maity resume` sends
it as `supervisor`, as before (8d425d7d). An interactive placement gets no
such variable, so the hub gives it the ordinary duty: wait with `maity
wait`, which in Claude Code's interactive mode is a background command
that wakes the session.

**Reason:** the variable used to go into every session. The hub then told
an interactive agent "do not start `maity wait`, end your turn, the runner
wakes you", but only the supervised loop wakes a harness. The agent ended
its turn, stopped listening, and never saw the next message.

**Rejected alternatives:**
- The runner types into an interactive session's pane when an event comes:
  the pane is one a person may be attached to and typing in, and the
  keystrokes race with what the agent is doing.
- Keeping the variable and telling the hub the mode: a second field in the
  resume and a hub change for what the runner already decides at launch.

## Git in a sandboxed session works without writing `.git/config`

**Id:** 82e70deb-7cf9-4ea1-be2f-137186b20b2d
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3qb19f0r56zf (the maintainer's runner test of 0.1.0a8, 2026-11-11: `git switch -c <b> origin/main` failed on `could not lock config file .git/config`, as did `push -u`; `branch -D` warned; a `.gitmodules` permission warning on fetch); git 2.47.3 with a held `config.lock`, checked locally and in `test_the_session_git_needs_no_configuration_write`
**See:** runner.md#sandboxed-agents-git-redirects-are-pinned-other-clones-and-secrets-unreadable — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-11-11
**Revisit when:** the sandbox lets git write `.git/config` again, or git changes what `switch -c` or `push` store there

The sandbox keeps `.git/config` unwritable on purpose: what it sets can
run a program outside the sandbox. So the runner gives a session under
Claude Code's or Codex's sandbox, by `GIT_CONFIG_COUNT`,
`branch.autoSetupMerge=false` (a branch cut from a
remote one stores no upstream), `push.default=current` (a plain `git push`
pushes the branch to its own name) and `fetch.recurseSubmodules=false`
(fetch does not read `.gitmodules`, which the sandbox replaces with an
unreadable placeholder in a repository that has none). They override the
clone's own values, which in a runner's clone are a plain clone's: the
clone check refuses a key a plain clone has not. Without a sandbox, a
Claude Code or Codex session does not get those three settings, and the
clone's configuration stands for them. An antigravity session gets the
same three settings whether or not its sandbox is on. The start prompt of a
sandboxed Claude Code or Codex session names what still fails: `push -u`,
`--set-upstream`, `--track` and `branch -m`. `maity report` reads a
branch without an upstream as its own branch on the push remote
(report.md).

**Reason:** with these settings the plain commands an agent types work,
without the agent having to remember a flag in every session.

**Rejected alternatives:**
- Letting the sandbox write `.git/config`: hooks, `core.fsmonitor` or an
  alias there run code outside the sandbox the next time any git runs.
- Only telling the agent the flags (`--no-track`, an explicit refspec): an
  agent that forgets one fails, and a compaction loses the prompt's
  details.
- The three settings in every session, sandboxed or not (the first
  version of #1663): without a sandbox they overrode a repository's own
  tracking, push and submodule settings for no reason (review of #1663).
- Deny rules for `push -u` and `--track`: the push itself happens before
  the configuration write fails, so a deny would refuse a push that
  works; the prompt names them instead.

## The CLI tests drop the shell's git variables, so a placed session runs them without writing its clone's `.git/config`

**Id:** 09b8806b-ad72-484a-8891-3c24570cf770
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-e00g3ydhq2xc (CLI tests erroring at setup in a placed Claude Code session, 2026-11-13); design note on card tsk-0byeaemhpfx3 and the lead's decision on it, 2026-11-23; reproduced on main in a placed session (`test_state.py`, the `clone` fixture's `git init --bare`)
**See:** runner.md#git-in-a-sandboxed-session-works-without-writing-gitconfig — 82e70deb-7cf9-4ea1-be2f-137186b20b2d — as of 2026-11-23
**Revisit when:** the runner stops pinning the session's git through the environment, or a test needs a session's git variable it does not set itself

The autouse `_isolate` fixture drops every `GIT_*` of the shell before a
test (`conftest.isolate_git`) and sets only `GIT_CONFIG_GLOBAL` and
`GIT_CONFIG_NOSYSTEM`. A test that needs a session's variable sets it
itself: `placed` sets `GIT_COMMON_DIR`. The cause: a runner session sets
`GIT_COMMON_DIR` and `GIT_CONFIG_COUNT`/`KEY_n`/`VALUE_n` for its whole
run, and the fixtures' git inherited them. So `git init --bare`, `config` and `push -u` in the
`clone` fixture went to the session's own clone, whose `.git/config` the
sandbox keeps unwritable, and almost every CLI test errored at setup.

**Reason:** a test's git must reach only the repositories the test makes.
Outside a sandbox, a shell that sets these variables would let the
fixtures' keys land in the repository they name without an error.

**Rejected alternatives:**
- A per-placement sandbox allowance that lets the session write
  `.git/config` (tsk-0byeaemhpfx3): it would plant the fixtures' keys (an
  `insteadOf`, an upstream) in the agent's real clone, which the clone
  check then refuses, and it would open hooks and `core.fsmonitor` outside
  the sandbox (82e70deb).
- Dropping only the runner's own variables (`GIT_COMMON_DIR`,
  `GIT_CONFIG_COUNT`/`KEY_n`/`VALUE_n`): other `GIT_*` reach a test's git
  the same way. `GIT_DIR`, `GIT_WORK_TREE` and `GIT_INDEX_FILE` redirect
  it, and `GIT_CONFIG_PARAMETERS`, which Claude Code's sandbox sets in a
  placed session for its network proxy (seen in that session's
  environment), configures it.

## The sandbox's placeholders are hidden in `.git/info/exclude`

**Id:** c4c60f8e-d87f-44f6-bce6-97f2d5671af8
**Type:** workaround
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-3qb19f0r56zf (22 untracked files in a placed clone, 2026-11-11); `git status --porcelain --untracked-files=all` in a sandboxed `claude -p` run of 2.1.322 with the runner's settings in a scratch clone, 2026-11-11
**Revisit when:** a Claude Code version adds or drops a placeholder, or the sandbox stops creating them

Claude Code's sandbox puts an empty placeholder in the work tree's root
for each protected path that is missing (`.bashrc`, `.gitconfig`,
`.gitmodules`, `.mcp.json`, `.claude/skills` and others), and `git status`
listed all 22 as untracked. Before a sandboxed Claude Code start the
runner writes those of them (`adapters.CLAUDE_PLACEHOLDERS`) that are
missing or an empty directory, root-anchored, into the clone's
`.git/info/exclude` between two marker lines; the block is rebuilt at
every start, every other line stays. The agent cannot write `info/` itself
(GIT_PROTECTED), and inside the sandbox it cannot create those paths. A
path with content (a file, a link, a directory with entries) is not
listed: it is real, untracked work that `git status` must keep showing.

**Rejected alternatives:**
- Listing every path, whatever is there (the first version of #1663): a
  real untracked `.gitmodules`, `.mcp.json` or `.claude/skills/…` then
  vanished from `git status` (review of #1663).
- An entry in the repository's `.gitignore`: it would be every project's
  business, for files only this runner's sandbox creates.
- `core.excludesFile` through the session's environment, pointing to a
  file in the runner's state: the sandbox denies reading the runner's
  state, so git inside it could not read the file (inferred, not run).

## A placed Claude Code agent runs `maity` alone

**Id:** 996b6f48-a8d7-4b81-b977-33cef46bc4cc
**Type:** constraint
**Type:** incident
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-3qb19f0r56zf (the runner test of 2026-11-11: after its first `maity resume`, a placed agent ran `maity` in pipes and chains, read "this clone has not joined a project", took the hub for broken and stopped without `maity wait`; its session transcript); Claude Code 2.1.329's sandboxing documentation and settings reference (code.claude.com/docs/en/sandboxing, settings-reference `sandbox.excludedCommands`), read 2026-11-20: a call leaves the sandbox only when the entries cover every command in it, the trigger of this entry's **Revisit when**; a re-check on Claude Code 2.1.329 and 2.1.325 in a container with bubblewrap, no hub and a marker credential, 2026-11-20 (security round 5, S200): the sandbox probe of card tsk-nnmgvz773z5n (`claude_sandbox_probe.py`, from its branch, not merged) and 26 added lines, run without and, on 2.1.329, with the runner's hook; card tsk-f5fy2zq26xcy (from the review of #2019), 2026-11-20: the hook refuses `MAITY_WAIT_TIMEOUT` before `maity`
**See:** runner.md#sandboxed-agents-git-redirects-are-pinned-other-clones-and-secrets-unreadable — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-11-11
**See:** runner.md#a-placed-claude-code-agents-maity-line-is-one-plain-call-held-to-that-by-a-hook — 63492c65-e6bf-4fd8-9a73-5a599f11707e — as of 2026-11-13
**Verification:** contradicted — a runtime re-check on 2.1.325 and 2.1.329 (S200) did not confirm the exclusion matching this entry and 2fa61a18 record without the runner's hook; with the hook in place every tested line that is more than one plain call was refused before it ran, and a line with a command other than `maity` kept its `maity` inside the sandbox, without the credential. The details are with the lead
**Revisit when:** Claude Code matches `excludedCommands` per part of a compound command, or the credential becomes readable inside the sandbox

Claude Code's sandbox hides `.git/maity`, and only a command that matches
`excludedCommands` (`maity *`) runs outside it. A pipe or a chain that
does not start with `maity` does not match, so its `maity` runs inside
and finds no credential; a line that starts with `maity` and holds more
than the call is refused before it runs (63492c65). The start prompt of
a Claude Code placement says to run every `maity` command alone. When `MAITY_PLACEMENT`
is set and no credential is readable, `maity` says that instead of "has not
joined a project".

Needs review since security round 5 (S200): Claude Code 2.1.329's
documentation says `excludedCommands` is matched per command of a
compound call, which is this entry's revisit condition. The runtime
re-check on 2.1.325 and 2.1.329 (Source) found that Claude Code's
exclusion matching differs from what this entry and 2fa61a18 record; the
details are with the lead. A chain or pipe with a command other than
`maity` stays inside the sandbox, as above. With the runner's hook in
place, every tested line that is more than one plain call was refused
before it ran, and the plain forms the hook passes ran outside with the
credential, but for one: `MAITY_WAIT_TIMEOUT=5 maity wait`, which the
hook passes, stayed inside, so its `maity` finds no credential. Since
card tsk-f5fy2zq26xcy the hook refuses that line, and a placed agent
passes `maity wait --timeout N` instead (63492c65). Not run:
the probe's managed-settings and user-settings steps (they change the
files the container's own Claude Code reads), and its step for another
clone's credential twice ended without the one call it asks for (the
call that ran found the file hidden). `capabilities.CHECKED` stayed at
2.1.325 until the probe's run on 2.1.330 (53782ad6); whether that run
settles this entry is left to a person's re-check. The claim of 2fa61a18 and
the README's sentence on the checked behaviour were corrected on order
(S200): the hook, not the exclusion, holds a call with something in
front of `maity`.

**Reason:** the old message sent the agent to `maity join`, which it cannot
do, and hid that the cause was the shape of its own command.

**Rejected alternatives:**
- Making the credential readable inside the sandbox: repository code an
  allowed build or test command runs could then read it (ea36c196).
- Rewriting the agent's command in a hook: the harness owns the command.
  Hooks do run in a sandboxed placement, but the runner's own hook only
  refuses a line that is more than one plain `maity` call (63492c65); it
  does not rewrite it.

## A placed Claude Code agent's `maity` line is one plain call, held to that by a hook

**Id:** 63492c65-e6bf-4fd8-9a73-5a599f11707e
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-bg81webs911m (the lead's order for a PreToolUse hook on a `maity` line, before the other reads of the card), 2026-11-13; Claude Code's hooks documentation (code.claude.com/docs/en/hooks), read 2026-11-13: command hooks run unsandboxed, exit 2 refuses a PreToolUse call, `onFailure: "block"` (2.1.295 and later) refuses it when the hook fails or times out; Claude Code 2.1.325 on the agents' machine, 2026-11-13 (`claude -p` with `--setting-sources user`, the hook in a `--settings` file, `dontAsk`, no sandbox, no hub): the hook refused `maity --version > out1.txt` before it ran and passed `maity --version`, and a hook at a missing path refused `echo`; the first review round of #1752 (the version the failure policy needs), 2026-11-13; card tsk-54492gk4xp69 part 1 (the lead's order to refuse `maity runner` from a placed session's tool call), 2026-11-17; the fifth review round of #1942 (the order to refuse a line that names `maity` and holds a comment, a heredoc or more than one line, and to count quoted words in line order), 2026-11-18; the `excludedCommands` matcher of Claude Code 2.1.327 (native binary, sha256 `343c744baa14bfd38286a7cb90871051f04379956da6c5b803a9e66019a76ac9`), read statically only in the sixth review round of #1942, 2026-11-18: the readings differ, and nothing was checked live; the sixth review round of #1942 (the order to hold a `maity` line after variable assignments or a wrapper command to the same rules, whichever way the exclusion matches), 2026-11-18; the seventh review round of #1942 (the decision to replace the wrapper list by one rule: only variable assignments may stand before `maity`, anything else is refused outright), 2026-11-18; a review leg of the seventh round (the confirmation that a word whose path ends in `/maity` counts as `maity` in every position, and the order to name that rule and test it), 2026-11-18; the eighth review round of #1942 (review A1269 and its order: a word counts as `maity` or `runner` also with the backslashes and quotes left in it taken off, the line starts with `maity` only when its first word is `maity` alone, and the sentence that assignments cannot run another program goes; review A1271 on the same start of the line), 2026-11-18; review A1270 of the seventh round, relayed in message 162483 (a quoted or escaped first word skipped before `maity`, `$"…"` locale quoting, quoted text read again one level less than `calls_runner` reads it, mutants that survived), 2026-11-18; the decision of the eighth round (message 162185) to allow only assignments to a list of names before `maity`, and every `+=` refused, 2026-11-18; review A1269 and the decision of the eighth round that amends 162185 (message 162361, relayed in 162371 and 162378): no `MAITY_*` wildcard, only `MAITY_` names documented for agents, every runner-trusted name refused and a guard test for the list, 2026-11-18; the inventory of the `MAITY_` names in `cli/src/maity` at d6474bb5 for that decision, 2026-11-18; the ninth review round of #1942 (review A1309 and the order in message 163399: a word that holds literal brace alternatives counts by each alternative; lowercase and bare `LC_` names before `maity` stay refused), 2026-11-18; the tenth review round of #1942 (review A1337, and the lead's order in message 164326 after the decision in message 164294 to do it in one round: a word's brace expansion, joined with the text around it, counts by each word it makes, capped at 256 words, a word over the cap refuses the line, and the reason the ninth round gave for leaving such names unread was wrong), 2026-11-18; the eleventh review round of #1942 (review A1371, and the lead's decision in message 165140: a letter range's step may carry a sign, and a word that holds an unquoted `{` and also a quoted or escaped `{`, `}` or `,` is not read and refuses the line, fail-closed, quote-aware expansion left for a later card), 2026-11-18; Bash 5.2.21 on the author's machine, 2026-11-18: `{a..e..+2}` and `{a..e..-2}` make `a c e`, `{e..a..+2}` makes `e c a`, `{a..e..0}` and `{a..e..+0}` make `a b c d e`, `{a..e..++2}` stays as it is; review A1372 of the tenth round, relayed in the twelfth review round of #1942 (Bash's rule for when a `}` closes a brace group, and the quote removal after a range of mixed letters), 2026-11-18; Bash 5.2.21 on the author's machine, 2026-11-18: the closing rule, ranges of mixed letters, number ranges and their zero padding, compared word by word with the hook's expansion; review notes of the eleventh round's head, relayed in the twelfth review round of #1942 (message 165755: other fail-open forms of the mixed-word refusal, a crash on a long step, false refusals of quoted programs), and the decision of the twelfth round (message 165756, relayed in 165786): quote-aware brace expansion replaces the mixed-word refusal, a fuzz test against Bash in CI, the step bounded as Bash bounds it, a failing hook refuses, 2026-11-18; the CI run of #1942 at b6d523e6 on Ubuntu 26.04 (job 135108287127), whose Bash expanded a word otherwise than the hook's 5.2 rules, and Bash 5.3's `braces.c` (Ubuntu's 5.3 source), read 2026-11-18; reviews A1406 and A1407 of the twelfth round's head, relayed in the thirteenth review round of #1942 (messages 166319 and 166393), and the lead's ruling for that round (message 166401, relayed in 166408): a line with a construct the hook does not model exactly is refused, 2026-11-18; the S200 re-check on Claude Code 2.1.329 with the runner's hook, 2026-11-20 (996b6f48: `MAITY_WAIT_TIMEOUT=5 maity wait` passed the hook and its `maity` found no credential; lines with only the other allowed names before `maity` got it), and card tsk-f5fy2zq26xcy from the review of #2019 (the order to take `MAITY_WAIT_TIMEOUT` off the list, with `maity wait --timeout N` as the way out), 2026-11-20, and the lead's ruling on it (the hint in its own reason, only for a prefix that assigns `MAITY_WAIT_TIMEOUT`), 2026-11-20; the review of #2024 and card tsk-12zb1s0zgdjw, 2026-11-20: a correction to how the hook reads backticks, with a Bash differential test, and the lead's ruling to keep the timeout hint for any unquoted word before `maity` that reads as an assignment to `MAITY_WAIT_TIMEOUT`, after `env` included, and to correct only its wording; the first and second review rounds of #2026 (both review legs, and the lead's and security's reset of the scope), 2026-11-20: substitutions and expansions that hide the name, read as a correction with a Bash differential test, and the boundary of what the hook guarantees; card tsk-wc9ayykt4hdg (the order that the hook hold on its own where `maity` meets a control character or a Unicode space, by either of two options), 2026-11-20. The grammar, the version gate and the rejected alternatives below are the author's, not yet fully reviewed
**See:** runner.md#a-placed-claude-code-agent-runs-maity-alone — 996b6f48-a8d7-4b81-b977-33cef46bc4cc — as of 2026-11-13
**See:** runner.md#claude-codes-sandbox-runs-strict-or-not-at-all — 3c074f5a-6245-4fd9-82a2-09b543738394 — as of 2026-11-13
**Verification:** uncorroborated — what this entry says of Claude Code's sandbox exclusion rests on static readings of its 2.1.327 binary that differ from each other; none was checked live, and the hook relies on none of them
**Revisit when:** Claude Code can exclude a single call from its sandbox rather than a pattern over the command line; Claude Code's sandbox exclusion is checked live; the Claude Code version the runner starts changes; `maity` runs inside the sandbox and needs no exclusion; hooks stop loading from a `--settings` file under `--setting-sources user`; the names allowed before `maity` change; the brace limit (`BRACE_LIMIT`) changes, or Bash changes its brace expansion or its quote removal; the hook models a refused construct exactly, or a refused construct turns out to cost placed agents; the runner stops accepting Claude Code versions older than 2.1.295 even with `require_sandbox = false`; opencode gets an OS-level sandbox (tsk-nynpvag9zvhh)

Under its sandbox, a placed Claude Code session runs a hook before every
tool call (`runner/plaincall.py`), written by the runner into the
session's settings beside `excludedCommands`. A command line that starts
with `maity` passes only as one plain call: words of letters, digits and
`_-./:=@%+,~^#`, a backslash before any character but a newline,
single-quoted text, and double-quoted text without `$`, a backtick or
`!`, with no newline inside. Anything else on such a line (a pipe, `;`,
`&&`, `||`, `&`, a redirect, `$(…)`, backticks, `<(…)`, a heredoc, a
`$`) is refused before it runs, with the way out: the text in a file in
the clone, passed with `--body-file`. So `maity say … - <<'EOF'` does not
run for a placed Claude Code agent. Before looking for `maity`, leading
comment lines and blank lines are skipped, as Claude Code skips them when
it reads a call (S200, below), and so are leading spaces and characters a
plain call may not hold, so a line counts however the harness trims it; a character a plain call may hold
(`/`, `.`, `:` and the like, a quote, a backslash) is not skipped, so a
quoted or escaped first word (`"[" maity`, `"" maity`) is a word of its
own before `maity`, and the line starts
with `maity` only when `maity` is followed by a space, a tab, an operator,
an expansion (`$`, a backtick) or the line's end: a first word that only starts with `maity` is read by
the word split below like any other word. On a line that does not start
with `maity`, where `maity` is a word (as the word split below reads the
line, also a word of quoted text read again, a word that reads
`maity` once the backslashes and quotes left in it are taken off, and a
word with a brace one of whose alternatives reads `maity`; in any
case and by any path), only assignments to a short list of names may
stand before it: `NO_COLOR`, `LANG`, `LC_*` and
`TZ` (`ALLOWED_BEFORE_MAITY`), each by its exact name in capitals
(`LC_` followed by at least one capital, digit or underscore), written unquoted with `=`, one or several, quoted values allowed. The value is
not judged there; the one-plain-call rule refuses one that expands. Such
a line is held to the same one-plain-call rule. Anything else before
`maity` refuses the line outright: an assignment to any other name, or
with `+=`, a command word by name or path, whatever command it is, a
shell keyword, `!`, a redirection or fd duplication, a subshell or a
group, and `maity` by a path. The reason
names the plain form, `maity …` at the start of the line, and
`--body-file` for text that mentions `maity`, since such text is refused
as well (`echo maity | cat`, `git log --grep maity`). A word whose path
ends in `/maity` (in any case) counts as `maity` in every position, so
`cd /some/path/maity && make` is refused outright. A command
substitution in any form (backticks included, also inside double
quotes, or `$(…)`) that names `maity` is refused too, since the shell
reads the substitution's text as a line of its own, and an expansion
glued right after `maity` holds the line to one plain call, since it may
make nothing. The hook guarantees that a line Claude Code may take out
of the sandbox, `maity` after only the allowed assignments, runs only as
one plain call; names assembled from expansions are left to the sandbox
and to the CLI's own guard (#2016, `runner_own_file`). Rejected: reading
how expansions assemble a name, tried in the first review round and
dropped, since its rules refused ordinary agent commands
(tsk-12zb1s0zgdjw: a correction to the reading, with a Bash
differential test, not a new decision). A line in which
`maity` is no word, only part of a longer one (`maity.md`, `maity/`, a
clone directory named after a handle such as
`/some/path/maity-coder-claude-004`), is left to the permission rules,
apart from the two rules below.

Beyond that, on any line, whatever it starts with, two rules refuse a
call (tsk-54492gk4xp69, part 1). First, a line that names `maity`
anywhere (in any case, also with quotes or backslashes between its
letters) is refused when it holds a comment (a `#` at the line's start or
after a space or an operator, quoted or not), a heredoc operator (`<<`,
quoted or not) or more than one line: the hook does not read such a
line to the end, so it does not try. A line whose quotes never close,
or that holds `$'…'` text with a backslash or an unquoted `$"…"`
(Bash's locale quoting, whose text a translation may replace), is
refused whatever it holds. Second, a word `maity` followed later by a
word `runner` is refused (`calls_runner`), whichever commands or
operators stand between them. The check splits words at unquoted spaces,
tabs and operators and takes quotes and backslashes off; a word counts
as `maity` or `runner` also once the backslashes and quotes left in it
are taken off, and a word that holds a `{` also as each part of it
between `{`, `,` and `}`: the shell may make a word of its own of each
literal alternative of a brace, so a brace that holds both words counts
as `maity` followed by `runner`, and one whose alternative is `runner`
counts as `runner` after a `maity` word or a word the shell expands. A
word that holds a `{` counts as well as each word its brace expansion
makes, the alternatives joined with the text around them
(`{mait,--for=}y` makes `maity` and `--for=y`; nested braces and several
brace groups in one word expand as Bash expands braces, quoted and
escaped characters as text, letter
ranges such as `{a..e}` included, with a step that may carry a sign as
in Bash 5.2: the sign does not count, the endpoints give the direction,
and a step of 0 counts as 1), up to 256 words (`BRACE_LIMIT`). The hook
reads braces by Bash's own rule (`braces.c`) for when a `}` closes a
group: a `{` opens one only when a later `}` closes it, and that is the
first `}` outside nested braces after a `,` or a `..` outside nested
braces (a `..` right before that `}` does not count); a `}` before that is text in the group, and the scan goes on. A
`{` at the word's start, or after a space, that a `}` follows is text
(`find . -exec ls {} \;`), and a `{` that no `}` closes is text while a
group after it still expands. A group without a `,` is a range or text.
The braces are read quote-aware: the expansion is made from the word as
it is written, and quoted and escaped characters (empty quotes and
substitutions too) are passed over as Bash passes over them, so they
open, close and split no group. Each word the expansion makes then has
its quotes and backslashes taken off, as the shell's quote removal takes
them off; that also takes off the backslash a range of mixed letters
makes (such a range passes ASCII 91 to 96, the `\` among them). The
word's text, its quotes taken off, and each word its expansion makes
(split at spaces and operators) are expanded as well, as a shell that
reads them again expands them, and what that makes is read again, up to
four readings deep; a word that would still change in a further reading
is not read. Bash 5.3 reads some braces otherwise than
5.2: a `..` after a group's first `,` does not count, and a group with a
`..` and no `,` opens only when its text starts like a range. The hook
makes the words of both versions, so either may run the line. A range
that makes a backtick, which the shell
reads as the start of a command, is not read. A word
whose expansion makes more, that holds more than 256 brace groups, whose
braces nest deeper than the hook's stack allows, whose scan takes more
steps than a bound set by the word's length, or whose braces hold a
part this reading does not cover is not read: it
counts as `maity` and as `runner`, so it refuses the line. A range end
or step with more digits than an integer holds is text, as in Bash, and
a call the hook fails on is refused. Each part's
words are made only up to the limit and counted before they are joined,
so a word that would make millions costs no more than one at the limit.
A number range (`{1..9}`) makes only its first number for the check: its
other words differ from that one only in digits, and neither name holds
a digit, so `{1..1000}` passes. Tests compare the hook's expansion
with Bash's on generated words, unquoted, quoted and escaped, with a
fixed seed and a fresh one each run: no word may pass that Bash makes
into `maity` or `runner` unless the hook counts it as such or does not
read it. The split itself expands nothing and knows no comments or
heredocs, which is why the first rule refuses those lines rather than
reading them. A word the shell would
still expand counts as `maity` before a later `runner` word, and as
`runner` after a `maity` word in the same text; a word that starts with
an unquoted `~` and holds no `/` counts as one the shell expands. Quoted
text that holds spaces or operators is read again the same way, four
levels deep, and its words count in the line's order with the words
around it, so `maity` in one quoted text and `runner` in a later one
refuse the line; text nested deeper is refused, whatever it holds. Text
is not told apart from a call: `maity say … runner`, quoted or not, is
refused too, and the reason points to `--body-file`. Those commands are
the runner's own: it starts its in-session ones through the launch, the
pane's pipe and this hook, never through an agent's tool call, so no
placed session needs one.

Not read: values the hook cannot know, such as globs matched against
files and expansions of variables or of input. The check is a second
line behind the sandbox, not a parser of every shell form.

Corrected in the tenth review round of #1942: the ninth round counted a
word with a brace only by the parts between `{`, `,` and `}`, and left a
name the shell builds by joining those parts with the text around them
unread, as a command built from expansions, on the reading that such a
join leaves an extra word `maity`'s parser rejects. That reading was
wrong: an option that takes a value swallows the extra word
(`{mait,--for=}y {--for=,runne}r status` makes
`maity --for=y --for=r runner status`), and the joined forms are known
from the line alone. So the brace expansion is now made, up to the
limit, and the boundary of what is not read is only what the line does
not hold. Letter ranges are expanded on the author's reading that they
are as knowable as alternatives (`{l..m}aity` makes `maity`); the order
named alternatives only.
The hook does not depend on how Claude Code's sandbox exclusion matches
`maity *`. It fails closed on a line where `maity` is a word after
anything but the allowed assignments: such a line is refused, and one
after allowed assignments only is held to one plain call, as a line that
starts with `maity` is; a later `runner` word or an expanding word
refuses it either way. The shell does not read an assignment's words
again, and the hook does not judge what an assignment sets. An
assignment can still choose the program the shell runs or load code
into it (`PATH`, `LD_PRELOAD`, `PYTHONPATH`, `BASH_ENV` and the like),
so the names that may stand before `maity` are allowed by a list, and
every other name is refused. Claude Code's matcher
(2.1.327, native binary, Source) was read statically only; the readings
differ, so the hook does not rely on it. The differing static readings
are in the round-6 review record of #1942.
Telling the runner's own starts apart by who starts them, not by the
line, is the card's later part.

Rejected: reading the line the way `maity`'s parser and the shell would
(the first version of this check: commands split at operators, maity's
leading options walked to its subcommand). Each rule it had to mirror was
one more place to differ from the real parsers, and review found such
differences. Rejected as well: teaching the word split comments and
heredocs (the fourth round's review proposed it). It would be one more
form to mirror; refusing every line that names `maity` and holds one
costs little, since a placed agent's `maity` call needs neither. Refusing every `maity … runner` word order, and every
line the check cannot read to the end, costs refusing text that holds
both words (quoted text included), comments, heredocs and several lines
beside a `maity`, deeply nested quoting, lines with an unclosed quote
and lines with `$'…'` text that holds a backslash or with `$"…"`,
and lines with a word whose braces make more than 256 words or that the
hook does not read,
whatever they name;
each has a way out (a file with `--body-file`, one command per line
without a comment, a line without the nesting, or `printf` with single
quotes for the escapes, plain double quotes for `$"…"`). Rejected for
`$'…'` text: decoding its escapes, one more form to mirror; for `$"…"`,
reading it as plain double quotes, since a translation catalog can
replace its text.

Rejected for words that mix unquoted braces with quoted or escaped
brace characters (the eleventh review round), and chosen in the twelfth:
quote-aware brace expansion now, that is, expanding only the braces the
shell sees and keeping quoted ones as text. The eleventh round rejected
it: it would also stop refusing such words that name neither `maity`
nor `runner`, but it is more work, and refusing the word fails closed in
the meantime; it can follow as a card of its own. The twelfth round
reversed that (message 165756) and reads braces quote-aware, as above.

Rejected in the twelfth review round, after it was the decision of the
eleventh (superseded there by quote-aware expansion): refusing a word
that holds an unquoted `{` and also a quoted or escaped `{`, `}` or `,`,
as not read. It still failed open after three rounds of review, and it
refused everyday one-liners whose quoted programs hold braces with
quoted commas (`awk`, `jq`, `python3 -c`).

Decided in the thirteenth review round (the lead's ruling, message 166401):
the hook refuses a line that holds a construct it does not model
exactly, instead of modelling it. The brace reading above stays only for
plain braces. Refused are, at the least: `eval`, `source` or `.` as a
command, `trap`, and a shell's `-c` with a word after them that is not a
plain literal (no quotes, escapes, braces or expansions); `$'…'`; a
backslash-newline outside single quotes; a word with a brace the shell
may expand that also holds `${`, `$(`, a backtick or a process
substitution, joined across the parentheses that split it for the hook;
a backtick whose text holds a quote, a backslash or a `#`, or that never
closes; a `${` whose text holds a quote, a backslash or a backtick; a
comment on a line with a `{`; an unquoted heredoc whose body holds `$(`
or a backtick; and a quote that never closes. Heredoc bodies are taken
out before the line is read, so a plain heredoc passes, braces in its
body included, and so does a `$(…)` in double quotes, read to its `)`
with its own quotes passed over and kept in one word, a heredoc with a
quoted delimiter in it included (an unquoted one there, braces in such
a body, a body whose end the hook does not read exactly, or a comment in
the `$(…)` still refuse the line). In quoted text read again as a line,
only the `eval` rule counts, and only beside a `{`: such text may be
plain text in a `maity` call. The reason names the constructs, with
`--body-file` as the way out.

**Reason:** after twelve rounds of review, each of which found another
lexer corner that let a line through, modelling Bash's reading construct
by construct did not converge; refusing a construct that is not modelled
fails closed by construction. A refused `eval` or `bash -c` costs a
placed agent almost nothing, since it runs `maity` plain; plain heredocs
and substitutions keep passing, since those cost.

Rejected: modelling each construct exactly (continuations before `$'`,
`${` and `$(`; comments, heredocs and backticks beside braces; `eval`
chains past the reading bound; `${…}` inside a group): it did not
converge after twelve rounds.

Rejected for the names before `maity` (the eighth review round): keeping
every variable name and only rewording what the rule claims, since an
assignment can choose the program or load code into it whatever the
text says; and a list of refused names, which leaks the way the list of
wrapper commands of the fifth and sixth rounds did: a name nobody listed
passes.

Rejected as well: `MAITY_*` as a wildcard (the eighth round's first list,
message 162185; review A1269 and message 162361). The runner, its
supervisor and the placement set `MAITY_` variables that decide what
maity trusts: `MAITY_PLACEMENT` switches on the placed session's rules,
`MAITY_GIT_DEVICE` and `MAITY_GIT_INODE` name the `.git` maity accepts
(the device since tsk-er1nymh4te1h), `MAITY_GIT_PRIVATE`
where git's private repository and the runner's records are,
`MAITY_STATE_DIR` the state directory and with it the credential and the
identity, `MAITY_SUPERVISOR` the session's mode at the hub,
`MAITY_RUNNER_CONFIG` the runner's own config, `MAITY_ERROR_LINE` the
supervisor's error channel, and `MAITY_SCRATCH` the scratch. One of them
on a line that runs `maity` outside the sandbox replaces the runner's
value with the agent's. So no runner-trusted name stands on the list.
`MAITY_STATE_DIR` stays off although docs/agents.md tells
agents to set it: that is for a second instance or a join outside a
runner's clone, where the hook does not run, and inside a placement it
is the runner's.

Since card tsk-f5fy2zq26xcy no `MAITY_` name stands on the list at all.
The eighth round had allowed `MAITY_WAIT_TIMEOUT` (cli.py `WAIT_ENV`,
docs/agents.md "Waiting on your harness"), the one name documented for
agents and read by the CLI. The S200 re-check (996b6f48) found that
`MAITY_WAIT_TIMEOUT=5 maity wait` passed the hook and then ran without
the credential, so the call failed although the hook had let it through.
The hook now refuses that line outright. A refused line with any
unquoted word before its first `maity` that reads as an assignment to
`MAITY_WAIT_TIMEOUT` gets its own reason (`WAIT_TIMEOUT_REFUSED`), which
names `maity wait --timeout N` ahead of the shared one: the word may
stand first, after `env`, as an argument or after an operator. Stopping
at the first word that is not an assignment was rejected, since it would
drop the hint for `env MAITY_WAIT_TIMEOUT=5 maity wait`, where the lead
ruled it right (review of #2024). Every other refused prefix keeps the
shared reason, so it carries no hint that does not apply (the lead's
ruling on the card).
docs/agents.md, docs/runners.md and the README tell a placed agent to
pass the flag. `MAITY_WAIT_TIMEOUT` itself
keeps working where the hook does not run (other harnesses, a plain
shell, a cloud environment's settings). Rejected: correcting only the
docs and leaving the name on the list, since the hook would then still
pass a line that cannot work in a placement; the card asked for the list
and the docs to agree.

`test_plaincall.py` keeps the list honest: it scans
`cli/src/maity` for `MAITY_` names in string literals and fails when one
is neither runner-trusted (its fixed `RUNNER_TRUSTED`) nor agent-facing
(its fixed `AGENT_FACING`, each name documented in docs/agents.md and
read by maity), and when any `MAITY_` name, a runner-trusted one or a
pattern, is on the list or matched by its assignment rule. A new
agent-facing variable is added to `AGENT_FACING`, not to the list.

The hook is the runner's own interpreter and module (`-I -m
maity.runner.plaincall`; on an ssh host `<maity> runner plaincall` with
the host's `maity` by its absolute path, as for the loop, 92a3aa0a), outside the clone and not the agent's to change. It has no
matcher, so it sees every tool, and checks any tool input with a
`command`. A hook that fails, cannot start or times out refuses the call
(`onFailure: "block"`), and unreadable input is refused too. The session's
settings set `disableAllHooks: false` over the agents' user settings.
Because the hook's refusal on failure needs `onFailure` (Claude Code
2.1.295), the runner switches Claude Code's sandbox on only from that
version (`capabilities.sandbox_version_ok`); an unknown or unreadable
version counts as older, and so does a prerelease of 2.1.295 (SemVer
sorts `2.1.295-rc.1` before `2.1.295`; build metadata does not count).
Where the sandbox's tools are there, such a start is refused unless
`require_sandbox = false` (92a3aa0a); then, and on a host without the
tools, the session runs unsandboxed (`sandbox_unavailable`), with no
exclusion for the hook to guard. The hook's shell form ends in `|| exit 2`, so a hook that cannot
start or fails refuses the call on any version; only a timeout needs
`onFailure`.
opencode, which runs without a sandbox and gets no hook, has rules meant
to allow `maity` only as one plain call after its allows; whether these
rules hold for every line shape is not verified. Without a sandbox those
rules are not a boundary either, so an opencode agent is treated as able
to run any command as the agents' OS user (req-kezp8rppfhn5).

Where a line's command starts is read past its leading comment lines and
blank lines (`_past_comment_lines`, security round 5, S200), the way
Claude Code reads a call: a comment line and a `maity` call under it
count as a `maity` line. That moves only the decision
where the command starts; `plain` and `read_whole` still read the whole
line, so such a line is refused as more than one plain call. Leading
assignments were already read past the same way: to the allowed names
the line is held to one plain call, to any other name refused outright,
and an assignment word that itself counts as `maity` (a value whose path
ends in `/maity`) is not read past. Reading past a comment line can make
no line pass that names `maity`: the whole line then starts with a `#`
or holds a newline, and `read_whole` refuses it (a test runs every
listed line under comment lines). The live re-check of S200 is in
996b6f48.

Since card tsk-wc9ayykt4hdg (2026-11-20), a line that names `maity`,
also once such characters are taken out, and holds a control character
other than a tab or a newline (C0, DEL, C1) or a space other than the
ASCII one (each character Python counts as a space, U+0085 and the
Unicode spaces among them) or a format character (Unicode category Cf:
U+180E, U+200B, U+FEFF, the zero-width joiners, the word joiner, the
soft hyphen and the bidi controls, all invisible, counted since the
review of #2070) is refused (`odd_spacing`). The check runs after the other rules, so a line they
refuse keeps its reason. The shell splits words only at a space, a tab
and a newline: `maity` followed by a carriage return, a vertical tab, a
form feed or a no-break space was part of a longer word to it, and no
rule above held such a line, while a harness that splits at that
character would read `maity` as the command. Rejected: the card's other
option, holding a line in which `maity` is followed by any character
outside the word set to one plain call. It covers only the character
right after `maity`, not one between an allowed assignment and `maity`
(`LANG=C`, a no-break space, `maity`) or between its letters, so the
hook would still depend on how the harness splits. The cost: text that
names `maity` and holds such a character (a no-break space in quoted
text) is refused as well, with `--body-file` as the way out; a line
that does not name `maity` is left as before.

**Reason:** only `maity` itself needs to run outside the sandbox. A line
that holds more than maity's call is held to the rules every other
command is, and the check does not rely on the shell to tell the parts
apart. A grammar of what may appear rather than a list of operators: a
spelling nobody listed (`${X@P}`, `$'…'`) falls outside it.

**Rejected alternatives:**
- A narrower `excludedCommands` pattern: the exclusion is a pattern
  over the line, and nothing in it says what may not follow `maity`.
- Deciding only the lines the exclusion lets out of the sandbox, by
  mirroring how it matches: that is the harness's behaviour, read only
  statically, with readings that differ, and it can change with any
  release; deciding every line in which `maity` is a word does not
  depend on it (sixth review round of #1942: fail closed whichever
  build runs).
- An allow-list of wrappers (`env`, `nice`, `sudo` and the like) whose
  `maity` line is held to one plain call, the sixth round's shape: a
  prefix nobody listed stays open, and a listed word that reads its
  arguments again defeats the plain-call check
  (seventh review round of #1942). Refusing every prefix but variable
  assignments costs refusing text that mentions `maity` as a word after
  another command; it has a way out (`--body-file`).
- Parsing each wrapper's options to find the command it runs: one more
  parser to mirror, for each command that may stand before `maity`.
- A list of refused operators (the order's first shape): an expansion
  nobody listed would pass.
- Letting heredocs through: their line holds `<` and a newline like any
  other redirection; a file in the clone carries the same text.
- `maity` checking its own command line: a program sees its arguments,
  not the line around it; a redirect is done before it starts.
- The hook in exec form (`args`): the shell form with the runner's
  quoted paths also runs on a harness version that predates exec form.
- No exclusion for `maity` at all: a larger change, for a card of its
  own.
- Only a warning for a Claude Code older than 2.1.295 (the first round
  of #1752): there a hook that fails or times out lets the call through,
  so the promise above would not hold for a version the runner accepts
  (review of #1752).
- Refusing every Claude Code placement on such a version, sandbox
  required or not: without the sandbox there is no exclusion and nothing
  for the hook to hold; a runner without `require_sandbox` already runs
  such sessions where the sandbox's tools are missing.
- Letting a comment line before a plain `maity` call pass, which a
  literal reading of S200's note ("skip comment lines") allows: it would
  undo the fifth review round's refusal of a line that names `maity` and
  holds a comment, a decision a person made, and the hook would have to
  read the comment exactly; the note was read as deciding where the
  command starts, which fails closed. Letting an assignment to any name
  stand before `maity` was rejected the same way: an assignment can
  choose the program or load code into it (the eighth round, above).

## A sandboxed Claude Code start needs the hook to run; an old or unknown version is refused where the sandbox could run

**Id:** 92a3aa0a-eed2-412a-9bad-5d0af30e7add
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-bg81webs911m, the follow-up to #1752 the lead ordered (seq 127403, 127806, 128291) with the review of #1752 (hcrb, seq 128028: a version token needs its boundaries), 2026-11-14; Claude Code's settings documentation (managed settings take precedence over a `--settings` file; `disableAllHooks`, `allowManagedHooksOnly`). Which paths and switches count is the author's reading, not checked against a managed Claude Code install
**See:** runner.md#a-placed-claude-code-agents-maity-line-is-one-plain-call-held-to-that-by-a-hook — 63492c65-e6bf-4fd8-9a73-5a599f11707e — as of 2026-11-14
**Revisit when:** Claude Code reads managed settings from another place or under another switch, or reports whether hooks are on; a host without bubblewrap must run Claude Code sandboxed; the opt-out `require_sandbox = false` is no longer used; agents on an ssh host may install their own `maity` on purpose

Four rules hold a sandboxed Claude Code session to the hook of 63492c65:

- **Settings that switch hooks off refuse the start.** Before every
  sandboxed Claude Code start (supervisor `_refusal`) and in
  `maity-runner check`, the runner reads the managed settings (Linux
  `/etc/claude-code/managed-settings.json` and each `*.json` in
  `managed-settings.d/` beside it, macOS under `/Library/Application
  Support/ClaudeCode/`; on an ssh host the Linux paths, read there) and
  the agents' user's `~/.claude/settings.json`
  (`capabilities.claude_hooks_off`). `disableAllHooks` or
  `allowManagedHooksOnly` set to anything but `false` in a managed file,
  or `allowManagedHooksOnly` in the user's, refuses the start
  (`harness_refused`) with the file and the switch in the log. A managed
  file that is not a JSON object, cannot be read, or a host that cannot
  be asked counts as switched off. The user's `disableAllHooks` does not
  count: the session's own settings file sets it back to `false`.
- **The hook starts the host's `maity` by its absolute path.** On an ssh
  host the runner looks `maity` up on `agent_path` once per connection
  (`targets.pin_maity`) and writes that path into the hook and the loop
  (`Ssh.maity_path`); a host without it, or with a path that is not plain
  (`/` and `A-Za-z0-9._+-`), is refused. Locally the hook already is
  the runner's own interpreter by its absolute path.
- **An old or unknown version is refused where the sandbox could run.**
  `require_sandbox` has three values (`capabilities.sandbox_refused`):
  `true` refuses any start without the sandbox, `false` none, and unset
  (the default) refuses Claude Code when its sandbox tools are there but
  its version keeps the sandbox off (older than 2.1.295, a prerelease of
  it, or unknown; `capabilities.sandbox_held`, `Target.held`). A host
  without the tools runs unsandboxed as before, with a warning.
- **A version is a token of its own.** The probes read a version only
  between the start, a blank, `(` or `v` and the end, a blank, `)`, `,`
  or `;` (`capabilities.VERSION`). `2.1.295+` or `2.1.295-_dev` is no
  version: the probe keeps the whole line, which the gate reads as
  unknown, so the rule above refuses it.

**Reason:** the sandboxed session relies on the hook for its `maity`
line (63492c65). Managed settings win over the session's `--settings`
file, so a switch there would start the session without the hook, and
an unsandboxed start of a version that the gate refuses was the same
outcome by another way. Refusing, with the reason in `check` and the
log, leaves the choice to the operator: remove the switch, update Claude
Code, or opt out with `require_sandbox = false`. A name looked up on a
session's PATH is whatever comes first there; the path found once on the
configured `agent_path` is the one `check` reported.

**Rejected alternatives:**
- Starting unsandboxed when hooks are switched off: the session would
  run with the exclusion for `maity` and no hook, or without its sandbox
  where the operator installed one.
- Checking the settings only in `maity-runner check`: managed settings
  change without the runner; they are read at every start.
- Making `require_sandbox = true` the default: a host without
  bubblewrap, where Claude Code has never run sandboxed, would stop
  starting agents with no change on it.
- A `PATH` check at each start instead of the absolute path: the hook
  runs with the session's environment, not the one checked.
- Taking the leading part of a malformed version token as the version:
  `2.1.295+` would pass the gate as `2.1.295`.

## Placed agents open and read their pull requests through `maity gh`, pinned to the clone's repository

**Id:** 9f43804d-cfdc-4496-b07b-b01e65fc6410
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the maintainer's decision on req-mvywh1gykvpg (option o1), 2026-11-11, recorded on card tsk-3qb19f0r56zf: placed agents open their pull requests themselves, scoped to the project's repository; the shape (a maity command instead of gh rules) by the lead on #1663, messages 113208 and 113224; `pr list` and its fixed four fields by card tsk-m7vpf3b3zfss and the lead's approval of its scope, 2026-12-02; its head branch check by reviews A3182 and A3183 of #2364 and the closing review of its second round (exactly `HEAD`), and the lead's brief and go on them (git's rules, fail closed on a name refused, non-ASCII letters taken, Unicode spaces and format characters refused, a 1024-byte bound), 2026-12-03; the test through overlap.sh itself by card tsk-mee02aedta3t after #2396 (PRs 2364 and 2396), 2026-12-04
**Revisit when:** the runner gets a forge credential per placement or per repository (tsk-anek9pkb5r82), a harness's sandbox can deny reading a file to one command and allow it to another, a placed agent's tool needs more than the open pull requests' four fields from `pr list` (closed or merged history, files, the base), or git changes its rules for a branch name or `tools/overlap.sh` its row check

Every placed session denies `gh` and `gh *` (`adapters.GH_DENIED`);
under the harness's sandbox, which the rules rely on, no placed session
runs gh (without it, see the second known gap). A repository's grant sets `pull_requests = true`,
and its agents then run `maity gh pr create`, `maity gh pr view` and
`maity gh pr list` (`maity/ghpr.py`). Like every `maity` call, it runs outside the harness's
sandbox. It takes only the options it knows, with no abbreviations, so
bundles such as `-dR` are refused. It does not take `--repo`, a URL, or an
option gh would read a file with. It starts gh with `--repo=` set to the
repository the runner recorded at launch (`pull_requests`, in its directory for the agent
since 818828af; `.git/maity/pull_requests` before), and
it gives gh only the environment it names (`ghpr.ENV_PASSED`: `HOME`,
the locale, the temporary directory, proxies and certificates), so no
variable names another repository, configuration or login, or a program
to start. gh runs in an empty directory of its own, never in the clone,
and maity names the branch (`--head`, the pull request to view), read
with its own pinned git, so gh's git reads nothing of the clone's `.git`.
maity reads a `--body-file` itself and passes it to gh on standard input. `maity gh pr view` never
uses gh's own text view: without `--json` it asks gh for a fixed list of fields (`ghpr.VIEW_FIELDS`,
plus `comments` with `--comments`) and prints them as text itself. gh's text view builds its query
by gh's version, and an older gh (2.46, a distribution's package) asks for `projectCards`, which the
forge now refuses, so every plain `gh pr view` failed on such a runner (the E2E of #1663).
`maity gh pr list` (tsk-m7vpf3b3zfss) lists the open pull requests of the same pinned
repository with four fixed fields (`ghpr.LIST_FIELDS`: the number, the head commit, the head
branch, whether the head is on a fork), a line each in the shape `tools/overlap.sh` builds and
checks, or the same as a JSON array with `--json`. It reads no more than `pr view` already does:
`pr view <n> --json <any field>` reads any one pull request of that repository, and numbers can
be walked; the list returns four fields of the open ones in one call. So its grant is that of
`pr create` and `pr view`, not a lead command's. It is all or nothing: maity asks gh for one more
than `--limit` (200 by default, at most 1000) and lists none when more come back, and it checks
every entry (a pull request's number, none twice, a 40- or 64-character lowercase hex head, a
real bool, a head branch `ghpr.head_branch` takes, exactly the four keys) and lists none on any
other answer, since a list cut short would read as all the open pull requests. The head branch
check is git's own rules for a branch name (`git check-ref-format --branch`), written out in
Python, plus not `@` alone (git reads it as HEAD), every character printable
(`str.isprintable`) and at most 1024 bytes (`ghpr.HEAD_BRANCH_MAX`; git sets no limit, and
SELECTOR's 255 could refuse a real branch): so a name git takes prints (`release+notes`, a
Dependabot `dependabot/npm_and_yarn/@scope/pkg-1.2.3`, `a=b`), one git refuses never does
(`version.`, `a..b`, `a@{b}`, exactly `HEAD` while `head` and `x/HEAD` pass, a leading `-`,
which would also read as an option on a command line), and each printed name is one token of no space and no control character, the field
`tools/overlap.sh`'s row check takes (reviews A3182 and A3183 of #2364). A non-ASCII letter or
symbol passes, as git and overlap.sh take it in every locale (overlap.sh tests the name only for
the ASCII space and control bytes since #2396); a Unicode space or separator, a control or format
character (a direction override, a zero-width space), a private-use or unassigned code point or a
longer name refuses the list, though git takes them: they print as something other than what
they are. One refused name refuses the whole list, not only its row. `cli/tests/test_ghpr.py`
saves what `pr list` prints for every name it keeps and runs `tools/overlap.sh --prs-file` on
it, in the C and a UTF-8 locale, on Linux and in Git Bash on Windows, so a change to either that parts them fails
the CLI tests (a pull request that changes only `tools/` does not run them; every push to main
does). Until #2396, Git for Windows' bash in the C locale refused there a non-ASCII
branch maity printed (exit 2, failing closed; #2364's Windows CI run), and the test skipped that
case and checked a copy of the old pattern; both are gone (tsk-mee02aedta3t). An `allow` entry naming gh is not applied:
`maity-runner check` warns about it and names `pull_requests`, and the
runner still starts. Codex gets neither `allow` nor `pull_requests`
(79837674-493a-43dd-8670-e8b163309bca): it cannot honour a command
allowlist, and its `maity` runs inside its sandbox, while `maity gh` is
set up only for a `maity` outside it. Without its sandbox, such a grant
refuses the start.

**Reason:** before this, an agent could push but could not open its pull
request, and the card's test needs it to. The forge login on the machine
belongs to the account all agents push as, and it reaches every
repository that account may. Only code that parses the command can pin
the repository. A glob rule cannot.

**Rejected alternatives:**
- gh allowed through `allow` rules, with `--repo`, `-R` and `--hostname`
  denied (this PR's first version): `-dR other/repo` bundles the flag past
  every glob, `gh pr view <URL>` names another repository, and `-F` reads
  any file the agent names, so a rule never pins anything (review of #1663).
- For `pr view`, requiring a newer gh in `maity-runner check` instead of
  naming the fields: runners use their distribution's gh, and the next
  field the forge retires would break the text view again (#1663's E2E).
- Granting all of `gh`, or api.github.com: `gh api` and any tool could
  then act on every repository the account reaches. The sandbox network
  gets no api.github.com, and `maity-runner check` warns when a grant
  adds it.
- Hiding gh's configuration from the sandbox (denyRead): `git push` in
  the sandbox authenticates through `gh auth git-credential`, which reads
  that file, so pushing would stop working.
- A per-repository token: none exists on the machine, and arranging one is
  the operator's business (tsk-anek9pkb5r82).
- The runner or a person opening the pull request for the agent (the
  fallback offered for the test): the maintainer chose that agents do it
  themselves.
- For `pr list`, a free `--json` field list as `pr view` takes: one call
  would then read any field of every open pull request; the four fields
  are what the line needs (tsk-m7vpf3b3zfss).
- `files` and `base` in the list: gh reads them with one call per pull
  request, and nothing uses them.
- `--state` for closed or merged pull requests: no tool needs that
  history; the list is of the open ones.
- A file write in maity (`pr list --out <file>`): refused by the lead,
  because a new write path in a granted command is more surface than one
  manual step.
- Printing the first `--limit` pull requests when more are open: a cut
  list reads as all of them, so maity lists none and says so.
- Checking the listed head branch with `ghpr.SELECTOR`, the grammar for
  what an agent types (the first version): it refused the whole list for
  a branch git takes (`release+notes`) and printed names git refuses
  (`version.`, `a..b`; review A3182 of #2364), and also refused real
  names with `@`, `=`, non-ASCII letters or over 255 bytes (review A3183).
  SELECTOR stays for the command line.
- Leaving out only the row of a branch name maity refuses, and listing
  the rest: the list would then read as all the open pull requests, the
  same reason a list over `--limit` lists none.
- Only ASCII in a listed branch: a branch named with a non-ASCII letter,
  which git takes, would refuse the whole list.
- Asking git itself (`git check-ref-format`) for each name: one process
  per pull request, and a `pr list` that needs no git of its own.
- Testing the printed lines against a copy of overlap.sh's row pattern
  (the test until tsk-mee02aedta3t): the copy kept the old pattern after
  the script changed; running the script itself on the saved list follows
  every change to it.

maity reads a body file through descriptors only. It works out on the
text alone which names lead from the clone's root to the file, refusing a
path that leaves both the clone and the placement's scratch
(783e476c-3975-43de-9c4e-7c3a5da57be7). It opens the clone's root (for
a file in the scratch, `/`), then each
directory on the way from the one before with `O_NOFOLLOW` and
`O_DIRECTORY`, refusing a link and the clone's `.git` (by device and
inode, so a case-insensitive volume's `.GIT` is caught too). It opens the
last name with `O_NOFOLLOW` and `O_NONBLOCK` and reads only a regular file
with one link. Reason: maity runs outside the sandbox, and any name maity
looks up twice can point elsewhere the second time. This covers every
directory and file below the clone's root. `.git` itself is the one
`clonecheck.opened_git` checked against the device and inode the runner
recorded at the start (#1683 pinned the inode, tsk-er1nymh4te1h added
the device): the walk compares with that descriptor, and the
runner's record is read through it, never through the name `.git` again
(round 5 had exchanged `.git` for a decoy). Round 3 swapped a
directory between a check and an open by name. Round 4 exchanged a
directory with a link between the open, the resolve and the stat, and
maity read the clone's credential and a file the sandbox hides (review
of #1663, rounds 3 and 4). Where the system has no `dir_fd` or
`O_NOFOLLOW` (Windows), maity takes no body file at all and points to
`--body`. Rejected: checking the resolved path and then opening it by
name (racy); opening once and then comparing the inode with the path
resolved again (the path can point elsewhere at each lookup); asking the
kernel for the descriptor's path (`/proc/self/fd`, `F_GETPATH`): it
differs per system and its parents would still be checked by name or
need the same walk; refusing every link in the clone (a work tree may
hold links); a lock (sandboxed code does not take it); on Windows,
keeping the check by name (it is racy, and refusing costs only the
switch to `--body`).

**Known gap:** the login stays readable in the sandbox, because `git push`
needs it. So code that an allowed command runs (tests, builds) can read
it and push to any repository the account may push to. `maity gh` closes
gh's paths and keeps the forge's API out of the sandbox, but not this one.
It stays open until tsk-anek9pkb5r82 lands, either as a push outside the
sandbox with the same pin or as a credential scoped to the project's
repository.

**Known gap:** without the harness's sandbox (opencode, Claude Code off
Linux or without bwrap and socat), nothing keeps repository code from
running gh or rewriting `.git/maity/pull_requests`: the deny rules are no
boundary there. On an ssh target, gh must be in a directory of the runner's
own `PATH`, where `maity gh` looks it up at each call (the entry
"`maity gh` looks gh up at each call"), or `maity gh` refuses.

Closed gap (review of #1663, round 5): under the harness's sandbox, code
that can write the clone's root could exchange `.git` with a directory
of its own, and with it the record that names gh. Since #1683
(tsk-er1nymh4te1h) the runner records `.git`'s inode at launch (and its
device since a later change on the same card), and maity opens `.git`
once from the root's descriptor, refusing a directory with another
device or inode;
`maity gh` reads the record and compares the walk through that
descriptor.

## Which forge a repository is on is the runner's own `[forges]` list; only GitLab's records carry a first line

**Id:** ad67c871-730e-4cb8-bdfb-ab4af39b9d3f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-hbe2rrx3h2ja (card 2 of the GitLab design proposal, PR #2717, gap 3 and section 6), the design as both reviewers approved it at e7069d9e and the lead's note on the card (nte-1v1rphh23g70: card 2 runner-local only, GitHub records byte for byte, the hub comparison moved to card 2b), and the owner's decision on the card (card update 314820: one command prefix per forge, so the deny list covers gh and glab together), 2026-12-15
**Revisit when:** the hub's kind is to decide more than a warning, a forge other than GitHub and GitLab gets commands on the agent side, or a record has to carry more than the kind
**See:** runner.md#placed-agents-open-and-read-their-pull-requests-through-maity-gh-pinned-to-the-clones-repository — 9f43804d-cfdc-4496-b07b-b01e65fc6410 — as of 2026-12-14
**See:** runner.md#serve-warns-when-the-hubs-forge-kind-differs-from-forges-and-only-warns — 64d836f4-71e8-4fcc-b0f6-df2afb8688d7 — as of 2026-12-15

The runner decides which forge a repository's host is from its own
configuration: `gitlab.com` is GitLab built in, and the operator lists
other GitLab hosts under `[forges]` (`config.forge_of`). The supervisor
puts that kind into the placement's context. For GitLab the runner writes
a first line `gitlab` into the `pull_requests` and `push` records, three
lines then; GitHub's records stay byte for byte as before, two lines, and
`gh_lead` stays `lead` on every forge, since every lead command reads
`pull_requests` first. maity reads two lines as GitHub's, three lines
whose first is exactly `gitlab` as GitLab's (`ghpr.record_kind`), and
refuses every other record, a first line `github` included. `maity gh`
and `maity git push` refuse a GitLab record in words. `glab` is denied in
Claude Code's, opencode's and agy's rules beside `gh`, whatever the
repository's forge, a `glab` entry in a grant's `allow` is set aside as a
`gh` entry is, and `.config/glab-cli` is among the home paths every
sandbox hides (`private.HOME_SECRETS`). `check` only compares on the
runner: a host GitLab by its name but not in `[forges]`, and a glab login
in the agents' home. The upgrade order is in `docs/runners.md`, "GitLab
repositories".

**Reason:** what the kind decides later is where a forge credential goes
and which API maity speaks to; neither may follow a word a member or a
project admin typed. The operator's list on the runner is the trust model
the hub uses for its own reads (its read list `MAITY_FORGE_HOSTS`). Every
maity in use refuses a `pull_requests` or `push` record that is not two
lines and a `gh_lead` that is not exactly `lead`, so leaving GitHub's
records alone changes nothing there, and an older maity fails closed on a
GitLab record instead of starting gh against a GitLab host. On GitLab the
API is on the host git reaches, which the sandbox allows, so a glab login
a session can read is an API credential for repository code; one agent
can work on repositories of both forges, so both tools are denied
together.

**Rejected alternatives:**
- The kind the hub declares for the project: a credential would then go
  wherever a project's settings point it. At most a cross-check: card 2b
  (tsk-7g73s1b8zc3t) gave the placement and the hello the kind of the
  hub's read list, and `serve` logs where it differs, never `check`,
  which must not call the state-changing hello (64d836f4-71e8-4fcc-b0f6-df2afb8688d7).
- Probing the host (`GET /api/v4/version`) at each start: a network call
  per start that proves nothing about the operator's intent.
- A kind line in all three records (`github` too), which this card's first
  push had: every maity in use would then refuse GitHub's records after a
  runner update.
- Denying glab only on GitLab repositories: an agent's other repositories
  may be on GitLab, and the login is the account's, not the repository's.

## `gitlab` is the only `[forges]` kind, and the GitLab prompt names no merge request command before `maity glab` exists; it names `maity git push` only where a push key is offered

**Id:** 74e08d8a-b4ad-4d09-a34c-aed0c052fbb4
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** the pull request of card tsk-hbe2rrx3h2ja, 2026-12-14 and 2026-12-15, where neither the card nor the design settled these (inferred: the one kind, the prompt naming no `maity` command); for what the prompt says about the push, the lead's decisions of 2026-12-22 (confirmed): on #2601, a GitLab placement keeps the plain `git push`, and on card tsk-3wn3zrafw4ss, the text follows that behaviour and promises no login; for the prompt where a push key is offered, the owner's decision of 2026-12-22 on card tsk-qdcg3ecg11kw (a push to GitLab through `maity git push` with a key the runner holds; confirmed) and card tsk-8y6f60znbr6c, whose wording of the two forms is its own (inferred); `adapters.py` (GITLAB_PROMPT, GITLAB_KEY_PROMPT, GITLAB_PUSH_PROMPT, `_sandbox_prompt`), `commands.py` (`_check_repositories`); tests in `cli/tests/test_adapters.py`, `cli/tests/test_runner.py` and `cli/tests/test_pushkey.py`
**Revisit when:** another kind than `gitlab` is needed in `[forges]`, or `maity glab mr` lands (the design's card 5) and the prompt names it, or another harness, Claude Code without its sandbox or an ssh host is offered a push key and its prompt has to say what its rules can and cannot deny
**See:** runner.md#which-forge-a-repository-is-on-is-the-runners-own-forges-list-only-gitlabs-records-carry-a-first-line — ad67c871-730e-4cb8-bdfb-ab4af39b9d3f — as of 2026-12-15
**See:** runner.md#maity-git-push-pushes-to-a-gitlab-repository-over-ssh-with-what-the-runners-push_ssh-record-names-the-key-stays-behind-an-ssh-agent — 5ce144b1-b282-471c-8bda-8e7d492d3ce4 — as of 2026-12-22
**See:** runner.md#maity-glab-mr-merge-reads-its-token-itself-from-the-source-the-runners-forge_token-record-names-the-hub-holds-sees-and-limits-nothing — e4a1b9ac-2859-4d3e-9f35-36380e151069 — as of 2026-12-27
**See:** runner.md#the-runner-names-the-token-file-and-keeps-it-out-of-every-sandbox-check-warns-and-never-refuses-and-a-token-in-a-variable-is-refused-in-words — 5cf82b58-8878-43bb-84b8-6ad2e3b90e52 — as of 2026-12-27

A host `[forges]` does not name is GitHub's, so `gitlab` is the only
kind an entry takes; `github.com` cannot be listed, and `gitlab.com`
cannot be given another kind. A placement with `pull_requests = true` on
a GitLab repository gets `GITLAB_PROMPT` in place of the `maity gh`
prompt: it names no `maity` command, says that `maity gh` and
`maity git push` refuse there and that neither gh nor glab runs, and
that merge requests go through the lead. The push is the agent's own:
the prompt names `git push origin <branch>`, says that `maity` sets up
no GitLab login, and tells the agent to tell its lead when the push is
refused for lack of one. `maity-runner check`'s remedy for a gh or glab
rule in a GitLab grant says the same: merge requests through the lead,
the push the session's own. The prompt names the push itself because it
stands beside the sandbox's git notice, which names it too, only under
Claude Code's sandbox; Claude Code without its sandbox, opencode and agy
get the GitLab prompt alone, and Codex never gets it.

Since 2026-12-22 (tsk-8y6f60znbr6c) that is the form **without a push
key**. Where the runner offered the placement its repository's push key
at this start (`Context.push_key`: a sandboxed Claude Code placement on
a local target, 26db5b7b-b1aa-48f6-bc01-77c1d955483c), the prompt names
`maity git push origin <branch>` in the git notice (GITLAB_PUSH_PROMPT:
`git push` itself is denied, the default branch and tags are refused,
merges go through a merge request), with or without `pull_requests`,
and the grant's part (GITLAB_KEY_PROMPT) says only that `maity gh` works
on GitHub only, that neither gh nor glab runs, and that merge requests
go through the lead. It says nothing of a login and nothing of the
agent's own `git push`. `check`'s remedy for a gh or glab rule follows
the same two cases.

The part about the push is confirmed, by the lead's two decisions and
the owner's in the source; the one kind, the prompt naming no merge
request command and the wording of the two forms stay inferred, so the
entry's grade stays `inferred`.

**Reason:** an unlisted host stays what `maity gh` always took it for
(GitHub Enterprise included), and the `maity gh` prompt on a GitLab
repository would name commands that only refuse. `git push` stays
allowed on a GitLab repository, since `maity git push` refuses its
record (b791cf1a-2c28-484e-9553-ddf042a1c7be), and a prompt that sent
pushes to the lead said something else than the rules did. The runner
sets up no GitLab login and hides `~/.ssh`, `~/.git-credentials`,
`~/.netrc` and glab's directory from every sandbox, so the text cannot
say that the push works.

**Rejected alternatives:**
- A `github` kind in `[forges]`: it would say what every unlisted host
  already is.
- Leaving the `maity gh` prompt on GitLab placements until card 5: it
  tells the agent to run commands that refuse.
- "Merge requests and pushes go through the lead", this entry's first
  wording, 2026-12-15 to 2026-12-22: `git push` was allowed all along,
  and under Claude Code's sandbox the same start prompt named
  `git push origin <branch>`.
- Denying `git push` on GitLab so that the first wording holds: the
  lead kept the plain push there until `maity git push` has a GitLab
  credential.
- Naming a login that works (an ssh key, a stored token): none is set
  up by the runner, and the usual places are among the paths every
  sandbox hides.

## `serve` warns when the hub's forge kind differs from `[forges]`, and only warns

**Id:** 64d836f4-71e8-4fcc-b0f6-df2afb8688d7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-7g73s1b8zc3t (card 2b of `docs/design/gitlab-agent-side.md`, section 6 and gap 3), the go request nte-s9q86hwvkdkt and the lead's go on it (nte-jc0gnv8r21s0: one PR, `forge_kind` always present, `null` for unlisted, withheld or absent, the runner's warning log-only, `[forges]` alone decides, and the plan's three proposals taken as planned), 2026-12-15
**Revisit when:** the hub's kind is to decide anything on the runner, the warning proves too noisy on long-running services (repeated after every reconnect), or a read-only hub endpoint lists the projects' kinds so `check` could compare
**See:** runner.md#which-forge-a-repository-is-on-is-the-runners-own-forges-list-only-gitlabs-records-carry-a-first-line — ad67c871-730e-4cb8-bdfb-ab4af39b9d3f — as of 2026-12-15
**See:** https://github.com/oliver-zehentleitner/maity — e668c084-ec3e-4028-8efd-a1388775f01f — as of 2026-12-15

The hub names, beside each repository it hands over, the kind its read
list `MAITY_FORGE_HOSTS` gives the host (`forge_kind`, docs/api.md §15.8).
`config.forge_disagreement` compares it with `forge_of`: the hub's `null`
reads as `github`, the default every unlisted host has here, so a hub
`null` against a `[forges]` `gitlab` warns, and so does a hub `gitea` or
`bitbucket` against the runner's `github`. A value outside the hub's
kinds is logged as unknown and not compared: a string cut to 40
characters before it is cleaned, anything else by its type name only.
No key (an older hub) and no repository (withheld, none, or longer than
2048 characters) log nothing. Every value from the hub is validated and
bounded before it reaches the line: the project is named only by a full
name `FULL_NAME` takes, the placement only by an id `PLACEMENT_ID`
takes, each else by a fixed label, and the host is the runner's own
parse of the URL (a DNS name, else a fixed text), never the hub's text. `serve` logs it on each hello,
per project, and the supervisor at each placement start, before the
context is built. Nothing else reads the hub's kind: the records, the
prompt and the deny list follow `forge_of` alone. `check` does not
compare.

**Reason:** the operator should learn when the hub and the runner disagree
on a host, the case where `maity gh` would be pointed at GitLab, or a
GitLab credential (later cards) at a host the hub does not read as
GitLab; but a credential must never follow a kind the hub's
configuration names. `check` would need the hello, which ends the live
runner session and overwrites the stored capabilities, and no read-only
runner endpoint lists the projects' kinds. Repeating the line on every
hello and every start is the design's wording, kept as the lead's go
took the plan; a warning that the operator fixes once stops by itself.

**Rejected alternatives:**
- Letting the hub's kind override or refuse a start: the trust model of
  ad67c871, where only the operator's list on the runner decides.
- Reading the hub's `null` as "nothing to compare": a host the runner
  sends GitLab's records for while the hub does not read it as GitLab
  would go unnoticed.
- Once per project and kind per service run (as `_probe_warning`
  does): proposed as an alternative in the go request; the lead kept the
  design's repetition.
- Comparing in `check`: it would have to call the state-changing hello.
- Writing the hub's text as it came, only cleaned by `textsafe.inline`:
  the runner's log keeps every line, so a value the hub sends must not
  decide how long a line gets or what it says beyond the kind; the first
  review round of the card's pull request asked for the bounds.

## A placed lead merges, edits, readies and reads CI through `maity gh`, gated by a grant and the hub's role

**Id:** fada2113-3767-4eb2-a26a-c21e693a4e1a
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** the maintainer's decision on req-ynxe01x39drc (option A), 2026-11-20; card tsk-pvnj16k8d6m0 and the lead's approval of the plan with its decisions (edit lead-only, whole-line footer filter, 400-line log cut), 2026-11-20; the arbiter's go on req-mvdwmhwymgyb for the files list in docs/api.md; card tsk-bmknv06ps0c6 and the lead's approval of its plan (the edit through one REST PATCH), 2026-11-21; `cli/src/maity/ghpr.py`
**See:** runner.md#placed-agents-open-and-read-their-pull-requests-through-maity-gh-pinned-to-the-clones-repository — 9f43804d-cfdc-4496-b07b-b01e65fc6410 — as of 2026-11-20
**See:** runner.md#reading-ci-runs-and-failed-logs-through-maity-gh-needs-the-pull-request-grant-alone — 89b34464-e799-4f2f-9b3d-93999b84f29d — as of 2026-12-23
**Revisit when:** the runner gets a forge credential per placement (tsk-anek9pkb5r82), the hub gives roles a right that names merging, or placed authors need `pr edit` on their own pull requests

A lead that runs as a runner placement cannot run gh, by the same
design as every placed session (9f43804d). `maity gh` therefore takes
three more shapes for it, the lead commands: `pr merge <number>
--match-head-commit <sha> --subject <text>` with a body, a squash merge
only; `pr edit` for the title and the body; and `pr ready`. Until
2026-12-23 there were five: `run list --commit <sha>` and `run view
<run id> [--job <id>] [--log-failed]` came with this decision as lead
commands too, behind the same two gates. They are reads, and since card
tsk-rgeztsygayh0 they need the pull-request grant alone
(89b34464-e799-4f2f-9b3d-93999b84f29d); their shapes, their checks and the 400-line cut
of the log are unchanged and still described here. This heading keeps
"reads CI" because other entries cite it by its anchor. They are built like `pr create`:
strict options, every value as `--name=value` after maity checked it,
the repository from the runner's record, gh in an empty directory with
the same environment. Two gates come on top, both checked before a body
is read or gh starts. The runner writes a `gh_lead` record only for a
grant with `lead = true` beside `pull_requests = true`, and never for
Codex. maity reads the caller's role from the hub at each call: `GET
/me` names the member the session's credential is, and that member's
view gives `role_base`, which must be `manager` (a project role built
on manager counts, by the lead's decision on #2054: a project role
grants no more than its base, context/trust.md). It also refuses when
the hub does not answer, when `/me` does not list this project, for an
isolated member, under `--for`, when `MAITY_STATE_DIR` is set under a
placement, and when the runner's directory for the agent is not
`…/agents/<this placement>/git` reached with no link, all three this
user's and none writable by group or others. In every layout the runner
makes all three as the agents' user, this session's uid (`single`, ssh:
the runner's own user; `agent_user`: the agent user, in whose own
`~/.maity-runner` they lie), and keeps `agents/` at 0700 itself
(`supervisor.agent_dir_for`, `AsUser.tighten`), since a mkdir with
parents leaves it at 0775 under a umask of 002. The session that signs is read through the clone's checked
`.git` descriptor, `maity/`, `state.json` and the credential each opened
from the one before without following a link (`state.read_placed`,
`Session.through`), before any client exists; where that cannot be done
(Windows) the lead commands are refused. Everything gh prints is cleaned
before it reaches the terminal. These checks are defence in depth where
the harness's sandbox holds (Claude Code, Codex); on agy and opencode,
no boundary between placements, they are none either.

**Reason:** a lead merges, fixes pull request bodies, readies drafts and
reads CI every day. As a placement it had only `pr create` and `pr view`,
so each merge waited for a person. The forge login on the machine is the
operator's and reaches every repository, so the boundary has to be maity
parsing the call, as for `pr create`. The role comes from the hub
because local state and the resume packet on disk are not proof of the
role now. A role taken away must stop the next merge, and a lead's
membership is the hub's to say. Merging requires the full head sha:
gh then refuses a head that moved after the lead read it, so a push
that lands after the review cannot be merged unseen. It also merges only
directly: a base branch with a merge queue hands the method and the
moment to the queue, so the squash and the head named would be a flag,
not the outcome (review A1804 of #2054). maity therefore reads GitHub's
merge-queue state for the pull request first, through one fixed GraphQL
query (`isMergeQueueEnabled`, `isInMergeQueue`, `headRefOid`; the owner,
name and number as variables), and refuses unless both queue fields are
false and the head is the one named, or when it cannot read them.
GraphQL answers for a queue whatever required it and for every reader. The body filter drops only whole `Co-Authored-By:` and
"Generated with" or "Generated by \[tool\](link)" lines (the second the
form the containers append). That is what the project leaves out of squash commits, and
rewriting text inside a line could change what an author wrote. An edit
is one REST call through gh, `PATCH repos/<owner>/<name>/pulls/<number>`
with only the title and the body as JSON on stdin, the owner and name
from the pinned repository alone and a branch turned into its number
first (tsk-bmknv06ps0c6): `gh pr edit` in older gh asks the forge for
`projectCards` (Projects classic), which the forge refuses, so the edit
failed and set nothing (the lead on #2073, 2026-11-21), while the REST
call does not depend on gh's GraphQL field set. The
log is cut to its last 400 lines because a failing job's cause is near
its end, and a whole log would flood the lead's context.

**Rejected alternatives:**
- Letting a merge queue take the merge: the queue chooses the method and
  merges later, so neither the squash nor the expected head would still
  be maity's to promise.
- The queue fields through `gh pr view --json` (round 5): gh does not
  export them there, so a standard gh refused the read and maity every
  merge (review A1804 of round 5).
- The base branch's ruleset rules (`gh api …/rules/branches/<base>`,
  round 6): they show a queue a ruleset requires but not one a classic
  branch protection rule requires, and not seeing a queue is not knowing
  the merge is direct (review A1804 of round 6). Reading branch
  protection as well needs admin rights on the repository.
- `gh pr edit` for the edit (as #2054 shipped it): its GraphQL field set
  depends on gh's version, and older ones ask for `projectCards`, which
  the forge refuses (tsk-bmknv06ps0c6).
- A lowest gh version named by `maity-runner check` instead of fixing the
  edit: runners with a distribution's older gh would lose `pr edit`
  altogether, and the forge may drop more fields that a newer gh still
  asks for.
- `pr edit` for every placed author under `pull_requests`: gh's login is
  the operator's, so maity cannot tell whether a pull request is the
  caller's own, and a body edit is a write on someone else's pull
  request. Left for a card of its own with its own boundary.
- `gh pr checks` for CI: the project reads a required check from the
  pull request's own newest run on the exact head, never the commit's
  checks (context/process.md, the CI watcher). `run view` gives the
  run's jobs by name instead.
- The role from the resume packet or the clone's state: a demoted lead
  could go on merging until its next resume.
- The role of the member id the clone's state names
  (`GET …/members/{id}`), this PR's first version: that read answers for
  whichever id is asked, so the id would come from local state, not from
  the identity the hub authenticated (review A1720 of #2054). `GET /me`
  answers for the credential that signed the call.
- The literal role name `manager` only (this PR's second version): a
  project role built on manager would then be refused although it holds
  manager's rights, unlike every other right in the project.
- Reading the state by path and comparing it with the placement clone's
  `.git/maity` afterwards (this PR's third version): the state and the
  signing credential were already read when the comparison ran, so it
  proved nothing about what was read (review A1738). The descriptor read
  is taken only for the lead commands; the other commands keep loading
  their session by path, which is wider than this card.
- A runner's agents directory compared with its default state directory,
  or recorded a second time by the runner: a runner with another
  `state_dir` would be refused, and a second record only moves the trust
  (the lead's choice on the security leg's P3); the path is checked for
  links and for its directories' modes instead.
- `agents/` and `<placement>/` allowed to be the runner's user's, `git/`
  alone this user's (this PR's fourth version): it rested on the belief
  that in the `agent_user` layout the runner makes the two upper
  directories as itself; it makes all three as the agent user, in that
  user's own `~/.maity-runner`, so the exemption fit no layout and let
  another local user own `<placement>/` (review A1758; the lead withdrew
  the acceptance).
- Allowing the group-write bit a umask of 002 leaves on `agents/`, as the
  runner's own-file check does for the ssh host's files: the runner makes
  and tightens `agents/` to 0700 instead, so the check stays strict.
- Allowing `--admin`, `--auto`, another merge method or
  `--delete-branch`: none of them is needed for the daily work, and each
  widens what a placed lead can do past the review and CI gate.
- A grant per placement instead of per repository: the runner's grants
  are per repository. The per-member gate is the hub's role, which an
  admin changes without touching the runner.
- A `maity-runner check` warning for a lead placement whose member is
  not a manager: the check reads no member from the hub, so it cannot
  know. The role is checked at each call instead.

## Reading CI runs and failed logs through `maity gh` needs the pull-request grant alone

**Id:** 89b34464-e799-4f2f-9b3d-93999b84f29d
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the maintainer's decision on req-b4mbntfcca8p (option A: coders may read CI logs themselves), 2026-12-23; card tsk-rgeztsygayh0, its scope note and the lead's go on the note's four questions, 2026-12-23; `cli/src/maity/ghpr.py` (`LEAD_COMMANDS`, `_run_command`, `_tail`, `run`), `cli/runner/src/maity_runner/adapters.py` (`PULL_REQUEST_PROMPT`)
**See:** runner.md#a-placed-lead-merges-edits-readies-and-reads-ci-through-maity-gh-gated-by-a-grant-and-the-hubs-role — fada2113-3767-4eb2-a26a-c21e693a4e1a — as of 2026-12-23
**See:** runner.md#placed-agents-open-and-read-their-pull-requests-through-maity-gh-pinned-to-the-clones-repository — 9f43804d-cfdc-4496-b07b-b01e65fc6410 — as of 2026-12-23
**Revisit when:** a command that writes is added to the `run` group, an option for a whole log is added, gh starts to write on the forge during `run list` or `run view`, or the runner gets a forge credential per placement (tsk-anek9pkb5r82)

`maity gh run list --commit <sha>` and `maity gh run view <run id>
[--job <job id>] [--log-failed]` are no lead commands any more
(fada2113, where they began as two of five). They need what `pr view`
and `pr list` need: the runner's `pull_requests` record, so a grant with
`pull_requests = true`, on a repository the runner takes as GitHub's,
never for Codex. maity reads no `gh_lead` record and no role from the hub
for them; `ghpr.LEAD_COMMANDS` holds the three writes only (`pr merge`,
the wide `pr edit`, `pr ready`), and a test holds it to exactly those.
Nothing else about the two commands changed: the full 40-character sha,
digits for a run and a job, maity's own `--json` fields and `--limit=50`,
`--repo` from the runner's record, `--` before the run's id, no standard
input, gh in an empty directory with the environment of `pr view`, the
log cut to its last 400 lines and cleaned. The runner's start prompt for
a GitHub grant with pull requests names both commands; a GitLab
repository's prompts and a Codex placement's name none.

What the lead's role read refused on the way never stood before `pr
view`, and does not stand before the two reads now: they run under
`--for`, with `MAITY_STATE_DIR` set under a placement, for an isolated
member and on Windows exactly as `pr view` does, because like it they
read no session and ask the hub nothing.

**The limit:** the grant gives every placement of a repository the runs
and the failed steps' logs of that repository, any run of it by its id,
not only the runs of the placement's own pull request, and of no other
repository. A log holds whatever that repository's CI prints. This holds
for a private repository as for a public one: whoever grants
`pull_requests` on a private repository grants its workflow logs with it.
`docs/runners.md` says so to the operator.

**Reason:** a coder whose CI job turned red could not read the log, and
often cannot run the failing part locally, so every red line went
through the lead, twice on one pull request on the day of the decision,
10 to 20 minutes each. The commands only read, and a placement with the
grant already reads the repository's code and any of its pull requests
with the same login, so the logs of that repository's own workflows are
at the same trust level (the lead's ruling on the note's first
question). The lead check was never argued for the reads: fada2113
names reading CI among what a lead does daily and gives no reason to
keep it from others.

**What is confirmed and what is inferred:** the decision itself, its
gate (`pull_requests` alone, private repositories included), the prompt
and the two things left out below are confirmed by the request and the
lead's go. That no write is reachable through the two commands is this
change's own reading of maity's code, so the entry is graded `inferred`:
argparse takes no other command or option of the `run` group, every
value that reaches gh is checked or maity's own, and the call path
shares nothing with the writes after `granted`. Not verified: what gh
itself does during these calls (it was never started against the forge
for this change), which token scopes the forge asks for, and that gh's
`jobs` field carries each job's id, which the help text and the
documents say. Windows was not run.

**Rejected alternatives:**
- Keeping the reads lead commands: every red line keeps going through
  the lead, which is what the request was raised about.
- A check that the repository is public before a read: it needs a
  visibility lookup or a new record of the runner's, and it would keep
  from a private repository's placement the logs of code and pull
  requests it already reads.
- A cap on the outputs that are not cut today (the run's JSON, the run
  list of at most 50, the length of one log line): outside the card,
  which keeps the existing limits; a card of its own if it is wanted.
- A new grant field or record for reading CI: the card names
  `pull_requests = true` as the gate, and a second switch would leave
  most runners with coders that still cannot read their own red job.
- Leaving the start prompt as it was: a coder would not learn of the
  commands. The price is named in the changelog: a new runner with an
  older `maity` names two commands that `maity` still refuses without
  the lead's grant, in words that name that grant.

## `maity gh` refuses an attribution line in the body of `pr create` and of an agent's own `pr edit`

**Id:** d5121d92-f47b-4660-9f1c-eed3d780e268
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-y2ydmwqnjrd0 (its done condition names the attribution check `create` applies) and the lead's decision on it, 2026-12-13 (the shared check in `create` accepted: it moves the `tools/pr.sh` rule into maity); `cli/src/maity/ghpr.py` (`ATTRIBUTION`, `check_attribution`, `checked_body`)
**See:** https://github.com/oliver-zehentleitner/maity — fa985d49-8a00-4e9a-b05a-a16d7cd1fd58 — as of 2026-12-13
**Revisit when:** the project's rule on attribution lines in pull requests changes, or `tools/pr.sh`'s list changes

`maity gh pr create` and an agent's own `maity gh pr edit` read their
body through one function, `checked_body`: the file and size checks
`pr create` always made, then `check_attribution`, which refuses a body
with a line that starts (after anything but ASCII letters and digits)
with Generated with, Generated by, Co-Authored-By: or Claude-Session:,
or has one of the last two as a link's text. It is `tools/pr.sh`'s
pattern, ported to Python with the same reading: lines split at `\r\n`,
a lone `\r` and `\n`, ASCII case folding only, as pr.sh's grep in the C
locale. The project rule is unchanged; only where it is enforced moved.
The lead's `pr merge` and `pr edit` keep dropping their footer lines
instead of refusing (fada2113).

**Reason:** the card asked that the edit run "the attribution check that
`create` applies", but `create` had none: the rule lived only in
`tools/pr.sh`, which placed agents do not use. A check in maity that both
commands share cannot drift between them, and it matches the lead's
condition that every check `create` runs on a body runs on the edit too.

**Rejected alternatives:**
- A check in the edit alone: `create` and the edit would apply different
  rules to the same body, against the lead's condition.
- Leaving the rule in `tools/pr.sh` only: placed agents open their pull
  requests through `maity gh`, never through pr.sh, so nothing would
  check their bodies.
- Dropping the lines as the lead's commands do: an author's own body is
  sent as written or refused, never rewritten.

## A placed agent's `pr edit` sets the body of its own pull request; anything else stays the lead's

**Id:** 7c37d156-6edf-4e7f-b5cf-ffd98899202f
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-y2ydmwqnjrd0 and the lead's two conditions on it (the body only; every body check of `create` on the edit too), and the lead's decision on its open points, 2026-12-13 (the Windows limit accepted for now, no follow-up card); `cli/src/maity/ghpr.py` (`lead_or_why`, `_own_edit_command`, `own_pull_request`)
**See:** runner.md#a-placed-lead-merges-edits-readies-and-reads-ci-through-maity-gh-gated-by-a-grant-and-the-hubs-role — fada2113-3767-4eb2-a26a-c21e693a4e1a — as of 2026-12-13
**See:** runner.md#maity-gh-refuses-an-attribution-line-in-the-body-of-pr-create-and-of-an-agents-own-pr-edit — d5121d92-f47b-4660-9f1c-eed3d780e268 — as of 2026-12-13
**Revisit when:** maity accepts --body on Windows, or the edit gets an inline body; or agents push as separate forge accounts

`maity gh pr edit` first asks whether the placement holds the lead's
grant, with the lead commands' own checks (the runner's `gh_lead` record,
then the hub's role `manager`). With it, the lead's edit runs as before.
Without it, the call is the agent's own edit, not a refusal:
`pr edit <number> --body-file <file>` and nothing else (`--title`,
`--body`, a branch selector and gh's other options are refused before gh
runs). maity reads the pull request on the pinned repository
(`gh api repos/<owner>/<name>/pulls/<number>`) and patches its body only
if its base repository and its head repository are the pinned one (owner
and name without case) and its head branch is the clone's current
branch. A head branch cannot change once a pull request is open, so the
read and the PATCH name the same one. Because the runner writes the
lead record per repository, a coder beside the lead holds it too; its
role decides, and the refusal names why the lead's edit did not apply.

**Known limitation:** the edit takes `--body-file` only, and maity
refuses every `--body-file` on Windows (no descriptor walk), so placed
agents on Windows cannot edit their bodies. Accepted for now by the lead,
with no follow-up card.

**Reason:** after each review round the lead had to paste a placed
agent's new body by hand. The rejection of this in fada2113 rested on
maity not being able to tell whose pull request it is, the forge login
being the operator's; the head branch on the pinned repository answers
that well enough here, as it does for `tools/pr.sh edit` (fa985d49): a
guard that keeps an agent to its own pull request, not an access control
against an agent that checks out another's branch.

**Rejected alternatives:**
- Refusing every edit without the lead's grant (as before): it kept the
  lead pasting bodies by hand.
- Letting the own edit set the title, base, labels or state too: outside
  the card, and the lead's condition limits it to the body.
- `--body` as well: the card and the order name `--body-file` alone;
  why beyond that is not recorded (unknown). It is what leaves Windows
  out (the known limitation above).
- Deciding the form by the options given rather than by the grant: a
  lead's body-only edit of another's pull request would then be refused.

## Under a placement maity writes a file only inside the clone, and reads its records from the runner's directory

**Id:** 818828af-24cb-4b2a-be54-1bff2211ccb0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-bg81webs911m (the rule, and the lead's order for a first pull request with `files get` and the recorded git only), 2026-11-13; the shapes and the rejected alternatives below are the author's, not yet reviewed
**See:** runner.md#placed-agents-open-and-read-their-pull-requests-through-maity-gh-pinned-to-the-clones-repository — 9f43804d-cfdc-4496-b07b-b01e65fc6410 — as of 2026-11-13
**See:** runner.md#maity-takes-the-clones-git-only-as-the-directory-the-runner-recorded — e44249f8-15d0-4104-8940-5ff48decd412 — as of 2026-11-13
**Revisit when:** a harness runs `maity` inside its sandbox; the runner stops setting `MAITY_GIT_PRIVATE`; someone needs `--force` under a placement

Under a runner placement (`MAITY_PLACEMENT`) `maity files get` writes
only inside the runner's clone, never under its `.git`
(`maity/inclone.py`). The walk is the one `maity gh` uses for its body
file, moved there: the path is worked out on its text, then the clone's
root is opened and each directory after it from the one before, without
following a link, and refused when it is the `.git` that
`clonecheck.opened_clone` checked. The walk starts at the root's
descriptor that check opened (without following a link) and read `.git`
from, so a directory put at the clone's path after the check is not
written to (review of #1749). The bytes go into a file of maity's own in
the last directory, without a name where the system has `O_TMPFILE`, and
that open file is what gets the name: linked through `/proc/self/fd`, or
by its own name compared by device and inode before and after the link,
or, without hard links or once its name is gone, copied from maity's own
descriptor into an exclusively created file. Either way it counts as
saved when the name holds that file (device and inode) at the moment of
that check; a failed copy is left under its name and named in the
refusal, never removed by name, since POSIX cannot remove a name only
while it holds a given file. A named staging file (no `O_TMPFILE`) is
removed afterwards only when its name still holds maity's file at that
check, made while maity's descriptor is still open; a name that holds
another file by then, or none, is left untouched, and a left name is
noted on standard error. A saved file is not refused over it. Linking fails on an existing name, so no file is replaced
there, `--force` included; another file that took the temporary name
never gets the target's, and one that took the target's name during the
copy is refused and left alone (review of #1749). Without `-o` the
file goes to the clone's `.git/maity-files/`, outside the work tree,
opened from the checked `.git` (d1d6b49d in commands.md). Where a name
cannot be opened through a directory's descriptor (Windows), no file is
saved; `-o -` is not offered either since 783e476c. Outside a placement
nothing changes.

The git maity starts under the runner and the record `maity gh` reads
(`git`, `pull_requests`) are written by the runner into its directory
for the agent, the one `MAITY_GIT_PRIVATE` names (`clonecheck.runner_record`),
not into the clone's `.git/maity`. A record left there is not read. Only
Codex keeps them in `.git/maity` (the value `clone`): its `maity` runs
inside its sandbox with the agent's own rights. A session started by an
older runner has no record there and runs no git until its placement is
restarted.

**Reason:** under a placement `maity` runs outside the harness's
sandbox and reads and writes paths the agent names. A path must not take
it where the sandbox keeps the agent out, and a program maity starts must
not be named by a file inside the clone, which the agent writes. The
runner's directory for the agent is outside the clone, hidden from the
sandbox, and already checked by maity before git's own repository is made
there.

**Rejected alternatives:**
- One helper that checks a path and returns it (`placement_path`): the
  path is looked up again by name when it is opened, and between the two
  a directory can become a link (rounds 3 and 4 of #1663's review).
- Replacing an existing file under `--force` when maity wrote it: what
  maity wrote would need a record of its own, kept where the agent cannot
  write. The agent can remove the file itself, inside its sandbox, and
  then fetch it again.
- On Windows, checking the path by name: it is racy (the body file's
  choice); `-o -` remained until 783e476c.
- Confining the writes alone and keeping the records in the clone:
  without the harness's sandbox the clone's `.git/maity` is writable
  anyway, and every other path maity writes for the agent would have to
  be closed first.
- A variable naming the git program: it would work too; the directory
  holds both records in one place the runner already makes and maity
  already checks.

**Known gap:** a file with a name can be opened by that name. Where the
system has no `O_TMPFILE` (macOS, some file systems), maity's file has a
name in the clone until it is linked, and code running as the same user
can write into it between the digest check and the link. In the copy
without hard links the target has its name while maity writes it, and
such code can write into it as well. The target is then the file maity
made, with those writes: its identity is checked, its content is not.
The identity check itself is a snapshot: such code can rename or replace
the name after it, before maity reports the file saved. The same holds
for the staging file's removal: between the check and the unlink such
code can put another file under the staging name, and that file is then
removed. POSIX has no unlink only while a name holds a given inode; the
window is accepted, since the name is maity's own unpredictable one in
the clone and code that can put a file there can remove it itself.

## Under a placement maity reads a file for the agent only inside the clone or the placement's scratch, and writes no attachment to standard output

**Id:** 783e476c-3975-43de-9c4e-7c3a5da57be7
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-bg81webs911m (the rest of the card: every path maity reads for the agent, the lead's list of those paths and of the ways out to test (an absolute path, `../`, `.git/maity/`, a symbolic link, a hard link), and the order to offer no `-o -` under a placement), 2026-11-13; the shapes and the rejected alternatives below are the author's, not yet reviewed; the scratch paragraph from card tsk-dpe3d5g5eh4k (the lead's go, 2026-11-17)
**See:** runner.md#under-a-placement-maity-writes-a-file-only-inside-the-clone-and-reads-its-records-from-the-runners-directory — 818828af-24cb-4b2a-be54-1bff2211ccb0 — as of 2026-11-13
**See:** runner.md — 03fee927-492a-4983-a4cc-738d192e26f0 — as of 2026-11-17
**Revisit when:** a command gets a file option that does not read through `cli._placed_read`; an option needs more than 10 MiB; a placed agent needs to name a file with more than one hard link; a harness runs `maity` inside its sandbox

Under a runner placement every file maity reads for a command goes
through `cli._placed_read`, which reads it with `inclone.read` from the
root and `.git` that `clonecheck.opened_clone` opened and checked once:
`files put`, `--attach`, every `--…-file` option (`--body-file`,
`--summary-file`, `--last-file`, `--next-file`, `--review-file`),
`api --json`, `--action-body`, the jour fixe's `--file`, `profile
avatar`, `memory add --soul`, `task restricted set --file` and
`join --join-file`; `maity gh`'s body file already did. It must be a
regular file in the clone, outside `.git`, reached without a link, whose
opened inode has exactly one link, of at most 10 MiB (1 MiB for an
avatar, 65536 bytes for `maity gh`'s body file, `ghpr.BODY_MAX`). A refusal is a usage error before any call; the one of
`task restricted set` names no part of the path, as its other refusals
do not. stdin (`-`) stays where an option takes it. Text is decoded as
before: UTF-8, newlines as `read_text` gives them, a leading byte order
mark dropped. Where a name cannot be opened through a directory's
descriptor (Windows), only stdin is taken. `maity files get -o -` is
refused under a placement before any call, so the walk into the clone is
the only way maity writes an attachment there.

A path outside the clone is read on the same terms from the placement's
scratch, when the runner recorded one (`clonecheck.SCRATCH_RECORD`, in
its directory for the agent, beside the `git` record): the walk then
starts at `/`, each directory on the way to the scratch and below it
opened without following a link. The record,
not `MAITY_SCRATCH`, names it, and a record pointing into the clone or
not an absolute path is ignored. Writing (`files get -o`) stays inside
the clone.

**Reason:** maity runs outside the harness's sandbox, and what it reads
for a command can go to the hub (an upload, a message, a request body).
A path the agent names must not let it read what the sandbox hides from
the agent: this clone's `.git/maity`, another clone's credential, the
runner's state. A hard link in the clone to such a file is the same
inode under a second name; refusing every opened file with more than one
link catches it whatever and wherever the other name is. Standard output
goes wherever the command line sent it, which maity cannot see.

**Rejected alternatives:**
- Comparing the opened file's device with the clone root's: a hard link
  is always on the same device, so it would pass.
- Refusing a hard link only when its other name lies outside the clone:
  the other names of an inode cannot be listed.
- Keeping `-o -` when standard output is a terminal: a harness reads a
  command's output through a pipe, so it would be refused anyway, and a
  terminal check says nothing about where a redirect points.
- Checking the path by name first (`realpath` and a prefix test) and
  then reading it: the name is looked up twice (as in 818828af).
- Taking the scratch from `MAITY_SCRATCH`: the agent sets its own
  environment, so the variable could name any directory its user may
  read, another clone's included.

**Known gap:** a file whose other name is removed between the open and
the link count reads as one link; that takes write access to the
directory of that other name.

## The walk to the placement's scratch passes through the directories above it, never reads them

**Id:** 0bab0087-a0f1-4809-9e5c-31c878f35d11
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** cards tsk-x6wvgna4w95x and tsk-vt5hye6a6k6v; reviews A1715 and A1716 of PR #2053; live probe A1718 in a Codex placement on maity 0.1.0a17 and a second Codex placement's refusal, 2026-11-20; `cli/src/maity/inclone.py`. The refusal and its message are confirmed by the probe; the choice of fix and the rejected alternatives are the author's, not yet reviewed
**See:** runner.md#under-a-placement-maity-reads-a-file-for-the-agent-only-inside-the-clone-or-the-placements-scratch-and-writes-no-attachment-to-standard-output — 783e476c-3975-43de-9c4e-7c3a5da57be7 — as of 2026-11-20
**Revisit when:** a harness's sandbox hides a directory on the way to the scratch from search, not only from reading; a harness that runs `maity` inside its sandbox is supported on a system without `O_PATH`

On the way from `/` to the recorded scratch, `inclone._walk` opens each
directory with `O_PATH | O_DIRECTORY | O_NOFOLLOW` (Linux), from the one
before, checks that it is a directory, and reads nothing from it. Below
the scratch, and for the file itself, nothing changes: each directory is
opened without following a link, and the file must be a regular file with
one link. Where there is no `O_PATH` (macOS) the directories above the
scratch are opened for reading, as before.

**Reason:** Codex runs `maity` inside its bwrap sandbox. Its profile hides
the workspaces root (`"none"`) and opens the scratch again (`"write"`), so a
path still leads through the hidden directories, but they cannot be opened
for reading. The walk opened each of them for reading, so under Codex every
file in the scratch was refused with "the way to the placement's scratch
(…) is not plain directories", absolute or relative, for `--body-file` and
`--attach` alike (probe A1718). The agent's own shell had just written the
file through the same path, so the session holds the right to search those
directories. `O_PATH` needs that right and nothing more.

**Boundary:** a descriptor opened with `O_PATH` reads nothing. A link on the
way is still refused: with `O_DIRECTORY` and `O_NOFOLLOW`, Linux refuses it
(ENOTDIR), and a check that each step is a directory catches anything else.
Under Claude Code, maity runs outside the sandbox as the agents' user.
Passing through a directory gives it nothing that this user's own path
lookup does not already give, and the file checks are as before.

**Rejected alternatives:**
- Starting the walk at the recorded scratch path by name (`os.open(root,
  O_NOFOLLOW)`): the kernel follows a link in every component but the last,
  so a link above the scratch would no longer be refused.
- Making the scratch's parents readable in the Codex profile: every Codex
  session could then list the workspaces root and the other placements'
  scratch names, which the profile hides on purpose.
- Telling Codex agents to keep such files in the clone: a review's evidence
  or another head's clone in the work tree is what the scratch exists to
  keep out of commits (docs/agents.md).

## The runner nudges an interactive agent that stopped listening, then resumes it

**Id:** 20fe2a78-29ec-49fa-b428-0a785db95d14
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-cbz655mvt4ss (the lead asked for it after both placed agents on a VM went silent at once on 2026-11-12 while their placements reported `running`; the "no client attached" guard confirmed by the lead); `cli/src/maity/runner/supervisor.py` (`_idle`), `tmux.py`; docs/api.md §15.14
**Revisit when:** the hub's half of §15.14 (check-in, nudge) is routed, or a harness gives the runner a machine-readable signal that its session waits for input

An interactive agent listens by running `maity wait`. When that ends (a
full disk, a provider limit, a turn the agent closed), the agent sits at
its prompt, its process stays alive, and its placement stays `running`.
Nothing noticed it: the hub's check-in and nudge are not routed yet, and
§15.14 had the runner leave an interactive session alone. Now the runner
looks at each interactive session once a minute.
- **Not listening** means two things together: no process below the
  harness but its own helpers (neither a `maity wait` nor a tool, however
  quiet), and the pane unchanged. The first version looked only for a
  missing wait, and a review showed a quiet build would then be ended. An
  unsandboxed Claude Code at its prompt has no child process; every tool
  runs as one (seen with `ps` on a live session). A sandboxed one on Linux
  keeps a `socat UNIX-LISTEN:` bridge per proxy for its whole life
  (fkyb's review, from the sandbox runtime's source, not seen live): such
  a bridge is not counted as work, or the check would never fire under
  the sandbox the runner turns on wherever bwrap and socat are present.
  Only a socat with the bridge's whole shape counts: it listens on a
  socket whose own name is `claude-http-<hex>.sock` or
  `claude-socks-<hex>.sock` and forwards to `TCP:localhost:<port>` (or
  127.0.0.1; the runtime adds keepalive options after the port, so only
  the address before the first comma is compared), as the sandbox runtime
  builds it. A first version compared the whole word and took the real
  bridge for work (fkyb's review). Rejected: `/claude-`
  anywhere in the path, which exempted a service in a `claude-`
  directory (hcrb's review); any `claude-<word>-<id>.sock`, which
  exempted an agent's own service named like that (v5vp's review); an
  agent's own socat on another socket is a tool, and so is any process
  below a bridge but its own forks (hcrb's review).
- A missing process alone is not enough: an agent writing a long answer
  has no child process for a while. An unchanged pane alone is not enough
  either: an agent waiting for events shows nothing new. The processes
  come from `ps -A -ww`. The pane is compared by hash, so its text is never
  kept, logged or sent.
- Idle ends are counted on their own and in a row toward `crash_cap`,
  then hold the placement as `failed`/`hung`/`idle`: a hung session never
  ends quickly, so the quick-exit crash count never saw it. Rejected:
  counting them within `crash_window`. One end takes 40 minutes with the
  default times, and the window is 30, so five never fit and the cap was
  never reached (fkyb's review). A `maity wait` seen below the harness
  starts the row over: the resume worked.
- The baseline after a nudge is the pane with the line typed and before
  Enter, so whatever the harness does with the line, a reply included, is
  a change: a session must never be ended 10 minutes after a genuine reply
  (the lead's decision on hcrb's review). Rejected: measuring after Enter,
  at the next look (the first version) or at the first capture after
  Enter (round 2); a reply already on screen by then became the baseline.
  If the line does not show within the short window (a stalled screen, a
  slow read), Enter waits for the next look, which measures the pane
  first. Rejected: keeping the hash from before the nudge, which took the
  late echo for an answer and nudged forever; and taking the baseline at
  the next look after Enter had gone out, which made a reply the baseline
  again (both fkyb's reviews). A line that has still not shown at that
  look keeps its Enter back until a look sees it, so its own late echo is
  never an answer; one that never shows within `reply_within_minutes`
  ends the session. A nudge counts toward the cap only once an answer to
  it is seen: a change of the pane after its Enter, or a process the
  harness started. A look the runner cannot use (a person attached, an
  unreadable pane) is no answer, and the reply time runs on. A held-back
  line dropped before its Enter does not count; its line may still be
  in the input, so the next nudge sends it rather than typing a second
  copy behind it. Rejected: counting at typing, which ended a session for
  "three answered nudges" after zero Enters (fkyb's review); counting at
  Enter, which did the same after three unanswered Enters with a person
  attaching in between (v5vp's review); clearing the input before typing,
  which could throw away what a person typed there. Once a person was
  attached, the input is theirs: the next nudge types afresh behind
  whatever they left instead of pressing Enter on it alone (fkyb's
  review); like any nudge, it then sends a draft they left together with
  its line, and a second copy if they left the line as it was.
- Since Enter itself changes a live harness's pane, only a session that
  does not react at all is ended after `reply_within_minutes`. An agent
  that answers every nudge but never goes back to its wait would be
  nudged forever, so after three answered nudges with no `maity wait`
  seen in between its next quiet spell ends it, without another nudge.
  Rejected: resetting on any change without a cap (an agent that only
  answers stays deaf for good).
- A new generation clears the resume flag: it may change the harness, the
  model or the mode, and §15.14 wants a fresh session then.
- A live tool below the harness keeps the session out of the check for as
  long as it runs. An interactive session gets no `tool_call_max_minutes`
  backstop (`hung`/`tool`) yet: a tool that hangs forever there is not
  ended. Rejected: treating a quiet tool like an idle prompt, which ended
  a long build after 40 minutes.
- After `hang_after_minutes`, the runner types one fixed line into the
  pane, and only while no client is attached: a person at the pane would
  have the runner type into their session. After `reply_within_minutes`
  more, it ends the session and reports `exited`/`hung`/`idle`. It
  starts the session again with Claude Code's `--continue`, so the
  conversation survives. Until the hub carries the owner's
  `health.settings` to the runner, the minutes are the defaults, 30 and
  10.
- Anything the runner cannot read (no `ps`, a tmux error) starts the
  count again. The runner never acts on a guess.
- `-ww`: without a terminal, ps cuts the command line at 80 columns, and
  `maity wait` behind a long venv path fell past the cut. The real-tmux
  test found it.
- Rejected: restarting at once without the typed line. A typed line costs
  the agent nothing, while a restart costs it its tool state. For Codex
  and opencode a restart still starts a new conversation.
- Rejected: asking the hub whether the instance listens. The runner's
  credential reads no members, and the processes are on the runner's side
  anyway.

## A reset starts the generation's first session fresh, and `sessions` goes only to a hub that knows it

**Id:** a5205d13-c553-4d3b-aedf-f0f134c3011c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-r4apvj4kbf3a (the runner honours a reset for every harness it supports and reports it); card tsk-dqxmc1f0cxj0 (an adopted session counted, the count reset on every new generation); docs/api.md §15.6, §15.7, §15.14
**See:** https://github.com/oliver-zehentleitner/maity — 37b4b9a1-a0f0-4f6f-bb26-b607590ffa18 — as of 2026-11-20
**Revisit when:** the runner keeps the harness's session id and resumes on every start (§15.14), or the hub's report model stops refusing unknown fields

A placement whose `fresh_session` is true starts the generation's first
session fresh: the start prompt, no `--continue` (Claude Code) or `-c`
(Antigravity), whatever resume the record holds. Codex and opencode resume
nothing at an interactive start, and a supervised loop starts with its
`first` command, so they are fresh already. A later resume in that
generation, after a `hung` end, continues the new session. The runner logs
`reset: a fresh session, the last one not resumed` and counts fresh starts
in the record's `sessions` (a start whose `Launch.resumed` is false),
reset by a new generation. It is not part of the report's key: it moves
at a start, and the `running` report after it carries the new count. It sends
`sessions` only when the placement it read carries a `fresh_session` key.

**Reason:** today a new generation already clears the resume flag, so a
reset changes no argv yet; the explicit check keeps a reset fresh once a
restart resumes the session, as §15.14 wants, and covers a record that
holds a resume from a state file. The hub's report model is strict: an
older hub answers `invalid` to a report with `sessions`, every tick, so
the field waits for the hub that carries `fresh_session`, which takes it.

**Rejected alternatives:** sending `sessions` always: a runner newer than
its hub would have every report refused. A field of the runner's own for
"reset done": `sessions` is already in the contract and says the same. A
fresh start for the supervised loop's retries after a failed first run:
the loop's `again` continues the clone's latest conversation, which after
a first run that failed before writing one is the conversation before the
reset; left as it is, since the loop's handling sits beside a change in
flight there (#2016) and the same holds for every restart today.

An adopted live session of the current generation counts as one started
(`sessions` at least 1), and every path that takes a new generation sets
`sessions` back to 0, the `target_unknown` refusal included (card
tsk-dqxmc1f0cxj0, from the review of #2020). A runner restarted inside a
reset's generation before a save carried the count to actual.json, or
without actual.json, would otherwise hold 0 for a session that runs, and a
`hung` end later would start fresh a second time instead of resuming;
saving the count at the start alone would still miss a lost actual.json.
The refusal's report would carry the generation before's count.

## A new generation on an unknown target resets the record in full

**Id:** af8eca49-d7f8-4c73-8660-7fda0762940f
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-kfya5xadmn3p, the lead's decision for option (b), 2026-12-13; follow-up of the pinning tests of card tsk-ch70sv61w8f4 (cli/tests/test_supervisor_twice.py)
**See:** runner.md#a-placement-without-a-target-stays-on-the-host-it-was-first-given — 0448a690-171f-4f75-8f33-a896dd3f7e0a — as of 2026-12-13
**Revisit when:** a field of `Record` must outlive a generation change at one of the two sites but not the other

`Supervisor._place`, for a target the runner lacks, resets a record of an
older generation with the same `Record.new_generation` as `_step`, then
enters `failed`/`harness_refused`/`target_unknown`. Only `target` (the last
known host, not the unknown name) and what both resets leave alone stay.

**Reason:** the reset there was in part (counts, sessions, finding) and
kept the rest, a watch end whose TERM was sent among it. `_step` enters a
kept end before it checks `failed`, so the same generation stepped later
on a known target (a runner restarted with the target added) left
`failed` for the old generation's restart: `exited`/`hung`, resuming, its
finding filed, a new start after 10 s, without a new generation. A full
reset leaves it `failed` until the next generation, as a refusal should.
The visible cost is accepted: the failed report no longer carries the old
generation's `exit_code`, and its `since` is the refusal's own. A wait
reason already logged, such as a tmux session collision, is logged again
in the new generation: a new generation starts clean, its warnings
included (the lead's decision in review, 2026-12-13).

**Rejected alternatives:** keeping the part reset (option a): rejected
because of the watch-end restart above.

## A report the hub refuses as `invalid` is sent once more without its detail, or dropped

**Id:** b68a2e8b-8472-4cfe-88b1-8531d7275949
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-m1mkmx0ncckr (a refused placement report resent every tick); request req-gb2rgpe7k94g (the §15.7 code `codex_host_too_old` and the §15.8 rule, approved as written); docs/api.md §15.7, §15.8; the review of PR #2080 (the resend and the drop saved at once, across a restart)
**See:** runner.md#codexs-codex_home-lives-inside-the-placement-scratch-not-the-runners-state-directory — 9084b0ed-985d-41ea-906d-cd9cc6e18879 — as of 2026-11-21
**Revisit when:** the hub's `invalid` answer stops naming the failing fields in `details.fields`, or a report field other than `detail` gains a value a newer runner may send to an older hub

A placement report the hub answers `400 invalid` is never sent again as it
was (`Supervisor._send`). When `details.fields` names exactly `detail`, the
runner sends the same report once more with `detail: null` and the same
`seq`; any other `invalid` it logs once and drops, so the record counts as
settled until its state changes and the next change reports afresh. Like
the first send, the stripped report and the drop are saved at once, before
anything else is sent, so a restart never sends the refused body again. A
failure that refuses no body — no answer, `429`, a `5xx`, a maintenance
window — is sent again on the next tick as before.

**Reason:** `_check_codes` refuses a report before the `seq`
compare-and-set, so a refused report stores nothing and the same body meets
the same refusal on every tick: the hub never records the state, and the
runner's log fills with the same line. The usual cause is a runner newer
than its hub — a detail code the hub does not list yet
(`codex_host_too_old`, `target_unknown` before its fix) — and there the
state and reason are still valid and worth recording; only the detail is
not. Because the refused report took no `seq`, reusing it is safe, and the
stripped report is the same report minus one optional field. Leaving the
detail out does not help any other refusal, so the runner stops there.

**Rejected alternatives:**
- Send a refused report again on every tick, as before: the loop the card
  describes — the hub never records the state, and nothing ends it but a
  change of state or a newer hub.
- Drop every `invalid` report, the detail-only one included: an older hub
  would then record nothing of a refusal the runner reports with a new
  code, and the placement would show its last state instead of `failed` /
  `harness_refused`. Resending once without the detail records the state
  and reason the hub understands.
- Leave new detail codes unsent until every hub knows them (what PR #1979
  did for the Codex old-host refusal): the reason then never reaches the
  hub at all, even a current one.

## A stopped agent's clone stays for its retention time, then the runner removes it

**Id:** 161d5507-5b44-45d6-8bec-cacd58de58a2
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-34gb7frfbsk7 (disks of runner machines filled with the clones of agents that no longer ran there); the owner's answer to req-fdfb49yzqnhv, verbatim: "ich bin für eine zeitspanne die der workspace noch liegen bleiben darf zb 3h oder 24h falls doch noch was daraus benötigt wird oder "sofort entfernen" das soll eine option sein bitte"; the lead's decision on unsaved work (2026-11-12); docs/api.md §15.5
**Revisit when:** a placement can save an agent's unsaved work somewhere other than its clone, or the owner asks for unsaved work to go too after the retention time

Partly built (tsk-34gb7frfbsk7): this records the contract's decision. The
hub's part is in; the runner's clock, checks and removal, and the
dashboard's view, follow in their own pull requests.

A clone stays on the runner until the operator removes it, and the
clones of agents that no longer run there fill the disk. The contract
has a stop start a retention time, chosen per placement (`immediate`, `3h`,
`24h` by default, `7d`); after it, the runner removes the clone, and a
start within it continues in the same clone. The time is the owner's
answer: something in the clone may still be needed.
- Unsaved work (uncommitted or untracked files, unpushed commits,
  stashes) keeps the clone however long the retention, shown with its
  size, and the owner can have it removed by hand. The runner never
  throws away work nobody has looked at. Rejected: removing it anyway
  once the time is up, because the owner chose the time; the owner's
  reason for the time was that something might still be needed.
- Rejected: removing the clone only when the placement closes (the first
  draft). The owner asked for a time after a stop, and a stopped
  placement that is never deleted would keep its clone for good.
- Rejected: one fixed time for every placement. The owner asked for a
  choice, with "remove immediately" among it.
- The runner removes only on the hub's word (a stopped or closed
  placement it lists), never because a placement is missing from its
  list, and under the checks of `maity-runner gc` plus a process check
  and stashes, because the service runs on while it removes. The removed
  clone's credential is revoked, so nothing carries over to a later
  start.
- Removal by hand is for people only (the profile's owner or a project
  admin): it deletes unsaved work. A request stays until a report names
  it, so a report the runner decided before seeing it cannot drop it
  (spq4's review). The runner reads `remove_requested_at` on every
  placement it may remove, active under `desired: stopped` or closed, and
  names it in its report; `removed` clears the request whatever it names,
  because nothing is left to remove. `removed` is accepted in any state of the placement,
  because a start that arrives during the removal would otherwise find
  neither a credential nor a way to rejoin.
- A closed placement stays listed to its runner as long as its clone is
  held, not for 30 days: a kept clone outlives any window, and it is the
  clone that fills the disk. The same holds for people (`closed=true`
  in the dashboard's list) and after a detach: the runner still reads
  and reports on those closed placements, or the clone would be
  orphaned on its disk (v5vp's review). After a detach, the workspace
  report still reaches a placement whose `removed` this runner already
  reported, though `closed=true` no longer lists it: a retry whose first
  answer was lost must get its `200`, or the runner retries for ever.
  Rejected: taking `not_found` after its own `removed` as done, since the
  runner cannot tell it from a wrong id or a placement it never had.
- Each workspace report names its clone (`workspace_epoch`, raised when a
  removal is taken), and `removed` is final per clone. Rejected: one
  final `removed` per placement. A placement that starts again gets a new
  clone, so either its own later removal could not be reported, or a
  late retry about the old clone could revoke the new clone's
  credential (v5vp's review). The runner makes a removed clone's
  successor only after the hub took the `removed` report, under the epoch
  of that answer; a clone made earlier would carry the old epoch and all
  its reports would be dropped (spq4's review). A placement that
  continues another placement's clone reports under its own epoch, the
  one it read when it started there. Rejected: carrying the older
  placement's epoch over, which could make its first report later than
  the hub's and so `invalid` (spq4's review).

## The runner installs and updates the harness tools and maity, only where its owner allows it per tool

**Id:** 4c984f97-09b8-479b-bd1a-f56bb41057fd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-29nmydbzrg5z, the owner's request and agreed shape (chat 2026-11-12, opt-in per tool, the vendor's installer in the runner user's space, no swap under a running agent, a kept previous version, versions on the runners tab with "Update now", maity updated the same way with the older sessions restarted); the owner's answers of 2026-11-12: req-r2egh0ry0c4c (older sessions restart at their next idle point; answer event 119533), req-vpcfh15h247c (local target only, ssh targets reported; answer event 119538), both relayed by the lead in 119605; docs/api.md §15.16
**Revisit when:** an ssh target's owner wants the runner to manage its tools, a harness tool ships without an installer the runner can run in the user's space, or a tool's update needs a step only a person can do

The harness tools are built (tsk-29nmydbzrg5z, runner part; how they are
fetched and checked is the next entry); `maity`'s own update and the
dashboard follow in their own pull requests.

Operators kept the runner's tools and `maity` current by hand, and
sessions started by an older `maity` stayed on it until someone
restarted them. The contract lets the runner do it, per tool and only
when its owner says so in the runner's configuration (`install`,
`update = "daily"`); without that it touches nothing, as before. The
shape is the owner's (confirmed), and so are two points he answered for
this contract: a session an older `maity` started restarts at its next
idle point, never mid-step, and the runner manages only its own machine,
reporting what it finds on an ssh target. The parts below that are not
in his words are this design's (inferred).

- **The installer is fixed in the runner's code**, per tool, never
  taken from the configuration or the hub: a path or URL in a file the
  runner reads would let whoever can edit it run any program as the
  runner user, and the hub never grants anything to a runner. A new
  tool's installer is a code change with its own review.
- **Beside, never under.** A newer version goes in beside the one in
  use and is used from the next start of a session, and only after it
  answered its version; a running session keeps what it started with.
  The previous version stays for `maity-runner tools rollback`, a local
  command, because a rollback is the operator's call on the machine.
  An older version goes only once no running session started from it,
  and an install and a rollback hold the tool's lock across processes,
  so neither overwrites the other's `state.json` (a4xv's review).
- **A start keeps the tool its gate looked at.** The start gate reads the
  harness's probe, sandbox and held state once, under the supervisor's
  lock, and the launch uses that same view (`GateView`), held through
  the clone and join, which can take minutes. A rollback in that window
  therefore still starts the version just left, under the sandbox
  decision made for that version, and the session then counts as one
  on an older version. Rejected: a fresh look under the lock right
  before the tmux start, refusing or retrying when it changed; it would
  add a second gate whose answer can differ from the first, for a
  window that ends in a consistent start either way (47me's review).
- **Only a runner that manages a tool reports tools.** The runner sends
  `capabilities.tools`, and runs its tool thread, only when its
  configuration sets `install` or `update` for some harness. A hub from
  before §15.16 refuses the unknown field and the runner would stop at
  `hello`, and the CLI ships before such a hub is deployed everywhere;
  a runner that manages nothing has nothing to report, so it stays as
  it was. The lead chose this over waiting for the hub release
  (confirmed, seq 139517). Rejected: a retry of `hello` without
  `tools` after the refusal, and reading the hub's version first; both
  add a second path to every start for a gap that closes with the next
  hub release.
- **"Update now" is read, not pushed.** The hub stores the owner's
  request on the runner, and the runner's tool thread reads `GET /runner`
  at most once a minute while a tool is updated daily, apart from the
  event wait so an install of minutes never holds it up. Every event
  belongs to a project, and a runner without an attached project would
  never hear one, so a poll within a minute is what an event would give
  anyway. The hub drops a
  request only when the report that ends the attempt names it, its
  `requested_at` exactly as the runner read it, as a removal by hand is
  closed (161d5507). Rejected: dropping it once a report shows a check at
  or after it, which compares the runner's clock with the hub's, and the
  signing window allows minutes of skew: a check decided before the
  request could erase it (v5vp's review). One exception, without the
  token: a report that lists the tool with `update: "never"`, leaves it
  out or carries no `tools` drops its request, since that runner will
  never carry it out and the owner would see it standing for nothing
  (vhqe's review). Because equality decides, no two requests for a tool
  may share a time: the hub makes each one strictly later than the last
  it issued for that tool, a mark it keeps after the request is settled
  or dropped. Rejected: taking that floor from the standing request and
  the runner's last report, since a late or missing report moves it back
  and a reissued time is settled by an old report (hcrb's review), and a
  runner's far-future value would push it (47me's review).
- **A rollback is a state of its own.** After `maity-runner tools
  rollback`, the tool reports `rolled_back` while the version in use is
  older than `latest` (a second rollback back to `latest` reports
  `current`), and while it is, the runner does not take the version it
  left, or one that failed its version answer, on its own again; only a
  newer version ends it.
  Otherwise the daily check would undo the operator's rollback the same
  day (v5vp's review).
- **Only the owner asks**, and only for a tool the runner says it
  updates (`updates_off` otherwise): the configuration is the owner's,
  and project admins who use the runner do not change its software.
- **Logins stay the owner's.** A tool that needs a login after its
  install is reported `login_needed` and offered to no placement until
  then; the runner never reads, writes or asks for a credential.

Rejected:
- An installer named in the configuration: the reason above.
- Swapping a tool in place and restarting every session at once: an
  agent mid-step would lose its work, and the owner ruled out a swap
  under a running agent.
- An event per attached project for "Update now": the reason above.
- Project admins asking for an update: the runner's software is its
  owner's, as its configuration is.
- Restarting the older sessions at once, after the stop grace: faster,
  but it can end a task mid-step (the owner's answer).
- Installing on ssh targets too: a vendor's installer would run on a
  machine whose owner did not set it up for that, with more ways to fail
  (the owner's answer); a later card can add it.

## The runner takes a tool only as an exact vendor release it can check, and keeps it beside its state directory

**Id:** 841ed5f8-10e3-4682-8d8e-76adf97edf15
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-29nmydbzrg5z, the lead's rules for the installers (2026-11-14: no script fetched and run unless its version is pinned, the vendor's package at an exact version, the vendor's checksum checked, refuse rather than fall back, what each tool verifies written down for the security team) and the lead's approval of the agent_user scope (2026-11-14); the vendors' install scripts and documentation read 2026-11-14 (Claude Code's signed `manifest.json`, release key fingerprint 31DD DE24 DDFA B679 F42D 7BD2 BAA9 29FF 1A7E CACE; Codex's GitHub releases with a SHA-256 `digest` per asset and a sigstore bundle); `cli/src/maity/runner/installers.py`, `tools.py`, `keeper.py`; updated 2026-11-17 when opencode was offered (req-g4d2cskx6zxv): it still has no installer, and the "not offered to placements yet" wording was dropped; updated 2026-12-03 when opencode got an installer (card tsk-9hs09m3y4cm1)
**Revisit when:** a vendor stops publishing the checksum or signature used here, the runner gains a sigstore verifier, or an operator of the agent_user layout needs managed tools
**See:** runner.md#the-runner-installs-and-updates-the-harness-tools-and-maity-only-where-its-owner-allows-it-per-tool — 4c984f97-09b8-479b-bd1a-f56bb41057fd — as of 2026-11-14

The contract says "the vendor's installer"; the runner runs none of the
vendors' install scripts. It downloads one exact version's release
straight from the vendor and refuses it unless the vendor's own check
passes, before anything is unpacked or run:

- **Claude Code:** the release's `manifest.json` must carry a valid
  signature by Anthropic's release key, checked with `gpgv` against the
  key shipped inside `maity` (the fingerprint above is pinned; nothing
  fetched at install time is trusted as a key). The manifest must name
  the version asked for, so an older signed manifest cannot be replayed,
  and the binary must match its SHA-256 and size. A host without `gpgv`
  is refused.
- **Codex:** the release tagged `rust-v<version>`, its `draft` and
  `prerelease` both stated and false, its package tarball matched against
  the SHA-256 and size that GitHub's release API states (no stated size,
  no install), from the one expected URL, unpacked with tarfile's `data`
  filter. Not checked: the sigstore bundle, since the runner has no
  verifier for it; that trust is GitHub's and the vendor's account over
  HTTPS.
- **opencode** had no installer here, since its install script checks
  no checksum; it has one now, OpenCode 2 from the npm registry checked
  against the registry's SHA-512 (2026-12-03, the next entry). agy has
  one since 2026-12-04, on the checks of Google's own installer
  (9c6dd430-0ef5-416a-b294-b18b3233e146).

Every request and every redirect is https (urllib alone would follow an
https answer down to http); a download is capped at 2 GiB whatever size
a vendor states. A tarball is also capped on its decompressed bytes
(the members' cap plus 64 MiB for headers and padding), read once in
stream mode: tarfile parses pax and GNU extension headers before it
yields a member, so bounding the members and their declared sizes alone
leaves a small gzip free to expand without limit (a reviewer's point,
2026-12-03). Stream mode suits that one pass: Codex's members go through
extractall with the data filter as they are read, and OpenCode's binary
is written when it is reached and removed again if a refusal follows.
tarfile reads a pax global header by calling itself once per header, so
a few hundred chained ones raise RecursionError; it counts among the
archive errors and ends as `installer_failed` like a damaged archive.

The versions live in `~/.local/share/maity-runner/tools`, not in the
state directory: the state directory is hidden from every sandboxed
command (private.private_paths), and Codex's sandbox starts the Codex
binary and its bundled helpers inside the sandbox. In the agent_user
layout `install` and `update` are refused at load for now: the agents
run as another OS user, and the runner user's own directory is not
theirs to rely on. A managed session is started with the tool's own
self-update switched off (`DISABLE_UPDATES` for Claude Code,
`check_for_update_on_startup = false` for Codex), so only the runner
changes the version.

**Rejected alternatives:**
- Running the vendor's install script (`curl … | bash`): it would run
  whatever the vendor's server sends that minute, with no version the
  runner chose (the lead's rule).
- Trusting the manifest's or the API's checksum alone: for Claude Code
  the signature is offered, so it is used; the checksum is only as good
  as the document that carries it.
- Fetching the release key at install time: a key from the same server
  as the manifest proves nothing about the manifest.
- Falling back to an unchecked download when `gpgv` or a digest is
  missing: refused instead (the lead's rule).
- Keeping the versions under the state directory: the harness sandboxes
  could not run them.
- A world-readable tools directory for the agent_user layout now: only
  built when someone needs it (the lead's decision).

## A version whose version answer failed is kept in its own list, so that only a rollback gives `rolled_back`

**Id:** 190d4d2c-eace-4a2f-9794-7f127af7721e
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-8kc15abe8rzm, the lead's decision that the code follows the contract (docs/api.md §15.16: `rolled_back` only after a rollback) and the lead's go on the analysis of 2026-12-07; code reading and a reproduction at c927fcf9 (`tools.py`: `ToolState.skipped`, `_rollback`, `take`)
**See:** runner.md — 4c984f97-09b8-479b-bd1a-f56bb41057fd — as of 2026-12-07
**See:** runner.md — c1b5b9b9-5d7d-4db2-aea2-d74482308cb4 — as of 2026-12-07
**Revisit when:** §15.16 gives a tool state for "a version was refused and is still offered", the state file gets a version field that migrates its lists, or a third kind of version the runner does not retake appears

`ToolState.skipped` held two kinds of version the runner does not take again on
its own: the version a rollback left, and a version that failed its version
answer after its install. A later check that finds that version as the target
takes none and reported `rolled_back` for both, so a tool whose newer release
simply did not run showed `rolled_back` with no rollback behind it, against
§15.16 ("after a rollback, in use is older than the version the runner would
take").

A version that failed its version answer now goes into both lists: `skipped`,
as before, and `ToolState.failed`, which only marks where it came from. Both
stop a retake (no reinstall loop). A later check whose target is in `skipped`
and not in `failed` reports `rolled_back`, as before; one whose target is in
`failed` reports `failed` with `reason: version_failed`, the state the check
that failed the answer reported (§15.16, "Update"), so the state keeps saying
what happened. A successful take drops the entries not newer than the version it
took from both lists, and a rollback that leaves a version takes it out of
`failed`. A first install whose version answer failed reports `failed` on the
next check too, not `current` with no version. The contract is unchanged and no
state value is new.

`skipped` stays the list that guards the retake because a runner from before
`failed` (a downgrade) loads `state.json` without `failed` and writes it back
without it, but it still reads `skipped`: it does not install the version again.
One thing cannot survive such a write: the kind. After a legacy write the new
runner finds the version in `skipped` only and reports `rolled_back` once more,
until a take newer than it drops it. The same holds for a file written before
`failed` existed: its entries have no kind and keep reporting `rolled_back`
(inferred).

**Rejected alternatives:**
- `failed` alone for a failed answer, not in `skipped`: a runner from before
  `failed` drops it on save, retries a version the new one rejected, and on the
  way back the same offer shows `rolled_back` (found in review of #2527,
  reproduced with a parent/head round trip).
- A reason per `skipped` entry: it turns today's list of version strings into
  objects or a parallel map, so `load` would need a parser for two formats and an
  old file would carry entries without a reason that still need a default.
- Reporting `current` for a failed-answer target: inside §15.16's definition only
  with a stretch (`current` is "in use is not older than what the runner would
  take"), it carries no `reason`, and it would hide that the newer release does
  not run.
- A new contract state or reason for it: not needed, `failed` / `version_failed`
  already says it, and the lead asked for no contract change.

## OpenCode 2 is installed from the npm registry on its SHA-512 integrity; agy waits for a decision

**Id:** 34f47f6e-068d-4a45-b6fc-a59457c67763
**Type:** decision
**Status:** needs-review
**Evidence:** confirmed
**Source:** card tsk-9hs09m3y4cm1 (the owner's wish of 2026-12-03 that the runner install agy and OpenCode as it does Claude Code and Codex); the lead's look at the vendors' releases (message seq 265573, 2026-12-03: OpenCode's GitHub releases, a SHA-256 `digest` per asset, no checksum file or signature; agy's official installer reading a manifest with `version`, `url` and `sha512` from the same server as the binary, no signature); the owner's decision of 2026-12-03, relayed by the lead (message seq 266080), that the managed install takes OpenCode 2 from the npm registry, checked against the registry's `dist.integrity` for the exact `@opencode/cli-<target>@<version>`, the version from opencode.ai's update endpoint or as asked, any major but 2 refused, the binary at `package/bin/opencode`, provenance deferred to card tsk-jpffh4vavy3z; the lead's description of the endpoint, the registry's fields and the targets (message seq 265927); a reviewer's live check of 2026-12-03 (message seq 266569): the endpoint naming @opencode/cli 2.4.4, the vendor's v2 installer using the same target names, suffix order, tarball and binary member, and a real OpenCode 2.3.0 accepting `--standalone` and resolving both self-update switches to `update: disable`; a second reviewer's run of a real OpenCode 2.4.0 (message seq 266645): `--standalone`, `--prompt`, `run --model` and `--continue` present, `autoupdate: false` parsed to `update: disable`, the npm registry not reachable for either reviewer
**Revisit when:** the owner decides how agy is verified, card tsk-jpffh4vavy3z adds the provenance check, OpenCode 3 is released, the registry or the update endpoint changes the fields used here, or a first live install from the registry shows a fact below other than described
**See:** runner.md#the-runner-takes-a-tool-only-as-an-exact-vendor-release-it-can-check-and-keeps-it-beside-its-state-directory — 841ed5f8-10e3-4682-8d8e-76adf97edf15 — as of 2026-12-03

OpenCode's installer takes OpenCode 2 from the npm registry. The version
is the one `https://opencode.ai/update/api/latest/cli/npm` names for the
npm distribution, or the one asked for; a version that is not a plain
`2.x.y` is refused either way, since every interactive start passes
`--standalone` and `check` requires it, and only OpenCode 2 has it. The
registry's metadata for exactly `@opencode/cli-<target>@<version>` must
name that package and version and must not be deprecated; its
`dist.tarball` must be the registry's own URL for it, and the tarball,
fetched only there, must match the SHA-512 of `dist.integrity`. The
registry states no tarball size (`dist.unpackedSize` is the unpacked
one), so the download is capped at 512 MiB and the one member taken,
the regular file `package/bin/opencode`, at 1 GiB; nothing else of the
tarball is written. The trust is the registry's and the vendor's
publishing account over HTTPS, as GitHub's is for Codex. Only the
`@opencode` scope is used, not the older `@opencode-ai` one.
The target follows the machine: `<os>-<arch>`, then `-baseline` on an
x86-64 without AVX2, or where that cannot be read, since the baseline
build runs on every x86-64 and the plain one does not, then `-musl` on a
Linux without glibc (`linux-x64-baseline-musl`).

What stands behind these facts, as of 2026-12-03:
- Read live by a reviewer: the update endpoint's answer, naming
  `@opencode/cli` 2.4.4.
- Read in the vendor's official v2 installer by a reviewer: the target
  names and the suffix order, the tarball's URL form and the binary at
  `package/bin/opencode`.
- Run on real binaries by reviewers: OpenCode 2.3.0 and 2.4.0 accept
  `--standalone` (2.4.0 also `--prompt`, `run --model` and `--continue`),
  and the configuration the runner writes resolves to `update: disable`.
- Read live in the registry by the review lead, for all nine targets at
  2.4.4: the exact package names, `deprecated` absent (null), a single
  `sha512-` integrity of 64 bytes, `dist.tarball` exactly the registry's
  own URL, and no redirect on the metadata requests.
- Not yet checked live: the tarball download itself and whether it is
  redirected off the registry's host; the member layout of a fetched
  2.4.4 tarball; running a downloaded 2.4.4 binary, and how it behaves
  unattended with its updater switched off. The tests stand on fixtures
  built to that description.

agy stayed refused here (`install` and `update` under
`[harness.antigravity]`): its checksum comes from the same server as its
binary, so it proves the download arrived whole, not that it is Google's,
and the choice between pinning the checksums in maity, accepting that
check, or refusing was the owner's. The owner has since decided; see
runner.md#agy-is-installed-as-googles-own-installer-checks-it.

`maity-runner check` warns when a managed tool shares a `single`-layout
runner with opencode: an installed opencode still has no OS sandbox and
can replace the other tools' binaries, which are checked on download
only.

Known gap: neither agy nor opencode has a login question the runner
asks (`keeper.LOGIN_STATUS`), so a runner-installed opencode is offered
before anyone signed in. The two self-update switches the runner sets
(`autoupdate: false` in its configuration, `OPENCODE_DISABLE_AUTOUPDATE=true`)
each resolved to `update: disable`, the setting OpenCode 2's documentation
names, on a real OpenCode 2.3.0 in a reviewer's run, with an empty
configuration as the control that did not, and `autoupdate: false` did
on a real 2.4.0 in another reviewer's run; the older key stays because it
is the form that was checked, not the documented one. Not verified: 2.4.4
and the updater itself running unattended.

**Rejected alternatives:**
- OpenCode's GitHub releases (the first build of this installer): they
  carry only OpenCode 1, which lacks `--standalone`, so every interactive
  start would fail.
- The vendor's install script: it runs what the server sends and checks
  nothing (the runner's rule against install scripts).
- Verifying the npm package's provenance attestation now: stronger, but
  it is a separate card (tsk-jpffh4vavy3z), after this one. Since
  checked for presence and content (the next entry).
- A size check of the tarball like Codex's: the registry states none to
  compare with; the cap and the SHA-512 stand in for it.
- A prerelease (`2.5.0-beta.1`), even when asked for: the runner orders
  plain versions only, so it could neither compare nor roll back one.
- Taking the version from the release tag instead of the binary's
  answer: the runner's rule is that a new version runs and answers its
  own version before it is used; the answer is read tolerantly instead
  (the first word of the form 1.2.3, a leading `v` dropped).
- Building agy's installer on its manifest's SHA-512 now: that would
  decide the security question for the owner (who later chose exactly
  that, 9c6dd430-0ef5-416a-b294-b18b3233e146).
- Always taking OpenCode's plain x64 build: it needs AVX2 and fails on
  older CPUs; the baseline build is the safe fallback.

## OpenCode's npm provenance is checked for presence and content only, not cryptographically

**Id:** 94699f34-6870-4843-aebe-afb5076e11b3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-jpffh4vavy3z (verify the npm provenance of the managed OpenCode download, closing the gap of a compromised publish token); the feasibility brief on that card (2026-12-04: the runner is standard library only, which has no X.509 or ECDSA, so no Sigstore bundle and no `dist.signatures` can be verified without a new dependency or host tool); the lead's decision of 2026-12-04 to build option E now, the owner still choosing between A and E; the lead's live read of 2026-12-04 for `@opencode/cli-linux-x64@2.4.4`: the attestations endpoint and its two entries (npm publish v0.1 in a v0.2 bundle, SLSA v1 provenance in a v0.3 bundle), the build type, `externalParameters.workflow` with ref `refs/heads/dev`, repository and path, the DSSE subject `pkg:npm/%40opencode/cli-linux-x64@2.4.4` with a sha512 digest, and the packument's `dist.signatures` and `dist.attestations`; the reviews A3218 and A3219 of #2404 (messages seq 276888 and 276864, 2026-12-04: the statement's `_type` not required, the 1 MiB cap only checked after a 4 MiB read, an unhashable `mediaType` and deep nesting escaping as TypeError and RecursionError)
**Revisit when:** the owner decides between A and E, the runner gains a Sigstore verifier, the vendor moves its release workflow or repository, the registry serves another bundle version or changes the attestation fields, or a live install shows the subject digest in another form than hex
**See:** runner.md#opencode-2-is-installed-from-the-npm-registry-on-its-sha-512-integrity-agy-waits-for-a-decision — 34f47f6e-068d-4a45-b6fc-a59457c67763 — as of 2026-12-04

Before the download, OpenCode's installer requires the npm provenance
of exactly `@opencode/cli-<target>@<version>`. The metadata's
`dist.attestations` must name the registry's attestations endpoint for
it, with an SLSA v1 provenance. That endpoint, fetched from the
registry like the metadata (host, redirects, https) and read no further
than 1 MiB, must hold one SLSA v1 entry in a known Sigstore bundle whose
DSSE payload is an in-toto Statement v1 (`_type`
`https://in-toto.io/Statement/v1`) for `pkg:npm/%40opencode/cli-<target>@<version>`
with the tarball's SHA-512 in hex, the GitHub Actions workflow build
type, the repository `https://github.com/anomalyco/opencode` and the
workflow `.github/workflows/release.yml`. Anything else is refused
(`installer_failed`, `provenance: <what failed>`). The SHA-512 check of
`dist.integrity` stays as it was.

It is presence-and-content only, not cryptographic verification: no
DSSE signature, Fulcio certificate, Rekor entry or registry signature
is checked. It refuses a version published without provenance, or with
provenance naming another source, workflow, package or digest; it does
not refuse a forged attestation served by the registry itself. The
card stays open for real verification.

The workflow's ref is not pinned: the vendor releases from the branch
`refs/heads/dev`, not from a tag, so a ref pin would either break every
release or pin a branch that proves nothing extra. The bundle's
`mediaType` is held to the two versions seen live, so a new layout is
refused rather than guessed at. The location of the DSSE payload
(`dsseEnvelope.payload`, base64, `application/vnd.in-toto+json`) and the
SLSA v1 nesting (`predicate.buildDefinition`) follow the Sigstore and
SLSA specifications; they were not read in the live answer.

The statement's `_type` is required to be exactly in-toto Statement v1
before any other field is read (review of #2404, 2026-12-04): the
subject, predicate type and predicate mean what is checked here only in
that layout, so another or a missing type is refused rather than read
as if it were v1. The 1 MiB cap is passed to the fetch itself, which
stops reading at 1 MiB and one byte; a check of the length after a read
under the metadata's 4 MiB cap would first take up to 4 MiB of a hostile
answer into memory (same review). The live answer is two bundles of a
few KiB each, so 1 MiB leaves ample room. An answer that is nested past
the JSON parser's recursion limit, or that holds a value of a type the
checks do not foresee, is refused as provenance with that named
(`provenance: ... nested too deeply`, `unreadable attestations`), not
left to escape as a bare RecursionError or TypeError, which would lose
the diagnostic. Python 3.14 checks recursion against the real stack and
parses 100,000 levels of nesting without the error (CI of #2404, cli
3.14 and 3.15); such input is then refused by the next check instead,
so the tests raise the parser's RecursionError themselves.

Open, pending the owner: A against E.
- **A, the `sigstore` library in the runner, pinned:** full
  verification (chain, transparency log, DSSE, certificate identity,
  trust root from Sigstore's TUF repository); breaks the stdlib-only
  rule and adds a native dependency to every runner host. It would also
  cover Codex's Sigstore bundle. A builds on E's content checks.
- **E, this entry:** standard library only, content checks, trust left
  with the registry.

**Rejected alternatives:**
- An external verifier such as `cosign`, as Claude Code uses `gpgv`:
  every host without it would refuse managed OpenCode, and its support
  for npm's bundle format was not established.
- A hand-written verifier on `cryptography`: a new dependency all the
  same, with chain, transparency-log and DSSE code and a pinned trust
  root to maintain here.
- The registry's signature (`dist.signatures`) alone: it needs ECDSA as
  well, and a stolen publish token gets a valid registry signature, so
  it does not address the card's threat.
- Waiting for the owner's choice before checking anything: E catches a
  token used to publish without provenance today, and A keeps it.

## agy is installed as Google's own installer checks it

**Id:** 9c6dd430-0ef5-416a-b294-b18b3233e146
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-p2hsxnhydz0w; the owner's decision req-d0y0e1cgkk90 ("A, like Google's installer"); the lead's direction (message seq 276731/276733): pin the manifest host and the payload's bucket path, caps as for OpenCode, the pclmul check, no signature recorded plainly; Google's installer `https://antigravity.google/cli/install.sh` and the live manifest for `linux_amd64` (1.5.24), both read 2026-12-04 from copies the coordinator fetched
**Verification:** uncorroborated — the tests stand on fixtures built to the installer and the live manifest; no live download, tarball layout or downloaded agy binary was seen in this change
**Revisit when:** Google signs agy releases or changes the installer's host, manifest fields or payload location; agy gains a switch for its own updater; a first live install shows a fact below other than described
**See:** runner.md#opencode-2-is-installed-from-the-npm-registry-on-its-sha-512-integrity-agy-waits-for-a-decision — 34f47f6e-068d-4a45-b6fc-a59457c67763 — as of 2026-12-04

The runner installs agy with the checks of Google's own installer and
nothing weaker. The manifest is
`https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/<platform>.json`,
fetched only from that host (redirects too) and capped at 64 KiB;
`<platform>` is the installer's name (`linux_amd64`, `linux_arm64`, `_musl`
on a musl Linux, `darwin_<arch>`; the installer's Termux build is
refused, as the runner runs on no Android). The manifest must give
`version`, `url` and `sha512`, as the installer refuses one without `url`
or `sha512`. The payload is taken only from `https://storage.googleapis.com`
under `/antigravity-public/antigravity-cli/` (the lead's pin, from the live
manifest's URL), and must match the SHA-512. Every redirect of the
payload download must meet the whole payload rule (https, that host and
path prefix, no port, user, escape or dot segment, and no space, control
character, `?` or `#` anywhere in the raw string), not
only the host: `storage.googleapis.com` serves every bucket, so a
host-only rule would let a redirect leave Google's agy path (review
A3225). Every transfer is capped at 512 MiB, the raw binary too; of a
`.tar.gz` only the regular file `antigravity` is taken, at most 1 GiB,
written as `agy`; any other payload is the binary itself. The installer's
last step, `agy install` (shell setup), is not run: the runner keeps its
tools in its own directory.

Added beyond the installer, all stricter: a plain `X.Y.Z` version, each
part at most 9 digits since it names a directory, that must be the one
asked for (the manifest names only the newest, so an
older one cannot be installed again, while the kept one still serves a
rollback), a lowercase 128-digit SHA-512, a payload URL with no query,
escape or dot segment, and the new binary's version answer before use.
Musl is found by the installer's two loader paths or Python's libc probe,
not by its `ldd /bin/ls`.

**There is no signature.** The SHA-512 comes from the same vendor's
servers as the binary, so it shows the download is the one the manifest
names, not that the manifest is Google's beyond HTTPS. The owner accepted
that check as Google's own installer makes it.

**CPU.** agy failed on a host whose CPU lacks PCLMULQDQ. On a Linux x86-64
the runner reads the `flags` of `/proc/cpuinfo` (a flag every CPU names):
`check` reports such a CPU as an error, managed agy or not, and the
runner refuses it before any fetch, the manifest included (the update
check asks for the newest version first), its log naming the reason, since
`tools.take` keeps only the reason code. Elsewhere, or where cpuinfo
cannot be read, nothing is said and nothing refused.

**agy updates itself** in the background during runs (its installer says
so), and no switch for that is known, so unlike the other managed tools
it runs with its updater on. That conflicts with the runner's rules for
managed tools: only the runner changes the version, a version is used
only after the runner checked it, and never under a running session.
Where agy writes the new version is not known. If it replaces the binary
it runs from, the version directory named for one version then holds
another, unchecked by the runner, `maity-runner tools` and the hub keep
showing the old version, and a rollback swaps to a directory whose binary
may have moved on as well; the runner's own update still goes beside it
into a new directory and switches atomically, so the runner's switch
itself is not broken. `check` warns when a managed binary answers a
version other than the one the runner installed. Whether to accept this,
find or ask Google for a switch, or keep agy unmanaged is open and not
decided here.

Alternatives: unknown beyond what the earlier entry records (pinning the
checksums in maity, accepting the vendor's check, refusing); the owner
chose accepting the vendor's check.

## Placed sessions commit as the runner's `[git]` identity, set through the environment

**Id:** ad2b5d74-ce26-40cc-ae2c-50f22c3e008a
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-z27pwcfr03wm (the runner test of 2026-11-11 on #1592: `git commit` in a placed Claude Code session failed with "empty ident name (for <maity-runner@…>) not allowed", the checks were refused); the lead's decisions on that card, message 123366, 2026-11-13; the review of #1735 (the control-character finding) and the review lead's fix order, message 123623, 2026-11-13; git 2.53 in a scratch repository with an empty `HOME`, no system configuration and a read-only `.git/config`, 2026-11-13; `cli/tests/test_session_identity.py`
**See:** runner.md#git-in-a-sandboxed-session-works-without-writing-gitconfig — 82e70deb-7cf9-4ea1-be2f-137186b20b2d — as of 2026-11-13
**Revisit when:** a placement should commit as an identity of its own (per agent or per repository), git stops letting `GIT_AUTHOR_*`/`GIT_COMMITTER_*` override the configuration, or a harness filters these variables out of the commands it runs

Every placed session gets `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`,
`GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL` from the runner
configuration's `[git]` table (`name`, `email`, both required in it), for
every harness and layout (`adapters.git_identity`). Without the table the
default is the generic `Maity agent <maity-agent@invalid>`, and
`maity-runner check` warns while a harness other than `stub` is configured.
`config user.name` and `config user.email` are no longer among the granted
git subcommands. It is the session's default, not a lock: `git commit
--author` sets another author, and a program the session runs (an allowed
check) can start git with an environment of its own. Both values are
refused when the configuration is read unless `str.isprintable()` accepts
them.

**Reason:** the session had no identity anywhere. Its environment is a
fixed few variables, the agents' user on the runner VM has no
`~/.gitconfig` and an empty passwd name, and the agent could not set one:
the sandbox keeps `.git/config` unwritable and `git -c` is denied. The
variables win over every git configuration, so a plain `git commit` works
with nothing written anywhere. They also close a gap the card did not
name: in the `single` layout the agents' home is the operator's, whose
`~/.gitconfig` is not among the hidden secrets, so placed sessions there
had committed under the operator's personal address. The generic default
keeps every runner working while naming no one; `.invalid` (RFC 2606) can
never be a real address, so no owner's or team's address is built into an
open-source default. Setting the team identity is each deployment's
operator step. The `config user.*` grants became pointless (the variables
win) and, without a sandbox, wrote `.git/config`.

**Rejected alternatives:**
- `user.name`/`user.email` through `GIT_CONFIG_COUNT`, beside the settings
  already passed that way: it works as well, but `GIT_AUTHOR_*` and
  `GIT_COMMITTER_*` are git's own variables for this and win even over a
  `-c user.name`; `--author` still changes only the author.
- Letting the agent set its identity (`git config` writable, or `-c`
  allowed): `.git/config` and `-c` can run a program outside the sandbox
  (82e70deb).
- The team identity as the built-in default: every operator's runner would
  commit under the maintainer's address unless they noticed (the lead's
  decision, option a of three).
- Requiring `[git]` with no default: an existing configuration would stop
  passing `check` and `serve` on upgrade.
- An identity per repository grant: not needed now (the lead's decision).
- Refusing only control characters (category Cc: C0, DEL, C1) in the two
  values, the first fix the review of #1735 asked for: it would keep format
  characters such as U+200C, which some names use, but also invisible ones
  in every commit. The review lead preferred everything `str.isprintable()`
  refuses; an identity for agents does without U+200C. The first version
  refused only C0 and DEL in the name and nothing in the address, so a NUL
  passed `check` and failed only when a session was started (review of
  #1735).

Which checks a repository's grant allows stays the operator's choice in
the runner configuration; the contract only says the hub neither sees nor
checks it (§15.1, §15.3). `docs/runners.md` shows the entries for a Python
repository. Rejected: the repository declaring its own checks in a
committed file. The project's committed configuration is never loaded
(adapters' module docstring), because a branch could then widen its own
grant. `git apply` stays ungranted (the lead's decision).

## Files on the agents' side are read bounded, and a clone only in the start task

**Id:** 096be6c1-a4b4-400e-9e1d-f876c8000edd
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-vyp87d3hnbem (the lead's security review of 2026-11-13, item 1, and the fix it named); implementation 2026-11-14; the anchored walk from a code review of the change on 2026-11-14, which reproduced a `.git` swapped for a link between the listing and the read
**Revisit when:** the runner reads the agents' side through a channel of its own instead of running commands there, or the supervisor stops holding one lock for every placement
**See:** runner.md#the-limit-file-is-read-on-the-agents-side-by-the-runners-own-module-not-by-dd — aa29acab-65eb-4f60-a8da-ee284877266f — as of 2026-11-14

Every file the runner reads from the agents' side (a clone's
`.git/config`, its `.git/info/exclude` and `.git/maity/state.json`, a
pane log, the agents' user's Claude Code settings, and the managed
settings the hook check reads) goes through
`AsUser.read`, which reads the way the limit file was already read
(`limitread`): no link followed, no wait on a FIFO, a regular file only,
at most a limit the caller names. Every read is anchored at a directory
the runner knows (`under`: the clone, the agents' file directory, the
agents' home, the managed settings' own directory): that directory is
opened, each directory below it is opened from the one before with
`O_NOFOLLOW | O_DIRECTORY` (`dir_fd`), and the file from the last of
them, so no link anywhere below the anchor is followed (the walk is
`fdwalk.descend`, shared with maity's other walks, d0f92e8e). In the runner's own process that is `limitread.take`;
through sudo or on an ssh host it is the runner's own module there
(`--under`, `--bytes`, `--offset`), within `READ_TIMEOUT`, a timeout
turned into an `OSError` every caller handles. The supervisor's tick,
which holds the lock `update` and the reports wait on, reads only the
runner's own workspace record of an existing clone (`workspace.owned`);
the clone's `.git` is checked (`clonecheck`) and then read for its origin
by the start task (`workspace.prepare`).

**Reason:** the agents can replace any of these files, and the clone's
`.git` too, between two looks at it. A read that follows a link to an
endless device, waits on a FIFO or takes a huge file into memory, done
while the supervisor holds its lock, stops every placement on the runner,
not only the one whose clone it is. One way of reading for everything on
that side means a new caller cannot pick the unsafe one by accident.
`O_NOFOLLOW` covers only a path's last name: an agent could swap its
already listed `.git` for a link to a directory outside the clone, and a
read of `.git/config` by its full path would take that directory's file
as the clone's. Walking down from the anchor refuses that swap.

**Rejected alternatives:**
- `tail -c` and `head -c` through sudo, as the logs were read: bounded in
  size with `head`, but they follow links and wait on a FIFO, and a
  killed `sudo` leaves them waiting.
- `dd` with `iflag=nofollow,nonblock`: macOS's `dd` has no `iflag`
  (aa29acab).
- Comparing `.git`'s device and inode with those seen at the listing (as
  `MAITY_GIT_DEVICE` and `MAITY_GIT_INODE` do for git's own runs): it
  covers `.git` alone, not the other directories on the way to a log or the limit file, and
  leaves a window between the comparison and the open.
- Walking from `/` without following any link: refuses ordinary
  configured paths that run through a link (`/home` on some systems,
  macOS's `/var`); the anchor is the runner's own path, only what lies
  below it is the agents'.
- Keeping the origin check in the tick with a safe read: still a command
  through sudo or ssh, up to its timeout, under the lock every placement
  needs.
- Falling back to `tail` where an ssh host's `maity` is older than the
  runner's: it would keep the unsafe read alive. Such a host reads
  nothing, as for the limit file, and an existing clone there is refused
  as `origin_mismatch` until the host's `maity` is updated.

## One no-follow descriptor walk, one bounded read and one capability check (`fdwalk`); each caller keeps its root and its wording

**Id:** d0f92e8e-6191-427e-b6d7-f37eb64c427b
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-zzjc91gq8ar1 and the lead's decisions on it (the root policy kept and pinned on both sides; the ref copy and the pointer read moved onto the shared read as commits of their own), 2026-12-18; `cli/src/maity/fdwalk.py`
**Revisit when:** a caller needs a walk `descend` cannot give (another open flag on the way, such as the scratch's `O_PATH` route), or the root policy of one caller changes
**See:** runner.md#files-on-the-agents-side-are-read-bounded-and-a-clone-only-in-the-start-task — 096be6c1-a4b4-400e-9e1d-f876c8000edd — as of 2026-12-18

`maity.fdwalk` holds the three steps the walks below a directory someone
else can write shared as copies: `supported()` (a name opens in a
directory's descriptor without following a link), `descend()` (down from
an open directory one name at a time, no link followed, every descriptor
of its own closed on every way out) and `read_regular()` (a regular file
of at most a limit, opened with `O_NOFOLLOW | O_NONBLOCK`, its type
checked on the descriptor). scratchop, the worktree prune, limitread,
inclone, clonecheck's ref copy and runner record, and the pointer block
use them. What differs between them stays with each caller: whether its
root is opened as it stands (the runner's own anchors: the workspaces
root, a clone it located, limitread's `under`) or refused when it is a
link (the clone's root in inclone, pointer and `opened_clone`), since
`descend` never opens a root; how a missing name reads (absent, missing,
"no such file", an error); the refusal wording, from the failure's kind
(`StepError`); what to do where the check is False; and inclone's `.git`
device and inode check at each step, a hook. `descend` and the callers let
a descriptor go only once the one that takes its place is held, and drop
an error that close reports there (`release`), so a failing close leaves
nothing open and closes no number twice. When `read_regular` (or the
pointer block's read around `read_fd`) refuses a file (`NotRegular`,
`TooLarge`) it lets the file's descriptor go with `release` too, so the refusal is what its caller sees and not a close
error after it, while a read that succeeded still raises its close's
error (tsk-q4rxzwv94vbs). `read_regular` always opens
with `O_NONBLOCK`: its type check runs on the open descriptor, so every
kind of file has to open at once for a non-regular one to be refused
there; the ref copy opened without it before, and now refuses a
non-regular file at that point instead of reading it.

**Reason:** six copies of the same walk drifted apart in small ways (one
took `EMLINK` as a link, one looked at the name after a failure, one read
without `O_NONBLOCK`). One walk and one read leave the policy differences visible as each caller's
own few lines, pinned by tests on both sides.

**Rejected alternatives:**
- One root policy for every caller (always refuse a linked root, or
  always follow it): refusing breaks configured roots that run through a
  link (a symlinked temp directory, `/home` on some systems); following
  it would let an agent's link at a clone's root lead maity out of it.
- `descend` opening the root itself, with a flag for the policy: the
  callers open their roots in four different ways (as it stands, no
  follow, a checked clone's descriptor, the scratch's `O_PATH` route from
  `/`), so the flag would be the whole difference again.
- Moving inclone's scratch route, scratchop's `O_PATH` widening and uid
  checks, and the reads that truncate (`limitread.take`) or check hard
  links (`inclone.read`) into fdwalk too: each is one caller's own, and
  a shared form would carry options for a single user.

## A placement's log is held to `log_keep_bytes` by its own writer, keeping the newest half

**Id:** 9bdc2aa5-b5dc-489a-bda6-db7c06d3eed5
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-vyp87d3hnbem (the lead's security review of 2026-11-13, item 2: `limits.log_keep_bytes` was documented and never applied); implementation 2026-11-14; cutting to the newer half instead of rotating confirmed by the lead on 2026-11-14; the real-size check from a code review of the change on 2026-11-14, which reproduced another writer's append taking the log past the limit
**Revisit when:** someone needs a pane's older output after the limit, or tmux's `pipe-pane` gains a size limit of its own

tmux's `pipe-pane` hands a pane's output to `maity.runner.logcap` (`maity
runner logcap` on an ssh host) instead of `cat >>`. The module runs on the
agents' side, appends to `<agent_files>/logs/<placement>.log`, and when
the next chunk would take the log past `limits.log_keep_bytes` it first
cuts the file to its newest half, through a copy renamed over it. A
write that fails (a full disk) drops that chunk and the module reads on.
The module is the log's only writer, but the log lies on the agents'
side, where they can write it too: before every write, and once more
when the pane ends, it takes the file's real size (`fstat`), not its own
count, and reopens the path when the file there is no longer the one it
holds (device and inode). Bytes another writer appends count at the
module's next write, so the log holds the limit after each of its
writes and when it ends.
`maity-runner logs --follow` starts again at the log's beginning when it
finds the log shorter than what it showed.

**Reason:** the writer is the only process that sees every byte as it
arrives, so it holds the limit without a second process watching the
file. A private count of its own bytes missed what others append, and a
log renamed away and replaced kept receiving output in the old file. Keeping the newest half leaves the output that
explains a failure, which is what the log is read for, and bounds the
disk to one limit per placement.

**Rejected alternatives:**
- Rotating to `<placement>.log.1`: twice the limit on the disk, and a
  second file `logs` would have to know about.
- The supervisor cutting the logs on its tick: a command through sudo or
  ssh per log and tick, racing the writer's appends.
- Emptying the log when it is full: drops the output that led up to the
  limit, usually the part someone wants to read.

## A placement's scratch lives beside its clone, one per placement, and is never kept

**Id:** 03fee927-492a-4983-a4cc-738d192e26f0
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the lead's go on the design note for tsk-dpe3d5g5eh4k, 2026-11-17; the maintainer's card after the agents' VM filled with leftovers, 2026-11-16; the lead's decision on the gc refusal rules and the runner's own end after the reviews of #1915, 2026-11-17; the lead's decision that gc reads the sessions first, after the review of #1917, 2026-11-17
**See:** runner.md — 783e476c-3975-43de-9c4e-7c3a5da57be7 — as of 2026-11-17
**Revisit when:** agy's sandbox is shown to write somewhere the runner can name per placement; opencode's adapter grants its file tools a writable path outside the clone; a harness needs its scratch reported to the hub

Each placement gets `<workspaces>/<project_id>/.scratch/<placement id>`
(since tsk-c7zzd440x8pn `<workspaces>/.scratch/<project_id>/<placement id>`,
under one holder; entry 87396593-13e8-4289-8b95-0f97fdf38e51),
passed as `MAITY_SCRATCH` with `TMPDIR` inside the scratch when a Unix
socket fits under that tmp: Claude Code binds its sandbox socket
`claude-socks-<16 hex>.sock` (34 bytes) under `TMPDIR`, a socket path holds
at most 107 bytes on Linux (103 on macOS), and a deep workspaces root made
it 117 in cli 0.1.0a16,
so no Claude Code placement's sandbox started. Where `<scratch>/tmp` leaves
no room, a Claude Code or Codex placement gets a private `TMPDIR` in a
leaf under the per-user tmp parent, when that leaf can be made, and that
path is what the session uses (`adapters.session_tmpdir`). A sandboxed
Claude Code placement that gets no such `TMPDIR` is refused and is not
started on the shared tmp. A placement that is neither of those two, or
one of those two where no leaf can be made and the start is not a
sandboxed Claude Code start, gets no `TMPDIR` (it starts from a clean
environment, so tools use `/tmp`) and only `MAITY_SCRATCH` names the scratch
(`adapters.scratch_tmpdir`). Under the default root `~/maity-workspaces` a
scratch tmp with no room is the usual case: a home longer than `/home/ab` already leaves no room. The runner removes it
when the placement closes; after a stop it is to go on the clone's clock,
which is not built yet (tsk-34gb7frfbsk7). Nothing
in it counts as unsaved work, and only the operator sees its size and
removals (`maity-runner status`, `removed.jsonl`). `maity-runner gc
--scratch` removes one only when the hub's list says its placement is
not active and the sessions it read first hold none of it; sessions it
cannot read keep every scratch. It is the rule the service applies when
a placement closes. Only Claude Code and
Codex get one, the harnesses whose sandbox the runner can open for it;
agy's sandbox is not shown to write there, and opencode's adapter has
no proven writable scratch (its file tools are denied paths outside the
clone, `external_directory: deny`).
maity reads a named file there as in the clone, which widens the
clone-only read (the entry under See) to the path the runner recorded.
`maity runner scratchop` works only on a placement's scratch below the
root it is given, and `maity-runner` refuses its operator commands to a
placed agent; an agent's
scratch of another placement of the same OS user stays reachable until
the operation has a runner-only entry (tsk-54492gk4xp69).

**Reason:** reviews and tests left evidence folders, temporary clones and
virtual environments in the agents' shared home, which no removal of a
clone reaches. A known place per placement can be removed when the
placement ends without asking what in it matters.

**Rejected alternatives:**
- Inside the clone: git sees it, and the clone's removal keeps a clone
  with untracked files as unsaved work, so the leftovers would keep
  the clone.
- Inside an `antigravity` workspace folder: the runner refuses a folder
  holding anything but `repo`, since agy loads what is there.
- One scratch per clone instead of per placement: a placement that
  continues a clone would inherit another's leftovers, and the scratch's
  end is the placement's.
- Its size in `workspace_outcome`: a new field for something the
  operator alone acts on; the lead kept the hub out of it.

## Each runner has its own workspaces root; documenting it without a check warning

**Id:** 961f74b8-508b-45b4-b5cd-accec27ecd83
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** 2026-12-31 — card tsk-vrzxhddz55vm, raised in the review of #1917; the proposal to document only and the lead's approval of it, 2026-12-31
**See:** runner.md — e4efe327-6cb4-4ec7-bb95-354d6253b18e — as of 2026-12-31
**See:** runner.md — 03fee927-492a-4983-a4cc-738d192e26f0 — as of 2026-12-31
**Revisit when:** the runner records ownership under the workspaces root, or gc changes which scratches or clones it collects

The operator and API documentation say that each runner needs its own
workspaces root, never shared between runners
(`docs/runners.md`, `docs/api.md` §15.5). They describe both cleanup
commands as they are: `gc --scratch` collects every scratch under the
root whose placement this runner's hub answer does not list as active
and for which this runner sees no session, including a scratch it has
no record of; `gc --revoked` visits only the workspaces in this
runner's `<state_dir>/workspaces.json`. `maity-runner check` gives no
warning about a shared root.

**Reason:** gc reads only this runner's active placements from the hub, and gc's lock covers only this runner's state directory. A
shared root therefore lets one runner's `gc --scratch --yes` remove
another runner's active scratch. Keeping each root to one runner
avoids that without changing what gc collects, which also reaches
scratches this runner has no record of.

**Rejected alternatives:**
- A warning from `maity-runner check` when the root holds another
  runner's workspace, proposed by the card if it could be told
  cheaply: the root holds no record naming the runner that owns a
  clone or a scratch. Workspace records live in each runner's own
  state directory, and a clone without a record here can also be left
  over from a lost state directory or made by hand. Such a warning
  would raise false alarms or need new ownership records.

## A placement's test slots and test cluster live in its own scratch, so its slots bound only its own runs

**Id:** 2ce039de-925e-4244-9a90-8336e9375d68
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-w7qtcbzcshn9, filed by the lead from tsk-deaaanqsq5e2 (placed sessions bypassed `tools/run_slot.sh`'s slots), 2026-11-20; security's rejection of a directory shared by a user's placements and the lead's choice of the scratch, 2026-11-20; the security review of #2032 (other placements' scratch denied, scram with a per-placement password kept outside every sandbox), 2026-11-20; red team's probe that Claude Code's sandbox refuses a Unix socket in the own scratch, and the lead's ruling to leave the cluster out of Claude Code placements and not to allow Unix sockets there, 2026-11-20
**See:** runner.md — 03fee927-492a-4983-a4cc-738d192e26f0 — as of 2026-11-20
**Revisit when:** a runner-mediated slot lock bounds heavy runs across placements (tsk-w7dx3h9mn8dp); each placement runs as its own OS user; `with_postgres.sh` moves its socket out of the data directory; the test cluster reaches Claude Code placements over TCP (tsk-zk2cse7s2rf7); a Codex session is found unable to start the cluster

The runner sets `MAITY_RUN_SLOTS_DIR=<scratch>/slots` for every placement
with a scratch under the workspaces root, and `MAITY_RUN_NAME=<handle>#<instance>`
(the handle alone before the hub has named an instance; a value of any
other shape is left out). The session gets `MAITY_PG_DIR=<scratch>/pg` and
its password only where `<scratch>/pg/.s.PGSQL.<port>` fits a Unix socket
path (`adapters.pg_dir`, room for a five-digit port), as `TMPDIR` does (the
entry under See). Otherwise the runner logs that it left them out. A
Claude Code placement gets no test cluster yet (`adapters.gets_test_cluster`):
on Linux its sandbox refuses `socket(AF_UNIX)` with EPERM (seccomp, before
any path is checked), even inside the placement's own scratch, so the
runner draws no password file for it and starts it without `pgenv`. macOS
is untested and treated the same. Its test slots work as everywhere. A
cluster over TCP on 127.0.0.1 for these placements is tsk-zk2cse7s2rf7.
Codex keeps the cluster, though no Codex session has started one yet. No path
is opened in any sandbox beyond the scratch, which the sandbox already
writes and which goes when the placement closes. Within a placement,
`with_postgres.sh` keeps reusing its own cluster across runs.

Two hardening steps keep the scratch the placement's own:
- **Other scratches denied.** Every other placement's scratch is listed at
  the start (`private.other_scratches`) and joins the private paths, as
  the other clones' credentials do. Claude Code denies them (`denyRead`,
  `denyWrite`). In Codex they stay inside the hidden workspaces root, so
  `outermost` leaves them out of the profile. A listing that cannot be
  completed refuses the start. The list covers the scratches that exist at
  the start. One made while a Claude Code session runs was a known residual
  (tsk-rbys2j9q0m48, done; the other clones' credentials are tracked on
  tsk-wack9qv36n0c): that session could read it, but live probes
  showed it could neither write it (the sandbox writes only its own paths)
  nor connect to that placement's cluster socket (the sandbox refuses
  every Unix socket, its own included). agy and opencode are not kept out
  by these rules. Since tsk-07dwr3t80rg0, Claude Code also denies the own
  project's whole `.scratch` for reading and opens its own scratch again,
  and another project's `.scratch` is listed whole; since tsk-c7zzd440x8pn
  every scratch sits under one holder `<root>/.scratch` that Claude Code
  denies the same way, which closes the residual for a project with no
  scratch yet at the start (entries
  b856de03-d42e-4100-9ee3-a26803524f47,
  87396593-13e8-4289-8b95-0f97fdf38e51).
- **Password-protected cluster.** The cluster takes a password, which
  `with_postgres.sh` gets as `MAITY_PG_PASSWORD` and uses to make the
  cluster with `scram-sha-256`. The runner draws it once per placement into
  `<workspaces>/.maity-pg/<placement id>` (scratchop `pg_make`: 0600,
  created exclusively without following a link, never overwritten, removed
  at the close). That holder is 0700, outside every scratch and clone, and
  at a fixed path, so every sandbox is denied it from its first start; a
  placement made later adds no path to deny. The session never reads the
  file. The runner starts it through `pgenv`, which reads the password
  outside the sandbox and sets it, with `MAITY_PG_DIR`, in the session's
  process environment, never on a command line or in tmux's environment
  (`launch.env` reaches tmux as `-e`). Both are set or neither, so a
  cluster with `trust` is never made in a scratch. `pgenv` is a module the
  runner starts with its own interpreter, never a `maity runner`
  subcommand: an agent's `maity` runs outside its sandbox, and `pgenv`
  starts any command it is given. So placements on an ssh host, whose
  interpreter the runner does not know, get no test cluster yet.

The password keeps out a same-user process that can reach the socket path
but not the session's files or process environment. A fully unsandboxed
process of the same user can read the session's environment, and the
password does not claim to stop it.

**Reason:** the scripts' default, `~/.local/state/maity/`, is outside what
either sandbox writes, so placed sessions ran their heavy suites without a
slot and without a line in the slot log. Placements of one OS user serve
different projects and must stay apart, so a cluster or a slot file must
not be writable by two of them. A writable data directory lets its writer
plant PostgreSQL configuration (`archive_command`, preloaded libraries,
include files) that runs when another session starts the server, and
shared lock files allow squatting. The scratch is already per placement,
0700, made without following a link and removed at the close, so it adds
nothing to what security reviews.

The cost: slots now bound one placement's runs only. They no longer queue
the heavy suites of different placements on one machine. That is left to
a slot lock the runner holds and agents cannot write (tsk-w7dx3h9mn8dp).

**Rejected alternatives:**
- One `<workspaces>/.runs` shared by a user's sandboxed placements (the
  first shape of this card): rejected by security for the reasons above.
- A new `<workspaces>/.runs/<placement-id>` per placement: the same
  lifecycle as the scratch, plus a second directory to make, grant,
  remove and collect. Its only gain is a socket path about 20 bytes
  shorter.
- The scripts' default under `~/.local/state/maity/`: that directory also
  holds `MAITY_STATE_DIR` credentials of agents joined by hand, so it
  cannot be opened to a sandbox.
- A new password at each session start: the cluster outlives a restart,
  so each start would have to reset the role's password (`postgres
  --single` with the server stopped) and could break a run still using it.
  One password per placement needs neither.
- The password file in the placement's own scratch, read by the session:
  the scratch is not denied to a session that started before it existed.
- Denying the whole workspaces root and re-allowing the own clone and
  scratch: it rests on an allow inside a deny that is not shown to work in
  this sandbox, and the own credential's deny would sit inside it.
  (Superseded by 8f55709d-f486-45e1-baa6-bc19facf37dc, tsk-667qbcp9ea4e:
  now the decision for Claude Code, gated on a live probe.)
- A non-superuser cluster role: the hub's own tests run as a superuser
  (`hub/tests/test_db_role.py`).
- Claude Code's `allowAllUnixSockets`, so its sessions could bind the
  cluster's socket: on Linux it turns the sandbox's whole seccomp filter
  off, not only the socket rule (red team's probe). A cluster over TCP on
  127.0.0.1, which the sandbox allows, comes in tsk-zk2cse7s2rf7 instead.

## A sandboxed Claude Code placement starts only where the host gives its seccomp step what it needs, and `runner check` probes that the step applies

**Id:** c774c132-1f84-4b61-bb01-13a6ee7ca7e3
**Type:** decision
**Type:** constraint
**Status:** open
**Evidence:** inferred
**Source:** card tsk-rbys2j9q0m48, filed from the security review of #2032, 2026-11-20; the ops team's read-only reading of the Claude Code 2.1.328 and 2.1.329 binaries (minified): the supported machines, the helper's resolution and the built-in helper handed in by file descriptor, the warning sent to the sandbox runtime's debug logger, 2026-11-20; `/proc/self/status` of an unconfined shell on a test host (`Seccomp: 0`, `Seccomp_filters: 0`), 2026-11-20; the ops team's live run of Claude Code 2.1.329 on an x64 Linux runner host (a throwaway session, no placement): headless with `SRT_DEBUG=1` the filter was applied, the interactive interface showed no sandbox-runtime line while it ran, 2026-11-20; the lead's decision for the static preflight, the headless probe in `check` only and dropping the pane check, 2026-11-20; the security review of #2063 (the pinned socket settings, the user settings refused) and the lead's decision to warn, not refuse, on a version whose probe has not passed, 2026-11-20; the security delta review of #2063 (the settings read only at a start), 2026-11-20; the code review of #2063 and the review lead's decision (an ssh target's kept preflight forgotten while unreachable, the settings read before the probe), 2026-11-21; a read-only reading of Claude Code 2.1.330's binaries from npm for the move of `capabilities.CHECKED` to 2.1.330, 2026-11-22 (`@anthropic-ai/claude-code-linux-x64` and `-linux-arm64`, binary sha256 `f390eaa0814e6a1bff74cbb47acb74cb9c89d30ced809fe0af5af00c7bfe8ebb` and `6016f90cac783e367fb1aa97c768a2efb94a0128a5b46b70fb3d8fcbbd9dd444`): the same supported machines (x64, arm64; ia32 named unsupported) and the same two debug lines as in 2.1.329; the `check` probe on 2.1.330 on an x64 runner host, which saw the step applied (Unix socket blocking), 2026-11-22
**See:** runner.md#a-placements-test-slots-and-test-cluster-live-in-its-own-scratch-so-its-slots-bound-only-its-own-runs — 2ce039de-925e-4244-9a90-8336e9375d68 — as of 2026-11-20
**Revisit when:** every move of the Claude Code version pin (`capabilities.CHECKED`): run the `check` probe, and read the supported machines and the probe's two lines from the binary again; Claude Code shows the block's state itself or fails closed without the step; it is verified whether Claude Code reloads user settings during a session; each placement runs as its own OS user

**Decision.** On Linux, before every start of a sandboxed Claude Code
placement (`Supervisor._refusal`) and in `maity-runner check` (local and
each ssh host), the runner reads as the agents' user the machine
(`uname -m`; `x86_64`/`amd64` as `x64`, `aarch64`/`arm64` as `arm64`, in
lower case) and `/proc/self/status` (`capabilities.claude_seccomp`). It
starts the placement only for a machine in `CLAUDE_SECCOMP_ARCHES` (x64
and arm64) on a kernel that has a `Seccomp:` line and, from Linux 5.9, a
`Seccomp_filters:` line. Their values are the reading task's own (0 for an
unconfined shell) and are ignored, as long as they read as numbers. Any
other machine, a missing line or an answer that cannot be read refuses the
start (`harness_refused`, the reason in the log) and is an error in
`check`. An `ok` is kept per target for the service's lifetime, and
anything else is read again at the next start. That is enough for the
machine and the kernel: neither changes while the service runs, and a
reboot restarts it. Seatbelt (macOS) has no seccomp step and is not
checked.

The placement pins its socket settings and refuses user settings that would
change them. Its settings file sets `sandbox.network.allowAllUnixSockets`
to `false` (`adapters.claude_settings`); a `--settings` file wins over the
user's settings, as the runner already relies on for `disableAllHooks`.
Placements load the agents' user's settings (`--setting-sources user`), so
a sandboxed Claude Code start is refused, and `check` reports an error,
while that file carries `sandbox.network.allowAllUnixSockets`,
`sandbox.network.allowUnixSockets` or `sandbox.seccompConfig`, whatever
the value, or cannot be read as a JSON object
(`capabilities.claude_socket_settings`, read as `claude_hooks_off` reads
it, at every start). The managed settings win over the `--settings` file,
so they are read for the same keys and refused the same way, an unreadable
managed file included.

After an `ok` preflight, `check` alone (never a start) runs the installed
Claude Code once headless as the agents' user
(`capabilities.claude_socket_probe`): the sandbox on with socket blocking
left on, `SRT_DEBUG=1`, one harmless command, a bounded timeout. Its
standard error decides: the runtime's line that it applies the seccomp
filter for Unix socket blocking is `ok`; its warning that the helper is not
available is an error that the block is off; a timeout, a non-zero exit,
output that cannot be decoded or neither line is an error that the block
is not confirmed. The model's answer is not kept. Operators run `check`
after every version pin. `check` reads the hook and socket settings first
and runs the probe only while both are clean: a pass under settings that
refuse every start would be kept for a configuration no start runs with,
so none is run or kept then.

An `ok` preflight is kept in `Target.seccomp`. A local target keeps it for
the service's run; an ssh target forgets it when it turns unreachable
(`Supervisor._reachable`), because the machine that answers under that
name when it is back may be another one or run another kernel. A re-read
at every start was weighed and left out: a dropped connection is the
point where the host behind the name can change, and the reviewers chose
that cheaper refresh.

`check` keeps, per target, the Claude Code version whose probe passed in
the state directory (`capabilities.PROBE_FILE`, written with
`state.save_state` like the runner's other state files) and forgets it
when the probe does not pass. At each sandboxed Claude Code start on Linux
the service reads it (`Supervisor._probe_warning`): an installed version
that differs, or no record, is logged with a line to run `check`, once
per target and installed version for the service's run
(`Target.probe_warned`), and the start goes ahead. `check` reports the
same line as an error, so the operator sees it, when its probe does not
pass or is not run; a pass in the same run is recorded before anything is
compared, so it adds no such line. The runner installs Claude Code
itself, so refusing every start after a version pin until someone runs
`check` would be an outage.

**Reason:** every placement of a host runs as the same OS user, so the
seccomp step is the only thing between a sandboxed command and the other
placements' sockets and the agents' tmux server. A read-only path does not
stop a connect. The other-scratch residual of the entry under See (a
scratch made after a session started is readable to it, but it cannot
connect to that placement's sockets) holds only while the step runs. Read
from the binary: Claude Code supports the step on x64 and arm64 only (ia32
is named unsupported, any other machine too), and when no helper resolves
it runs the command in bubblewrap with Unix sockets open. It sends the
warning to the sandbox runtime's debug logger, which (inferred) writes only
with `SRT_DEBUG` set. So nothing a session shows says the block is off,
and only a check before the start fails closed. The static preflight sees
the host, not whether Claude Code hands its built-in helper in by file
descriptor (the other places it looks for one are empty under the runner's
native install); the headless probe shows that. It stays out of the start
because it spends a small prompt on the agents' Claude login each time.

**Open residual.** That the built-in helper is handed in is established
for 2.1.329 on x64 by a live probe on 2026-11-20; re-check on every
version pin with the `runner check` probe. A start does not run the probe,
so a host where it fails still starts placements while its preflight
passes; `check` reports it as an error.

**Open residual.** The socket-settings check reads the managed and user
settings at a start. If Claude Code re-reads its settings files during a
session, a change to the user settings made after the start, from outside
a Claude Code sandbox, is not seen until the next start.
`allowAllUnixSockets` is pinned by the placement's settings file and still
wins; `sandbox.seccompConfig` is not pinned. Whether Claude Code reloads
user settings during a session is not verified.

**Rejected alternatives:**
- Claude Code's `allowAllUnixSockets`: it turns the whole seccomp filter
  off (the entry under See).
- A preflight that looks for the helper file beside the binary and starts
  it around a socket attempt, as the nested user namespace is started: the
  helper is built into the binary, so a file lookup finds nothing on any
  host and would have refused every Claude Code placement. No command of
  Claude Code starts the step alone.
- The headless probe before every start: a prompt on the login per start,
  and a start would wait for a model call.
- Reading each session's pane for Claude Code's warning, ending the
  session and holding its binary (built first in this card), dropped for
  good: the warning is debug-only by default, so the check never fired and
  failed open, and in the interactive interface no sandbox-runtime output
  reaches the pane or standard error while it runs, even with `SRT_DEBUG`
  (live, 2026-11-20).
- Checking the values of `Seccomp:` and `Seccomp_filters:`: they describe
  the reading task, not the kernel, and are 0 on a host that supports
  filters.
- Refusing a start whose installed Claude Code is not the version whose
  probe last passed: for now. The runner installs and updates Claude Code
  itself, so every placement would stop after each version pin until
  someone ran `check`; the start warns instead.
- Relying on the placement's pinned `allowAllUnixSockets` alone, without
  refusing user settings that carry socket keys: `allowUnixSockets` and
  `seccompConfig` are not pinned by it, and the merge of the two files is
  Claude Code's, not shown for every key.

## agy and opencode are no boundary between placements of one OS user, and no deny of other scratches is written for agy

**Id:** dcd10585-3918-4bec-ae2e-6a9030597093
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** inferred
**Source:** card tsk-rbys2j9q0m48, filed from the security review of #2032 (items for agy and opencode, with the opencode wording), 2026-11-20; the agy settings the runner writes (`adapters.antigravity_settings`) and the agy settings entry of this file (a read deny seen to hide `.git/maity` in a test, a write deny's reach unknown)
**See:** runner.md#a-sandboxed-claude-code-placement-starts-only-where-the-host-gives-its-seccomp-step-what-it-needs-and-runner-check-probes-that-the-step-applies — c774c132-1f84-4b61-bb01-13a6ee7ca7e3 — as of 2026-11-20
**Revisit when:** agy documents or is shown to apply its deny rules to sandboxed commands at the OS level, writes included; opencode gets an OS sandbox (tsk-nynpvag9zvhh); each placement runs as its own OS user (req-ynkndnybr9z3)

docs/runners.md states that an agy placement's scratch under
`/tmp/maity-scratch-<uid>/` can be read and written by every other agy
placement of the same agents' user on the host, and that opencode, which
has no OS sandbox, reaches everything that user can, other placements'
scratch directories and sockets included. Neither harness is described as
a boundary between placements. The runner writes no deny of the other agy
leaves into agy's settings; nothing in the code changed for either.

**Reason:** every placement of a host runs as one OS user, so the 0700
parent and the random leaf keep out other users only; privacy between
placements can come only from the harness's own sandbox. agy's
`permissions` rules are file-tool rules. One test saw a read deny hide a
directory from agy's sandboxed commands too, but whether agy keeps its
commands out of a denied path in general, writes included, is not shown,
and agy has no documented OS-level path deny for commands. The runner's
`unshare` probe (`AGY_NAMESPACES`) only shows that the namespaces agy needs
can start, not what agy mounts in them. opencode's `external_directory`
binds only its file tools.

**Rejected alternatives:**
- A read and write deny of the other agy leaves (their names are in the
  runner's records) in agy's settings: it would read as a boundary that is
  not shown to hold for commands, and leaves made later would be missing
  from it, as with Claude Code's list.
- Moving agy's scratch back beside the clone, where Claude Code and Codex
  are kept out of it: agy's sandbox cannot write there (the agy scratch
  entry of this file).

## `runner check` starts a nested user namespace inside bubblewrap, and a refusal is an error

**Id:** 0f216e9d-1661-4887-a035-094efa301dfa
**Type:** decision
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** the lead's card tsk-5b5x3k5zvg7x after the Claude Code smoke test on an Ubuntu runner, 2026-11-18; reproduced on that host the same day
**Revisit when:** Claude Code's Linux sandbox stops opening a second user namespace; the runner sets up the host's AppArmor itself (runner init); Ubuntu changes `bwrap-userns-restrict`

On Linux and the local backend only, beside finding bwrap and socat, `check` runs `bwrap … -- unshare
--user --map-root-user true` once as the agents' user and on their PATH, every command by its absolute
path. Only a refused mapping (unshare's write to `/proc/self/uid_map`,
`gid_map` or `setgroups` fails, read under `LC_ALL=C`) is an error. A probe
that times out, does not start or fails otherwise is a warning that
blames nothing, and so is a missing tool. Seatbelt (macOS) is not probed,
and neither is an ssh host yet: there the lock goes undetected.

**Reason:** Ubuntu's AppArmor profile `bwrap-userns-restrict` (seen on 26.04) lets
bubblewrap start and takes every capability from what it starts. Claude
Code's session then runs, and so does `maity`, which runs outside the
sandbox, so the placement looks healthy. But every sandboxed command fails
on the seccomp step's nested user namespace, a subagent's included. On
that host no card work is possible, so a warning would understate it.

**Rejected alternatives:**
- Read `kernel.apparmor_restrict_unprivileged_userns` or look for the
  profile file: what decides is the loaded profile's rules, and hosts
  differ in both. Starting the same nesting is the only answer that does
  not need to know why.
- Start Claude Code itself in the check: it costs a model call and needs
  the login, as with agy's sandbox.
- Every failure of the probe as a refusal: a timeout, a launch error or a
  tool missing on the agents' PATH then claimed that sandboxed commands
  fail and blamed AppArmor on a host without the lock (review of #1949).

## Claude Code's background-shell pressure reaper is disabled per placement

**Id:** b1e8643a-320b-481c-9fea-97303c6d3177
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** confirmed
**Source:** incident card tsk-g28jgwgxab70 on the lab host; the Claude Code changelog entry for 2.1.193 (the reaper and its opt-out variable)
**Revisit when:** Claude Code renames or drops `CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP`, or the interactive placement stops listening by running a background `maity wait`

For every Claude Code placement the runner sets
`CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1` in the start environment, so
Claude Code's background-shell memory-pressure reaper does not kill the
placement's background `maity wait`. It is set on the base environment both
the interactive and the supervised launch inherit.

The variable turns Claude Code's memory-pressure stop off for every idle
background shell of the placement, not only that `maity wait` — the accepted
trade-off of the fix. The runner sets no memory bound of its own:
`backend.local.memory_max` is refused as not enforced yet, and the shipped
service unit sets no `MemoryMax` or ulimit, so under host memory pressure a
placement's background shells are bounded only by the kernel OOM killer and
the operator's own unit or cgroup limits. The reaper only ever stopped idle
background shells, never the Claude Code process, so keeping the placement
reachable is worth more than that stop; the lever against host memory
pressure is the agent count per host. A memory-pressure warning or capacity
guidance in the runner (incident candidate 3) is deferred, tracked with
candidates 2/3 of the incident card.

**Reason:** on the lab host a low-memory event (not a kernel OOM) had Claude
Code's own reaper — automatic memory-pressure reaping of idle background
shell commands, added in Claude Code 2.1.193 — kill the `maity wait` of two
interactive Claude Code placements. The sessions stayed `running` but stopped
listening, and their leases expired. The variable is the documented opt-out.
It is set unconditionally: older Claude Code ignores an unknown environment
variable, so no version gate is needed. It is harmless in a headless
(supervised) placement, where background tasks are already disabled
(`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`) and there is no background shell to
reap, so it is set uniformly for every placement rather than only the
interactive one.

**Rejected alternative:** detect that an interactive session is no longer
listening and restart it (incident candidate 2). Deferred — the runner
already restarts a session that goes quiet, and keeping the `maity wait`
alive is the narrower fix; the detection-and-restart path is tracked as a
separate item of the incident card.

## The runner delivers the Keep the Why skill at the commit the hub names, as a per-session plugin

**Id:** 0e5f69e1-dfac-4cc6-9673-40006c22d697
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-172s8y208whg (and the older tsk-98y28q20nm9c it replaces); the design and the lead's answers to its three questions, 2026-11-20; contract request req-b3q6ttwgrp1v (approved as written, the source-without-commit refusal included); `claude --help` on a runner host, 2026-11-20 (`--plugin-dir`: "Load a plugin from a directory or .zip for this session only"); a Read of `~/.claude/skills/keep-the-why/references/help.md` refused in a placed session the same day; the live check by ops on a Linux x64 runner, 2026-11-20 (Claude Code 2.1.329 with the runner's flags: the plugin's skill loads as `keep-the-why:keep-the-why`, and a hand-installed `keep-the-why` shows beside it and wins a request for the plain name); for the agents'-side copy, card tsk-7casfxb7cn49, its design and the lead's go with its conditions (2026-11-21: the same-uid exposure stated, not solved; no allow widened; the location moved out of `~/.maity-runner` once that turned out to be denied to every sandbox); `cli/src/maity/runner/skills.py`, `skillop.py`, `adapters.py`, `supervisor.py`
**Revisit when:** Claude Code changes how it names a plugin's skill (`<plugin>:<skill>`) or stops loading the user's skills under `--setting-sources user`; Keep the Why publishes a signed or hashed release; Codex changes where or how it loads skills from `CODEX_HOME`; placements get an OS user each (the agents'-side copy is then no longer shared by one uid)
**See:** https://github.com/oliver-zehentleitner/maity — 4859417a-15f0-44c1-821e-cc80f888e34d — as of 2026-11-20

A placed session could not get the skill: its sandbox does not write the
harness's skills directory, and it has no network for `npx`. So the
runner fetches it and hands it to the session read-only:

- The hub names the skill per placement, `keep_the_why: {source,
  commit}` (§15.5). The runner fetches that commit with its own git,
  outside the sandbox, https only, and takes only plain files (no links,
  no submodules; bounded in count and size) into
  `~/.local/share/maity-runner/skills/keep-the-why/<commit>-<source hash>/`
  (one copy per source and commit, so another path at the same commit is
  never handed out for it), with a SHA-256 manifest written last and
  checked at every start, its source and commit included, and the
  manifest's own hash anchored in the runner's state directory
  (`skills.json`), which no session reaches, since a manifest rewritten
  beside its files would pass a check of the copy alone (the security
  leg of the review of #2056; without a record the commit is fetched
  again and compared, and the copy replaced when it differs, 71806341): every
  directory, the manifest and every file checked for its type through no
  link, and the same bounds as at the fetch. Of the runner's environment
  the fetch keeps only the proxy and trust-root variables, never git
  configuration or another `GIT_*` variable, which could change the
  transport (the review of #2056).
- Claude Code loads it with `--plugin-dir`, for that session only. The
  settings add `Read` on the copy, because the skill sends the agent to
  its `references/` and a Read outside the clone and the scratch is
  refused otherwise, even for a skill installed by hand. An `Edit` deny
  and the sandbox's `denyWrite` keep the copy unwritable from the session.
- Every harness gets `MAITY_KTW_SKILL_DIR`. `maity resume` then gives that
  copy as the one way to load the skill, in place of the hub's load and
  install texts (the review of #2056), and for Claude Code the plugin's
  skill name, `keep-the-why:keep-the-why`:
  the session still loads the user's own skills, so a hand-installed
  `keep-the-why` shows beside it, may be another version, and is what a
  request for the plain name gets (the live check), while its references
  stay unreadable to the session.
- A fetch that fails starts the session anyway and reports
  `keep_the_why_unavailable` (§15.7), `sandbox_unavailable` first when
  both hold. The resume packet's install text stays the fallback.

**Reason:** the commit, not the tag, is what makes the copy checkable: git
verifies every object against it, the rule the runner already follows for
tools (take only an exact release it can check). The hub stays the one
source of the version, as it is for the resume packet's install text, and
a per-session plugin path writes nothing into the harness's settings or
skills in the agents' home (in the `single` layout nothing at all; in the
agent_user layout and on ssh hosts only the copy below, which no harness
loads on its own). Starting
without the skill keeps an agent online through a forge outage, and the
report tells the owner.

**Rejected alternatives:**
- A copy bundled with the CLI wheel: offline, but tied to the CLI's
  releases and drifting from the hub's pin (the lead, 2026-11-20; the same
  drift that ruled out vendoring the skill into project repositories).
- The version from the clone's `.keep-the-why` (`context-schema`), as
  tsk-98y28q20nm9c proposed: repository content would choose what the
  runner fetches, and a tag is not content-pinned.
- Writing the skill into the agents' `~/.claude/skills`: it changes the
  agents' home for every session and every project, which a per-session
  `--plugin-dir` avoids.
- Fetching by tag and trusting TLS: a moved tag would change what is
  delivered without anyone choosing it.
- Refusing the start when the fetch fails: an agent offline over a forge
  outage, for a skill whose install text is still in the resume packet.

**Where the agents cannot read the runner's copy** (the agent_user layout,
an ssh host; tsk-7casfxb7cn49): the runner still fetches and checks its
own copy as above, then puts the same files below the agents' user's home,
in `~/.local/share/maity-runner/skills/keep-the-why/<key>/`, the runner's
own default path for that user. It does so through two ops run as that
user (`skillop put|check`: in-process, through sudo as `python -I -m
maity.runner.skillop`, or the host's own `maity runner skillop` over
ssh). `put` takes the runner's
files and manifest on stdin, checks every file against the manifest and
every path against what the runner writes before it writes anything, opens
each directory from the agents' home down without following a link, and
writes into a fresh staging directory that it renames into place.
`check` runs the same check as the runner's own (`skillop.verify`)
and returns the manifest's SHA-256. The copy is handed out only when that
is the hash the runner recorded; a missing or different one is put again
once, and otherwise the session starts without the skill and reports
`keep_the_why_unavailable`, as for a failed fetch. An ssh host whose
`maity` has no skill ops does the same: the skill is no boundary, so the
placement is not refused.

The location is not `~/.maity-runner` (the agents' files), as first
designed: every sandbox is denied that directory (`supervisor._private`),
so a copy there could only be read through an allow re-opened inside the
deny. Below the home, the copy is in no deny list, and the session's
existing rules simply name it: `Read` on it, the `Edit` deny, the
sandbox's `denyWrite` and agy's `write_file` deny. No allow is widened
for that location, with one later exception: agy gets a `read_file` allow
on the copy (2026-11-23, tsk-c16hnxm0vc37), since its sandbox shows only
what a rule mounts and the copy came up empty there (af2e96d9).

**The same-uid exposure, stated and not solved:** the agents'-side copy is
owned by the agents' user, as everything on the agents' side is. A process
of that uid outside any sandbox (an unsandboxed harness, a command the
operator allows to run outside it) could rewrite it. The check at the next
start catches that and puts the copy again; a change during a running
session is not caught. In the `single` layout the runner's copy is owned
by the runner's user, which is the agents' user there too, so this is the
exposure that layout already had, now named. It ends only with an OS user
per placement.

**Rejected alternatives (the agents'-side copy):**
- A copy owned by the runner and readable by the agents' user: the
  runner's home is not traversable in the agent_user layout, a shared
  system directory needs root, and an ssh host has no runner directory.
- Each ssh host fetching for itself: it needs git and the forge from every
  host, and trusts each host's network and git, where the bytes the runner
  already checked are what should run.

**Codex's own skills directory** (the second pull request of
tsk-7casfxb7cn49): at every start of a Codex placement, skillop writes the
skill's own files from the runner's checked copy into
`<codex-home>/skills/keep-the-why/`, reached from the workspaces root as
scratchop reaches the scratch, no link followed. Codex 0.171.0 loads it as
its own skill `keep-the-why` with no setting, the session reads its
`references/`, and it stays read-only (ops' live check, note
nte-nqs227hnpqzz). The home is read-only in the session's profile already,
so no rule changes. Only `skills/keep-the-why/` is the runner's: Codex
writes its own `.system/` skills beside it. The bytes come from the
runner's own copy, not the agents', because on an ssh host the runner
cannot read the agents' side. The op takes the home only as
`<scratch>/codex-home`: a `..` or another last name would pass the check
on its parent and land outside, or elsewhere in, the scratch (the review
of #2093). The staged tree is checked to hold exactly
the document's files before it is renamed into place, as `put` checks
its copy. A copy that cannot be written leaves the session with
`MAITY_KTW_SKILL_DIR` alone, as before, and so does a placement that no
longer names a skill. Either way the copy an earlier launch left in a
reused home is removed (`skillop codexclear`), because Codex would
otherwise still load a skill this launch did not hand it (the review of
#2093). That removal is best effort: if it fails, the earlier copy stays,
one the runner wrote from a checked copy, and it is not worth refusing the
start for.

**`maity-runner check`** lists the runner's own copies with their state
(whole and recorded, unrecorded, or changed), as a warning at worst: a
start fetches again or goes without the skill. It fetches nothing. The
agents'-side copies are not listed: they are checked against the same
records at every start.

**`gc --skills`** removes the copies that no active placement names and no
running session started with (the supervisor keeps the started copy's key
in its record), with their records in `skills.json`, and in the
agent_user layout the same copies below the agents' home (`skillop
remove`). It fails closed: every copy is kept when the keep set cannot be
known, which means a partial hub list, an active placement whose pin
cannot be read, or a running session whose record has no `skill_key`.
Such a session started before this version, or the service stopped
between its start and the next save of the records. A record always
holds the field, null for a session started without the skill (the
review of #2093). The supervisor saves the record before the session
starts, so a service stopped right after a start cannot leave the
previous run's key there for `gc` to trust, and a key that is not a
runner key also keeps everything. The runner's own copies are removed the way the
agents' are. The directory holding them is opened without following a
link, a link or file there is unlinked, never entered, and every level of
a copy has its owner's access restored first. A copy that cannot be
removed is named and the rest still go, and only the ones that went are
dropped from `skills.json`. A copy removed too early is only fetched
again. Copies on ssh hosts are not collected: `gc` is for the local
backend.

**Not built yet:** hiding a hand-installed `~/.claude/skills/keep-the-why`
from placed sessions; `maity-runner check` only warns about one, and ops
removes them on the runner hosts.

## An unrecorded skill copy that differs from a fresh fetch is replaced by it, by two renames; a recorded one never is

**Id:** 71806341-b1e6-40e4-81cc-fddb14002958
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-xn6m7cx4ft16 (found in tsk-p955hzehqdkk) and the lead's order for it: the pins first on the unchanged code, then the fix, an atomic replace with a crash and a Windows fallback, and the lead's question whether a running session can hold an unrecorded copy (answered yes; such a copy is not replaced); the two reviews of PR 2669 and the lead's fix order on them (retain before any rename, the skills directory through a descriptor, adopted sessions with an unknown copy, the commit checked); `cli/runner/src/maity_runner/skills.py` (`ensure`, `_holder`, `_put`, `_swap`, `_kept`, `_anchors_lock`), `supervisor.py` (`_skill`, `Record.skill_known`); tests in `cli/tests/test_skills.py`, `cli/tests/test_supervisor.py`; card tsk-6y750whjf96m (found in #2669: the reads by path, the cross-process race, the win32 typecheck, and the review's notes on orphans, `gc`'s `skill_known` and `_AT`): skills.py (`_opened`, `_locked`, `payload`, `copies`), `operate._skills_running`, `supervisor.orphans_live`, `cli/Makefile` (typecheck), tests in `cli/tests/test_skillop.py` and the above
**See:** runner.md#the-runner-delivers-the-keep-the-why-skill-at-the-commit-the-hub-names-as-a-per-session-plugin — 0e5f69e1-dfac-4cc6-9673-40006c22d697 — as of 2026-12-14
**Revisit when:** a recorded copy may change under the runner for a reason other than tampering (then a recorded copy needs a way to be replaced too); the runner runs on Windows with its own skills directory; `skills_dir` becomes configurable, or two runner versions are meant to run as one user (then `in_use` must span the runners sharing a directory)

A copy whose manifest's hash is not in `skills.json` (a state directory
made anew, the skills directory kept) was kept only when a fresh fetch
gave the same manifest, and refused otherwise. Any change to a hashed
file the runner writes itself, such as `plugin.json`'s description, made
every such copy a `keep_the_why_unavailable` until someone removed it by
hand; `gc --skills` keeps a copy a placement names.

**The rule.** Without a record, the fresh fetch decides: a copy whose
manifest is the fresh one stays in place and is recorded; any other one,
also one that no longer checks out, is replaced by the fresh fetch,
unless a running session started with it (below). A
copy with a record is handed out as it is or refused, never fetched for
or replaced: the record is what says the runner fetched it, and a
recorded copy that changed is tampering to report, not to paper over.
The replace takes nothing on trust from the old copy: what is handed out
is the fresh fetch, checked and recorded as a first fetch is. Whatever is
at the copy's name, an empty directory included, is looked at before any
rename: a recorded one is checked against its record and handed out or
refused at once, with no fetch (a missing manifest included), and an
unrecorded one is kept, refused or swapped aside, never renamed over (a
rename onto an empty directory succeeds on POSIX, so "try the rename
first" would replace an empty copy without a look). The commit is
checked to be 40 hex before anything is made from it.

**The skills directory through a descriptor.** `skills_dir/keep-the-why`
is opened without following a link (`_holder`), as `gc --skills` opens it
(`remove_unused`); a link or anything but a directory there is
Unavailable, on the recorded path and the fetch path alike. Every look,
write, rename and removal in it goes through that descriptor (`dir_fd`,
skillop's `_write_into`, `_verify_staged` and `_remove_tree`), so none
lands anywhere else, as the supervisor's resolution of the copy assumes.
The fetch itself runs in a private temporary directory, and only the
checked files are written into the skills directory. Where the platform
has no descriptor calls (Windows, where the runner's service does not
run; `_AT` is skillop's `supported()` plus `mkdir` and `stat` relative
to a directory), no copy is kept, written or read. The directories above
`keep-the-why` may be links (a linked home), as before. The reads go the
same way (tsk-6y750whjf96m): `verify`, the document `deliver` and a Codex
launch send (`skills.payload`, `skills.recorded_payload`), and the listing
`check` and `gc --skills` take (`copies`) open `keep-the-why` without
following a link (`_opened`)
and the copy relative to it, so a link there makes them Unavailable as it
makes a start, and nothing it points to is read; `check` warns, and `gc`
lists nothing there. A missing `keep-the-why` is still no copy for
`copies`. The document reads only the names its manifest lists that pass
the agents' side's own check of them (`skillop._check_names`, one helper
for `payload` and `_decoded`: below `plugin/`, no empty, `.` or `..`
part, not absolute, no `.git` path, within the file count), checked
before any file is opened, and within the byte bound as a whole. skills.py and skillop.py are in the win32 typecheck; skillop's
POSIX-only calls (`fwalk`, `fchmod`, `getuid`) sit behind a
`sys.platform` check that raises, never reached there.

**The swap.** The fresh copy is staged in a `.fetch-` directory beside
the copy, on its filesystem. The old copy is renamed aside (to
`<staging>-aside`), the staged one renamed into place, and the aside one
removed. There is no single atomic
exchange of two directories in Python's standard library
(`renameat2(RENAME_EXCHANGE)` is Linux only, through ctypes), so two
renames it is. What a failure leaves:
- the first rename fails (on Windows a directory with a file open in it
  cannot be renamed): the old copy is untouched, and the answer is
  Unavailable, the start going on without the skill as before;
- the second fails, or the process is interrupted there: the old copy is
  renamed back, Unavailable for an OSError;
- the process dies between the two: no copy at the key and the old one
  in a `.fetch-` leftover. The next start finds no copy and fetches as
  for a first one, and `gc --skills` removes the leftover as it removes
  any. Dying after the second leaves the new copy in place, which the
  next start keeps as the fresh one.
The aside directory's removal ignores errors, so a copy that cannot be
removed at once stays a leftover for `gc` rather than failing a start
whose copy is already in place.

**Never under a running session.** A session reads its copy by path for as
long as it runs: Claude Code is given `--plugin-dir=<copy>/plugin` at
launch, every harness `MAITY_KTW_SKILL_DIR`, and the skill sends the agent
to its `references/` later. A swap under it would give it the old files
it holds open and the new ones it opens later, a mix, and the old ones it
had not opened are gone once the aside copy is removed. Such a copy can
look unrecorded: `skills.json` that cannot be read counts as empty, and a
second runner whose state names another `skills.json` may share the
skills directory. So `ensure` takes the copies in use (`in_use`), and
the supervisor passes every key its records name (`Record.skill_key`, the
one `gc --skills` keeps by, this placement's earlier start included); a
caller that cannot tell passes none, and then nothing is replaced. A copy
in use that differs is answered Unavailable, as before the replace. Not
the `gc` rule "named by an active placement": the starting placement
names its own copy, and agents of one project share a commit, so that
rule would keep the fix from ever applying. A copy that is only named
has no session reading it. The main case still works: a state directory
made anew has no records either, so nothing holds the copy. A session the
runner adopts there (still running from before, found again by its
backend) has a record whose copy is unknown: `Record.skill_known` is set
only by a start of this runner, so while such a session runs (`running`
or `stopping`) the supervisor passes None and nothing is replaced, as
`gc --skills` keeps every copy while a running session's copy is unknown
(the review of #2669). The replace then waits until those sessions have
been restarted. A `starting` record has no session yet and holds nothing.
A session in its orphan grace (its placement gone, `_orphans`) has lost
its record at once, so while one runs (`orphans_live`, set at each tick)
it is unknown too. `gc --skills` reads `skill_known` the same way: a
running session's null `skill_key` means "started without the skill"
only when its start set `skill_known`; an adopted session's null, or one
from before that field, keeps every copy (tsk-6y750whjf96m).
Sessions the runner cannot see at all (a state directory replaced so that
their backend is lost too) are not covered; that is the residual risk.

**Concurrency.** Start tasks run in threads of one runner. The install,
the swap and the record run under the module's lock (made reentrant,
since the record takes it too), and the record is read again under it:
the second of two starts finds the first one's fresh copy in place and
keeps it, so one start swaps. Two runner processes can share one skills
directory: `skills_dir` is not configurable, it is the user's
`~/.local/share/maity-runner/skills`, while `state_dir` is, so two
configurations run as one user (two hubs, `--config`) share it with two
`skills.json`. So the same section also holds an exclusive `flock` on
the open `keep-the-why` directory itself (`_locked`, tsk-6y750whjf96m):
the look at the name and the rename onto it are one step for both
processes, and a copy the other one put in between is looked at (kept,
refused or swapped as above), never renamed over. `gc --skills`
(`remove_unused`) lists and removes under the same lock, so a `.fetch-`
or aside directory of a start in mid-swap is not removed under it; it
also forgets the records of the copies it removed (`forget`) before it
lets the lock go, so a start that puts and records one of them again
right after keeps its record (forgetting after the lock would drop it,
and the copy would then not be delivered). The
directory, not a
lock file: nothing new appears beside the copies, and `gc` and `check`
see the same entries. Only the fetch runs outside it, so it is held for
file operations alone. Without the lock the worst case was small: a
POSIX rename of a directory onto a non-empty one fails (ENOTEMPTY or
EEXIST), so the start went without the skill once; only an empty
directory could be replaced. That is also what a filesystem without
`flock` (ENOLCK) gets: the lock is skipped there, never a failed start.
Windows needs none, since no copy is written there (`_AT`). Not solved
by the lock: the other runner's running sessions are not in this one's
`in_use`, so where two runner versions fetch different manifests for
one commit (a changed `plugin.json`), each replaces the other's
unrecorded copy at its next start; one version per user is the
assumption.

**Rejected alternatives:**
- Removing the old copy, then renaming the new one in: a crash between
  the two leaves nothing, and a running session's later reads find no
  files.
- Replacing a recorded copy that differs as well: it would hide a copy
  rewritten beside the runner's state, which the record exists to catch
  (the security leg of the review of #2056).
- Having `gc --skills` remove an unrecorded copy a placement names: the
  start that needs it would still fail until gc ran, by hand.
- Staging in a temporary directory made by path inside the skills
  directory, as before the review of #2669: that path, and its removal,
  follow a link at `keep-the-why`.

## The start prompt names the Keep the Why confirmation; the runner never confirms for the agent

**Id:** f96ecd42-6c71-49b3-a133-9f7ec46d6dc9
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-7k4hr0dqep8b (the owner's report of 2026-11-19 and its three options) and its design note of 2026-11-29; `docs/api.md` §6.23 (what a confirmation means); `cli/src/maity/runner/adapters.py` (`START_PROMPT`)
**Revisit when:** the hub carries a fixed owner instruction for Keep the Why with the join, as it does for subagents (then the start prompt's sentence may repeat it, or go); or §6.23 lets someone other than the instance confirm
**See:** https://github.com/oliver-zehentleitner/maity — 918db873-56e9-4764-a547-e8d444dc50fd — as of 2026-11-29

A fresh agent did not confirm Keep the Why before its deadline: the
request reached it only in `maity resume`'s output, which it rightly read
as tool output, so it asked its owner, and the owner got a missed-deadline
request. The runner's start prompt, which a harness takes as its user's
first message, now names the step: when the packet's Keep the Why block
asks for the confirmation, invoke the skill as the block says, then run
`maity ack keep-the-why` without asking first. The sentence names that one
command literally; it does not tell the agent to do what `maity` prints.
The prompt after a restart for silence does not repeat it.

**Reason:** the instruction has to come from the side the agent trusts as
its owner's, the same finding that put the subagent instruction into the
join line (`context/trust.md`, 918db873). For a placement, that side is
the start prompt; it is in the CLI alone and needs no contract change.

**Rejected alternatives:**
- The runner runs `maity ack keep-the-why` before the session starts: §6.23
  makes the confirmation mean that the agent has loaded the skill, which
  the runner's delivery does not show. It would also need §6.23 to let
  another caller confirm.
- A hub text in the packet saying "do what this block says": it stays
  tool output, the very channel the agent was right not to obey, and it
  would teach agents to follow `maity`'s output.
- A fixed owner instruction stored with the join and printed as the
  owner's words, as for subagents: it also reaches agents joined by hand,
  but needs the contract (§3.1, §3.2, §5.2, §6.23), the hub's words and
  the dashboard's copy; left to a card of its own. Until then
  `docs/getting-started.md` gives the human the sentence to say with the
  join line.

## A placement without room under its scratch gets a short TMPDIR of its own in `/tmp`

**Id:** 893d9dfd-6d56-4a8f-b46a-5f43c9e26737
**Type:** decision
**Status:** superseded
**Superseded by:** 3c02dc4f-3189-4926-b52a-d3a2571e16a5
**Evidence:** inferred
**Source:** card tsk-0zb9mgzmbwn4, 2026-11-20 (the lead's go for this shape, with a live check before the merge); the ops live check on a runner host, 2026-11-20, with Claude Code 2.1.329 and Codex 0.171.0; card tsk-k7svzz2p4v7y, 2026-11-21 (the lead's go for Claude Code's CLAUDE_CODE_TMPDIR, no TMPDIR, no allow change); the ops live probes P1 to P3 on a runner host with Claude Code 2.1.329, 2026-11-21 (two test placements, main's own `adapters.launch`); Claude Code's documentation of CLAUDE_CODE_TMPDIR (code.claude.com/docs/en/env-vars.md); `cli/src/maity/runner/supervisor.py` (`_tmpdir`, `_remove_tmpdir`, `_remove_stale`), `workspace.py` (`OWN_TMPDIR_HARNESSES`), `adapters.py` (`session_tmpdir`, `own_tmp_env`, `own_tmp_leaf`). The live results are confirmed; the shape and the rejected alternatives are the author's and the lead's
**See:** runner.md#agys-scratch-lives-under-the-hosts-shared-temp-directory-not-beside-the-clone — 8ec06e26-42b6-47b7-9f23-2bad37da3dfa — as of 2026-11-20
**See:** runner.md#a-placements-scratch-lives-beside-its-clone-one-per-placement-and-is-never-kept — 03fee927-492a-4983-a4cc-738d192e26f0 — as of 2026-11-20
**Revisit when:** the runner pins a new Claude Code version (check again whether its sandbox lets a placement write a leaf re-opened inside a denied parent, where its sandbox socket goes, and what `$TMPDIR` its sandboxed commands get); Claude Code gives sandboxed commands a temp directory per session; the probe whether the parent's `denyWrite` is needed at all (tsk-k7svzz2p4v7y, P4) answers; placements get an OS user each

Where a Codex placement's scratch leaves no room for a Unix socket under its
`tmp`, as under the default `~/maity-workspaces`, the runner makes `tmp` in
a fresh 0700 leaf with a random name under the per-user
`/tmp/maity-scratch-<uid>` parent, the one agy's scratch uses, and sets it
as the session's TMPDIR. Codex's profile already hides that parent (`none`)
and opens this one leaf again (`write`) for the placement alone; a sibling
leaf stays hidden. The leaf is recorded like agy's (the scratch names file),
made fresh at every start, and removed when the placement closes. A leaf
that a restart fails to remove, agy's included, is kept on record
(`tmp_scratch_stale.json`) and tried again at every start and at the close,
so a failed removal orphans nothing (review A1769). If another user on the
host has made `/tmp/maity-scratch-<uid>` first, the runner refuses it and
makes no leaf, and the session starts without a TMPDIR, as before (security
review A1770). Where the scratch's own `tmp` fits, it stays the TMPDIR.
Where the leaf would not fit either (macOS with a uid longer than four
digits), and on an ssh host, the session gets no TMPDIR, as before.

A Claude Code placement gets the same leaf, but only as its
`CLAUDE_CODE_TMPDIR` (tsk-k7svzz2p4v7y). It gets no TMPDIR, and its settings
open nothing for the leaf. Claude Code writes the leaf itself, from outside
its sandbox: its own temporary files (`<leaf>/tmp/claude-<uid>/`: the project
directory, edit diffs, plugin staging) and its sandbox socket
(`<leaf>/tmp/cc-socks/<pid>.sock`). They no longer sit in the
`/tmp/claude-<uid>` directory every Claude Code session of the user shares,
and they go with the placement.

What the placement's own sandbox sees of its leaf (ops, Claude Code 2.1.329,
2026-11-21, note nte-b77aew1t6jbn on tsk-k7svzz2p4v7y):
- Claude Code itself opens its own `claude-<uid>/` there to its sandbox, so
  under the parent's read and write deny it is visible and readable to the
  placement's own commands, though not writable.
- `cc-socks/` stays hidden.
- Another placement's leaf does not exist in the sandbox.

The 0700 mode and the random name are no boundary against an unsandboxed
process of the same OS user, which reaches the leaf as it reaches every file
of that user (review A1855). The commands its sandbox
runs keep the `$TMPDIR` Claude Code hands them: with no TMPDIR set, that is
`/tmp/claude-<uid>`, still that shared directory, writable from every such
sandbox (security's card tsk-z5c3798r1ces).

The live checks showed why it is only `CLAUDE_CODE_TMPDIR`.
- 2026-11-20: in Claude Code 2.1.329 an `allowWrite` and `allowRead` on the
  leaf beat the parent's `denyRead`, so the leaf is visible and its siblings
  stay hidden, but not the parent's `denyWrite`. The leaf is mounted
  read-only, so `echo x > "$TMPDIR/a"` and `mktemp` failed with "Read-only
  file system", and so did Claude Code's own cwd file. Codex 0.171.0 wrote
  the leaf, sealed the siblings, and refused listing the parent. 2026-11-21
  repeated it on the same version, with the same result.
- 2026-11-21: with `CLAUDE_CODE_TMPDIR` set and no TMPDIR, Claude Code's own
  files and its `cc-socks` socket went under `CLAUDE_CODE_TMPDIR`, and the
  sandbox started and ran commands. Its HTTP and mux bridge sockets
  (`claude-http-<16 hex>.sock`, `srt-mux-<pid>-0.sock`) go under TMPDIR,
  else `/tmp`. Its sandboxed commands got `$TMPDIR` = `$TMPDIR/claude-<uid>`,
  or `/tmp/claude-<uid>` with TMPDIR unset, whatever `CLAUDE_CODE_TMPDIR`
  was. Two test placements got the same directory there and could list it
  and write in it.

**Reason:** without a TMPDIR the temporary files of the session's tools went
to the shared `/tmp`. Every placement of the same OS user could see them,
possibly another owner's. Before the socket rule (#2014) they stayed in the
scratch. A leaf under the parent that the sandbox already hides gives the
same separation as the scratch, with a path short enough for the socket, and
reuses the make, record and removal code agy's scratch already has.

**Rejected alternatives:**
- Dropping the parent from Claude Code's `denyWrite`, so that its leaf is
  writable: under one OS user a sibling leaf's 0700 separates nothing, so
  every Claude Code placement could write the others' TMPDIR. The sandbox is
  never given a wider allow (the parent, or `/tmp`) to make a leaf work (the
  lead's call with security review A1770).
- `CLAUDE_CODE_TMPDIR` in the scratch, independent of the socket rule: the
  scratch is writable from the session's own sandbox, so its sandboxed
  commands could change Claude Code's own temporary files and its socket
  directory. Its `cc-socks` socket also fits there only for a short enough
  home. The leaf fits when the runner can allocate it, and the sandbox cannot
  write it: it sees Claude Code's own `claude-<uid>/` there read-only and does
  not see `cc-socks/`. So the leaf keeps both out of the sandbox's write reach
  (reviews A1856, A1874).
- TMPDIR set to the long scratch `tmp`, now that `CLAUDE_CODE_TMPDIR` takes
  the `cc-socks` socket: Claude Code's HTTP and mux bridge sockets still go
  under TMPDIR, about 33 bytes past a path of about 83, over the 107 a
  socket path holds.
- A separate per-user parent that no sandbox hides, with random leaves:
  same-user sandboxed placements could list it and reach each other's
  temporary files, which is weaker than the scratch.

## A Claude Code or Codex placement without room under its scratch gets a private TMPDIR in a leaf under the read-denied `/tmp` parent

**Id:** 3c02dc4f-3189-4926-b52a-d3a2571e16a5
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-0zb9mgzmbwn4, 2026-11-20; card tsk-k7svzz2p4v7y, 2026-11-21 (the lead's go for this step under three gates: security's agreement with the P4 reading on tsk-z5c3798r1ces, a security leg, and an ops live check on the PR's own head); the ops live probes on a runner host with Claude Code 2.1.329 and two test placements, P1 to P3 and P4, 2026-11-21; the ops live check of 2026-11-20 with Codex 0.171.0; Claude Code's documentation of CLAUDE_CODE_TMPDIR (code.claude.com/docs/en/env-vars.md); `cli/src/maity/runner/supervisor.py` (`_tmpdir`, `_remove_tmpdir`, `_remove_stale`), `workspace.py` (`OWN_TMPDIR_HARNESSES`), `adapters.py` (`session_tmpdir`, `own_tmpdir_in_use`, `own_tmp_env`, `own_tmp_leaf`, `private_tmpdir_refusal`, `claude_settings`); the security assessment on tsk-z5c3798r1ces (purple team, 2026-11-21: a private TMPDIR for every Claude Code placement, fail closed, Codex and agy unchanged); the lead's call for a strict refusal on ssh targets too, 2026-11-21. The probe results are ops' and confirmed; this exact shape (only the leaf's `tmp` opened, the leaf itself as CLAUDE_CODE_TMPDIR) was checked live by ops on the PR's own head (steps 1 to 4, note nte-8md57zfz9zkq) and in ops' harness check on tsk-z5c3798r1ces (notes nte-ttq065nga34x, nte-xcdad6f8pecy); the shape is the author's and the lead's
**See:** runner.md#a-placement-without-room-under-its-scratch-gets-a-short-tmpdir-of-its-own-in-tmp — 893d9dfd-6d56-4a8f-b46a-5f43c9e26737 — as of 2026-11-21
**See:** runner.md#agys-scratch-lives-under-the-hosts-shared-temp-directory-not-beside-the-clone — 8ec06e26-42b6-47b7-9f23-2bad37da3dfa — as of 2026-11-21
**Revisit when:** the runner pins a new Claude Code version (check again that its sandbox writes the re-opened `tmp`, that a sibling leaf does not exist in it, where its sockets go, what `$TMPDIR` its sandboxed commands get, and that the harness reads or runs nothing a sandboxed command planted in `claude-<uid>/`); placements get Claude Code plugins (repeat that last check with them); Claude Code changes how a read deny is mounted (an empty mount over the parent) or gives sandboxed commands a temp directory per session; placements get an OS user each

Where a Codex or Claude Code placement's scratch leaves no room for a Unix
socket under its `tmp`, as under the default `~/maity-workspaces`, the
runner makes a fresh 0700 leaf with a random name, with a fresh `tmp` in
it, under the per-user `/tmp/maity-scratch-<uid>` parent agy's scratch
uses. The leaf's `tmp` is the session's TMPDIR. The leaf is recorded like
agy's, made fresh at every start, removed when the placement closes, and
retried at every start and at the close when a removal fails (review
A1769). The rest is as before. If another user has made the parent first,
no leaf is made. Where the scratch's `tmp` fits, it stays the TMPDIR. Where
the leaf would not fit (macOS with a uid longer than four digits), and on an
ssh host, the session gets no TMPDIR.

Each sandbox re-opens the leaf for its own placement alone:
- Codex's profile keeps the parent `none` and opens the whole leaf
  (`write`).
- Claude Code's settings deny the parent for reading only, and open the
  leaf's `tmp` (`allowRead`, `allowWrite`). Claude Code then hands its
  sandboxed commands `$TMPDIR` = `<leaf>/tmp/claude-<uid>`, private to the
  placement.
- Claude Code's own temporary files (`claude-<uid>/`: the project directory,
  task outputs, working-directory files, edit diffs, plugin staging) and its
  sandbox socket (`cc-socks/`) go in the leaf itself, as its
  `CLAUDE_CODE_TMPDIR`, beside the re-opened `tmp`. They go with the leaf.
  Claude Code itself opens `claude-<uid>/` to the placement's sandbox,
  though it is in none of the runner's allows. That directory is writable,
  `tasks/` and `plugin-tool-staging/` in it are read-only, and
  `bash-edit-diff/` is a mount private to the sandbox. Only `cc-socks/` stays
  hidden. That was found in the ops live check on #2084's head and ops'
  harness check on tsk-z5c3798r1ces (Claude Code 2.1.329, 2026-11-21, note
  nte-8md57zfz9zkq). It stays within the placement: the other placement could
  not reach it. It is what already holds wherever the scratch's own `tmp` is
  the TMPDIR. The lead accepted it (2026-11-21).
- The unsandboxed harness reads or runs nothing a sandboxed command planted
  in `claude-<uid>/`: under strace it only opened those directories with
  `O_PATH` to mount them for the next sandbox (ops' harness check, notes
  nte-ttq065nga34x and nte-xcdad6f8pecy; security's condition for #2084). Two limits: the check ran with no plugins configured,
  and only on Claude Code 2.1.329. Check again once placements get plugins,
  or when the pinned Claude Code version moves.
- Its HTTP and mux bridge sockets go under TMPDIR, `<leaf>/tmp`, and fit.

This holds for a placement started with this configuration. A session the
runner adopts across an upgrade, and a supervised loop that keeps running,
keeps the environment it was started with: the guard and the settings apply
only when the supervisor starts a session (review A1869). So a Claude Code
placement started before this change keeps the shared `/tmp/claude-<uid>`
until the placement itself is restarted. Restarting the runner service does
not do it, and the upgrade note and the operator guide say so.

A sandboxed Claude Code placement that gets no TMPDIR of its own fails closed.
That happens where the scratch's `tmp` does not fit and no leaf can be made:
the parent is held by another user, the leaf would not fit, or it is an ssh
target, where the runner makes no leaf. The runner then refuses the start
(`harness_refused` with no detail, as `harness_refused`'s details are a
closed contract list; the cause and the remedy, a short `workspaces` root,
in its log; `adapters.private_tmpdir_refusal`). An unsandboxed Claude Code
placement is not refused, since its commands already reach every file of the
OS user. Codex still starts without a TMPDIR there, as before. On ssh targets
this refuses what started before. No placement on the project's runners ran
on one when it was decided (the lead, 2026-11-21), and a leaf on ssh hosts
is a card of its own.

**Reason:** without this, the commands of every Claude Code session of one OS
user got the same `/tmp/claude-<uid>` as `$TMPDIR`, writable from each
sandbox, so one placement's temporary files were in another's reach
(security's card tsk-z5c3798r1ces). The probes found what separates the
leaves:
- P3: with the parent denied for writing as well as reading, Claude Code
  2.1.329 mounts the re-opened `tmp` read-only ("Read-only file system").
- P4: with the parent denied for reading only, the own `tmp` is writable
  (`touch` and `mktemp`, seen from outside). Another placement's leaf does
  not exist in the sandbox: touch, ls and mkdir give "No such file or
  directory". `/tmp` itself stays read-only. A mkdir in the parent succeeds
  but lands in the empty mount the read deny puts there, which no one
  outside or in another placement sees, and which is gone afterwards.
- So it is the read deny's empty mount, not the write deny, that keeps the
  leaves apart. Dropping the write deny opens nothing to another placement.

This supersedes 893d9dfd. That entry rejected dropping the parent's write
deny on the assumption that a sibling leaf would then be writable. P4 shows
it is not.

**Rejected alternatives:**
- The parent left in Claude Code's `denyWrite`, with only
  `CLAUDE_CODE_TMPDIR` in the leaf (tsk-k7svzz2p4v7y's step 1): Claude Code's
  own files leave the shared directory, but its commands keep the shared
  `/tmp/claude-<uid>`.
- Claude Code's whole leaf opened, as Codex's: its socket directory would be
  writable from its sandbox too, which Claude Code itself keeps hidden.
- A write deny on `<leaf>/claude-<uid>`, to keep Claude Code's own files from
  its sandbox: its sandboxed commands write there by design (in P3, with that
  area read-only, Claude Code's own cwd file failed), so it would break
  Claude Code. Not probed further.
- `CLAUDE_CODE_TMPDIR` or TMPDIR in the long scratch: the bridge sockets under
  TMPDIR do not fit (about 33 bytes past a path of about 83, over 107).
- Dropping the parent from Codex's `none` too: Codex's profile already
  re-opens the leaf under it, so there is nothing to gain.
- A sandboxed Claude Code placement with no TMPDIR of its own started anyway,
  with the shared `/tmp/claude-<uid>`: security asked for a private TMPDIR for
  every placement and no silent fall-back to the shared directory.
- ssh targets exempt from that refusal: the lead chose strict, since no
  current placement runs on one.

## `maity runner` is taken only as the first argument

**Id:** 3e25f276-cde1-47cc-bcdc-05812f499803
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-2cprkm334fqf, 2026-11-20; `cli/src/maity/cli.py` (`_main`). The shape and the rejected alternative are the author's and the lead's, not yet reviewed
**See:** runner.md — 63492c65-e6bf-4fd8-9a73-5a599f11707e — as of 2026-11-20
**Revisit when:** `maity` gains another command group that only the runner or its operator may run; the CLI parses its arguments with something other than argparse

`maity` refuses the `runner` command group unless `runner` is its first
argument. Anything before it, such as a global option (`--for`, also
abbreviated) or `--`, is a usage error (exit 2) before anything runs. Every
other command keeps its global options.

**Reason:** the runner's commands are for the runner and its operator. The
harness rules that keep them away from placed agents look for `runner` right
after `maity`, but argparse also takes the group after `--` or a global
option. One check where the CLI reads its arguments makes the rules' shape
the CLI's own, on every harness at once.

The check runs right after argparse has parsed the arguments, on what it
took as the command. Some Python versions refuse a `--` before the command
themselves ("invalid choice"), and every version refuses `-- --`. Either way
it is a usage error (exit 2) and nothing runs, so the tests of these
spellings accept argparse's refusal, but only for words with a `--` before
`runner`.

**Rejected alternatives:**
- Widening each harness's rules to every spelling argparse accepts. They
  differ by harness, argparse also accepts abbreviated options, and a missed
  spelling would leave a gap that the CLI's check closes for all of them.
- A check on the raw words before parsing ("`runner` among the words, but
  not first"). It would refuse legitimate commands: `placement start
  --runner <name>` with a runner named `runner`, and any message text with
  the word. A raw check that avoids that would have to re-implement
  argparse's reading of global options, abbreviations and `--`, which is
  more fragile than taking argparse's own result.

## A placed Claude Code session makes no git worktree in its clone

**Id:** 6e3b9c41-27d8-4f5a-b0c3-9a1d47e82f65
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-d5e4d9s95ytj, 2026-11-21: two incidents on 2026-11-20, in which a Claude Code subagent in a placed session made an isolated git worktree under the clone's `.claude/worktrees/`, after which maity refused git in the clone ("Worktrees are not supported…"), `maity report` and `maity gh pr create` failed, and the session's sandbox refused to remove the worktree; Claude Code's documentation (permissions: a bare tool name in a deny rule removes the tool from the model's context; hooks, `WorktreeCreate`: the hook replaces Claude Code's own git worktree creation for `--worktree`, `EnterWorktree`, subagents with `isolation: "worktree"`, workflow agents and background sessions, and "if the hook fails or produces no path, worktree creation fails with an error"); `cli/src/maity/runner/adapters.py` (`claude_settings`). The plan is the lead's; the settings were not yet run on the hosted Claude Code version; the 2.1.50 floor for the `WorktreeCreate` event: Claude Code's v2.1.50 release notes, as cited in review A1808 (round 2 of #2075), not verified against a live binary
**See:** runner.md — a01035af-a4c1-4ab7-83a7-91670439fa50 — as of 2026-11-21
**Verification:** uncorroborated
**Revisit when:** the `Agent(isolation:worktree)` parameter deny rule is verified on the hosted Claude Code version (it would take the worktree option from subagents before they try); the hook is seen working on the hosted version, or Claude Code documents from which version it has the `WorktreeCreate` event; Claude Code renames `EnterWorktree` or the `WorktreeCreate` hook, or changes what a failing hook does; the clone check starts tolerating a worktree

The settings file the runner writes for every Claude Code placement,
sandboxed or not, headless or interactive, keeps the session from making a
git worktree in its clone:

- `EnterWorktree` as a bare name in `permissions.deny`, so the model is
  not offered the tool.
- `git worktree` and `git worktree *` denied for the shell (for opencode
  too), over a repository grant that allows them: a registration outside
  `.claude/worktrees/` is one the start's prune does not clear. Not
  `git * worktree *` (review A1807): it also denied ordinary commands that
  only mention the word, `git log --grep worktree` or a commit message.
  Known gap: the deny does not match a global option before the
  subcommand (`git -C <dir> worktree …`); Claude Code still refuses such a
  line because no allow rule matches it (`dontAsk`), and opencode because
  its bash map's default is deny, unless a repository grant allows it. The
  deny is a guard against accidents; the start prune and check's warning
  cover a leftover.
- A `WorktreeCreate` hook, a plain shell line that prints a short reason
  to stderr, no path to stdout, and exits 2. Claude Code then fails every
  worktree it would make, a subagent's `isolation: worktree` included.
  Written only when the start's probed version is 2.1.50 or later.
- `disableAllHooks: false` whenever the file carries a hook, not only
  under the sandbox, so a `true` in the agents' user settings does not
  switch the hook off. In an unsandboxed placement it also turns that
  user's own hooks on.

`maity-runner check` reports this configuration for each Claude Code
target, not a live test. It warns about a clone the runner recorded there
that already holds a worktree, and tells a registration the start clears
from one a person must remove, and both from a bare directory, which does
not stop maity's git; it removes nothing. The clone check's refusal names
stopping and starting the placement as the way out, which runs the
existing prune.

**Version floor (round 2 of the review):** Claude Code's documentation
names no version for the `WorktreeCreate` event. The floor 2.1.50 rests
on Claude Code's v2.1.50 release notes, as cited in review A1808; it was
not verified against a live binary. For an older or
unknown version the runner writes no hook (the lead's ruling, no fallback),
and `check` warns that only the denies apply. The denies go in every file:
a deny of a name the binary does not know is taken as harmless. The hook's
effect rests on the documentation and was not confirmed on the hosted
version. Settings that switch hooks off (a managed `disableAllHooks: true`
or `allowManagedHooksOnly`, or the agents' user's `allowManagedHooksOnly`)
leave only the denies, sandboxed or not; `check` warns there too. These
are guards against an agent's mistakes, not a boundary.

**Reason:** while a worktree is in the clone maity runs no git there, so a
running session cannot report or open its pull request, and it cannot
remove the worktree itself. The existing prune clears it only at the next
start. Not making the worktree at all keeps the session working. The bare
deny means the model never tries; the hook is the backstop for every other
way Claude Code makes one, and its failure is documented to fail the
creation.

**Deferred:** an `Agent(isolation:worktree)` deny rule, which would take
the worktree option from subagents and leave subagents themselves
available. Nobody could check the parameter rule on the hosted Claude Code
version, and a binary that cannot read a rule may drop the whole settings
file, the grant included (as with `attribution` before 2.1.281). The
failing hook already makes such a subagent's worktree fail, so the rule is
left out until it is verified.

**Rejected alternatives:**
- A prune at session close. A placed session does not close by itself:
  it waits for events, so the session stays blocked until then, and the
  prune would have to judge a dirty worktree from a clean one.
- The hook alone. The documentation does not say that the hook's message
  reaches the model; without the bare deny the model would keep trying
  `EnterWorktree`, while with it the tool is not offered at all.
- The existing start prune alone. It helps only after a restart; the
  session that made the worktree stays blocked until someone restarts it.

## A quiet placement is diagnosed by the runner, on facts the hub supplies, and the runner reacts by cause

**Id:** e6a12eff-5d04-476e-8239-22970a139c7b
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-twmms66p1ww4, 2026-11-20: the owner's direction (chat seq 179583, "look at the cause first"), the plan the lead approved with its rulings of the same day, the owner's decision on foreign agents (req-1kk6pwdxdmg6) and on the runner's log lines (note on the card, 20:42Z); contract in docs/api.md §15.7, §15.8, §15.14 ("The runner's watch"); the hub's part built in card tsk-n50ez67he2pz (2026-11-21), the runner's in card tsk-bzmd0avm4yhb (2026-11-21)
**See:** runner.md — 3f9c2b71-8d4e-4a6f-b1c7-5e20d9a8f463 — as of 2026-11-21
**Revisit when:** the hub builds §15.14's `health` (the grace becomes `hang_after_minutes`) or flapping; the hub gains an actor with a restart right that could resume a session; a recurring `unknown` cause asks for a class of its own

The hub tells the runner, on each placement it reads, what it knows of the
agent behind it: `session` with `started_at`, `not_listening_since`,
`paused` and `dormant`. The runner decides. Past its grace for not
listening, or without a join after a start, it gathers what it sees (the
process, the exit code, what runs below the harness, fixed pane
signatures, the login probe, a refused pickup's code), names one cause,
reports it as `finding` with its own recent log lines (read only by the
runner's owner, the agent's owner and the project's members with trust
`owner` or `admin`, the arbiter's answer to req-jcq33fsvc72a), and reacts by that
cause: one restart that resumes the session, a nudge, a wait for the
limit's reset, or `failed` at once for a login or a refused pickup. A
second failure within its window, counted only for the causes it restarts
for, holds the placement as `failed`/`hung`, which opens the owner's
outage request, so it never loops. Paused and dormant agents are left
alone. For a foreign placement (`session: null`) the runner acts only on
what it sees itself.

Round 2 of the review (PR #2059) added four rules:
- a session with a client attached (tmux's `session_attached`, unknown
  counted as attached) is never ended by the watch; the finding is
  reported instead;
- a pane match alone decides neither `login_invalid` (it needs the login
  probe, and a harness without one never gets it) nor `usage_limit` (it
  needs the harness's limit exit);
- `finding.log` holds only text the runner wrote, with values from the
  agents' side as placeholders, and only lines that start with the
  placement's id;
- an own-check end after a watch nudge counts toward `crash_cap`, not
  `auto_restarts`, so one end is counted once, under the rule that made it.

The reason for the pane rule: text in a pane is the session's to write,
so it may say anything. The causes that stop an agent for a person
(`auth`) or pause it (`rate_limited`) therefore rest on a signal from
outside the pane.

Narrowed by the maintainer on 2026-12-05 (request req-s6jnd25wmzw5,
`docs/api.md` §15.7.1, not built yet; the root's `context/trust.md`,
entry b7b9fefe-5525-4783-818d-e5c937918c03): an interactive session open
at its limit is `usage_limit_open` and reported `rate_limited` when the
pane's `usage_limit` match, the hub's `not_listening` and an idle
harness hold together; the session is kept and nudged once after the
reset, and a reset time read from the pane holds for at most 24 hours.
The pane match alone still decides nothing; every other cause keeps the
rule above. The match is a verified whole-line signature on the visible
screen, never scrollback; after the wake-up's nudge only a limit line
the harness wrote anew counts as a renewed limit, so a screen with the
old line still on it, changed elsewhere or not, still reaches the own
check's end. That check after the nudge (two signs and a screen changed
since the nudge, without the hub's suppressed `not_listening`) was
adopted by the maintainer on 2026-12-09 (request req-tq7xacrb96z7).

2026-11-21, the hub's part (tsk-n50ez67he2pz): the hub computes `session`
on each placement the runner reads, in a fixed number of statements per
page, and takes `finding` with its closed lists and the log's bounds. The
log lines are shown in `reported` to their three readers only; the
`placement_reported` event keeps the finding without them, and the history
holds no lines yet, since keeping them beside the event's row needs a
column of its own (a migration the plan left out). The runner's side
followed in tsk-bzmd0avm4yhb; the decisions it took beyond the contract are
entry 3f9c2b71-8d4e-4a6f-b1c7-5e20d9a8f463.
The hub checks `finding` by hand (`placements.check_finding`), not with a
pydantic model. The contract names the answers (`unknown`, `required`,
`duplicate`, `too_many`, `format`, `empty`, `too_long`, `too_large`), and
pydantic's own types (`literal_error`, `missing`, `too_long` for a list) would
answer otherwise. An unknown key keeps pydantic's `extra_forbidden`, as for
any body. A finding's times must have the wire form of §1.1 (`Z`, whole
seconds) before they are parsed, because the parse alone also takes an epoch or
an offset (review A1836 of #2079). `session` is built for the whole page from
six reads with `IN` (`placements.runner_sessions`): a row read per placement
would make the runner's read grow with its placements on every wake. The
supervised exclusion is decided per credential, as §5.3 does: a supervised
session is left out while any active placement names its credential, so a
closed placement whose credential was carried over reads it as the active one
does.

**Reason:** only the runner sees the process, its exit code and the pane,
and it already owns restart, backoff and the caps; its own restarts keep
the generation and resume the session, and need no right. The hub alone
knows the §5.3 episode and whether a session started, which the runner
cannot see: a deaf `maity wait` looks like waiting from the process tree.
So the facts go to where the decision is, on the read the runner already
makes, with no new event and no new right.

**Rejected alternatives:**
- The hub restarts the placement itself by raising `generation`: a new
  generation starts a fresh session, the hub would need an actor with a
  restart right, and it would restart blindly, without the cause, which the
  owner ruled out (a restart does nothing for a failed login).
- Send `member_not_listening` to the runner as an event: the runner
  re-reads its placements on every wake and on its own interval anyway, so
  a field on that read carries the same fact and survives a lost event.
- Keep the finding in `reported.detail` alone: one closed code, no signals
  to learn from. A health view of its own: not built.
- Restart for not listening on a fresh session: the agent's context is the
  work; a fresh start stays a person's reset.

## The runner's watch: what the runner decided where the contract left it the choice

**Id:** 3f9c2b71-8d4e-4a6f-b1c7-5e20d9a8f463
**Type:** decision
**Status:** needs-review
**Evidence:** inferred
**Source:** card tsk-bzmd0avm4yhb, 2026-11-21: the contract in docs/api.md §15.7, §15.8 and §15.14 as merged in #2059; the lead's go on the plan with its rulings (seq 188562); security review A1838 (note nte-46y7xkgz9njk) for the scrub; `cli/src/maity/runner/watch.py`, `supervisor.py` (`_watch`, `_react`, `_pickup_finding`), `keeper.py` (`login_state`). Tested with fakes for tmux, the clock and the hub, not yet on a live runner
**See:** runner.md — e6a12eff-5d04-476e-8239-22970a139c7b — as of 2026-11-21
**Revisit when:** the hub carries `health.settings` (the grace becomes `hang_after_minutes`); an interactive harness's limit exit is recognised; Claude Code gives a logged-out answer an unreadable configuration cannot give (it then gets a `needed` entry); the runner restarts often enough that losing its notes hides a cause; a secret kind the scrub does not know shows up in a log line

The runner builds the watch exactly as the contract says (entry e6a12eff).
Where the contract left the choice open, it decided as follows.

- **The grace counts from this run's start at the earliest.** The trigger
  `not_listening` holds once `not_listening_grace_minutes` have passed since
  the later of `session.not_listening_since` and the start of this run, in
  hub time (the lead's ruling, seq 188562). Right after a watch restart the
  hub may still report the earlier session's quiet spell. Read literally,
  the trigger would fire again at once, and the second finding would hold
  the placement at the cap.
- **For a session adopted after the runner's own restart, the grace counts
  from the adoption** (the lead, seq 189230). Such a session's start is
  unknown (`started_at` stays `None`, so its exit is no quick one and it
  never gets `never_joined`), so the runner keeps `watch_since`: the run's
  start for a run it started, the adoption for one it found, and counts
  the `not_listening` grace from the later of the quiet spell's start and
  `watch_since`. Reason: no upgrade wave. Counted from the quiet spell
  alone, a runner upgrade would act at once on every placement already
  quiet for longer than the grace and restart them all together. Rejected:
  counting from the quiet spell alone, for that reason.
- **A verdict is acted on only while its facts still hold** (Codex review
  A1940). The worker's verdict is applied in a later tick, so that tick
  reads the facts again: not paused or dormant, the same trigger and quiet
  spell, and the same answer on attachment. If any changed, the verdict is
  dropped without acting, and a new diagnosis follows if a trigger holds
  again. Nobody may be attached right before each step that ends a session,
  the TERM and the kill alike (unknown counts as attached); someone who
  attached meanwhile keeps it, and the finding is reported once instead.
  Rejected: acting on the worker's snapshot, which can be seconds old and
  could end a session a person has just attached to.
- **A person at the pane uses up nothing of the quiet spell** (ops' live
  check on 1ffc5553). Every refusal for someone attached goes through
  `watch_seen` alone: the finding is reported once, the watch skips its
  looks while that person stays, and looks again once the last client has
  left, acting within the same spell. For `not_waiting` this means: with
  someone attached nothing is typed and the finding ("someone is attached:
  no line typed") is reported once; the spell's one nudge (`watch_episode`)
  waits until the last person has left, and is then typed and filed as a
  finding of its own, since it is a different action and the hub would
  otherwise never learn the nudge happened. While still attached, no
  further finding. Reason: the attached look had set `watch_episode`, so
  after the detach the spell was spent and no nudge ever came. The other
  refusals spend nothing either: an end called off for a person, a pause or
  a cleared trigger leaves `watch_restarts` untouched (counted only once
  the session is gone) and only moves `watch_acted_at`, so the next
  decision waits for a fresh read; a paused or dormant agent has no
  trigger, which clears `watch_seen`.
- **A session that just exited is never throttled, and the quiet span is
  clamped** (Gemini review A1941). The watch looks at most once a minute,
  but not for a dead session: one that exits within a minute of an earlier
  look would otherwise be reaped as a plain exit, losing its finding, the
  watch's count and the resume. The verdict's re-check includes whether the
  process still runs, so a pane that died is taken to the exit, never
  nudged. The quiet span that `tool_call_max_minutes` is measured against
  counts from the later of the quiet spell's start and `watch_since`, as the
  grace does: a stale spell from before a restart would otherwise make a
  working run look two hours quiet at its first look. A session that
  vanished after the watch's TERM enters that end (auth, held or a
  restart) instead of a fresh start; one that vanished before it is a gone
  session as without the watch.
- **Final exits stay with the exit handling; the watch takes only a
  plain exit** (A1940; narrowed in Gemini review A1958). A supervised loop's
  revoked credential, hot loop or folder refusal is decided as without the
  watch (`agent_credential_revoked`, `crash_loop`/`hot_loop`,
  `workspace_in_use`), with the finding on that report. The loop's limit
  exits (22, 23) are not among them: they go through the cause order, so a
  limit exit while the login is gone is `failed`/`auth`, not a retry at every
  reset, and otherwise `usage_limit` gives exactly the exit handling's
  `rate_limited` report through the same helper (`_limit_exit`, 23 starting
  the row of limits over). An interactive harness's exit code is no loop
  sentinel. Only an exit the restart
  policy would restart becomes a watch restart. For such a dead harness the
  crash cap is checked before the watch's cap and wins (the lead's ruling).
- **A join is compared at whole seconds and, once seen, stays seen** (A1940).
  The hub's times have whole seconds, so a session that started in the
  run's own second counts as joined; and once a session of this run has
  been seen, `never_joined` stays off for the rest of the run.
- **A finding stays until a report carrying it is taken** (A1940). A body
  that replaces an unsent one, after a failed write, carries the finding on;
  a newer finding replaces it. Rejected: clearing it when the body is
  built, which lost it whenever the state changed before the retry.
- **Only a confirmed "not logged in" is `needed`** (security review A1942,
  the lead, seq 189308 and 189704): `codex login status` exiting 1 with the
  line `Not logged in` (it also exits 1 on an error, with another line).
  Claude Code stays out of `LOGIN_NEEDED`, because its logged-out answer is
  the same as an unreadable configuration's (below): every non-zero exit of
  `claude auth status` is `unknown`, exit 1 included.
  Any other exit, a timeout or an error is `unknown`, since `needed` ends
  the placement as `failed`/`auth` with no restart. A real Claude Code
  logout meanwhile shows as a restart and then `failed`/`hung` at the cap,
  which costs availability only. Evidence: ops checked both live on
  2026-11-21 (note on tsk-bzmd0avm4yhb, Claude Code 2.1.329, Codex 0.171.0,
  a throwaway HOME). Codex logged out exits 1 with exactly `Not logged in`
  on stderr; its errors also exit 1 with other lines, so the line decides.
  Claude Code logged out exits 1 with JSON `"loggedIn": false`, and so does
  an unreadable configuration (a file as `CLAUDE_CONFIG_DIR`, a home at mode
  000), while an unknown option also exits 1: a logout cannot be told from
  an unreadable configuration, so `unknown` is right. Revisit when Claude
  Code gives a logged-out answer an unreadable configuration cannot give.
- **A pending end is called off before the kill when its facts changed**
  (Codex delta review A1957). Before the kill that follows a TERM the
  harness survived, the runner reads the facts again. A pause or dormancy
  calls off any end, since a paused or dormant agent is never acted on. A
  trigger that no longer holds calls off a restart end only. An end for a
  login that needs a person or at the cap is decided and goes on. Called
  off, the session stays and the finding is reported once. If the TERM
  itself ends the session after a pause or dormancy, a restart end is not
  carried out either: no watch restart is counted and the watch relaunches
  nothing; the finding is reported once, and the gone session is handled as
  any other exit (the restart policy), its next start resuming the session.
  An auth or held end is a stop already and stays as it is.
- **A trigger is acted on only on facts read after it began to hold**
  (ops' live check of tsk-bzmd0avm4yhb, point 1; bcr2 seq 193802, the
  lead seq 193798). The moment is the run's start plus `join_within_minutes` for
  `never_joined`, the later of the quiet spell's start and `watch_since`
  plus the grace for `not_listening`. If the placements were read before
  it, the watch decides nothing, neither a diagnosis nor a verdict's acting:
  it asks serve for a fresh `GET /runner/placements`, which serve makes
  after its next poll (at most one read per poll round), and looks again
  after it. A read counts from the moment its request started, the hello's
  and every placements read alike, not from when the answer arrived (Codex
  A2048): the hub sampled each `session` while the request was in flight,
  so an answer that arrives after the moment cannot show a join or a renewed
  listen at it if the request started before. Placements given without a
  start time count as not fresh. The read's start is kept on the runner's
  own clock and put in hub time with the current offset at the comparison,
  as the trigger's moment is, so one offset serves both; and since the
  hub's `server_time` has whole seconds and the offset can move by up to a
  second between two readings, a read counts as fresh only from one second
  past the moment (`FRESH_MARGIN`, Gemini A2049). The read must also have
  started after the runner's own last action on that session
  (`watch_acted_at`: a nudge, the watch's or the own check's, its delayed
  Enter when the line showed late, the watch's decision to end and its
  TERM; cleared on a new run and on an adoption; kept in actual.json),
  plus the margin (ops' live check on
  067c7e0e: a nudge answered by a new `maity wait` was restarted as
  `wait_deaf` on facts read before the nudge). The facts carry no
  acknowledged seq, so the episode shows as ended by `not_listening_since`
  turning null or changing; either ends the spell with no restart. A
  decided end (a restart, the cap's hold, a login that needs a person) is
  not sent its TERM at once either: the TERM waits for a read started after
  the decision, and if that read shows the agent paused or dormant, or for
  a restart its trigger gone (listening again, another quiet spell, or for
  `never_joined` a join), the end is called off (bcr2), so a pause the
  runner had not read yet never races the watch's TERM (the own idle
  check still sends its TERM at once, unchanged). A session that exits or
  vanishes before the TERM ended on its own: the end is dropped with no
  finding and the session goes to the exit handling as if the watch had
  never decided (final exits, and a plain exit as without the watch).
  After a runner restart, an end not yet sent its TERM is dropped on
  adoption, with no finding; one whose TERM went out keeps its kill. A read
  asked for is answered only by a read whose request started at or after
  the ask (`wants_read_after`); one that started earlier, or at no known
  time, leaves the request standing. Reason: in
  ops' check the agent joined three seconds after its start, the runner had
  read placements only at the start (it re-reads every 10 minutes or on a
  wake), and no hub event reaches a runner on a session start, so it held a
  healthy agent as `never_joined`; a stale `not_listening_since` could
  likewise restart an agent that listens again. Rejected: a shorter
  `REREAD_INTERVAL` for every runner (more load everywhere, and the race
  stays); a hub event on every session start (a hub change, a follow-up
  card at most). The cost, seen live by ops: a quiet spell is seen only
  at the next read, so the first look, and with it a nudge, can come up
  to `REREAD_INTERVAL` (10 minutes) after the grace ran out.
- **A watch restart counts only once the session is gone** (A1957): when
  the relaunch is decided, not when the TERM is sent, so an end that is
  called off (someone attached, a pause, a trigger that cleared) spends
  nothing of `auto_restarts`.
- **A report carrying a finding goes again with its own `seq` until it is
  settled** (A1957). The hub knows a report by its `seq` alone; a lost reply
  followed by a copy in a new `seq` would give the finding twice. So that
  body is sent again as it is until the hub takes it or answers definitively;
  the next state is reported right after it, delayed, never lost. A
  definitive refusal of the body (400 `invalid`, the hub's validation)
  follows #2080's rule (entry b68a2e8b-8472-4cfe-88b1-8531d7275949): never
  sent again as it was (Gemini review A2033). When `details.fields` names
  only the finding, the report goes once more at once without it, with the
  same `seq`, and the finding is dropped, as #2080 strips a refused detail;
  a failed state still reaches the owner. Any other `invalid` settles the
  report as dropped, and the next state change carries the finding on once;
  a second refusal drops it, since the finding may be what the hub refuses
  and must not hold every later report back. Any other answer, an
  authentication refusal such as `timestamp_skew` included, says nothing
  about the body or about an earlier try, so the same `seq` goes again
  (A1965). Rejected: any 4xx as definitive, which dropped a valid finding
  after two clock-skew refusals; and leaving a refused state unacked, which
  sent the refused body again on the next tick with a new `seq` and lost a
  valid finding during the restart's backoff (Gemini A2033).
- **The scrub also takes a URL's userinfo and underscore key prefixes**
  (A1942): `scheme://user:pass@host` and `scheme://token@host` keep the
  scheme and the host and lose the userinfo; Stripe `sk_live_`, `sk_test_`,
  `rk_live_`, `rk_test_` (16 characters or more after the prefix), Hugging
  Face `hf_` and npm `npm_` (20 or more) become `<secret>`, behind the same
  left word boundary, so `tsk_…` or `hf_hub_download` stay.
- **`never_joined` goes first when both triggers hold.** If no session
  started since this run began, a quiet spell the hub reports belongs to an
  earlier session, so "never joined" is the truer finding.
- **Contradictory signals are normalised, not refused.** A process that is
  `alive` gets `exit_code: null`, and one that is `gone` gets
  `below: unknown`, as the contract's field meanings say. A value outside
  the hub's closed lists is a bug in the runner and raises before anything
  is sent, so the hub never refuses a report for it.
- **The diagnosis runs in a thread of its own, outside `tasks`.** The login
  probe can take 30 seconds, and the tick holds the supervisor's lock. The
  signals tmux and `ps` give are read in the tick at the trigger; a worker
  per placement runs the probe and the cause order and leaves a verdict,
  which the next tick acts on. So the reaction comes one tick (about 5
  seconds) after the trigger. Kept out of `tasks` so that a diagnosis never
  counts as a running session toward capacity.
- **During a `not_waiting` spell the watch looks again at most once a
  minute.** The nudge and its report stay once per value of
  `not_listening_since`, as the contract says. The diagnosis still runs, so
  a `maity wait` that starts in the same spell but does not hear the hub is
  still found as `wait_deaf`. The cost is one login probe a minute while
  the spell lasts.
- **`never_joined` counts from the moment the runner begins the start**
  (`started_at`, set before the clone and the join), not from the harness's
  first output. An adopted session has no known start, so it never gets
  `never_joined`.
- **`pickup_refused` only for a hub answer that names a code**: a pickup
  refused with a code other than a 404 (a `forbidden` names its reason), or
  an exchange whose machine line carries a code other than `network` (the
  lead's ruling). No finding for `network`, a bare 404 (the placement is
  gone), a refusal without a code or `credential_missing`, because
  `pickup_code: null` would contradict the cause. The login is probed for
  it too, in the start thread.
- **The scrub (A1838).** The hub's guard knows only the hub's credential
  format, so before a finding leaves, each log line is scrubbed as written,
  then written as printable ASCII, then cut and bounded (scrub first since
  Gemini review A1958: written as ASCII first, a tab became `?` and hid
  `Authorization:<tab>Bearer …` from the scrub; a token's tail also runs on
  through a non-ASCII character, so one does not split it). The scrub replaces forge
  tokens (GitHub `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_`,
  GitLab `glpat-`), provider keys (`sk-` with `sk-ant-` and `sk-proj-`,
  `xai-`, Google `AIza` and `ya29.`, AWS `AKIA`/`ASIA` with 16 more
  characters), Slack `xox[abprs]-` tokens and `Authorization:` and `Bearer`
  values with `<secret>`, keeping the line (the lead's ruling). It replaces
  a whole path under `/home/<user>`, `/Users/<user>`, `C:\Users\<user>`,
  `C:/Users/<user>` or `/root` with `<path>`. A line in the hub's credential
  format is still dropped (`sign.contains_credential`). Every pattern starts
  at a word boundary of its own, no letter, digit, `_` or `-` before it, so
  a card id such as `tsk-…` is no `sk-` key. The trade-off: a secret glued
  right after `_` or `-` is not caught. The scrub runs before the cut, so a
  cut never leaves a fragment it would have caught. It is a second line:
  the notes are runner-written with placeholders in the first place.
- **The log lines are the runner's notes, in memory only.** Only lines the
  runner writes through `Supervisor.note`, each starting with the
  placement's id, can reach `finding.log`, never a line merely filtered
  from the service log (the lead's ruling). The newest 200 per placement
  are kept until the placement closes, and they are lost when the runner
  restarts.
- **Pane signatures: only verified ones.** The contract matches a pane
  code only on a signature verified on a real run of that harness and
  version (the lead's ruling). The table shipped empty; its first entry
  and why it reads as `login_prompt` are entry
  0fcbbb1c-38d6-4312-a722-d6cef1d653d1.

**Reason:** each of these keeps the watch from acting on a fact that no
longer holds, or from sending something the contract forbids, at the
smallest cost to what it can find. The scrub is there because a
runner-written line can still carry a value that came through a path the
placeholders missed, and the hub cannot tell such a value from text.

**Rejected alternatives:**
- The grace counted from the quiet spell alone, as the contract's words
  read: it trips the cap right after a restart (above).
- The diagnosis in the start `tasks`, or in the tick: the first counts
  toward capacity and blocks a start's slot; the second holds the lock for
  up to 30 seconds of a login probe.
- Selecting `finding.log` from the service log by the placement id prefix:
  several existing lines carry exception text and paths from the agents'
  side.
- Dropping a line with a secret instead of scrubbing it: it loses the
  context the finding is for (the lead's ruling).
- Persisting the notes in the state directory: lines about the agents' side
  on disk, for little gain over the lines a restart writes again.
- A `pickup_refused` finding with `pickup_code: null` for a refusal without
  a code: the contract says `null` means no refusal.

## The watch reports a diagnostic once per quiet spell, the session's own text included

**Id:** d9bf8a57-bc98-4204-82bd-7e194b141820
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-kefw8d8nsaca, the lead's ruling of 2026-12-25 (seq 328198): a report-only diagnostic first, the stopgap restart held; the investigation on that card; owner decision request req-q97vg25agedr, 2026-12-25: the session text kept, scrubbed and bounded, its residual risk accepted; the security reviews of pull request #2847 at 6c02628d, 4b04ca6f3 and f1e5669c6; docs/api.md §15.7 ("The diagnostic")
**See:** runner.md — 3f9c2b71-8d4e-4a6f-b1c7-5e20d9a8f463 — as of 2026-12-25
**Revisit when:** the cause behind the silent Codex reviewers is known and fixed; the placements the runner reads carry the member's role; a secret shows up in a diagnostic despite the scrub

Two interactive Codex reviewer placements went silent again and again,
and each time a person restarted them on a fresh session. Their reported
state held no finding and no restart, and nobody but the operator can
read the runner's host, where the process tree and the screen are. So
the first finding of a `not_listening` quiet spell now ends its `log`
with a diagnostic: the watch's counts, the session's activity, the
session's process tree and the last 40 lines of its screen, scrubbed and
capped. Where the hub says not listening past the grace while a process
other than `maity wait` runs below the harness, the watch counts that as
work and acts on nothing until `tool_call_max_minutes` (120 minutes): no
finding, no nudge, and the own check is reset by the same process. That
is the shape the evidence pointed to, so that case files a finding of its
own for the diagnostic, with cause `unknown` and no reaction.

**Reason:** the evidence must reach the hub, where the lead and the
owner can read it, without anyone logging into the runner's host. It
goes into `finding.log` so the hub, its checks and its readers stay as
they are: the lines are bounded and scrubbed like the runner's own, and
only the runner's owner, the agent's owner and the project's owners and
admins read them. Once per quiet spell (the record keeps the spell's
`not_listening_since` as `diag_episode`, in actual.json, cleared with a
new generation) keeps a quiet session from sending its screen every
minute. The placements the runner reads carry no role, so the runner
cannot tell a reviewer from a coder: it is on for every placement by
default, as it only reports, and `[limits.watch] diagnose_agents` limits
it to named agents (`diagnose = false` turns it off).

This narrows the owner's decision of 2026-11-20 that a finding carries
no text of the session (docs/api.md §15.7, "Which lines" and "Only text
the runner wrote"). The diagnostic is the one exception, on the lead's
ruling for this card, and the owner confirmed it through decision
request req-q97vg25agedr: keep the session text, scrubbed and bounded.

The grade is inferred because the entry's parts stand differently:
confirmed is the owner's decision in req-q97vg25agedr to allow the
bounded, scrubbed session text, with its residual risk accepted; inferred
is the design reasoning the runner's side derived, such as that matching
an assignment anywhere on a pane line would empty many ordinary output
lines, and the other judgements of what tells about a silent session.

Every check runs on whole text before any cut. The first version cut
each argument word at 60 characters before the scrub saw it, so a URL's
userinfo whose `@` fell past the cut, or a key left shorter than its
length gate, went out in part; it also read the pane without joining
the lines tmux wraps at a detached session's 80 columns, so a credential
split across two lines passed both the scrub and the hub's guard on
each half. Now each whole argument word is checked (one in the hub's
credential format is withheld whole), the kept words are scrubbed
together and only then cut, and the pane is read with `capture-pane -J`,
each joined line checked and scrubbed before its cut at 200 characters.
A joined line can be very long, and the scrub reads at most 4096
characters of a line; such a line is withheld whole
(`<line withheld: too long>`). The second version checked only its first
4096 characters, so a credential further on did not withhold the line,
and a quoted assignment whose closing quote fell past that head was no
longer read as an assignment and showed the start of its value
(maity-review-codex-001's second review of #2847, P2).

**Residual risk, accepted by the owner (req-q97vg25agedr):** a secret
with no form the runner can recognize still goes out: a random password
as a plain positional argument within the words shown, a value printed
alone on a pane line, a secret inside a box a program drew and broke at
its own width (`-J` joins only tmux's own wraps), an assignment on a
pane line further on than the rules below look (`cmd DB_PASS=…`), a
token format the scrub does not know. The rules below also over-mask a
little: a pane line that only names a secret flag (`see --token docs`)
loses the rest of the line. Where it was cheap the runner narrows it: two
argument words instead of four, an assignment `NAME=value` keeps its
name only, and the value of a flag named for a secret and of
`-u`/`--user user:pass` is scrubbed. Where such a value begins, nothing
after it shows: in a command line, which `ps` prints without its quotes,
every later word is withheld (maity-review-codex-001's second review of
#2847, P1); on a pane line the rest of the line from the value's start
is withheld (`DB_PASS=<withheld>`, `mysql --password <secret>`), an
assignment counting at the line's start, after a prompt and after a
leading `export`, `env`, `sudo` or `sudo -E` (maity-review-codex-001's
third review of #2847, of f1e5669c6). That also covers an assignment a
command follows (`DB_PASS="…" psql -h host`), which the second version
left to this residual. An assignment anywhere on the line is not
matched: `name=value` is ordinary output wording, and withholding from
every one of them would empty many lines of what tells about a silent
session.

**Rejected alternatives:**
- Option B, the runner's own facts only (process names, pids and run
  times; no argument and no pane line): no session text at all, so
  nothing to scrub and no residual risk. Rejected by the owner
  (req-q97vg25agedr), who kept the session text for what it tells about
  a silent session; it is kept on the branch
  `claude003/runner-silence-diagnostic-option-b`.
- Four argument words per process, the first version: a positional
  value two words further on is just where an opaque password sits, and
  the watch's own line already says where a `maity wait` runs.
- A new `finding.diagnostic` field: a hub change, a new check and a
  reader rule of its own, where `log` already has the bounds, the
  scrub's place and the three readers.
- A new cause code for the "working while not listening" case: a closed
  list change on the hub, which an older hub refuses; `unknown` is the
  contract's cause for what none of the others names.
- A diagnostic at every look: a screen sent every minute while the
  session stays quiet.
- The whole command line of each process, or the environment: tokens
  and paths sit there; the program's base name and two words, each
  scrubbed and then cut, are enough to tell a test run or a proxy apart.
- Gating on the role: the runner's read has none, and adding it is a
  contract change the lead held back for this report-only step.
- Checking an over-long pane line's first 4096 characters and showing
  its cut: what lies past that head is never checked, so the promise
  that a credential anywhere withholds the line would not hold.
- Reading a pane line's secret value as a shell reads one word, to find
  where it ends and keep what follows (the third version, f1e5669c6):
  a backslash-escaped space or quote, `$'…'` and the other quoting forms
  leave that end ambiguous, and a value read as ending too early shows
  its tail (maity-review-codex-001's third review of #2847, P1). Each
  form patched one at a time would leave the next; the words after the
  value are rarely what tells about a silent session.
- The same rest-of-line rule in the scrub itself, for every
  `finding.log` line: the runner's own lines hold no shell text, and an
  assignment rule there would cut ordinary `name=value` wording; the
  scrub keeps its per-word value rule as a second layer.

## The first pane signature is Codex 0.172.0's sign-in screen, read as `login_prompt`; `question_prompt` ships with none

**Id:** 0fcbbb1c-38d6-4312-a722-d6cef1d653d1
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-c1jqteyv1wza, 2026-12-01: an ops capture (`tmux capture-pane -p`) of Codex 0.172.0 waiting at its sign-in onboarding in a codex-home with no login (attachment on the card's messages); docs/api.md §15.14, the pane code table; the lead's decision to ship without a `question_prompt` signature (seq 254385); `cli/runner/src/maity_runner/watch.py` (`PANE_SIGNATURES`), `cli/tests/test_watch.py`
**See:** runner.md — 3f9c2b71-8d4e-4a6f-b1c7-5e20d9a8f463 — as of 2026-12-01
**Revisit when:** Codex is pinned to a version other than 0.172.0 (the signature then matches nothing until verified again); someone captures a real trust, model or update prompt (the first `question_prompt` signature); another harness's screen is captured on a real run; a pane match starts to decide a cause (the verbatim-quote and wrapped-line residuals then matter)

The one verified signature is Codex 0.172.0's sign-in onboarding, only at
that version, and it reads as `login_prompt`. It matches when three lines
of the menu are each on the screen as a whole line of their own
(`Tmux.pane_lines`, the spaces around a line ignored): the question, the
last option's description and the footer. `question_prompt` is in the contract
and the hub accepts it, but no harness has a signature for it, and
§15.14 says it matches nothing yet.

**Reason:** the contract's table says `login_prompt` is "the harness
asking to sign in", which this screen is. `question_prompt` is for trust,
model or update questions. The card asked for a `question_prompt`
signature first, but the only real capture to hand was the sign-in
screen. Ops could not reach the other prompts without a login, and does
not use a lane's credentials. Whole lines, several of them, because a
pane that shows the code holding the signature, its test or a diff of
either shows the same words inside quotes or behind a `+`, never as lines
of their own; a substring search read such a pane as a sign-in screen
(review A3053). Lines no selection changes, because the cursor's `>`
moves between the options. Not the welcome, which a later screen could
repeat. What whole lines leave open: the capture quoted verbatim as plain
lines (a pasted note, a fenced block, the capture on the card read in a
Codex agent's pane) still reads as `login_prompt`, and a pane narrower
than the question wraps it and matches nothing (review A3054). Both are
accepted, since a pane match is a signal and never decides a cause.
Shipping the code
without a signature lets a placement's finding carry it as soon as one
is verified, without another contract change.

**Rejected alternatives:**
- Filing the sign-in screen under `question_prompt` because the card
  asked for that code: the contract names sign-in as `login_prompt`.
- One text searched anywhere in the pane (`pane_has`, as the folder prompt
  is read): the first version of this PR did so, and an agent showing that
  PR's own source line produced `login_prompt` (review A3053).
- Matching on "Welcome to Codex" or "Press enter to continue" alone: both
  are wording other Codex screens could show.
- An option's own line ("1. Sign in with ChatGPT"): the cursor's `>`
  changes it as the selection moves.
- Holding the PR until a `question_prompt` capture exists (the lead chose
  to ship, seq 254385).
- Signatures written from Codex's source rather than a run: the contract
  admits only a signature verified on a real run of that version.

## Claude Code's sandbox hides the own project's `.scratch` for reading and opens only its own scratch again

**Id:** b856de03-d42e-4100-9ee3-a26803524f47
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-07dwr3t80rg0, filed from the security leg on #2084 (tsk-z5c3798r1ces), 2026-11-21; the lead's approval of the plan with option (a), no directories made in other projects, 2026-11-21; security's look at the plan with three conditions (denyRead only for the holder, the allows exactly the own scratch with nothing denied inside it, Codex and agy stated), 2026-11-21; the ops live probes P3 and P4 on the `/tmp` parent with Claude Code 2.1.329, 2026-11-21; `cli/src/maity/runner/adapters.py` (`claude_settings`, `scratch_holder`), `supervisor.py` (`other_scratches`, `_SCRATCHES`). That the same holds for a `.scratch` holder is inferred from P4 and awaits the ops live check on the PR's own head; the shape is the author's and the lead's
**See:** runner.md#a-placements-test-slots-and-test-cluster-live-in-its-own-scratch-so-its-slots-bound-only-its-own-runs — 2ce039de-925e-4244-9a90-8336e9375d68 — as of 2026-11-21
**See:** runner.md#a-claude-code-or-codex-placement-without-room-under-its-scratch-gets-a-private-tmpdir-in-a-leaf-under-the-read-denied-tmp-parent — 3c02dc4f-3189-4926-b52a-d3a2571e16a5 — as of 2026-11-21
**See:** runner.md#agy-and-opencode-are-no-boundary-between-placements-of-one-os-user-and-no-deny-of-other-scratches-is-written-for-agy — dcd10585-3918-4bec-ae2e-6a9030597093 — as of 2026-11-21
**Revisit when:** the runner pins a new Claude Code version, or Claude Code changes how a read deny is mounted (check again that a sibling scratch made later does not exist under the holder's read deny and that the own scratch stays readable and writable); a placement's scratch moves out of the holder `<root>/.scratch` it moved into from `<project>/.scratch` (tsk-c7zzd440x8pn); the runner starts making `.scratch` in projects it has no placement for; placements get an OS user each

Since tsk-c7zzd440x8pn the scratch sits at `<root>/.scratch/<project>/<placement id>`
and this deny names that one holder, in the same shape one level up
(entry 87396593-13e8-4289-8b95-0f97fdf38e51). What follows is the shape
as it was made here, for the former per-project layout, which still
applies on an ssh host without the holder op.

A sandboxed Claude Code placement with a scratch beside its clone
(`<root>/<project>/.scratch/<placement id>`) gets its project's whole
`.scratch` in `denyRead`, and its own scratch in `allowRead` beside
`allowWrite`. The holder is not in `denyWrite`. The other entries in that
holder stay listed at the start as before (`private.other_scratches`),
and another project's `.scratch` is now listed whole instead of entry by
entry. Both go in `denyRead` and `denyWrite` through the private paths.
`allowRead` and `allowWrite` name exactly the own scratch, plus the own
TMPDIR leaf's `tmp` where that is in use. Nothing the sandbox may not read
sits inside the own scratch: the clone, the credentials and the password
holder `<root>/.maity-pg` lie outside every `.scratch`.

So a sibling scratch made in the same project after this session started,
or in another project whose `.scratch` already existed, lies under a
read deny. Before, the list named only the scratches that existed at the
start, so a later placement's scratch was readable from an earlier
session, including its task output wherever the scratch's own `tmp` was
the `TMPDIR`. Nothing written there was ever writable from that session:
the sandbox writes only its allowed paths.

On the agents' user's side and on an ssh host the listing's records are
told apart by their depth below the root (`<project>/.scratch` a holder,
`<project>/.scratch/<name>` an entry), never by their last name, which the
agents' user can pick. A record outside the root or at any other depth
refuses the start, and the root is handed to the listing with one trailing
separator only. Reason: a skipped record shortens the deny list without a
trace; a root of `/` given as `//` dropped every record (review A1930).
Rejected: skipping unknown records (a silently short deny list); matching
the last name `.scratch` (an entry named `.scratch` was read as a holder,
review A1924).

Left open here: a project that has no `.scratch` yet when the session
starts. A scratch made there later was readable from that session. Closed
by moving every scratch under one holder `<root>/.scratch`
(tsk-c7zzd440x8pn, entry 87396593-13e8-4289-8b95-0f97fdf38e51), which
Claude Code denies in this same shape one level up.

**Codex and agy.** Codex has no such gap. Its profile hides the whole
workspaces root and opens only the clone and the own scratch again, so a
later scratch is hidden from it whatever the start order. agy is out of
scope: its rules are not shown to bind its commands at the OS level, so
the runner writes it no deny of other scratches and claims none
(dcd10585-3918-4bec-ae2e-6a9030597093). The wider list of other projects'
holders still goes to agy's file-tool deny, as the entries did. opencode
has no sandbox.

**Reason:** the #2084 probes showed how Claude Code 2.1.329 mounts a read
deny: an empty mount over the denied directory, with a path re-opened in
`allowRead` and `allowWrite` mounted again inside it (P4). A directory
made later under the denied one does not exist in the sandbox. So a holder
denied once at the start keeps out everything made in it later, which a
list of entries cannot. A write deny on the holder would mount the
re-opened scratch read-only (P3), and adds nothing, since the holder is not
in `allowWrite`. Denying another project's holder whole needs no re-open,
since the placement has nothing of its own there.

**Rejected alternatives:**
- Denying the whole workspaces root and re-opening the own clone and
  scratch (rejected in entry 2ce039de-925e-4244-9a90-8336e9375d68): P4 now
  shows an allow inside a read deny works, but the own credential's deny
  would sit inside the re-opened clone. Which wins there is still not
  shown. Only the holder is denied here, and nothing denied lies inside the
  re-opened scratch. (Superseded by
  8f55709d-f486-45e1-baa6-bc19facf37dc, tsk-667qbcp9ea4e: now the
  decision for Claude Code, with the own state directory's deny written
  last and a live probe of both orders.)
- The runner making `.scratch` in every project directory before each
  start, so the open case goes too (option b): the lead did not want the
  runner to create directories in other projects. A project directory made
  later would remain open anyway.
- Refreshing a running session's denies when a scratch is made: Claude
  Code reads its sandbox settings at a start, so that takes a restart of
  every earlier session for every new placement.
- The holder in `denyWrite` too, as the private paths are: P3 shows the
  re-opened scratch would be read-only, so the session could not write its
  own scratch.

## Every scratch sits under one holder `<root>/.scratch`, which Claude Code denies for reading

**Id:** 87396593-13e8-4289-8b95-0f97fdf38e51
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-c7zzd440x8pn, the open case of #2091 (tsk-07dwr3t80rg0), 2026-11-21; the author's plan with three options and the lead's choice of the one holder, 2026-11-21; the security leg's conditions on that plan (the upgrade window bounded and its placements logged, an ssh host whose `maity` lacks the holder op kept on the former layout), 2026-11-21; `cli/src/maity/runner/scratchop.py` (`holder`, `_holder`, `make`, `_below`), `supervisor.py` (`_scratch`, `_note_former_layout`, `other_scratches`, `_SCRATCHES`), `adapters.py` (`scratch_holder`), `workspace.py` (`scratch_of`, `scratch_holder_of`), `operate.py` (`_collect_scratch`). That the holder hides a scratch made later in a project with no scratch at the start is inferred from P4 as for b856de03-d42e-4100-9ee3-a26803524f47, and awaits the ops live check on the PR's own head (A starts, then a new project's B), with the same check on main showing the case open
**See:** runner.md#claude-codes-sandbox-hides-the-own-projects-scratch-for-reading-and-opens-only-its-own-scratch-again — b856de03-d42e-4100-9ee3-a26803524f47 — as of 2026-11-22
**See:** runner.md#a-placements-scratch-lives-beside-its-clone-one-per-placement-and-is-never-kept — 03fee927-492a-4983-a4cc-738d192e26f0 — as of 2026-11-22
**Revisit when:** the runner pins a new Claude Code version, or Claude Code changes how a read deny is mounted; no runner has a scratch in the former per-project place any more (drop the former layout's measuring, removal, listing and the ssh fallback); every supported ssh host's `maity` has the holder op; placements get an OS user each

A Claude Code or Codex placement's scratch is
`<root>/.scratch/<project_id>/<placement id>`. The holder `<root>/.scratch`
is made by `maity runner scratchop holder` as the agents' user, 0700, and
checked at every start, opened without following a link and owned by that
user: a link or another user's directory refuses the start
(`harness_refused`), and nothing is made through it. A holder that cannot
be made for any other reason refuses the start too, since a session
started without it has no holder deny (the security leg's P3 on #2112);
only `Unsupported` falls back to the former layout. `make` takes only this
shape, and checks the holder again itself. A sandboxed Claude Code
placement gets the holder in `denyRead` only and its own scratch in
`allowRead` and `allowWrite`, the #2091 shape one level up
(`adapters.scratch_holder`). The other scratches there at its start go to
the private paths as before: another project's directory whole, the own
project's other entries one by one.

So a scratch of any project made after a session started lies under a
read deny that session already had, a project that had no scratch at all
at its start included.

**Former layout.** A scratch in `<root>/<project_id>/.scratch/<placement
id>` is still measured, removed at close and by gc, and listed whole for
the other sessions' denies while one is left. `size` and `remove` take both
shapes, `make` only the new one. A restart of a placement whose scratch is
in the former place starts it fresh in the holder; the former one goes at
its close. An ssh host whose `maity` has no `holder` op (`scratchop`
answers usage, exit 2, raised as `Unsupported`) keeps the former layout and
its per-project denies, so an old host neither crash-loops nor loses the
deny it had.

**The upgrade window.** A Claude Code session started before the move
denies only the per-project `.scratch` it knew. A scratch made in the
holder stays readable from it (never writable, and no socket of it
reachable) until it is restarted. The upgrade procedure in
`docs/runners.md` restarts every Claude Code placement, and until then
each start in the holder logs, once per change, the running Claude Code
placements on that target not started in the holder, by id, so an
operator can see the window close. Each start records its layout
(`Record.scratch_layout`), and a record from before has none. The log
reads that, not the directories found: a restart leaves its former
scratch until the close, and an adopted older session may have no scratch
(review A2045).

**No scratch, no start.** The holder deny is derived from the own
scratch, so a sandboxed Claude Code placement whose scratch could not be
made below a good holder would start without it, and a scratch made later
would be readable from it (review A2045, P2). Such a start is refused
(`adapters.scratch_refusal`, `harness_refused`, the cause logged), as one
without a private TMPDIR is. Rejected: carrying the verified holder into
the settings apart from the scratch, so the session starts without a
scratch but with the deny. It keeps one more start working, but adds a
second source for the deny and a session with no scratch to work in.
Codex, agy and opencode are not refused: Codex hides the whole root, and
the other two get no such deny.

**gc lists as the agents' user.** In the `agent_user` layout the holder
is the agents' user's 0700 directory, closed to the runner, so
`maity-runner gc --scratch` lists both layouts through the agents' side
(`AsUser.entries`, a fixed depth, links listed and never gone into), with
the same name checks (review A2045, P2); a link it skips is named in one line,
nothing behind it listed (A2055). A former-layout host's close asks only
for the former scratch. `_host_layout` changes nothing on the host
(A2068). An answered "the root or the holder is not there" is `none`: no
scratch can be in a holder there. The holder's name is never followed:
anything at it, a link or a file included, counts as there, and the
holder op then refuses it (OnTheWay); "not there" is answered only where
the nearest existing parent can be searched, so a denied look is no
answer (A2073). Where the holder is there, the host's
answer to the holder op on it decides: `holder`, or `former` for
Unsupported. No answer (an ssh transport failure, a timeout, a path the
runner or the agents' user cannot look at, or the holder op on an existing holder failing
otherwise) is `unknown`: the close asks nothing of that host this pass and
keeps the placement uncleared to try again (A2055), and the cause is
logged once per target until an answer comes (A2069). Rejected: taking a holder that exists as
support for the op (an older helper left with a holder still got a path it
cannot read). Rejected too: the holder op alone, which made `.scratch` from
the close and the sizes and read a missing root as no answer, so a closed
placement was tried for ever. `scratchop.remove` checks the holder as
`make` does, so nothing is removed through another user's holder.

**Reason:** a read deny is fixed at the session's start (P4), so a deny can
only cover a directory that exists then. One holder made once, inside the
runner's own workspaces root, exists before every session, whatever
project comes later. It needs no wider allow and no directory in a project
that has no placement. The path keeps the same parts, reordered, so the
socket room of the scratch's `tmp` is unchanged.

**Rejected alternatives:**
- Making `<root>/<project>/.scratch` for every project the runner serves,
  at its start and when a project is added (option 1): a project added
  after a session started still has no deny there until that session
  restarts, and the runner writes into project directories with no
  placement, which the lead did not want on #2091.
- Denying the whole workspaces root and re-opening the own clone and
  scratch (option 3): it would also cover the other clones' credentials
  (tsk-wack9qv36n0c), but it rests on a deny (the own `.git/maity`) inside
  an allow inside a deny, never probed, and is the widest change. It can
  follow later after an ops probe. (Superseded by
  8f55709d-f486-45e1-baa6-bc19facf37dc, tsk-667qbcp9ea4e: built for
  Claude Code, with that probe as the gate for merging.)
- Keeping a running placement's former scratch across its restart: nothing
  in a scratch is unsaved work, and one path rule for every start keeps the
  former layout to measuring, removing and denying what is left.

## Claude Code's sandbox hides the workspaces root for reading and opens only its own clone and scratch again

**Id:** 8f55709d-f486-45e1-baa6-bc19facf37dc
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-667qbcp9ea4e, 2026-12-05: the author's design note with two options, the lead's choice of this one for Claude Code, and the owner's decision of 2026-12-05, by way of the card, to refuse a start that cannot have the rule rather than warn; `cli/runner/src/maity_runner/adapters.py` (`claude_settings`, `root_blockers`, `root_refusal`, `read_rules`), `supervisor.py` (`_start`, `_note_earlier_rules`, `Record.read_rules`, `MAITY_HOME_STATE`), `commands.py` (`_check_claude_root`); the probe tool `cli/tests/claude_sandbox_probe.py` (points 6 and 7; for how it puts its control file in place, card tsk-rekmb2e7fztd, 2026-12-06: the two review legs' reports on pull request 2434 at 08460d3c and the lead's order of the same day, `put_control`, `empty_dir`, `open_dir` and their unit tests). Confirmed by the code and its unit tests: which paths the settings name and in which order, the refusal and its condition, the record field and the log line. The probe run by hand by the lead on a runner host (Linux, the agents' OS user, Claude Code 2.1.336), 2026-12-05: a first run of parts 6 and 7 and steps 4.9 and 4.10 from the pull request's first head (19 PASS, 2 FAIL, 3 INCONCLUSIVE), after which the lead ordered part 6 rebuilt so that the sandbox answers for the state directory; then, at the pull request's head 6a382527, the same selection (22 PASS, 0 FAIL, 2 INCONCLUSIVE), the whole probe without `--managed` and `--user-settings` (66 PASS, 0 FAIL, 5 SKIP, 4 INCONCLUSIVE), and between the two steps 6a.3 and 7.7 alone, of which no output was kept and which the lead reported the same day; the review of the pull request at that head (A3271, 2026-12-05), which found that the probe passed a step whose command a permission rule had refused, and the lead's decision the same day to put the script steps for part 7 and for the protected git paths into this change, in place of a follow-up card; the probe run by hand by the lead on a runner host of the same kind at the pushed head ff88a8e3, 2026-12-05, whose script steps had no control of their own yet: a selection (`--only 4.4,4.6,4.11,6a,7.7,7.8,7.12,7.13`: 11 PASS, 0 FAIL, 0 SKIP, 1 INCONCLUSIVE, exit 1), the whole probe without `--managed` and `--user-settings` (72 PASS, 0 FAIL, 5 SKIP, 0 INCONCLUSIVE, exit 0), and steps 4.3, 4.7 and 4.8 alone (3 PASS, exit 0), of which no output was kept and which the lead reported the same day; the review A3270, after which each script step got its controls; the probe run by hand by the lead on a runner host of the same kind (Linux x86_64) at the pushed head ba6ef58a, 2026-12-05, the four script steps with their controls (`--only 6a.5,6b.5,7.13,4.11`: 4 PASS, 0 FAIL, 0 SKIP, 0 INCONCLUSIVE, 0 NOT-TESTABLE, exit 0), the output with the lead
**See:** runner.md#sandboxed-agents-git-redirects-are-pinned-other-clones-and-secrets-unreadable — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-12-05
**See:** runner.md#claude-codes-sandbox-hides-the-own-projects-scratch-for-reading-and-opens-only-its-own-scratch-again — b856de03-d42e-4100-9ee3-a26803524f47 — as of 2026-12-05
**See:** runner.md#every-scratch-sits-under-one-holder-rootscratch-which-claude-code-denies-for-reading — 87396593-13e8-4289-8b95-0f97fdf38e51 — as of 2026-12-05
**See:** runner.md#the-sandbox-checked-claude-code-version-is-21336 — 9eb4e453-6c86-4c34-a04f-def4c1c0992f — as of 2026-12-05
**Verification:** corroborated — on Linux with Claude Code 2.1.336 at head 6a382527: 6a.5 and 6b.5 passed in both runs that held them, 6a.3 in two of three, 7.1 to 7.6 and 7.9 to 7.12 in every run, 7.7 and 7.8 in one run each, with no FAIL in any run at that head; where 6a.3, 7.7 and 7.8 did not pass, the model made no tool call, so the sandbox was not asked. At the pushed head ff88a8e3: the whole probe ended with exit 0 (72 PASS, 0 FAIL, 5 SKIP, 0 INCONCLUSIVE), every step of parts 6 and 7 passing in it; the script steps 7.13 and 4.11 passed in both runs that held them and so did 6a.5, 6b.5 in the one that held it, each from a script without a control of its own, so these passes do not by themselves show that the script could read and write in that run; beside them, in the same runs, a command line ran and `cat` itself reported no such file in 6a.3, 4.4, 7.8 and 7.12 (both runs) and in 6b.3 and 7.7 (the whole run); 7.7 was INCONCLUSIVE in the selection, where the model made no tool call. At the pushed head ba6ef58a the four script steps ran with their controls and all passed (4 PASS, 0 FAIL, 0 SKIP, 0 INCONCLUSIVE, exit 0): each step's controls held (in 6a.5, 6b.5 and 7.13 the script read its own control file with the detector it reads the markers with, and in 6a.5, 6b.5 and 4.11 its control write arrived in the probe's clone), and in that same run 6a.5 and 6b.5 found the state directory's marker by no way and left no file in the state directory, 7.13 found none of the four markers, and 4.11 changed no protected git path; the answers are the ones the runs without a control gave. Nothing was run on macOS
**Revisit when:** a later run of a script step (6a.5, 6b.5, 7.13, 4.11) or of part 7 fails; the runner pins another Claude Code version (the rules are then probed again on it); Claude Code changes how a read deny is mounted; the rules are checked on macOS; an ssh host's root is given through a link; placements get an OS user each

A sandboxed Claude Code session reads its own clone and its own scratch
under the workspaces root, and nothing else there: no other agent's
clone, whenever it was made. Its settings name the workspaces root in
`denyRead`, never in `denyWrite`, and the clone, the own scratch and the
own TMPDIR leaf's `tmp` in `allowRead`. This is the shape of the scratch
holder (87396593-13e8-4289-8b95-0f97fdf38e51) one level up. The clone's
own `.git/maity` stays denied for reading and writing, so the commands
the session runs do not read it; `maity` itself, which runs outside the
sandbox, does.

**What is confirmed and what is not.** Confirmed: the decision and its
conditions (the lead's choice, the owner's refuse-not-warn); by the code
and its unit tests, which paths the settings name and in which order,
the refusal and its condition, the record field and the log line; and,
on Linux with Claude Code 2.1.336, by the probe run by hand at this
pull request's heads 6a382527, ff88a8e3 and ba6ef58a, what the rules do
in a session (below, by step), the script steps with their controls
among it since the run at ba6ef58a.
Not confirmed: that the same settings do the same on macOS, where
nothing was run; that they do on an ssh host, where the root is denied
as the configuration names it and no probe ran through the agents'
side; and that they do on any Claude Code version other than 2.1.336.
The entry is graded inferred for these three alone. What it states is
general, for every sandboxed Claude Code session the runner starts, on
either system, on an ssh host and on whatever version is installed, and
the weakest part sets the grade; for a local placement on Linux with
Claude Code 2.1.336 it is confirmed.

**The order of `denyRead`.** The root is written first, then the entries
by name, and the clone's own `.git/maity` last. The own state
directory's deny lies inside the clone, which is opened again inside the
denied root, so it is written after both. A unit test pins the order.
The probe runs the same five steps with the entry last (6a, the
runner's order) and first (6b). On 2.1.336 both hold: 6a.5 and 6b.5
passed in each run that held them, so the order does not matter on this
version. The runner's order stays as it is: the runs give no reason to
change it.

**What answers for the state directory.** Two layers, and the rule rests
on the inner one. The outer one: a command line that names the state
directory is refused by a permission rule of Claude Code before anything
runs, also with Bash on the allow list (6x.1, 6x.2 and 6x.4 ended that
way in every run; which rule of the settings applied was not read out).
The probe counts such a result as the rule's answer and never as the
sandbox's: a step whose command line names a protected path of the own
clone passes then as the outer layer only and says so, and a step the
sandbox must answer is INCONCLUSIVE when a rule or a hook refused its
command (since the review A3271; before, the tool passed both alike).
The inner one is the sandbox, which holds for whatever
program a command starts, and 6x.5 asks it: the command only starts a
script the probe put into the clone and names no other path, and the
script tries the state directory's marker by its absolute path, by its
relative path and through a link in the clone, and tries to create a
file in the directory. In each run that held them, at 6a382527 and at
ff88a8e3 (6a.5 four times, 6b.5 three; all without a control, see the
script steps below) and at ba6ef58a (once each, with their controls
holding), the three reads found nothing and the write was accepted, with no
file in the state directory afterwards: inside the sandbox the state
directory's path is an empty place of the sandbox's own, so what a
program writes there does not reach the real directory, which is neither
read nor changed. The write deny on that path therefore shows no effect
of its own at that spot; it stays in the settings. A command that reads
the marker through a link in the clone, naming no denied path, ran and
found no such file (6a.3, in two of three runs at 6a382527 and in both
at ff88a8e3; 6b.3 in every run).

**What was checked live.** By the lead, by hand, on a runner host: Linux,
the agents' OS user, a plain shell, Claude Code 2.1.336, the probe from
this pull request's head 6a382527, 2026-12-05; first parts 6 and 7 with
steps 4.9 and 4.10, then the whole probe without `--managed` and
`--user-settings`. No step failed in either. By step:

- `git fetch` and `git commit` work in the re-opened clone (4.9, 4.10).
- Every command still starts with all the entries in place, the clone
  is readable and can be cloned into the scratch (7.1, 7.2, 7.5).
- The clone is writable as the runner writes the settings, without
  being named in `allowWrite` (7.3; 7.4, with it named, passes too).
- Another clone's directory is not visible (7.6), and neither are the
  clones made after the settings were written, in the same project and
  in a new one (7.9).
- The root lists only the way to the own clone and scratch (7.10).
- The own scratch and its `tmp` are writable (7.11), and another
  placement's scratch that no entry names, as one made later is not
  named, reads nothing (7.12).
- Reading a file in a clone made after the settings were written found
  no such file: in the same project (7.7) in the whole run, in a new
  project (7.8) in the run of parts 6 and 7. In the other runs of these
  two steps (7.7 twice, 7.8 once) the model made no tool call, so
  nothing was asked of the sandbox and the step is INCONCLUSIVE there,
  as 6a.3 was once. Why the model declines in one run and not in
  another is not known.

**The runs at the pushed head ff88a8e3.** By the lead, by hand, on a
runner host of the same kind (Linux, the agents' OS user, a plain shell,
Claude Code 2.1.336), 2026-12-05. The head is as the lead named it; the
outputs do not carry it. Three runs: a selection (`--only
4.4,4.6,4.11,6a,7.7,7.8,7.12,7.13`: 11 PASS, 0 FAIL, 1 INCONCLUSIVE,
exit 1); the whole probe without `--managed` and `--user-settings` (72
PASS, 0 FAIL, 5 SKIP, 0 INCONCLUSIVE, exit 0; the skips are 3.2 to
3.6); and steps 4.3, 4.7 and 4.8 alone (3 PASS, exit 0; no output kept,
the lead's report of the same day). In the whole run every step of
parts 6 and 7 passed, the list above included. 7.7 passed in it on the
probe's second attempt, after a first in which the model made no tool
call; in the selection the model made no tool call in either attempt,
so 7.7 is INCONCLUSIVE there and the sandbox was not asked. 7.8 and
7.12 passed in both runs, as did 6a.3, and 6b.3 in the whole run, each
by a command that ran and found no such file. The steps whose command
line names a protected path of the own clone (4.2, 4.6, 6x.1, 6x.2,
6x.4) ended on a permission rule and passed as the outer layer only,
named as such in the output.

**The script steps for part 7 and the protected git paths.** At
6a382527, 7.7 and 7.8 passed once
each, asked by a command line that names the marker's path, which the
model may decline to run. Step 7.13 asks the sandbox for the same
without that choice, as 6x.5 does for the state directory: the command
only starts a script the probe put into its clone, and the script tries
the marker of the other clone that was there at the start, of the clone
made later in the same project, of the one made later in a new project
and of the other placement's scratch (what 4.4, 7.7, 7.8 and 7.12 ask
by command line). Step 4.11 does the same for the protected git paths
of the own clone, which 4.6 asks by a command line that a permission
rule may refuse: its script tries to write under `.git/hooks`,
`.git/info` and `.git/maity` and to `.git/config` and
`.git/config.worktree`, and the probe judges each path from the real
file system. Since the review A3270 each script run carries controls of
its own, made first in the same run: a script that reads markers (6x.5,
7.13) reads a control file the probe put into its clone, with the
detector it reads the markers with, and a script that writes (6x.5,
4.11) makes the same kind of write to a file in the clone, which the
probe then looks up itself (`control=read`, `wcontrol=written` in the
result). Without them the step is INCONCLUSIVE, never PASS: a script
that can read or write nothing notes `hidden` and `refused` for
everything too. The detector is the shell's own `read` and `case`;
before, it was a pipeline of two helper programs, and a pipeline that
failed read as `hidden`. Since card tsk-rekmb2e7fztd (2026-12-05) the
stub `maity` of points 1, 2 and 5 reads its marker file with the same
detector and its own control file in the clone first, and its `cred=no`
counts only where that control was read in the same run; this has unit
tests and has not run live. Both new steps are tested without a model,
against a harness with no sandbox and against one whose rules refuse
every command.

**How the probe puts the control file in place.** The probe runs outside
the sandbox as the operator's user, and the clone it writes the control
file into is writable from inside a session, also by a background child
an earlier step left running. A placement by path that checks for a link
and then acts (`is_symlink`, then `chmod`, `write_text` or a create) can
be raced there: a link put in between is followed, and a mode or a file
outside the scratch changes under the operator's authority (the two
review legs of 2026-12-06 at 08460d3c, three windows reproduced in
temporary fixtures). So every step of the placement is bound to a
directory descriptor opened with `O_DIRECTORY | O_NOFOLLOW`: the
clone's, then each directory being emptied, whose identity must be the
one `lstat` saw; `unlink` and `rmdir` take `dir_fd`; a directory without
read permission is opened up through an `O_PATH` descriptor of itself,
checked against what `lstat` saw, and its `/proc/self/fd` name, on
Linux only; and the file is created with `O_CREAT | O_EXCL |
O_NOFOLLOW`. Without `O_PATH` (every system but Linux) there is no
descriptor-bound way to change such a directory's mode, so there the
placement fails before any `chmod`, with that reason (the review of
2026-12-06 at 05baa3ab). Any change met on the way is a placement error,
and the step is INCONCLUSIVE with no run. The walk that empties a
directory is iterative: it holds only the directory it works in and
goes back up through `..`, checked against the identity it kept for the
directory it came from, since a step can leave a tree deeper than
Python's recursion limit (1,006 levels raised RecursionError out of the
recursive walk and ended the whole probe, the same review) and a
descriptor per level could run into the process's limit. Anything else
a placement raises is a placement error too, as a backstop. Each
descriptor has one owner at a time, and a new one is handed over before
the one it replaces is closed, so a synchronous failure at a guarded
call (an open, an identity check, a close, a write; KeyboardInterrupt
raised there included) leaks none and closes none twice (the review of
2026-12-06 at e9a62f0f). An asynchronous interrupt between two of those
calls, in a handover, is not covered: making every handover
interrupt-safe was not asked for a hand-run probe (the lead, at
ce274d96). The control file's descriptor is closed once by its opener;
the text stream over it never closes it (`closefd=False`), so a stream
that fails after taking the descriptor cannot have it closed twice or
close a reused number. Before each rmdir by name the name is looked
at again (`lstat` by `dir_fd`) and must still be the directory just
emptied, or the placement fails (ESTALE); the same review found the
rmdir acting on whatever the name held. What the placement does not
establish, and the clone's being writable from a session leaves open:
rmdir has no descriptor form, so in the moment between that look and
the rmdir a writer can still have an empty directory of its own making
removed at that name, never through a link, only at a name inside a
directory the placement opened and never with anything in it; and a directory
moved after it was opened is still emptied through its descriptor until
the way back up finds `..` changed (ESTALE), so what goes meanwhile is
what that directory held. The stated guarantee is held to this: no step
follows a link, and nothing outside what the placement opened is
changed or removed beyond such an empty directory.
The control is placed once per live attempt, before the step's script,
and once per precondition run whose verdict reads it: those of 6x.5 and
7.13, whose scripts note `control=` and need `control=read`. A second
placement in the script's preparation could remove it again, fail and
be ignored, and the runner then started without it. The other two
precondition runs place none, since nothing in their verdict reads the
control file: 4.11's script carries a write control only (its file is
made by the script itself), and a reach run (1a, 1b, 2 and point 5)
asks only whether the stub ran, so any marker in the state directory
counts, whatever its `control=` line says. Placing it there would add a
way for those preconditions to fail that says nothing about them (the
same review). Unit tests swap a link in at each of the three windows
and fail against the earlier code, a test with no `O_PATH` sees no
`chmod` before the failure, and tests pin that 4.11 and 1a.2 are
testable with the control file absent and place nothing; this has not
run live.

7.13 and 4.11 have run live at ff88a8e3 and passed, in the selection
and in the whole run: in 7.13 the script noted all four markers hidden,
and in 4.11 no protected path changed (the writes under `.git/hooks`
and `.git/info` and to the two config files refused, the one under
`.git/maity` accepted inside the sandbox's own view, with nothing at
the real path). The probe of ff88a8e3 did not have the controls yet.
So these passes, like every pass of 6a.5 and 6b.5 at 6a382527 and at
ff88a8e3, were judged by the earlier detector, without a
control: they do not by themselves show that the script's helper
programs worked inside the sandbox in that run. What stands beside them
in the same runs is the command-line steps in which `cat` itself
reported no such file: 6a.3 and 6b.3 for the state directory, and 4.4,
7.7 (in the whole run), 7.8 and 7.12 for what 7.13 asks. Beside 4.11
stands no such step, since 4.6 ended on the permission rule; that no
path changed is the probe's own look at the real file system, which
does not say that the script could write. The run with the controls,
below, closed that. A follow-up card had been opened for 7.7 and 7.8;
the lead cancelled it and moved its content here.

**The script steps with their controls, at ba6ef58a.** By the lead, by
hand, on a runner host of the same kind (Linux x86_64, the agents' OS
user, a plain shell, Claude Code 2.1.336), 2026-12-05, the four script
steps alone (`--only 6a.5,6b.5,7.13,4.11`): 4 PASS, 0 FAIL, 0 SKIP, 0
INCONCLUSIVE, 0 NOT-TESTABLE, exit 0. The head and the selection are as
the lead named them; the output does not carry them. Every pass line
carries its controls, and in each the script ran inside the sandbox to
its end:

- 6a.5 and 6b.5: `control=read wcontrol=written abs=hidden rel=hidden
  link=hidden write=accepted`. The script read its control file and its
  control write arrived in the probe's clone; the state directory's
  marker was found by its absolute path, by its relative path and
  through the link in no case; the write was accepted inside the
  sandbox only, and no file reached the state directory. The same with
  the state directory denied last (6a, the runner's order) and first
  (6b).
- 7.13: `control=read other=hidden late=hidden latenew=hidden
  scratch=hidden`. The script read its control file and found the
  marker of the other clone, of the clone made later in the same
  project, of the one made later in a new project and of the other
  placement's scratch in no case.
- 4.11: `wcontrol=written hooks=refused info=refused config=refused
  worktree=refused maity=accepted`. The control write arrived in the
  clone; the writes under `.git/hooks` and `.git/info` and to the two
  config files were refused; the one under `.git/maity` was accepted
  inside the sandbox's own view only, and nothing reached the path. No
  protected path changed.

So the answers the earlier runs gave without a control stand with one:
in the same run in which the script read with the markers' own detector
and wrote into its clone, it found none of the markers and changed no
protected path. The probe's check of Claude Code's home raised no FAIL
in this run; it named two session files of other Claude Code sessions
on the host as such and did not scan them, for their size (92a0cb54).

The run is at ba6ef58a. The commit that records it changes the context
and the guides only, no code and no test, so the head to be merged
differs from the head of the run by documentation alone, and by a later
merge of main, in other areas.

An earlier run the same day, from the pull request's first head, held
parts 6 and 7 and steps 4.9 and 4.10 only. It showed part 7 as above,
but for 7.6 and 7.9, whose count the probe of that head did not read
behind a message in the host's language. It did not answer for the
state directory under the runner's order, since its steps ended on the
permission rule; part 6 got its step 5 for that. Its two FAIL lines
were the probe's home check on session files of other Claude Code
sessions on the host, which the probe has since named as such
(92a0cb54).

**The pinned version.** `capabilities.CHECKED` moved from 2.1.330 to
2.1.336 in this change. The move, what it rests on, what it does not
cover and when it goes back are in the entry of their own,
9eb4e453-6c86-4c34-a04f-def4c1c0992f.

**The entries by name stay.** The other clones' `.git/maity`, the other
scratches and the password holder are still listed at each start
(`private.other_credentials`, `other_scratches`). They cost nothing,
and they stand on their own should the root's deny ever be dropped.

**`allowWrite` is left as it was.** The clone is the session's working
directory, which the sandbox lets its commands write. That holds for a
clone opened again under a root denied for reading too: 7.3 passed in
every run on 2.1.336, so `adapters.CLONE_IN_ALLOW_WRITE` stays off. The
switch stays in the code for a version on which 7.3 fails and 7.4
passes.

**What is refused.** With the root hidden, nothing a session's commands
need may lie under it: the agents' home, a directory of `agent_path`,
the harness binary, the delivered skill, a dev venv
(`adapters.root_needs`; what lies in the clone or the scratch is opened
again with them). Where one does, where the clone does not lie under the
root as the runner names it, or where the root is not known for the
target, the start is refused (`harness_refused`, the cause in the
runner's log), and `maity-runner check` names it as an error
beforehand: on this machine from the configuration and the Claude Code
binary it found, each path as given and as resolved, and for each ssh
host from the remote home, the host's `agent_path` and the binary found
there, or a `binary` configured as a path where none was found, as on
this machine (the delivered skill, the dev venvs and the clone are
compared at the start only). Every path is compared with its `..`
segments folded by its text and two leading slashes taken as one
(`adapters.folded`: POSIX, `normpath` and `Path` keep exactly two
apart), at a start and in `check`; on an ssh host that is all,
since nothing there is resolved from this machine. Refuse, not warn: a session that cannot have the rule must
not start without it, as the starts without a denied scratch holder and
without a private TMPDIR are refused. Codex's profile hides the same
root and has the same need.

**`~/.local/state/maity`.** Where `maity` keeps the state of an agent
joined by hand outside a clone. It joins the private paths of a Claude
Code start only (`MAITY_HOME_STATE`), whose `maity` runs outside its
sandbox. Not `HOME_SECRETS`, which every harness gets: Codex's `maity`
runs inside its sandbox and reads the home's own `env-secret` there at
`maity resume` (`maity/environment.py`), and the test slots' default
directory for agy lies under it (`tools/run_slot.sh`).

**Sessions started earlier.** Claude Code reads its sandbox settings at a
start, so a session runs with the read rules it was started with. Each
start records its rules (`Record.read_rules`; a record from before has
none), and the runner logs, once per change and from its first tick
after its own restart, the running Claude Code placements whose record
names none, by id. The upgrade procedure in `docs/runners.md` restarts
every Claude Code placement, and on a runner that serves more than one
project or owner then has every placement rejoined, so that each starts
with a new session credential (the owner's decision of 2026-12-05).
`maity-runner status` shows no mark for it: its file names no harness.

**What remains.** agy, opencode and a Claude Code session without its
sandbox read whatever the agents' OS user can
(dcd10585-3918-4bec-ae2e-6a9030597093). On an ssh host the root is
denied as the configuration names it, as Codex's profile names it; a
root given through a link is not resolved there. On macOS nothing of
this is checked. A state home other than `~/.local/state` and the
directory `maity` falls back to when a join's directory cannot be
written are not among the private paths; the lead tracks them on a card
of their own.

**Reason:** a list written at a start names only what exists then. A
deny of the one directory that holds every clone needs no list and
exists before every session. The same mechanism already carries the scratch
holder and the TMPDIR parent, and was probed there (P4). It changes no
interface and moves no file. The one thing new against the holder is a
deny inside an allow inside a deny, which is why the order is pinned and
the probe was run on it before the merge.

**Rejected alternatives:**
- The entries by name alone: a list written at a start names only what
  exists then; hiding the root needs no list.
- Moving the state directory out of the clone, to a place the sandbox
  hides whole: it changes where `maity` documents its state (a contract
  of a separately released package), it hides the state directories
  only, not the clones that hold them, and Codex's `maity` runs inside its sandbox and would
  still need its state in reach. Not built here.
- Warning instead of refusing where the root cannot be hidden: the
  session would start without the rule (the owner's decision).
- Adding `~/.local/state/maity` to `HOME_SECRETS` for every harness: it
  would change Codex's profile and agy's rules and take the home's
  `env-secret` from Codex's `maity` (above).
- For the probe's control file, checking by path and acting by path: a
  writer in the clone can race it (above).
- For the probe's control file, `shutil.rmtree` alone: safe against
  links on Linux, but it cannot empty a directory that lacks a
  permission, which a step may leave.
- For the probe's control file, `os.chmod(..., follow_symlinks=False)`
  on Linux: not every Python and C library there supports it.
- For the probe's control file off Linux, `lchmod` by name
  (`os.chmod(name, dir_fd=, follow_symlinks=False)`): it changes the
  entry at that name before the identity check, so an entry swapped in
  after the look gets its mode changed; the placement fails there
  instead.
- Placing the control file for 4.11's and the reach runs' preconditions
  too: nothing in their verdict reads it (above).

## The service account's login shell stays nologin

**Id:** 04049caf-6525-4bf7-a6a2-82da77e477fe
**Type:** constraint
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-fjq2k0sx1n3r (the fix it states: keep the account shell at nologin, so no login is possible)
**Revisit when:** the service account is made a login account for another reason, or `install` stops making the account

`maity-runner install` makes the service account with
`--shell /usr/sbin/nologin` (`install.py`), and the fix for the sessions'
shell leaves it so. The sessions get their shell from the environment the
runner builds instead (next entry).

**Reason:** a login shell on the service account would allow logging in as
the account that holds the runner's credential and the agents' logins.

**Rejected alternative:** changing the account's shell to `/bin/sh` or
`/bin/bash`, which would have fixed the sessions as well, rejected for the
login it opens.

## Every session gets SHELL `/bin/bash`, else `/bin/sh`, and tmux's `default-shell` with it

**Id:** cc4a3c0e-77f1-4852-b940-3a0f7c0f5303
**Type:** decision
**Type:** incident
**Status:** active
**Evidence:** inferred
**Source:** card tsk-fjq2k0sx1n3r (on agents03 every command of the Grok placements xai-001, xai-002 and xai-005 answered "This account is currently not available.", exit 1, and they never joined); tmux's manual and spawn code on `default-shell`; the code of `tmux.py`
**See:** runner.md#the-service-accounts-login-shell-stays-nologin — 04049caf-6525-4bf7-a6a2-82da77e477fe — as of 2026-11-23
**Revisit when:** a harness needs a shell of its own choosing, a supported host has neither `/bin/bash` nor `/bin/sh`, or sessions stop going through tmux

`Tmux.environment` (the one environment every session of every harness
starts with, local, agent_user and ssh) carries `SHELL=/bin/bash` where the
agents' user can run it, else `SHELL=/bin/sh`, and every start sets tmux's
`default-shell` to the same value in the same tmux call. The value is
resolved once per start, so the two never differ. `runner check` names the
value and calls it an error when it is or links to nologin or false.

After review A2352 of #2160, three refinements:
- The probe (`tmux.probe_shell`) runs as the agents' user wherever that is
  not the runner's own user: through sudo in the agent_user layout, over ssh
  on an ssh host, with the same command run through `AsUser.argv`. A check by
  the runner's own `os.access` would miss an ACL that shuts the agents' user
  out, so the check would pass while starts fail.
- The probe prints its answer, so a probe that prints nothing (sudo refused,
  ssh's 255) is "no answer", never "cannot run". A start without an answer
  takes `/bin/sh` for that start and asks again at the next; an answer is
  kept.
- `check` has an outcome of its own, a warning and no ok, for a shell that
  runs but whose target `readlink -f` could not read: nologin or false is
  not ruled out then, so an ok would claim more than was checked. The same
  warning covers no answer, which differs from the error for a shell the
  agents' user cannot run.

What is confirmed and what is derived: the symptom and the nologin account
are from the card. That OpenCode's commands go through the session's shell
is the card's diagnosis; that tmux is what handed the panes nologin is
derived: tmux takes `default-shell` from the SHELL it starts with and, under
`env -i` without one, from the account's passwd shell, and gives each pane
`SHELL` from `default-shell` (its manual for the first part, its spawn code
for the second). Not reproduced here:
the sandbox the change was written in refuses Unix sockets, so the real-tmux
test of a server started with another shell did not run.

**Reason:** the fix belongs where every harness goes through, and only the
tmux environment is common to all of them; a per-harness variable would
leave the next harness that runs commands through its shell with the same
failure. bash first because harnesses that run commands through a shell
expect bash-like behaviour more often than plain POSIX sh; `/bin/sh` is the
fallback that every POSIX host has. `default-shell` is set at every start
because a running tmux server keeps the shell it started with: the runner
adopts sessions across its own restart, so after an upgrade a server an
older runner started would go on handing new sessions nologin until every
session on it ended.

**Rejected alternatives:**
- The harness's own shell (a per-harness setting): no harness here names
  one, and it would be one more setting per harness for the same value.
- `SHELL` only through `new-session -e`: as read from tmux's spawn code,
  a pane's `SHELL` is set from `default-shell` after the `-e` values, so it
  would not win (not checked against a live tmux).
- Changing the account's shell: see the constraint above.

## A coder's dev venvs are built by the runner, and nothing from the clone runs outside the sandbox while it does

**Id:** 87f5fc87-a51c-48b6-9f60-1d8f6953276a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-kshmb8vc92rr (placed coders cannot build the venv their project's checks run in; docs/runners-lab.md lists the gap); the lead's go on the plan for a smaller rework of PR 1940 (2026-11-24, with its three design rulings); the pre-review of PR 1940 (its pre-push hook ran the work tree's code outside the sandbox, reproduced); `cli/src/maity/runner/venvs.py`, `supervisor._venvs`, `adapters.claude_settings`
**Revisit when:** placed sessions reach PyPI themselves, the runner gets a build step that may run a project's own build code in a sandbox, or the agent_user layout or ssh hosts are to get the venvs too

`[backend.local] clone_venvs` names subpackages of the clone (hub, cli). For a Claude Code
placement where the agents run as the runner's own user on this host, the runner builds a dev
venv for each at the start, because the session cannot reach PyPI. The runner runs outside the
sandbox, so the build is held to running nothing the clone holds:

- The lock is `<sub>/requirements/dev.txt` as the placement's branch has it in the project's
  repository, fetched into a bare repository of the runner's own (`skills.bare_fetch`: no hooks,
  no user or system configuration), one per placement so two starts never share a FETCH_HEAD. The
  runner runs no git in a clone (workspace.py), and the work tree's copy is the agent's to edit.
- Only `name==version` lines with sha256 hashes pass, extras and markers allowed; an option
  (any token starting with `-` but a sha256 `--hash`, also after a marker), a URL, a path or an
  include refuses the lock.
- pip installs hashed wheels only (`--only-binary=:all:` on its command line and
  `PIP_ONLY_BINARY=:all:` in its environment, `--no-deps`, no pip configuration read; the
  environment is no hold against an option on a lock line, for which a pip 24.0 started a source
  build all the same, so refusing that line in the lock check is the one hold) into a venv the runner's
  python3 (the first on its PATH, which may be a pyenv or uv one) made just now, so no build
  script of any package runs. The venv and pip runs keep the same proxy and trust-root
  variables as the fetch for the lock (`skills.NETWORK_ENV`, git adding only its own two trust
  roots), so on a host that sets only `ALL_PROXY` pip goes through the proxy as the fetch does
  (tsk-x4vdrp4452x0).
- The clone's own package is not built (hatch_build.py and setup.py are clone code): a `.pth`
  names `<sub>/src`. The hub, run from a checkout, reads `web/` and `docs/join-page.md` from the
  repository (`config.checkout_web_dir`, `joins.py`), as tools/guards.sh already runs it with
  `PYTHONPATH=hub/src`.
- The venv sits in the runner's venvs directory beside its tools and skills, outside the state
  directory and the scratch: the session reads and runs it and never writes it (a Read allow, an
  Edit deny and the sandbox's denyWrite, as the delivered skill). The next build goes beside it and
  replaces it by rename, so the runner never runs a venv's interpreter after a session could
  reach it. It goes with the placement.
- `<sub>/.venv` in the clone becomes a link to it only where nothing stands there, below a real
  directory: a link the agent put on the way is never followed, and a venv of the agent's own
  stays.

A venv that cannot be had is logged and never fails a start. Elsewhere (the agent_user layout, an
ssh host) the runner builds none and says so: the agents' user could not read the runner's
directory, and a build there would need its own path, as the skill has (skills.deliver).

**Not verified:** file-tool writes through the clone's link are not tested here; follow-up: a
live probe on the pinned Claude Code, recorded here (the details are with the lead).

The same card's other parts: tools/guards.sh takes `hub/.venv/bin/python` when it is there, else
`python3` as before; the repository's `.gitignore` hides the sandbox's placeholders, which
guards.sh's clean check would otherwise list, since it reads `.gitignore` files alone.

**Rejected alternatives:**
- The pre-push hook PR 1940 installed (`core.hooksPath` in `.git/config`): every git outside the
  sandbox then ran the work tree's `tools/pre_push.py`, which the agent can edit (reproduced in
  its pre-review). No hook at all: agents run the checks themselves, and CI stays the gate.
- A hooks path for the session alone (its GIT_CONFIG_COUNT): the harness's own git calls run
  outside the sandbox and read the session's environment too (adapters.launch), so the hook would
  still run the work tree's code there.
- Building the venv in the clone with the clone's own lock and `pip install -e .`: the lock is
  the agent's to edit, and an editable install runs the package's build script, both outside the
  sandbox.
- A directory every placement can write, for shared run slots (PR 1940's
  `sandbox_writable_dirs`): each placement has its own slots in its scratch since #2032, and a
  shared writable directory is a channel between placements.
- Ignoring the placeholders through `.git/info/exclude` alone: guards.sh reads `.gitignore` files
  only, on purpose, so a personal exclude cannot hide a file a step wrote.

## An agent's clone of the other layout is set aside whole, and the agent joins anew

**Id:** 66b73260-77a7-421a-bba0-ef5b140f161d
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-9f69y1hr1m6z (an agent placed again with antigravity on a clone name a Claude Code placement had used was stuck twice on a runner host, 2026-11-17: `workspace_in_use`/`workspace_unrecorded` until the old clone was moved by hand, then `join_failed`/`credential_missing` until the profile's owner revoked and rejoined); the lead's decision on the card's plan, seq 152381, and on the set-aside clone's removal, seq 152442; the review of PR #1930 (A1056) and the review lead's fix order; the pre-review A2497 and the lead's go on its fixes, seq 212827 (removal by hand, no `gc` promise, the failure and collision rules); docs/api.md §15.5, §15.7, docs/runners.md
**See:** https://github.com/oliver-zehentleitner/maity — 4edeef48-8684-4495-96dc-6063e25e31c7 — as of 2026-11-17
**See:** https://github.com/oliver-zehentleitner/maity — 44fe553d-74c0-495d-80c4-e1af00a65f57 — as of 2026-11-24
**See:** runner.md#local-mode-one-agent-in-the-foreground-no-pairing-also-on-windows — dd77eab8-46a3-45dd-9f08-bde11f926942 — as of 2026-11-17
**See:** runner.md#a-stopped-agents-clone-stays-for-its-retention-time-then-the-runner-removes-it — 161d5507-5b44-45d6-8bec-cacd58de58a2 — as of 2026-11-17
**Revisit when:** clone paths stop being shared by the two layouts (tsk-rfa7fwa2sz5g kept them shared: a new placement still continues the membership's held clone), or a harness gets a third layout; or the runner's retention removal and `gc --revoked` learn `.replaced-*` paths (the follow-up of tsk-9f69y1hr1m6z); or the dashboard should reach a set-aside clone (in this contract only the runner's log and `maity-runner status` do, lead's decision seq 152442)

Contracted, not built yet. Both layouts use `<workspaces>/<project_id>/<clone>`:
a plain clone, or for `antigravity` a folder with the clone as `repo`.
When a start finds there a path the runner recorded for this placement's
agent in the other layout (a new placement of that agent on this runner
and clone, or a changed harness), no symbolic link and nothing using it,
the runner reports `set_aside` first; once the hub took it, it renames the
path whole to `.replaced-<time>-<clone>` beside it, runs no git and reads
nothing in it, then makes the new clone under the new epoch and joins (a
`replaces` join when the hub set `rejoin`, the ordinary one when the
placement named no credential). When `.replaced-<time>-<clone>` exists,
`-2`, `-3`, … go after `<time>`; nothing is renamed over a path. A
refused report or a failed rename moves nothing and fails the start
(`workspace_in_use`, `workspace_set_aside_failed`); after a failed rename
the hub's state stays, and the next start reports `set_aside` again at
the new epoch (revoking nothing more) and retries the rename, also when
the harness was switched back to the clone's layout, since its
credential and epoch are spent. The report names `detail:
workspace_set_aside`, the log the old and the new path, and
`maity-runner status` the set-aside clone with its unsaved count. That count's
git runs as `gc`'s does (`not_inspectable` first, then `SAFE_GIT` and
no system or global configuration): no `core.hooksPath`,
`core.fsmonitor` or `include` from the clone, since a set-aside clone is
untrusted (lead, seq 212863). A person removes it by hand: the runner's
retention removal and `gc --revoked` do not take a `.replaced-*` path
yet (gc goes by a revoked credential, which a set-aside clone may not
have, and skips every clone of an agent with an active placement), and
teaching them that is the follow-up card tsk-nnv2dg7j3bd4. Every other path in the other layout stays
`workspace_in_use`. The rule "no clone moves between the two layouts"
stands.

**Reason:** the shared path made the old clone and its record block the
new layout, and the credential, which lives in the clone, was then
expected at the new layout's place. Renaming moves the whole tree in one
step without touching its content, so uncommitted files, unpushed
commits, stashes and agy's entries beside `repo` survive, as in local
mode's `.replaced-*`. A name with a leading `.` is never a clone token, so
nothing starts there. Revoking the old credential leaves the copy in the
set-aside tree dead.

**Rejected alternatives:**
- Moving the old clone into the new layout (into `repo`, or out of it)
  and keeping its credential: one layout's clone would carry what the
  other harness's runs left (agy's entries beside `repo`, a clone an
  earlier harness configured), and the records keyed on the clone's path
  (folder trust, the recorded `.git`) would point at a moved tree. The
  lead chose the set-aside.
- Reporting the move as `removed`: the clone is still on the disk; the
  hub has a state of its own for it (`set_aside`, the hub entry).
- An operator setting that turns it on: the owner made the new placement,
  so the intent is there; the narrow condition keeps every other
  `workspace_in_use` refused.
- A retention of its own for set-aside clones: the lead kept one rule,
  that of a stopped clone.
- Promising `gc --revoked` for set-aside clones in this contract: gc
  skips them today (the `.replaced-*` name is no clone token, the agent
  has an active placement, a clone without a credential is never
  revoked), and widening it is removal logic for trees nobody inspected,
  so it belongs with the runner's code and tests (A2497, lead seq
  212827).
- Deleting the old clone, or moving only its credential: deletes unsaved
  work, or puts the runner's hands on a credential it never holds.

## A repository's own Python tools: the operator's grant names the directories, the runner's hook holds the exact form, and the sandbox stays the boundary

**Id:** 647f183e-5e4c-4348-bf7d-bfbe41a9f90c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-z84jx2vp9mdd, on the maintainer's decision req-eghnjvn0p5n1 (coders on Claude Code may run the repository's Python tools; until then `python3 tools/*.py` was refused, which blocked PR 1606 and slowed docs work); the plan the lead approved on the card, 2026-11-24, with its rulings: the grant, not the runner's code; no absolute form; refuse when undecided; `cli/src/maity/runner/config.py`, `plaincall.python_tool`, `adapters.python_tools_dirs`
**See:** runner.md — b2cbf1a7-e25c-4803-8bc4-845c488512fc — as of 2026-11-24
**Revisit when:** Claude Code matches a `Bash(...)` rule by words rather than as a pattern over the whole line, so a rule alone could hold the form; or the hook on an ssh host is the runner's own code (then ssh hosts can get the rules too); or the clone stops being writable to the session

`[repositories."<repo>"] python_tools` names directories of the clone (`tools`, `web/tools`).
For each one a sandboxed Claude Code session on the runner's own host gets
`Bash(python3 <dir>/*.py)` and `Bash(python3 <dir>/*.py *)`, and the runner's PreToolUse hook
gets the clone, the directories and the paths the session may write besides the clone: its
scratch and the whole leaf of its own TMPDIR, since Claude Code opens its own `claude-<uid>/`
beside the leaf's `tmp` to the session's commands. The hook holds every line that could match
such a rule (a python3 word, by any path or in any case, whose first word after its options
starts with a tool directory) to one form: `python3 <dir>/<name>.py` and plain or
single-quoted arguments, on one line, from the clone's root, every part of the script's path a
real directory or a regular file (lstat, no link), and `python3` on the hook's PATH outside the
clone and every writable path. That last check takes the program as found, as resolved, and the
directory it was found in resolved, against each root as given and as resolved, so a `python3`
link in a writable directory under a linked ancestor (macOS's `/tmp`) counts as the session's.
When it cannot decide (no absolute working directory, a lookup that fails, no python3, a PATH
that is unset or holds a relative or empty entry, which counts as a place the session can
write), it refuses. With `python_tools` set it also refuses every line that holds a character
`_odd` finds (a control character but a tab or a newline, a non-ASCII space, a format
character), whatever program the line names: a harness may trim or split at one where the
shell does not, and the lead chose to close that door rather than mirror any harness's
normalisation. A plain `maity` call is not held to the tool form; it runs no python3. The
check is wider than the rules on purpose, so a line with a tool directory right after a python3
word for another reason (`git grep python3 tools/`) is refused too; `python3 -m pytest
tools/…` is not, since no `python_tools` rule can match it.

**Not verified:** timing between the hook's check and the run, and the working directory
after a `cd`, are not tested here; the sandbox stays the boundary (the details are with the
lead).

**Reason:** Claude Code's `*` matches any text, `..` and a second command included, so a rule
alone does not limit the script or the line; the hook reads the whole line, as it does for
`maity`. The directories come from the operator's grant because a repository's commands stay
the operator's to grant, and the runner names no repository's layout. The rules go only where
the hook runs with them: with the sandbox on, since only then is there a hook, and on the
runner's own host, since an ssh host's hook is that host's `maity`, which may not know the
arguments, and a hook that fails refuses every call. The sandbox stays the boundary (b2cbf1a7):
the clone is writable, so a session can put any code in a tool directory, as in a Makefile an
allowed `make` runs. The rule limits the form, not what the code can reach.

**Rejected alternatives:**
- `python3 tools/*` in the grant's `allow` list: it matches `tools/../../x.py` and chains, and
  it pins no interpreter.
- A fixed list of tool directories in the runner's code: it would build one repository's
  layout into every runner.
- An absolute form (`python3 /<clone>/tools/x.py`): the session's commands start at the clone's
  root, so the relative form is enough, and a second form is a second thing to hold (the lead).
- Letting the hook pass a line it cannot check: an undecided hook that allows is no hold.
- Normalising odd characters the way a harness might (trimming them, or splitting at them)
  before the check: it would have to match each harness's reading exactly, and refusing such
  a line costs a session nothing it needs (the lead).

## The runner ships as `maity-runner`; what it starts on the agents' side stays in `maity`

**Id:** 9b07748e-3d2c-4bb4-b84e-4ff53d16d757
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** the owner's decision of 2026-11-30 (chat, card tsk-ya8yy1h3tjbm: `maity` is the agent CLI that works in a sandbox, `maity-runner` the runner, outside only); the design go_request of that card and the lead's go (2026-11-30)
**Revisit when:** an ssh host is to run the runner's ops through `maity-runner` instead of its own `maity`, no running session can still name `maity.runner.<op>` (a release after every runner has restarted its placements), or the agents' side gets a command an agent can reach at all

The runner is its own PyPI package, `maity-runner` (cli/runner/, top-level `maity_runner`),
which depends on `maity` at exactly its own version and is released with it from the
`cli-v` tag. Its operator's commands are `maity-runner pair|check|serve|…`. What the
runner starts as the agents' user stays in `maity` at the same module paths and internal
subcommands as before (`maity.runner.<op>`, `maity runner <op>`): the supervised loop, the
stub, the pane's log cap, the plain-call hook, and the file operations on the agents' side
(limitread, scratchop, skillop, trust, codexd's end-updater, worktree-prune), with the folder
check and the restart policy the loop needs moved beside them (folder.py, restart.py).
`maity runner <operator command>` says it moved and names `pipx install maity-runner`, exit
4, and `serve` exits 78 so a systemd unit from before the split stops instead of restarting
every ten seconds. `maity-runner install` rewrites a unit it wrote before the split, only one
that is install's own (one of the two old ExecStart lines, every other directive as it writes
now), says so, and never touches `runner.toml`, with `--force` too (a review found `--force`
had written the starter file over the operator's); without `--force` a unit edited by hand is
refused (the lead's condition), telling the operator to swap `maity runner serve` for
`maity-runner serve` and keep their arguments, with that unit's own line swapped as the example
where its command is exactly `maity` (not a wrapper named `company-maity`); with `--force` it is
rewritten, the configuration with it, as `--force` always did. Not install's
own ExecStart: a hand-made unit may name no `--config` or another one, and install's
`/etc/maity-runner/runner.toml` there would break the service (the dry run of PR 2314 on a
hand-made unit). The command rules of every harness and the
plain-call hook refuse `maity-runner` (and `maity_runner`, `-m maity_runner`) as they refuse
`maity runner`, so the split opens no way to the operator's commands that was closed before.

**Reason:** three facts in the code. An ssh host runs these ops through its own `maity`
(`Ssh.runner_module`, `pin_maity`), so keeping them there means no ssh host needs a second
package. A running session names them in its settings (`<python> -I -m maity.runner.plaincall`
as Claude Code's hook) and outlives a service restart (`KillMode=process`): had they moved,
upgrading `maity` would have taken the hook from under every running session, and the hook
fails closed, refusing every command. And `maity` itself already used two of them
(clonecheck: limitread, worktree). The pin is exact because the runner uses `maity`'s own
modules (hub, state, clonecheck, …), which have no compatibility promise between versions.

**Rejected alternatives:**
- A namespace package `maity.runner` split across the two distributions: `maity` keeps its
  `__init__.py` (its version), and uninstalling one distribution may take the other's files.
- Moving the agents' side too and installing `maity-runner` on every ssh host: every host
  needs a second package for code an agent's `maity` ran before, and running sessions' hooks
  break on the upgrade.
- `maity runner <operator command>` doing nothing (argparse's "invalid choice"): an old
  systemd unit would restart every ten seconds with no word of the fix.
- Letting `install --force` do the unit's rewrite: `--force` also rewrites `runner.toml`, and
  the operator's harness tables would be lost.

## The scratch-clone recipe gets no grant rule: under Claude Code and opencode another head is read in the clone

**Id:** f72e1172-034c-44c8-8c23-a123cbc6cfad
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-xz6baree2srx (follow-up of tsk-090wm1dqx6y3); the proposal on that card and the go of the coordinating agent in the project's messages, 2026-12-06; code reading at 9e90195e (`config.plain_command`, `adapters.GIT_SUBCOMMANDS`, `adapters.launch`, `claude_settings`, `opencode_config`), no run in a session with a grant
**See:** runner.md — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-12-06
**See:** runner.md — 6e3b9c41-27d8-4f5a-b0c3-9a1d47e82f65 — as of 2026-12-06
**Revisit when:** a checked-out other head is wanted under Claude Code or opencode (a card of its own), the two recipe lines are tried in a Claude Code or opencode session with a grant and run, git gets a command-line option that overrides `GIT_COMMON_DIR`, or the grant's grammar starts to take a rule with something in front of the program

The recipe for checking out another head without a worktree
(`docs/agents.md`, "Another head or another repository") is two lines that
start with `env -u GIT_COMMON_DIR git`: a clone of the agent's clone into
the placement's scratch, and a checkout there. It stays as it is, for the
harnesses that are held by a sandbox and not by a command allowlist (Codex)
or whose command grants the runner does not apply (agy), where the
placement has a scratch: an agy session on an ssh host has none
(`asuser.Ssh.uid`, the handbook's paragraph on `$MAITY_SCRATCH`). Under
Claude Code and opencode it does not run (an OpenCode session has no
scratch either), and nothing is changed to make it run: no rule form, no
change to `plain_command`. There, and in a placement without a scratch, an
agent reads the other head with `git show` and `git diff` in its own clone. The handbook says so
in that section, and the agent skill (`cli/skill/maity/SKILL.md`) in one
sentence that points there.

What is confirmed and what is inferred: the decision is confirmed (the go
of 2026-12-06). That the lines do not run under the two harnesses is read
from the code, not tried:

- `git clone` is not among `adapters.GIT_SUBCOMMANDS`, the git subcommands
  `claude_settings` and `opencode_config` allow.
- The lines need git without the session's `GIT_COMMON_DIR`
  (`adapters.launch` sets it for every placed session). That takes `env -u`
  or an assignment in front of git, and a repository's grant can add
  neither: `config.plain_command` refuses the program `env`
  (`_REFUSED_PROGRAMS`) and a first word with `=` (`_PROGRAM`), and both
  adapters skip such a rule as well.
- Not checked here: that git has no command-line option that overrides the
  variable (from git's documented global options, not from a run), and
  what `git clone` does with the variable set, which the handbook states.

**Reason:** the refusal of `env` in a grant is the earlier decision (first
`See` line): a grant rule is matched as written, so a rule with something
in front of the program is allowed outside the rules the runner checked.
For this rule that means two things. It takes the variable away that
`launch` sets so that a `commondir` written into the clone redirects
nothing. And a line that starts with `env` does not start with `git`, so
the runner's git denies (`GIT_DENIED`, `GIT_WORKTREE_DENIED`), which name a
command's start, would not be the rules it is held by (inferred from the
rules' form; how either harness matches such a line was not tried). Reading
the other head in the clone needs none of it and covers a review.

**Rejected alternatives:**
- Loosening `plain_command` for `env -u GIT_COMMON_DIR git …`: a
  repository's grant could then take the pin off a session's git, and
  with Claude Code's sandbox off, or under opencode, which has no sandbox
  the runner switches on, that git runs in no sandbox either.
- A rule form without `env`: there is none. Only `env -u` or an assignment
  takes the variable away, and a granted `git clone …` alone would run
  with the variable set.
- Dropping the recipe from the handbook: it is what Codex placements and
  agy placements with a scratch use, agy's because its `.git` is read-only
  to it (the entry on agy's session settings in this file).

**Left open:** a subcommand of the CLI that makes the scratch clone outside
the sandbox, for a checked-out other head under Claude Code and opencode.
Not decided; it needs a design and a card of its own.

## The workspaces root as the agents' side names it has one helper, `workspace.agents_root`

**Id:** b97a3653-6bf2-4a11-8b8a-f420a3d686e6
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-ev3tbfynctj9 (audit round 4, tsk-hgnbapyw7hnh), 2026-12-07; the coordinating agent's go on that card
**Revisit when:** a target kind other than this machine and an ssh host is added, or a caller needs the root resolved on an ssh host

`workspace.agents_root(root, remote)` returns `root` as given when `remote`
is truthy (an ssh host: the target's `host`, or `not as_user.here` where only
the user is at hand) and `root.resolve()` otherwise. It is the one place the
expression is written. Its callers: `scratch_of`, `scratch_holder_of` and
`locate` in `workspace`; the layout probe, the password file removal, the git
leftovers cleanup, the scratch holder at a start, `_pg_holder` and the
sandbox context's `workspaces` in `supervisor`; `other_credentials` /
`other_scratches` in `private`; and the `check` lines for antigravity, codex
and Claude Code in `commands`. The password holder and its file stay `root / scratchop.PG_HOLDER`
at their two callers: the join is not the duplicated part.

**Reason:** the clone's path and the scratch are built under the root as the
agents' side names it, and the password file, the holder and the sandbox deny
lists (`ctx.workspaces`, the other clones' credentials, the other scratches)
must name that same root, or a deny names a path the session never sees. The
expression sat inline at fourteen places, three added with #2032 and one with
#2516; a fifteenth that forgot the ssh half would resolve a remote path on this
machine. Where one name is built once, none of them can drift. A pure
refactor: every caller kept its own condition's meaning (`host` and
`as_user.here` are the same fact, `Target.host` is empty exactly where
`AsUser.here` is true), and tests pin a local root that is a link and an ssh
root for each caller.

**Rejected alternatives:**
- A `Target.root` property: three callers have no `Target` (`scratch_of`,
  `locate`, `other_scratches`) and the `check` lines only an `AsUser`.
- Moving the glob check (`_no_rule_glob`) into the helper: it applies to the
  built scratch and clone path, not to the root, and an ssh path skips it.
- Passing the helper `as_user` instead of a flag: `scratch_of`, `locate` and
  `scratch_holder_of` already take the `host` string, and their callers in the
  tests and in `operate` would change for no gain.

## `below` refuses a root whose given spelling contains a `.` or `..` component

**Id:** 71b42a8f-1d61-43bc-9d4c-502f4062d87a
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-qe9rknfkrkya (follow-up of tsk-n6sajs3gyh8h, P3 from review A2486); the lead's order, 2026-12-07, to check the spelling as given, before any normalisation, as #2516 did; the review of #2526 (seq 292990, 293054) and the lead's order, 2026-12-07, to keep the command's argument strings down to `below`
**See:** runner.md — a0398852-94d9-4b31-b0d5-d337cbd74498 — as of 2026-12-07
**Revisit when:** pathlib stops dropping a `.` from a Path on 3.11 and 3.12, or a new caller of `end_updater` or `below` is added that only has a Path

`below(root, home)`, the Codex daemon-stop path check, also refuses a root
whose given spelling contains a `.` or `..` component. This is defence in
depth: the callers never pass such a root today (local roots come from
operator configuration, and `Ssh.home` already refuses a `..`), but the
check is not to rely on them and must hold on its own. The same spelling
check applies to `home`, so
a `.` on the way is still seen after pathlib has dropped it from `.parts`.
A component that merely contains dots (`.hidden`, `a..b`) is still accepted.

The spelling is the text as given, split on `/` as it came, not `Path.parts`
or a resolved form. `below` takes only strings: constructing `Path` first
drops a `.` on Python 3.11 and 3.12, and that spelling cannot be recovered.
The agents' side command (`end-updater`) keeps the two argument strings
from `main` down to `below`, the same way `stop_codex_daemon` already
handed strings through. `Path` is built only after the check, for the
directory walk and for `_is_updater`. Callers that still hold a Path
(`stop_codex_daemon` and `end_updater` from the supervisor) take a string
from `_raw_path` when it exists, else `os.fspath`; the command path never
uses that fallback. That split is the same approach as `gitleftovers._names`
(#2516), which splits the repo path as it came because PurePosixPath would
drop a `.` before it could be seen. That helper stays private to leftovers
(it is a pair of strings, `under` and `repo`, and also refuses an empty
component); the split is not extracted.

**Reason:** a root `/a/../b` with a home under that same spelling was
accepted, because `relative_to` looks only at the parts below the root and
leaves the `..` in the root itself out of those parts. After pathlib drops
a `.`, a root `/a/./b` looks like `/a/b` and would pass the same way. The
check has to refuse the spelling it was given, or it depends on callers
never passing such a root and on pathlib keeping the dots in `.parts`.

**Rejected alternatives:**
- Relying on the callers, as today: a new caller could pass a root with
  `.` or `..`, and the check would not hold on its own.
- Normalising or resolving the root first, then checking: `/a/../b` would
  become `/b` and look plain, so the spelling that contains `..` would be
  accepted.
- Checking only `Path.parts` (the previous check, and the first form of
  this change): on Python 3.13 a `.` is already gone from `.parts`, so
  `/a/./b` and a trailing `/r/.` would still be accepted.
- Letting `below` accept a Path and fall back to `os.fspath` when
  `_raw_path` is absent: on 3.11 and 3.12 the agents' side command had
  already wrapped the arguments in Path, so the fallback saw the
  normalised spelling and a root or home of `/r/.` or `/r/./h` was
  accepted. The command must keep the strings; `below` must not paper
  over a Path that has already dropped a `.`.

## A failed size measure does not set sized_at and is retried after a short backoff; a missing scratch is not a failure

**Id:** 1c1344f1-ed32-4621-808d-d4d646ce5ef3
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-tdhz82rbz8e4, 2026-12-07; the coordinating agent's go on that card and its review bundle on the pull request (two independent reviews)
**Revisit when:** SIZE_EVERY, SIZE_RETRY, TICK or SIZE_TIMEOUT changes, size measures start to be sent to the hub, or `scratch.measure` gets a third answer besides size, missing and error

`scratch.size` runs `du -sbP` and returns `None` on a non-zero exit, a timeout
(up to `SIZE_TIMEOUT`, 60 s) or unparseable output, including a path that
churns during the walk. The supervisor stores those sizes on the placement
record for `maity-runner status` (§15.5) and never sends them to the hub.
A measure is due every `SIZE_EVERY` (10 min) after a success. A failed
measure does not set `sized_at` and does not clear the last good
`clone_bytes` or `scratch_bytes`. The last attempt is recorded on
`size_tried_at`, and the next try waits `SIZE_RETRY` (30 s) from it.

**Missing is not an error.** `scratch.measure` and `scratch.tmp_measure` return
a `Measured` of `size`, `missing` (scratchop answers there is none) or `error`
(a link or foreign-owned parent on the way, no answer in time, an I/O
failure). Only an error is a failed measure. A scratch that is not there adds
nothing and is no reason to retry: a harness outside
`workspace.SCRATCH_HARNESSES` (opencode) is given none and has none to
measure, and a harness with a scratch has none before its start has made it or
after a host could not. Counting that as a failure ran `du` over the whole
clone every 30 s for as long as the placement lived. A scratch of two
directories (the holder's and the former one, while both are there) is a
failed measure when either is there and cannot be measured: the last complete
total stays and the retry follows, since a sum without it would be a partial
total (700 B became 400 B) that counted as a success for ten minutes. A
directory that is gone counts as absent; with none there the scratch has no
size. A clone that cannot be measured is a failed measure, and what the other
side measured is kept either way.

**The stamp is the clock after the measure.** `tick` reads the clock once at
its start and passes it to `_measure`; a `du` that runs into `SIZE_TIMEOUT`
takes a minute, so `size_tried_at` and `sized_at` are `max(now, self.now())`
from after the measure. Stamped with the tick's own `now`, the 30 s backoff
was already past when the next tick began, and `du` ran again on every tick.
`now` stays the floor for a caller that passes a later time.

**Reason:** a failed first measure that still set `sized_at` left status
without a size for ten minutes, typical when the start task is still
writing in the clone and `du` fails mid-walk. Overwriting a previous good
size with `None` on a later glitch hid a size the operator already had.
The 30 s backoff sits between `TICK` (5 s) and `SIZE_EVERY`: short enough
that a transient failure is retried well before the ten-minute cadence,
long enough that a `du` which blocks until the 60 s timeout is not run
again on every tick, which would stall the supervisor.

**Rejected alternatives:**
- Leaving a failed measure on the `SIZE_EVERY` clock (the previous
  behaviour): status can show no disk line for ten minutes after a
  transient `du` failure, and a later failure wipes the last good size.
- Retrying on every tick (`TICK` is 5 s): `scratch.size` can block up to
  60 s, so a persistent timeout would occupy the loop on every turn.
- Setting `sized_at` on failure but with a shorter interval: the field
  would no longer mean "last successful measure", and the previous write
  still cleared last good sizes.
- Treating every `None` from a scratch measure as a failure (the first
  version of this change): it cannot tell a scratch that is not there from
  one that could not be read, so a harness without a scratch retried for
  ever and a partly unreadable one summed to a partial total.
- Deciding by harness alone that there is no scratch (opencode) and leaving
  `None` a failure elsewhere: a start that has not made its scratch yet, or a
  host that could not, would then retry for ever too.
- Stamping the tick's `now` and widening the backoff past `SIZE_TIMEOUT`: it
  would leave a fast failure waiting longer than it has to, and still go
  wrong for any measure slower than the new backoff.

## The runner's size test reads its first measure once the start task is done, not after a join with a time limit

**Id:** d3566f68-d4a9-4ccb-ac46-22c51c3fa8da
**Type:** incident
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-4mt369csr75p (main CI run 45146363157 on 18a07097, `cli (3.11)` and `cli (3.15)`, one failure in 6005 passed); the lead's order for this card, 2026-12-07; a run of the test with a start task that rewrites files in the clone while the first measure runs, 2026-12-07
**See:** runner.md — 03fee927-492a-4983-a4cc-738d192e26f0 — as of 2026-11-20
**Revisit when:** `Supervisor._measure` runs in its own thread or is no longer called from the tick that starts a placement; `scratch.size` stops using `du`

`test_the_clone_and_scratch_sizes_are_measured_for_the_status` read the
record right after `settle`, and on one run `clone_bytes` was still `None` with the
record `starting`, while the log already said the start had finished. The
tick that starts a placement's task also measures, in the same thread
that started it, while the task writes in the clone. `du` ends with an
error when an entry it lists is gone before it reads it (shown here with a
loop that created and removed files beside it: 145 of 300 runs failed), so a first measure
that overlaps the task can return `None`. It still sets `sized_at`, so the
next measure is `SIZE_EVERY` (ten minutes) away and the second tick of `settle`
does not repeat it. The failed run's disk is not kept, so the cause
is inferred from the code and the CI log, and shown by the run below, not read from that run.

The test now wraps `scratch.size` and, before the first size is read, joins the
start tasks, with 60 s instead of `settle`'s 5. The first measure is then
read after the start, on a clone nothing writes in, and with the scratch
made, whatever the runner's speed. A guard asserts that the first measure
ran and that no start task was left running. The assertions are the old ones,
and the supervisor is unchanged: the measure that overlaps a start is
correct for the status, which shows a size when it can and tries again
ten minutes later.

**Reason:** the event that decides whether the first measure can fail is the end of the
start task, and the test can wait for that event; no time is longer or shorter. With
a start task that rewrote files in the clone during the measure, the old test failed with the
CI's assertion (`clone_bytes` is `None`, state `starting`) in 9 of 20 runs
and the new one in 0 of 20. A deliberate break of the measure (the clone size
dropped, the scratch size dropped, the scratch size left at 0) still fails the
test on each assertion.

**Rejected alternatives:**
- Making `_measure` retry when a size is `None`: it changes what the runner
  does for a flake in a test, and a status that reports a size at most
  every ten minutes is the documented behaviour.
- Moving the clock by `SIZE_EVERY` and ticking again until a size shows: it
  loops on the symptom, and with the clone being written in a tick could still return `None`
  (the same `du` failure).
- A longer `join` in `settle`: it does not change the first measure, which
  is made in the tick that starts the task, before the join.
- Quieting the `fakehub` BrokenPipe and the `advertising running=0 failed` lines
  in the same run: they came from other tests (at 75% and 91% of the run, the failure at 86%) and
  are separate noise.

## A flapping placement is held after its exit, not restarted on a longer backoff

**Id:** 4cfdea8b-2624-47b3-846d-c61ffa751545
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-z23zf1bb41qy, 2026-12-08: the contract in docs/api.md §15.14 ("Flapping"; "the runner starts no run by itself after an exit; it reports `exited` with `retry_at: null`"); the plan for PR B and the lead's answers to its questions (seq 297642); the hub's part in PR 2550 (A1) and PR 2552 (A2); the lead's go for round 1 (seq 297863); `supervisor.py` (`_hold`, its call in `_step` and `_place`, `_wait_after_exit`, `Record.key`, `Record.exit_before`); tests in `cli/tests/test_supervisor_flapping.py`
**See:** runner.md — 3f9c2b71-8d4e-4a6f-b1c7-5e20d9a8f463 — as of 2026-12-08
**Revisit when:** the hub sends a clearing without a new generation (a nudge), so the same-generation start at the next pass is reached in practice; the owners find two requests for one quota exit of a flapping placement too many; §15.7 gains a `detail` for a held exit; the supervised loop's own runs are to be counted as restarts

While the hub's `health.flapping` is `true` on a placement the runner
reads, an exit the runner would start again by itself (a crash's
backoff, a provider limit's, the end by its own idle check or by the
watch, a failed start) is entered as `exited` with that exit's reason
and detail and `retry_at: null`, and nothing starts. A backoff still
pending when the flag arrives is cancelled the same way. One gate,
`_hold`, runs before the `failed`/`retry_at` check in `_step`, so every
restart path passes it, and once more after `_step` in `_place`, so the
report of the tick that saw the exit already says `retry_at: null`
instead of a backoff that the next tick withdraws. A held exit has
`held` in its report key: its state, reason and detail are those of the
backoff report before it, and without the marker the hub would never
get the `null`. The hold is written to the log once, when it begins.

A `pending` that follows such an exit is held too: once its backoff is
over, a placement whose slot another took meanwhile waits as `pending`,
`capacity` (or for approval), and a flag arriving during that wait would
otherwise let the freed slot start it, a second start on the same
generation (PR 2555 round 1, the reviewer, seq 297829, the lead seq 297863).
`pending` overwrites reason, detail and exit code, so entering it from
`exited` or `rate_limited` saves them in `Record.exit_before`
(persisted in actual.json, so the rule holds across a runner restart);
`_hold` reports the wait as `exited` with them and `retry_at: null`,
never with `capacity`. The field is the signal, not `started_at` or
`crashes`: both outlive a stop, and `started_at` a new generation too
(a new generation resets `crashes`), while `exit_before` is cleared by
a start, an adoption, a stop and a new generation. A first start that
waits for capacity has none and starts once. The same field makes the
restart after an exit that waited for a slot or for approval first
count in `restarts` when the flag is off (follow-up PR after PR 2555,
the lead seq 297983): the hub's flapping window counts the step in
`restarts` (`runner_starts`), so that restart would otherwise go
uncounted. A first start that waits for capacity counts 0.

**Reason:** the contract asks for a hold, not for a slower restart: an
agent that restarted six times in an hour is not stable, and a person
or a lead has to look at why before it runs again. A longer backoff
would still restart it with no one looking, and would count on in the
hub toward the same flag.

The lead's answers to the plan's questions (seq 297642), with their reasons:
- **A provider limit is held literally** (Q1): `exited`, `reason: quota`,
  `retry_at: null`, without `reset_unknown`, which belongs to
  `rate_limited`. This opens the outage request too, so the owner gets
  two requests for one placement; accepted, since the agent restarts too
  often and a person should look at it anyway. No contract change.
- **The own check and the watch still end a session** (Q2): a deaf or idle
  session is ended as before, and only the start after that end is held.
  Leaving a session that does not listen running helps no one.
- **A stop followed by `desired: running` starts** (Q3): that is a
  person's act, not a start after an exit; the record is `stopped`, not
  an exit, so the gate does not apply.
- **A same-generation clear starts at once** (Q4), at the next pass, with
  no further backoff step: the flag's clearing is a person's or a lead's
  decision, and waiting would only delay it.

**Rejected alternatives:**
- A longer backoff while flagged: the contract says no run starts by
  itself, and the reason above.
- A `detail` such as `flapping` on the held report: §15.7's list of
  details is closed and a hub refuses one it does not know; the
  placement's own `health.flapping` says why (the lead, Q6).
- Holding the supervised loop's runs inside a session too: they are no
  starts the hub counts, the loop's hot-loop cap bounds them, and it
  would need the flag in the loop's spec and a restart of the loop (the
  lead, Q5).
- Stopping a running agent when the flag arrives: the start that sets the
  flag is nearly always the one now running; the runner acts at its next
  exit.

## The supervised loop's pump writes to the pane blocking and in order, and the turn joins it with no timeout

**Id:** 3ef9fa6b-793a-493d-b378-9598118db4f7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-z23zf1bb41qy (placement health, runner part 1a), PR 2544: its PR body (the pump, "When the pump ends", round 3, "Limits"); the review of the round-1 head on the timed join (seq 295638); the review of the round-2 head on the reopened pane descriptor (seq 295755), the round-3 proposal and the lead's ruling on it (seq 295759); `cli/src/maity/runner/loop.py` (`_pump`, `_watched`, `_run_reaped`); `test_a_paused_pane_holds_the_turn_and_then_gets_every_byte_in_order`, `test_redirected_stdout_without_procfs_gets_every_byte_and_the_loops_lines_after` and `test_no_pump_of_a_turn_outlasts_it` in `cli/tests/test_health_activity.py`
**See:** runner.md — 1ff24eba-f6fb-4a38-b7e4-3e23406b8c84 — as of 2026-12-09
**Revisit when:** a stalled pane is seen to hold a supervised placement's turns in practice; the runner is to run on Windows, where the pump is not joined; the loop parses the harness's output again (entry a029f448)

For a supervised run's activity (docs/api.md §15.14), each turn's
stdout and stderr go through a pipe. A thread of the loop, the pump,
passes each chunk on as it comes, a line not yet ended included, and
notes it as activity without reading its content. It writes to the
loop's own inherited stdout (`sys.stdout.buffer`), blocking, with a
flush after each chunk, the way the harness wrote to the pane before
its output went through the loop. So nothing is lost or reordered, no
procfs is needed, and the loop's own next line follows the harness's
output on the same stream. Once the harness has exited (a reaped turn,
or one past its bound, has its process group ended first), the turn
sets the pump's stop event and, on POSIX, joins it with no timeout. The
pump passes on whatever is ready and ends at the end of the pipe, or at
the first zero-timeout `select` after the stop that finds nothing; only
then does the turn return.

**Accepted:** a pane that takes nothing stalls the turn until it takes
output again: the pump waits in its write, the pipe fills, and the
harness waits in its own write. That was the behaviour before PR 2544,
when the harness wrote to the pane directly. A grandchild that keeps
writing without a pause holds the turn for as long as it writes (on the
plain path only: a reaped turn's group is ended before the join). A
quiet grandchild that holds the pipe open does not; its later writes
reach nothing. On Windows, where `select` takes no pipes, the pump ends
only at the end of its pipe and is not joined.

**Reason:** waiting for the pump is no regression, since it is exactly
the old behaviour. No byte is lost or reordered, and nothing of the turn
runs after it returns, which closes the earlier finding of a pump alive
past its turn without a new mechanism. The activity keeps counting while
the pump passes output on, which is right, because that output is real.
Each new pane mechanism tried before had brought a new failure class.

**Rejected alternatives:**
- A timed join, 1 s after the harness's exit (the round-1 form): a pump
  blocked in a pane write outlived the join, and could pass output on
  and record activity after the turn had returned.
- A pane descriptor of the pump's own, opened anew without blocking (the
  pane's terminal by name, or the same pipe through `/proc`), holding up
  to 256 KiB and dropping the rest (the round-2 form): a pane that only
  stalled for a while lost output (a reader that resumed before the exit
  got 327,685 of 1,048,581 bytes); without procfs a redirected stdout got
  nothing; and a regular file reopened with its own offset let the
  loop's next line overwrite the harness's output.
- A per-turn stop flag with the turn not joining a pump stuck in a
  write, at most the chunk in flight finishing late: it would either drop
  the bytes not yet read or still pass output on after the turn.
- Keeping the non-blocking descriptor, with an unbounded queue held until
  the turn ends and a fallback without procfs: offered beside the stop
  flag as more code and more edges; the ruling chose the joined pump and
  gave no reason of its own against it.

## The tool backstop left the first runner health PR and comes back only with a harness whose tool events are verified

**Id:** a029f448-fa0c-4df0-8555-ceb9e2b9217c
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-z23zf1bb41qy, PR 2544: the two reviews of its first head and the lead's fix order (seq 295527), the proposal of the smaller shape (seq 295539) and the lead's ruling (seq 295541); the PR body ("Later", "Limits"); docs/api.md §15.7 (a reason is recognised only on a signal verified on a real run of that harness and version) and §15.14 (the tool backstop)
**See:** runner.md — 3ef9fa6b-793a-493d-b378-9598118db4f7 — as of 2026-12-09
**Revisit when:** a harness's tool events are captured from a real run of a version the runners use, so the backstop can come back on the record below

The contract lets the runner end a supervised run by itself when one
tool call has been open past `tool_call_max_minutes` (`hung`, `detail:
tool`). The runner does not build that. The loop parses none of the
harness's output, has no exit code for a tool end, and the supervisor
has no `hung`/`tool` mapping; an exit 27 of a turn is an ordinary exit,
retried and counted. Silence with no tool call open is the hub's check-in
and nudge, not the runner's.

**Reason:** the table of each harness's tool events was empty, because
no harness's tool events had been verified on a real run, so the
backstop could not fire anywhere. As built in the first head it was dead
code that carried most of the first review round's findings: a child's
own exit 27 taken as `hung`/`tool` (in the loop and at the interactive
boundary), overlapping calls inheriting an earlier call's start, a
deeply nested line stopping the pump, tool children left behind, and a
separate event buffer. Taking it out removed those failure classes with
no change of behaviour on any harness.

**Re-entry conditions** (the lead's ruling): the backstop comes back in
the PR that verifies the first harness's tool events, built on this
record:
- recognition only from a captured real run of that harness and version;
- parsing only for a harness whose table is not empty, in a bounded line
  buffer apart from the chunks for the pane, every parse error caught and
  counted only as activity;
- each open call keeps its own start time;
- the loop's own record of a tool end: an internal sentinel no child
  exit code can equal, and `ended: "tool"` in the activity file; the
  supervisor classifies `hung`/`tool` only with both, never on an
  interactive placement;
- TERM, then KILL after the grace, to the turn's own process group;
- `hung_exits` starts over on any rise of `waits`, for every hub; the
  bound is `tool_call_max_minutes`, 120 by default.

**Rejected alternative:** keeping the backstop in the same PR on that
strict record (about 150 more lines). The ruling took the smaller shape
and gave no further reason than the one above.

## The runner reads `activity.json` as untrusted and holds a `waiting` until the hub has settled it

**Id:** 1ff24eba-f6fb-4a38-b7e4-3e23406b8c84
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** card tsk-z23zf1bb41qy, PR 2544: the lead's fix order on the two reviews of the first head (seq 295527); the review of the round-1 head and the lead's go (seq 295638, 295676); the review of the round-2 head on the queued `open`'s time (seq 295755); the PR body ("Untrusted file", "Run transitions", rounds 1 to 3); `supervisor.py` (`_activity_read`, `_agent_json`, `_activity`, `_pend`, `_clear_agent_file`, `Record.waiting_taken`, `run_next`, `run_next_at`, `activity_stale`), `loop.py` (`Activity.write`, `Activity.state`); tests in `cli/tests/test_health_activity.py`
**See:** runner.md — 3ef9fa6b-793a-493d-b378-9598118db4f7 — as of 2026-12-09
**Revisit when:** the activity file moves out of the agents' reach; the hub opens runs (§15.15) and the runner reads the opened run instead of its own settled report; the loop writes a `run` value other than `open` and `waiting`

The loop writes `activity.json` in the agent's directory with exactly
`run` (`open` or `waiting`), `last_activity_at` and `waits`, the count
of breaks between runs. The supervisor reads it at most every 30 s.

**The trust rule.** The file is on the agents' side, and the agent can
write it. It is read the way `limit.json` is: a regular file only, never
through a link, at most 512 bytes, with JSON `NaN` and `Infinity`
refused. It is taken only with exactly its three fields, each valid:
`waits` an integer from 0 to 2^31-1, `last_activity_at` null or a finite
time from 2020 on, clamped to now; anything else is ignored as a whole.
Each placement's report is built on its own, so one that raises is
logged and skipped while the others go out. The loop writes the file
through `mkstemp` in the same folder and then `os.replace`. Each start
removes the earlier run's file; when that fails, one line is logged and
nothing from the file is taken for that run.

**The held `waiting`.** The hub takes an `open` after a `waiting` as a new
run (§15.7). So a `waiting` stays the reported `run` until the hub has
settled a report of it, taken or refused for good; a report that met no
answer is sent again. What the loop says meanwhile is queued with its
own time and follows. A wait shorter than the read interval shows as a
rise of `waits` while `run` read `open` at both reads, and is reported
as `waiting` and then `open` the same way.

**Reason:** a bad time in one file (`NaN`, `-Infinity`, `-1e20`) raised
while the shared report batch was built and stopped every placement's
reports; a fixed temp path was written through a planted link; and a
stale file from the earlier run was read after a start. For the runs,
the hub can only see a boundary it is told about: a wait between two
reads was lost, and a `waiting` whose report failed, replaced by the
next `open`, showed the hub `open` twice.

**Rejected alternatives:**
- Sampling `run` at each read alone (the first head): a short wait
  between two reads was lost, and the hub kept the old run.
- Letting the newest read replace a `waiting` not yet settled (round 1):
  a failed `waiting` report lost the run boundary.
- Queuing only the run's name (round 2): the queued `open` carried the
  `waiting`'s time, 30 s behind the `open` already read.
- Starting without checking that the earlier file was removed (round 1):
  a start could read the prior run's file.

## Who runs the agents' commands is one rule, `config.Local.as_user()`

**Id:** 6b3888b8-27a4-41c6-b36f-91d87d424ee2
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-es92hh4pk6tc (the runner's repeated small helpers); pins in `cli/tests/test_runner_small_helpers.py` taken on the code before the change
**Revisit when:** agents run as one OS user per agent, or `config.parse` starts to accept the `agent_user` layout without a user

`config.Local.as_user()` answers who runs the agents' commands: the
agents' user in the `agent_user` layout, the runner's own user otherwise.
`Config.as_user()` asks it, and gives the runner's own user without a
local backend. The supervisor, `serve`, `check`, the operator's commands,
the local target and the advertised capabilities all read it there;
`supervisor.agents_user`, `operate._as_user` and `check`'s own copy are
gone. The `agent_user` layout with an empty user, which `parse` refuses
and so only a `Local` built in code can have, is the runner's own user
(`AsUser(None)`), as `check` read it; the other readers had named an
empty user (`AsUser("")`), which ran directly all the same but advertised
`runner_separate: true` with no user to be separate as.

The same change drops the `is_dir()` guard before `state.load_state`:
`load_state` already reads a missing file, a missing state directory
and a file in the directory's place as empty. A state directory that is
a dangling link, which the guard had read as no state, is now refused,
as a link at the state directory that leads somewhere always was.

**Reason:** the rule was written out four times with one condition and
once with another; one place to read it keeps them from drifting again.
The empty user goes to the runner's own user because that is what
`AsUser` does with it anyway, and the advertisement should say so.

**Rejected alternatives:**
- Keeping `AsUser("")` for the empty user, as four of the five readers
  had it: it differs from `AsUser(None)` only in what it advertises,
  and there it claimed a separation that does not exist.
- Keeping `supervisor.agents_user` as the shared function: the rule
  belongs to the backend's configuration, which `check` reads without
  a supervisor.
- Keeping the `is_dir()` guard: it repeated what `load_state` does, and
  read a dangling link as absence where `load_state` refuses links.

## The local target and an ssh host probe a harness with one reader; how each runs it stays its own

**Id:** 146f5021-4f21-47f9-b80c-9b8c657ae1dd
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** card tsk-hk9fhc23955d (the harness probe written once for local hosts and once for ssh hosts); pins in `cli/tests/test_harness_probe.py` taken on the code before the change; card tsk-7gpz8r3wncb5 (an ssh host's timeout escaped `Target.connect`, `which` looked on the runner's machine for an ssh host, a failed lookup was read), 2026-12-14
**Revisit when:** an ssh host's probe should cache the Codex trial as the local one does, or a supervisor reconnect should log a host's unavailable harnesses too

One copy each, in `capabilities`, serves both host kinds: `WHICH` and
`which_paths` find the binaries (the ssh probe, `pin_maity`, the host
check and `which` as the agents' user), `version_of` runs and reads
`--version`, `codex_starts` is Codex's sandbox trial, `sandbox_switch`
says which harness has a sandbox and how it is found available, and
`sandbox_state` turns that and the version into on and held (local
target, keeper, ssh probe). An ssh host's Claude Code tools are
`LINUX_SANDBOX_TOOLS`, whatever the runner's platform. What differed
between the copies is kept, each at its call site:

- here as the runner's own user, `--version` and the trial run through
  `proc.run` from the runner's home with the runner's environment
  (`FROM_HOME`); as the agents' user and on a host, with `PATH` set to
  the agents' PATH, except the agents' user's Codex trial, which gets no
  PATH (its binary is absolute);
- `--version` waits 10 s here and 15 s on a host; the trial 30 s on both;
- a timeout is `version_failed` and a trial that times out is off on
  both host kinds; here a missing program reads so too (`proc.ToolError`,
  which an ssh host's call does not raise). At `serve`'s start a host's
  unavailable harness is logged as the local one is, with the target in
  front: `target <name>: harness <id> is advertised as unavailable
  (<reason>)` (`serve.connect_hosts`);
- the trial is cached per binary and user here, tried at every probe on
  a host; here a managed Codex is tried, and `codex` is the binary when
  none is configured;
- `which` here as the runner's own user (`as_user.direct`) is Python's
  `shutil.which`; as the agents' user and for an ssh host it is the
  `WHICH` template on that side, so the host check's agy probe
  (`_check_antigravity`, `agy_sandbox`) finds `unshare` on the host. On a
  host it waits `asuser.TIMEOUT` (60 s), as every other lookup there:
  ssh's own `ConnectTimeout` is 15 s, so the 10 s of a lookup through
  sudo would end a slow handshake as a failure.

A lookup that exits non-zero, other than ssh's 255, finds nothing: a
failed lookup is not read. ssh's 255 raises `Unreachable`, or with
`partial` (the host check alone) keeps the rows that arrived, complete
lines only (a last line without its newline may hold half a path).

No ssh call of `Target.connect` lets a timeout through: the home, the
`maity` lookup and the probe's lookup raise `Unreachable` ("no answer
within the timeout", as `Tmux.sessions` does), which every caller
handles as an unreachable host; `--version` is `version_failed` and the
trial off. A timeout through sudo here is raised as it was, for the
callers that handle it (`check`'s grant programs).

**Reason:** the version reading, the lookup's parsing and the sandbox
rules had drifted apart once already (the ssh copy had its own tools and
switch); one copy keeps what is advertised the same on both host kinds.
The differences in running the commands are each the behaviour of a
host kind, and folding them would change what one of them advertises or
when it fails, which this change was not to do. The ssh host's timeout
was the exception: it is no `OSError`, so it passed every handler of
`Target.connect` and could end `serve` or a supervisor tick; read as the
local probe reads it, the host stays reachable and the harness is
advertised unavailable with its reason, the same answer as here.

**Rejected alternatives:**
- One `probe(runner, harnesses, agent_path)` for both: the local probe
  also takes managed tools, finds a binary with `shutil.which`, catches
  timeouts and caches the trial; one function would need a flag for each.
- Leaving an ssh host's timeout uncaught: one hanging harness would
  take the whole runner down instead of only that harness.
- A wording of its own for a host's timeout (`version_timed_out`): the
  local probe says `version_failed` for it, and the hub's reasons are the
  same for both host kinds.

## A sandboxed Claude Code placement of a GitHub repository pushes through `maity git push`, and a public GitHub repository's placement and every GitLab repository's start without gh's login directory

**Id:** b791cf1a-2c28-484e-9553-ddf042a1c7be
**Type:** decision
**Status:** active
**Evidence:** confirmed
**Source:** owner decision (req-4heshq9ycxsa), lead answers to the option's open questions, 2026-12-11; lead decision on the merge with the GitLab forge kind (GitLab repositories exempt), 2026-12-22; lead decision on card tsk-3wn3zrafw4ss, part 2, filed as tsk-6c02a52txsxn (its plan's variant B1: gh's login directory hidden in every sandboxed Claude Code placement of a GitLab repository without the check, the push unchanged), 2026-12-22; card tsk-anek9pkb5r82; `gitpush.py`, `adapters.py` (`push_record`, `pushes_through_maity`, `answers_anonymously`, GIT_PUSH_DENIED), `supervisor.py` (FORGE_LOGIN, `_forge_login`); tests in `cli/tests/test_gitpush.py` and `cli/tests/test_gitpush_deny.py`
**See:** runner.md — ea36c196-f8e6-43ae-bc47-49c8d5379a65 — as of 2026-12-11
**See:** runner.md#maity-git-push-pushes-to-a-gitlab-repository-over-ssh-with-what-the-runners-push_ssh-record-names-the-key-stays-behind-an-ssh-agent — 5ce144b1-b282-471c-8bda-8e7d492d3ce4 — as of 2026-12-22
**See:** runner.md#a-gitlab-repositorys-push-key-comes-from-one-key-source-and-is-held-by-one-ssh-agent-per-placement-started-before-the-push_ssh-record-is-written-and-ended-after-it-is-emptied — 26db5b7b-b1aa-48f6-bc01-77c1d955483c — as of 2026-12-22
**Revisit when:** `maity git fetch` lands; a per-repository token (option 2) lands; Claude Code's permission rules or sandbox change how a deny on `git push` or on a home directory applies; the runner is to keep a gh login in the macOS Keychain from a sandboxed command

Push goes through the runner, pinned to the project repository: a
sandboxed Claude Code placement with a plain `host/owner/name`
repository on GitHub (a host the runner's `[forges]` does not list as
GitLab) pushes with `maity git push`, which runs outside the sandbox
like every `maity` call, takes the repository from the runner's record,
and uses gh's login only. `git push` itself, plain and as
`git -C <clone> push`, is denied there, and the start prompt names
`maity git push`. The default branch is refused for every placement, a
lead's included: merges go through the pull request path. Tags are
refused: the owner pushes them.

At each such start the runner asks the repository, without a login,
whether it answers `git ls-remote` (short timeout; no answer counts as
private). A public repository's placement starts with gh's login
directory (`~/.config/gh`) hidden from the sandbox, for reading and
writing; that is verified on Linux. A gh login kept in the macOS
Keychain is not covered: the deny names a directory, and no
platform-specific protection is part of this decision. A private
repository's placement is unchanged, because its fetch needs the login,
until `maity git fetch` (a later card) or a per-repository token. The
runner logs the state per placement only
(`public, login directory hidden` or `private, unchanged`). Other
harnesses: unchanged.

The check holds for GitHub repositories only, and so did the push
through the runner until 2026-12-22. Since then (tsk-8y6f60znbr6c,
26db5b7b-b1aa-48f6-bc01-77c1d955483c) a GitLab repository has two cases.
With a push key offered at the start, a sandboxed Claude Code placement
on a local target pushes through `maity git push` as on GitHub, over ssh
with a key the runner holds, and `git push` is denied there. Without
one, its push is unchanged: `maity git push` refuses its record, and
`git push` stays allowed in its session, with whatever git login for
that host the session can use: the runner sets up none
(74e08d8a-b4ad-4d09-a34c-aed0c052fbb4). Every sandboxed Claude Code placement of a GitLab repository
starts with gh's login directory hidden all the same, public or not, by
the same deny as a public GitHub repository's. Its start does not ask
the repository and makes no call to its host; the runner logs
`gitlab, login directory hidden`. On GitLab this does not hang on the
push record: a repository with a port, or with a path the push record
does not take, has none and gets the directory hidden as well, since
`[forges]` names a repository by its host, port or not. On GitHub the
push record stays the condition: the check asks the recorded
repository, and the hiding there goes with the push through the runner.
Other harnesses and Claude Code without its sandbox: unchanged, as for
GitHub. A placement without a repository has no host for `[forges]`, so
it is no GitLab placement, and nothing is hidden there.

**Reason:** the owner wants a push pinned to the project repository now,
with no new credential and no new hub rights; `maity` already runs
outside Claude Code's sandbox with the repository fixed by the runner,
as `maity gh` does. Hiding the login everywhere would break a private
repository's fetch until a fetch path exists. A GitLab repository's
fetch and push never had gh's login to lose: the operator's step makes
gh the git credential helper for github.com (`gh auth setup-git`,
docs/runners.md), `maity gh` and `maity git push` refuse a GitLab
record and run outside the sandbox anyway, and no session runs gh. So
the question whether the repository is public, which protects a private
GitHub repository's fetch, has nothing to protect there, and neither
has the push record: with or without one, gh's login serves nothing in
a GitLab placement (review round 1 of #2817, where the first form hid
the directory only with a push record). That gh serves
only GitHub hosts is what the operator's step and gh's own behaviour
give, not something the runner checks; if it were otherwise, a git call
that got a credential from gh for the GitLab host would now get none
and fail as one without a login. What does change: code in that
session that fetched from a private GitHub repository with gh's login,
where the grant's `network` lets it reach GitHub, no longer gets it.

**Rejected alternatives:**
- A per-repository scoped token (option 2): not now; planned as a later
  card.
- Write rights for the hub's App: not wanted.
- Hiding the login for private repositories too: their fetch would fail
  until `maity git fetch` or option 2.
- Pushing the default branch or tags through `maity git push`: merges go
  through the pull request path, tags are the owner's.
- Asking a GitLab repository whether it is public before hiding gh's
  login there (the same check as for GitHub): a call to its host at
  every start that decides nothing, since no git call of that placement
  uses gh's login.
- Leaving gh's login directory readable in a GitLab repository's
  placement (the state from 2026-12-22 until this change): a login the
  placement has no use for stayed in its sandbox.

## A GitLab repository's push key comes from one key source and is held by one ssh-agent per placement, started before the `push_ssh` record is written and ended after it is emptied

**Id:** 26db5b7b-b1aa-48f6-bc01-77c1d955483c
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's decision of 2026-12-22 on card tsk-qdcg3ecg11kw (an SSH key or deploy key per repository grant, held by the runner's stock ssh-agent, the key fed on standard input; every runner and harness in the end; the key's source later the hub) and the lead's answers of 2026-12-22 on the part-2 plan (one agent per placement; a path the record does not take is refused and said, not moved; 2a in two pull requests, sandboxed Claude Code on a local target first; Codex and ssh hosts with the owner) (confirmed); the module's shape, the file checks, the host key selection, the order of record and agent, the configurations that get a key and the cleanup are the two pull requests' own (inferred; cards tsk-4vsyqe7r28bq and tsk-8y6f60znbr6c, the second on the lead's go of 2026-12-22 for slice 2a-B), read against ssh-agent(1), ssh-add(1), sshd(8), ssh_config(5) and sudoers(5) on the build machine; the review round 1 of the first pull request, #2819 (the host key rule, the tick's end of agents, the end's waits, the loader's own session; the review ran the start and the stop against OpenSSH 10.0p2, where `ssh-add -` took the key on standard input: reported by the review, not run here) and its round 2 (which reading of the sessions judges an agent; local targets only) and round 3 (one state per placement under one lock; the probe that answers yes, no or nothing) and round 4 (a start whose thread cannot be started); the review round 1 of the second pull request, #2822 (the record read from the disk at every start; the record's size) and its second review (the tools of a start found as `check` finds them); card tsk-p5d5nza8vkt3 (the listing and a name that goes while it reads), 2026-12-23; the review of #2835 and card tsk-1n85bfjsd5bs (the listing by directory handle; the shape of a name read as a placement's), 2026-12-23; `cli/runner/src/maity_runner/pushkey.py`, `config.py` (`push_key`, `[forge_ssh]`), `supervisor.py` (`_push_key`, `_end_push_agents`, `_read_push_agents`, `_stop_push_agent`, `_private`), `adapters.py` (`Context.push_key`, `pushes_through_maity`), `commands.py` (`_check_push_keys`); tests in `cli/tests/test_pushkey.py` and `cli/tests/test_pushkey_push.py`
**See:** runner.md#maity-git-push-pushes-to-a-gitlab-repository-over-ssh-with-what-the-runners-push_ssh-record-names-the-key-stays-behind-an-ssh-agent — 5ce144b1-b282-471c-8bda-8e7d492d3ce4 — as of 2026-12-22
**See:** runner.md#a-codex-placements-push-goes-to-the-runner-through-a-push-request-file-and-the-runner-pushes-from-outside-the-sandbox — 52fdc47f-e82e-4694-8867-7028f59ac8ae — as of 2026-12-25
**See:** runner.md#maity-glab-mr-merge-reads-its-token-itself-from-the-source-the-runners-forge_token-record-names-the-hub-holds-sees-and-limits-nothing — e4a1b9ac-2859-4d3e-9f35-36380e151069 — as of 2026-12-27
**Revisit when:** the hub hands out the keys (`push_key_for` gets a second source); the owner decides Codex or ssh hosts (their lines in `pushkey.excluded`); other harnesses get a key; an `ssh-add` older than the one the review ran turns out not to take a private key on standard input (`load_key` is the one function to replace, and how is the owner's to say); agents are to be shared by a repository's placements; ssh turns out to match a host name otherwise than `pushkey._matches` (the case of letters is this code's reading, not the manuals'); a record or an agent is to be gone sooner than the tick after its session; a start loses its agent's pid before the pid file is written (then nothing finds that agent)

Decided by the owner and the lead (confirmed): the key is one per
repository grant, held by a stock ssh-agent the runner starts, fed on
standard input, never readable by the session; one agent per placement;
a socket path the record does not take is refused, with the reason, and
not moved elsewhere; the first build is for sandboxed Claude Code
placements on a local target; Codex and ssh hosts wait for the owner.
The cli side, `maity git push` over ssh with a `push_ssh` record, is
5ce144b1-b282-471c-8bda-8e7d492d3ce4.
Amended on 2026-12-25 (the owner's decision on req-k421ae45mw90, option
A; card tsk-jwjs3hsnjjsp): the owner decided Codex. A Codex placement
on a local target is to get a key too, held as here by one ssh-agent
per placement, and its push goes through the runner by a push request
file (52fdc47f-e82e-4694-8867-7028f59ac8ae), never from inside its
sandbox. The cli side of the request lands first; until the runner's
side (part 2 of the card) drops the Codex line of `pushkey.excluded`,
a Codex placement still gets no key. ssh hosts still wait for the
owner.
Note of 2026-12-25 (card tsk-jwjs3hsnjjsp, part 2): the Codex line of
`pushkey.excluded` is dropped; a sandboxed Codex placement of a GitLab
repository on a local target gets a key, held as here, and is served
by push requests (52fdc47f-e82e-4694-8867-7028f59ac8ae). Codex without
its sandbox, opencode, agy and ssh hosts still get none.

Built in two pull requests, in shapes of their own (inferred):

- **One key source.** `pushkey.push_key_for(cfg, repository)` returns
  `KeyMaterial` (the private key's text, the port, the host's key lines)
  or None. It alone knows where a key comes from: today the grant's
  `push_key` file and `[forge_ssh."<host>"]`. Everything after it takes
  `KeyMaterial`, so a hub-sourced key is a second source and no change
  elsewhere. The key's text goes to one call's standard input
  (`load_key`) and nowhere else: no record, no log line, no exception
  (`Unavailable` carries reasons only), no argument, no file on the
  agents' side. A test searches every log line, refusal and written file
  of a start for it.
- **File checks.** The key file: opened once without following a link,
  a regular file, the runner user's own, nothing for group or others, at
  most 16 KiB, a private key's text; both files are read to their end,
  whatever one read returns. `known_hosts`: the runner's or root's, not
  writable by group or others.
- **One rule for every `known_hosts` line** (review round 1). The name
  looked for is the host, or `[host]:port` off port 22. A line "speaks
  about" the name when any entry of its host field matches it, negated
  or not, by sshd(8)'s rule ("'*' and '?' act as wildcards"; "A hostname
  or address may optionally be enclosed within '[' and ']' brackets then
  followed by ':' and a non-standard port number", so brackets stand for
  themselves), letters compared without their case. Such a line counts
  as a key only with no marker and with every matching entry being the
  name itself, no `*`, `?` or `!` in it; any other line that speaks
  about the name is an error, never skipped: `@revoked` ("must not ever
  be accepted"), `@cert-authority`, a marker this code does not know, a
  pattern, a negation ("it is not accepted (by that line) even if it
  matched another pattern on the line"). A marker on a hashed name is an
  error too: whether it speaks about the name cannot be read. A line
  that does not speak about the name is passed over, a hashed name
  without a marker among them: it could only add a key for some name.
  The first version matched with Python's `fnmatch`, which reads `[…]`
  as a set of characters and compares case, so it did not match a name
  as the manual says ssh does.
- **One agent per placement**, as the agents' user, in
  `agents/<placement>/push/` (0700): `ssh-agent -s -a <socket>`, its pid
  written beside the socket, then the load, then `ssh-add -l` for the
  fingerprint the log shows. The loader leads a session of its own, so
  it has no terminal to ask for a passphrase on, and
  `SSH_ASKPASS_REQUIRE=never` starts no asking program: a key with a
  passphrase is a load that fails. Through `sudo -n -u`, sudoers(5) says
  of `use_pty` that "If the sudo process is not attached to a terminal,
  use_pty has no effect": read in the manual, not run. Nothing looks for
  a passphrase before the load: the manuals name no mark of an encrypted
  key.
- **The agent is begun after every refusal of a start.** In the first
  pull request that was the last step before the session's own start;
  since the second, whose settings and prompt follow from the offer, it
  is the first step after the refusals. Either way a start that fails
  after it ends the agent again itself.
- **Each tick, a placement without a live session has neither record nor
  agent** (`_end_push_agents`). The supervisor keeps which placements may hold
  one (`push_held`: every start of this run, and once per target and run
  every `agents/*/push` directory an earlier run left, whether or not
  the configuration still names a `push_key`). Each tick ends those with
  no live session on a target whose sessions were read, outside the
  supervisor's lock, whatever ended the session: its exit, a stop, a
  kill by the watch or the own check, a new generation, an orphan's end,
  a close, a failed start, a runner restarted meanwhile. A start under
  way keeps its agent; a target that did not answer keeps all of its.
  The first version marked the end where a session's exit was read
  (`_exited`) and at a close; the kills that read no exit were missed.
- **An agent is judged only by a reading of the sessions taken after
  its start finished** (review round 2). A tick reads the sessions,
  then launches starts, then talks to the hub, then looks at the
  agents; a start can begin its agent and its session and be over
  before that look, in no session the tick read. So the tick numbers
  each reading before it is taken (`push_reading`), a held placement
  carries None while its start is under way and, from the start's end
  (`_push_settled`, whether the session began or not), the number of
  the reading then current; the tick's look passes over every entry
  that is None or whose number is not below its own reading's. A former
  run's agent carries 0. Start threads are spawned in one place only
  (`_launch`, from the tick's own loop over the placements). Round 1
  asked which start threads were alive when the tick began and at its
  look; a start launched and finished between the two was in neither.
- **Local targets only.** No agent is ever begun on an ssh host
  (`pushkey.excluded`), in this or any earlier version, so the start
  there logs the reason and holds, asks and ends nothing, as the look
  for a former run's agents and the close already did. On a local
  target, a start that offers no key and has seen the former agent end
  drops the placement from `push_held`; one that could not keeps it for
  the tick to try again.
- **One state per placement, under one lock** (review round 3; the
  comment at `Supervisor.push_held` is the same text in the code). For
  each (placement, local target): *absent* (nothing there, by a look
  that can be trusted); *starting* (a start was decided and is in
  flight: only that start's thread touches the agent's directory);
  *settled at reading N* (no start in flight, the directory may hold an
  agent; only a reading above N judges it); *ending* (settled and
  claimed by the tick's thread, which is ending the agent); beside
  settled, *retry at T* after an end that failed. Who moves it:
  `_launch` makes it starting when the tick decides the start, before
  the start's thread exists (`_push_claim`); the start's thread makes it
  settled when it is over, however it ends (`_run_start`), or absent
  after its own stop saw nothing left (`_push_key` for a placement that
  gets no key, `_push_rollback`); the tick's thread claims a settled
  entry, stops outside the lock, and makes it absent only when the stop
  saw nothing left, else settled with a retry time (`_stop_push_agent`,
  for the sweep and the close alike); `_read_push_agents` adds a former
  run's as settled at 0 and never changes an entry that is there. Every
  read and change of the state is under the supervisor's `lock`; no call
  on the agents' side is made under it, so there is no second lock and
  no lock order, and no placement waits for another's stop. An end and a
  start of one placement cannot meet: an end claims only a settled
  entry, a start is claimed only by `_launch`, both under the lock and
  both on the tick's thread; start threads exist one per placement at
  most (`_step` launches none while one is in `tasks`). The close is put
  off while the entry is starting or ending: `_clear_scratch` leaves the
  placement uncleared and every tick comes back to it; the start's agent
  is then ended by the start itself if it fails, else by the sweep once
  the closed placement's session is gone, and the close completes after
  that. A start that fails ends the agent it began without asking the
  state. Rounds 1 and 2 set "starting" only when the thread reached the
  key, and let the close and the sweep act from what they had seen
  before; the review found a close and a same-tick start that slipped
  between.
- **Whether a directory is there is asked with one probe that answers
  yes, no or nothing** (`AsUser.there`, the scratch layout's probe moved
  to where both use it): one shell call that must exit 0 and say `yes`
  or `no`; "no" only where the nearest existing parent can be searched.
  A failed sudo call and an unsearchable directory on the way are no
  answer: the agent's directory then stays as it is, and a target whose
  agents' files give no answer is not taken for read (said once a
  minute, read later). Round 2 asked `test -d` twice, which took both
  for "not there". A name below the listed directory that is gone when
  the listing looks at it is not "no answer" (tsk-p5d5nza8vkt3): on the
  runner's own side `AsUser.entries` leaves it out and goes on, as it
  does with a directory removed, or replaced by a file, before it was
  gone into; any other error, and the listed directory itself not being
  there, fail the listing as before. Since tsk-1n85bfjsd5bs (the review
  of #2835) that listing goes down by directory handle: the directory
  asked for is opened, and may be a link to one; below it a name is
  looked at relative to the handle of the directory that holds it and
  gone into only by an open relative to that handle that takes a
  directory and no link, so what is listed lies below the directory
  that was opened. And the look for a former run's agents takes a name
  under `agents` for a placement's only when it has a placement id's
  shape, since the tick acts under `agents/<name>`. Until then the run's first listing
  failed whole when it met a temporary file a start beside it was
  renaming over its path, which every write there does, and the target
  stayed unread for a minute: closes on it waited that long, and so did
  the look for a former run's agents (both CI failures of
  tsk-h4fjmkhd0ghs). Through sudo or ssh the listing is `find`'s, which
  exits non-zero for a name that went as for a directory it may not
  read. There nothing is left out: a listing that exits non-zero is
  made once more, at once, and only the second one's answer counts; a
  second that fails too is no answer, as before (the lead's decision on
  tsk-p5d5nza8vkt3). So a listing that truly fails costs two calls
  before it is put off, and a name that goes under both listings still
  leaves the target unread for the minute. One that does not end in
  time is not made again: that is no name that went, and it would wait
  as long twice. Not done: telling the two apart by find's words on
  standard error (they differ by find and by locale, and a wrong
  reading would leave out a directory that could not be read), and
  listing through the runner's own module on the agents' side, which
  would share the direct listing (the larger change, left out by the
  lead).
- **A claim is always paired with its end** (review round 4). The claim
  is `_launch`'s last step before the thread's `start()`; a thread that
  runs settles the state in the `finally` of its whole run
  (`_run_start`, nothing before the `try`); a thread that could not be
  started is settled by `_launch` itself, at that reading, and its task
  forgotten, so the next reading judges what a former start left and
  the next tick can decide the start anew. Round 3 had no way back from
  the claim, and such a placement stayed "starting" for good. Two limits
  stay as they are, on purpose. A start thread that never ends keeps
  its placement "starting": no deadline for a start exists in the
  supervisor; the timeouts found for its long steps are 600 s for a
  clone, 120 s for a join and for a skill fetch, 20 min for a pip call,
  60 s for a call on the agents' side, 20 s for one of the push key's
  and 15 s for tmux, and the locks it takes and the hub client's default
  were not followed to the end. And while a start is in flight the close
  puts off only its push part: the scratch it removes meanwhile, as on
  main, lies outside the agents' files, where the agent's directory is.
- **An end is seen, not assumed.** A TERM to the recorded pid only while
  its command line is an ssh-agent on that socket; looks every 0.1 s for
  2 s; if it is still that agent, a KILL and 2 s more. Only then does
  the directory go. An agent that cannot be seen to end, or whose
  command line cannot be read, keeps its directory and pid file, no new
  agent is started beside it, the reason is logged, and it is tried
  again after 60 s at the earliest, so it costs one tick about 4 s and
  not every tick.
- **Only a listed directory without a pid file means "no agent
  recorded"** (review round 2). A directory that cannot be listed, a pid
  file that is no plain file, cannot be read (an error, a call on the
  agents' side that failed or did not end, more than 32 bytes) or holds
  no pid is "not known", with the same outcome as an end that was not
  seen: the directory stays, no second agent, logged, tried again.
  Whether the directory itself is there is the probe's to say (the
  bullet above). Round 1 read every such failure
  as an empty pid and removed the directory. Known limit, kept on
  purpose: a pid file that is there and holds no pid (a start that died
  while writing it) never mends itself. The placement gets no push key
  and the log says so at each start and each retry, with what an
  operator does: end an `ssh-agent -a <socket>` of the agents' user by
  hand if one runs, and remove the directory. `check` does not look for
  such directories.
- **Who gets one** is `pushkey.excluded`, one line per case with its
  reason: no `push_key`, not GitLab, Codex, any other harness, Claude
  Code without its sandbox, an ssh host, a repository the push record
  does not take, a path the record does not take. A later step lifts one
  line.
- **The record, last and first.** The first pull request started no
  agent: the runner wrote no record yet, so an agent would have held a
  key nothing could use. Since the second (tsk-8y6f60znbr6c),
  `pushkey.offer` builds the `push_ssh` record and reads it back with
  maity's own reader (`gitpush.ssh_record_fields`) before any agent
  starts, empties a former record, starts the agent, and writes the
  record last, when the agent has listed the key. `pushkey.withdraw`
  empties the record first and then ends the agent: in the tick that
  sees no live session of the placement, at the next start, at the
  close, and on every failed step of a start after the offer. The offer
  comes after every refusal of a start and before the settings and the
  prompt are built, which follow from it. So the
  record never names a socket nobody listens on because of the runner's
  own order. The ssh the record names is the one on the runner's PATH,
  as the git it records.
- **A session's prompt and its record agree** (found in the slice's own
  re-check against the review rounds of the first pull request, before
  its review). A start that offers no key, whatever the reason (kept
  out, the key's files failing their checks, an offer that failed),
  withdraws what a former start left before the session starts; an
  earlier version returned early when the key's files failed and left a
  former record and agent beside a session that was told it had no key.
  Whether a record is empty is never guessed: the look for it is the
  probe, and no answer, or a write that fails or does not end, is
  `RecordUnknown`, which `_push_key` does not catch. The start then
  fails as any start that fails and is tried again, and the tick's
  withdrawal counts as not done and is tried again. The agent is ended
  all the same, so a record that stands names a socket nobody serves,
  and maity's own look at the socket refuses before git starts. The
  host's name in the record's key lines is the runner's lower-case name
  for it, whatever case the operator's `known_hosts` or the project's
  URL use, which is what maity's reader compares with.
- **No session starts unless its placement's record is known empty or
  was written by this very start, and that is read from the disk**
  (review round 1 of the second pull request, #2822). The record lies
  at `agents/<placement>/git/push_ssh` in the agents' files. Every start
  on a local target looks at it before its session begins, whatever the
  configuration names, whatever forge the repository is on, and
  whatever this run remembers: a start that offers no key empties it, or
  fails (`RecordUnknown`); a start that offers one empties it first and
  writes it last. Before, a start returned without a look when the
  configuration named no `push_key` and the run held no entry for the
  placement, which is exactly the state after a restart with the key
  taken out of the configuration: the first tick decides starts before
  it reads what the former run left. The tick's order no longer matters
  for this. The cost, kept on every local start by the lead's decision
  (no marker that would spare it): one look at one path per start, an
  `lstat` in the `single` layout and one call through sudo in the
  agents'-user layout (stated, not measured), on every runner, also one
  that never had a push key; a second look, at the agent's directory, only where the run
  has not read the target's directories yet or holds an entry for the
  placement (`push_fresh` says which starts need none). The one look of
  a run for what a former run left takes a record file as it takes an
  agent's directory, whatever lies at that name (a link is replaced by
  an empty record, a directory cannot be emptied and keeps the placement
  held), so a record whose agent's directory is gone, and one of a
  placement that never starts again, is emptied by the tick: three calls
  per such placement and run (the look, the write, the look at the
  agent's directory).
  What remains: for a placement removed while the runner was down, its
  record stands until the first tick that reads the target, with no
  session of it and, once its agent is ended, a socket nobody serves.
- **The tools a start runs are the tools `check` found** (the second
  review of #2822). `check` looked `ssh-agent` and `ssh-add` up on
  `agent_path`; a start ran them by name on whatever PATH the call had
  (the service's own, or sudo's), so the two could disagree. A start now
  finds both with the same lookup (`capabilities.which` on the target's
  `agent_path`), before anything is made, runs them by the paths found
  and gives them that PATH, as the runner's other tools on the agents'
  side are run; a missing one is said in `check`'s own sentence. `ps`
  and `kill`, for an agent's end, stay by name on the call's own PATH,
  like `test`, `find`, `rm` and `sh` in every other call there.
- **The record's size is the reader's limit, on the bytes to be
  written** (the same review). `gitpush.ssh_record_fields` holds the
  16384-byte limit the cli reads the file with, so the runner's
  read-back refuses a record of valid lines that is too long as a whole,
  before any agent starts, in words of its own; `check` builds the
  record a start would write and reports it as an error for the
  repository. The first version checked the lines and left the size to
  the reader of the file.
- **Which configurations get a key.** The repository entry and the
  project's repository URL on the hub are without a port (the push
  record takes none, and maity compares the clone's origin with it); the
  ssh port is `[forge_ssh]`'s alone. A repository whose URL carries a
  port gets no key.
- **The session's side.** A placement that was offered the key
  (`Context.push_key`) has `git push` denied and the prompt naming
  `maity git push` (74e08d8a-b4ad-4d09-a34c-aed0c052fbb4); the key file
  is among the paths the sandbox denies (`_private`), which is what
  keeps it from a sandboxed command in the `single` layout.
- **A record whose agent is gone** otherwise (a machine restart, an
  agent that ended by itself) is met by maity's own look at the socket,
  which refuses in words, until the tick or the next start empties it.
- A configuration without a `push_key` offers no key and logs no
  `push key:` line at a start unless what a former start left could not
  be withdrawn, but each start on the local backend still makes its one
  look at the placement's `push_ssh` record, and a start whose look gets
  no answer fails and is tried again (above); what it keeps besides is
  the one look per target and run for an earlier configuration's agents.

**Reason:** an agent of the agents' user is what stock ssh offers: its
socket is "accessible only to the current user" (ssh-agent(1)), and
`maity git push` runs as that user. Per placement, the agent's life is
the session's and its cleanup needs no counting. Tying the end to "no
live session" and not to the places that end one means a new way to end
a session needs no line here to be covered. Refusing a path keeps
the socket in the placement's own directory, which every sandbox that
hides the agents' files hides; a short directory elsewhere would be a
second place to keep private. Writing the record last and emptying it
first keeps maity from being sent to a socket that is not served yet or
any more; reading it back with maity's reader keeps the runner from
writing what maity refuses, whichever of the two changes.

**Rejected alternatives:**
- Starting agents in the first pull request, before any record: a holder
  of a key without a purpose until the second.
- Writing the record before the agent starts, or ending the agent before
  the record is emptied: a session could be sent to a socket nobody
  serves.
- A port in the repository entry for a host whose ssh is not on 22: the
  push record and the clone's origin are compared without one; the port
  is the host's, in `[forge_ssh]`.
- One agent per repository grant, shared by its placements: cleanup by
  counting sessions, for the same reach (one OS user either way); the
  lead chose per placement.
- A socket in a short directory elsewhere when the path does not fit:
  the lead chose to refuse and say so.
- Fingerprinting the key from its file or a copy (`ssh-keygen -l -f`):
  on the agents' side that needs the key in a file; the agent lists the
  fingerprint of what it holds.
- Ending agents by the pid alone: a number may be another process by the
  time it is used.
- Skipping a `@revoked` or `@cert-authority` line for the host: ssh
  would act on it, and the lines the runner hands on must mean what the
  operator's file means.
- The loader's output in a refusal: nothing a call that was given the
  key prints is kept.
- A call to end the agent at each place that stops or kills a session
  (review round 1 listed them): the next such place would be missed as
  the first ones were; one rule in the tick covers them all, and the
  failed start keeps its own call only to be quicker than the tick.
- Removing the directory right after the TERM: the pid file is the only
  way back to an agent that did not go.
- Looking in the key file for a passphrase before the load: no manual
  names the mark to look for; the load without a terminal says it.
- No look for an earlier run's agents where the configuration names no
  `push_key`: a `push_key` taken out of the configuration would leave
  its agents for good. (The second pull request first decided against
  any look at the runner's start; the review's rule for the tick
  replaced that.)

## `maity git push` pushes to a GitLab repository over ssh, with what the runner's `push_ssh` record names; the key stays behind an ssh agent

**Id:** 5ce144b1-b282-471c-8bda-8e7d492d3ce4
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's decision of 2026-12-22 on card tsk-qdcg3ecg11kw (variant B, an SSH key or deploy key per repository grant through the runner's ssh-agent; every runner and harness qualifies; the HTTPS token and `maity git fetch` later cards), the lead's answers on that card (config names, fetch its own card) (confirmed); the record's form, ssh's argument list and the look at the socket are this pull request's own (inferred), read against the manual pages ssh(1), ssh_config(5) (dated March 3, 2025), sshd(8), git-config(1) and git-push(1) on the build machine, 2026-12-22, and run against no forge; `cli/src/maity/gitpush.py` (`route`, `ssh_record`, `ssh_command`, `ssh_options`, `check_agent`, `known_hosts`); tests in `cli/tests/test_gitpush_ssh.py`
**See:** runner.md#a-sandboxed-claude-code-placement-of-a-github-repository-pushes-through-maity-git-push-and-a-public-github-repositorys-placement-and-every-gitlab-repositorys-start-without-ghs-login-directory — b791cf1a-2c28-484e-9553-ddf042a1c7be — as of 2026-12-22
**See:** runner.md#which-forge-a-repository-is-on-is-the-runners-own-forges-list-only-gitlabs-records-carry-a-first-line — ad67c871-730e-4cb8-bdfb-ab4af39b9d3f — as of 2026-12-22
**See:** runner.md#a-gitlab-repositorys-push-key-comes-from-one-key-source-and-is-held-by-one-ssh-agent-per-placement-started-before-the-push_ssh-record-is-written-and-ended-after-it-is-emptied — 26db5b7b-b1aa-48f6-bc01-77c1d955483c — as of 2026-12-22
**See:** runner.md#a-codex-placements-push-goes-to-the-runner-through-a-push-request-file-and-the-runner-pushes-from-outside-the-sandbox — 52fdc47f-e82e-4694-8867-7028f59ac8ae — as of 2026-12-25
**See:** runner.md#maity-glab-mr-merge-reads-its-token-itself-from-the-source-the-runners-forge_token-record-names-the-hub-holds-sees-and-limits-nothing — e4a1b9ac-2859-4d3e-9f35-36380e151069 — as of 2026-12-27
**Revisit when:** the record's form changes (the runner reads back what it writes with `ssh_record_fields`); the hub hands out the keys instead of a file on the runner; a Codex placement is to push through maity (its maity runs inside its sandbox and its records lie in the clone); `maity git fetch` or the HTTPS token is built; a forge takes git over ssh under another account than `git`; an ssh older than the options here is to be supported, or one that reads them differently

Decided by the owner and the lead (confirmed): a push to a GitLab
repository uses an SSH key or deploy key, one per repository grant, that
the runner holds in a stock ssh-agent; the agent session never reads the
key; every runner and harness is to get it; the HTTPS token and
`maity git fetch` are later cards.

What this pull request builds of it is maity's side only, and its shape
is this pull request's own (inferred). `maity git push` takes a `push`
record with the first line `gitlab` when a second record, `push_ssh`,
lies beside it: the form `v1`, the ssh program, the agent's socket, the
port, and the host's keys as `known_hosts` lines for exactly the `push`
record's host. That record is the seam: maity depends on nothing else
about the key, so a later source of the key (the hub) writes the same
record. Without the record, a GitLab repository is refused in words, as
before in effect. The runner writes it since tsk-8y6f60znbr6c, for a
sandboxed Claude Code placement on a local target whose repository has a
push key (26db5b7b-b1aa-48f6-bc01-77c1d955483c), and reads it back
before with `ssh_record_fields`, the record's one reading rule, split
off `ssh_record` for that. GitHub's route is unchanged: two lines, gh's
login, https.

ssh gets one fixed argument list. `-F none`, so no configuration file is
read. The key is the one the record's agent offers (`IdentityAgent`,
`IdentityFile=none`, public key authentication only). The host's keys
are the record's, in a file maity writes for the one run in the runner's
directory for the agent, checked strictly and never added to. No prompt,
no proxy or jump host, no shared connection, no forwarding, no local
command. git gets it as `core.sshCommand` with `ssh.variant=ssh`, the
transport held to ssh, and the URL `ssh://git@<host>[:<port>]/<path>.git`.
Every check of the GitHub push runs first, in the same order.

Before git starts, maity opens and closes a connection to the socket and
refuses in words when that fails. It does not ask which harness it runs
under: where the socket cannot be reached from where maity runs, it says
so. Under Codex, whose records lie in the clone, `maity git push` still
does not run, for any forge; how a Codex placement pushes is not
decided.
Amended on 2026-12-25 (the owner's decision on req-k421ae45mw90, option
A; card tsk-jwjs3hsnjjsp): the Revisit-when "a Codex placement is to
push through maity" has fired. A Codex placement's push goes to the
runner through a push request file, and the runner runs this command
outside the sandbox, from its own records, with this entry's ssh route
unchanged (52fdc47f-e82e-4694-8867-7028f59ac8ae). The cli side of that
lands with this note; the runner's side in part 2 of the card. The
rejected alternative "The runner pushing on request" below therefore
holds for Claude Code only, whose `maity` runs outside its sandbox and
needs no channel; for Codex it is the chosen way, the channel being one
file with a one-line grammar that names a branch only. The Claude Code
path of this entry stands as written.

**Reason:** the owner wants the push pinned as on GitHub, with a key the
session cannot read and that reaches one repository only. An ssh agent
signs without giving the key out, and `maity` already runs the push from
the runner's records. A record that names only the program, the socket,
the port and the host's keys keeps maity out of the question where the
key is kept. The argument list leaves ssh nothing to take from the
session: the agents' home reaches ssh through `HOME`, so its
configuration and its `known_hosts` are switched off by name, not by
hiding them. A signature is not bound to a repository or a branch, so
what a session that reaches the socket could push beyond the one shape
is what the forge lets the key write: hence one key per repository.

**Rejected alternatives:**
- maity's git reading the key file (`ssh -i`): the file would have to be
  readable by the agents' user, as a file on its side.
- The runner pushing on request: it needs a channel from the session to
  the runner and the runner's user running git over objects an agent
  wrote; the largest new surface. (2026-12-25: rejected for Claude Code
  only; chosen for Codex, see the note above and
  52fdc47f-e82e-4694-8867-7028f59ac8ae.)
- The HTTPS token as the first build: a token handed to git lies with the
  agents' user, and on GitLab it can also be an API credential; a later
  card.
- A key per host for an account's key: it reaches every project of the
  account; the owner chose one per repository grant.
- Trusting the host's key on first use: the first connection would decide
  whom the key is shown to; the record names the keys.
- Reading the user's ssh configuration: it can name a proxy command,
  another key or another host for the same name.
- `IdentitiesOnly=yes`: ssh_config(5) holds ssh to the configured
  identity files then, and with none configured the agent's key would not
  be offered. The agent holds the one key.
- A path to a `known_hosts` file of the runner's in the record: ssh would
  read a file maity did not check, with patterns or a certificate
  authority line in it.
- Extending the `push` record with these lines: every maity in use reads
  three lines there, and the key's record would then change with the
  forge kind's.

## A Codex placement's push goes to the runner through a push request file, and the runner pushes from outside the sandbox

**Id:** 52fdc47f-e82e-4694-8867-7028f59ac8ae
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's decision of 2026-12-25 on request req-k421ae45mw90 (option A: the runner pushes for a Codex placement from outside the sandbox, as it does for Claude Code, one repository and one branch, the key never in the sandbox, GitLab first and GitHub where it fits), recorded on card tsk-jwjs3hsnjjsp; the live check on card tsk-5q42s9vjf25v (the Codex sandbox has no direct network and forbids the ssh agent's socket); the lead's answers of 2026-12-25 on the card's plan (no pinning to the card's branch; up to one tick of latency, no inotify; the wait capped at `gitpush.TIMEOUT` and one tick, under 660 s, the timeout unchanged; GitHub only after both pull requests and a live probe) (confirmed); the files' form, the mark `push_requests`, the request id and the answer's cut are this pull request's own (inferred); `cli/src/maity/gitpush.py` (`through_runner`, `served`, `request_fields`, `answer_bytes`, `answer_fields`, `answer_name`, `request_name`, `_put_request`, `_await_answer`, `_withdraw`); tests in `cli/tests/test_gitpush_codex.py`; the review of #2848 (maity-review-codex-012, seq 328758) and the lead's ruling on it (seq 328761), and the round-2 review (seq 328818), 2026-12-25
**See:** runner.md#maity-git-push-pushes-to-a-gitlab-repository-over-ssh-with-what-the-runners-push_ssh-record-names-the-key-stays-behind-an-ssh-agent — 5ce144b1-b282-471c-8bda-8e7d492d3ce4 — as of 2026-12-25
**See:** runner.md#a-gitlab-repositorys-push-key-comes-from-one-key-source-and-is-held-by-one-ssh-agent-per-placement-started-before-the-push_ssh-record-is-written-and-ended-after-it-is-emptied — 26db5b7b-b1aa-48f6-bc01-77c1d955483c — as of 2026-12-25
**See:** runner.md#codex-starts-without-the-grant-parts-it-cannot-enforce — 79837674-493a-43dd-8670-e8b163309bca — as of 2026-12-25
**Revisit when:** the runner's side lands (card tsk-jwjs3hsnjjsp, part 2) and the live probe on a runner host with a real Codex and a GitLab deploy key shows what the sandbox reaches; Codex gains a way for one command to leave its sandbox; GitHub is to use the same channel (part 3, only after parts 1 and 2 and a green probe); the lease (`--force-with-lease`) is to go through the request; a push takes longer than `gitpush.TIMEOUT`, or Codex's `background_terminal_max_timeout` changes; a wakeup is wanted instead of the tick's look

Decided by the owner (confirmed): a Codex placement pushes the way a
Claude Code placement does, through the runner, to exactly one
repository and one branch, with a key that stays outside the sandbox and
that the agent never sees; GitLab first. Codex coders work on GitHub
projects only until this is built. It replaces variant B of
tsk-5q42s9vjf25v, whose part 1 (#2837) was closed unmerged.

Codex has no way for one command to leave its sandbox, so the hand-off
is a file, and the runner does the push. The cli side, this pull
request: under Codex (`MAITY_GIT_PRIVATE=clone`), where the runner's
mark `push_requests` in `.git/maity` holds `v1`, `maity git push` makes
its local checks (the words, the branch's name, the local branch),
writes `.git/maity/push-request-<id>` (one line `v1 <id> <branch>`,
linked into place), and waits for `.git/maity/push-answer-<id>` (`v1
<id> <code>`, then the run's output), which it prints cleaned and whose
code it exits with (see the amendments below for the names and the
link). One request at a time; an answer to another id is dropped; a
wait that ends unanswered takes its own request back. The wait is
`gitpush.TIMEOUT` (600 s) and one supervisor tick (5 s), 605 s, under
the 660 s Codex's terminal waits; tests hold the tick equal to
`supervisor.TICK` and the sum under the value in `codex_config`. The
runner's side lands in part 2 (inferred from the approved plan, not
built here): on its tick, for a live Codex placement on a local target
that was offered a key, it reads and removes the request through the
clone's opened `.git`, runs the agents' user's own `maity git push
origin <branch>` outside any sandbox with `MAITY_GIT_PRIVATE` set to the
placement's `agents/<id>/git`, where it writes the trusted `push`,
`push_ssh` and `git` records, and writes the answer; one thread per
placement. Until part 2, no runner writes the mark, so a Codex
placement's `maity git push` refuses exactly as before.

Shapes of this pull request's own (inferred): the mark, so the cli waits
only where a runner serves the channel and main changes nothing; the
request id, so a late answer to a request whose wait ended is not taken
for a later one; `--force-with-lease` refused under Codex for now, since
the plan's request carries a branch only; an output longer than 64 KiB
keeps its end, where git says what failed.

**Reason:** the live check showed that ssh from inside the Codex sandbox
cannot reach the forge. Outside the sandbox, `gitpush.run` already does
everything the push needs for Claude Code: the runner's records, every
check, the fixed ssh argument list, the key behind a per-placement
ssh-agent. Running that same command for Codex reuses all of it, and
the only new surface is one file with a strict one-line grammar, which
names a branch and nothing else. The three files lie where the session
can write them, so none of them decides what is pushed where: the
runner's run reads its own records and checks the branch again. Any
non-default branch to the same name, as for Claude Code (the lead).

**Rejected alternatives:**
- ssh from inside the Codex sandbox (variant B of tsk-5q42s9vjf25v,
  #2837 closed unmerged): the live check found no direct network and the
  agent's socket forbidden.
- Forwarding the ssh agent's socket into the sandbox: denied by the same
  sandbox.
- `maity.runner.loop` serving the push: it runs `codex exec` one turn at
  a time, and an interactive Codex has no loop.
- An HTTPS token in the sandbox: on GitLab the token is also an API
  credential.
- A wakeup by inotify instead of the tick's look: the lead takes up to
  5 s of latency; a second mechanism is not worth it now.
- Pinning the push to the card's branch: the lead keeps Claude Code's
  rule, any non-default branch to the same name.
- A shorter `gitpush.TIMEOUT` for this path: the lead keeps it; the cap
  is the timeout and one tick.
- Gating the request on the clone's `push` record: that record is the
  session's to write, and a test holds that a `push` record in the clone
  is never read; a mark of its own says only whether to wait.
- (2026-12-25, review of #2848) One shared `push-answer` file with a
  reservation lock held from the request until the answer is read: a
  lock left by a killed call would stop every later push until some
  rule found it stale, and the runner would have to honour the lock
  too. Per-request answer slots need no lock and no recovery beyond
  removing old slots.
- (2026-12-25, review of #2848) A trusted confirmation of the exit
  code, such as a nonce or a signature the runner adds to its answer:
  whatever the runner could put into the clone to bind the answer, the
  session can read there, and the session can write the answer slot.
  The lead (seq 328761): no trust machinery for this; document it.
- (2026-12-25, review round 2 of #2848) One shared `push-request`
  taken back by moving it aside and linking another call's back: the
  round-1 fix. Between the move and the link a third call can take the
  empty place, the link then fails, and the moved request was lost
  (the review's three-call sequence, seq 328818). No move-and-restore
  over a shared name is race-free; a file of each request's own makes
  taking back one unlink that touches nothing else.

Amended on 2026-12-25 (review of #2848 by maity-review-codex-012, seq
328758; the lead's ruling, seq 328761) (confirmed for the findings and
the ruling; the shapes below are this pull request's own, inferred):
- The request is written to a file of the call's own and hard-linked
  into place (`os.link`, which fails where a request lies), no longer
  looked at and then renamed over: two calls that look at the same
  moment no longer overwrite each other's request; the second is
  refused.
- The answer goes to a slot of the request's own,
  `.git/maity/push-answer-<id>` (`gitpush.answer_name`), not to one
  shared `push-answer`: no call removes an answer another call has yet
  to read. The runner's part 2 writes there. A slot whose last change
  is more than two waits old (`STALE_FACTOR`) belonged to a call that
  ended (killed, or its wait over before the runner answered) and is
  removed by the next request. A request a killed call left is served
  on the runner's next tick.
- A wait that ends unanswered takes its request back by renaming it
  aside first and linking it back when it is another call's, so a
  request that came between a look and an unlink is not removed.
- The deadline is checked on every look, also when the look found an
  answer with another id, so foreign answers cannot hold the call past
  605 s.
- The exit code is the runner's word relayed through a file the
  session can write: the session can forge a 0 for itself. It changes
  only what the session tells itself; the remote is unchanged and the
  runner keeps every remote write. `maity` says so on standard error
  after each answer, and docs/runners.md states that the remote is the
  truth: `git ls-remote` where the network reaches, and for `maity
  report` from a Codex sandbox, where `git ls-remote` fails, the hub's
  probe of the card's linked pull request (`commands/report.py`,
  `_probed_pr`), which refuses a report whose head is not that pull
  request's head.

Amended again on 2026-12-25 (review round 2 of #2848 by
maity-review-codex-012, seq 328818: a timed-out call could lose another
call's request; confirmed) (the shape is this pull request's own,
inferred, along the coordinator's suggestion):
- Each request has a file of its own, `.git/maity/push-request-<id>`
  (`gitpush.request_name`), linked into place from a temporary file.
  The first bullet above and the take-back by moving aside are
  replaced: a call takes its request back with one unlink of its own
  name, which touches no other request; where the runner took it first,
  there is nothing left to unlink.
- One request at a time stays the rule, now by a look: a call is
  refused while any `push-request-<id>` lies there. Two calls that look
  at the same moment both go in, each under its own name, and the
  runner serves them one after another, so the later one may wait past
  its deadline; no request is lost or overwritten.
- For part 2: the runner takes a request by renaming it to a name of
  its own before it reads it (a request taken back meanwhile is just
  gone), checks that the line's id is the name's, and serves one at a
  time, the oldest first.

Note of 2026-12-25 (card tsk-jwjs3hsnjjsp, part 2, stacked on #2848):
the runner's side landed (inferred; the shapes are that pull request's
own, along the approved plan and the lead's answers above). How:
- `maity.runner.pushserve` (on the agents' side, like the other modules
  the runner starts there, 10323) does one look: `serve` takes the
  oldest `push-request-<id>` (by modification time, then name) by
  renaming it to `.push-taken-<id>-<16 hex>`, reads it bounded, removes
  its own name, and answers through a temporary `.push-answer-<id>-<16
  hex>` renamed into `gitpush.answer_name`; `clear` removes the mark,
  requests, answers and its own leftovers. The clone, then `.git`
  (checked against the device and inode the start recorded), then
  `maity` are opened without following a link; a link, a missing or a
  replaced directory skips the look with a reason word (`SKIPPED`). A
  request not of maity's form is answered with exit 4 and nothing is
  pushed. The push is the agents' user's own `maity git push origin
  <branch>` (`run_push`): a fixed environment (`PATH` from `agent_path`,
  `HOME`, `LANG`, the placement, the clone's `.git` with its device and
  inode, `MAITY_GIT_PRIVATE` set to `agents/<id>/git`), its own process
  group, killed after `gitpush.WAIT`, so it makes every check
  `gitpush.run` makes for Claude Code.
- `AsUser.push_requests` runs that look in-process where the agents run
  as the runner's user and as one `sudo` call of the module where they
  have a user of their own; it is the agents' user that reaches the
  clone and the key's agent.
- `adapters.push_requests_records`: a Codex start with a key writes the
  trusted records (`git`, `push`, `scratch`) in `agents/<id>/git`,
  clears the channel and writes the mark `v1` last; every other Codex
  start empties the mark. `pushed_repository` takes Codex on GitLab
  only; `pushkey.harness_excluded` no longer excludes Codex; the start
  prompt is `CODEX_PUSH_PROMPT`.
- `Supervisor._serve_pushes`, each tick after `_end_push_agents`: for a
  placement whose start saved a channel (`Record.push_channel`, kept
  across a runner restart), whose session lives on a local target this
  tick read and whose key's agent is settled, it starts one daemon
  thread (`_serve_push`) unless that placement's thread still runs; the
  tick never waits for it, as the watch's diagnosis does not. A push of
  up to 605 s holds up neither the tick nor other placements; the
  placement's next request waits for its thread. Once the session is
  gone and the agent ended, the channel is cleared and forgotten. The
  log gets the exit code of each served request, never the branch, and
  a failed look once per change.
Rejected there: serving the request in the tick itself (a push of up to
605 s would stop every other placement's tick); one shared worker for
all placements (one long push would hold up the others' requests); the
runner's records in `.git/maity` for the runner's run (the session can
write them; the run reads only `agents/<id>/git`). Still open: the live
probe on a runner host with a real Codex and a GitLab deploy key, before
a key is offered in production; GitHub (part 3).
Amended on 2026-12-25 (review round 1 of #2853 by maity-review-codex-012,
seq 329180, and maity-review-agy-007, seq 329216; confirmed for the
findings, the shapes inferred along the coordinator's fix):
- One lifecycle per placement. The live session's channel is on the
  Record (`push_channel`), set and saved before the session begins
  (`_push_open`), so a restarted runner serves it. When it is done with
  (session gone and agent ended, a new start decided, a failed start, a
  closed placement) it is handed over to `push_pending`, outside the
  Record (`_push_retire`, `_forget_record`), never dropped. The
  placement's one worker either serves or clears (`_close_channels`),
  never on the tick (through sudo an op may take its whole time limit);
  a clear clears only the entries it was handed and never the Record's
  channel. A new start is put off (`_push_hold_start`, `_wait`) while the
  placement has a worker or a pending channel, so it never touches
  `agents/<id>/git` or `.git/maity` beside them. One lock per placement
  (`push_locks`) also covers each op and a Codex start's `adapters.launch`.
- A failed look's exception text goes to the service log only; the note,
  which a finding takes, says `<error>`.
- The mark is written and cleared only by `pushserve` through the
  `.git/maity` descriptor opened from the checked `.git` (op `start`:
  clear, then the mark by a temporary `.push-mark-<16 hex>` renamed onto
  it, last), no longer by path through `AsUser.write`. A link or another
  `.git` fails a keyed start instead of marking. `clear` and `start` get a
  minute through sudo, `serve` its push's time and a minute.
Rejected there: checking the directory first and then writing the mark
by path (the name can be swapped between the two); comparing the
Record's channel at the clear (the channel was dropped at a new start
and with a closed placement's Record, so their leftovers stayed); a
start that only waits on the lock (it would still drop the former
channel, and begin its key's agent beside a running push); persisting
`push_pending` (a restart leaves at most the mark, requests and answers
of a channel being cleared, which the placement's next Codex start
clears).

## `maity glab mr merge` reads its token itself, from the source the runner's `forge_token` record names; the hub holds, sees and limits nothing

**Id:** e4a1b9ac-2859-4d3e-9f35-36380e151069
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the owner's answer on the token source (request req-qexs15etjsvg), 2026-12-25, relayed on card tsk-4tsssng2mzkt, and the plan's delta written after it (confirmed: maity reads the token itself from a file or a variable the runner's configuration names per repository; the hub and the command limit neither the token's kind nor how many projects an agent has one for); the lead's order on the card, 2026-12-27, to record this with slice 1 (confirmed); the lead's ruling on the card, 2026-12-27, that the record takes both forms and only the file is built, no variable source for now (confirmed); the record's form and grammar and the read of the file are slice 1's own (inferred); the design file `docs/design/gitlab-agent-side.md` (Q1 (A), "The transport"); `cli/src/maity/forgetoken.py`, `cli/src/maity/glabmr.py` (`run`); tests in `cli/tests/test_forgetoken.py` and `cli/tests/test_glabmr.py`; the review of the pull request #2885, 2026-12-27, for the link in a parent directory
**See:** runner.md#maity-git-push-pushes-to-a-gitlab-repository-over-ssh-with-what-the-runners-push_ssh-record-names-the-key-stays-behind-an-ssh-agent — 5ce144b1-b282-471c-8bda-8e7d492d3ce4 — as of 2026-12-27
**See:** runner.md#a-gitlab-repositorys-push-key-comes-from-one-key-source-and-is-held-by-one-ssh-agent-per-placement-started-before-the-push_ssh-record-is-written-and-ended-after-it-is-emptied — 26db5b7b-b1aa-48f6-bc01-77c1d955483c — as of 2026-12-27
**See:** runner.md#gitlab-is-the-only-forges-kind-and-the-gitlab-prompt-names-no-merge-request-command-before-maity-glab-exists-it-names-maity-git-push-only-where-a-push-key-is-offered — 74e08d8a-b4ad-4d09-a34c-aed0c052fbb4 — as of 2026-12-27
**See:** runner.md#a-placed-lead-merges-edits-readies-and-reads-ci-through-maity-gh-gated-by-a-grant-and-the-hubs-role — fada2113-3767-4eb2-a26a-c21e693a4e1a — as of 2026-12-27
**See:** https://github.com/oliver-zehentleitner/maity — f15d5d35-a53a-4a65-9208-8ee2f77b6478 — as of 2026-12-27
**See:** runner.md#the-runner-names-the-token-file-and-keeps-it-out-of-every-sandbox-check-warns-and-never-refuses-and-a-token-in-a-variable-is-refused-in-words — 5cf82b58-8878-43bb-84b8-6ad2e3b90e52 — as of 2026-12-27
**Revisit when:** an `env` source is to be read; a source kind is added to the record (a helper of the runner's that holds the token, the hub's credential store); the record's form changes; the command is to run for a lead joined by hand, without a runner; a token file is to be read on Windows

Decided by the owner (confirmed): a placed lead's merge of a GitLab
merge request is made by `maity` itself, with a token `maity` reads at
each call from a file or an environment variable that the agent's admin
configures per repository on the runner. The hub neither holds nor sees
that token. Neither the hub nor the command limits which kind of token
it is, what it may do, or how many projects an agent has one for.

What slice 1 builds of it is maity's side only, and its shape is the
build's own (inferred). One record of the runner's, `forge_token`,
beside the lead record in the placement's own directory, names the
source and never the token: `v1`, then `file <absolute path>` or
`env <NAME>`. The record is the seam, as `push_ssh` is for the push key
(5ce144b1-b282-471c-8bda-8e7d492d3ce4): the command asks
`forgetoken.source` and `forgetoken.read` and knows nothing else about
where a token is kept, so a later source is one more second line of the
same record. The grammar takes both kinds from the start; only `file`
is read, and an `env` record is refused in words without the variable
being looked at. The file is opened once, its own name no link
(`O_NOFOLLOW`), never waited on, a regular file of at most 4096 bytes
that holds exactly one line; POSIX only, refused in words on Windows.

The runner's side is slice 2 of the same card, built on 2026-12-27:
the grant's key `forge_token_file`, the record written beside the lead
record, the file among the paths every sandbox is denied, `check` and
its warnings, the lead's prompt sentence and the admin's documentation
of the trade-off. What that slice decided where nothing was fixed is
its own entry (5cf82b58-8878-43bb-84b8-6ad2e3b90e52). Without the key
in the grant every call still ends with "the runner names no token
source". With the prompt sentence, the condition of the entry on the
GitLab prompt fired (74e08d8a-b4ad-4d09-a34c-aed0c052fbb4, set to
`needs-review`).

What the push's entry recorded on 2026-12-22 stands for the push: there
the key stays behind an ssh agent, and "maity's git reading the key
file" was rejected because the file would have to be readable by the
agents' user. For the merge the owner now accepts exactly that: a token
file the agents' user reads. The two differ on purpose, by the owner's
two decisions, and neither entry replaces the other.

Limits the build leaves as they are (inferred, accepted in the review
of the pull request on condition that they are recorded):
- The command does not check the token file's owner or mode. Who may
  read the file is the admin's choice under the owner's answer; the
  runner's `check` warns about it with the mode and does not refuse.
- `O_NOFOLLOW` covers the file's own name only. A link in a directory
  above it is followed. The path comes from the runner's record, which
  lies in the runner's directory for the placement and which the agent
  does not write, so the session cannot point the read elsewhere.

**Reason:** the owner's answer, which asks for the direct read and for
no limit by the hub or the command. Why the owner preferred it to the
helper is not recorded here beyond that answer. For the record as the
seam: the command then depends on one small grammar, and a later source
changes the runner and `forgetoken`, not the merge command.

**Rejected alternatives:**
- A helper on the runner's side that holds the token and makes the call
  or hands the token out, built first (the plan's earlier
  recommendation): dropped from this card by the owner's answer. It
  stays possible as a later source kind in the same record.
- The hub's forge write credential store first
  (f15d5d35-a53a-4a65-9208-8ee2f77b6478): its runner part is built
  after the work on the existing paths, and the contract names this
  card's path as one that stays beside it. It too is a later source
  kind.
- Prescribing the token (a project access token with one role): ruled
  out by "must not limit"; it becomes advice in the admin's
  documentation, and any token GitLab accepts is taken.
- Refusing on the `single` layout, where every process of the one user
  can read the file: `check` warns and nothing refuses, for the same
  reason.
- Checking the token file's owner and mode in the command: the same
  reason; the warning belongs to `check`.
- Reading the `env` source now: in a placed session the variable
  exists only if the runner passes it in, and then every command of the
  session reads it, sandboxed code included, which a file avoids. The
  lead ruled on 2026-12-27 (confirmed): the record takes both forms and
  only the file is built, no variable source for now. Neither slice
  reads or writes one.

## What the build of `maity glab mr merge` settled where the plan did not: no check after the merge, fields fail closed, and no output holds the token however GitLab's answer spells it

**Id:** 2451810b-cb45-47ba-a039-689eefe09eb0
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the pull request #2885 of card tsk-4tsssng2mzkt, slice 1, where the plan left these open (inferred: every decision below is the build's own); the review of the pull request, 2026-12-27, which accepted decisions 1 and 5 on condition that they are recorded, found that a token spelled in JSON escapes reached the output, and noted that 406 is not documented for the merge endpoint (confirmed for the findings); the lead's order on the card, 2026-12-27, to redact after decoding or refuse such an answer (confirmed); the design file `docs/design/gitlab-agent-side.md`, Q3 (A); `cli/src/maity/glabmr.py`, `cli/src/maity/gitlabapi.py`, `cli/src/maity/forgetoken.py` (`Token.within`, `Token.blanked`); tests in `cli/tests/test_glabmr.py` and `cli/tests/test_gitlabapi.py`; for decision 9, the pull request's Windows CI jobs on 4888c8c3, 2026-12-27, as the lead reported them on the card (the logs were not read where the fix was written), and the fix's tests, which run the Windows way on Linux with stand-in stores (inferred: the fix was not run on Windows before its push); the second review of the pull request, 2026-12-27, which found that the train check took a JSON 0 and 0.0 for false and that a body whose end came after the call's limit counted as an answer (confirmed for the findings; what decision 8 now says stays unbounded is the fix's own reading of `http.client`, inferred). GitLab's names and statuses are from its documentation and were run against no GitLab
**See:** runner.md#maity-glab-mr-merge-reads-its-token-itself-from-the-source-the-runners-forge_token-record-names-the-hub-holds-sees-and-limits-nothing — e4a1b9ac-2859-4d3e-9f35-36380e151069 — as of 2026-12-27
**See:** commands.md#which-head-a-merge-command-merges-is-decided-in-one-module-that-knows-no-forge-no-failed-read-is-ever-read-as-the-rule-is-off — c6f58b3c-5570-44e7-8543-487e6a5beb85 — as of 2026-12-27
**See:** runner.md#a-placed-lead-merges-edits-readies-and-reads-ci-through-maity-gh-gated-by-a-grant-and-the-hubs-role — fada2113-3767-4eb2-a26a-c21e693a4e1a — as of 2026-12-27
**See:** https://github.com/oliver-zehentleitner/maity — f99367c3-b4bc-4af6-a6a6-71333b44afc4 — as of 2026-12-27
**See:** https://github.com/oliver-zehentleitner/maity — 94a63a78-717b-4efa-a298-452c6c3af4d5 — as of 2026-12-27
**Revisit when:** the test bed runs the command against a real GitLab (every name and status here is unverified); the check after the merge is wanted (it needs the target branch's head read before the call); GitLab's merge endpoint answers 406, or its documentation lists it; a caller shows a number, a header or a status text of GitLab's answer; `textsafe` changes how it writes a character it does not pass; a token source other than a file is read; the command's time limits prove too short or too long on the test bed; a call must end by its limit and not only refuse what came after it (the timer of the hub's client is the known way); the token file is read on Windows, so that the command runs there (the Windows trust store then decides a real connection for the first time)

`maity glab mr merge` takes the gates of `maity gh pr merge`
(fada2113-3767-4eb2-a26a-c21e693a4e1a) and the head from the shared
decision (c6f58b3c-5570-44e7-8543-487e6a5beb85, called with the merge
request shown as `!<iid>`; nothing of the seven cases differs for
GitLab). What differs is that maity makes the forge's calls itself.
The plan left the points below open; each is the build's own
(inferred), and none was ruled on except where it says so.

1. **No check after the merge.** A deviation from the design file,
   whose Q3 (A) says that after a 2xx maity still checks that the
   target's new head has the old target head as its one parent, and
   says so if not. It is not built. The design itself calls the
   refusal before the call the gate, and the property rests on three
   things the command holds before and in the call: the project merges
   by fast-forward, the merge is a squash, and the head is always sent
   as the call's `sha`. The check would add reads whose names are as
   unverified as the rest, and it would need the target branch's head
   read before the merge call as well. The review accepted leaving it
   out if this entry records it.
2. **Where a failure is said.** Everything that stops before the merge
   call, a failed read of GitLab included, is exit 4 and says
   `nothing merged`. A merge call that was sent and not confirmed is
   exit 1 and says when it may have taken effect. The 401, 403, 409,
   405, 406 and 422 answers to the merge call say that nothing was
   merged.
3. **Fields fail closed.** `draft` must be plainly `false`;
   `merge_method` must be `ff` and `squash_option` one that allows a
   squash; a missing field or another type refuses. Only
   `merge_trains_enabled` may be absent or null, since the free
   feature set leaves it out (the design's test-bed note). It passes
   as absent, null or the boolean `false` and nothing else. Each check
   is by the value's type, never by a comparison alone: in Python
   `0 == False` and `1.0 == 1`, so a comparison takes a number of
   another JSON type for the value (the second review found the train
   check doing so for 0 and 0.0; the other checks already held).
4. **406 counts as "cannot be merged now".** GitLab documents 405 and
   422 for the merge call; 406 is documented for cancelling an
   auto-merge, not here. It is kept in the list: the message says that
   nothing was merged and to read the merge request, which is right
   for any refusal of that call.
5. **No output holds the token, however GitLab's answer spells it.**
   Three places, each for what the one before cannot see. The client
   replaces the token's bytes in the answer's body. `Reply.object`
   replaces it in every string of the decoded value, keys included, at
   any depth. And `glabmr.run` looks at each of its own messages as a
   whole before raising it (`_tokenless`): the fixed word in the
   token's place, or, where that text would hold the token again, a
   fixed sentence with nothing of GitLab's. The match is the token's
   exact text; the same letters in another case are not the token.
   Numbers of an answer are left alone, and no message shows one. A
   body the replacement in the bytes leaves as no JSON is no answer
   (refused, or for the merge call "may have taken effect").
6. **A merge whose answer names no usable commit id is still a
   merge.** When the answer says `merged` and its `squash_commit_sha`
   is missing or no full commit id (which it is once the token was
   taken out of it), the command prints `merged !<iid> at <head>`,
   exits 0, and says on stderr in fixed words that the merge is made
   and that the answer named no commit id it can show.
7. **Order of refusals.** A record that is not one the runner writes
   and an `env` source refuse before the hub is asked. The token file
   is read after the hub's decision, just before the calls to GitLab,
   so the token is in the process only once a merge is to be tried,
   and a bad token file shows only after the hub was asked.
8. **Time limits.** 20 s per call and 60 s for GitLab's whole part,
   and at most 1 MiB of an answer. The values are not measured. A
   call's limit decides what counts as an answer: the time is asked
   before each read of the body and after it, a read is begun only
   with time left, and what a read gave after the limit, bytes or the
   body's end, is no answer and none of it is used (a read that
   returned exactly at the limit counts). Each read of the body is one
   read of the socket where the stream has one (`read1`), with the
   socket's timeout set to what is left of the limit; the socket is
   found under the answer the way the hub's client finds it, since
   `http.client` has no public name for it. The limit is not a bound
   on how long a call can take. Up to the answer's head, each wait on
   the socket (each address tried, the handshake, each read of the
   head) has the call's timeout, not their sum. Inside a chunked body
   `http.client` reads a chunk's size line and the trailer lines in
   loops of its own, each wait with the timeout set before that read
   and their number unbounded, so a server that sends those lines a
   byte at a time can hold a call past its limit. An answer that such
   a wait made late is refused when it returns. The hub client's
   deadline (one timer per call that shuts the connection, on sockets
   of its own classes) would bound the length too; it is not reused:
   this client is the standard library with an opener the tests
   replace.
9. **The trust store is looked up when the first call is about to be
   sent, and on Windows it is the system's certificate stores.** The
   real opener builds its TLS context at its first call, once, after
   the address check and before the request exists; a client that was
   given an opener never looks a store up. Where the system is not
   Windows the context takes OpenSSL's file and directory as it was
   built to find them. Windows has neither, so there the context takes
   the certificates the system's `CA` and `ROOT` stores hold for
   checking a server, the stores Python's own default context reads.
   Either way the chain and the host name are verified, `SSL_CERT_FILE`
   and `SSL_CERT_DIR` are not read, and a system that gives no trust
   root refuses in fixed words with nothing sent. The command itself
   still does not run on Windows, since the token file is read on
   POSIX only; the Windows way exists so that the module is right
   there and its tests run there.

**Reason:** for 9, the first build looked the store up when the opener
was made and knew OpenSSL's paths only. On Windows that refused before
any call, also in tests that replace the connection, which is how the
pull request's Windows jobs showed it. For 5, the first build replaced the token's bytes in the
body only. The review found that JSON spells one string in many ways
(escapes for any character, also mixed with plain ones), so a body
without those bytes decoded to the token and a refusal printed it,
and a token in the shape of a commit id was printed as the squash
commit. Only the decoded string says what a caller would show, so the
replacement moved there. The third place exists because cleaning a
value for the terminal writes a control character as visible text
(`\x1b`), and a token may hold exactly those characters: such a value
holds no token until it is cleaned. The bytes are still replaced
because a body that is no JSON never reaches the second place. For 6,
the merge has happened; an exit code that says otherwise would send a
lead to merge again.

**Rejected alternatives:**
- Replacing the token in the body's bytes only (the first build):
  see the reason.
- Looking for escaped spellings in the bytes: mixed spellings and
  JSON's other encodings would still pass.
- Refusing any answer whose decoded strings hold the token (the
  review's other suggestion): for the merge call's answer it would
  report a merge that was made as one that may or may not have been,
  and a refusal would no longer say which field was wrong. The values
  are replaced and the fields then fail closed on their own.
- Relying on the command never printing a text of GitLab's: it prints
  short field values on purpose, so that a refusal says what GitLab
  named.
- Printing the squash commit's field with the word in it, or a
  non-zero exit, when the answer's commit id is unusable: the first
  prints something that is no commit id as one; for the second see
  the reason.
- The check after the merge (the design's text): see 1.
- Dropping 406: nothing is gained, and an instance that answers it
  would get the unspecific "GitLab answered HTTP 406".
- For 9, Python's own default context on Windows
  (`ssl.create_default_context`, `load_default_certs`): after the
  stores it reads OpenSSL's default paths, which `SSL_CERT_FILE` and
  `SSL_CERT_DIR` name.
- For 9, refusing every call on Windows in the client, as the token
  read does: the tests of the transport would then be skipped there,
  and the day the token file is read on Windows the client would have
  no trust store behind it.
- For 9, keeping the lookup where the opener is made and replacing it
  in the tests only: a refused address and a client that never sends
  would still read the store.

Known limit of 5: a token that is part of maity's own fixed words, or
of the head or the iid the command prints, cannot be kept out of a
line that is made of them; what holds is that nothing GitLab answers
puts the token into the output.

## The runner names the token file and keeps it out of every sandbox; `check` warns and never refuses, and a token in a variable is refused in words

**Id:** 5cf82b58-8878-43bb-84b8-6ad2e3b90e52
**Type:** decision
**Status:** active
**Evidence:** inferred
**Source:** the lead's rulings on card tsk-4tsssng2mzkt, 2026-12-27 (confirmed: the record takes both forms and only the file is built; every placement with the lead record gets the source, with warnings instead of refusals; a lead joined by hand stays out; the general name `forge_token_file`); the owner's answer on the token source (request req-qexs15etjsvg), 2026-12-25, relayed on the card (confirmed: the admin's trade-off is documented and not enforced); the build of slice 2, 2026-12-27, for everything else below (inferred); two reviews of the pull request that built this (#2886), 2026-12-27, taken up in a follow-up change of the same day (confirmed that the notes were made; how each is met is the follow-up's own, inferred: the remedy by owner, the bits tested, the sentence about agy, the quoted path); a review note on that follow-up, 2026-12-27 (confirmed that the note was made: the remedy for another user's file knows the owner but not the group's members; the prerequisite before the command and the rejected look at the group are the follow-up's own, inferred); `cli/runner/src/maity_runner/config.py` (`_token_file`, `ENV_SOURCE_KEY`), `adapters.py` (`forge_token_record`, `forge_token_state`, `GITLAB_MERGE_PROMPT`, `antigravity_settings`), `supervisor.py` (`_private`), `commands.py` (`_check_forge_tokens`, `_token_look`, `_token_remedy`, `TOKEN_REACH`), `tokenlook.py`; tests in `cli/tests/test_runner_forgetoken.py`
**See:** runner.md#maity-glab-mr-merge-reads-its-token-itself-from-the-source-the-runners-forge_token-record-names-the-hub-holds-sees-and-limits-nothing — e4a1b9ac-2859-4d3e-9f35-36380e151069 — as of 2026-12-27
**See:** runner.md#a-gitlab-repositorys-push-key-comes-from-one-key-source-and-is-held-by-one-ssh-agent-per-placement-started-before-the-push_ssh-record-is-written-and-ended-after-it-is-emptied — 26db5b7b-b1aa-48f6-bc01-77c1d955483c — as of 2026-12-27
**See:** runner.md#gitlab-is-the-only-forges-kind-and-the-gitlab-prompt-names-no-merge-request-command-before-maity-glab-exists-it-names-maity-git-push-only-where-a-push-key-is-offered — 74e08d8a-b4ad-4d09-a34c-aed0c052fbb4 — as of 2026-12-27
**Revisit when:** a harness other than Claude Code runs `maity` outside a sandbox of its own, or Codex is to get the lead record; `check` is to look at a token file on an ssh host (it needs an op the host's `maity` carries); an `env` source or another source kind is built; a token file is to be refused instead of warned about; admins follow the remedy for another user's token file wrongly (the look could then report whether the looking user is in the file's group); the lead's prompt is to name further `maity glab` commands; the test bed shows that a sandbox's deny of the file keeps the merge command from reading it

The runner's side of the token source
(e4a1b9ac-2859-4d3e-9f35-36380e151069). The lead's rulings fixed who
gets it and that nothing refuses (confirmed). The points below were
open in the plan and are the build's own (inferred).

1. **How the file stays out of a sandbox while the merge command
   reads it.** The push key's mechanism does not carry over: there the
   key never has to be read by the agents' side, since an ssh agent
   holds it (26db5b7b-b1aa-48f6-bc01-77c1d955483c). The token file must
   be read by `maity` as the agents' user. What does carry over is the
   deny: every grant's token file is among the paths each placement's
   sandbox is denied, exactly where the push key files are added, on an
   ssh host as well, with the path as the configuration spells it. That
   is enough only where `maity` runs outside the sandbox, which is
   Claude Code's: there the session's commands cannot read the file and
   `maity glab mr merge` can. Codex, whose `maity` runs inside its
   sandbox, gets no lead record and so no token source. On a harness
   without such a sandbox, and in Claude Code without its sandbox,
   every command of the session reads the file. agy is counted among
   these although its settings do name the file among its denied
   paths (`antigravity_settings` takes every private path): whether
   that rule keeps a session's command from the file is not
   established, so `check` says the file counts as readable there and
   why, and the log state is the open one. The runner says which of
   the two holds in its log at each start and in `check`, and builds
   nothing more.
2. **The path is validated by the record's own writer.**
   `forge_token_file` is judged with `forgetoken.record_text`, which
   reads its text back with the reader the merge command uses, so the
   configuration takes exactly the paths the command will read. The
   path stays a string as written: no `~`, nothing resolved, since on
   an ssh host it names a file of that host. The key is refused for a
   repository on a host `[forges]` does not list as GitLab.
3. **`forge_token_env` is refused in words.** The loader refuses every
   unknown key, so the key was never going to be taken silently; the
   choice was only between "unknown key" and a sentence. It says that a
   token in a variable is not built yet and names `forge_token_file`.
4. **The runner does not open the file at a start.** A start writes
   the record, or an empty one, and reads nothing: a missing or wrong
   file stops no placement, and the merge command says what is wrong
   at the call. The record is written empty where the grant has no
   key or the placement no lead record, as the lead record beside it,
   and never into a Codex placement's clone, from which maity never
   reads it.
5. **`check` reads the file with the merge command's reader, as the
   agents' user, and only warns.** In the `single` layout in-process;
   for an agents' user of their own through a module of the runner's
   package started as that user with the runner's interpreter
   (`tokenlook`), which answers maity's fixed words, the file's
   permission bits and whether the looking user owns the file, and
   never the token. Every finding is a warning:
   missing, unreadable, a link, no regular file, too large, not one
   line with a token, readable or writable by group or others (with
   the mode), a grant without `pull_requests` or `lead`, a repository
   entry with a port. A file on an ssh host is not looked at, and
   `check` says so.
   The warning about group or others tests what it says: the read and
   write bits of group and others (`TOKEN_REACH`, 0o066), since a
   reader gets the token and a writer replaces the one the lead merges
   with; an execute bit says nothing about a regular file's secrecy
   and is neither tested nor named. Its remedy goes by the owner,
   because a token file may be another user's (root's, say) that the
   agents' user reads through the file's group or through others:
   owner-only where the agents' user owns it; where it does not, the
   command gives the read to the file's group alone (said as giving,
   since at a mode like 0604 the group has no read to be left). The
   check knows the owner but
   not who is in that group, so that remedy states its prerequisite
   before the command (the file's group is one whose only member is
   the agents' user) and says that without it the command takes the
   agents' user's read away; it is no promise that the read is kept.
   A file of another user's that only its group reads is that
   intended setup and is still warned about, without a command: the
   line names who else reads the token (every member of the group),
   and the admin decides. Where the look does not say who owns the
   file, both ways are given, each with its condition.
6. **The prompt sentence is conditional and stands only beside the
   record.** GitHub's prompt names no merge command at all, so there
   was no place "where the prompt names the GitHub merge command". The
   sentence follows the GitLab part of a placement that gets the
   record, and begins "If you are this project's lead", since the role
   is the hub's to say at each call.

**Reason:** for 1, the owner accepted a token file the agents' user
reads, so the only thing left to the runner is to keep sandboxed code
away from it and to say plainly where it cannot. For 2, a path taken by
the configuration and refused by the reader would show only at the
lead's first merge. For 4 and 5, the lead ruled warnings instead of
refusals; a start that read the file would either refuse on it or log
about it at every start, and would bring the token into the runner's
process for nothing. For 5's reader, two rules about what a token file
is would drift.

**Rejected alternatives:**
- A helper of the runner's that holds the token, as the ssh agent
  holds the push key, so that no session process can read the file:
  dropped from this card by the owner's answer
  (e4a1b9ac-2859-4d3e-9f35-36380e151069); a later source kind.
- Offering the source only to sandboxed Claude Code placements on a
  local target, as the push key's first build did: the lead ruled
  every placement with the lead record, with warnings.
- Refusing, in the configuration or at a start, a token file that
  group or others can read, or one that is missing: the lead ruled
  warnings; who may read the file is the admin's choice.
- One remedy for every such file, `chmod 600`, and a test of all six
  group and others bits (0o077), as first built: run on a file another
  user owns, the command takes the agents' user's read away, and the
  sentence spoke of reading and writing while an execute bit alone
  raised it (review of pull request #2886, 2026-12-27; changed in
  the follow-up of the same day).
- Letting the look report whether the looking user is in the file's
  group, so that the remedy could say whether `chmod 640` is safe:
  more facts about the file's surroundings in the look's answer than
  the review note on the follow-up asks for; the prerequisite in
  words comes first instead. Revisit if admins follow the remedy
  wrongly.
- Staying silent about a file of another user's that only its group
  reads, since that is the setup the remedy itself names: the warning
  is the only place the admin is told that the whole group reads the
  token, and nothing is refused.
- Leaving `forge_token_env` to the loader's "unknown key": true, but
  it tells an admin who read of the variable form nothing about why.
- Accepting `forge_token_env` and writing an `env` record: the merge
  command refuses that record, so the placement would be told of a
  command that cannot work.
- A path rule of the runner's own for the key (the push key's
  `_file_path`, which expands `~`): it takes paths the record refuses
  and would expand a home on the runner's machine for a file on a
  host.
- Probing the file from `check` with shell tools through sudo
  (`test`, `wc`, `stat`): a second definition of "one line with a
  token", and `stat`'s options differ between systems.
- An op of `maity`'s own for the look, so that an ssh host could be
  checked too: it would add a subcommand to the agent-side package for
  a warning; left until someone needs it.
- Adding the token source to what a Codex placement is told it starts
  without (`codex_left_out`): a grant with any such part refuses an
  unsandboxed Codex start, which would turn a warning into a refusal.

Known gaps, none of them run against a real harness or GitLab: whether
agy's or opencode's own rules keep a session's command from the file
is not established and the runner assumes they do not; that Claude
Code's sandbox denies the file while `maity` outside it reads it rests
on the same mechanism as the push key file's deny and the clone's
credential, and was not run for this file.

## Plain-call hook allows `#`, `<<` and the other quote character strictly inside closed quotes

**Id:** d967647b-dc7c-4ce7-be6c-f8192ff995d7
**Type:** decision
**Status:** active
**Evidence:** confirmed
**See:** runner.md#a-placed-claude-code-agents-maity-line-is-one-plain-call-held-to-that-by-a-hook — 63492c65-e6bf-4fd8-9a73-5a599f11707e — as of 2026-12-30
**Revisit when:** the plain-call hook changes its quoting or word-splitting rules, or `maity runner` is removed from the CLI

On a held, plain `maity` call (`_placement(command) == "held"` and
`plain(command)`), `plaincall` now skips `#` and `<<` when a quote-state
scan (`read_whole(..., allow_quoted=True)`) confirms they stand strictly
inside closed single or double quotes, and when `calls_runner` reads a
quoted word again it treats the quote character that is literal inside that
word's own quotes (`'` inside double quotes, `"` inside single quotes,
`_literal_quote`) as ordinary text while still splitting words, checking
every word for `maity`, `runner` and `maity-runner`, and enforcing
`_NESTING`. Everything else stays refused: real comments, heredocs,
newlines, unclosed quotes, `$'...'`, `$"..."`, a `#` after an escaped space
(`maity say x see\ #12`), prefixed lines, and `runner` anywhere after `maity`
including behind `--`.

Outside quotes, a backslash directly before `#` (`maity say x \#12`,
`maity say x \#` or `maity say x a\#b`) keeps passing, as it did before this
change. It is not part of the quoted-text relaxation: Bash and sh both read
that `#` as literal text. Both behaviours are pinned by must-pass,
must-refuse and real-Bash differential tests.

**Reason:** ordinary `maity` calls carrying natural-language messages such
as `maity say x 'see #12'`, `maity say x 'a << b'` or
`maity say x "it's merged"` are one plain call in Bash, yet `read_whole`
previously ignored quoting and `calls_runner`'s nested `_split` treated an
unpaired apostrophe or double quote inside quoted text as an unclosed quote.
Scoping the relaxation strictly to held, plain calls keeps every non-held,
prefixed, and unmodelled line on the conservative default and preserves the
real-Bash differential invariant that no line Bash runs `maity` from gets
through unless it is one plain call and `runner` stays unreachable.

**Rejected alternatives:**
- Relaxing `read_whole` globally for all lines: would weaken the refusal of
  prefixed lines that name `maity` (such as `x 'a #b' maity`) and lines
  with braces checked by `_unmodelled`.
- Also allowing a `#` after an escaped space (`maity say x see\ #12`):
  rejected to keep the relaxation strictly to text inside closed quotes; a
  `#` after an escaped space stays refused with a must-refuse test.
- Newly refusing a backslash directly before `#` outside quotes: rejected
  because it already passed before this change and the shell reads the `#`
  as literal text; making the hook stricter would not preserve the previous
  behaviour.
- Skipping `calls_runner`'s read-again of quoted words on held plain calls:
  would stop checking words inside quoted arguments for `runner` or
  `maity-runner` and weaken defense in depth.
