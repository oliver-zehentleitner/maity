### Changed

- hub: migration `20261213011231_verdict_set_seq` indexes `chat_verdict.set_seq`, so the
  redaction of a `chat_verdict` event clears its verdict's sentence through an index instead
  of reading every verdict on PostgreSQL and SQLite (MariaDB had one for the foreign key). It
  drops `ix_placement_credential_id`: `uq_placement_credential_id_active` starts with
  `credential_id` and serves the lookups by credential and the foreign key. The downgrade
  restores the old index and drops the new one (tsk-fscx0prcg7pj).
