### Added

- runner: the configuration takes a push key for a GitLab repository: `push_key` in the
  repository's grant (the file of an ssh key that may write that one repository) and a
  `[forge_ssh."<host>"]` table with `known_hosts` (required) and `port` (22). Both files are
  checked: the key file the runner user's own, mode 0600, a regular file read without
  following a link; `known_hosts` the runner's or root's, not writable by group or others,
  with 1 to 16 plain lines for exactly that host; a line that speaks about the host by a
  marker, a pattern or a negation is an error, never skipped. `maity-runner check` reads them
  as a start would and reports a failure as an error.
- runner: the key source and the agent's start and end are in the code (`pushkey.py`): one
  `ssh-agent` per placement as the agents' user, the key handed over on standard input, its
  text in no record, log line, argument or file on the agents' side. **No agent is started
  yet**: the runner does not write the record through which `maity git push` would use it.
  `check` warns so for each repository with a `push_key`, and `serve` logs
  `push key: none (…)` at each start of such a placement. A configuration without a
  `push_key` logs nothing new; once per run the runner looks for the agent directories of an
  earlier configuration, to end what they hold.
