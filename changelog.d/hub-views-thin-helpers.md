### Changed

- hub: since when a credential counts as revoked is one rule,
  `runner_revoke.effective_revoked_at`, read by the credential counts, the
  credential view and `runner_revoke.due`; no answer changes.

### Removed

- hub: `views.event_view`, which nothing called, and the forwarders
  `views.watching` and `views._release`, now written at their one caller; no
  answer changes.
