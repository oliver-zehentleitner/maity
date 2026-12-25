### Changed

- docs: the sign-up with GitHub or GitLab, part 2 (docs/api.md §2.11, §2.1, §1.3, §18.4; decided
  2026-12-25, req-rn5403w6k9na, not built yet). The build split into 2a (steps 2 to 4, the draft,
  the `allowlist` and `closed` path) and 2b (the `open` path and unconfirmed accounts), and the
  nine open points decided as proposed and written into the sections they change, with §2.11.9
  as the dated index: the callback answers steps 1 and 2 with `404` and step 3 with `409`
  `address_has_account`; the sign-up under `allowlist`, `closed` and for a blocked address
  answers `202 {"expires_in": 86400}`; `GET /auth/oauth/signup` is limited to 10 per minute per
  source; turning a provider off voids its drafts while a pending registration completes
  without the link, and a new `start` voids the browser's draft; the handle suggestion looks
  nothing up; the reminder mail's words; every write that verifies an address voids another
  account's unconfirmed copy, and the hourly count is of accounts made; the handle under
  `allowlist` and `closed` is checked for taken-ness at completion; a draft lives 10 minutes
  (not 30) and `POST /auth/logout` clears its cookie. One accepted limit for an unconfirmed
  account whose provider is turned off.
