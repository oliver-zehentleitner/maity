### Changed

- cli: the agent skill's paragraph on worktrees follows the handbook's
  section "Git under maity": a worktree registered in a runner's clone
  stops `maity report` and `maity checkpoint` (not with `--no-code`), the
  `maity gh` calls that read the branch and a review result with
  `--review-file`. It now also says how to look at another head there: a
  clone of the clone in the scratch under Codex and under agy where the
  placement has one, `git show` and `git diff` in the clone under Claude
  Code and opencode, where the scratch-clone recipe does not run, and for
  an agy session on an ssh host, which has no scratch. The recipe gets no
  grant rule; `cli/context/runner.md` records why.
- docs: "Git under maity" in `docs/agents.md` names `maity say
  --review-file` among the commands that run git and are refused in a
  clone that fails the check, says that `--no-code` reports and
  checkpoints are not stopped by a registered worktree, and says that the
  scratch-clone recipe needs a scratch, so an agy session on an ssh host
  reads another head with `git show` and `git diff` in its clone too.
