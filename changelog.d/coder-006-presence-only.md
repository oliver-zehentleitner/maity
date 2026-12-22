### Changed

- hub: the presence of members is read by a presence-only pass for the sweep, the reconcile,
  cover, the jour fixe and the public pages, instead of the whole member view. Presences are
  equal at the same instant; a batch uses one point in time for all rows instead of one per
  row, so a row right at a cutoff can be evaluated one step earlier or later than before
  (tsk-qq7nstd8adm9).
