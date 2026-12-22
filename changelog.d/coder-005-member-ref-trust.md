### Removed

- web: internal clean-up with no change in behaviour (tsk-rwbzgr5kgwqk): `js/member-ref.js`
  `memberRef` and `memberChip` ask `M.trust` directly, without the fallback for a page that
  loads no `js/trust.js` (the only page that draws them, `index.html`, always loads it); a
  stale comment in `web/tools/smoke.js` on `M.dom.clear` now says it always calls
  `replaceChildren`.
