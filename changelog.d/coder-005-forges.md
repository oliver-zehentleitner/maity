### Added

- hub: the project setting `settings.repository_forge`, `{host, kind}` with `kind` `gitlab`,
  `gitea` or `bitbucket`, set by a human with `project:admin`: the forge kind of the project's
  own host, for its links only, at once. `repository.forge` reads it while it names the host
  of `repository.url`; `github.com` is never remapped, and no read of the hub follows it
  (tsk-sqpcbndm0tvd).
- hub: `MAITY_FORGE_HOSTS`, the operator's read list of other forges (`host=kind`), checked at
  start and listed in `GET /admin/instance`. Nothing reads a listed host yet; it never chooses
  a link's kind.

### Changed

- hub: a repository address over SSH (`git@host:path`, `ssh://…`) and a page under a project
  (a `-` segment, `…/proj/-/tree/main`) are still `not_a_repository_url`, now with
  `details.hint` (`ssh_address`, `page_address`) and a message that says what to send instead.
  A `-` segment was accepted before.
- hub: a `bitbucket.org` address takes exactly two segments, `{workspace}/{repo}`, as
  `github.com` does; a longer one, a page, was accepted before. A longer path on either host
  is now refused with `details.hint: page_address` (on `github.com` it was a plain refusal);
  a stored one is not rewritten. A repository URL longer than 2053 characters is refused
  before any other check.
