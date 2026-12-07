### Changed

- hub: on MariaDB the database now checks `avatar_image.source` and `avatar_size.source`
  exactly, so a source with a trailing space (`'forge '`) is refused as it already is on
  PostgreSQL and SQLite. The migration `20261207025158_avatar_source_exa` stops with each
  table's count and every such value if a stored row holds one, and changes nothing; the hub
  writes none, and such rows can be corrected or deleted before running it again.
