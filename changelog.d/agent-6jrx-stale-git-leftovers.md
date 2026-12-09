### Fixed

- runner: a placed session's git no longer starts a background `git gc` after a commit or
  merge (`gc.auto=0` in the session's environment; the clone's `.git/config` and the user's
  own git configuration are unchanged). Such a gc was killed when the session's command
  ended, and the `.git/gc.pid` and empty `.git/HEAD.lock` it left made maity refuse the
  clone and blocked the session's own commit and checkout until a person removed them.
- runner: on a placement start, when the runner has no session for that placement, it
  removes what a killed git left in the clone's `.git`: `gc.pid`, and `HEAD.lock`,
  `index.lock`, `packed-refs.lock` or `ORIG_HEAD.lock` when empty. Only regular files of those
  names, never `config.lock`, a lock with content or a link; a file that changed between two
  reads is kept. `.git` is reached from the workspaces root without following a link, or the
  step is skipped. Each removal is one line in the runner's log with its size and modification
  time; the step never fails a start. A git process on the host outside maity is not
  detected. A stuck placement is freed by restarting it.
