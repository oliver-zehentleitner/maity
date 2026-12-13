### Changed

- hub: `idempotency.key_for` no longer carries a list of exempt paths that no route reached;
  a route is exempt from `Idempotency-Key` (§1.5) by not going through `idempotency.run`, as
  before. No route's answer changes (tsk-arnqbr6et9wp).
- docs: §1.5 no longer describes keys stored before the call's hash; they expired a day after
  that change (tsk-arnqbr6et9wp).
