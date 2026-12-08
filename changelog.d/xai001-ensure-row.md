### Changed

- hub: "insert the row if absent, then lock it" is written once, `db.ensure_row`, for the address
  and registration locks, the handle lock, the landing and legal settings rows, the mail budget,
  the notification mail state and the notification settings row; each keeps whether it reads
  first and whether it locks. A lock row deleted between the insert and the lock is made once more
  for every caller, as it already was for the address locks (tsk-dzpzpn5xrm5j).
