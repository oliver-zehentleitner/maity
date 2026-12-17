### Changed

- hub: internal clean-up with no change in behaviour (tsk-5whysgm79amz, item 13): looking up a
  project role by name is one function, `project_roles.find`, which `base_of` and `custom_of`
  both use where each wrote the same lookup. It returns the first stored entry of that name, the
  entry itself, or None; the rules and the guide reach it through `custom_of` as before.
