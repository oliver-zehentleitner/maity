### Fixed

- hub: `PUT …/forge/token` checks a GitLab project token with GitLab instead of answering
  `503 forge_unavailable` every time, so a GitLab project can store its token. The check reads
  the token itself (scopes, expiry, active), whose it is (a project access token's bot names
  its project) and the project at the checked URL (its id and the token's access level), all
  at that URL's host alone under §11.1's transport rule, and answers the refusals §17.4.1
  names; a project GitLab answers under another path is `409 probe_not_configured`,
  `repository_moved` (docs/api.md §17.4.1, tsk-013as347zs6k). An answer it cannot judge is
  GitLab not answering (`503 forge_unavailable`): the token's own answer without `expires_at`
  (an explicit null is a token that never expires), without `active` and `revoked` as
  booleans, or naming another user than `/user` does.
