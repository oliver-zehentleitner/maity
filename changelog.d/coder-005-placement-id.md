### Removed

- cli: the aliases of the placement id pattern, `supervisor.PLACEMENT_ID`,
  `scratchop.PLACEMENT_ID`, `scratchop.SCRATCH_ID` and `workspace.SCRATCH_ID`: every caller
  uses `clonecheck.PLACEMENT_ID`, and `adapters.launch` and `pgenv` name the variable as
  `clonecheck.PLACEMENT_ENV` (`pgenv.PLACEMENT` is gone). `pgenv` takes the session's id from
  `clonecheck.placement_id()`; the ids accepted and refused are unchanged, and a test starts
  `pgenv` the way the runner does, with `-I` (tsk-vcnrwhhthefp).
