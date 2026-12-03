### Added

- tools: `tools/overlap.sh --prs-file <file>` runs the overlap check where
  gh does not run, as in a runner's placed session: the file is what
  `maity gh pr list` printed, checked line by line as gh's answer is, and
  the output is the same as through gh. An empty file stops the check
  (exit 2), since `maity gh pr list` prints nothing when it fails as well
  as when none is open; the message names both. Without
  gh and without the file, or when gh is refused, the check names that
  route (tsk-9gky71wychvj).
