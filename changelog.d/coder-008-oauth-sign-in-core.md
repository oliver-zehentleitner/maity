### Added

- hub: sign-in with github.com or gitlab.com for an identity already linked to an account
  (`docs/api.md` §2.11, part 1): `POST /auth/oauth/{provider}/start` and the provider's
  callback `GET /auth/oauth/{provider}/callback`, with `state`, PKCE (S256), GitLab's OpenID
  Connect `nonce` and RS256 ID token, the flow cookie `maity_oauth` and a single-use flow. The
  session it makes has `method: provider`, owes the second factor like every first factor and
  is never in good standing on its own. An identity no account has gets a page and nothing
  else: the sign-up, unconfirmed accounts and linking come later.
- hub: what the callback believes is held tight: the callback only on its path spelled
  exactly (no percent-encoded spelling, from any site); GitHub's code exchange only on
  exactly `200`; a GitLab key only an RSA key of 2048 to 8192 bits meant for RS256 (`alg`,
  `key_ops`, a `kid` named once), read again at most once in 5 minutes, failed reads
  counted; `azp` the client's whenever present; a token or answer naming a key twice, a
  malformed claim and a name with a control character all `provider_unavailable`, never a 500.
- hub: `MAITY_SIGN_IN_GITHUB`, `MAITY_SIGN_IN_GITLAB` and their `…_CLIENT_ID` and
  `…_CLIENT_SECRET`; `providers` in `GET, PATCH /admin/settings/sign-in` and in `GET
  /auth/methods`. Off by default.

### Changed

- hub: upgrade note: the migration `20261212105343_oauth_sign_in` adds the tables
  `oauth_flow` and `sign_in_identity` and the column `human_session.provider`; it backfills
  nothing. Nothing changes until a provider is switched on: register the callback
  `<MAITY_PUBLIC_URL>/api/v1/auth/oauth/<github|gitlab>/callback` at the provider, put the
  client secret in a Secret, then set the switch. `MAITY_SIGN_IN_GITHUB=1` (or `_GITLAB`)
  without both client settings stops the hub at start.
