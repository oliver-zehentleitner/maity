### Changed

- hub: `MAITY_FORGE_HOSTS` lists `gitlab.com=gitlab` while it is unset; set and empty (or
  only spaces) it is an empty list, which `GET /admin/instance` shows with `source:
  environment` and `value: null` (docs/api.md §16.14, §17.4.1).
- hub: a project whose host is GitLab by its name or by `settings.repository_forge` but is
  not on `MAITY_FORGE_HOSTS` at all answers `probe_not_configured` with
  `details.reason: host_not_listed` on every probe read (the probe, the contract text, the
  import and the Keep the Why views); one the list gives another kind keeps `forge_not_github`. A project on a listed GitLab host is a GitLab project:
  the probe answers it `no_grant` until its project token exists, and the reads that stay
  GitHub's answer it `forge_not_github` (§17.4.1).
