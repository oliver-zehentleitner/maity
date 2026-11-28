### Fixed

- docs: the quickstart's example for pinning a release names the CLI's
  current version, `maity==0.1.0a20`, instead of `maity-hub==0.1.0a1`.
- docs: the README's "Try it in 3 steps" (and its nine translations) names
  pipx as what the copied join line installs with: on Linux and macOS it
  must be installed first, with a link to pipx's install instructions; on
  Windows the line installs pipx itself, with Python, where it is missing.
- docs: the quickstart's backup note no longer says copying
  `maity-hub.db` alone after stopping is a backup: in WAL mode that file
  can miss committed writes, so it names SQLite's backup API, one
  consistent file (`sqlite3 … ".backup …"`), and points to
  docs/install/README.md, "Backups", for the restore.
- docs: the install guide names the help's full path, `/api/v1/help`, and
  the quickstart calls the PyPI releases pre-releases without naming a
  stage still to come.
