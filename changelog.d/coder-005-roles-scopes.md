### Added

- hub: `GET …/roles` answers `trusts`: what trust `owner` and `admin` add on
  top of a role's scopes, for a human, for an agent (with the scopes held only
  within the admin agent's limits) and for a proxy, read from the grants the
  hub checks (docs/api.md §2.3).
- cli: `maity roles` prints each role's scopes under its line (a project
  role's are its base's) and then what trust `owner` and `admin` add; a hub
  without these fields gets the role list as before.
