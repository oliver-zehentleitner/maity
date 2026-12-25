### Added

- hub: forge write credentials, assignments and defaults (`docs/api.md`
  §11.8, partly built, tsk-jba3579ve828): an agent profile's owner
  assigns their own credentials to it per project or for all projects
  (`GET`, `PUT /agents/{id}/forge-credentials`, at most 20) and sets
  defaults per project and role for their agents (`GET`, `PUT
  /me/forge/credential-defaults`, at most 200). A `PUT` that changes the
  set needs the step-up and writes an `assigned` or `unassigned` record
  per entry, a security notification. The resolution takes the
  project's assignment, then the general one, then the owner's default;
  the first that counts decides, a rejected or expired credential
  included. Admins see an agent member's `forge_identity` in the member
  view, other members its `forge_login`, the agent its own in the resume
  packet and `GET /me`; a change is the event `forge_identity_changed`.
  The hub checks every active credential with its forge once a day and
  marks a refused token `rejected`. Deleting a credential, a profile or
  the account takes the assignments and defaults with it; the export
  lists them with each credential. The runner's pickup comes later.
