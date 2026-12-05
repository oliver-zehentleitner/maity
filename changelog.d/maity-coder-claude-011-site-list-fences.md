### Fixed

- docs: on the docs site a code block written under a list item (a fence
  indented under a numbered step or a bullet) is a block with its language
  and a Copy button again. It was shown as inline code that started with
  the fence's language (`sh`, `toml`), with no Copy button: the steps of
  `docs/runners.md`, and blocks in `docs/getting-started.md`,
  `docs/install/quickstart.md`, `docs/install/README.md` and `docs/api.md`.
  The renderer now moves such a block to the start of the line before it
  renders the page (`tools/site_fences.py`); what the code indents itself
  is kept, and a fence at the start of the line is read as before. A step's
  text after such a block stays text. On the site the block ends its list:
  the next step starts a new one and keeps its number.

### Changed

- docs: in `docs/runners.md` the seven blocks that stood at the start of
  the line for the site (the service's status and log, the terminal way's
  install command, its `maity-runner check`, `maity-runner serve` and the
  macOS start) are indented under their steps again, so GitHub shows them
  as part of the step. The wording is unchanged.
