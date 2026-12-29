### Added

- ci: every `v*` and `cli-v*` tag gets its GitHub release once its packages
  are on PyPI (`release-hub.yml`, `release-cli.yml`). A hub release's text is
  `docs/upgrade/<version>.release.md` at the tag, published as it is; the lead
  writes it at the release fold (hub/README.md, Releases). Without that file,
  `tools/release_notes.py` makes the text from the tag's changelog section,
  What's new and upgrade page; a CLI release lists the changelog's CLI and
  runner entries since the previous `cli-v*` tag. A final hub version is
  marked latest when it is higher than the release marked latest now (or
  there is none), a pre-release or a CLI release never; an existing release is
  left as it is. `release-backfill.yml`, started by hand and printing only
  unless `dry_run` is off, creates the releases of the earlier tags, none
  marked latest, and is removed once it has run (tsk-y8z78nqhrttb).
