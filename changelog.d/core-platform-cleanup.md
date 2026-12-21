### Changed

- hub: **upgrade note.** A whole-number setting given with a fraction no longer starts the
  hub: `MAITY_WORKERS`, `MAITY_REPLICAS`, `MAITY_DB_POOL_SIZE`, `MAITY_DB_MAX_OVERFLOW`,
  `MAITY_DB_ASYNC_POOL_SIZE`, `MAITY_DB_POOL_RECYCLE`, `MAITY_AVATAR_DECODE_MEMORY_MB` and
  `MAITY_AVATAR_DECODES` were read as a decimal number and cut to its whole part, so
  `MAITY_WORKERS=2.9` started 2 workers and said nothing. They are now whole numbers written
  in the digits `0` to `9` alone, like the public-page settings: `2.9`, `2.0`, `2e0`, `+2`
  and a digit of another script (`²`, `٢`) stop the hub with
  `<NAME> must be a whole number from <min> to <max>` (the same message now also for a
  value outside the range). Before upgrading, check that each of these that is set is
  written as plain digits. `MAITY_AVATAR_DECODE_SECONDS`, `MAITY_DB_STATEMENT_TIMEOUT` and
  `MAITY_DB_IDLE_IN_TRANSACTION_TIMEOUT` are seconds and still take a fraction.
- hub: the app shell is composed once and kept while the dashboard's files stay as they are,
  instead of reading `index.html` and rewriting and digesting it for every answer. Each
  answer still looks at the change time and size of `index.html` and of every file under
  `/assets/`, so a shell served just after a file changed names the new dashboard; a stored
  public page is put into the same kept shell. The body, the `?v=` versions and the headers
  are the same as before.

### Fixed

- hub: the whole-number settings that were already read digit by digit take the digits `0`
  to `9` only: the caps (`MAITY_MAX_AGENTS_PER_HUMAN`, `MAITY_MAX_INSTANCES_PER_HUMAN`,
  `MAITY_MAX_ORGS_PER_HUMAN`, `MAITY_MAX_PROJECTS_PER_OWNER`, `MAITY_MAX_ATTACHMENT_STORAGE`,
  `MAITY_MAX_ATTACHMENT_STORAGE_PER_PROJECT`, `MAITY_MAX_READS_PER_MINUTE`,
  `MAITY_MAX_ALIASES`, `MAITY_MAX_STARRED_PER_HUMAN`), `MAITY_HSTS_MAX_AGE`,
  `MAITY_SECOND_FACTOR_WRONG_PER_DAY` and the four `MAITY_PUBLIC_PAGES_*` numbers. A digit
  of another script was taken as its number when the number was in range (`٢` as 2), and a
  superscript digit (`²`) or a number of more than 4300 digits ended the start with a
  traceback; each now stops the hub with the setting's own message, as any other wrong
  value does.
- hub: the app shell's route no longer looks at the dashboard's files on the event loop; it
  does so in a worker thread, so a slow disk does not hold every other request.
- hub: the app shell's `maity-web-version` is the digest of the `index.html` it was made
  from. The file was read once for the document and once more for the version, so an
  `index.html` replaced in between went out as the old document named as the new dashboard;
  `Maity-Web-Version` on the API's answers then agreed with it, and a dashboard that was
  open did not show that an update was there.
- hub: a background worker whose start fails while the hub starts no longer leaves the
  workers started before it running: they are stopped, in the order a shutdown stops them,
  and the database connections are closed. The start and stop order of a hub that starts
  is unchanged.
- hub: `maity-hub owner create`, `second-factor reset` and `account unsuspend` close their
  database connections when they refuse a database that `maity-hub migrate` has not brought
  up to date, and `loadtest seed`, `loadtest purge` and `attachments copy-to-s3` close them
  when they end; they were left open until the process ended.
