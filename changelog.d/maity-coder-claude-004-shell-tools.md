### Added

- ci: the changelog job runs the runner image's shellcheck (warnings and errors, version not
  pinned) on every tracked `*.sh`,
  and the tools' tests run `bash -n` on each (`tools/test_shell_syntax.py`).

### Changed

- tools: `pr.sh`, `overlap.sh` and `coverage.sh` read origin's host, owner and repository with
  one parser, `tools/lib/origin.sh`, on pr.sh's strict rules: overlap.sh and coverage.sh now
  refuse an origin URL with more path segments than owner/repo instead of reading its last two,
  and a host such as `127.999.999.999` is no longer taken for the loopback. On a loopback host
  only the proxy's `/git/owner/repo` is read, as the docs say. A port must be 1 to 65535 in
  digits; an origin URL with any other text after the host's colon (`host:84a3`, `host:`) is
  refused.

### Fixed

- tools: `pr.sh open` takes origin's branch only by its exact ref, not
  `refs/heads/x/refs/heads/<branch>`; `pr.sh edit` compares the head's owner and repository
  without case; a refused origin URL is printed without its user and password part; pr.sh no
  longer uses bash 4's `${var,,}`.
- runner: the log lines naming the worktrees a placement start's prune removed or left show
  each name printable (a newline or an escape as `?`), cut to 100 characters, at most 20 of
  them and a count of the rest, so a name a session wrote cannot break or flood the log.
