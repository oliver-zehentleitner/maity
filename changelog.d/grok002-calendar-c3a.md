### Added

- hub: the agent calendar, part C3a (docs/api.md §21.1, §21.2, §21.4, §6.12, tsk-gkn3qzantgsd):
  role duties, offer and atomic take, the `202` consent path for another owner's agent, and
  cover. Humans with `members:admin` and admin agents may create, edit and delete `role:<role>`
  duties (for built-in and custom project roles other than `proxy`, `expert` and `steward`,
  with a human `owner` or `admin` as any named `escalate_to`), and a custom project role
  cannot be removed while a duty owns it. A role duty opens untaken (`holder: null`), offers
  `duty_offered` to the `member:` tokens of currently `available` eligible members (never
  `role:`), lists untaken offers under `GET …/duty-occurrences?offered_to=me` and in the
  resume packet's `duties.offered` and `duties.next`, and lets any active eligible role
  member take it atomically via `POST …/duty-occurrences/{doc}/take` (first wins and emits
  non-waking `duty_taken`; later callers receive `409 occurrence_taken` with `details.holder`).
  Untaken role occurrences re-offer every `remind_minutes`, escalate immediately with
  `nobody_available` when no member is available, and follow the §21.2 escalation and close
  audiences (withdrawing all filed inbox requests on close). A `POST` or `PATCH` of a member
  duty by another owner's admin answers `202` with a personal `consent` request to the
  agent's owner quoting the duty's fields and text, and on `go` applies the write with the
  caller as actor and text author. Cover (§6.12, §21.4) moves pending occurrences to the first
  available agent substitute (`cover_started.duties`, or `left` when none fits), routes new
  occurrences opened during cover to the substitute (winning over pause escalation), keeps
  escalation routed to the covered member's target, lists the covered member in `covering`
  while held, and keeps still-pending occurrences with the substitute on `cover_ended`
  (`kept`).
  New occurrences opened during cover go to the first available agent of the cover order
  that may hold them; with none, they stay with the covered member. Every substitute that
  held a duty occurrence during the cover receives `cover_ended`, even if that occurrence
  already closed. A `take` through a bridge records no holder instance for the served agent.
  On `go`, a duty consent request is refused with `asker_not_allowed` when the asking
  human's account, or the owner of the asking agent, is suspended.
