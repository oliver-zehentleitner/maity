### Added

- hub: `GET /me/export` (docs/api.md §2.9) also carries the account's records
  (`account_records`), the project invitations and agent joins the person issued
  (`invitations`, `join_links`: metadata and their own note or briefing, never a
  token, a code or the hash of one, and nothing of the invitee), every version of
  their preferences (`preferences_versions`) and of their agent profiles' souls
  (`agent_profiles[].soul_versions`), and the memory entries they wrote
  (`memory_entries`). Never another person's data: a record about another account
  is left out, and so are an admin's handle and note in the others. A project or
  request is named in a preference proposal or a record only where the account is
  an active member of that project, and a restricted-text notice is in it only
  while the person reads the change it names, as in the bell (§6.4). A record shows
  only the fields named for its type, and the document is read in one snapshot.
  Additive: the existing keys and `format: 1` are
  unchanged, and a client that reads the document needs nothing. A project's former
  names, a completed registration's record and agents' and runners' working state
  stay out, each named in §2.9 with its reason.
