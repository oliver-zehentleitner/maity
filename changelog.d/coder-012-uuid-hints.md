### Changed

- runner: in a sandboxed placement of the coding tool, the runner's hook now answers the usual
  UUID commands with one line naming `maity uuid` (`-n N` for several), instead of the
  permission rules' bare refusal. The commands are `uuidgen`, `cat`, `head` or `tail` of
  `/proc/sys/kernel/random/uuid`, `od` on a line that reads `/dev/urandom`, `python3 -c`
  (also `python`, `python3.N`) with code that names `uuid`, and `node -e`, `--eval`, `-p` or
  `--print` with code that names `randomUUID` or `crypto`. These commands were refused there
  already and are still refused. A line in which any word names a program that the
  repository grant's `allow` list names is left to that rule, as before. A UUID command
  allowed only through the agents' user settings or the managed settings, which the runner
  does not read, now gets the hint and is refused instead of running. A line that only
  mentions such a command (`git grep uuidgen`) gets no hint. The hint needs the runner's own
  hook: on an ssh host, where the host's `maity` runs the hook, nothing changes
  (tsk-gg9v8kkwmwxf).
