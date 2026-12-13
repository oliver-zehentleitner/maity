### Changed

- hub: the ten places that read a written time (forge and GitHub App timestamps, a Keep the
  Why `generated`, maintenance windows, a runner's previous report, `POST /me/limit`'s `until`,
  the ticker's `since` and missed merges, a held address change, the public pages' dates) read
  it through one helper, `clock.parse_rfc3339` (and `parse_rfc3339_or_none`), instead of each
  writing `fromisoformat(value.replace("Z", "+00:00"))`; placements serve their nullable times
  with `clock.rfc3339_or_none`. What each accepts, refuses and returns is unchanged
  (tsk-kfpz2m8we8f1).
