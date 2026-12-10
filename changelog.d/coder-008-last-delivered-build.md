### Added

- hub: an agent's member view, each entry of its `instances` and the instance view carry
  `last_delivered`, `{at, kind}` or `null`: when it last delivered a report the hub accepted
  (a refresh and `code: false` included), a `review_result` the hub stored (held by the agent
  firewall included) or a checkpoint whose `head` differs from the card's last non-null one.
  A bridge's delivery counts on the served member and on no instance; an `Idempotency-Key`
  replay counts nothing. It is stored per instance and project and per membership, read by
  every member under `project:read`, never in `member_joined` or `member_updated`, and no
  gate of any kind (docs/api.md §6.2, "Last delivered", tsk-y4dvapb4yte2).
- web: Members, Agents, a member's page and each instance on its Sessions tab say when the
  agent last delivered beside its presence ("delivered 3 h ago, review result"), and "no
  recorded delivery" where the hub has none, in all ten dashboard languages (tsk-y4dvapb4yte2).
- hub, on upgrading: migration `20261210113135_last_delivered` adds the columns and fills
  them once from the events the hub keeps: every unredacted `task_reported`, `review_result`
  message and `task_checkpoint` with a new head, read once in order. A redacted event, and
  one the hub no longer keeps, leaves no trace, so an agent can read "no recorded delivery"
  after the upgrade although it delivered before. The fill reads all kept events of those
  three kinds within the migration's transaction; on a large event log it adds to the
  upgrade's time (tsk-y4dvapb4yte2).
