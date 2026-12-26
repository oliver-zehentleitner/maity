### Added

- hub: sign-up with GitHub or GitLab, part 2b-ii (docs/api.md §2.11.3 and §2.11.4,
  tsk-wycwxdrk1y0q). The guard is lifted: under registration mode `open`, with a provider on,
  `POST /auth/oauth/signup` makes the account at once and unconfirmed. Nothing turns on by
  default: a fresh instance's registration is `closed` and every provider off. Under
  `second_factor: email` the sign-up ends in a second-factor session whose mail factor goes to
  the unconfirmed address, checked at the moment of sending, and whose verify also confirms the
  address; such a session may replace the address or delete the account with the password in
  the body. A reminder with a new link and code goes 24 hours before the 7-day deadline; at the
  deadline the account is deleted with everything it made, its handle free at once and its
  address not blocked (rate counters keyed by an address are left to expire), by the hourly registrations pass, which closes a registration still
  pending for it and never expires it at day 30 instead; from the deadline on nothing confirms
  the address. `POST /me/deletion` deletes
  an unconfirmed account at once (`200 {"deleted": true}`). The instance admin approves only a
  confirmed address (`409 conflict`, `address_unconfirmed`), sees `address_confirmed` in `GET
  /admin/registrations`, and a rejection before confirmation deletes the account without mail
  or block. An account under moderation is deleted only once the hold is resolved; a rejection
  meanwhile is `409 conflict`, `moderation_hold` (lead rulings, seq 329699 and seq 329731).

### Changed

- hub: `maity-hub loadtest purge` walks the foreign keys through a module it now shares with
  the end of an unconfirmed account; what it deletes and refuses is unchanged.
