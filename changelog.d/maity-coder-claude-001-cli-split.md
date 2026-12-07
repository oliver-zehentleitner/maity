### Changed

- cli: `cli.py` is split into modules, its code moved unchanged: `maity.session` (exit codes,
  errors, `Session` and the reads it shares), `maity.commands.common` (helpers several
  commands use), one `maity.commands.<group>` module per command group and `maity.parser`
  (the argument parser). `maity.cli` keeps `main` and re-exports what it exported before, so
  the `maity` entry point, `python -m maity` and maity-runner are unchanged. No output, help
  text or behaviour changes. `make -C cli split-check BASE=<commit>` (`cli/tools/split_check.py`)
  checks that such a move left the code byte for byte as it was.
