### Changed

- runner: a sandboxed Claude Code placement with a GitHub repository (a host the runner's
  `[forges]` does not list as GitLab) pushes only through `maity git push`:
  push goes through the runner, pinned to the project repository (gh login only). `git push`,
  also as `git -C <clone> push`, is denied there, and the start prompt names `maity git push`.
  Other harnesses: unchanged. A GitLab repository's placement is unchanged: `git push` stays
  allowed and uses the machine's login as before.

### Security

- runner: at each sandboxed Claude Code start with a GitHub repository (a host the runner's
  `[forges]` does not list as GitLab), the runner asks the repository without a login
  whether it answers `git ls-remote` (a short timeout; no answer counts as private), with no
  user, system or repository configuration and only the transports the operator's
  `GIT_ALLOW_PROTOCOL` keeps of https. A public GitHub
  repository's placement starts with gh's login directory (`~/.config/gh`) hidden from the
  sandbox, verified on Linux; a gh login in the macOS Keychain is not covered. A private
  repository's placement is unchanged until `maity git fetch` or a per-repository token. The
  runner logs the state per placement (`forge login: public, login directory hidden` or
  `private, unchanged`). A GitLab repository's placement is unchanged, public or not: its
  start does not ask, and gh's login directory stays readable in its sandbox. The sandbox
  probe gains a point that checks the push deny and the hidden login directory.
