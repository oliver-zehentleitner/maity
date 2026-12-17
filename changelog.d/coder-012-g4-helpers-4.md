### Changed

- hub: internal clean-up with no change in behaviour (tsk-12ar0qkfg95p): the project routes
  that lock the owning organisation before the project and answer `project_moved` when it
  moved in between (a rename, a transfer, the repository confirmation, the GitLab token's
  removal) do so through one helper, `orgs.lock_for`, with the same locks in the same order.
