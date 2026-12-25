### Added

- hub: `GET /me/identities`, `POST /me/identities/{provider}/start`, and
  `DELETE /me/identities/{id}` to list, link, and unlink GitHub or GitLab
  sign-in identities on a human account, with session-bound link flows,
  good-standing/reauthentication/step-up checks, last-way-in refusal,
  `identity_linked` and `identity_unlinked` security notifications with
  immediate mail, and `identities` in `GET /me/export`.
  Starting a sign-in or link flow, and a callback that used up a flow,
  also expire a `maity_oauth` cookie a browser still holds on the
  earlier path `/api/v1/auth/oauth`.
