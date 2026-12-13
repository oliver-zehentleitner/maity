### Fixed

- cli: the runner's cleanup of what a killed git leaves in a clone's `.git` no longer
  unlinks a lock that a live git deleted and recreated while the check ran. On ext4 the new
  lock got the old inode number and the same coarse mtime, so the two reads by name looked
  the same. The cleanup now holds the file open while it decides, moves it aside under a
  private name in one step, and removes it only when it is still the same empty file;
  otherwise it puts it back with link (`changed`), or leaves both files and logs
  `moved_aside` when a git has made a new lock meanwhile (tsk-r5gcf0bfn7ye).
