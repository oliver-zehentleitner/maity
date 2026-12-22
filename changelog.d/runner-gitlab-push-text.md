### Fixed

- runner: on a GitLab repository the start prompt and `maity-runner check` no longer say that
  pushes go through the lead while `git push` stays allowed. With `pull_requests = true` the
  prompt now says that the agent pushes its branch itself with `git push origin <branch>`,
  that `maity` sets up no GitLab login, and that it tells its lead when the push is refused
  for lack of one; merge requests still go through the lead. `check`'s remedy for a `gh` or
  `glab` rule in a GitLab grant says the same. No rule changes: what a session may run is as
  before.
- docs: `docs/runners.md` and the runner's README say for a GitLab repository that the push
  is plain `git push` in the session and works only where the operator gave the agents' user
  a git login for that host that the session can use; they no longer speak of "the machine's
  login" there. They name the home paths every sandbox hides (`~/.ssh`, `~/.git-credentials`,
  `~/.netrc`, glab's login), which do not serve a sandboxed session's push.
