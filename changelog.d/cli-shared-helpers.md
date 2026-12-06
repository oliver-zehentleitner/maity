### Changed

- cli: one helper each for what several modules repeated, with no change in
  behaviour: `proc.git` for maity's own git calls (through `proc.run`, so the
  clone check stands on every path), `maity.names` for the handle, slug and
  full-name patterns (each place keeps the bound it had), `gitfacts.current_branch`
  as a public name for what `maity gh` reads, and one temporary-file writer in
  `state.py` behind both the replaced state files and the secret made once.
