### Fixed

- hub: a held `GET /me/notifications?wait` on PostgreSQL looks once right after its hold is in
  place, so a read mark or an event that commits between its opening answer and its hold is
  answered at once instead of at the 20-second safety re-check or the deadline.
