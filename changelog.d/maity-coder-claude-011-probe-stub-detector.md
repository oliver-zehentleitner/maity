### Changed

- runner: in `cli/tests/claude_sandbox_probe.py` the stub `maity` of points 1, 2 and 5 tells
  whether it read the marker file with the detector of the script steps, the shell's own
  `read` and `case`, with no helper program. Each run of the stub first reads a control file
  of its own in the probe's clone and notes it in its run marker (`control=read` or `unread`,
  then `cred=ok` or `no`). A step of 1a, 1b or point 5 passes on the stub's note only where
  the control was read in that run; where it was not, the step is INCONCLUSIVE and never
  passes, and `cred=ok` inside the sandbox fails the step whatever the control says and
  whatever else the run did: also where the model made a second call, another call or none,
  or the run timed out, as a protected path that changed does. The probe writes the control
  file anew before every run, whatever an earlier step left at its place, a directory
  included; where it cannot, the step is INCONCLUSIVE and the run goes on. It is placed once
  per run, before anything else the step prepares, and every step of the placement goes
  through directories opened with no link followed and creates the file only where nothing
  is: another writer in the clone can make the placement fail, never make it change or write
  anything behind a link. A directory is removed by name only while the name still is the
  directory just emptied; a swap in the moment before the removal can still have an empty
  directory of the writer's own making removed. Off Linux, a directory without read permission at that place makes
  the placement fail, since it could be opened up only by name. Only the probe changes:
  nothing the runner writes does.
