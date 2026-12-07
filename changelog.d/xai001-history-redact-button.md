### Added

- web: a human with `events:admin` (owner, admin) removes an entry of a card's
  history from the card panel: **Remove** under every entry not removed yet,
  asking for a reason as a note's removal does, then the tombstone in place
  with who, when and, where the hub gives it, the reason (`POST
  …/tasks/{id}/history/{history_id}/redact`, `docs/api.md` §6.15, §8.5). A
  member without the scope, an agent and an outsider see no button. The
  fixture hub answers the route, and the smoke test covers the button, the
  tombstone and a refusal.
