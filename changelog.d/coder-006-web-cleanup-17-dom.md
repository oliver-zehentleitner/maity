### Changed

- web: internal clean-up with no change in behaviour (tsk-0911am9f8bre, part 3 of the web
  clean-up): the member helpers move out of `js/dom.js` into a new `js/member-ref.js`
  (`M.memberRefs`), the contract's words into `js/words.js` (`M.words`); `M.dom` keeps their
  names. Who may bring an agent is `M.trust.bringing` (was `M.bringing` in `js/page-head.js`),
  and the avatar's test hooks stand under `M.avatar._test`.

### Security

- web: `M.dom.svg` builds only the passive shapes the views draw (svg, defs, marker, path,
  circle, rect, line, polyline, polygon), by their exact names, and refuses an `on…` handler,
  `href`, `style` and any namespaced attribute such as `xlink:href`, as `h()` refuses what a page
  never needs.
