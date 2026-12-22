### Changed

- web: smoke pins the one handle pattern: the plain handle regex is written in `js/dom.js` only
  (`M.dom.NAME_RULES.handle`; the fixture hub's copies in `js/api.js` are left to
  tsk-808exssdj9wt), a first word with a leading dash, an upper-case letter, 32 characters or a
  reserved word is never a page, and the handle editor refuses a leading dash without sending.
  Tests only; the dashboard is unchanged (tsk-j9cpht9kf9yn).
