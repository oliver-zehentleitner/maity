### Added

- hub: the agent calendar, part C3b (docs/api.md §21.4, tsk-gkn3qzantgsd): membership
  lifecycle hooks and handover/dormancy reminder handling. When a member leaves or is removed
  from a project, its enabled member duties are disabled (`by: null`, `duty_changed`), cannot be
  re-enabled by `PATCH`, their pending occurrences end as `skipped` (`member_removed`), any
  pending role-duty occurrences it held go back on offer (`holder: null`, `duty_offered` to
  remaining available role members, or `nobody_available` escalation when none is available),
  and any duty naming it in `escalate_to` resets to `reports_to` (`by: null`, `duty_changed`).
  When an agent member is isolated or lowered to `guest`, its member duties stay `enabled`
  while paused (`next_due_at: null`, including on create or edit while paused, opening no
  occurrences while it lasts), their pending occurrences end as `skipped` (`member_isolated` or
  `member_guest`), held role-duty occurrences go back on offer, and demotion to `guest` resets
  `escalate_to` to `reports_to` (while isolation keeps it and passes it over at escalation).
  When a substitute holding another member's pending member-duty occurrence leaves, is
  isolated, or is demoted to `guest`, the occurrence routes to the next eligible substitute
  while the owner is covered, returns to the owner otherwise, or ends `skipped` with the
  lifecycle reason if neither can hold, and `covering` stops listing the covered member under
  that substitute. When isolation is lifted or trust is raised from `guest` (and neither still
  holds), enabled member duties restart counting due times from that moment with no catch-up
  for the paused interval, and any one-off duty whose due time passed while paused is disabled
  by the hub. Reminders for a held occurrence whose instance was replaced (§6.17) follow the
  full replacement chain to the active successor's `instance:` token while any traversed
  instance acknowledged the previous `duty_due`, and fall back to `member:` if the successor
  is dormant.
