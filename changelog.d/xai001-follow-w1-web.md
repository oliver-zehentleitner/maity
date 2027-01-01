### Added

- web: Follow and Unfollow on a person's view (`/<handle>`, `PUT` / `DELETE
  /people/{handle}/contact`) and the human-only **Following** tab under Your
  account (`/account/following`) showing both the **Following**
  (`GET /me/contacts`, with Unfollow) and **Followers** (`GET /me/contact-of`)
  lists, paged and without counts.

### Changed

- web: `links_visible`'s `friends` option now reads "People you follow" across
  all ten catalogs, dropping the "following is not there yet" note.

### Fixed

- web: in the Following list, a failed Unfollow is said in its own row, so a
  later success on another row or a page load no longer erases it, and that
  failure or its saving note appears on its own line below the person, also
  on narrow screens; a failed
  Follow, Unfollow or Load more gives the keyboard focus back to its button
  unless the focus moved elsewhere meanwhile.
