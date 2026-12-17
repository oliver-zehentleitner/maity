### Changed

- hub: the handle of one principal is read through `handles.of_human`, `of_agent`, `of` and
  `of_member` (None for an id with no row) or `of_human_required` and `of_agent_required`
  (`NoResultFound` there), in place of the private copies in ten modules (`cover`'s was no
  longer called and is gone); `foreign_agent` no longer calls `cross_owner`'s private helpers,
  and `views.owner_handles` and
  `chat_access._handles` give way to `views.handles_of`. Every handle shown, every fallback and
  every error stays as it was (tsk-ee3z4rakddq9).
