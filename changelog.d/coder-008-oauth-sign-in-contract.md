### Added

- docs: contract for signing up and signing in with GitHub or GitLab (gitlab.com) (docs/api.md §2.11,
  with pointers in §1.3, §1.7, §2.1, §2.3, §2.6.1, §2.6.5, §2.6.6, §2.7.1, §2.7.5, §2.8.2, §2.8.4,
  §2.8.5, §2.8.8, §2.9, §12, §16.4, §16.11, §16.12, §16.14, §18.1 and §18.4; not built yet).
  Each provider is off by default and keeps its client secret in a Secret. A provider is a
  linked alternative and a first factor; every account keeps a password and an address the hub
  verified.
  Under `open` a new human starts with the provider alone. The account stays unconfirmed and
  limited until the hub's mail is confirmed from the account's own session. It reaches nobody
  else, the confirm gives no good standing, and it is deleted after 7 days if never confirmed.
  Under `allowlist` and `closed` the address is proved before an account exists.
  A provider session is in good standing only with TOTP or "This was me". Linking needs the
  password and step-up. The callback checks `state`, PKCE and the ID token strictly, and no
  provider token is kept. A maintenance window keeps the sign-in of linked accounts open and
  refuses sign-up and linking. Under `second_factor: email`, an unconfirmed account's
  second-factor session can replace its address or delete the account with the password, and
  `GET /auth/session` says whether the address is unconfirmed or was taken. An unconfirmed
  account waiting for approval can re-authenticate to delete itself. A rejection before the
  address is proved sends no mail and blocks no address. An unconfirmed address that is blocked
  or another account's gets no link or code, with each route's usual answer, and a blocked address
  is never confirmed. A GitLab identity without a verified
  address still signs in when linked. Self-hosted GitLab comes later.
- web: words for the error code `provider_unavailable` in every catalog.
