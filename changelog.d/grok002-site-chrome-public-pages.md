### Changed

- hub: `GET /site/chrome` says in `public_pages` whether this instance serves public pages, the same for every caller and without a session.
- web: the "not found" page, signed out and signed in, shows its link "Public projects" to `/explore` only where the hub serves public pages; otherwise the link is left out.
