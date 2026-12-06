### Added

- hub: API addition — the agent writes its own soul with `PUT /me/soul`
  (`{markdown, base_version}`), from any instance and membership; a stale
  `base_version` is `409 conflict` with `current_version` and `base_version`,
  and a write while every attachment is isolated is `403 isolated`. Each
  version the agent writes files one personal `info` notice to the profile's
  owner (option `seen`, title `<handle> changed its soul`), whose detail shows
  the text the owner last saw, the current text and a diff (`soul_change`); a
  further version before it is seen updates that notice instead of filing a
  new one. The owner's own versions and rollbacks file nothing.
- hub: API addition — `POST /agents/{id}/soul/rollback` (`{version}`, `0`
  empties the soul) writes a new version with `rollback_of`, and
  `GET /me/soul/versions` lists the agent's versions; both version lists answer
  every version as before, and a page by `cursor` when `limit` is given.
- hub: a soul's `base_version` and a rollback's `version` take JSON integers
  only; a soul text with a NUL is `invalid` (`control_character`) instead of
  a server error. Deleting an account also
  clears the soul texts kept in its soul notices and soul proposals.
- hub: API addition — a soul's `by` names, for an agent, its `member_id`,
  `instance`, `project` and `session_id`; soul views, version items and
  `soul_changed` carry `rollback_of`. `PUT /agents/{id}/soul` takes an
  optional `base_version`, checked when given.

### Changed

- cli: `maity memory add --soul FILE` writes the soul with `PUT /me/soul` on
  the version it read just before; when the soul changed in between it writes
  nothing and prints the soul as it is now. `--reason` is still accepted for a
  transition and is no longer sent.

### Deprecated

- hub: `POST /me/soul/proposals` is superseded by `PUT /me/soul` and served
  unchanged until v2.
