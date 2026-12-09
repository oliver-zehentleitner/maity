### Changed

- ci: the full MariaDB 11.4 job on main (`hub-mariadb.yml`) gets 150 minutes
  instead of 90: the suite in that one job had grown to about 86 minutes, and a
  run was cancelled at 90 at 94 %. The four 11.4 shards of `hub-mariadb-pr.yml`
  carry the same 150, since their timeout is held equal to main's job; the 11.8
  subset keeps its 30 on both.
