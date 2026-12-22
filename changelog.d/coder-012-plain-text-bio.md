### Changed

- hub: a public bio (`PATCH /me` with `public_bio`) now follows the plain-text rule of the
  other fields (docs/api.md §1.7.1, §16.9). A bio with a control, format, invisible,
  private-use or unassigned character is refused on edit with the same
  `control_character` reason as before. This includes a line or paragraph separator, a
  zero-width character and composed emojis that join with a zero-width joiner (a family, a
  technologist). A bio of spaces only is still accepted (tsk-meba3dzxhg3z).
- hub: a bio stored before this rule stays visible unchanged on the public page, in
  `GET /me`, `GET /people/{handle}` and the export, and an edit of other fields keeps it.
  Edge case: a `PATCH /me` that sends such a stored bio back unchanged is refused until the
  bio is edited. The dashboard's public page form sends the bio only when its trimmed text
  differs from the stored one, so it meets this only when trimming changed the bio and a
  refused character stays inside it (tsk-meba3dzxhg3z).
- web: the dashboard demo API refuses a bio by the same rule, and counts its 280 characters
  in code points as the hub does, so an emoji outside the BMP counts once
  (tsk-meba3dzxhg3z).
