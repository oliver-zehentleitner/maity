### Changed

- web: in the pairing steps every command is a line of its own with a copy
  button. The terminal way's `maity-runner check` and `maity-runner serve`
  stood inside their sentences ("Start it: maity-runner serve."), so a copy
  took the full stop along. The start is now said to be the foreground
  try-out, with `caffeinate -i maity-runner serve` beside it for macOS, and
  the service way's start step gives `systemctl status maity-runner` and
  `journalctl -u maity-runner`. All ten languages.
- docs: `docs/runners.md` has the same lines: the service's status and log
  as a block in step 5, the terminal way's install command as a block, and
  the macOS start beside `maity-runner serve`.
