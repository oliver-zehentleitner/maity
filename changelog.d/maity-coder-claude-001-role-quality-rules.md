### Added

- hub: the built-in quality items per role (docs/api.md §6.1 "Role rules", §6.9 "The built-in
  quality items"; contract #2874, req-j38dxmvra0ek). Coders and reviewers read seven items,
  testers three, under the role's opening ("In every change, make sure:" for coders), on by
  default also where `role_rules` is absent. `settings.role_rules.<role>.builtin_off` switches
  items off by key (`unknown_item`, `duplicate`); an item added later is on everywhere. Only a
  human with `project:admin` changes them. The items are generated text, so the first start of
  this hub bumps every project's `rules_version` once.

### Changed

- hub: `settings.role_rules.coder.checklist` is accepted; the `not_allowed` refusal is gone.
- hub: the rules section for a role is called `## Rules for your role` (was `## Set by the
  project for your role`) and carries the built-in items, between the subagent line and the
  project's checklist.
- hub: a `role_rules` PATCH bumps `rules_version` when a role's rendered lines change, so a
  reordered `builtin_off` bumps nothing and emptying one that had switched items off bumps.
