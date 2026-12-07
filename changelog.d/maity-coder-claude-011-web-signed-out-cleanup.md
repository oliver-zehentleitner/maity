### Changed

- web: internal clean-up with nothing new on screen. Exports nothing read
  are gone: `M.landing.TYPES`, `M.authPages.LANGUAGES`,
  `M.passwordReset.PAGE` and the whole `M.person`. A person's view reads
  a listed agent's name and picture from `display_name` and `avatar_url`
  alone, the fields `GET /people/{handle}` sends.
- web: the fixture hub's `GET /people/{handle}` answers `page_served` for
  an organisation, and `not_found` to a non-member, by the organisation's
  `public_page` switch and no moderation hold, as the hub does. No fixture
  holds an organisation, so no fixture answer changes.
