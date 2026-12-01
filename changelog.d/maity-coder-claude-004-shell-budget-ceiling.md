### Changed

- web: the shell's byte budgets in `web/tools/shell-budget.json` are ceilings about 10 % over
  today's size (3,600,000 bytes, 1,030,000 gzipped), no longer the measured size, so a web pull
  request under them no longer touches the file or conflicts with another. `make check` prints
  the measured size, the ceiling and what is left on every run; above a ceiling it fails with
  the size, the ceiling and how to raise it (in a commit of its own whose message says why).
  The file count stays exact.
