### Changed

- hub: `views.py` is split by what it shows: `member_views`, `task_views`,
  `event_views` and `project_views`, with the member-id and handle readers in
  `principals`, the deleted-account shaping in `deleted_accounts` and `ts` in
  `clock`. No `maity_hub.views` module is left and nothing re-exports the old
  names. The code moved as it was; of the 28 function-local imports the views
  held, 22 now stand at the top of their module, and the readers of a member
  id or a handle in other modules import `principals` at the top as well. No
  answer changes.
