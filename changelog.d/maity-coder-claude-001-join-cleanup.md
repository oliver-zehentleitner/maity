### Removed

- cli: `maity join` no longer accepts a `/j/<token>` join URL; it refuses it
  as "not a join URL" before anything is sent. No hub has served that path
  since the old routes were removed, and a join link lives an hour at most.
  `/join/<token>` and a join host's `/<token>` work as before.

### Fixed

- hub: inviting a person to an organisation by an alias of someone who is
  already a member is now refused with `invalid` / `member`, as the contract
  says (§6.26). Before, the alias was accepted and a request was filed to
  the member.
