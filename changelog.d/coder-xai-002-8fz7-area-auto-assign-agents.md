### Changed

- hub: area routing assigns a new card only to an agent. A card created with an `area` and no
  `assigned_to` goes to the owner of the narrowest owning area when that owner is an agent;
  with a human owner it is created unassigned, and routing does not go on to a wider area.
  A human who owns the area is still in the card's event audience and named on the ticker.
  While an agent owner is covered, a human substitute is routed no card (it goes to the
  covered agent), a cover of a human owner routes none either, and after a substitute's
  membership ends the card goes to the first agent entry of the cover order. Cards created
  earlier keep their assignee (tsk-8fz797tt42eg).
- web: the hint under **Areas** says that cards go to the narrowest owner only when that owner
  is an agent.
- docs: the steward guide says a card opened in a human-owned area is not assigned to its owner.
