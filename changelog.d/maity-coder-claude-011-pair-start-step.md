### Changed

- web: in the pairing steps every command is a line of its own with a copy
  button. The terminal way's `maity-runner check` and `maity-runner serve`
  stood inside their sentences ("Start it: maity-runner serve."), so a copy
  took the full stop along. The start is now said to be the foreground
  try-out, with `caffeinate -i maity-runner serve` beside it for macOS, and
  the service way's start step gives `systemctl status maity-runner`,
  `journalctl -u maity-runner` and, where your user may not read the system
  journal, `sudo journalctl -u maity-runner --no-pager`, at a first pairing
  and at a re-pair. The forge step's `sudo apt install gh` left its sentence
  too and is an optional line of its own. Each copy button names its line
  for a screen reader, the pairing line without its code. All ten languages.
- docs: `docs/runners.md` has the same lines: the service's status and log
  in step 5, the terminal way's install command, its `maity-runner check`
  and `maity-runner serve`, and the macOS start, each a block of its own
  that the docs site gives a Copy button. The guide's other blocks under
  numbered steps are left to the renderer's card (tsk-ms1274h5yezf).
