### Fixed

- runner: a placed session's git no longer starts `git maintenance run --auto` after a commit
  or merge (`maintenance.auto=false` in the session's environment, beside `gc.auto=0`). Git
  2.29 and later start the background gc through it, and `gc.auto=0` alone did not stop it:
  it still ran after every commit, from git 2.47 detached, and ran every maintenance task the
  git configuration enables (`maintenance.<task>.enabled`), so the session's end could still
  kill a git that holds locks in the clone's `.git`. The clone's `.git/config` and the user's
  own git configuration are unchanged; scheduled maintenance (`git maintenance start`) runs
  outside the session and is not affected.
