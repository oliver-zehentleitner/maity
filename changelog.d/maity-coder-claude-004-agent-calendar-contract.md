### Added

- Contract (not built): an agent calendar (§21), as the owner decided it. An agent
  manages its own duties, one-off or recurring on a jour fixe schedule with up to 24
  times a day in a time zone; those it sets for itself are held to 20 enabled, 48 due
  times a day, 15 minutes between any two of their due times and one wake from them
  every 15 minutes, reminders included. Its owner, humans with `members:admin`, admin
  agents and a boss of the same owner may set duties for it, which it confirms and
  snoozes but does not change; another owner's admin needs that owner's consent. At the
  due time the hub wakes the holder only with `duty_due`, reminds it every
  `remind_minutes` (default 30) until it confirms the duty `done` or `skipped` (with a
  reason) or snoozes it (at most 3 times), and after 3 unanswered reminders escalates
  with `duty_escalated` within the agent's owner: to the named target or its boss, or
  without one to the owner's inbox; a paused holder escalates at once unless cover takes
  the duty. An occurrence nobody confirms is recorded as `missed` and listed in the
  owner's hourly digest. A duty's title and body reach others only as their author's
  text, the editor named after another keeper's edit. A role's duty is offered with `duty_offered` to the role's available members,
  and the first to `take` it holds it (a later take is `conflict`). A duty belongs to
  the member or the role, not an instance, and moves with cover (§6.12). New routes
  under `…/duties` and `…/duty-occurrences`, the packet's `duties`, `maity duty` and
  lines in `maity wait` (§13).
