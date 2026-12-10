### Added

- web: commit and file links for Gitea and Bitbucket projects (the review's commit, the
  overview's contract file, a report's why at its head), as for GitHub and GitLab, and a
  **Pipelines** button on GitLab and Bitbucket Cloud. Bitbucket links only for
  `bitbucket.org/{workspace}/{repo}` and a Data Center path `projects/{KEY}/repos/{slug}`
  (browse pages, no Pipelines); any other Bitbucket path keeps the repository link alone
  (tsk-sqpcbndm0tvd).
- web: Project settings, General: the forge kind of the repository's host
  (`settings.repository_forge`), host and GitLab, Gitea or Bitbucket, or from the address; for
  a human admin; the hub's refusals at their fields.

### Changed

- web: the repository field says what to send instead of an SSH address or a page under a
  repository (the hub's `details.hint`), in Project settings and when creating a project.
- web: a report's why links its file only where the forge has such a page; on a forge of kind
  `other` the path is text (it was a GitHub-shaped link on every host).
