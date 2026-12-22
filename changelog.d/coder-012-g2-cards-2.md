### Changed

- hub: card clean-up 2 of 3, with no behaviour change. A new `card_events` module holds what
  card writes share: the audience of a card event (moved from the card routes, which still
  offer it), the parent's `children` announcement after a child's change (`touch_parents`),
  and the columns every close sets (`closing`). The card routes, moderation's removal and
  the merge's own close use them, each with the actor, event order, payload and close
  moment it had. The `children` counts come from one `views.children_counts`, which the
  card view reads too; the parent's announcement no longer builds the whole card view to
  read them (tsk-wfmyqaye48m7).
