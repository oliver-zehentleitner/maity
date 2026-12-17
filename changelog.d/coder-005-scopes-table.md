### Changed

- web: internal clean-up with no change in behaviour (tsk-mmsdq9h8p3bg, split from the shell's
  clean-up): every scope outside a project is one entry of a `SCOPES` table in `js/app.js`, with
  its header words, its page title and its view. `drawing()` and `renderHeader()` both read it,
  where each held its own scope lists before. The smoke test pins the account at `/settings/forge`,
  an unknown address under one of the dashboard's own first words, and the empty state's view,
  title and header words first.
