### Changed

- cli: the name checks take one bound per kind, that of what the hub may
  still hold: an owner's or a person's handle as read is 2 to 63 characters
  (an account the hub's operator command made before it was held to 31 may
  have one that long, and stays readable), an agent's handle 2 to 31, a slug
  2 to 63, a project's full name `<owner>/<slug>` and an agent's global name
  `<owner>/<handle>`. Until now most places took 1 to 63 characters on both
  sides. Now refused, since no hub ever issued them: an owner, a handle or a
  slug of one character, and an agent's handle of more than 31. Where it
  shows: a project name of that shape in the state or in a hub answer counts
  as not known (`run maity resume`), in a `Maity-Project` or `Maity-Attached`
  header it is dropped, in the runner's `limits.projects` it is `not a project
  full name`, a placement that names such a project is dropped, an agent's
  global name of that shape is shown as its handle, and a join outside a clone
  derives no directory from a join page whose handle row is longer than 31
  characters. A clone's name and a project's id stay 1 to 63 characters.
- cli: `clonecheck.parse_gitdir`, `clonecheck.under_claude_worktrees` and
  `clonecheck.GITDIR_MAX` are the public names of what the runner's worktree
  prune reads (they had a leading underscore); no change in behaviour.

### Fixed

- cli: a short handle or a global name that ends in a newline is no longer
  taken as a name in an `ambiguous_mention` refusal and in a member's shown
  name, where it was printed with the line break in it.
