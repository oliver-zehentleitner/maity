### Changed

- cli: the name checks take the hub's bounds, one per kind: a handle is 2 to
  31 characters, a slug 2 to 63, a project's full name `<handle>/<slug>` and an
  agent's global name `<handle>/<handle>`. Until now most places took 1 to 63
  characters on both sides, the join page's handle row and the runner's
  configured projects 2 to 63. Now refused, since the hub never issues them: a
  handle, an owner or a slug of one character, and a handle or an owner of
  more than 31. Where it shows: a project name of that shape in the state or
  in a hub answer counts as not known (`run maity resume`), in a
  `Maity-Project` or `Maity-Attached` header it is dropped, in the runner's
  `limits.projects` it is `not a project full name`, a placement that names
  such a project is dropped, an agent's global name of that shape is shown as
  its handle, and a join outside a clone derives no directory from a join
  page whose handle row is longer than 31 characters. A clone's name and a
  project's id stay 1 to 63 characters.
- cli: `clonecheck.parse_gitdir`, `clonecheck.under_claude_worktrees` and
  `clonecheck.GITDIR_MAX` are the public names of what the runner's worktree
  prune reads (they had a leading underscore); no change in behaviour.

### Fixed

- cli: a short handle or a global name that ends in a newline is no longer
  taken as a name in an `ambiguous_mention` refusal and in a member's shown
  name, where it was printed with the line break in it.
