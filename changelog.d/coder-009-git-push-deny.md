### Changed

- runner: a sandboxed Claude Code placement with a repository pushes only through `maity git push`:
  push goes through the runner, pinned to the project repository (gh login only). `git push`,
  also as `git -C <clone> push`, is denied there, and the start prompt names `maity git push`.
  Other harnesses: unchanged.

### Security

- runner: at each sandboxed Claude Code start, the runner asks the repository without a login
  whether it answers `git ls-remote` (a short timeout; no answer counts as private), with no
  user, system or repository configuration and only the transports the operator's
  `GIT_ALLOW_PROTOCOL` keeps of https. A public
  repository's placement starts with gh's login directory (`~/.config/gh`) hidden from the
  sandbox, verified on Linux; a gh login in the macOS Keychain is not covered. A private
  repository's placement is unchanged until `maity git fetch` or a per-repository token. The
  runner logs the state per placement (`forge login: public, login directory hidden` or
  `private, unchanged`). The sandbox probe gains a point that checks the push deny and the
  hidden login directory.
