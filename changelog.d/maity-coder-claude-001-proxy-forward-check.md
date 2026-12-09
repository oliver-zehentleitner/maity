### Changed

- hub: a proxy forwards a decision request as it answers one, only for its owner:
  `POST …/requests/{id}/forward` takes `on_behalf_of` (a member with trust `owner`), checked
  where an answer checks it, after `action_needs_owner`. Without it a proxy's forward is
  `forbidden` (`proxy_relays_only`) and the request stays with its holder; a name that is no
  owner is `invalid` (`not_a_member`, `not_an_owner`), and `on_behalf_of` from anyone else is
  `invalid` (`proxy_only`). The forwarding step of a proxy's forward records `on_behalf_of`;
  every other forward is unchanged (docs/api.md §2.3, §7 "Forwarding and claiming a decision
  request"; the maintainer's decision of 2026-12-09, req-mebqeep66nqe; tsk-e8ftz4fqqada).
