### Added

- web: a GitLab project's token in Project settings → General (docs/api.md §17.4.1). On a
  repository of kind GitLab the namespace owner (for an organisation's project one of its
  owners) sets a project access token after the second factor, sent with the repository URL
  the page shows; the page shows when and by whom it was set, the URL it was checked for, its
  scopes, GitLab's expiry date with a warning from 14 days before it, and the last check, and
  says that only a project access token is taken. Every refusal is said in words: a malformed
  token, one GitLab refuses or that lacks `read_api`, a role below Reporter with the role
  named, more scopes than `read_api`, not a project access token of this project, the
  repository changed meanwhile, a host not on the operator's list or a repository not on
  GitLab, no instance key, GitLab not answering. The owner or any human admin removes it
  without a factor. The reads the token is for are marked as not built yet.
- web: the forge webhook's panel gives a GitLab repository GitLab's steps (the secret as the
  Secret token, sent as `X-Gitlab-Token`, the triggers Merge request events and Deployment
  events), the GitLab admin's step for a hub on a local or private address (Admin → Settings
  → Network → Outbound requests, else "Requests to the local network are not allowed"), and
  marks what the deliveries would trigger as not built yet. The last delivery's result is said
  in words, `not_read` included.
- web: the fixture hub answers `GET`, `PUT` and `DELETE …/forge/token` as the hub does, with
  the token bound to the repository URL, and the smoke and the browser test cover them.
- docs: the operator guide for reading GitLab (docs/install/README.md, "Reading GitLab", with
  hub/README.md and the Helm chart's README): listing a host in `MAITY_FORGE_HOSTS` (the
  `gitlab.com=gitlab` default, set and empty meaning none, the private-address rule), the
  project's token and webhook, the GitLab admin's step, and the known limits (no path prefix,
  no certificate from an internal CA).

### Fixed

- hub: tests: the check that the dashboard's step-up list is the hub's also finds a route whose
  path is a module constant, so `PUT …/forge/token` is on both lists.
