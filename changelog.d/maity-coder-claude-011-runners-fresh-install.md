### Changed

- docs: `docs/runners.md`, the service setup after a fresh install on
  Debian 13. Step 4 says that the starter configuration is the minimum and
  shows a fuller file with `[git]`, a repository's grant (`allow`, `network`,
  `pull_requests`) and `models`; it warns against an `agent_path` copied from
  another runner (the service's home is `/var/lib/maity-runner`), and says
  that `install` or `update` under `[harness.antigravity]` refuses the whole
  configuration, so the service does not start. Step 6 has
  `codex login --device-auth` for a machine without a browser, step 7
  `BROWSER=false gh auth login` and what `gh auth setup-git` is for. A new
  section, "Remove a runner", covers `maity-runner uninstall`, `--purge`, the
  runner's entry on the hub and the packages. The Antigravity and OpenCode
  sections name the CPU each needs and what `maity-runner check` shows, and
  the OpenCode section says which installer is OpenCode 2's.
