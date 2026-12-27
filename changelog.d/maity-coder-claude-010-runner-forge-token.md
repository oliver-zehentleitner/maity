### Added

- cli: `forge_token_file` in a repository's grant in the runner's
  configuration, for a GitLab repository only: the absolute path, where the
  agents run, of a file whose one line is a token for that repository's API.
  With `pull_requests = true` and `lead = true`, each start of a placement
  that gets the lead record also gets the record `forge_token` beside it
  (`v1`, then `file <path>`), which `maity glab mr merge` reads; so the
  lead's merge of a GitLab merge request is usable from this version on. The
  record names the file and never holds the token, the runner does not open
  the file at a start, and a grant without the key empties the record at the
  next start. A Codex placement gets neither record. A token in an
  environment variable is not built: `forge_token_env` is refused in words.
- cli: every grant's token file is among the paths each placement's sandbox
  is denied, on the local backend and on an ssh host. `maity` reads a token
  file as the agents' user, so every process of that user outside a sandbox
  can read it too; the runner warns about that and does not refuse.
- cli: `maity-runner check` reads each token file as the merge command reads
  it, as the agents' user on the local backend, and warns (never an error)
  when it is missing, unreadable, a link, no regular file, larger than 4096
  bytes or not exactly one line with a token, when group or others can read
  or write it, when the grant lacks `pull_requests` or `lead`, and when the
  repository entry has a port; it says once who can read a token file, by
  layout and harness. No line holds the token.
- cli: the start prompt of a GitLab placement with the token source names
  `maity glab mr merge` for the project's lead, and the runner's log says at
  each such start `forge token: file, kept out of the session's sandbox`,
  `forge token: file, readable by every command of the session` or why the
  placement gets none.

### Changed

- cli: `maity-runner check`'s remedy for a `gh` or `glab` rule in a GitLab
  repository's `allow` names the lead's `maity glab mr merge` instead of
  saying that maity has no GitLab command.
