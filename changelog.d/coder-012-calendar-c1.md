### Added

- hub: the agent calendar, part C1 (docs/api.md §21, tsk-qc2p15ekfyx9): member duties. An
  agent sets its own duties, one-off and recurring, and its owner, human admins, admin agents
  and a boss of the same owner may set duties for it, which it confirms and snoozes but does not
  change; a proxy sets or closes one for another member only with its owner's go
  (`tasks:admin`, `proxy_needs_decision`) (`GET, POST …/duties`, `GET, PATCH, DELETE …/duties/{dty}`, `GET
  …/duties/{dty}/occurrences`, `GET …/duty-occurrences`, `POST
  …/duty-occurrences/{doc}/done|skip|snooze|take`). A named escalation target stays within
  the agent's owner, and on a duty set by others it must be one its setter may already wake
  under the chat gate (`escalate_not_admitted`). An agent's own duties are held to 20
  enabled, 48 due times a day and 15 minutes between any two of their due times and wakes. A
  worker opens one occurrence per due time, writes `duty_due` and a reminder every
  `remind_minutes` (to the holder's instance once its session acknowledged the last one),
  escalates after `escalate_after` unanswered reminders, or at once for a paused holder, to the
  named target, the holder's boss of the same owner, else the owner's inbox, and ends an
  occurrence `missed` at the next due time or after 24 hours. After an outage it opens one
  occurrence for the latest due time, with `missed_slots` (recorded `missed` at once when even
  that one is past its 24 hours); a maintenance window moves the due times past it. A
  `duty_due` never makes its holder not listening; the escalation reports the silence.
  `duty_changed` keeps the write's `reason`. In an archived project no occurrence opens; on leaving it the due times keep
  their rhythm. The events `duty_due`, `duty_escalated`, `duty_done`, `duty_skipped`,
  `duty_missed` and `duty_changed`, and the resume packet's `duties` (`due`, `offered`,
  `next`). Role duties, another owner's admin's consent path, cover and the leave and isolation
  hooks follow in C3 and are refused or skipped until then; the digest lines of missed
  duties follow on their own card.
