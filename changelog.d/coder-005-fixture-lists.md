### Changed

- web: the fixture hub reserves the hub's words: an organisation's handle is never one of the hub's
  reserved first segments (`api`, `terms`, … now refused as `reserved`), and a slug never one of its
  route words or project views (`team`, `settings`, `why`, … refused; `contracts`, `group-chats` and
  `releases` free, as on the hub).
- web: the fixture hub's landing save and preview refuse a default language that is no page language
  at `default_language`, and an enabled page without a page in it at `pages.<tag>`: `required`, as the
  hub does; a preview is checked as an enabled page.
- web: `make -C web check` reads the copied word lists in one literal form only and refuses every
  other shape with its line; no drift between the copies and the hub is accepted any more.
