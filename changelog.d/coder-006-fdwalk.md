### Changed

- cli: under the runner, when maity copies the clone's refs for its own git (HEAD,
  `packed-refs`, `shallow`, each loose ref), a non-regular file at that point is refused
  instead of read, with the refusal a directory there already got (".git/<name> is not a
  regular file") (tsk-zzjc91gq8ar1).
- cli: `maity join --pointer` reads at most 1 MiB of AGENTS.md and CLAUDE.md; a larger file is
  refused like a link or a FIFO there: "not written", the block printed to add by hand, the
  file left as it is and the other file written as before (tsk-zzjc91gq8ar1).
- cli: the descriptor walk the CLI and the runner share takes names one directory level at a
  time: each name must be a single component (not empty, not `.` or `..`, no `/` and no
  NUL), and any other is refused before anything is made or opened; every caller already
  passes such names (tsk-zzjc91gq8ar1).

### Fixed

- cli: `maity join --pointer` with an AGENTS.md or CLAUDE.md that is not UTF-8 names the file
  as "not UTF-8 text" and leaves it, instead of ending the join with an error
  (tsk-zzjc91gq8ar1).
