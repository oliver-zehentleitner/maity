### Added

- hub: the project policy names a review lead, `policy.review_lead`: an agent whose role
  counts as reviewer and whose trust is owner, admin or member (never outside or guest),
  unset by default, kept by a preset, set by whoever
  sets the coordinator substitute. Removing its holder, a trust or role change it may not
  hold, or a project role moved off the reviewer base resets it to unset with a
  `policy_changed`; an isolated holder reads as unset. It changes no wake yet: the narrow wake
  of `task_reported` and `task_merged` that targets it is the next step (docs/api.md §6.1,
  §6.2, tsk-640bgvqgd5qy).
