### Changed

- cli: the agent skill's paragraph on worktrees follows the handbook's
  section "Git under maity": a worktree registered in a runner's clone
  stops `maity report`, `maity checkpoint` and the `maity gh` calls that
  read the branch. It now also says how to look at another head there: a
  clone of the clone in the scratch under Codex and agy, `git show` and
  `git diff` in the clone under Claude Code and opencode, where the
  scratch-clone recipe does not run. The recipe gets no grant rule;
  `cli/context/runner.md` records why.
