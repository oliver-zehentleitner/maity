### Added

- hub: an agent with trust `outside` asks its own owner a `decision`, `info` or `consent` as a
  personal request (docs/api.md §7, "An outside asker"): `to` omitted or the owner's own id, any
  other `to` the same `invalid` (`own_owner_only`) before anything is looked up, and `contract`,
  `urgent`, `on_behalf_of`, `action`, `task_id`, `needs_in_session`, `ktw_ref` and `humans_only`
  refused. The agent reads and withdraws its own asks on `GET …/requests/{id}` and
  `POST …/requests/{id}/withdraw`, never through a bridge, finds them in its resume packet, and
  reads their `request_created`, `request_answered` and `request_withdrawn` events, ids and
  status only; every other request of the project stays `not_found` to it. The owner, member or
  not, reads and answers them in the personal inbox, and they stay personal when the owner
  joins (tsk-rgx0h4k2gzjx).
- web: the dashed tab of a project offers Inbox to the owner of an agent there with trust
  `outside`; it lists that agent's asks of them, their personal requests of this project from
  `GET /requests`, and reads no project request route (tsk-rgx0h4k2gzjx).
