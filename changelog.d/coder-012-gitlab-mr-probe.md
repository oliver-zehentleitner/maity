### Added

- hub: the probe reads a GitLab project with its project token (GitLab 4/8,
  docs/api.md §17.4.1): `GET …/probe` answers `?pr=` (a merge request by its iid),
  `?branch=`, `?tag=` and `?commit=` with `forge: "gitlab"`, and a card's report gets
  `observed`, `mismatch`, "PR merged", `task_merged` and `merged_closes` from those reads,
  on a read and in the probe's rounds.
- hub: a GitLab head's commit statuses are its `checks`, `checks_detail` and
  `required_check`: `checks` from the raw statuses (only skipped or optional manual jobs
  is `none`, a blocking manual job `pending`, a cancelled one a failure), `canceled` shown
  as `cancelled`, a failed job allowed to fail `success`, and for the required check a
  manual job `pending` and a skipped one `failure`.
- hub: a fork's merge request names the fork's path as `head_repo` and is never compared
  with the project's branch of its name, also when the project's token cannot see the fork.
- hub: a GitLab project with a public page is public only while GitLab names it `public`
  (§16.9); `internal`, `private`, no token and no answer count as private.
- hub: a GitLab project's `probe_via` is `owner_token` and `probe_configured` true while its
  token can be used, from the moment it is set or removed.

### Changed

- hub: every GitLab request asks the project's grant again, on the project as it stands,
  right before it is sent: a token removed, rejected or no longer the confirming owner's
  sends nothing more, and a replaced one is the next one sent. A 401 from GitLab marks the
  token that was sent rejected (`token_rejected`).
- hub: `PUT …/forge/token` answers a host the operator lists as another kind
  `forge_not_gitlab` (was `host_not_listed`), by the probe's own gate: `host_not_listed`
  only for a host the list does not name at all.
