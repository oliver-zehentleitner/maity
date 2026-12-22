### Added

- hub: the forge webhook takes GitLab deliveries (docs/api.md §17.4.1). One
  `X-Gitlab-Token` and no `X-Hub-Signature-256` is a GitLab delivery, verified when the
  token is the project's webhook secret (compared in constant time); a missing, wrong or
  repeated token, or a token beside a signature, is `401 webhook_signature` as for GitHub.
  A verified delivery for a project the hub does not read as its forge is `409
  probe_not_configured` before the body is parsed, with `host_not_listed` or
  `forge_not_gitlab` for a GitLab delivery and `forge_not_github` for a GitHub delivery to a
  GitLab project, and sets `last_result: not_read`. A body whose `project.web_url` is
  missing, malformed or not the project's repository URL (both compared as §6.1 stores a
  URL, a URL stored before that normalisation included, the path ignoring case) is `202`
  and ignored; so is an iid or deployment id below 1. `Merge Request Hook` `merge` queues the merge scan
  with the ticker on and a read of every card whose report names the merge request;
  `close` and `update` with new commits read only such cards; `Deployment Hook` `success`
  queues the deployment read with the ticker on; anything else is ignored.
  `X-Gitlab-Event-UUID` is the delivery id. A delivery reads only while the project's token
  store grants its token (set by the human who confirmed the repository, not refused by
  GitLab), decided on the project as it is when the delivery is answered; without that it
  is `202` and reads nothing, whatever its body.
