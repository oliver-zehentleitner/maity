### Changed

- hub: card clean-up 3 of 3, with no behaviour change. Every `task_updated` of a card,
  except two kept for their own fix (a removed arbiter's reset and a redacted jour fixe
  proposal), is written through one `card_events.emit_task_updated`: the payload as each
  writer builds it, keys in its order, the card's audience with that writer's own parties
  and extra readers, its actor and the card as subject (tsk-wfmyqaye48m7).
