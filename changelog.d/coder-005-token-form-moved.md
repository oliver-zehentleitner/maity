### Fixed

- web: the GitLab token form says when `PUT …/forge/token` answers `409 probe_not_configured`,
  `repository_moved` (docs/api.md §17.4.1): GitLab answers the project under another path, so it
  was renamed or moved and nothing was stored; change the URL under Repository to the new path
  and set the token again. Before, the form showed the generic refusal. In all ten languages
  (tsk-ec1h2xa3y9ds).
