### Added

- hub: a GitLab project's card links (docs/api.md §17.4.1, §6.13). On a host the operator's
  read list `MAITY_FORGE_HOSTS` names `gitlab`, `kind: pr` takes
  `https://{host}/{path}/-/merge_requests/{n}` and `kind: commit`
  `https://{host}/{path}/-/commit/{sha}` of the project's own stored path (2 to 22 segments
  as §6.1 takes them, host and path ignoring case, one optional trailing `/`), stored with
  the project's own spelling, the sha in lower case. Another project, the same group's
  included, is `foreign_repository`; a GitLab issue, any other page, a malformed iid or sha,
  and any GitLab URL on a host the list does not name `gitlab` are `not_a_forge_url`; a merge
  request sent as `commit` or `issue`, or a commit sent as `pr` or `issue`, is
  `kind_mismatch`. A project whose stored path is longer than 255 characters takes no forge
  link. With the project's token the probe's rounds observe these links: a merge request
  through the probe's own `?pr=` read and its cache (`{found, title, state, observed_at}`),
  a commit as GitHub's commit links are; `link_observed` names `read_via: owner_token`.
  A read that started before the stored observation (to the microsecond) stores nothing
  and emits nothing, so two overlapping rounds never turn a link back, GitHub's included; a
  newer read that shows the same is stored too, silently, so its start moves on.
  A forge URL with an empty `?`, `#` or port, or a non-ASCII host, is `not_a_forge_url`.
- cli: `maity link add` and `maity report` recognise GitLab merge request URLs beside GitHub
  pull request URLs (docs/api.md §17.4.1): `https://<host>/<path>/-/merge_requests/<iid>`
  on any DNS host, the path 2 to 22 segments of the characters §6.1 takes, none of them `.`,
  `..` or `-` and none ending in `.git` or `.atom`, the iid 1 to 2147483647 without a
  leading zero, with one optional trailing `/`. `link add` sends one as `{kind: pr,
  forge_url}`; which host is GitLab and whether the URL is the project's own stays the hub's
  call. A GitLab issue or commit URL stays a plain link, as a GitHub commit does. Where gh
  cannot answer, as on a GitLab remote, `maity report` asks the hub's probe about the card's
  merge request links as it does for GitHub's, keyed by the project's full path, and reports
  the one whose head is the pushed head.

### Fixed

- cli: `maity report` names a pull or merge request by its forge, host, repository and
  number: the same path and number on another host (a GitHub Enterprise host gh reads, a
  GitLab project moved to another host) or forge is no longer taken for the card's, in the
  probe's stand-in, in the card check and for the `--yes` guard. A GitHub pull request URL
  is read as the hub takes one: ASCII digits, 1 to 2147483647, no trailing newline, a DNS
  host; a number of thousands of digits no longer crashes the command.

### Changed

- web: the GitLab token form and the webhook view no longer say that the merge request reads
  are not built: only the merges in the ticker and the deploys are still to come. The
  operator guide and the hub's README say the same.
