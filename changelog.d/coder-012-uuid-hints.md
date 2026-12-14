### Changed

- runner: in a sandboxed placement of the coding tool, the runner's hook now answers two UUID
  commands with one line naming `maity uuid` (`-n N` for several), instead of the permission
  rules' bare refusal: `uuidgen` (by any path, also after variable assignments), and `cat`,
  `head` or `tail` with `/proc/sys/kernel/random/uuid` among that command's own words. Both
  were refused there already and are still refused. A line in which any word names a program
  that the repository grant's `allow` list names is left to that rule, as before. A UUID
  command allowed only through the agents' user settings or the managed settings, which the
  runner does not read, now gets the hint and is refused instead of running. A line that only
  mentions such a command (`git grep uuidgen`), or that holds a redirection, a heredoc or a
  `#`, gets no hint. A hint argument the hook cannot read turns the hint off; it never refuses
  a call. The hint needs the runner's own hook: on an ssh host, where the host's `maity` runs
  the hook, nothing changes. Not covered: `python3 -c` with uuid, `node -e` with
  `randomUUID`, `od` or `head -c` on `/dev/urandom`, and `cat < /proc/sys/kernel/random/uuid`
  are still refused without the hint (tsk-gg9v8kkwmwxf).
