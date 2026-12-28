### Added

- docs: contract for the hub's built-in quality items per role (docs/api.md §6.1 "Role
  rules", §6.9 "The built-in quality items"; decided by the owner on 2026-12-26,
  req-j38dxmvra0ek; not built). Seven items with stable keys (`no_duplication`,
  `card_scope`, `fix_has_test`, `module_style`, `bounded_load`, `decision_context`,
  `catalog_texts`) read under the opening of the coder ("In every change, make sure:"),
  reviewer and tester, on by default, also where `role_rules` is absent;
  `role_rules.<role>.builtin_off` switches items off by key (`unknown_item`,
  `duplicate`), an item added later is on in every project, and `checklist` is allowed
  for `coder` too. Set by humans with `project:admin` only. The items are generated
  text, so the hub that ships them bumps every project's `rules_version` once.
