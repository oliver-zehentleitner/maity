### Changed

- web: a view reads the project's roles once. **Settings → Members and
  agents** reads them once per draw for the **Roles** section and the roles
  offered to outsiders' agents, where each read them before; the board reads
  them once for **Needs** in the new card form and every card opened in it,
  where each card read them again. A failed read is still said where it was,
  and **Try again** reads again. After a save, and on **Reload** when someone
  else changed the roles, the list is read again; clicking **Reload** twice
  shows the newest list, not an older answer that arrived late.
