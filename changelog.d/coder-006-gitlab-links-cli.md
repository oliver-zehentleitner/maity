### Added

- cli: `maity link add` and `maity report` recognise GitLab merge request URLs beside GitHub
  pull request URLs (docs/api.md §17.4.1): `https://<host>/<path>/-/merge_requests/<iid>`
  on any host, the path 2 to 22 segments of the characters §6.1 takes, none of them `.`,
  `..` or `-` and none ending in `.git` or `.atom`, with one optional trailing `/`. `link
  add` sends one as `{kind: pr, forge_url}`; which host is GitLab and whether the URL is the
  project's own stays the hub's call. A GitLab issue or commit URL stays a plain link, as a
  GitHub commit does. Where gh cannot answer, as on a GitLab remote, `maity report` asks the
  hub's probe about the card's merge request links as it does for GitHub's, keyed by the
  project's full path, and reports the one whose head is the pushed head.
