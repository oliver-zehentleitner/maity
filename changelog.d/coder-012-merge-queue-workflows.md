### Changed

- ci: `ci.yml` also runs for GitHub's merge queue (`merge_group`). A queue entry
  gets a concurrency group of its own, so it never cancels or is cancelled by
  the runs on main, and its suites are chosen from the whole group's diff
  against the main it starts from (everything when that diff cannot be read).
  Nothing changes for pushes and pull requests, and nothing runs differently
  until the queue is switched on for main.
