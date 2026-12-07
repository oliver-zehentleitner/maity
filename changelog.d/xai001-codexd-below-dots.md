### Changed

- cli: `below` (the Codex daemon-stop path check) also refuses a root whose given
  spelling contains a `.` or `..` component, checked before pathlib drops a `.`, so
  the check holds without relying on its callers (tsk-qe9rknfkrkya).
