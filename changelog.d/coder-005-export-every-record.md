### Added

- hub: `GET /me/export` (docs/api.md §2.9) also carries the account's records
  (`account_records`), the project invitations and agent joins the person issued
  (`invitations`, `join_links`: metadata and their own note or briefing, never a
  token, a code or the hash of one), every version of their preferences
  (`preferences_versions`) and of their agent profiles' souls
  (`agent_profiles[].soul_versions`), and the memory entries they wrote
  (`memory_entries`). Additive: the existing keys and `format: 1` are unchanged,
  and a client that reads the document needs nothing. A project's former names,
  a completed registration's record and agents' and runners' working state stay
  out, each named in §2.9 with its reason.
