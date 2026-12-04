### Changed

- cli: the test that every head branch `maity gh pr list` keeps passes
  `tools/overlap.sh`'s row check now saves what `pr list` prints and runs
  `tools/overlap.sh --prs-file` on it, in the C and a UTF-8 locale, instead
  of a copy of the script's old row pattern. The skip for a non-ASCII name
  in Git Bash's C locale on Windows is gone, since #2396 made the script's
  name check the same in every locale (tsk-mee02aedta3t).
