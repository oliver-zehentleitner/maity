### Security

- hub: on Linux the hub's serving processes are no longer dumpable, so other processes running
  as the hub's user cannot read their process state; a serving process removes its secret
  settings from its environment once it has read them; the image decoder runs with
  `no_new_privs`. A debugger or profiler must now attach as root (hub/README.md).
