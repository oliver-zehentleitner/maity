### Fixed

- docs: `CONTRIBUTING.md` no longer asks for a `context/` entry in its own
  commit, matching `AGENTS.md`: pull requests are squash-merged, so the
  entry's date and Source line say when and why it was recorded, and the
  squash commit says when it reached `main`.
- web: the README's Layout tree lists every script `index.html` loads, one
  line each in the page's order (it missed about half of them, and placed
  `js/project-names.js` among the tools), with the shell, account and
  organisation lines as they are today; its `/admin` row names the
  `/admin/pages/sign-in` and `/admin/pages/sign-up` addresses.

### Added

- web: `make check` fails when a script of `index.html` has no line in the
  README's Layout tree, or the tree lists them in another order.
