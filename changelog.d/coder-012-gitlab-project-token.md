### Added

- hub: a GitLab project's access token, `GET`, `PUT` and `DELETE
  /projects/{owner}/{slug}/forge/token` (docs/api.md §17.4.1). `PUT` takes the
  namespace owner (an owner of the organisation for its project) acting directly, with
  the step-up; it answers `409 repository_changed` before GitLab is asked when the URL
  the owner saw is not the project's, and stores the token only while the project's
  URL and namespace owner are still what the check started from. A token is taken
  only as a project access token of the project itself, role Reporter or higher, scope
  `read_api` and nothing else (`rejected`, `details.role`, `too_broad`,
  `not_a_project_token`), a token that is not printable ASCII without spaces is
  `malformed` before anything is read; `503 forge_unavailable` when GitLab does not answer. It is
  sealed with `MAITY_SECRET_KEY`, resealed by `maity-hub rekey`, never answered,
  logged or exported, and no agent sets or reads it. A change or clearing of
  `repository.url`, a transfer and the deletion of the account that set it remove
  it; `forge_token_changed` (`set`, `replaced`, `removed`). Until the GitLab client is
  wired in, the check answers `503 forge_unavailable` and nothing is stored. One
  migration, `20261211130745_forge_project_tok`, adds the table.
