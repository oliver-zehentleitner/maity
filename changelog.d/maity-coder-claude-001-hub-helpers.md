### Fixed

- hub: `GET /landing`, `GET /legal`, `GET /site/chrome` and
  `GET /auth/pages/{page}` answer `304` to `If-None-Match: *` and to a weak
  tag (`W/"…"`) of the current ETag, as every other route that answers `304`
  already does (RFC 9110 §13.1.2); before, only the exact tag matched.

### Changed

- hub: every route that answers `304` itself reads `If-None-Match` by one
  rule. `W/*`, which is no valid header value, no longer counts as `*` for
  avatars, project images, attachments and the landing files.
- hub: the presence minutes a jour fixe's moderator order counts skip a
  minute already counted on SQLite and MariaDB too, as on PostgreSQL,
  instead of failing the pass.
