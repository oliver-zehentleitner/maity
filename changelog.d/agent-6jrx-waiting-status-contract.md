### Added

- docs: contract for a card that waits on a dependency (docs/api.md §6.34, with pointers in
  §1.3, §1.7, §2.3, §5.2, §6.4, §6.5, §6.11, §6.13, §6.15, §6.19, §6.22, §6.33, §8.2 and §13;
  not built yet).
  The card gets the status `waiting`, between `proposed` and `open`, with `waits_for`: cards
  of the project and pull requests the hub observes. The creator or `tasks:admin` sets it,
  the holder too, which ends the claim. A claim on it is `card_waiting` with what it still
  waits for. When every entry is done, cancelled, merged or closed, the hub moves the card to
  `open` with a `task_updated` that carries `resolved` and wakes the assignee and the
  watchers. The board shows it as a column of its own, and the counts keep it out of `open`.
- web: words for the new error code `card_waiting` in every catalog, so the dashboard names it
  once the hub sends it.
