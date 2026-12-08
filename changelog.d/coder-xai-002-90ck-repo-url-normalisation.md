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
- cli: the runner's repository entries refuse more malformed forms that were taken before: a
  local path or other value with `://` later in it (it is no URL unless it starts with a
  scheme), a `.git` that is a path segment of its own (`github.com/o/n/.git`) or follows the
  owner-wide `*` (`github.com/o/*.git`), a relative local path `./o/n` or `../o/n`, and a host
  with an empty label or a label that starts or ends with `-` or `.`. A URL's host is read as
  `urllib.parse.urlsplit` reads it, so nothing after a `?`, `#` or backslash becomes the host.
