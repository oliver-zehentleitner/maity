### Fixed

- hub: on SQLite, `maity-hub migrate` ends with `ANALYZE` (read in full, a failure only logged), so
  the planner's choice between indexes of `event` follows the data and no longer an index's number
  of leading columns: the reads that name a kind and a set of subjects stay on `ix_event_subject`
  when a wider index exists (`swarm` durations, the account export's withdrawn requests, the jour
  fixe's redaction line). The read of the review results named by their pull request alone no
  longer names `subject_id IS NULL` in SQL, so statistics do not make SQLite scan every message of
  the project for it. PostgreSQL and MariaDB are unchanged (tsk-0y9zaq7ezqye).
