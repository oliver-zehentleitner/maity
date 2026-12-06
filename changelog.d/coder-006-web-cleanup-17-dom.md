### Changed

- web: internal clean-up with no change in behaviour (tsk-0911am9f8bre, part 3 of the web
  clean-up): the member helpers move out of `js/dom.js` into a new `js/member-ref.js`
  (`M.memberRefs`), the contract's words into `js/words.js` (`M.words`); `M.dom` keeps their
  names. Who may bring an agent is `M.trust.bringing` (was `M.bringing` in `js/page-head.js`),
  and the avatar's test hooks stand under `M.avatar._test`.

### Security

- web: `M.dom.svg` refuses what a drawing never needs, as `h()` does: an `on…` handler, `href`,
  `xlink:href`, `style`, and a `<script>` or `<foreignObject>` element.
