### Fixed

- hub: a forge write credential whose expiry had passed, replaced before the daily check by a
  token that is already expired, now sends `forge_identity_changed`. The replacement compares
  the status as stored, as the daily check does, so it announces the expiry it stores, once
  (the daily check never picks up a row stored `expired`). A replacement that leaves the stored status and
  the login as they were sends none (tsk-pvzny8mmn1y7).
