### Added

- hub: forge write credentials, the store (`docs/api.md` §11.8, partly
  built, tsk-jba3579ve828): a human keeps named GitHub or GitLab tokens
  with a memo under `/me/forge/credentials` (list, create, read, change
  the name, memo or repositories, replace the token, delete). Each token
  is checked with the forge before it is stored (GitHub `GET /user` with
  its scopes and expiry, GitLab the token's own reads), sealed with
  `MAITY_SECRET_KEY`, resealed by `maity-hub rekey`, and never answered.
  Creating, replacing, deleting and a change of `repositories` need the
  step-up; each writes a `forge_access_changed` record with `source:
  write_credential`, a security notification. Agents, proxies, bridges
  and runners are refused. The credentials are in the export and go
  with the account. Assignments to agents, defaults and the runner's
  pickup come later.
