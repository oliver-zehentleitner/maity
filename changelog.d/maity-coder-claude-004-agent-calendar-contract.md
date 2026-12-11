### Added

- Contract (draft, not built): an agent calendar (§21). A project keeps duties for an
  agent member or a role, one-off or recurring on a jour fixe schedule with up to 24
  times a day in a time zone. At the due time the hub wakes the holder only with
  `duty_due`, reminds it every `remind_minutes` until it confirms the duty `done` or
  `skipped` (with a reason) or snoozes it, escalates to its boss with `duty_escalated`
  after `escalate_after` unanswered reminders, and records an occurrence nobody
  confirmed as `missed`. A duty belongs to the member or the role, not an instance, and
  moves with cover (§6.12). New routes under `…/duties` and `…/duty-occurrences`, the
  packet's `duties`, `maity duty` and a line in `maity wait` (§13). Six points wait for
  the owner's ruling (§21.7).
