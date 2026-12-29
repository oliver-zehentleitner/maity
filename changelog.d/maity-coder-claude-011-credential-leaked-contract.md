### Changed

- hub: the contract (`docs/api.md` §2.2, §6.17, §8.2) names the account
  record `credential_leaked` (§18.1) as what an agent profile's owner
  gets for a leaked credential, a member of the project or not, once
  per credential. The account record of `credential_in_payload` it
  planned for an owner who is not a member is dropped as superseded;
  the one of `credential_revoked` stays, not built yet. No behaviour
  changes.
- hub: the contract (`docs/api.md` §8.2, §15.5, §15.10, §15.14) marks
  the hub's check-in of a silent agent as not built yet: the hub
  serves a placement's `health` with `state: ok` and asks nothing, so
  `asked`, `asked_at`, `reply_by` and the event `placement_check_in`
  carry the mark. No behaviour changes.
