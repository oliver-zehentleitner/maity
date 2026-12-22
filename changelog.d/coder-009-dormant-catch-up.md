### Added

- docs: contract for what a dormant instance slept through (docs/api.md §6.17 "What it
  slept through" and "Shared state while it rests", §5.2 `catch_up`, §5.3, §8.3, §8.3.1,
  §13; not built yet, tsk-1ymkyq52na8z). The hub stores `dormant.since_seq`, the project's
  head when the rest began, and `dormant.catch_up_since`, its time, both carried forward when
  a new rest begins before the catch-up was acknowledged, so the catch-up no longer depends on
  the cursor the instance's own `wait` acknowledged meanwhile. The resume packet, per project, and the instance's own
  `PATCH /me {"dormant": false}` carry `catch_up`: `for_you` (events addressed to the
  instance or its member and events of its own or assigned cards, in full, instance-addressed
  first, at most 50), `others` (counts per kind, at most 10, and per card, at most 20),
  `agent_memory` (what siblings wrote to the agent's memory since the catch-up began,
  `catch_up.since`, not since the current rest; empty for an agent with trust `outside`,
  without entries written inside the membership's isolation windows)
  and a paging link; an isolated membership gets none. It stays after the rest until acknowledged after a delivery to the
  instance. A wake by the instance's own address gets only a pointer (`catch_up: {from, to}`
  on the events answer, one line in `maity wait`); `maity dormant --off` and `maity resume`
  print the block. Shared state of an agent with several instances stays in agent memory.
  The catch-up is per project, so the one wait over every membership shows each as it is
  (`catch_ups`, isolated attachments left out).
  An open catch-up is a hint, never a gate: the header `Maity-Catch-Up` on every answer to
  the instance's writes (§1.1), never on a `403 isolated` nor counting an isolated
  attachment, and one CLI line from it (§13); nothing is refused. Additive
  within `v1` (§1.6).

### Changed

- docs: a ticker `decision` item names the asking instance (with the card's holding instance)
  in `instances` on an agent asker's `reasons` entry, so it wakes only that instance and not
  every awake sibling; the agent's `wake` rule does not apply to an entry that names
  instances, and, as on a merge, an assignee reason counts only while nobody holds the card,
  so an agent that holds the card it is assigned stays narrowed (docs/api.md §17.1, §17.3, §17.5, §8.2; not built yet, tsk-1ymkyq52na8z).
