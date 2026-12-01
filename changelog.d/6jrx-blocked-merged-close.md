### Added

- hub: the card read carries `status_before_block`, the status a `blocked` card returns to when
  its request is answered (`in_progress` or `review`), `null` on a card that is not blocked.
- web: the board offers Done to the done authority on a card blocked from review whose pull
  request is observed merged (§6.6), as the hub already allowed through the API; not under
  `reviewer_and_tester`.
