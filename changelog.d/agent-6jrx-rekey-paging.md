### Changed

- hub: `maity-hub rekey` reads each sealed kind 500 rows at a time in both passes, the
  check before the first write and the reseal, and keeps only counts between pages, so its
  memory no longer grows with the number of credentials. A value that opens with neither
  key, on any page, still refuses the run with nothing written.
