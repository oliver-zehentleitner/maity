### Changed

- web: internal clean-up with no change in behaviour (tsk-ng5zc4nnrqjk): the drawing no longer
  copies `/me`'s projects into a second index, `ctx.projectViews`, by full name. The tab row, the
  inbox's project label, the Explore cards, the Chats list and an agent's project marks in the chats
  take the project's logo from its entry in `ctx.projects`, which holds the same `/me` projects. The
  smoke test pins the Explore cards' marks first.
