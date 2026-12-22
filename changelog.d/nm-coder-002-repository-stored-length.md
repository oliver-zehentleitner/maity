### Changed

- cli: a runner's repository entries (`limits.repositories` and the keys of
  `[repositories.*]`), its clone gate and the records for `maity gh` and
  `maity git push` take a repository only as long as the hub stores one:
  `https://<host>/<path>` at most 2048 characters, without user, port or
  `.git`. An entry over the limit now fails the configuration's load, naming
  the key and the limit ("longer than the hub stores: https://<host>/<path>
  is N characters, at most 2048"); such an entry could never match a project.
- cli: `maity gh` reads the repository line of its record by the same rule as
  `maity git push`, so a record with a path segment the hub refuses is "not one
  it writes" for both. No runner writes such a record.
