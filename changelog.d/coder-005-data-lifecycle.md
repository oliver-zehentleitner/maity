### Added

- hub: `GET /me/export` (docs/api.md §2.9) carries the account's handle aliases
  (`account.aliases`: every earlier handle, oldest first), as §2.9 lists them.
  Additive: the existing keys and `format: 1` are unchanged.

### Changed

- hub: the export finds the caller's own withdrawals and answers, and the account
  deletion the decisions its memberships hold, in the projects of those requests and
  memberships, on the indexes there, rather than over every project's log and every
  request. The rows found are the same.
- docs: §2.9 names the export's `organisation_invitations`, `conversation_meat_proxy`
  and `card_approvals`, and says the daily usage totals come once §15.15 exists.
