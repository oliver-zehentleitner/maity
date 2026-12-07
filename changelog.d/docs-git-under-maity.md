### Changed

- docs: git under maity is explained in one place. `docs/agents.md` has a
  new section "Git under maity": one table of what git may be in a clone a
  runner made (a plain clone, branches, commit, fetch, push, merge, a
  shallow clone) and what is not supported there yet (worktrees,
  submodules, Git LFS, sparse checkout, partial clones, object alternates,
  other repository format extensions, a `git bisect` in progress, any
  configuration key or `.git` entry
  a plain clone does not have), each with what the check refuses, the
  reason and what to do instead; what is different on a runner (what the
  session's git is given, which parts of `.git` are protected per harness
  and why, the sandbox's empty placeholders, no worktrees, no `gh`,
  `maity report` reading the pull request itself); and a table of the
  refusals with what each means. The runner's README gets the short form
  for operators, "Git in a runner's clone", with what the operator
  configures. `cli/README.md`, `docs/runners.md` and the passages of
  `docs/agents.md` that held parts of this now point to the section.

### Fixed

- docs: `docs/agents.md` no longer says a repository's grant can allow the
  scratch-clone lines `env -u GIT_COMMON_DIR git clone …` under Claude
  Code: the runner's configuration refuses an `allow` rule whose program is
  `env`, so under Claude Code and opencode those lines do not run, and the
  other head is read with `git show` and `git diff` in the clone.
