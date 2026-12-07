### Changed

- cli: `maity.cli` re-exports only the entry point `main` and the eight names a released
  maity-runner reads from it (`VersionAction`, `_utf8_streams`, `_explain`, `EXIT_ERROR`,
  `EXIT_USAGE`, `EXIT_REFUSED`, `EXIT_MAINTENANCE`, `EXIT_INTERRUPTED`), pinned by a test; the
  other names the split of `cli.py` kept reachable there for the tests are gone from it, and the
  tests read every name from the module that defines it (`maity.session`,
  `maity.commands.<group>`, `maity.parser`). No command's output, exit code or help changes.
