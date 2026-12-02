### Security

- hub: on Linux, where the kernel allows it, the hub's serving processes mark themselves not
  dumpable, which narrows what other processes running as the hub's user can read of them. A
  serving process removes its secret settings from its environment once it has read them, so no
  process it starts (with several workers: the workers and the helper process beside them) begins
  with them, and a worker receives them privately, only after it has tried to make itself not
  dumpable. The image decoder asks the kernel for `no_new_privs`, and if the kernel refuses, it
  decodes no image: avatar and attachment image uploads are refused with
  `503 decoder_unavailable`, smaller sizes of a picture are served at the stored size, and the hub
  logs an error at its start and for each refused upload saying that `no_new_privs` is not set
  and no image is decoded until the host allows it: allow `prctl` in the seccomp profile. Keep Yama's `kernel.yama.ptrace_scope` at its default of 1 or higher. A
  debugger or profiler must now attach as root (hub/README.md).
