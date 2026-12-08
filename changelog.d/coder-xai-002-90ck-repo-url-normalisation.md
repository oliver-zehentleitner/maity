### Changed

- cli: the runner's `limits.repositories` and `[repositories.*]` entries also take git's scp
  form, `git@host:owner/name`, normalised to `host/owner/name` like an https or ssh URL. What
  the runner may clone is unchanged: an https or ssh URL of `owner/name` (tsk-90ck9k4f24gd).
- cli: a malformed repository entry is refused with what is wrong with it (the number of path
  segments, a `.` or `..`, a name ending in `.git` or `.atom`, a character outside letters,
  digits, `.`, `_` and `-`, a host or port that is not one) instead of only "expected
  host/owner/name". Owner and name are held to the hub's shape: one segment each of at most
  255 characters, never `.` or `..`, not ending in `.git` or `.atom`.
- cli: repository entries that were taken before are refused now: a local path (also `./x`,
  `../x`, `~/x` and a drive path such as `C:/x`), a value with a space, a control character,
  `?`, `#`, `\` or `%`, a `://` that does not start an http, https, ssh or git URL, an empty
  path segment or a `.git` that is a segment of its own (`host/o/n/.git`, `host/o/n//`), a
  user with more than one `@` or an `@` after the host, and a host with an empty label or one
  that starts or ends with `-`. Only one trailing `/` and one `.git` at the end of the name
  are dropped.
- cli: the join's warning that the clone's remote does not match the project's repository
  keeps the port, as the runner does: a remote on `host:2222` is another repository than one
  on `host`. A remote in git's scp form is read as git reads it, so in
  `git@host:2222/owner/name` the digits are part of the path, not a port; a port needs an
  `ssh://` URL. In runner entries `host:2222/owner/name` stays port 2222.
- cli: a remote, or a clone's origin, that does not parse as one repository (a malformed or
  ambiguous URL or scp address, a transport helper such as `ext::`) never counts as matching
  the project's repository: the join warns, and the runner refuses to reuse such a clone
  unless its origin is exactly the placement's repository URL.
- cli: `maity report` lowercases the host of a scp-form remote it names (`C:/…` on a
  non-Windows host reads as host `c`, as git reads it), and treats a remote that does not
  parse as one repository as not on a GitHub host.
