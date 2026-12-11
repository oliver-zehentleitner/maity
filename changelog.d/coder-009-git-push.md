### Added

- cli: `maity git push [origin] [<branch>] [--force-with-lease <sha>]` for a runner's Claude Code
  placement: push goes through the runner, pinned to the project repository. A branch goes to
  the same name there over https with gh's login (gh login only); a URL, another remote,
  `src:dst`, `+`, a delete, a tag and the default branch are refused, and the only force is a
  lease on the full sha of the remote head. The runner records the repository for it at the
  placement's start.
