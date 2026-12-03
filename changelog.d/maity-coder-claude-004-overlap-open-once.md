### Fixed

- tools: `tools/overlap.sh --prs-file <file>` opens the file once, without
  blocking, checks that what it opened is a regular file, and copies that
  same open file (`tools/lib/read_once.py`, so the saved-list path now needs
  `python3`). The path was checked and then opened a second time, so a file
  replaced by a pipe in between made the check block instead of stopping
  with exit 2 (tsk-0z240rf1ay77).
