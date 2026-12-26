### Added

- hub: sign-up with GitHub or GitLab, part 2b-i (docs/api.md §2.11.3 and §2.11.4,
  tsk-wycwxdrk1y0q). The `open` path and unconfirmed accounts are built and tested, behind a
  guard that keeps the path off until part 2b-ii: under `open` the callback still answers step
  2's page. Behind the guard, `POST /auth/oauth/signup` under `open` makes the account at once,
  unconfirmed, with the identity linked, and mails a link and a six-digit code to the address.
  An unconfirmed account and every agent it owns are refused every write off §2.11.4's list
  (`403 forbidden`, `address_unconfirmed`), checked before every route, so a route added later
  waits too; others do not find it by handle, contact or invitation; its profile, presence and
  project pages stay private. `GET /me` carries `member.address_confirmation` and `GET
  /auth/session` `unconfirmed`. `POST /me/address-confirmation` sends again or replaces the
  address, 3 times a day, with the same answer for every address, and `POST
  /me/address-confirmation/confirm` confirms by token or code from the account's own session,
  five wrong codes voiding them. Every write that verifies the address on another account voids
  it in its transaction (`address_taken`, the address then `null` in `GET /me`). The
  confirmation calls answer `202 {address_confirmation}` and `GET /me`'s body, a wrong code
  `400` `mismatch`, as docs/api.md §2.11.4 now writes (lead ruling, seq 329678); they are
  reached from an unconfirmed account's enrolment session too, a send without an address
  checks and mails the address the account holds under the locks, and an unconfirmed
  account's project edits are checked per field. The open path applies the registration checks
  (§2.11.3), and a code sent after the address was taken meanwhile is `404`, as after the claim.

### Changed

- hub: the hour's budget of new accounts (`max_new_accounts_per_hour`) counts accounts made, so a
  deleted account gives its place back no sooner than the hour.
- hub: a provider sign-up's insert of its pending registration locks the used draft before the
  address and the earlier pending registrations, the order a provider's switch-off takes them,
  so the two cannot deadlock on PostgreSQL or MariaDB.
