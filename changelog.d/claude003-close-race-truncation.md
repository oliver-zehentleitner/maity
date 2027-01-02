### Fixed

- hub: the close race test on MariaDB takes the `SHOW ENGINE INNODB STATUS`
  output as truncated only at the server's mark line `... truncated...`
  inside its TRANSACTIONS section, no longer at the bare word anywhere, which
  another statement's `paths_truncated` made it reject and poll again
  (tsk-an3fq1nfax8h).
