### Added

- runner: `[forges]` in the runner's configuration says which hosts are GitLab (`gitlab.com`
  built in, `"<host>" = "gitlab"` for others; every other host is GitHub's). The runner writes
  that kind as the first line of its `pull_requests`, `gh_lead` and `push` records; a record
  without it, from an older runner, reads as GitHub's.
- runner: `maity-runner check` warns about a repository host that is GitLab by its name but not
  in `[forges]`, and about a glab login in the agents' home that a sandboxed session could read.

### Changed

- cli: `maity gh` and `maity git push` refuse a repository the runner records as GitLab's, in
  words, instead of trying gh there. The start prompt of a GitLab placement with
  `pull_requests = true` names no `maity gh` command and says that maity has no GitLab commands
  yet.

### Security

- runner: `glab` is denied in Claude Code's, opencode's and agy's command rules as `gh` is, and a
  `glab` entry in a grant's `allow` is set aside with a warning; on GitLab the API is on the git
  host the sandbox reaches.
