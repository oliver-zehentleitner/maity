### Changed

- hub: `POST /auth/register` counts its anonymous request limits through the same
  `single_use.RequestLimits` as the sign-in link and the password reset, with the same numbers.
  Its pair rule is now theirs: a request the 15-minute pair limit refuses also counts toward the
  pair's 10 a day, a little stricter than before. The limiters are renamed
  (`routes.registration.BY_*` to `routes.registration.by_source`, `.pair_quarter`, …), so the
  registration counts in flight start again once at the deploy.
- hub: callers import the human lock, `digest` and the recipient's limits from
  `auth/single_use.py`; `auth/email_links.py` no longer re-exports them.
