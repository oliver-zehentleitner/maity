### Fixed

- hub: two long-polls of one device code or one bell session on one replica now leave exactly
  one of them superseded, also when the older wait's announcement reaches the database after
  the newer one's. On PostgreSQL both could end as `superseded` and neither kept waiting; the
  newer wait now wins by its start on the database clock, as the events waits already did, and
  the later arrival where no clock is announced (tsk-javm686g22kx).
- hub: a device-code long-poll that is already superseded when its loop starts (a newer wait of
  its key took over before it entered the registry) answers `superseded` at once, instead of
  first sleeping the 2 s fallback on PostgreSQL or the poll elsewhere, and also when its
  registration used up its whole budget, where it answered the opening body as an ordinary
  timeout (reviews of #2581).
- hub: a device-code long-poll decides `superseded` once, after its loop: a wait that a newer
  one of its key replaced while it read the status answers `superseded` even when that read found
  the status unchanged after its budget was up (Codex closure of #2581).
- hub: a displaced pending-cookie long-poll whose sign-in completed while it was paused answers
  `superseded`, not 404: it looks at `superseded` right after its pause, before it reads the
  status (Codex closure of #2581).
