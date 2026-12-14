### Fixed

- cli: outside a clone with no join yet, the refusal's example line names the same state home
  as the layout before it: with `XDG_STATE_HOME` set it named `~/.local/state` (or
  `$env:LOCALAPPDATA` on Windows) all the same. The line is now `state_dir_line` of the
  absolute directory under the state home, quoted for the shell like every other directory
  line; the line in the join's refusal for another instance of an agent is built the same
  way (tsk-hpk1yat6apze).
- cli: on Windows, every line that sets `MAITY_STATE_DIR` in PowerShell doubles the
  typographic single quotes (U+2018, U+2019, U+201A, U+201B) as well as the ASCII
  apostrophe. PowerShell ends a single-quoted string at any of them, so a path such as
  `C:\Users\O’Brien\…` broke the copied line: the join's export lines, the refusal outside
  a clone and the hint to a newer identity (tsk-hpk1yat6apze).
