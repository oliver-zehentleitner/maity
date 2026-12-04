### Added

- hub: a key rotation warns the humans whose recovery codes it ends. Every start with
  `MAITY_SECRET_KEY_OLD` set, and every `maity-hub rekey` run that is not a dry run, tells
  each enrolled human with unused codes under the old key who was not told yet, once per
  human and rotation, and again about every 90 days while they still hold such codes (the
  warning's record expires with the account records): `second_factor_changed` with
  `change: recovery_codes_expiring` and
  `rotation` (the old key's id), a security notification with its mail at once. The mail says
  why and where to make new codes. `GET /auth/second-factor` adds `recovery_codes_expiring`,
  and `recovery_codes_left` counts only codes that work, so after the rotation a human whose
  codes were all under the old key reads 0. `rekey` names the humans with codes on the old
  key apart from those whose codes an earlier rotation already ended, and a dry run says how
  many it would warn.
- web: Security warns while recovery codes stop working with a key rotation, and says so
  when an enrolled human has no code that works; the banner on every page warns too, in
  ten languages, until new codes are made. Neither asks while the instance has the second
  factor off.

### Changed

- hub: recovery codes from before the hub stored their key id are labelled with the old
  key when a rotation starts, so they are told apart from live ones once it ends.
