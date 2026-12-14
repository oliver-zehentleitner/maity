### Fixed

- runner: the runner reads its Keep the Why copies only from a `keep-the-why` directory that is a
  real directory, as it already writes them: checking a copy, sending it to the agents' side or
  into a Codex home, and listing the copies for `check` and `gc --skills`. A link there makes
  the copy unavailable, `check` warns, and `gc --skills` lists nothing there; a missing
  directory is still no copy. Results for a real directory are unchanged (tsk-6y750whjf96m).
- runner: two runner configurations run as one user share the skills directory; a start now
  waits for the other one while it looks at a copy's name and renames onto it, so a copy the
  other one put meanwhile is never renamed over (tsk-6y750whjf96m).
- runner: no Keep the Why copy is replaced while a session whose placement is gone is still
  ending, and `gc --skills` keeps every copy while a running session found after the state
  directory was made anew has no known copy (tsk-6y750whjf96m).
