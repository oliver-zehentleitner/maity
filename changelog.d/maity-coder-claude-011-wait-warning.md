### Added

- cli: `maity wait` warns before it starts when another wait of the same credential is
  still running on this machine: its first line on stderr is `maity: a wait is already
  running for this credential, PID <n>: the hub lets only one wait per credential run, so
  starting this one ends that one with exit 6`. It is a warning, not a lock: the wait
  starts as before, the one it names ends with exit 6 as before, and stdout, the exit
  codes and the retry loop are unchanged. A wait writes `wait.json` (mode 0600) beside
  its credential when it starts and never removes it; the next wait overwrites it. A
  marker whose process is gone, is another process by its start time (Linux, Windows),
  belongs to another credential or cannot be read warns nothing, and a state directory
  that cannot be written gets no marker. On macOS, which names no start time, a running
  PID counts until the time the wait must have ended by, so a PID given to another
  process before then can be warned about wrongly. Two waits started in the same
  instant, or in different containers or on different machines, are not seen.
