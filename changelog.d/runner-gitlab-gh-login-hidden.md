### Security

- runner: every sandboxed Claude Code placement of a GitLab repository (a host the runner's
  `[forges]` lists as GitLab, gitlab.com built in; a repository URL with a port included)
  starts with gh's login directory (`~/.config/gh`) hidden from the sandbox, public or not. The runner does not ask the
  repository first and makes no call to its host at the start: gh's login is GitHub's and
  serves no push or fetch of that placement. The runner logs
  `forge login: gitlab, login directory hidden`. The deny is the one a public GitHub
  repository's placement gets (verified on Linux); a gh login in the macOS Keychain is not
  covered. `git push` stays allowed there as before. GitHub placements, other harnesses and
  Claude Code without its sandbox: unchanged.

### Changed

- runner: code in a sandboxed Claude Code session of a GitLab repository that fetched from a
  private GitHub repository with gh's login, where the grant's `network` lets the session
  reach GitHub, no longer gets that login.
- docs: `docs/runners.md` says that a session starts without `SSH_AUTH_SOCK` on an ssh host
  as on the local backend. `docs/design/gitlab-agent-side.md` records that the owner decided
  its Q1 (maity talks to GitLab's API itself) and Q2 (built on card tsk-qdcg3ecg11kw), and
  its prompt paragraph follows the start prompt on main.
