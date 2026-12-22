### Changed

- hub: internal clean-up with no change in behaviour (tsk-12ar0qkfg95p): who acts as a
  project's namespace owner is one check, `project_names.require_namespace_owner`, for the
  transfer, the repository confirmation, the public page and the GitLab token, each refusing
  in its own words as before, in place of four copies.
