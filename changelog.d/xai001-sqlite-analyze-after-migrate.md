### Fixed

- hub: on SQLite, `maity-hub migrate` ends with `ANALYZE` (sampled, a failure only logged), so the
  planner's choice between indexes of `event` follows the data and no longer an index's number of
  leading columns: the reads that name a kind and a set of subjects stay on `ix_event_subject`
  when a wider index exists (`swarm` durations, the account export's withdrawn requests, the jour
  fixe's redaction line). PostgreSQL and MariaDB are unchanged (tsk-0y9zaq7ezqye).
