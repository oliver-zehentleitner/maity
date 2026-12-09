### Changed

- hub: internal clean-up of the start tabs and the stars with no change in behaviour
  (tsk-eenx7q9thxyz): where a human's membership is made (an accepted invitation, an
  organisation's owner in its project, a new project), one call, `start_tabs.membership_made`,
  locks the human's row once and writes `start_tabs` and `starred` in at most one statement,
  where two helpers each locked and wrote the row. `PATCH /me` checks both lists against one
  reader of the human's current memberships (`start_tabs.memberships`, an active membership).
  `start_tabs.append`, `stars.drop` and `stars.store` are gone.
