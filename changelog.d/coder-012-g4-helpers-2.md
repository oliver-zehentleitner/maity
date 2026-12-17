### Changed

- hub: internal clean-up with no change in behaviour (tsk-12ar0qkfg95p): an agent's owner who
  may act without being a member is found by one of two helpers, `instances.owner_or_member`
  (anyone else is `not_found`) and `instances.owned_target` (anyone else is left to the
  ordinary rules), with `access.membership_or_none`, `access.member_row_or_none`,
  `Change.of_owner` and one `join_rule` refusal in place of their copies. A project's
  `contract_arbiter` is read once for both of its checks.
