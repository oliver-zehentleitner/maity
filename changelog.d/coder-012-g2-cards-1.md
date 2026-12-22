### Changed

- hub: card clean-up 1 of 3, with no behaviour change. A card event's audience reads the
  member ids of all its parties in one query and keeps their order. The probe and the merge
  share one rule for the report as the agent sent it (`merged.as_sent`); the probe still
  compares those reports as dicts. `already_claimed` reads the lease's end through the same
  check as the other card routes. The card routes' own helpers for the caller's membership
  under the project lock and for one card of the project are public
  (`tasks.locked_membership`, `tasks.project_card`) for the board, contract text, restricted
  text, takeover and notification routes that use them; the board's own wrapper is gone
  (tsk-wfmyqaye48m7).
