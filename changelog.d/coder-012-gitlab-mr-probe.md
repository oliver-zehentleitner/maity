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
  with the project's branch of its name, also when the project's token cannot see the fork
  (GitLab's 404 or 403). Its head's statuses are read in the fork; for a fork the token
  cannot see, `checks` is `unknown`.
- hub: a GitLab project with a public page is public only while GitLab names it `public`
  (§16.9); `internal`, `private`, no token and no answer count as private.
- hub: a GitLab project's `probe_via` is `owner_token` and `probe_configured` true while its
  token can be used, from the moment it is set or removed.

### Changed

- hub: every GitLab request asks the project's grant again, on the project as it stands,
  right before it is sent: a token removed, rejected or no longer the confirming owner's
  sends nothing more, and a replaced one is the next one sent. A 401 from GitLab marks the
  token that was sent rejected (`token_rejected`), and the project's `probe_via` and
  `probe_configured` say so at once.
- hub: `PUT …/forge/token` answers a host the operator lists as another kind
  `forge_not_gitlab` (was `host_not_listed`), as any project of that kind, whatever the
  host's name: `host_not_listed` only for a host the list does not name.

- hub: in the probe's rounds, a GitLab project whose read is not answered leaves only its
  own work out (its token's budget spent) or its host's projects (anything else); the round
  goes on for every other project.

### Security

- hub: a project's repository the hub no longer reads (its host taken off
  `MAITY_FORGE_HOSTS` or listed as another kind), or whose GitLab read is refused (a token
  rejected, a project gone or moved), is no longer counted public: a `true` from an earlier
  read is cleared on the next round and the public page drops the URL.
