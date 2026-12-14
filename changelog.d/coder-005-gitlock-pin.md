### Fixed

- cli: the runner's cleanup of what a killed git leaves in a clone's `.git` no longer
  unlinks a lock that a live git deleted and recreated while the check ran. On ext4 the new
  lock got the old inode number and the same coarse mtime, so the two reads by name looked
  the same. The cleanup now judges each file only by a descriptor it holds open (O_PATH),
  moves it in one step into a private directory it has just made in `.git`, and removes it
  there only when it is still that same file, still allowed by the rule (`gc.pid` of any
  size, a lock only when empty) and with no second link. Otherwise it puts it back with link
  (`changed`), or leaves the private directory and logs `moved_aside` when a git has made a
  new lock meanwhile; `swapped` when what was unlinked turns out not to be the judged file.
  The cleanup now runs on Linux only; elsewhere it is skipped and the leftovers stay, as
  before it existed (tsk-r5gcf0bfn7ye).
