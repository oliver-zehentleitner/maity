### Changed

- cli: the runner is its own PyPI package, `maity-runner`, with its own command:
  `maity-runner pair|check|serve|status|tools|unit|install|uninstall|logs|approve|stop-all|gc|workspace`
  replaces `maity runner …` with the same arguments. It depends on `maity` at exactly its own
  version and is released with it from the same tag. `maity` keeps what the runner starts on
  the agents' side (the supervised loop, the hook, the file operations an ssh host runs through
  its own `maity`), so an ssh host still needs only `maity`. A runner machine installs both:
  `pipx install maity-runner && pipx install maity`, or the same with `sudo` and `--global`
  for the service; one call per package, since an older pipx fails on several packages in one
  call, or skips one already installed.
- cli: `maity runner <operator command>` says that it moved and names `pipx install
  maity-runner`; it exits 4, and `serve` exits 78, so a systemd unit from before the split stops
  instead of restarting. `sudo maity-runner install <pairing url>` rewrites a unit it wrote
  before the split (only one that is install's own; one edited by hand is refused with the
  manual step) and never touches `runner.toml`. docs/runners.md has the upgrade steps.
- ci: the cli jobs and web-e2e install and test both packages; release-cli.yml builds both and
  publishes `maity` first, then `maity-runner`.

### Security

- cli: a placed agent's command rules (Claude Code, opencode, agy) and the plain-call hook
  refuse `maity-runner` and its module (`maity_runner`, `python3 -m maity_runner`) as they
  refuse `maity runner`, so the operator's commands stay out of
  an agent's command tool under their new name.
