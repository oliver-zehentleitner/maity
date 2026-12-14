### Changed

- cli: a runner's repository entries, its clone gate and the records for
  `maity gh` and `maity git push` take a repository path as the hub stores
  it: exactly `owner/name` on github.com and bitbucket.org, 2 to 22 segments
  on every other host, so a GitLab project in a subgroup
  (`gitlab.com/group/sub/name`) can be allowed, cloned and recorded. `*` stays
  the whole last segment (`gitlab.com/group/sub/*` allows the projects directly
  in `group/sub`), a bare `-` segment is refused, and `maity gh`, whose gh
  takes `owner/name` only, refuses a longer path in words.
