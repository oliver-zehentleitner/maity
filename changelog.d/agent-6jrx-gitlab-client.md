### Added

- hub: a reader for GitLab projects (`gitlab.py`), used by nothing yet: reads through
  `https://{host}/api/v4` of a host on `MAITY_FORGE_HOSTS` with kind `gitlab`, the token only
  to that host, no redirect followed, a moved project seen by its path (`repository_moved`),
  and GitLab's `RateLimit-*` headers kept in the token's budget as GitHub's are (docs/api.md
  §17.4.1, tsk-g415v56kvkyw).
- hub: a host the operator lists (not `gitlab.com`) may be read on a private, shared or
  unique local address; loopback, unspecified, link-local and multicast stay refused for every
  host (§11.1).

### Fixed

- hub: the deadline of a read whose host comes from data (§11.1) shuts its sockets without
  closing them from the timer thread or dropping the TLS state a read in progress uses; it
  covers the TLS handshake and the moment after it, so a deadline there is never lost, and a
  body cut at the deadline is `timeout`. The TLS floor of 1.2 no longer lowers a stricter
  minimum from the system's policy.
