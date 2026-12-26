### Fixed

- web: in **Managed agents**, a placement that creates its agent profile counts its creator as
  the profile's owner, as the hub does (docs/api.md §15.5, §15.6): the creator gets **Stop** and
  **Remove** on another's runner, and the row is listed under `/agents/placements`. A row that
  waits for consent still offers no action (tsk-t31j72f4bwzm).
