### Fixed

- cli: outside a clone with no join yet, the refusal's example line names the same state home
  as the layout before it: with `XDG_STATE_HOME` set it named `~/.local/state` (or
  `$env:LOCALAPPDATA` on Windows) all the same. The line is now `state_dir_line` of the
  absolute directory under the state home, quoted for the shell like every other directory
  line; the line in the join's refusal for another instance of an agent is built the same
  way (tsk-hpk1yat6apze).
