### Changed

- hub: internal clean-up with no change in behaviour (tsk-8wh9mb26enpe): the unused
  `setup_cards.view` is gone; the two withdrawals of open project transfers (into an
  organisation, started by a human) share one query, and the two consent texts of a transfer
  one builder; the "override, else personal default" rule for `not_listening.minutes` lives in
  one module that the member settings route, the owner's digest and the export read.

### Removed

- hub: the replay of `Idempotency-Key`s a member `PATCH` stored before it answered the
  member view (`member_team`, and `member` on that route). Such keys lived for a day and none
  is left, so no replay changes.
