### Added

- hub: sign-up with GitHub or GitLab, part 2a (docs/api.md §2.11.3, tsk-wycwxdrk1y0q). For an
  identity no account has, the callback now runs steps 1 to 4: `404` without a verified address
  or without mail, `409 address_has_account` when the address is an account's verified address,
  and otherwise a 10-minute sign-up draft bound to the browser by the `maity_signup` cookie and
  a `303` to `/register/provider`. `GET` and `POST /auth/oauth/signup` read and use the draft
  under `allowlist` and `closed`: the `POST` answers `202 {"expires_in": 86400}` for every
  address and continues as §2.7.1's registration, whose completion asks only for the password
  again (and for a new handle when the chosen one is taken then) and links the identity in the
  transaction that claims the address. A new `start`, `POST /auth/logout`, turning the provider
  off and the draft's 10 minutes void it; turning the provider off also strips the identity from
  its pending registrations, which then complete without the link; a switch-off between the
  `POST` and the pending registration's insert after the answer, a re-enable before the insert
  included, leaves the identity out too, since the insert reads the used draft again under lock
  and the switch-off deletes it. Likewise a callback still waiting for the provider at a
  switch-off makes no draft and no session and answers the dead flow's page, never the `409` of
  an address that is an account's nor the provider's outage, since a switch-off now deletes
  consumed flows too and the callback reads its flow again under lock before it decides
  anything. The `open` path stays
  unreachable until part 2b: under `open` the callback answers step 2's page and a draft is
  `not_found`.
