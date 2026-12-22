### Changed

- hub: the shared pool's PostgreSQL `application_name` is now `maity-hub-shared`
  (was `maity-shared`), so a `maity-hub%` filter on `pg_stat_activity` covers all
  five pools; operators who filter on `maity-shared` need to update that filter
  (tsk-avvk7hp1a6n1).
