### Changed

- ci: the MariaDB run's `ci-red` issue closes by what the workflow wrote
  there only (its body and its own comments, found by the user id and type
  of `github-actions[bot]`), and a red run locks the issue, so accounts
  outside the repository cannot comment on it; the workflow and
  collaborators with write access still can.
