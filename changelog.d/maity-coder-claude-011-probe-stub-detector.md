### Changed

- runner: in `cli/tests/claude_sandbox_probe.py` the stub `maity` of points 1, 2 and 5 tells
  whether it read the marker file with the detector of the script steps, the shell's own
  `read` and `case`, with no helper program. Each run of the stub first reads a control file
  of its own in the probe's clone and notes it in its run marker (`control=read` or `unread`,
  then `cred=ok` or `no`). A step of 1a, 1b or point 5 passes on the stub's note only where
  the control was read in that run; where it was not, the step is INCONCLUSIVE and never
  passes, and `cred=ok` inside the sandbox fails the step whatever the control says. Only
  the probe changes: nothing the runner writes does.
