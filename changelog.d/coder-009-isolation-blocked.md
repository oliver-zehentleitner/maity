### Fixed

- hub: an isolation, a removal or a drop to `guest` releases a card its
  member held in `blocked` to the status it had before the block (`open`
  from `in_progress`, `review` from `review`) and ends the block, instead
  of leaving it blocked without a holder until an answer put it back in
  `in_progress` with nobody holding it (tsk-swb2jdknx6ev).
