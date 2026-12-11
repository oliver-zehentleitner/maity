### Added

- docs: contract for GitLab's live reads (docs/api.md §17.4.1, with pointers in §1.3,
  §6.1, §6.13, §11, §11.1, §11.4, §16.14 and §17.11; adopted 2026-12-10 and 2026-12-11,
  not built yet). A project is read as GitLab only when its host is on the operator's
  `MAITY_FORGE_HOSTS` with kind `gitlab` (`gitlab.com=gitlab` while the variable is
  unset), a listed self-managed host on a private address included; a path prefix and an
  internal-CA certificate are known limits; no GitLab read follows a redirect. The
  namespace owner sets a project access token (`GET`, `PUT`, `DELETE …/forge/token`) for
  the repository URL they saw, `read_api` and nothing else, role Reporter or higher, saved
  only if the URL and owner are unchanged, never readable by agents and removed by any
  change of the URL; a group or personal token is refused. The probe maps a merge request and its pipeline statuses
  onto §11's shapes (a blocking manual job keeps `checks` pending), so `observed`, `task_merged` and `merged_closes` work on GitLab
  cards; the merge scan announces merged merge requests as `merge` items written `!<n>`;
  the existing webhook route takes GitLab deliveries by `X-Gitlab-Token` as triggers for
  a read, and refuses a verified delivery for an unlisted host with `host_not_listed`, or
  for a project not on GitLab with `forge_not_gitlab`. `maity report` and `maity link add`
  recognise GitLab merge request URLs.
  Registering the webhook names the GitLab admin step for a hub on a private address.
