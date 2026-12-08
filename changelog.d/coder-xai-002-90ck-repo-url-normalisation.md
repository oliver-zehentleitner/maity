### Changed

- cli: the runner's `limits.repositories` and `[repositories.*]` entries also take git's scp
  form, `git@host:owner/name`, normalised to `host/owner/name` like an https or ssh URL. What
  the runner may clone is unchanged: an https or ssh URL of `owner/name`.
- cli: a malformed repository entry is refused with what is wrong with it (the number of path
  segments, a `.` or `..`, a name ending in `.git` or `.atom`, a character outside letters,
  digits, `.`, `_` and `-`, a host or port that is not one) instead of only "expected
  host/owner/name". Owner and name are held to the hub's shape: one segment each of at most
  255 characters, never `.` or `..`, not ending in `.git` or `.atom` (tsk-90ck9k4f24gd).
- cli: the join's warning that the clone's remote does not match the project's repository
  keeps the port, as the runner does: a remote on `host:2222` is another repository than one
  on `host`.
- cli: `maity report` lowercases the host of a scp-form remote it names (`C:/…` on a
  non-Windows host reads as host `c`, as git reads it).
