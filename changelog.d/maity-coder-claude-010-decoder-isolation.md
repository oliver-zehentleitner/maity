### Security

- hub: on Linux, where the kernel allows it, the hub's serving processes are no longer dumpable,
  so other processes running as the hub's user cannot read their process state; a serving
  process removes its secret settings from its environment once it has read them, so no process
  it starts (with several workers: the workers and the helper process beside them) begins with
  them, and a worker receives them only after it has tried to make itself not dumpable; the
  image decoder asks the kernel for `no_new_privs`, and if the kernel refuses, the hub logs a
  warning for each decode, also one that runs out of time. A debugger or profiler must now
  attach as root (hub/README.md).
