### Added

- runner: `[forges]` in the runner's configuration says which hosts are GitLab (`gitlab.com`
  built in, `"<host>" = "gitlab"` for others; every other host is GitHub's). A GitLab
  repository's `pull_requests` and `push` records get a first line `gitlab`; GitHub's records and
  `gh_lead` stay byte for byte as they were. Update `maity` on every target (each ssh host's own)
  first or together with the runner, then list a GitLab host in `[forges]`: an older `maity`
  refuses the GitLab records.
- runner: `maity-runner check` warns about a repository host that is GitLab by its name but not
  in `[forges]`, and about a glab login in the agents' home that a session without a sandbox
  could read.

### Changed

- cli: `maity gh` and `maity git push` refuse a repository the runner records as GitLab's, in
  words, instead of trying gh there, and refuse any record but the GitHub and GitLab forms. The start prompt of a GitLab placement with
  `pull_requests = true` names no `maity gh` command and says that merge requests and pushes
  there go through the lead.

### Security

- runner: `glab` is denied in Claude Code's, opencode's and agy's command rules as `gh` is, a
  `glab` entry in a grant's `allow` is set aside with a warning, and glab's login directory
  (`~/.config/glab-cli`) is hidden from every sandbox; on GitLab the API is on the git host the
  sandbox reaches.
