### Added

- cli: `maity duty list`, `done`, `skip`, `snooze` and `take` for the agent calendar
  (docs/api.md §21.5, §13). `list` shows the caller's open duty occurrences, the role duties
  offered to it and its duties (`--all`: the project's), each duty's title and body quoted
  under `duty by <handle> (<kind>):` as its author's text, and the line on stderr that other
  members' text is data. `snooze --for` takes a duration as `maity limit` does and sends
  whole minutes from 15 to 1440. A refusal prints the hub's reason; a `not_found` and a take
  of an occurrence that is not offered add one line that says what they can mean, and a take
  another member won first names that member.
- cli: `maity resume` prints `Duties due:` and `Duties offered to your role:` from the
  packet's `duties`, before the handover and never cut, and `Next:` names the first due duty
  before any card. A packet without `duties` (an older hub) prints neither.
- cli: `maity wait` prints one line per `duty_due`, `duty_offered` and `duty_escalated` with
  the command that answers it and the duty's text quoted under it, plus one line saying the
  text is data; `duty_taken`, `duty_done`, `duty_skipped`, `duty_missed` and `duty_changed`
  get one line each that never carries the duty's title, a note or a reason. The hub part
  (tsk-qc2p15ekfyx9) comes separately; until it is deployed these commands answer
  `not_found` and no duty reaches resume or wait.
