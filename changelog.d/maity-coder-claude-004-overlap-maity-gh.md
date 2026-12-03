### Added

- tools: `tools/overlap.sh --prs-file <file>` runs the overlap check where
  gh does not run, as in a runner's placed session: the file is what
  `maity gh pr list` printed, checked line by line as gh's answer is, and
  for the same list the output is the same as through gh. Save it right
  before the run: a pull request opened since is not in it and not
  checked. The file is copied once into a private temporary file, removed
  on exit, and only that copy is parsed; a read error of the file or of
  the copy, a file that is not a regular file, or a NUL byte stops the
  check (exit 2). No working variable is taken from the caller's
  environment. An empty file
  stops it too, since `maity gh pr list` prints nothing when it fails as
  well as when none is open; the message names both. Without gh and without
  the file, or when gh is refused, the check names that route
  (tsk-9gky71wychvj).

### Fixed

- tools: `tools/overlap.sh` fetches and verifies every listed pull
  request's head before it leaves one out as the branch's own. A row
  whose listed head was the branch's commit, from another pull request
  that has moved on since, was left out unchecked and could end in 0
  while its live head conflicted; it now stops with exit 2 like any head
  origin no longer serves (tsk-9gky71wychvj).
