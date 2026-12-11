### Added

- hub: a reader for GitLab projects (`gitlab.py`), used by nothing yet: reads through
  `https://{host}/api/v4` of a host on `MAITY_FORGE_HOSTS` with kind `gitlab`, the token only
  to that host, no redirect followed, a moved project seen by its path (`repository_moved`),
  and GitLab's `RateLimit-*` headers kept in the token's budget as GitHub's are (docs/api.md
  §17.4.1, tsk-g415v56kvkyw).
- hub: a host the operator lists (not `gitlab.com`) may be read on a private, shared or
  unique local address; loopback, unspecified, link-local and multicast stay refused for every
  host (§11.1).
