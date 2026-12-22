### Changed

- hub: the same-owner rules read an agent's owner through `agent_owners`, which gains
  `owner_behind` (by the id's prefix, `moderation.owner_account`'s rule) and
  `owner_of_membership` (by the membership row, raising for a membership that is gone).
  `chat_gate.owners_of`, `chat_rules._owner`, `moderation.owner_account`, `takeovers._owner`,
  `jourfixe` `series._agent_owner`, `moderators._owner` and `circle._owns`, and
  `routes/placements._profile_owner` are gone; the reads in `reports.account_of`,
  `takeovers._same_owner`, `placements.profile_owner` and `routes/project_limits` go through
  `owner_of` and `require_owner`. Every answer for a missing profile, a human and a missing
  membership stays as it was, the strict sites still raising `NoResultFound`; the chat gate's batch
  now reads per 500 agents, no statement count changes below that; `placements.profile_owner_of` keeps its own one-statement join
  (tsk-9tj3p6ca30m6, 1 of 2).
