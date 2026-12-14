### Changed

- runner: who runs the agents' commands is read from one rule,
  `config.Local.as_user()`, by the supervisor, `serve`, `check`, the
  operator's commands, the local target and the advertised capabilities.
  An `agent_user` layout without a user, which a configuration file cannot
  name, is the runner's own user everywhere, and is no longer advertised
  as `runner_separate`.
- runner: the state files are read through `state.load_state` alone,
  which reads a missing state directory as empty; a state directory that
  is a dangling link is refused instead of being read as no state.
- runner: one constant for the pane logs' directory and one pattern for a
  plain remote path; `maity-runner logs --help` and the adapters' notes
  name the agents' files directory, where the logs and the harness files
  are, instead of the state directory.

### Fixed

- runner: `maity-runner pair --code-file` refuses a file it cannot read or
  decode, as `install` does (exit 2, `--code-file <file>: cannot be read`),
  where a missing file was an error and an undecodable one a traceback.
  Both read the pairing code through one reader.
