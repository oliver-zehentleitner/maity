### Added

- docs: contract draft for GitLab's live reads (docs/api.md §17.4.1, with pointers in §1.3,
  §6.1, §6.13, §11, §11.1, §11.4 and §17.11; draft, not adopted, not built). Only a GitLab
  host on the operator's read list is read; the namespace owner gives the hub a read-only
  token of the project (`GET`, `PUT`, `DELETE …/forge/token`, with its `expires_at`), never
  readable by agents; the probe maps a merge request, its statuses and its visibility onto
  the shapes of §11; the ticker's merge scan announces merged merge requests as `merge`
  items; and the existing webhook route takes GitLab deliveries by `X-Gitlab-Token`,
  `Merge Request Hook` (merge, close, update with new commits) and `Deployment Hook`
  (success) as triggers for a read. A verified delivery for a host the operator does not
  list is refused with `host_not_listed`. Registering the webhook names the GitLab admin
  step that allows webhooks to a hub on a private address. Only a project access token is
  taken. The open points are marked G1 to G14 for the owner's decision.
