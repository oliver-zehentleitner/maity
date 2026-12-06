### Fixed

- hub: `GET /landing`, `GET /legal`, `GET /site/chrome` and
  `GET /auth/pages/{page}` answer `304` to `If-None-Match: *` and to a weak
  tag (`W/"…"`) of the current ETag, as every other route that answers `304`
  already does (RFC 9110 §13.1.2); before, only the exact tag matched.

### Changed

- hub: every route that answers `304` itself reads `If-None-Match` by one
  rule (RFC 9110 §8.8.3, §13.1.2). `*` is a wildcard only when it is the
  whole field, and the list splits at commas only outside quotes. A tag
  holding a comma or a `*` (`"alpha,*,omega"`) is one tag and answers `200`
  unless it is the current one, and `"x", *` or `W/*`, which are no valid
  header values, no longer count as `*`. Before, some routes split inside
  quotes and took such a `*` as the wildcard.
- hub: the presence minutes a jour fixe's moderator order counts skip a
  minute already counted on SQLite and MariaDB too, as on PostgreSQL,
  instead of failing the pass.
