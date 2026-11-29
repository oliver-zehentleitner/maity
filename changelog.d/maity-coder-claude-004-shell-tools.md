### Changed

- tools: `pr.sh`, `overlap.sh` and `coverage.sh` read origin's host, owner and repository with
  one parser, `tools/lib/origin.sh`, on pr.sh's strict rules: overlap.sh and coverage.sh now
  refuse an origin URL with more path segments than owner/repo instead of reading its last two,
  and a host such as `127.999.999.999` is no longer taken for the loopback.
