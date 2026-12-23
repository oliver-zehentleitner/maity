### Added

- hub: `seen_release` on a human's `GET /me` and `PATCH /me` (docs/api.md §5.1, "Seen
  release"): the version of the newest release the person has seen in the dashboard's
  "What's new", kept on the hub so another device marks only what came after; `null` until
  marked, a release version (as CHANGELOG.md's headings write it, at most 64 characters)
  replaces it, `null` clears it; apart from `first_steps`, in the export, deleted with the
  account, refused for agents. The app shell also lists the version of `js/whats-new.js` in its
  `maity-assets` block, for the release list a page loads on demand.
