### Changed

- cli: `below` (the Codex daemon-stop path check) also refuses a root whose given
  spelling contains a `.` or `..` component, checked before pathlib drops a `.`, so
  the check holds without relying on its callers (tsk-qe9rknfkrkya).

### Fixed

- cli: the agents' side `end-updater` command keeps the root and home argument
  strings as given down to `below`, so a `.` component is still refused on Python
  3.11 and 3.12 (tsk-qe9rknfkrkya, review of #2526).
